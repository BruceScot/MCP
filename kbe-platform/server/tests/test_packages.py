"""catia-mcp package rollout: waits for the node's CATIA lock, validates uploads."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import McpPackage, User
from kbe_platform.nodes.hub import NodeConnection
from kbe_platform.nodes.packages import PackageInvalid, PackageRollout, read_manifest
from kbe_platform.services import Services


def zipped(content: dict[str, bytes], **manifest) -> bytes:
    m = {"version": "1.0", "ext_suffix": "source", "files": {n: hashlib.sha256(b).hexdigest() for n, b in content.items()}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(m | manifest))
        for n, b in content.items():
            z.writestr(f"files/{n}", b)
    return buf.getvalue()


def test_read_manifest_checks_the_package():
    ok = zipped({"catia_mcp/__init__.py": b""})
    assert read_manifest(ok)["version"] == "1.0"
    with pytest.raises(PackageInvalid, match="zip"):
        read_manifest(b"x")
    with pytest.raises(PackageInvalid, match="catia_mcp"):
        read_manifest(zipped({"other.py": b""}))
    bad = zipped({"catia_mcp/__init__.py": b""}, files={"catia_mcp/__init__.py": "0" * 64})
    with pytest.raises(PackageInvalid, match="校验"):
        read_manifest(bad)


class FakeMcp:
    def __init__(self):
        self.ready = asyncio.Event()
        self.ready.set()
        self.tools = [{"name": "catia_status"}]


class FakeConn:
    node_id = 1
    use = NodeConnection.use  # the CATIA queue as on a real connection
    note = NodeConnection.note
    username, ip, hostname = "u", "10.0.0.5", "PC1"

    def __init__(self):
        self.hello = {"info": {"packages": True, "ext_suffix": ".cp313-win_amd64.pyd"}}
        self.package = None
        self.lock = asyncio.Lock()
        self.holder, self.waiting = None, []
        self.updating = False
        self.mcp = FakeMcp()
        self.mcp_exits: list[str] = []
        self.ops: list[str] = []

    async def request(self, op, args, timeout=60):
        self.ops.append(op)
        assert self.lock.locked() and self.updating  # CATIA stays reserved during the update
        return {"package": {"version": "2.0", "sha256": args["sha256"]}}


async def test_rollout_waits_for_catia_to_be_idle(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    try:
        async with svc.sm() as s:
            u = User(username="dev")
            s.add(u)
            await s.flush()
            tag = ".cp313-win_amd64.pyd"
            pkg = McpPackage(version="2.0", ext_suffix=tag, sha256="a" * 64, size=1, path="x", uploaded_by=u.id)
            s.add(pkg)
            await s.commit()
        conn = FakeConn()
        svc.hub.conns[1] = conn
        ro = PackageRollout(svc)
        await conn.lock.acquire()  # a test is running in CATIA
        await ro.publish(pkg.id)
        await asyncio.sleep(0.1)
        assert ro.status[1]["state"] == "waiting" and conn.ops == []
        conn.lock.release()
        await asyncio.wait_for(ro._running[1], 5)
        assert ro.status[1]["state"] == "ok" and conn.ops == ["mcp_install"] and conn.package["version"] == "2.0"
        await ro.ensure(conn)  # up to date: nothing to do
        assert conn.ops == ["mcp_install"]
        conn.hello["info"]["ext_suffix"] = ".cp312-win_amd64.pyd"
        await ro.ensure(conn)
        assert ro.status[1]["state"] == "none"  # nothing published for that Python
    finally:
        svc.hub.conns.clear()
        await svc.aclose()


async def test_updates_do_not_wait_for_catia_mcp(tmp_path):
    """A freshly installed bridge has no catia-mcp until the platform pushes one: updates start at connect."""
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    try:
        seen = []

        async def on_connect(conn):
            seen.append(conn)

        svc.hub.connect_listeners.append(on_connect)
        conn = FakeConn()
        conn.mcp.ready.clear()  # catia-mcp never becomes ready
        task = asyncio.create_task(svc.hub._notify_when_ready(conn))
        await asyncio.sleep(0.05)
        assert seen == [conn] and not conn.mcp.ready.is_set()
        task.cancel()
    finally:
        await svc.aclose()
