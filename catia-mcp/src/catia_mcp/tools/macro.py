"""catia_run_macro: run a macro file (CATScript / catvbs / VBA project) through SystemService.ExecuteScript.

Unlike ``catia_run_vbscript`` (inline code, ``dangerous`` tier) the code to run
must already be a file inside ``CATIA_MCP_WORKDIR``; the tool only needs the
``macro`` tier. It is meant for platforms that generate and test KBE macros:
failures are returned as structured data (``ok: false``) instead of an error, so
the caller gets the CATIA error text and the macro's own log in one result.
"""

from __future__ import annotations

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
MAX_LOG_CHARS = 20000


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
        Field(description=f"String arguments passed to the entry function. '{LOG_PLACEHOLDER}' is replaced "
              "by the resolved log_path."),
    ] = [],  # noqa: B006 - pydantic copies defaults
    library_type: Annotated[
        Literal["file", "vba_project"], Field(description="'file' for .CATScript/.catvbs, 'vba_project' for .catvba.")
    ] = "file",
    module: Annotated[Optional[str], Field(description="VBA module name (vba_project only).")] = None,
    log_path: Annotated[
        Optional[str],
        Field(description="Log file the macro writes (inside the workdir, must not exist yet). "
              "Its content is returned after the run."),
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
