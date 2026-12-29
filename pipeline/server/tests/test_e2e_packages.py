"""End to end: publish a catia-mcp package without stopping anything.

Real bridge + real catia-mcp subprocess (no CATIA needed for tools/list): an assistant capability request is
accepted with the name of a tool that does not exist yet, a package that adds the tool is uploaded and published,
the bridge installs it and restarts only catia-mcp, the request is published and the requester notified. A broken
package is rolled back.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

import httpx
import pytest

pytest.importorskip("kbe_bridge")
pytest.importorskip("catia_mcp")
from kbe_bridge.config import BridgeConfig  # noqa: E402
from kbe_bridge.relay import Bridge  # noqa: E402

from .test_e2e import server, wait_until  # noqa: E402, F401

CATIA_MCP = Path(__file__).resolve().parents[3] / "stacks" / "catia" / "mcp" / "src" / "catia_mcp"
EXTRA_TOOL = '''
from ..registry import tool


@tool("measure", tier="read")
def catia_demo_published(s) -> dict:
    """A tool added after the first release."""
    return {"ok": True}
'''


def package(tmp: Path, version: str, broken: bool = False) -> bytes:
    """Like build_package.py --source-for-testing, with one more tool (or a catia-mcp that cannot start)."""
    src = tmp / f"pkg-{version}" / "catia_mcp"
    shutil.copytree(CATIA_MCP, src, ignore=shutil.ignore_patterns("__pycache__"))
    (src / "tools" / "demo_published.py").write_text(EXTRA_TOOL, encoding="utf-8")
    init = src / "tools" / "__init__.py"
    init.write_text(init.read_text(encoding="utf-8").replace("    batch,\n", "    batch,\n    demo_published,\n"), "utf-8")
    if broken:
        (src / "server.py").write_text("raise RuntimeError('broken build')\n", encoding="utf-8")
    files = {p.relative_to(src.parent).as_posix(): p.read_bytes() for p in sorted(src.rglob("*")) if p.is_file()}
    manifest = {
        "format": 1,
        "version": version,
        "ext_suffix": "source",
        "tools": [{"name": "catia_demo_published"}],
        "files": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for n, b in files.items():
            z.writestr(f"files/{n}", b)
    return buf.getvalue()


async def test_publish_a_package_while_running(server):  # noqa: F811
    base, tmp = server
    admin = {"X-KBE-User": "dev"}
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "alice"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        cfg = BridgeConfig(
            server_url=base.replace("http", "ws") + "/ws/bridge",
            token=token,
            workdir=tmp / "work",
            consent="auto",
            hostname="pc-alice",
            packages_dir=tmp / "pkgs",
        )
        bridge = Bridge(cfg)
        btask = asyncio.create_task(bridge.run_forever())
        try:

            async def node():
                info = (await c.get("/api/mcp-packages")).json()
                return info["nodes"][0] if info["nodes"] else None

            n = await wait_until(node, lambda n: n and n["state"] == "none")
            assert "还没有发布" in n["detail"] and n["installed"] is None

            async def tools():
                r = await c.get(f"/api/nodes/{n['node_id']}/tools")
                return r.json() if r.status_code == 200 else []

            await wait_until(tools, bool)  # catia-mcp of the dev environment is up

            # the assistant cannot do it: request filed, accepted with the tool that will provide it
            r = (await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "生成装配爆炸图"}]})).json()
            rid = r["capability_request"]["request_id"]
            accept = {"action": "accept", "tool_names": ["catia_demo_published"]}
            assert (await c.post(f"/api/capabilities/{rid}", json=accept, headers=admin)).json()["status"] == "accepted"

            data = package(tmp, "1.1.0")
            up = await c.post("/api/mcp-packages", files={"file": ("p.zip", data)})
            assert up.status_code == 403  # alice is not an admin
            up = (await c.post("/api/mcp-packages", files={"file": ("p.zip", data)}, headers=admin)).json()
            assert up["tools"] == 1
            bad = await c.post("/api/mcp-packages", files={"file": ("x.zip", b"not a zip")}, headers=admin)
            assert bad.status_code == 422
            assert (await c.post(f"/api/mcp-packages/{up['id']}/publish", headers=admin)).status_code == 200

            n = await wait_until(node, lambda n: n["state"] in ("ok", "failed"), timeout=60)
            assert n["state"] == "ok", n["detail"]
            assert n["installed"]["version"] == "1.1.0" and (tmp / "pkgs" / "current.json").exists()
            req = await wait_until(
                lambda: c.get("/api/capabilities", headers=admin), lambda r: r.json()["requests"][0]["status"] == "published"
            )
            assert req.json()["requests"][0]["tools_online"] == ["catia_demo_published"]
            note = (await c.get("/api/notifications")).json()
            assert note["items"][0]["kind"] == "capability_published" and "catia_demo_published" in note["items"][0]["body"]
            tools = (await c.get("/api/assistant/tools")).json()
            names = {t["name"] for g in tools["groups"] for t in g["tools"]}
            assert "catia_demo_published" in names  # the running platform sees the new tool

            # a package whose catia-mcp cannot start: rolled back, the node keeps working on 1.1.0
            broken = (
                await c.post("/api/mcp-packages", files={"file": ("b.zip", package(tmp, "1.2.0", broken=True))}, headers=admin)
            ).json()
            await c.post(f"/api/mcp-packages/{broken['id']}/publish", headers=admin)
            n = await wait_until(node, lambda n: n["state"] in ("ok", "failed") and n["package_id"] == broken["id"], timeout=150)
            assert n["state"] == "failed" and "已回滚" in n["detail"] and "broken build" in n["detail"], n["detail"]
            assert n["installed"]["version"] == "1.1.0"
            st = await wait_until(lambda: c.get("/api/assistant/tools"), lambda r: r.json()["node"]["ready"])
            assert "catia_demo_published" in {t["name"] for g in st.json()["groups"] for t in g["tools"]}
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)
