"""``kbe-bridge doctor``: attach to the running CATIA the way catia-mcp does, from inside the bridge, and show
the rights this process runs with. CATIA is found through the running object table, which only shows CATIA to a
process of the same user, session and integrity level ("Run as administrator", or security software that starts
unknown programs with a restricted token, both hide it)."""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Any

_LEVELS = {0x0: "untrusted", 0x1000: "low", 0x2000: "medium", 0x2100: "medium-plus", 0x3000: "high", 0x4000: "system"}


def process_info() -> dict[str, Any]:
    out: dict[str, Any] = {"pid": os.getpid(), "user": os.environ.get("USERNAME", ""), "exe": sys.executable}
    if sys.platform != "win32":
        return out
    try:
        sid = ctypes.c_ulong()
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            out["session"] = sid.value
        import win32api
        import win32con
        import win32security

        tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        out["elevated"] = bool(win32security.GetTokenInformation(tok, win32security.TokenElevation))
        level_sid = win32security.GetTokenInformation(tok, win32security.TokenIntegrityLevel)[0]
        rid = int(win32security.ConvertSidToStringSid(level_sid).rsplit("-", 1)[1])
        out["integrity"] = _LEVELS.get(rid, hex(rid))
        out["restricted"] = bool(win32security.IsTokenRestricted(tok))
    except Exception as exc:  # noqa: BLE001
        out["token_error"] = f"{type(exc).__name__}: {exc}"
    return out


def catia_attach() -> dict[str, Any]:
    try:
        import pythoncom
        import pywintypes
        import win32com.client.dynamic as dynamic
    except ImportError as exc:
        return {"ok": False, "error": f"pywin32 missing: {exc}"}
    pythoncom.CoInitialize()
    try:
        try:
            clsid = pywintypes.IID("CATIA.Application")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"CATIA.Application is not registered: {exc}"}
        try:
            unk = pythoncom.GetActiveObject(clsid)
            app = dynamic.Dispatch(unk.QueryInterface(pythoncom.IID_IDispatch))
            return {"ok": True, "clsid": str(clsid), "release": app.SystemConfiguration.Release}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "clsid": str(clsid), "error": str(exc)}
    finally:
        pythoncom.CoUninitialize()


ELEVATED_WARNING = (
    "注意：本程序正以管理员身份运行。CATIA 若是普通方式启动的，本程序将连不上它（COM 0x800401E3）。"
    "请用普通方式（资源管理器中双击，不要从管理员命令行启动）运行本程序，CATIA 也用普通方式启动。"
)


def is_elevated() -> bool:
    """Running as administrator (Windows): a CATIA started normally is then invisible to us."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False
