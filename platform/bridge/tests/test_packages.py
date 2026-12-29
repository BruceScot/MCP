"""catia-mcp packages pushed by the platform: checks, activation, rollback, and catia-mcp running from one."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from kbe_bridge.config import BridgeConfig
from kbe_bridge.packages import PackageError, PackageStore, ext_suffix, http_base

CATIA_MCP = Path(__file__).resolve().parents[3] / "stacks" / "catia" / "mcp" / "src" / "catia_mcp"
EXTRA_TOOL = '''
from ..registry import tool


@tool("measure", tier="read")
def catia_demo_published(s) -> dict:
    """A tool added after the first release."""
    return {"ok": True}
'''


def make_package(tmp: Path, version: str, extra_tool: bool = False, tag: str = "source", tamper: bool = False):
    """A package like build_package.py --source-for-testing makes (optionally with one more tool)."""
    src = tmp / f"src-{version}" / "catia_mcp"
    shutil.copytree(CATIA_MCP, src, ignore=shutil.ignore_patterns("__pycache__"))
    if extra_tool:
        (src / "tools" / "demo_published.py").write_text(EXTRA_TOOL, encoding="utf-8")
        init = src / "tools" / "__init__.py"
        text = init.read_text(encoding="utf-8").replace("    batch,\n", "    batch,\n    demo_published,\n")
        init.write_text(text, encoding="utf-8")
    files = {p.relative_to(src.parent).as_posix(): p for p in sorted(src.rglob("*")) if p.is_file()}
    manifest = {
        "version": version,
        "ext_suffix": tag,
        "tools": [{"name": "catia_demo_published"}] if extra_tool else [],
        "files": {n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in files.items()},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for n, p in files.items():
            z.writestr(f"files/{n}", p.read_bytes() + (b"\n# changed" if tamper and n.endswith("server.py") else b""))
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def test_install_activate_rollback(tmp_path):
    store = PackageStore(tmp_path / "pkgs")
    assert store.current() is None
    d1, h1 = make_package(tmp_path, "1.0.0")
    with pytest.raises(PackageError, match="SHA-256"):
        store.install(d1, "0" * 64)
    e1 = store.install(d1, h1)
    store.activate(e1)
    assert store.current()["version"] == "1.0.0" and (Path(e1["dir"]) / "catia_mcp" / "server.py").is_file()
    d2, h2 = make_package(tmp_path, "1.1.0", extra_tool=True)
    e2 = store.install(d2, h2)
    store.activate(e2)
    assert store.current()["tools"] == ["catia_demo_published"]
    assert store.rollback()["version"] == "1.0.0" and store.current()["version"] == "1.0.0"
    assert store.rollback() is None and store.current() is None  # nothing older: back to no package


def test_rejects_tampered_or_foreign_packages(tmp_path):
    store = PackageStore(tmp_path / "pkgs")
    bad, h = make_package(tmp_path, "1.0.0", tamper=True)
    with pytest.raises(PackageError, match="server.py"):
        store.install(bad, h)
    other, h = make_package(tmp_path, "1.0.1", tag=".cp99-win_arm64.pyd")
    with pytest.raises(PackageError, match="cp99"):
        store.install(other, h)
    assert store.current() is None and not any(p.name.startswith("1.0.0") for p in (tmp_path / "pkgs").iterdir())


def test_http_base_and_package_use():
    assert http_base("ws://kbe:8080/ws/bridge") == "http://kbe:8080"
    assert http_base("wss://kbe.corp/ws/bridge") == "https://kbe.corp"
    assert BridgeConfig().uses_packages and not BridgeConfig(fake_catia=True).uses_packages
    assert not BridgeConfig(mcp_command=["x"]).uses_packages
    assert ext_suffix().endswith((".so", ".pyd"))


def test_catia_mcp_runs_from_the_package(tmp_path):
    """kbe-bridge mcp with KBE_MCP_PACKAGE serves the package's tools (here: one more than the installed one)."""
    store = PackageStore(tmp_path / "pkgs")
    data, h = make_package(tmp_path, "1.1.0", extra_tool=True)
    entry = store.install(data, h)
    lines = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    cfg = BridgeConfig(workdir=tmp_path / "work")
    env = cfg.mcp_env(entry["dir"]) | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    (tmp_path / "work").mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-m", "kbe_bridge", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path / "work",
    )
    replies = {}
    try:
        for x in lines:  # one at a time: closing stdin early would end the server before it answers
            proc.stdin.write(json.dumps(x) + "\n")
            proc.stdin.flush()
            if "id" in x:
                while x["id"] not in replies:
                    r = json.loads(proc.stdout.readline())
                    replies[r.get("id")] = r
    finally:
        proc.stdin.close()
        proc.wait(30)
    names = {t["name"] for t in replies[2]["result"]["tools"]}
    assert "catia_demo_published" in names and "catia_status" in names
    assert os.environ.get("KBE_MCP_PACKAGE") is None


def test_exe_bundles_everything_catia_mcp_imports():
    """kbe-bridge.exe does not contain catia-mcp, but must contain every module the compiled catia-mcp imports."""
    import ast

    def imports(tree):
        out = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                out |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                out.add(n.module)
        return out

    needed = set()
    for p in CATIA_MCP.rglob("*.py"):
        needed |= imports(ast.parse(p.read_text(encoding="utf-8")))
    entry = Path(__file__).resolve().parents[1] / "pyinstaller_entry.py"
    bundled = imports(ast.parse(entry.read_text(encoding="utf-8")))
    # SDK-version alternatives: collected with --collect-submodules mcp
    needed = {m for m in needed if not m.startswith(("catia_mcp", "__future__", "mcp."))}
    missing = sorted(needed - bundled)
    assert not missing, f"add to pyinstaller_entry._bundled_for_catia_mcp: {missing}"


def test_catia_mcp_is_told_its_package_version(tmp_path):
    """Designer 12-25: after installing 0.1.34 catia-mcp printed its source version 0.1.3."""
    cfg = BridgeConfig(workdir=tmp_path / "work")
    env = cfg.mcp_env(str(tmp_path / "pkg"), None, "0.1.34")
    assert env["KBE_MCP_PACKAGE"] == str(tmp_path / "pkg") and env["KBE_MCP_PACKAGE_VERSION"] == "0.1.34"
    assert "KBE_MCP_PACKAGE_VERSION" not in cfg.mcp_env()  # no package: nothing to tell
