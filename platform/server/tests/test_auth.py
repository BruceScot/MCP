"""Production login: register / log in, three roles, run-only tool library, prompt publishing, server-side releases."""

from __future__ import annotations

import asyncio
import io
import json
import re
import zipfile

import pytest
from fastapi.testclient import TestClient
from kbe_pipeline import prompts
from kbe_shared.config import Settings
from kbe_shared.models import Requirement, Task, ToolRelease

from kbe_platform import admin_ops
from kbe_platform.main import create_app

PW = "secret123"


def make_app(tmp_path, **overrides):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path / "data",
        llm_provider="fake",
        auth_mode="password",
        **overrides,
    )
    return create_app(settings, start_engine=False)


def run_db(c: TestClient, fn):
    """Run fn(session) on the app's database (like kbe-admin would) and commit."""
    svc = c.app.state.svc

    async def go():
        async with svc.sm() as s:
            out = await fn(s)
            await s.commit()
            return out

    return c.portal.call(go)


def login(c: TestClient, name: str, pw: str = PW) -> None:
    r = c.post("/api/auth/login", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text


@pytest.fixture
def client(tmp_path):
    prompts.set_published({})
    with TestClient(make_app(tmp_path)) as c:
        run_db(c, lambda s: admin_ops.user_add(s, "boss", "admin", PW))
        yield c
    prompts.set_published({})


def test_login_required_and_register_makes_a_normal_user(client):
    c = client
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/auth/config").json()["login"] is True
    assert c.post("/api/auth/register", json={"username": "li", "password": "short"}).status_code == 422
    r = c.post("/api/auth/register", json={"username": "li", "display_name": "小李", "password": PW})
    assert r.status_code == 200 and r.json()["role"] == "user"
    me = c.get("/api/me").json()
    assert me["username"] == "li" and me["role_name"] == "普通用户" and me["login"] is True
    assert c.post("/api/auth/register", json={"username": "LI", "password": PW}).status_code == 409
    # a normal user: tool library and own nodes, nothing of the development side
    assert c.get("/api/releases").status_code == 200
    assert c.get("/api/nodes").status_code == 200
    assert c.get("/api/requirements").status_code == 403
    assert c.get("/api/kb/docs").status_code == 403
    assert c.get("/api/prompts").status_code == 403
    assert c.get("/api/users").status_code == 403
    c.post("/api/auth/logout")
    assert c.get("/api/me").status_code == 401


def test_wrong_passwords_lock_the_name(client):
    c = client
    for _ in range(5):
        assert c.post("/api/auth/login", json={"username": "boss", "password": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "boss", "password": PW}).status_code == 429
    from kbe_platform import auth

    auth.note_success("boss")


def test_admin_manages_roles_and_cannot_lose_the_last_admin(client):
    c = client
    c.post("/api/auth/register", json={"username": "wang", "password": PW})
    login(c, "boss")
    users = {u["username"]: u for u in c.get("/api/users").json()}
    assert users["boss"]["role"] == "admin" and users["wang"]["role"] == "user"
    assert c.patch(f"/api/users/{users['wang']['id']}", json={"role": "developer"}).json()["role_name"] == "开发人员"
    assert c.patch(f"/api/users/{users['boss']['id']}", json={"role": "user"}).status_code == 409
    login(c, "wang")
    assert c.get("/api/requirements").status_code == 200  # developers use the pipeline
    assert c.get("/api/system/settings").status_code == 403
    login(c, "boss")
    assert c.patch(f"/api/users/{users['wang']['id']}", json={"disabled": True}).status_code == 200
    assert c.post("/api/auth/login", json={"username": "wang", "password": PW}).status_code == 403
    # password change closes the other logins
    assert c.post("/api/auth/password", json={"old": "bad", "new": "newpass123"}).status_code == 403
    assert c.post("/api/auth/password", json={"old": PW, "new": "newpass123"}).status_code == 200
    login(c, "boss", "newpass123")


def test_tool_library_runs_but_only_admins_download(client, tmp_path):
    c = client
    c.post("/api/auth/register", json={"username": "zhao", "password": PW})
    f = tmp_path / "KbeTool.cs"
    f.write_text("class X {}", encoding="utf-8")

    async def publish(s):
        from kbe_shared.models import CodeVersion, User
        from sqlalchemy import select

        boss = (await s.execute(select(User).where(User.username == "boss"))).scalar_one()
        req = Requirement(title="旋转校核", description="d", language="csharp", created_by=boss.id)
        s.add(req)
        await s.flush()
        t = Task(requirement_id=req.id, owner_id=boss.id)
        s.add(t)
        await s.flush()
        cv = CodeVersion(task_id=t.id, version=1, code="class X {}", source="generate")
        s.add(cv)
        await s.flush()
        s.add(
            ToolRelease(
                requirement_id=req.id,
                task_id=t.id,
                code_version_id=cv.id,
                name="KbeRotCheck",
                version=1,
                files={"KbeTool.cs": str(f)},
                released_by=boss.id,
            )
        )

    run_db(c, publish)
    rel = c.get("/api/releases").json()[0]
    assert rel["runnable"] is True and rel["files"] == []
    assert c.get(f"/api/releases/{rel['id']}/files/KbeTool.cs").status_code == 403
    r = c.post(f"/api/releases/{rel['id']}/run")
    assert r.status_code == 409 and "KBE Bridge" in r.json()["detail"]  # no PC connected
    assert c.get(f"/api/tasks/{rel['task_id']}/export").status_code == 403
    login(c, "boss")
    assert c.get("/api/releases").json()[0]["files"] == ["KbeTool.cs"]
    assert c.get(f"/api/releases/{rel['id']}/files/KbeTool.cs").status_code == 200

    # versions: v2 becomes current; users may run only the current version, the admin can roll back
    async def publish_v2(s):
        s.add(
            ToolRelease(
                requirement_id=rel["requirement_id"],
                task_id=rel["task_id"],
                code_version_id=1,
                name="KbeRotCheck",
                version=2,
                files={},
                released_by=1,
                notes="优化（基于 v1）：加快",
            )
        )

    run_db(c, publish_v2)
    rels = {r["version"]: r for r in c.get("/api/releases").json()}
    assert rels[2]["current"] and not rels[1]["current"] and rels[2]["notes"] == "优化（基于 v1）：加快"
    login(c, "zhao")
    assert c.post(f"/api/releases/{rels[1]['id']}/run").status_code == 403
    assert c.post(f"/api/releases/{rels[1]['id']}/current").status_code == 403
    login(c, "boss")
    assert c.post(f"/api/releases/{rels[1]['id']}/current").status_code == 200
    login(c, "zhao")
    assert c.post(f"/api/releases/{rels[2]['id']}/run").status_code == 403
    assert c.post(f"/api/releases/{rels[1]['id']}/run").status_code == 409  # allowed, but no PC connected


def test_prompts_are_published_versioned_and_restored(client):
    c = client
    login(c, "boss")
    names = {p["name"]: p for p in c.get("/api/prompts").json()}
    assert names["generate.md"]["source"] == "builtin" and names["generate.md"]["version"] == 0
    item = c.get("/api/prompts/item", params={"name": "generate.md"}).json()
    assert item["current"] == item["file"] and item["placeholders"]
    bad = c.post("/api/prompts/publish", json={"name": "generate.md", "content": "a { b", "base_version": 0})
    assert bad.status_code == 422 and "花括号" in bad.json()["detail"]
    assert c.put("/api/prompts/draft", json={"name": "generate.md", "content": "草稿"}).status_code == 200
    assert c.get("/api/prompts/item", params={"name": "generate.md"}).json()["draft"]["content"] == "草稿"
    r = c.post("/api/prompts/publish", json={"name": "generate.md", "content": "新模板 {x}", "note": "试", "base_version": 0})
    assert r.json()["version"] == 1
    assert prompts.render("generate", x="1") == "新模板 1"  # every new model call uses it
    assert c.get("/api/prompts/item", params={"name": "generate.md"}).json()["draft"] is None
    stale = c.post("/api/prompts/publish", json={"name": "generate.md", "content": "y", "base_version": 0})
    assert stale.status_code == 409
    # a C#-only copy wins over the generic template for C#
    c.post("/api/prompts/publish", json={"name": "csharp/generate.md", "content": "C# 专用", "base_version": 0})
    assert prompts.load("generate", lang="csharp") == "C# 专用" and prompts.load("generate", lang="vba") == "新模板 {x}"
    assert c.get("/api/prompts/item", params={"name": "nosuch/generate.md"}).status_code == 404
    # back to the file, then version 1 again
    c.post("/api/prompts/restore", json={"name": "generate.md", "version": 0})
    assert prompts.load("generate") == c.get("/api/prompts/item", params={"name": "generate.md"}).json()["file"]
    c.post("/api/prompts/restore", json={"name": "generate.md", "version": 1})
    item = c.get("/api/prompts/item", params={"name": "generate.md"}).json()
    assert item["version"] == 3 and item["current"] == "新模板 {x}" and len(item["history"]) == 3


def _bridge_zip(version: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "kbe-bridge", "version": version}))
        z.writestr("app/kbe-bridge.exe", b"MZ")
        z.writestr("kbe-bridge.cmd", "@echo off\r\n")
    return buf.getvalue()


async def _current_bridge_id(s):
    from kbe_platform.nodes.updates import current_bridge

    return (await current_bridge(s)).id


def test_programs_are_built_on_the_server(client, tmp_path):
    c = client
    login(c, "boss")
    assert c.get("/api/bridge-package").json()["current"] is None
    assert c.get("/api/bridge-package/download").status_code == 404
    assert c.post("/api/bridge-installer").status_code == 404
    assert c.post("/api/mcp-packages/1/publish").status_code == 404
    up = c.post("/api/mcp-packages", files={"file": ("x.zip", b"zz", "application/zip")})
    assert up.status_code == 403 and "打包" in up.json()["detail"]  # packages are not uploaded in production
    z = tmp_path / "kbe-bridge-0.2.0.zip"
    z.write_bytes(_bridge_zip("0.2.0"))
    data_dir = c.app.state.svc.settings.data_dir
    out = run_db(c, lambda s: admin_ops.release_bridge(s, data_dir, z, None, "test"))
    assert out["version"] == "0.2.0"
    cur = c.get("/api/bridge-package").json()["current"]
    assert cur["version"] == "0.2.0"
    assert c.get("/api/bridge-package/download").content == z.read_bytes()
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(admin_ops.AdminError):
        run_db(c, lambda s: admin_ops.release_bridge(s, data_dir, bad, None, ""))
    # personal config file: a fresh bridge token and this platform's address
    cfg = c.post("/api/bridge-config")
    assert cfg.status_code == 200 and 'server_url = "ws://testserver/ws/bridge"' in cfg.text
    assert 'token = "' in cfg.text
    assert len(c.get("/api/bridge-tokens").json()) == 1
    # personal package: the released zip with the user's bridge.toml (a new token) added, nothing else changed
    r = c.post("/api/bridge-installer")
    assert r.status_code == 200 and "KBE-Bridge-0.2.0.zip" in r.headers["content-disposition"]
    got = zipfile.ZipFile(io.BytesIO(r.content))
    orig = zipfile.ZipFile(z)
    assert sorted(got.namelist()) == sorted(orig.namelist() + ["bridge.toml"])
    assert all(got.read(n) == orig.read(n) for n in orig.namelist())
    conf = got.read("bridge.toml").decode("utf-8")
    assert "\r\n" in conf and 'server_url = "ws://testserver/ws/bridge"' in conf and 'workdir = "work"' in conf
    token = re.search(r'token = "([^"]+)"', conf).group(1)
    pid = run_db(c, lambda s: _current_bridge_id(s))
    got = c.get(f"/api/bridge/bridge-packages/{pid}/download", headers={"Authorization": f"Bearer {token}"})
    assert got.status_code == 200 and got.content == z.read_bytes()  # the token works for the bridge's updates
    assert len(c.get("/api/bridge-tokens").json()) == 2


def test_admin_builds_and_releases_packages_from_the_web(client, tmp_path, monkeypatch):
    """catia-mcp: the real build script (source package); KBE Bridge: Windows only, a stand-in command here."""
    import sys
    import time

    from kbe_platform.nodes import builds

    c = client
    login(c, "boss")
    view = c.get("/api/builds").json()
    assert view["mcp"]["blocked"] == "" and view["mcp"]["current"] is None
    assert c.post("/api/builds", json={"what": "mcp", "version": "x"}).status_code == 422

    def wait(build_id):
        for _ in range(600):
            b = next(x for x in c.get("/api/builds").json()["builds"] if x["id"] == build_id)
            if b["state"] != "running":
                return b
            time.sleep(0.1)
        raise AssertionError("build did not finish")

    b = c.post("/api/builds", json={"what": "mcp", "version": "2.0.0", "source": True}).json()
    done = wait(b["id"])
    assert done["state"] == "ok", c.get(f"/api/builds/{b['id']}/log").text
    assert "build_package.py" in c.get(f"/api/builds/{b['id']}/log").text
    view = c.get("/api/builds").json()
    assert view["mcp"]["current"] == "2.0.0" and view["mcp"]["next_version"] == "2.0.1"
    assert any(p["version"] == "2.0.0" and p["current"] for p in c.get("/api/mcp-packages").json()["packages"])

    zip_bytes = _bridge_zip("0.3.0")
    script = tmp_path / "fake_build.py"
    script.write_text(f"import sys, pathlib\npathlib.Path(sys.argv[1], 'kbe-bridge-0.3.0.zip').write_bytes({zip_bytes!r})\n")
    monkeypatch.setattr(builds, "can_build", lambda what, src: "")
    monkeypatch.setattr(builds, "command", lambda what, version, options, out, src: [sys.executable, str(script), str(out)])
    b = c.post("/api/builds", json={"what": "bridge", "version": "0.3.0", "with_python": True}).json()
    assert wait(b["id"])["state"] == "ok"
    view = c.get("/api/builds").json()
    assert view["bridge"]["current"] == "0.3.0" and view["bridge"]["packages"][0]["current"]
    assert c.get("/api/bridge-package").json()["current"]["version"] == "0.3.0"
    # a normal user can neither build nor see builds
    c.post("/api/auth/register", json={"username": "lin", "password": PW})
    assert c.get("/api/builds").status_code == 403
    assert c.post("/api/builds", json={"what": "mcp", "version": "2.0.1"}).status_code == 403


def test_release_epoch_reloads_prompts_published_elsewhere(client):
    """kbe-admin (or a second server process) publishes: the watcher picks it up from the database."""
    from kbe_shared.models import PromptVersion

    from kbe_platform.nodes import updates

    c = client

    async def publish(s):
        s.add(PromptVersion(name="plan.md", status="published", version=1, content="外部发布"))
        await updates.bump_epoch(s)

    run_db(c, publish)

    async def wait():
        for _ in range(100):
            if prompts.load("plan") == "外部发布":
                return True
            await asyncio.sleep(0.1)
        return False

    assert c.portal.call(wait)


class _Conn:
    """Just enough of a NodeConnection for BridgeRollout."""

    def __init__(self, version: str, self_update: bool):
        from contextlib import asynccontextmanager

        self.node_id, self.updating, self.requests = 7, False, []
        self.hello = {"bridge_version": version, "info": {"self_update": self_update}}

        @asynccontextmanager
        async def use(label, kind, task_id=None, wait_s=None):
            yield

        self.use = use

    async def request(self, op, args, timeout=None):
        self.requests.append((op, args))
        return {"staged": "0.2.0"}


def test_bridges_started_by_the_launcher_update_themselves(client, tmp_path):
    from kbe_platform.nodes.updates import BridgeRollout

    c = client
    svc = c.app.state.svc
    z = tmp_path / "b.zip"
    z.write_bytes(_bridge_zip("0.2.0"))
    run_db(c, lambda s: admin_ops.release_bridge(s, svc.settings.data_dir, z, None, ""))
    ro = BridgeRollout(svc)
    old, manual, fresh = _Conn("0.1.0", True), _Conn("0.1.0", False), _Conn("0.2.0", True)

    async def go():
        for conn in (old, manual, fresh):
            svc.hub.conns[conn.node_id] = conn
            await ro.ensure(conn)
            await asyncio.gather(*ro._running.values())
            ro._running.clear()
            yield_status = ro.status[conn.node_id]["state"]
            svc.hub.conns.pop(conn.node_id)
            yield yield_status

    async def collect():
        return [x async for x in go()]

    states = c.portal.call(collect)
    assert states == ["restarting", "manual", "ok"]
    op, args = old.requests[0]
    assert op == "bridge_update" and args["path"].startswith("/api/bridge/bridge-packages/")
    assert manual.requests == [] and fresh.requests == []


def test_admin_creates_edits_and_deletes_users(client):
    c = client
    login(c, "boss")
    new = {"username": "wang", "display_name": "王五", "role": "developer", "password": PW}
    r = c.post("/api/users", json=new)
    assert r.status_code == 200 and r.json()["role"] == "developer"
    uid = r.json()["id"]
    assert c.post("/api/users", json=new | {"username": "WANG"}).status_code == 409
    assert c.post("/api/users", json=new | {"username": "x1", "role": "boss"}).status_code == 422
    assert c.post("/api/users", json=new | {"username": "x2", "password": "12345678"}).status_code == 422
    r = c.patch(f"/api/users/{uid}", json={"username": "wang5", "display_name": "王五五", "role": "user"})
    assert r.json()["username"] == "wang5" and r.json()["role"] == "user"
    assert c.patch(f"/api/users/{uid}", json={"username": "boss"}).status_code == 409
    assert c.post(f"/api/users/{uid}/password", json={"password": "newpass123"}).status_code == 200
    me = c.get("/api/me").json()
    assert c.delete(f"/api/users/{me['id']}").status_code == 409  # not yourself
    # a user with work records is disabled, not deleted
    c.post("/api/auth/register", json={"username": "zhao", "password": PW})
    zhao = c.get("/api/me").json()["id"]
    run_db(c, lambda s: _add_requirement(s, zhao))
    login(c, "boss")
    r = c.delete(f"/api/users/{zhao}")
    assert r.status_code == 409 and "停用" in r.json()["detail"]
    login(c, "wang5", "newpass123")
    login(c, "boss")
    assert c.delete(f"/api/users/{uid}").status_code == 200
    assert all(u["id"] != uid for u in c.get("/api/users").json())
    assert c.post("/api/auth/login", json={"username": "wang5", "password": "newpass123"}).status_code == 401


async def _add_requirement(s, uid: int) -> None:
    s.add(Requirement(title="t", description="t", created_by=uid))


def test_admins_see_who_did_what_from_where(client, caplog):
    from kbe_platform import activity

    caplog.set_level("INFO", logger="kbe.activity")

    activity.clear()
    c = client
    c.post("/api/auth/register", json={"username": "li", "password": PW})
    assert c.get("/api/activity").status_code == 403  # li is a normal user
    r = c.get("/api/nodes")
    assert r.headers["cache-control"] == "no-store"  # remote browsers always see live status
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "boss", "password": "wrong-pw1"})
    login(c, "boss")
    rows = c.get("/api/activity").json()["entries"]
    texts = [(e["user"], e["text"], e["ok"]) for e in rows]
    assert ("boss", "POST /api/auth/login → 200", True) in texts
    assert ("boss", "POST /api/auth/login → 401", False) in texts
    assert any(t[1] == "POST /api/auth/register → 200" for t in texts)
    assert all(e["ip"] for e in rows)  # TestClient's address
    assert c.get("/api/activity", params={"q": "401"}).json()["entries"][0]["ok"] is False
    assert any("web boss@" in r.getMessage() and "/api/auth/login → 401" in r.getMessage() for r in caplog.records)
