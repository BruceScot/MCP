"""catia_run_macro / catia_run_program: run KBE macros (CATScript, catvbs, VBA projects) and compiled programs.

Unlike ``catia_run_vbscript`` (inline code, ``dangerous`` tier) the code to run
must already be a file inside ``CATIA_MCP_WORKDIR``; the tool only needs the
``macro`` tier. It is meant for platforms that generate and test KBE macros:
failures are returned as structured data (``ok: false``) instead of an error, so
the caller gets the CATIA error text and the macro's own log in one result.
"""

from __future__ import annotations

import base64
import os
import time
from typing import Annotated, Literal, Optional

from pydantic import Field

from ..core import enums
from ..core.com import describe_exception
from ..core.errors import SafetyError
from ..core.session import Session
from ..registry import tool

FILE_EXTS = (".catscript", ".catvbs")
VBA_EXTS = (".catvba",)
LOG_PLACEHOLDER = "{log}"
MAX_LOG_CHARS = 400000


def _read_log(path) -> Optional[str]:
    if path is None or not path.exists():
        return None
    for enc in ("utf-8-sig", "utf-16", "gbk", "latin-1"):
        try:
            text = path.read_text(encoding=enc)
            break
        except (UnicodeError, ValueError):
            continue
    else:  # pragma: no cover - latin-1 always decodes
        return None
    if len(text) > MAX_LOG_CHARS:
        text = "...(truncated)...\n" + text[-MAX_LOG_CHARS:]
    return text


@tool("script", tier="macro", destructive=True)
def catia_run_macro(
    s: Session,
    path: Annotated[
        str,
        Field(
            description="Macro file inside CATIA_MCP_WORKDIR: a .CATScript / .catvbs file, "
            "or a .catvba project (with library_type='vba_project')."
        ),
    ],
    function: Annotated[str, Field(min_length=1, description="Entry function or Sub to call.")] = "CATMain",
    args: Annotated[
        list[str],
        Field(
            description=f"String arguments passed to the entry function. '{LOG_PLACEHOLDER}' is replaced "
            "by the resolved log_path."
        ),
    ] = [],  # noqa: B006 - pydantic copies defaults
    library_type: Annotated[
        Literal["file", "vba_project"], Field(description="'file' for .CATScript/.catvbs, 'vba_project' for .catvba.")
    ] = "file",
    module: Annotated[Optional[str], Field(description="VBA module name (vba_project only).")] = None,
    log_path: Annotated[
        Optional[str],
        Field(
            description="Log file the macro writes (inside the workdir, must not exist yet). "
            "Its content is returned after the run."
        ),
    ] = None,
) -> dict:
    """Run a macro file in CATIA (needs CATIA_MCP_SAFETY=macro or higher) and return its result and log.

    Never raises for errors inside the macro: returns ok=false with the CATIA error description.
    """
    p = s.check_path(path, for_write=False)
    ext = p.suffix.lower()
    if library_type == "file":
        if ext not in FILE_EXTS:
            raise SafetyError(f"{p.name}: expected one of {FILE_EXTS} for library_type='file'.")
        library, lib_type, program = str(p.parent), enums.SCRIPT_LIB_DIRECTORY, p.name
    else:
        if ext not in VBA_EXTS:
            raise SafetyError(f"{p.name}: expected a .catvba project for library_type='vba_project'.")
        if not module:
            raise SafetyError("library_type='vba_project' needs 'module' (the VBA module name).")
        library, lib_type, program = str(p), enums.SCRIPT_LIB_VBA_PROJECT, module

    log_file = s.check_path(log_path, for_write=True) if log_path else None
    call_args = [str(log_file) if a == LOG_PLACEHOLDER and log_file else a for a in args]

    started = time.monotonic()
    out: dict = {"macro": str(p), "function": function}
    try:
        result = s.app.SystemService.ExecuteScript(library, lib_type, program, function, call_args)
        out["ok"] = True
        out["result"] = None if result is None else str(result)
    except Exception as exc:  # noqa: BLE001 - the caller needs the error text, not an exception
        out["ok"] = False
        out["error"] = describe_exception(exc)
    out["duration_s"] = round(time.monotonic() - started, 3)
    if log_file is not None:
        out["log_path"] = str(log_file)
        out["log"] = _read_log(log_file)
    return out


PROGRAM_EXTS = (".exe", ".py")


@tool("script", tier="macro", destructive=True, com=False)
def catia_run_program(
    s: Session,
    path: Annotated[
        str,
        Field(description="KBE program inside CATIA_MCP_WORKDIR: compiled .exe, or a .py Automation script (pywin32)."),
    ],
    args: Annotated[
        list[str],
        Field(description=f"Command-line arguments. '{LOG_PLACEHOLDER}' is replaced by the resolved log_path."),
    ] = [],  # noqa: B006 - pydantic copies defaults
    log_path: Annotated[
        Optional[str],
        Field(
            description="Log file the program writes (inside the workdir, must not exist yet). Returned after the run."
        ),
    ] = None,
    timeout_s: Annotated[float, Field(gt=0, le=3600, description="Kill the program after this many seconds.")] = 600,
    stdin_b64: Annotated[
        Optional[str],
        Field(
            description="Base64 bytes given to the program on standard input (the KBE loader reads the program "
            "compiled on the server from it, so the program is never written to disk)."
        ),
    ] = None,
    env: Annotated[
        dict[str, str],
        Field(description="Extra environment variables for the program; only names starting with KBE_."),
    ] = {},  # noqa: B006 - pydantic copies defaults
) -> dict:
    """Run a KBE program (C#/VB.NET .exe or Python .py Automation client) against this CATIA; return exit code and log.

    The program attaches to the running CATIA itself (GetActiveObject), so other tools stay usable while it runs.
    Needs CATIA_MCP_SAFETY=macro or higher.
    .py scripts run with CATIA_MCP_PYTHON, else this Python (not in the frozen package); they need pywin32.
    Never raises for failures of the program: returns ok=false with exit code, output and log.
    """
    import subprocess
    import sys

    bad = [k for k in env if not k.startswith("KBE_")]
    if bad:
        raise SafetyError(f"env: only KBE_* variables can be set, not {bad}.")
    p = s.check_path(path, for_write=False)
    if p.suffix.lower() not in PROGRAM_EXTS:
        raise SafetyError(f"{p.name}: only {PROGRAM_EXTS} programs can be run.")
    log_file = s.check_path(log_path, for_write=True) if log_path else None
    call_args = [str(log_file) if a == LOG_PLACEHOLDER and log_file else a for a in args]
    cmd = [str(p), *call_args]
    started = time.monotonic()
    out: dict = {"program": str(p)}
    if p.suffix.lower() == ".py":
        python = os.environ.get("CATIA_MCP_PYTHON") or ("" if getattr(sys, "frozen", False) else sys.executable)
        if not python:
            out.update(
                ok=False,
                error="cannot start program: no Python for .py scripts (set CATIA_MCP_PYTHON to a "
                "python.exe with pywin32)",
                duration_s=0.0,
            )
            return out
        cmd = [python, "-X", "utf8", *cmd]
    elif sys.platform != "win32":  # pragma: no cover - development hosts run .NET programs through mono
        cmd = ["mono", *cmd]
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        data = base64.b64decode(stdin_b64) if stdin_b64 else None
        r = subprocess.run(
            cmd,
            cwd=str(p.parent),
            input=data,
            capture_output=True,
            timeout=timeout_s,
            creationflags=flags,
            env={**os.environ, **env} if env else None,
        )
        out["exit_code"] = r.returncode
        out["ok"] = r.returncode == 0
        out["stdout"] = r.stdout.decode("utf-8", "replace")[-MAX_LOG_CHARS:]
        out["stderr"] = r.stderr.decode("utf-8", "replace")[-MAX_LOG_CHARS:]
        if not out["ok"]:
            out["error"] = f"exit code {r.returncode}" + (f": {out['stderr'][-500:]}" if out["stderr"] else "")
    except subprocess.TimeoutExpired:
        out["ok"] = False
        out["error"] = f"timed out after {timeout_s:.0f}s (killed); a dialog may be open in CATIA"
    except OSError as exc:
        out["ok"] = False
        out["error"] = f"cannot start program: {exc}"
    out["duration_s"] = round(time.monotonic() - started, 3)
    if log_file is not None:
        out["log_path"] = str(log_file)
        out["log"] = _read_log(log_file)
    return out
