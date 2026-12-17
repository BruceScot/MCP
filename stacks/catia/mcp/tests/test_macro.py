import pytest

from catia_mcp.config import Config
from catia_mcp.core.errors import SafetyError
from catia_mcp.server import exposed_specs

from .conftest import call


@pytest.fixture
def ws(s, tmp_path):
    s.cfg.workdir = tmp_path
    s.cfg.safety = "macro"
    return tmp_path


def test_macro_tier_sits_between_write_and_dangerous(tools):
    write = {t.name for t in exposed_specs(Config(safety="write"))}
    macro = {t.name for t in exposed_specs(Config(safety="macro"))}
    assert "catia_run_macro" not in write
    assert "catia_run_macro" in macro and "catia_pad" in macro
    assert "catia_run_vbscript" not in macro


def test_run_macro_file_returns_result_and_log(tools, s, app, ws):
    (ws / "runs").mkdir()
    (ws / "runs" / "kbe.CATScript").write_text("Sub CATMain()\nEnd Sub\n")
    r = call(tools, s, "catia_run_macro", path="runs/kbe.CATScript", args=["{log}", "x"], log_path="runs/kbe.log")
    assert r["ok"] is True and r["result"] == "done"
    assert r["log"].startswith("ran kbe.CATScript:CATMain")
    lib, lib_type, program, fn, args = app.SystemService.executed[-1]
    assert lib == str(ws / "runs") and lib_type == 1 and program == "kbe.CATScript"
    assert args == [str(ws / "runs" / "kbe.log"), "x"]


def test_run_macro_reports_failure_as_data(tools, s, ws):
    (ws / "fail.CATScript").write_text("x")
    r = call(tools, s, "catia_run_macro", path="fail.CATScript")
    assert r["ok"] is False and "line 3" in r["error"]


def test_run_macro_guards(tools, s, ws):
    (ws / "a.txt").write_text("x")
    (ws / "p.catvba").write_text("x")
    with pytest.raises(SafetyError):
        call(tools, s, "catia_run_macro", path="a.txt")
    with pytest.raises(SafetyError):
        call(tools, s, "catia_run_macro", path="p.catvba", library_type="vba_project")
    with pytest.raises(SafetyError):
        call(tools, s, "catia_run_macro", path="../outside.CATScript")
    (ws / "old.log").write_text("x")
    (ws / "m.CATScript").write_text("x")
    with pytest.raises(SafetyError):  # log must be fresh
        call(tools, s, "catia_run_macro", path="m.CATScript", log_path="old.log")
    r = call(tools, s, "catia_run_macro", path="p.catvba", library_type="vba_project", module="Mod1")
    assert r["ok"] is True


def test_run_program(tools, s, ws, monkeypatch):
    import subprocess

    (ws / "bin").mkdir()
    (ws / "bin" / "tool.exe").write_bytes(b"MZ")
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["input"] = cmd, kw.get("input")
        with open(cmd[-2], "w", encoding="utf-8") as f:
            f.write("START\nEND OK\n")
        return subprocess.CompletedProcess(cmd, 0, b"hi", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    r = call(tools, s, "catia_run_program", path="bin/tool.exe", args=["{log}", "a=1"], log_path="bin/run.log")
    assert r["ok"] and r["exit_code"] == 0 and "END OK" in r["log"]
    assert seen["cmd"][-2:] == [str(ws / "bin" / "run.log"), "a=1"]
    assert seen["input"] is None

    import base64  # a program compiled on the server goes to the loader on standard input

    r = call(
        tools,
        s,
        "catia_run_program",
        path="bin/tool.exe",
        args=["{log}", ""],
        log_path="bin/run2.log",
        stdin_b64=base64.b64encode(b"\x01\x02").decode(),
    )
    assert r["ok"] and seen["input"] == b"\x01\x02"

    def failing(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", failing)
    r = call(tools, s, "catia_run_program", path="bin/tool.exe", timeout_s=1)
    assert r["ok"] is False and "timed out" in r["error"]
    (ws / "x.bat").write_text("x")
    with pytest.raises(SafetyError):
        call(tools, s, "catia_run_program", path="x.bat")


def test_run_python_program(tools, s, ws, monkeypatch):
    import subprocess

    (ws / "kbe_test.py").write_text("print('x')", encoding="utf-8")
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("CATIA_MCP_PYTHON", "C:/Python312/python.exe")
    r = call(tools, s, "catia_run_program", path="kbe_test.py", args=["a=1"])
    assert r["ok"] and seen["cmd"][:3] == ["C:/Python312/python.exe", "-X", "utf8"]
    assert seen["cmd"][-2:] == [str(ws / "kbe_test.py"), "a=1"]

    monkeypatch.delenv("CATIA_MCP_PYTHON")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    r = call(tools, s, "catia_run_program", path="kbe_test.py")
    assert r["ok"] is False and "CATIA_MCP_PYTHON" in r["error"]
