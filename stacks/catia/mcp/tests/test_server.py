import asyncio
import inspect

import pytest

from catia_mcp.config import ALL_TOOLSETS, Config
from catia_mcp.core.com import Apartment
from catia_mcp.server import build_server, exposed_specs
from catia_mcp.tools.batch import Step, validate_steps


def test_every_tool_is_documented_and_session_first(tools):
    assert len(tools) >= 60
    for spec in tools.values():
        assert spec.name.startswith("catia_")
        assert spec.description and spec.description != spec.name
        first = next(iter(inspect.signature(spec.fn).parameters))
        assert first == "s", spec.name
        assert "s" not in spec.public_signature.parameters
        assert spec.model.model_json_schema()["type"] == "object"


def test_safety_tiers_and_toolsets(tools):
    read = {s.name for s in exposed_specs(Config(safety="read"))}
    write = {s.name for s in exposed_specs(Config(safety="write"))}
    danger = {s.name for s in exposed_specs(Config(safety="dangerous"))}
    assert "catia_status" in read and "catia_pad" not in read
    assert "catia_pad" in write and "catia_run_vbscript" not in write
    assert "catia_run_vbscript" in danger
    part_only = {s.group for s in exposed_specs(Config(toolsets=("session", "documents", "batch", "part")))}
    assert part_only == {"session", "documents", "batch", "part"}


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("CATIA_MCP_TOOLSETS", "part,sketch")
    monkeypatch.setenv("CATIA_MCP_SAFETY", "read")
    cfg = Config.from_env()
    assert set(cfg.toolsets) == {"session", "documents", "batch", "part", "sketch"}
    assert cfg.safety == "read"
    monkeypatch.setenv("CATIA_MCP_TOOLSETS", "nope")
    with pytest.raises(ValueError):
        Config.from_env()
    assert len(ALL_TOOLSETS) == 14


def test_batch_validation_reports_every_bad_step(tools):
    steps = [
        Step(tool="catia_new_part"),
        Step(tool="catia_pad", args={"sketch": "Sketch.1"}),  # missing length
        Step(tool="catia_pad", args={"sketch": "Sketch.1", "length": -5}),  # length > 0
        Step(tool="catia_nope"),
        Step(tool="catia_run_vbscript", args={"code": "x"}),  # tier
        Step(tool="catia_pad", args={"sketch": "S", "length": 5, "bogus": 1}),  # extra arg
    ]
    plan, errors = validate_steps(Config(safety="write"), steps)
    assert [e["step"] for e in errors] == [2, 3, 4, 5, 6]
    assert len(plan) == 1


def test_mcp_schema_and_end_to_end_call(s):
    ap = Apartment(lambda: s, com_init=False)
    srv, _ = build_server(Config(), apartment=ap)
    try:
        listed = {t.name: t for t in asyncio.run(srv.list_tools())}
        schema = getattr(listed["catia_pad"], "input_schema", None) or listed["catia_pad"].inputSchema
        assert "s" not in schema["properties"]
        assert set(schema["required"]) == {"sketch", "length"}
        meta = getattr(listed["catia_pad"], "meta", None) or getattr(listed["catia_pad"], "_meta", None)
        assert meta == {"catia-mcp/group": "part", "catia-mcp/tier": "write"}
        dumped = listed["catia_measure"].model_dump(by_alias=True, exclude_none=True)
        assert dumped["_meta"]["catia-mcp/tier"] == "read" and dumped["annotations"]["readOnlyHint"] is True
        result = asyncio.run(srv.call_tool("catia_status", {}))
        text = str(result)
        assert "V5R34" in text and "V5-6R2024" in text
    finally:
        ap.shutdown()


def test_errors_reach_the_client_as_tool_errors(s):
    from catia_mcp.compat import ToolError

    ap = Apartment(lambda: s, com_init=False)
    srv, _ = build_server(Config(), apartment=ap)
    try:
        with pytest.raises(ToolError) as e:
            asyncio.run(srv.call_tool("catia_pad", {"sketch": "Sketch.9", "length": 10}))
        assert "No document is open" in str(e.value)
    finally:
        ap.shutdown()


def test_a_running_program_leaves_catia_tools_usable(s, tmp_path, monkeypatch):
    """A KBE program attaches to CATIA itself; while it runs (up to an hour) the platform can still call other tools
    on this CATIA for it (runtime AI), so the program run must not hold the COM apartment."""
    import subprocess
    import threading

    (tmp_path / "tool.exe").write_bytes(b"MZ")
    started, release, seen = threading.Event(), threading.Event(), {}

    def slow_run(cmd, **kw):
        seen["env"] = kw.get("env")
        started.set()
        assert release.wait(10)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", slow_run)
    ap = Apartment(lambda: s, com_init=False)
    srv, _ = build_server(Config(safety="macro", workdir=tmp_path), apartment=ap)

    async def both():
        run = asyncio.create_task(
            srv.call_tool("catia_run_program", {"path": "tool.exe", "timeout_s": 3600, "env": {"KBE_RUN_TOKEN": "t"}})
        )
        await asyncio.to_thread(started.wait, 10)
        status = await asyncio.wait_for(srv.call_tool("catia_status", {}), 10)  # not blocked by the program
        release.set()
        return status, await run

    try:
        status, run = asyncio.run(both())
        assert "V5R34" in str(status) and '"ok": true' in str(run).replace("'ok': True", '"ok": true')
        assert seen["env"]["KBE_RUN_TOKEN"] == "t"
        from catia_mcp.compat import ToolError

        with pytest.raises(ToolError):  # only KBE_* variables
            asyncio.run(srv.call_tool("catia_run_program", {"path": "tool.exe", "env": {"PATH": "x"}}))
    finally:
        ap.shutdown()


def test_extra_tool_modules_load_from_env(tmp_path, monkeypatch):
    from catia_mcp import registry

    (tmp_path / "gen_req99.py").write_text(
        "from ..registry import tool\n"
        "\n"
        "\n"
        "@tool('part', tier='read')\n"
        "def catia_gen_probe(s, n: int = 1) -> dict:\n"
        '    """Probe tool loaded from the extra folder."""\n'
        "    return {'n': n}\n",
        encoding="utf-8",
    )
    (tmp_path / "other.py").write_text("raise RuntimeError('not a gen_ module')\n", encoding="utf-8")
    monkeypatch.setenv("CATIA_MCP_EXTRA_TOOLS", str(tmp_path))
    monkeypatch.setattr(registry, "_EXTRA_LOADED", False)
    try:
        tools = registry.load_all()
        assert "catia_gen_probe" in tools
        assert tools["catia_gen_probe"].fn(None, n=3) == {"n": 3}
    finally:
        registry.REGISTRY.pop("catia_gen_probe", None)
        import sys

        sys.modules.pop("catia_mcp.tools.gen_req99", None)
