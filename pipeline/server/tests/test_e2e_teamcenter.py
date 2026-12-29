"""End to end for the Teamcenter stack: HTTP API + workflow + real KBE Bridge (stack teamcenter) + javac +
teamcenter-mcp (Java, stdio) + the fake-soa Teamcenter simulator + fake LLM.

requirement (tcjava) -> spec approval -> generate (missing import, found by javac) -> repair -> compile ->
test spec -> tc_run_program -> verify (result + read-only tool) -> created objects deleted -> review -> publish.
Needs a JDK (javac, jar); skipped otherwise. Verified only against the simulator, not a real Teamcenter.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

pytest.importorskip("kbe_bridge")
from kbe_bridge.config import BridgeConfig  # noqa: E402
from kbe_bridge.relay import Bridge  # noqa: E402

from .test_e2e import server, wait_status  # noqa: E402,F401 - fixture

TCMCP = Path(__file__).resolve().parents[3] / "stacks" / "teamcenter" / "mcp"
pytestmark = pytest.mark.skipif(
    not (shutil.which("javac") and shutil.which("jar") and TCMCP.is_dir()), reason="needs a JDK and teamcenter-mcp"
)

ADMIN = {"X-KBE-User": "dev"}  # an administrator: knowledge base, code, call details, code review


def build_jars(out: Path) -> Path:
    """teamcenter-mcp.jar + fake-soa.jar into out/ (what build.sh does, without touching the repository)."""
    env = {k: v for k, v in os.environ.items() if k not in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS")}

    def run(*cmd: str) -> None:
        subprocess.run(cmd, check=True, env=env, capture_output=True)

    fake, main = out / "c_fake", out / "c_main"
    run(
        "javac",
        "--release",
        "11",
        "-encoding",
        "UTF-8",
        "-nowarn",
        "-d",
        str(fake),
        *map(str, (TCMCP / "fake-soa/src").rglob("*.java")),
    )
    run("jar", "cf", str(out / "fake-soa.jar"), "-C", str(fake), ".")
    srcs = map(str, (TCMCP / "src/main/java").rglob("*.java"))
    run("javac", "--release", "11", "-encoding", "UTF-8", "-cp", str(out / "fake-soa.jar"), "-d", str(main), *srcs)
    run("jar", "cf", str(out / "teamcenter-mcp.jar"), "-C", str(main), ".")
    shutil.rmtree(fake)
    shutil.rmtree(main)
    return out / "teamcenter-mcp.jar"


async def test_teamcenter_pipeline(server):  # noqa: F811 - pytest fixture
    base, tmp = server
    jars = tmp / "jars"
    jars.mkdir()
    jar = await asyncio.to_thread(build_jars, jars)
    headers = {"X-KBE-User": "alice"}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "tc"})).json()["token"]
        r = (
            await c.post(
                "/api/requirements",
                json={"title": "复制零件", "description": "按 Item ID 复制一个零件，名称加后缀", "language": "tcjava"},
            )
        ).json()
        assert r["requirement"]["stack"] == "teamcenter"
        tid = r["task"]["id"]
        t = await wait_status(c, tid, {"waiting_human"})
        assert t["stage"] == "spec_review" and t["context"]["spec"]["inputs"][0]["name"] == "source"
        assert (await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)).status_code == 200

        # the lint passes; compiling needs a Teamcenter node
        t = await wait_status(c, tid, {"waiting_node"})
        assert t["stage"] == "check" and "Teamcenter" in t["message"]

        workdir = tmp / "tcwork"
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=workdir,
                consent="auto",
                stack="teamcenter",
                tc_mcp_jar=str(jar),
                fake_teamcenter=True,
                hostname="tc-node",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=90)
            assert t["stage"] == "review", (t["message"], t.get("context", {}).get("blocker"))
            versions = t["code_versions"]
            assert [v["source"] for v in versions] == ["generate", "repair"]
            first = versions[0]["check"]
            assert not first["ok"] and any("DataManagement" in i["message"] for i in first["issues"]), first
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            assert "RESULT source_name=Housing" in run["log"] and "CREATED " in run["log"]
            # the objects the program created were deleted after verification
            store = (workdir / "fake_tc_store.properties").read_text(encoding="utf-8")
            assert "KBE_TEST copy" not in store
            assert (workdir / "tracked_uids.txt").read_text(encoding="utf-8").strip() == ""
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            tools = [e["name"] for e in trace if e["kind"] == "tool"]
            assert {"build", "tc_status", "tc_run_program", "tc_delete_objects"} <= set(tools), tools
            query = next(a for a in run["assertions"] if a["assertion"]["type"] == "tool_value")
            assert query["ok"] and "tc_query.count = 1" in query["detail"], query

            nodes = (await c.get("/api/nodes")).json()
            assert nodes[0]["stack"] == "teamcenter" and nodes[0]["live"]["stack"] == "teamcenter"

            assert (await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)).status_code == 200
            await wait_status(c, tid, {"done"})
            rel = (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json()[0]
            assert {"KbeTool.java", "Kbe.java", "KbeMain.java", "build.cmd", "run.cmd", "README.md"} <= set(rel["files"])
            readme = (await c.get(f"/api/releases/{rel['id']}/files/README.md", headers={"X-KBE-User": "dev"})).text
            assert "KBE_TC_USER" in readme
            queue = (await c.get("/api/kb/review", headers=ADMIN)).json()
            case = next(d for d in queue if d["kind"] == "case")
            assert case["language"] == "tcjava"
            doc = (await c.get(f"/api/kb/docs/{case['id']}", headers=ADMIN)).json()
            assert doc["stack"] == "teamcenter"
        finally:
            btask.cancel()
            await bridge.stop_mcp()
