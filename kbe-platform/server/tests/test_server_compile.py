"""C# / VB.NET compiled on the server; the user's PC runs the program from memory (KbeLoader), never sees its code."""

from __future__ import annotations

import asyncio
import base64
import shutil
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from kbe_platform.codecheck import dotnet_build
from kbe_platform.codecheck.dotnet import asset, build_files, parse_compiler_output
from kbe_platform.config import Settings
from kbe_platform.llm.fake import CSHARP
from kbe_platform.main import create_app

from .test_e2e import ADMIN, _json, free_port, wait_status, wait_until

GOOD = CSHARP.replace("{INT}", "int ").replace("{CAST}", "(int)")
BAD = CSHARP.replace("{INT}", "int ").replace("{CAST}", "")
MONO = shutil.which("mcs") is not None and shutil.which("mono") is not None


async def test_simulated_server_compiler(tmp_path):
    fake = dotnet_build.discover("fake")
    r = await dotnet_build.build(fake, build_files(BAD, "csharp"), "csharp", "KbeTool", tmp_path)
    assert not r["ok"] and "payload" not in r
    assert any(i.code == "CS0266" for i in parse_compiler_output(r["output"], "KbeTool.cs"))
    r = await dotnet_build.build(fake, build_files(GOOD, "csharp"), "csharp", "KbeTool", tmp_path)
    assert r["ok"] and r["where"] == "server"
    assert dotnet_build.unpack(r["payload"])[1].startswith(b"MZ")
    assert dotnet_build.discover("node") is None


@pytest.mark.skipif(not MONO, reason="needs Mono")
async def test_server_compiled_program_runs_from_memory_through_the_loader(tmp_path):
    """mcs on the server, the loader built by the bridge, the program piped in: no KbeTool.exe on the PC."""
    builder = pytest.importorskip("kbe_bridge.builder")
    server = dotnet_build.Compiler("mono", shutil.which("mcs"))
    bad = await dotnet_build.build(server, build_files(BAD, "csharp"), "csharp", "KbeTool", tmp_path / "cache")
    assert not bad["ok"] and any(i.code == "CS0266" for i in parse_compiler_output(bad["output"], "KbeTool.cs"))
    r = await dotnet_build.build(server, build_files(GOOD, "csharp"), "csharp", "KbeTool", tmp_path / "cache")
    assert r["ok"], r.get("output") or r.get("runtime_output")
    runtime, tool = dotnet_build.unpack(r["payload"])
    assert runtime[:2] == tool[:2] == b"MZ"

    pc = tmp_path / "pc"
    tc = builder.discover()
    loader = await builder.build_loader(pc, tc, {"source": asset("KbeLoader.cs")})
    assert loader["ok"], loader
    assert (await builder.build_loader(pc, tc, {"source": asset("KbeLoader.cs")})).get("cached")
    log = pc / "run.log"
    out = subprocess.run(
        ["mono", str(pc / loader["path"]), str(log), "N=3"], input=base64.b64decode(r["payload"]), capture_output=True
    )
    text = log.read_text(encoding="utf-8-sig")
    assert "START" in text  # the program ran (and stopped where it needs CATIA, which this host has not)
    assert out.returncode == 1 and "ERROR" in text, (out.stdout, out.stderr, text)
    assert [p.name for p in pc.rglob("*") if p.is_file()] and not list(pc.rglob("KbeTool*"))


@pytest.fixture(autouse=True)
def _automatic_tests(monkeypatch):
    """These pipelines run against the simulated CATIA: the automatic test, not the designer's manual default."""
    from kbe_platform.workflow import designer_test

    monkeypatch.setattr(designer_test, "default_mode", lambda spec_text, lang, stack: "auto")


@pytest.fixture
def server(tmp_path):
    port = free_port()
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path / "data",
        llm_provider="fake",
        poll_interval_s=0.05,
        requeue_interval_s=0.5,
        macro_encoding="utf-8",
        dotnet_compiler="fake",
    )
    srv = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", tmp_path
    srv.should_exit = True
    th.join(10)


async def test_pipeline_compiles_on_the_server_and_runs_in_memory(server):
    pytest.importorskip("kbe_bridge")
    from kbe_bridge.config import BridgeConfig
    from kbe_bridge.relay import Bridge

    base, tmp = server
    work = tmp / "work"
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "u_mem"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        cfg = BridgeConfig(
            server_url=base.replace("http", "ws") + "/ws/bridge",
            token=token,
            workdir=work,
            consent="auto",
            fake_catia=True,
            hostname="pc-mem",
        )
        btask = asyncio.create_task(Bridge(cfg).run_forever())
        try:
            body = {"title": "批量创建坐标点", "description": "沿X方向创建N个点", "language": "csharp"}
            tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
            await wait_status(c, tid, {"waiting_human"})
            await wait_until(lambda: _json(c, "/api/nodes"), lambda n: n and n[0]["live"].get("mcp_ready"))
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review", t["message"]
            versions = t["code_versions"]
            assert [v["source"] for v in versions] == ["generate", "repair"]  # the server compiler found CS0266
            assert any(i["code"] == "CS0266" for i in versions[0]["check"]["issues"])
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            assert "RESULT PointCount=3" in run["log"]
            # nothing of the program on the PC: only the loader, logs and the test model
            assert not [p for p in work.rglob("*") if p.name.startswith("KbeTool") or p.name == "Kbe.Runtime.dll"]
            assert list(work.glob(".kbe_cache/loader-*/KbeLoader.exe"))
            trace = (await c.get(f"/api/tasks/{tid}/trace?full=true", headers=ADMIN)).json()
            builds = [e for e in trace if e.get("name") == "build"]
            assert builds and all(e["input"]["where"] == "server" for e in builds)
            assert "stdin_b64" not in str(trace).replace("'stdin_b64': '（程序，从内存运行）'", "")

            manual = (await c.post(f"/api/tasks/{tid}/run", json={})).json()  # the designer's run: also from memory
            assert "START" in manual["log"], manual

            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            await wait_status(c, tid, {"done"})
            rel = next(r for r in (await c.get("/api/releases", headers=ADMIN)).json() if r["task_id"] == tid)
            assert {"KbeTool.exe", "Kbe.Runtime.dll"} <= set(rel["files"])  # compiled on the server for the release
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)
