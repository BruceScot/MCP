"""Compile C# / VB.NET KBE programs on the server, so that no source code reaches the user's PC.

The result is a payload for the node's KbeLoader.exe (compiled there once from a stack asset): the loader reads
``[len][Kbe.Runtime.dll][len][KbeTool.exe]`` from its standard input and runs the tool from memory; catia-mcp's
``catia_run_program`` passes the payload (``stdin_b64``). Nothing of the tool is written on the PC.

Compiler (setting ``dotnet_compiler``):
  * auto - the .NET Framework 4.x csc / vbc that ships with Windows (C# 5); elsewhere: compile on the node
  * node - always on the node (KBE Bridge), as before
  * fake - a checking simulator for tests with the CATIA simulator (the payload carries the source for it)
  * a path to csc.exe / mcs
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import locale
import os
import re
import shutil
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Kbe.Runtime.dll: dynamic CATIA objects and the dialogs (the same references as on the node)
RUNTIME_REFS = ["Microsoft.CSharp.dll", "System.Core.dll", "System.Windows.Forms.dll", "System.Drawing.dll"]
SIMULATED = b"KBE-SIMULATED-PROGRAM\n"  # fake payload: this marker, then the tool's source (for the CATIA simulator)


@dataclass
class Compiler:
    kind: str  # framework | mono | fake
    csc: str
    vbc: str | None = None

    def can(self, language: str) -> bool:
        return bool(self.vbc if language == "vbnet" else self.csc)


def discover(setting: str = "auto") -> Compiler | None:
    """The server's compiler, or None: programs are then compiled on the node."""
    setting = (setting or "auto").strip()
    if setting == "node":
        return None
    if setting == "fake":
        return Compiler("fake", "fake", "fake")
    if setting != "auto":
        p = Path(setting)
        vbc = p.with_name("vbc.exe")
        return Compiler("mono" if p.name.lower().startswith("mcs") else "framework", str(p), str(vbc) if vbc.exists() else None)
    if os.name != "nt":
        return None
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for fw in ("Framework64", "Framework"):
        d = Path(windir, "Microsoft.NET", fw, "v4.0.30319")
        if (d / "csc.exe").exists():
            return Compiler("framework", str(d / "csc.exe"), str(d / "vbc.exe") if (d / "vbc.exe").exists() else None)
    return None


def payload(runtime: bytes, tool: bytes) -> str:
    return base64.b64encode(struct.pack("<i", len(runtime)) + runtime + struct.pack("<i", len(tool)) + tool).decode()


def unpack(program_b64: str) -> tuple[bytes, bytes]:
    """(Kbe.Runtime.dll, tool exe) from a payload; simulated programs give stub files."""
    data = base64.b64decode(program_b64)
    if data.startswith(SIMULATED):
        return b"MZ-KBE-SIMULATED\n", b"MZ-KBE-SIMULATED\n"
    n = struct.unpack_from("<i", data)[0]
    return data[4 : 4 + n], data[8 + n :]


async def build(
    compiler: Compiler, files: dict[str, str], language: str, assembly: str, cache: Path, timeout: float = 180
) -> dict[str, Any]:
    """Like the node's build result (ok, output, runtime_ok, compiler, ...), plus ``payload`` (base64) when ok."""
    started = time.monotonic()
    result: dict[str, Any] = {"ok": False, "compiler": compiler.kind, "language": language, "where": "server"}
    if not compiler.can(language):
        result["error"] = f"no {language} compiler on the server"
        return result
    ext = "vb" if language == "vbnet" else "cs"
    if compiler.kind == "fake":
        return _fake(files[f"{assembly}.{ext}"], language, assembly, result, started)
    with tempfile.TemporaryDirectory(prefix="kbe-build-") as tmp:
        src = Path(tmp)
        for name, text in files.items():
            if "/" in name or "\\" in name:
                raise ValueError(f"bad source name {name!r}")
            (src / name).write_text(text, encoding="utf-8-sig")  # BOM: framework csc otherwise reads ANSI
        # 1. runtime dll, cached by content and compiler (it only changes with the stack)
        rt_sources = [src / "KbeRuntime.cs", src / "KbeLib.cs"]
        key = hashlib.sha256(compiler.csc.encode() + b"".join(p.read_bytes() for p in rt_sources)).hexdigest()[:16]
        rt_dll = cache / key / "Kbe.Runtime.dll"
        result["runtime_ok"] = True
        if not rt_dll.exists():
            rt_dll.parent.mkdir(parents=True, exist_ok=True)
            tmp_dll = src / "Kbe.Runtime.dll"
            code, text = await _run(_args(compiler, compiler.csc, "library", tmp_dll, RUNTIME_REFS, rt_sources), src, timeout)
            if code != 0 or not tmp_dll.exists():
                result.update(runtime_ok=False, runtime_output=text[-60000:], error="Kbe.Runtime.dll failed to compile")
                return result
            shutil.copy2(tmp_dll, rt_dll)
        # 2. the tool, referencing the runtime
        refs = [str(rt_dll), "System.Core.dll"] + (["Microsoft.CSharp.dll"] if language == "csharp" else [])
        exe = src / f"{assembly}.exe"
        tool_compiler = compiler.vbc if language == "vbnet" else compiler.csc
        cmd = _args(compiler, tool_compiler, "exe", exe, refs, [src / f"KbeEntry.{ext}", src / f"{assembly}.{ext}"])
        if language == "vbnet" and compiler.kind != "mono":
            cmd.insert(1, "-optionstrict-")
        code, text = await _run(cmd, src, timeout)
        ok = code == 0 and exe.exists()
        result.update(ok=ok, output=text[-60000:], duration_s=round(time.monotonic() - started, 2))
        if ok:
            result["payload"] = payload(rt_dll.read_bytes(), exe.read_bytes())
    return result


def _args(c: Compiler, compiler: str, target: str, out: Path, refs: list[str], sources: list[Path]) -> list[str]:
    cmd = [compiler, f"-target:{target}", f"-out:{out}"]
    if c.kind == "framework":
        cmd[1:1] = ["-nologo"]
        cmd.append("-utf8output")
    elif c.kind == "mono":
        cmd[1:1] = ["-nologo", "-langversion:5"]  # what the framework compiler on the PCs accepts
    return cmd + [f"-r:{r}" for r in refs] + [str(s) for s in sources]


async def _run(cmd: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    flags = getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0)
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=flags
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 1, f"compiler timed out after {timeout:.0f}s"
    text = out.decode("utf-8", "replace")
    if "\ufffd" in text and os.name == "nt":  # the framework csc prints in the OEM code page
        text = out.decode(locale.getpreferredencoding(False), "replace")
    return proc.returncode or 0, text


# ------------------------------------------------------------------ simulator (tests with the CATIA simulator)
_FAKE_LIB = {
    "Step", "Log", "Result", "Message", "Fail", "Arg", "ToNumber", "Catia", "ActivePart", "FindGeoSet",
    "GetOrCreateGeoSet", "FindParam", "SetLength", "SetReal", "AddPoint", "AddLine", "Update", "Interactive",
    "CurrentStep", "Field", "ShowForm", "Ask", "Look", "Agent",
}  # fmt: skip


def _fake(code: str, language: str, assembly: str, result: dict[str, Any], started: float) -> dict[str, Any]:
    """The node's fake compiler, on the server: a few compiler checks; the payload carries the source."""
    name = f"{assembly}.{'vb' if language == 'vbnet' else 'cs'}"
    errors = []
    for n, line in enumerate(code.splitlines(), 1):
        for m in re.finditer(r"\bKbe\.(\w+)", line):
            if m.group(1) not in _FAKE_LIB:
                where = f"{name}({n},{m.start() + 1})"
                errors.append(f"{where}: error CS0117: 'Kbe' does not contain a definition for '{m.group(1)}'")
        if language == "csharp" and re.search(r"\bint\s+\w+\s*=\s*Kbe\.ToNumber\(", line):
            errors.append(
                f"{name}({n},9): error CS0266: Cannot implicitly convert type 'double' to 'int'. "
                "An explicit conversion exists (are you missing a cast?)"
            )
    if language == "csharp" and code.count("{") != code.count("}"):
        errors.append(f"{name}({len(code.splitlines())},1): error CS1513: }} expected")
    result.update(runtime_ok=True, output="\n".join(errors), ok=not errors, duration_s=round(time.monotonic() - started, 2))
    if not errors:
        result["payload"] = base64.b64encode(SIMULATED + code.encode("utf-8")).decode()
    return result
