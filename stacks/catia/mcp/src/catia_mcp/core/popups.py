"""CATIA's own message boxes (e.g. "Error Copying Data: Selected element(s) not allowed for this operation.").

Read from the windows of the CATIA process (CNEXT.exe), not through COM: a modal box blocks COM calls. Every visible
window owned by a CATIA window (its main window has no owner), or standard dialog box (#32770) without owner, such as a
licence message, that shows some text is reported with its title, the texts of its controls and its class. Windows
only; elsewhere nothing is found.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

log = logging.getLogger("catia_mcp")

_MAX = 10  # windows reported
_MAX_TEXT = 600  # characters per window


def _is_bar(cls: str) -> bool:
    """Windows toolbars and rebars, CATIA's dock bars (floating toolbars of add-ins such as LTA / VALIDAT)."""
    k = (cls or "").lower()
    return "toolbar" in k or "dockbar" in k or "rebar" in k


def read() -> list[dict[str, Any]]:
    """The CATIA dialog boxes open now: [{'title', 'text', 'class', 'hwnd'}]; [] when none (or not on Windows)."""
    if sys.platform != "win32":
        return []
    try:
        return _read_windows()
    except Exception:  # noqa: BLE001 - never let reading dialogs break a tool
        log.debug("reading CATIA dialogs failed", exc_info=True)
        return []


def close(hwnds: list[int]) -> int:
    """Ask the given windows to close (WM_CLOSE, as the title-bar X). Returns how many were asked."""
    if sys.platform != "win32" or not hwnds:
        return 0
    import ctypes

    user32 = ctypes.WinDLL("user32")
    return sum(1 for h in hwnds if user32.PostMessageW(h, 0x0010, 0, 0))


def note(boxes: list[dict[str, Any]]) -> str:
    """One line per box, for an error message or a result."""
    return "\n".join(f"CATIA dialog '{b['title']}': {b['text']}" for b in boxes)


def public(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in b.items() if k != "hwnd"} for b in boxes]


def attach(result: Any) -> Any:
    """A tool result with the CATIA dialogs open after it ('catia_dialogs'), when there are any."""
    boxes = read()
    if boxes and isinstance(result, dict):
        result = {**result, "catia_dialogs": public(boxes)}
        result.setdefault(
            "dialog_note",
            "CATIA shows a dialog (catia_dialogs): tell the user; catia_read_dialogs(close=true) closes it.",
        )
    return result


def _read_windows() -> list[dict[str, Any]]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]  # fmt: skip
    user32.GetWindow.restype = wintypes.HWND
    kernel32.OpenProcess.restype = wintypes.HANDLE

    def text(hwnd: int) -> str:
        n = ctypes.c_size_t(0)  # WM_GETTEXT is marshalled across processes; a hung window times out
        if not user32.SendMessageTimeoutW(hwnd, 0x000E, 0, 0, 0x0002, 200, ctypes.byref(n)) or not n.value:
            return ""
        size = min(int(n.value), 4000) + 1
        buf = ctypes.create_unicode_buffer(size)
        got = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(hwnd, 0x000D, size, ctypes.addressof(buf), 0x0002, 200, ctypes.byref(got))
        return buf.value.strip()

    exe: dict[int, bool] = {}

    def is_catia(pid: int) -> bool:
        if pid not in exe:
            name = ""
            h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf = ctypes.create_unicode_buffer(520)
                size = wintypes.DWORD(520)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    name = buf.value
                kernel32.CloseHandle(h)
            exe[pid] = name.lower().endswith("cnext.exe")
        return exe[pid]

    found: list[dict[str, Any]] = []

    def top(hwnd: int, _: int) -> bool:
        if len(found) >= _MAX or not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not is_catia(pid.value):
            return True
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls, 128)
        if not user32.GetWindow(hwnd, 4) and cls.value != "#32770":  # GW_OWNER: the main window has none
            return True
        if _is_bar(cls.value):  # run.log 12-25: add-in toolbars were logged as popups
            return True
        parts: list[str] = []
        toolbar: list[int] = []

        def child(h: int, _: int) -> bool:
            t = text(h)
            ccls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, ccls, 128)
            if t == "DockBarFloat" or _is_bar(ccls.value):  # a floating toolbar (LTA, VALIDAT ...), not a popup
                toolbar.append(1)
                return False
            if t and user32.IsWindowVisible(h) and t not in parts:
                parts.append(t)
            return True

        user32.EnumChildWindows(hwnd, proc(child), 0)
        if not toolbar and (parts or cls.value == "#32770"):  # a toolbar shows no text: skipped
            body = " | ".join(parts)
            found.append({"title": text(hwnd), "text": body[:_MAX_TEXT], "class": cls.value, "hwnd": int(hwnd)})
        return True

    user32.EnumWindows(proc(top), 0)
    return found
