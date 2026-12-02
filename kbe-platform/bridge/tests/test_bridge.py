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
    with pytest.raises(FileOpError):
        await build(tmp_path, tc, {"language": "csharp", "out_dir": "../escape", "files": files})
    assert discover("fake").capabilities()["compiler"] == "fake"
    assert discover("auto", fake=True).capabilities()["csharp"]
