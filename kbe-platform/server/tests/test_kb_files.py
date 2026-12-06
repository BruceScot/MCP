"""Knowledge grouped by file: list, view, disable, replace, download, delete."""

from __future__ import annotations

from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.main import create_app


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
        # the name of another file in the knowledge base is refused
        c.post("/api/kb/upload?kind=doc", files={"file": ("other.md", b"other")})
        clash = c.post("/api/kb/files/replace", params={"key": new["key"]}, files={"file": ("other.md", b"x")})
        assert clash.status_code == 409

        assert c.delete("/api/kb/files", params={"key": new["key"]}).json()["docs"] == 1
        assert new["key"] not in [x["key"] for x in c.get("/api/kb/files").json()]
        assert c.get("/api/kb/files/download", params={"key": new["key"]}).status_code == 404
        assert c.delete("/api/kb/files", params={"key": "typelib"}).status_code == 400
