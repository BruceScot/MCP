"""Knowledge grouped by file: list, view, disable, replace, download, delete."""

from __future__ import annotations

import hashlib
import json
import time

from fastapi.testclient import TestClient
from sqlalchemy import select

from kbe_platform.config import Settings
from kbe_platform.main import create_app
from kbe_platform.models import KnowledgeDoc


def test_files_can_be_listed_replaced_and_deleted(tmp_path):
    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "data", llm_provider="fake"),
        start_engine=False,
    )
    with TestClient(app) as c:
        up = c.post("/api/kb/upload?kind=rule&stack=common", files={"file": ("孔位规范.md", "安装孔直径 8.5mm".encode())})
        assert up.status_code == 200
        c.post("/api/kb/docs", json={"kind": "rule", "title": "手工规范", "content": "圆角 R3"})  # belongs to no file
        files = c.get("/api/kb/files").json()
        f = files[0]
        assert f["name"] == "孔位规范.md" and f["type"] == "upload" and f["kinds"] == ["rule"] and f["stack"] == "common"
        assert f["size"] == len("安装孔直径 8.5mm".encode()) and f["can_download"] and f["can_delete"]
        assert {x["type"] for x in files} >= {"typelib", "builtin"} and "手工规范" not in [x["name"] for x in files]
        assert not next(x for x in files if x["type"] == "typelib")["can_delete"]
        docs = c.get("/api/kb/docs", params={"file": f["key"]}).json()
        assert [d["title"] for d in docs] == ["孔位规范.md"] and docs[0]["file"] == f["key"]
        assert c.get("/api/kb/files/download", params={"key": f["key"]}).text == "安装孔直径 8.5mm"
        assert c.get("/api/kb/files/download", params={"key": "/etc/passwd"}).status_code == 404  # only files it holds

        # switch off, then replace with a file of another name: settings are kept, the old file is gone
        c.patch(f"/api/kb/docs/{docs[0]['id']}", json={"authority": 3})
        assert c.patch("/api/kb/files", json={"key": f["key"], "enabled": False}).json()["docs"] == 1
        v2 = {"file": ("孔位规范_v2.md", "安装孔直径 9mm".encode())}
        r = c.post("/api/kb/files/replace", params={"key": f["key"]}, files=v2)
        assert r.status_code == 200, r.text
        files = c.get("/api/kb/files").json()
        new = files[0]
        assert new["name"] == "孔位规范_v2.md" and new["enabled"] == "none" and new["stack"] == "common"
        assert "孔位规范.md" not in [x["name"] for x in files]
        d = c.get("/api/kb/docs", params={"file": new["key"]}).json()[0]
        assert d["kind"] == "rule" and d["authority"] == 3
        assert "9mm" in c.get(f"/api/kb/docs/{d['id']}").json()["chunks_text"][0]
        # the name of another file in the same folder is refused (other folders may hold the same name)
        c.post("/api/kb/upload?kind=rule&stack=common", files={"file": ("other.md", b"other")})
        clash = c.post("/api/kb/files/replace", params={"key": new["key"]}, files={"file": ("other.md", b"x")})
        assert clash.status_code == 409

        assert c.delete("/api/kb/files", params={"key": new["key"]}).json()["docs"] == 1
        assert new["key"] not in [x["key"] for x in c.get("/api/kb/files").json()]
        assert c.get("/api/kb/files/download", params={"key": new["key"]}).status_code == 404
        assert c.delete("/api/kb/files", params={"key": "typelib"}).status_code == 400


def _app(tmp_path, **kw):
    return create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "data", llm_provider="fake", **kw),
        start_engine=False,
    )


def _sync(c):
    import time

    before = c.get("/api/kb/library").json()["at"]
    c.post("/api/kb/library/sync")
    for _ in range(200):
        st = c.get("/api/kb/library").json()
        if not st["running"] and st["at"] != before:
            assert st["error"] is None, st["error"]
            return st["result"]
        time.sleep(0.05)
    raise AssertionError("sync did not finish")


def test_the_knowledge_folder_is_the_knowledge_base(tmp_path):
    """Files put into, changed in or removed from the folder (Explorer) become, update or leave the knowledge."""
    import os

    with TestClient(_app(tmp_path)) as c:
        lib = c.get("/api/kb/library").json()
        folder = tmp_path / "data" / "uploads"
        assert lib["path"] == str(folder.resolve()) and lib["can_open"] is False and ".chm" in lib["formats"]
        (folder / "规范").mkdir(parents=True)
        (folder / "规范" / "圆角规范.md").write_text("外观件圆角不小于 R3", encoding="utf-8")
        (folder / "~$圆角规范.docx").write_bytes(b"lock file")  # Office lock file: not a document
        r = _sync(c)
        assert (r["added"], r["removed"], r["errors"]) == (1, 0, [])
        f = next(x for x in c.get("/api/kb/files").json() if x["type"] == "upload")
        assert f["folder_path"] == "规范/圆角规范.md" and f["path"] == str((folder / "规范" / "圆角规范.md").resolve())
        doc = c.get("/api/kb/docs", params={"file": f["key"]}).json()[0]
        c.patch(f"/api/kb/docs/{doc['id']}", json={"language": "vba", "authority": 3})
        assert _sync(c)["skipped"] == 1  # unchanged: size and time

        # a new version saved over the file: new content, the settings made on the page stay
        p = folder / "规范" / "圆角规范.md"
        p.write_text("外观件圆角不小于 R5", encoding="utf-8")
        os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 5))
        assert _sync(c)["updated"] == 1
        d = c.get("/api/kb/docs", params={"file": f["key"]}).json()[0]
        assert (d["language"], d["authority"]) == ("vba", 3)
        assert "R5" in c.get(f"/api/kb/docs/{d['id']}").json()["chunks_text"][0]

        # the page shows where the file is; outside the local edition it is copied instead of opened
        rv = c.post("/api/kb/files/reveal", json={"key": f["key"]}).json()
        assert rv == {"opened": False, "path": f["path"]}
        assert c.post("/api/kb/files/reveal", json={"key": ""}).json()["path"] == lib["path"]

        p.unlink()  # deleted in Explorer
        assert _sync(c)["removed"] == 1
        assert not [x for x in c.get("/api/kb/files").json() if x["type"] == "upload"]

        # deleting on the page removes the file from the folder too (the scan would bring it back otherwise)
        c.post("/api/kb/upload?kind=doc", files={"file": ("a.md", "说明 A".encode())})
        key = next(x["key"] for x in c.get("/api/kb/files").json() if x["type"] == "upload")
        assert key == str((folder / "文档" / "a.md").resolve())  # stored in the folder of its type
        c.delete("/api/kb/files", params={"key": key})
        assert not (folder / "文档" / "a.md").exists() and _sync(c)["added"] == 0


def _fake_chm(pages):
    def decompile(chm, out):
        out.mkdir(parents=True, exist_ok=True)
        for name, html in pages.items():
            (out / name).write_text(html, encoding="utf-8")
        return out

    return decompile


def test_chm_files_are_documents_and_the_catia_help_is_api_help(tmp_path, monkeypatch):
    from kbe_platform.kb import chm

    manual = {
        "a.htm": "<html><title>孔位标准</title><body><p>安装孔直径 8.5 mm，孔边距不小于 2 倍孔径。</p></body></html>",
        "b.htm": "<html><title>圆角标准</title><body><p>外观件圆角不小于 R3，内部加强筋根部圆角 R1。</p></body></html>",
    }
    monkeypatch.setattr(chm, "decompile", _fake_chm(manual))
    with TestClient(_app(tmp_path)) as c:
        up = c.post("/api/kb/upload?kind=rule", files={"file": ("设计标准.chm", b"ITSF-manual")})
        assert up.status_code == 200, up.text
        f = next(x for x in c.get("/api/kb/files").json() if x["type"] == "upload")
        assert f["name"] == "设计标准.chm" and f["kinds"] == ["rule"] and f["chunks"] >= 1
        text = " ".join(c.get(f"/api/kb/docs/{f['doc_id']}").json()["chunks_text"])
        assert "孔位标准" in text and "R3" in text

        member = (
            "<html><title>Shape{i} (Object)</title><body><dl>"
            "<dt>o Func AddNewThing{i}( double iValue) As Shape</dt><dd>Creates a thing.</dd></dl></body></html>"
        )
        monkeypatch.setattr(chm, "decompile", _fake_chm({f"p{i}.htm": member.format(i=i) for i in range(25)}))
        refused = c.post("/api/kb/upload", files={"file": ("V5Automation.chm", b"ITSF-help")}, headers={"X-KBE-User": "erin"})
        assert refused.status_code == 403 and "管理员" in refused.text  # the knowledge base is for admins only
        assert not (tmp_path / "data" / "uploads" / "V5Automation.chm").exists()

        (tmp_path / "data" / "uploads" / "V5Automation.chm").write_bytes(b"ITSF-help")  # put into the folder
        assert _sync(c)["added"] == 1
        help_ = next(x for x in c.get("/api/kb/files").json() if x["type"] == "chm")
        assert help_["name"] == "V5Automation.chm" and help_["folder_path"] == "V5Automation.chm" and help_["docs"] == 25
        assert _sync(c)["skipped"] == 2  # both files known
        # the type library after the help: the help stays, and the next scan fills the new table from it
        api = {"release": "R34", "complete": True, "interfaces": {"Shape3": {"members": {"AddNewThing3": {"params": []}}}}}
        r = c.post("/api/kb/import-api", files={"file": ("api.json", json.dumps(api).encode())})
        assert r.status_code == 200, r.text
        chm_docs = lambda: next(x for x in c.get("/api/kb/files").json() if x["type"] == "chm")["docs"]  # noqa: E731
        assert chm_docs() == 25
        assert _sync(c)["updated"] == 1 and chm_docs() == 25
        members = c.get("/api/kb/api/Shape3").json()
        assert "Creates a thing" in json.dumps(members, ensure_ascii=False)
        assert _sync(c)["skipped"] == 2
        (tmp_path / "data" / "uploads" / "V5Automation.chm").unlink()
        assert _sync(c)["removed"] == 25
        assert not [x for x in c.get("/api/kb/files").json() if x["type"] == "chm"]


def test_an_interrupted_help_import_starts_again_and_never_runs_beside_the_type_library(tmp_path, monkeypatch):
    from sqlalchemy.orm.exc import StaleDataError

    from kbe_platform.kb import chm, library
    from kbe_platform.kb.service import KnowledgeService

    page = (
        "<html><title>Shape{i} (Object)</title><body><dl>"
        "<dt>o Func AddNewThing{i}( double iValue) As Shape</dt><dd>Creates a thing.</dd></dl></body></html>"
    )
    monkeypatch.setattr(chm, "decompile", _fake_chm({f"p{i:02}.htm": page.format(i=i) for i in range(60)}))
    with TestClient(_app(tmp_path)) as c:
        folder = tmp_path / "data" / "uploads"
        _sync(c)
        (folder / "V5Automation.chm").write_bytes(b"ITSF-help")
        (folder / "z.md").write_text("圆角不小于 R3", encoding="utf-8")
        real, calls = KnowledgeService.add_document, []

        async def breaks(self, s, **kw):
            calls.append(1)
            if len(calls) == 55:  # after the first 50 pages were committed
                raise StaleDataError("UPDATE statement on table 'api_members' expected to update 1 row(s); 0 were matched.")
            return await real(self, s, **kw)

        monkeypatch.setattr(KnowledgeService, "add_document", breaks)
        r = _sync(c)
        assert "V5Automation.chm" in r["errors"][0] and r["added"] == 1  # the next file is still imported
        docs = lambda: next(x for x in c.get("/api/kb/files").json() if x["type"] == "chm")["docs"]  # noqa: E731
        assert docs() == 50

        async def as_left_by_older_versions():  # they wrote the checksum with every page, finished or not
            async with c.app.state.svc.sm() as s:
                for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source.like("chm:%")))).scalars():
                    d.meta = d.meta | {"sha256": hashlib.sha256(b"ITSF-help").hexdigest()}
                await s.commit()

        c.portal.call(as_left_by_older_versions)
        r = _sync(c)  # incomplete, so not "known"
        assert r["errors"] == [] and docs() == 60
        assert _sync(c)["skipped"] == 2
        assert c.get("/api/kb/library").json()["progress"] is None

        calls.clear()
        monkeypatch.setattr(KnowledgeService, "add_document", real)
        at = c.get("/api/kb/library").json()["at"]
        c.post("/api/kb/import-chm", files={"file": ("V5Automation.chm", b"ITSF-help")})  # the same file: import again
        for _ in range(200):
            st = c.get("/api/kb/library").json()
            if not st["running"] and st["at"] != at:
                break
            time.sleep(0.05)
        assert st["result"]["updated"] == 1 and docs() == 60

        monkeypatch.setattr(library, "LOCK_WAIT", 0.05)
        lock = library.lock(c.app.state.svc)
        c.portal.call(lock.acquire)
        up = {"file": ("api.json", b'{"interfaces": {}}')}
        busy = c.post("/api/kb/import-api", files=up)
        assert busy.status_code == 409 and "正在同步" in busy.json()["detail"]
        c.portal.call(lock.release)
        assert c.post("/api/kb/import-api", files=up).status_code == 200


def test_folder_names_give_type_and_stack(tmp_path):
    """规范 / 案例 / 代码 ... and CATIA / Teamcenter / 通用 folders classify what is put into them."""
    with TestClient(_app(tmp_path)) as c:
        folder = tmp_path / "data" / "uploads"
        _sync(c)  # a new folder gets the convention's folders
        assert {p.name for p in folder.iterdir()} >= {"规范", "案例", "文档", "代码"}
        (folder / "Teamcenter" / "规范").mkdir(parents=True)
        (folder / "Teamcenter" / "规范" / "BOM 规范.md").write_text("BOM 行必须带物料号", encoding="utf-8")
        (folder / "规范" / "圆角.md").write_text("圆角不小于 R3", encoding="utf-8")
        (folder / "案例" / "建点.CATScript").write_text("Sub CATMain()\nEnd Sub", encoding="utf-8")
        (folder / "通用").mkdir()
        (folder / "通用" / "术语.txt").write_text("孔 = hole", encoding="utf-8")
        assert _sync(c)["added"] == 4
        got = {f["folder_path"]: (f["kinds"], f["stack"]) for f in c.get("/api/kb/files").json() if f["type"] == "upload"}
        assert got == {
            "Teamcenter/规范/BOM 规范.md": (["rule"], "teamcenter"),
            "规范/圆角.md": (["rule"], "catia"),
            "案例/建点.CATScript": (["case"], "catia"),
            "通用/术语.txt": (["doc"], "common"),
        }
        # a page upload lands in the folder of what was chosen
        c.post("/api/kb/upload?kind=errorfix&stack=teamcenter", files={"file": ("登录失败.md", "重新登录".encode())})
        assert (folder / "Teamcenter" / "修复经验" / "登录失败.md").is_file()
        lib = c.get("/api/kb/library").json()
        assert lib["kind_folders"]["rule"] == "规范" and lib["stack_folders"]["teamcenter"] == "Teamcenter"


def test_changing_type_or_stack_on_the_page_moves_the_file(tmp_path):
    """The folder keeps saying what the page says: a changed type / stack moves the file, own subfolders stay."""
    with TestClient(_app(tmp_path)) as c:
        folder = tmp_path / "data" / "uploads"
        _sync(c)
        (folder / "文档" / "项目A").mkdir(parents=True)
        (folder / "文档" / "项目A" / "孔.md").write_text("安装孔直径 8.5mm", encoding="utf-8")
        _sync(c)
        doc = next(d for d in c.get("/api/kb/docs").json() if d["title"].startswith("孔"))
        r = c.patch(f"/api/kb/docs/{doc['id']}", json={"kind": "rule", "stack": "teamcenter"})
        assert r.status_code == 200 and r.json()["kind"] == "rule"
        moved = folder / "Teamcenter" / "规范" / "项目A" / "孔.md"
        assert moved.is_file() and not (folder / "文档" / "项目A" / "孔.md").exists()
        assert r.json()["source"] == str(moved.resolve())
        # the scan sees the same file, not a new one; the type stays
        assert _sync(c)["added"] == 0
        files = {f["folder_path"]: f["kinds"] for f in c.get("/api/kb/files").json() if f["type"] == "upload"}
        assert files == {"Teamcenter/规范/项目A/孔.md": ["rule"]}
        hits = c.get("/api/kb/search", params={"q": "安装孔直径", "kinds": "rule"}).json()
        assert any("8.5mm" in h["text"] for h in hits)
        # another file already there: refused, nothing changed
        (folder / "规范" / "项目A").mkdir(parents=True)
        (folder / "规范" / "项目A" / "孔.md").write_text("另一个", encoding="utf-8")
        r = c.patch(f"/api/kb/docs/{doc['id']}", json={"stack": "catia"})
        assert r.status_code == 409 and moved.is_file()
        # changing only the switch never moves anything
        assert c.patch(f"/api/kb/docs/{doc['id']}", json={"enabled": False}).status_code == 200 and moved.is_file()


def test_knowledge_kept_in_git_is_synced_and_read_only(tmp_path, monkeypatch):
    """Recipes committed with a stack package (assets/knowledge/recipe/*.md) are knowledge; edit them in git.
    What lives only in the database (enabled, authority, language) the administrator sets on the page."""
    from kbe_platform.kb import repo

    folder = tmp_path / "pkg" / "knowledge"
    (folder / "recipe").mkdir(parents=True)
    f = folder / "recipe" / "frame.md"
    f.write_text("配方：字母框\n标题：检具字母外轮廓框\n调用链：\n1. catia_frame_sketch", encoding="utf-8")
    monkeypatch.setattr(repo, "folders", lambda: [("catia", folder.resolve())])
    monkeypatch.setattr(repo, "rule_files", lambda assets: [])  # the code rules: next test
    with TestClient(_app(tmp_path)) as c:
        assert _sync(c)["repo"]["added"] == 1
        row = next(x for x in c.get("/api/kb/files").json() if x["type"] == "repo")
        assert row["key"] == "repo:catia/recipe/frame.md" and row["can_delete"] is False and row["kinds"] == ["recipe"]
        doc = c.get("/api/kb/docs", params={"file": row["key"]}).json()[0]
        assert doc["title"] == "检具字母外轮廓框" and doc["origin"] == "repo"
        assert doc["authority"] == 2  # kept in git: reviewed there
        for git_field in ({"title": "x"}, {"kind": "doc"}, {"stack": "common"}):
            assert c.patch(f"/api/kb/docs/{doc['id']}", json=git_field).status_code == 400
        assert c.delete(f"/api/kb/docs/{doc['id']}").status_code == 400
        assert c.request("DELETE", "/api/kb/files", params={"key": row["key"]}).status_code == 400
        r = c.patch(f"/api/kb/docs/{doc['id']}", json={"enabled": False, "authority": 3, "language": "csharp"})
        assert r.status_code == 200 and r.json()["authority"] == 3
        assert _sync(c)["repo"]["skipped"] == 1

        # edited in git: new text, what was set on the page stays; removed from git: gone
        f.write_text("配方：字母框\n标题：检具字母外轮廓框\n调用链：\n1. catia_frame_sketch(offset=15)", encoding="utf-8")
        assert _sync(c)["repo"]["updated"] == 1
        doc = c.get("/api/kb/docs", params={"file": row["key"]}).json()[0]
        assert (doc["enabled"], doc["authority"], doc["language"]) == (False, 3, "csharp")
        assert c.patch(f"/api/kb/docs/{doc['id']}", json={"authority": -1}).json()["authority"] == 2  # default again
        f.unlink()
        assert _sync(c)["repo"]["removed"] == 1
        assert not [x for x in c.get("/api/kb/files").json() if x["type"] == "repo"]


def test_the_catia_stack_ships_its_recipes():
    from kbe_platform.kb import repo

    found = dict(repo.folders())
    names = sorted(p.name for p in (found["catia"] / "recipe").glob("*.md"))
    assert {"flange_support.md", "lettering_frame.md", "surface_circles.md"} <= set(names)
    text = (found["catia"] / "recipe" / "flange_support.md").read_text(encoding="utf-8")
    assert repo.title_of(text, "") == "翻边支撑"


def test_the_code_rules_are_shown_but_not_retrieved(tmp_path, monkeypatch):
    """rules_csharp.md ... are on the knowledge page (read only, kept in git) but never retrieved: the prompts carry
    the whole file of the language every time."""
    from kbe_platform.kb import repo

    monkeypatch.setattr(repo, "folders", lambda: [])
    with TestClient(_app(tmp_path)) as c:
        _sync(c)
        rows = {x["key"]: x for x in c.get("/api/kb/files").json() if x["type"] == "repo"}
        key = "repo:catia/_prompt/dotnet/rules_csharp.md"
        assert key in rows and rows[key]["kinds"] == ["rule"] and rows[key]["can_delete"] is False
        assert "repo:catia/_prompt/coding_rules.md" in rows and "repo:teamcenter/_prompt/java/rules_java.md" in rows
        doc = c.get("/api/kb/docs", params={"file": key}).json()[0]
        assert doc["title"] == "KBE C# 代码约定（必须遵守）" and doc["language"] == "csharp" and doc["origin"] == "repo"
        shared = c.get("/api/kb/docs", params={"file": "repo:catia/_prompt/rules/rules_catia.md"}).json()[0]
        assert shared["title"].startswith("CATIA KBE 通用规则") and shared["kind"] == "rule"
        hits = c.get("/api/kb/search", params={"q": "草图先转空间曲线再投影 草图不能直接投影到曲面", "k": 20}).json()
        assert not [h for h in hits if "代码约定" in h["title"] or "通用规则" in h["title"]]
        assert not [d for d in c.get("/api/kb/docs").json() if d["title"] == "KBE 代码约定"]  # the old seeded copy
