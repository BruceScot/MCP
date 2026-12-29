"""Ask the user before the platform runs a test in their CATIA."""

from __future__ import annotations

import asyncio
import logging
import sys

log = logging.getLogger("kbe.bridge")

MB_YESNO, MB_ICONQUESTION, MB_TOPMOST, MB_SETFOREGROUND = 0x4, 0x20, 0x40000, 0x10000
IDYES, IDTIMEOUT = 6, 32000


def _message_box(title: str, text: str, timeout_s: float) -> int:  # pragma: no cover - Windows only
    import ctypes

    user32 = ctypes.windll.user32
    flags = MB_YESNO | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND
    try:  # MessageBoxTimeoutW: undocumented but present in user32 since Windows XP
        fn = user32.MessageBoxTimeoutW
        res = fn(None, text, title, flags, 0, int(timeout_s * 1000))
    except AttributeError:
        res = user32.MessageBoxW(None, text, title, flags)
    return res


async def ask(mode: str, title: str, summary: str, timeout_s: float) -> dict:
    """{"approved": bool, "timed_out": bool}: nobody answering the dialog is not a refusal (tasks 43/44)."""
    if mode == "auto":
        log.info("consent auto-approved: %s", summary.splitlines()[0] if summary else title)
        return {"approved": True, "timed_out": False}
    if mode == "deny":
        return {"approved": False, "timed_out": False}
    if sys.platform != "win32":
        log.warning("consent=ask is only interactive on Windows; approving: %s", title)
        return {"approved": True, "timed_out": False}
    res = await asyncio.to_thread(_message_box, title, summary, timeout_s)
    if res == IDTIMEOUT:
        log.warning("consent dialog not answered in %.0f s: %s", timeout_s, title)
    return {"approved": res == IDYES, "timed_out": res == IDTIMEOUT}
