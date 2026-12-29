import base64
import json

import pytest

from kbe_bridge.config import BridgeConfig
from kbe_bridge.fake_mcp import Sim, handle
from kbe_bridge.files import FileOpError, file_get, file_put, safe_path


def test_safe_path(tmp_path):
    assert safe_path(tmp_path, "a/b.txt") == tmp_path / "a" / "b.txt"
    for bad in ("../x", "/etc/passwd", "C:/x", "a/../../x", ""):
        with pytest.raises(FileOpError):
            safe_path(tmp_path, bad)


def test_file_put_get_text_encodings(tmp_path):
    file_put(tmp_path, {"path": "m/a.CATScript", "text": "' 中文\nSub CATMain()\n", "text_encoding": "utf-16"})
    raw = (tmp_path / "m" / "a.CATScript").read_bytes()
    assert raw.startswith(b"\xff\xfe") and raw.decode("utf-16").startswith("' 中文\r\n")
    file_put(tmp_path, {"path": "b.bin", "content_b64": base64.b64encode(b"\x00\x01").decode()})
    got = file_get(tmp_path, {"path": "b.bin"})
    assert got["exists"] and base64.b64decode(got["content_b64"]) == b"\x00\x01"
    assert file_get(tmp_path, {"path": "missing"}) == {"exists": False}


def test_config_env_overrides(tmp_path, monkeypatch):
    p = tmp_path / "bridge.toml"
    p.write_text(f'server_url = "ws://x/ws/bridge"\ntoken = "t"\nworkdir = "{tmp_path.as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("KBE_BRIDGE_CONSENT", "auto")
    monkeypatch.setenv("KBE_BRIDGE_FAKE_CATIA", "1")
    cfg = BridgeConfig.load(p)
    assert cfg.token == "t" and cfg.consent == "auto" and cfg.fake_catia
    assert cfg.mcp_cmd()[-1] == "fake-mcp"
    env = cfg.mcp_env()
    assert env["CATIA_MCP_SAFETY"] == "macro" and env["CATIA_MCP_START_CATIA"] == "0"


def test_simulator_speaks_mcp(tmp_path):
    sim = Sim(tmp_path)
    init = handle(sim, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["serverInfo"]["name"].startswith("catia-mcp")
    assert handle(sim, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    r = handle(
        sim,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "catia_batch", "arguments": {"steps": [{"tool": "catia_new_part"}]}},
        },
    )
    assert r["result"]["structuredContent"]["ok"]
    r = handle(sim, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "catia_close_document"}})
    assert r["result"]["isError"]
    assert json.loads(
        handle(sim, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "catia_list_documents"}})["result"][
            "content"
        ][0]["text"]
    )


async def test_fake_compiler_and_simulated_program(tmp_path):
    from kbe_bridge.builder import Toolchain, build, discover

    tc = Toolchain(csc="fake", vbc="fake", kind="fake")
    files = {
        "KbeRuntime.cs": "",
        "KbeLib.cs": "",
        "KbeEntry.cs": "",
        "KbeTool.cs": "public static class KbeTool { public static void Run() { Kbe.AddPiont(); } }",
    }
    r = await build(tmp_path, tc, {"language": "csharp", "out_dir": "b", "files": files})
    assert not r["ok"] and "CS0117" in r["output"] and "AddPiont" in r["output"]
    files["KbeTool.cs"] = (
        "public static class KbeTool { public static void Run() { dynamic part = Kbe.ActivePart(); "
        'dynamic g = Kbe.GetOrCreateGeoSet(part, "S"); for (int i = 1; i <= 2; i++) '
        '{ Kbe.AddPoint(part, g, i, 0, 0, "P" + i); } Kbe.Result("PointCount", n); } }'
    )
    r = await build(tmp_path, tc, {"language": "csharp", "out_dir": "b", "files": files})
    assert r["ok"] and r["exe"] == "b/bin/KbeTool.exe"

    sim = Sim(tmp_path)
    sim.catia_new_part()
    out = sim.catia_run_program("b/bin/KbeTool.exe", ["{log}", "Count=4"], "b/run.log")
    assert out["ok"] and "RESULT PointCount=4" in out["log"]
    assert sim.active["sets"]["S"] == ["P1", "P2", "P3", "P4"]
    # the parameter dialog: a test run never shows it; KBE_Cancel=1 is the user pressing Cancel
    files["KbeTool.cs"] = files["KbeTool.cs"].replace(
        "Run() {", 'Run() { Kbe.Field("Count", "点数", "5"); if (!Kbe.ShowForm("批量创建点")) return; ', 1
    )
    assert (await build(tmp_path, tc, {"language": "csharp", "out_dir": "b", "files": files}))["ok"]
    out = sim.catia_run_program("b/bin/KbeTool.exe", ["{log}", "Count=1;KBE_Cancel=1"], "b/run.log")
    assert out["ok"] and "CANCELLED" in out["log"] and len(sim.active["sets"]["S"]) == 4
    out = sim.catia_run_program("b/bin/KbeTool.exe", ["{log}", "Count=1"], "b/run.log")
    assert "FORM 批量创建点" in out["log"] and len(sim.active["sets"]["S"]) == 5
    with pytest.raises(FileOpError):
        await build(tmp_path, tc, {"language": "csharp", "out_dir": "../escape", "files": files})
    assert discover("fake").capabilities()["compiler"] == "fake"
    assert discover("auto", fake=True).capabilities()["csharp"]


GEN_TOOL = '''from ..registry import tool


@tool("gsd", tier="read")
def catia_count_geoset_elements(s, geoset: str) -> dict:
    """Count the elements of a geometrical set."""
    hb = s.find(s.part_doc()[1], geoset)
    return {"count": hb.HybridShapes.Count}
'''


async def test_dev_tools_restart_catia_mcp_with_the_module(tmp_path, monkeypatch):
    from kbe_bridge import fake_mcp
    from kbe_bridge.relay import Bridge

    cfg = BridgeConfig(server_url="ws://x", token="t", workdir=tmp_path, fake_catia=True)
    bridge = Bridge(cfg)
    envs: list[dict] = []

    async def fake_start():
        envs.append(cfg.mcp_env(None, str(bridge.dev_dir) if bridge.dev_tools else None))

    async def noop():
        return None

    monkeypatch.setattr(bridge, "start_mcp", fake_start)
    monkeypatch.setattr(bridge, "stop_mcp", noop)
    with pytest.raises(FileOpError):
        await bridge.load_dev_tools({"../evil": "x"})
    assert await bridge.load_dev_tools({"gen_req7": GEN_TOOL}) == {"modules": ["gen_req7"]}
    assert (tmp_path / "kbe_dev_tools" / "gen_req7.py").read_text(encoding="utf-8") == GEN_TOOL
    assert envs[-1]["CATIA_MCP_EXTRA_TOOLS"] == str(tmp_path / "kbe_dev_tools")

    # the simulator registers the tool from the source and answers the geometrical-set pattern
    monkeypatch.setattr(fake_mcp, "TOOLS", dict(fake_mcp.TOOLS))
    monkeypatch.setattr(fake_mcp, "META", dict(fake_mcp.META))
    monkeypatch.setattr(fake_mcp, "EXTRA", {})
    fake_mcp.load_extra(envs[-1]["CATIA_MCP_EXTRA_TOOLS"])
    sim = Sim(tmp_path)
    listed = handle(sim, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    spec = next(t for t in listed if t["name"] == "catia_count_geoset_elements")
    assert spec["_meta"]["catia-mcp/tier"] == "read"
    sim.catia_new_part()
    for i in range(3):
        sim.catia_gsd_point(i, 0, 0, geo_set="Pts")

    def call(args):
        msg = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": spec["name"], "arguments": args}}
        return handle(sim, msg)["result"]

    assert call({"geoset": "Pts"})["structuredContent"]["count"] == 3
    assert call({"geoset": "Nope"})["isError"]

    assert await bridge.load_dev_tools({}) == {"modules": []}
    assert not (tmp_path / "kbe_dev_tools").exists() and "CATIA_MCP_EXTRA_TOOLS" not in envs[-1]


def test_relative_workdir_is_next_to_the_config(tmp_path):
    conf = tmp_path / "KBE-Bridge" / "bridge.toml"
    conf.parent.mkdir()
    conf.write_text('server_url = "ws://x/ws/bridge"\ntoken = "t"\nworkdir = "work"\n', encoding="utf-8")
    assert BridgeConfig.load(conf).workdir == (conf.parent / "work").resolve()
    # catia-mcp packages stay in the install folder as well (C: user profiles may be locked down)
    assert BridgeConfig.load(conf).packages_dir == (conf.parent / "mcp_packages").resolve()


def test_doctor_reports_catia_and_process(tmp_path, capsys):
    import json

    from kbe_bridge.__main__ import main

    conf = tmp_path / "bridge.toml"
    conf.write_text('server_url = "ws://x/ws/bridge"\ntoken = "t"\nworkdir = "work"\n', encoding="utf-8")
    main(["doctor", "--config", str(conf)])
    out = json.loads(capsys.readouterr().out)
    assert out["packages_dir"] == str((tmp_path / "mcp_packages").resolve())
    assert out["process"]["pid"] and out["catia"]["ok"] is False  # no CATIA (nor pywin32) here


def test_consent_answers_say_whether_the_dialog_timed_out():
    import asyncio

    from kbe_bridge.consent import ask

    assert asyncio.run(ask("auto", "t", "s", 1)) == {"approved": True, "timed_out": False}
    assert asyncio.run(ask("deny", "t", "s", 1)) == {"approved": False, "timed_out": False}
