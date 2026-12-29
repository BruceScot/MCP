"""Compile generated C# / VB.NET KBE programs on the user's PC.

Compilers, in order of preference (configurable with ``dotnet_compiler``):
  * Roslyn csc/vbc from Visual Studio or Build Tools (modern C#)
  * csc/vbc of the .NET Framework 4.x that ships with Windows (C# 5 / VB 11) - always present
  * mcs (Mono) on development hosts (non-Windows)
  * fake: a checking simulator used with the CATIA simulator when no compiler exists

Layout of a build (``out_dir`` inside the workdir):
  src/  KbeRuntime.cs KbeLib.cs KbeEntry.(cs|vb) KbeTool.(cs|vb)
  bin/  Kbe.Runtime.dll KbeTool.exe
Kbe.Runtime.dll is cached by content hash in <workdir>/.kbe_cache.
"""

from __future__ import annotations

import asyncio
import glob
import hashlib
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .files import safe_path

# Kbe.Runtime.dll: dynamic CATIA objects and the parameter dialog (Kbe.ShowForm)
RUNTIME_REFS = ["Microsoft.CSharp.dll", "System.Core.dll", "System.Windows.Forms.dll", "System.Drawing.dll"]


@dataclass
class Toolchain:
    csc: str | None = None
    vbc: str | None = None
    kind: str = "none"  # roslyn | framework | mono | fake | none
    csharp_version: str = "5"
    interop_dir: Path | None = None
    interop_libs: list[str] = field(default_factory=list)

    def capabilities(self) -> dict[str, Any]:
        return {
            "csharp": bool(self.csc),
            "vbnet": bool(self.vbc),
            "compiler": self.kind,
            "csharp_version": self.csharp_version,
            "interop": bool(self.interop_libs),
            "interop_libs": self.interop_libs,
            "memory_run": bool(self.csc),  # can build KbeLoader: programs compiled on the server run from memory
        }


def _first(paths: list[str]) -> str | None:
    for p in paths:
        hits = sorted(glob.glob(p), reverse=True)
        if hits:
            return hits[0]
    return None


def discover(setting: str = "auto", interop_dir: str | None = None, fake: bool = False) -> Toolchain:
    tc = Toolchain()
    if interop_dir:
        d = Path(interop_dir).expanduser()
        if d.is_dir():
            tc.interop_dir = d
            tc.interop_libs = sorted(p.stem for p in d.glob("*.dll"))
    if setting == "fake":
        tc.csc = tc.vbc = "fake"
        tc.kind = "fake"
        return tc
    if setting not in ("auto", ""):
        p = Path(setting)
        tc.csc = str(p) if p.name.lower().startswith(("csc", "mcs")) else None
        tc.vbc = str(p.with_name("vbc.exe")) if p.with_name("vbc.exe").exists() else None
        tc.kind = "mono" if p.name.startswith("mcs") else ("framework" if "Microsoft.NET" in str(p) else "roslyn")
        tc.csharp_version = "5" if tc.kind == "framework" else "7.3"
        return tc
    if sys.platform == "win32":  # pragma: no cover - Windows paths
        roots = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ]
        roslyn = [rf"{r}\Microsoft Visual Studio\*\*\MSBuild\Current\Bin\Roslyn\csc.exe" for r in roots]
        csc = _first(roslyn)
        if csc:
            tc.csc, tc.kind, tc.csharp_version = csc, "roslyn", "7.3"
            vbc = Path(csc).with_name("vbc.exe")
            tc.vbc = str(vbc) if vbc.exists() else None
        else:
            win = os.environ.get("WINDIR", r"C:\Windows")
            fw = _first([rf"{win}\Microsoft.NET\Framework64\v4.0.30319", rf"{win}\Microsoft.NET\Framework\v4.0.30319"])
            if fw and Path(fw, "csc.exe").exists():
                tc.csc, tc.kind, tc.csharp_version = str(Path(fw, "csc.exe")), "framework", "5"
                tc.vbc = str(Path(fw, "vbc.exe")) if Path(fw, "vbc.exe").exists() else None
    else:
        mcs = shutil.which("mcs")
        if mcs:
            tc.csc, tc.kind, tc.csharp_version = mcs, "mono", "7"
            tc.vbc = shutil.which("vbnc")
    if fake:  # with the CATIA simulator, a missing compiler is simulated too
        if not tc.csc:
            tc.csc, tc.kind = "fake", "fake"
        if not tc.vbc:
            tc.vbc = "fake"
    return tc


async def _run(cmd: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 1, f"compiler timed out after {timeout:.0f}s"
    text = out.decode("utf-8", "replace")
    if "\ufffd" in text and sys.platform == "win32":  # pragma: no cover - framework csc prints in the OEM code page
        import locale

        text = out.decode(locale.getpreferredencoding(False), "replace")
    return proc.returncode or 0, text


def _args(tc: Toolchain, compiler: str, target: str, out: Path, refs: list[str], sources: list[Path]) -> list[str]:
    cmd = [compiler, f"-target:{target}", f"-out:{out}"]
    if tc.kind in ("framework", "roslyn"):
        cmd.insert(1, "-nologo")
        cmd.append("-utf8output")
    cmd += [f"-r:{r}" for r in refs] + [str(s) for s in sources]
    return cmd


async def build(workdir: Path, tc: Toolchain, args: dict[str, Any], timeout: float = 180) -> dict[str, Any]:
    language = args.get("language", "csharp")
    out = safe_path(workdir, args.get("out_dir", ""))
    assembly = args.get("assembly", "KbeTool")
    files: dict[str, str] = args.get("files") or {}
    src, bin_ = out / "src", out / "bin"
    src.mkdir(parents=True, exist_ok=True)
    bin_.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        if "/" in name or "\\" in name:
            raise ValueError(f"bad source name {name!r}")
        (src / name).write_text(text, encoding="utf-8-sig")  # BOM: framework csc otherwise reads ANSI
    compiler = tc.vbc if language == "vbnet" else tc.csc
    started = time.monotonic()
    result: dict[str, Any] = {
        "ok": False,
        "compiler": tc.kind,
        "language": language,
        "exe": str((bin_ / f"{assembly}.exe").relative_to(workdir)).replace("\\", "/"),
    }
    if not compiler:
        result["error"] = f"no {language} compiler on this node"
        return result
    if compiler == "fake":
        result["compiler"] = "fake"
        return fake_build(src, bin_, assembly, language, result, started)

    # 1. runtime dll (cached by content + compiler)
    rt_sources = [src / "KbeRuntime.cs", src / "KbeLib.cs"]
    key = hashlib.sha256((tc.csc or "").encode() + b"".join(p.read_bytes() for p in rt_sources)).hexdigest()[:16]
    cache = workdir / ".kbe_cache" / key
    rt_dll = cache / "Kbe.Runtime.dll"
    result["runtime_ok"] = True
    if not rt_dll.exists():
        cache.mkdir(parents=True, exist_ok=True)
        code, text = await _run(_args(tc, tc.csc, "library", rt_dll, RUNTIME_REFS, rt_sources), src, timeout)
        if code != 0 or not rt_dll.exists():
            result.update(runtime_ok=False, runtime_output=text[-60000:], error="Kbe.Runtime.dll failed to compile")
            return result
    shutil.copy2(rt_dll, bin_ / "Kbe.Runtime.dll")

    # 2. the tool
    ext = "vb" if language == "vbnet" else "cs"
    refs = [str(bin_ / "Kbe.Runtime.dll"), "System.Core.dll"]
    if language == "csharp":
        refs.append("Microsoft.CSharp.dll")
    if tc.interop_dir:
        refs += [str(p) for p in sorted(tc.interop_dir.glob("*.dll"))]
        for p in tc.interop_dir.glob("*.dll"):  # interop assemblies must sit next to the exe at run time
            shutil.copy2(p, bin_ / p.name)
    cmd = _args(tc, compiler, "exe", bin_ / f"{assembly}.exe", refs, [src / f"KbeEntry.{ext}", src / f"{assembly}.{ext}"])
    if language == "vbnet" and tc.kind != "mono":
        cmd.insert(1, "-optionstrict-")
    code, text = await _run(cmd, src, timeout)
    result.update(
        ok=code == 0 and (bin_ / f"{assembly}.exe").exists(),
        output=text[-60000:],
        duration_s=round(time.monotonic() - started, 2),
    )
    return result


# ------------------------------------------------------------------ simulator
_FAKE_LIB = {
    "Step",
    "Log",
    "Result",
    "Message",
    "Fail",
    "Arg",
    "ToNumber",
    "Catia",
    "ActivePart",
    "FindGeoSet",
    "GetOrCreateGeoSet",
    "FindParam",
    "SetLength",
    "SetReal",
    "AddPoint",
    "AddLine",
    "Update",
    "Interactive",
    "CurrentStep",
    "Field",
    "ShowForm",
    "Ask",
    "Look",
    "Agent",
}


def fake_build(src: Path, bin_: Path, assembly: str, language: str, result: dict[str, Any], started: float) -> dict[str, Any]:
    """Checks a few things a compiler would and writes a stub exe (the CATIA simulator reads ../src)."""
    ext = "vb" if language == "vbnet" else "cs"
    user = src / f"{assembly}.{ext}"
    code = user.read_text(encoding="utf-8-sig")
    errors = []
    for n, line in enumerate(code.splitlines(), 1):
        for m in re.finditer(r"\bKbe\.(\w+)", line):
            if m.group(1) not in _FAKE_LIB:
                errors.append(
                    f"{user.name}({n},{m.start() + 1}): error CS0117: 'Kbe' does not contain a definition for '{m.group(1)}'"
                )
        if language == "csharp" and re.search(r"\bint\s+\w+\s*=\s*Kbe\.ToNumber\(", line):
            errors.append(
                f"{user.name}({n},9): error CS0266: Cannot implicitly convert type 'double' to 'int'. "
                "An explicit conversion exists (are you missing a cast?)"
            )
    if language == "csharp" and code.count("{") != code.count("}"):
        errors.append(f"{user.name}({len(code.splitlines())},1): error CS1513: }} expected")
    result["runtime_ok"] = True
    result["output"] = "\n".join(errors)
    result["duration_s"] = round(time.monotonic() - started, 2)
    if not errors:
        (bin_ / f"{assembly}.exe").write_bytes(b"MZ-KBE-SIMULATED\n")
        (bin_ / "Kbe.Runtime.dll").write_bytes(b"MZ-KBE-SIMULATED\n")
    result["ok"] = not errors
    return result


async def build_loader(workdir: Path, tc: Toolchain, args: dict[str, Any], timeout: float = 120) -> dict[str, Any]:
    """Compile the platform's program loader (once per version). Programs compiled on the server are given to it on
    standard input and run from memory: their code is never written to this PC."""
    source: str = args["source"]
    key = hashlib.sha256(f"{tc.kind}:{tc.csc}".encode() + source.encode("utf-8")).hexdigest()[:16]
    folder = workdir / ".kbe_cache" / f"loader-{key}"
    exe = folder / "KbeLoader.exe"
    result: dict[str, Any] = {"ok": True, "path": str(exe.relative_to(workdir)).replace("\\", "/")}
    if exe.exists():
        return result | {"cached": True}
    if not tc.csc:
        return {"ok": False, "output": "no C# compiler on this PC (.NET Framework 4.x)"}
    folder.mkdir(parents=True, exist_ok=True)
    if tc.kind == "fake":
        exe.write_bytes(b"MZ-KBE-SIMULATED\n")
        return result
    src = folder / "KbeLoader.cs"
    src.write_text(source, encoding="utf-8-sig")
    tmp = folder / "KbeLoader.tmp.exe"
    code, text = await _run(_args(tc, tc.csc, "exe", tmp, [], [src]), folder, timeout)
    if code != 0 or not tmp.exists():
        return {"ok": False, "output": text[-4000:]}
    tmp.replace(exe)  # only a complete loader is ever cached
    return result


async def gen_interop(catia_win_b64: str, out_dir: str, tlbimp: str | None = None) -> list[str]:  # pragma: no cover
    """Generate CATIA interop assemblies with TlbImp (Windows SDK) from <win_b64>/code/bin/*.tlb."""
    tool = tlbimp or _first(
        [
            r"C:\Program Files (x86)\Microsoft SDKs\Windows\v10.0A\bin\NETFX 4.8* Tools\x64\TlbImp.exe",
            r"C:\Program Files (x86)\Microsoft SDKs\Windows\v*\bin\NETFX 4.* Tools\x64\TlbImp.exe",
        ]
    )
    if not tool:
        raise SystemExit("TlbImp.exe not found: install the Windows SDK (.NET Framework 4.8 developer tools) or pass --tlbimp")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for tlb in sorted(Path(catia_win_b64, "code", "bin").glob("*.tlb")):
        code, text = await _run([tool, str(tlb), f"/out:{out / (tlb.stem + '.dll')}", "/nologo", "/silent"], out, 300)
        if code == 0:
            made.append(tlb.stem)
        else:
            print(f"skip {tlb.name}: {text.strip()[:200]}")
    return made
