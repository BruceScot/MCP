"""Compile generated Teamcenter Java KBE programs (javac + the Teamcenter SOA client jars) on a Teamcenter node.

Layout of a build (``out_dir`` inside the workdir, which is also teamcenter-mcp's TC_MCP_WORKDIR):
  src/      Kbe.java KbeMain.java KbeTool.java
  classes/  compiled classes, run by teamcenter-mcp's tc_run_program
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .files import safe_path


@dataclass
class JavaToolchain:
    javac: str | None = None
    soa_libs: Path | None = None
    release: str = "11"

    def capabilities(self) -> dict[str, Any]:
        ok = bool(self.javac and self.soa_libs)
        return {"tcjava": ok, "javac": self.javac, "soa_libs": bool(self.soa_libs), "java_version": self.release}


def discover_java(javac: str = "auto", soa_libs: str | Path | None = None, release: str = "11") -> JavaToolchain:
    tc = JavaToolchain(release=str(release))
    if javac in ("auto", ""):
        home = os.environ.get("JAVA_HOME")
        cand = Path(home, "bin", "javac.exe" if os.name == "nt" else "javac") if home else None
        tc.javac = str(cand) if cand and cand.exists() else shutil.which("javac")
    else:
        tc.javac = javac
    if soa_libs and Path(soa_libs).is_dir():
        tc.soa_libs = Path(soa_libs)
    return tc


async def _run(cmd: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS")}  # no banner noise
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 1, f"javac timed out after {timeout:.0f}s"
    return proc.returncode or 0, out.decode("utf-8", "replace")


async def build_java(workdir: Path, tc: JavaToolchain, args: dict[str, Any], timeout: float = 180) -> dict[str, Any]:
    out = safe_path(workdir, args.get("out_dir", ""))
    files: dict[str, str] = args.get("files") or {}
    src, classes = out / "src", out / "classes"
    src.mkdir(parents=True, exist_ok=True)
    classes.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        if "/" in name or "\\" in name or not name.endswith(".java"):
            raise ValueError(f"bad source name {name!r}")
        (src / name).write_text(text, encoding="utf-8")
    result: dict[str, Any] = {
        "ok": False,
        "compiler": "javac",
        "language": "tcjava",
        "classes": str(classes.relative_to(workdir)).replace("\\", "/"),
    }
    if not tc.javac:
        result["error"] = "no javac (JDK 11+) on this node"
        return result
    if not tc.soa_libs:
        result["error"] = "soa_libs is not set in the bridge config (folder with the Teamcenter SOA client jars)"
        return result
    started = time.monotonic()
    cmd = [tc.javac, "-encoding", "UTF-8", "--release", tc.release, "-Xmaxerrs", "50", "-nowarn"]
    cmd += ["-cp", str(tc.soa_libs / "*"), "-d", str(classes)] + [str(src / n) for n in sorted(files)]
    code, text = await _run(cmd, src, timeout)
    text = re.sub(r"^Note: .*\n?", "", text, flags=re.M)  # deprecation notes are not issues
    result.update(ok=code == 0, output=text[-8000:], duration_s=round(time.monotonic() - started, 2))
    return result
