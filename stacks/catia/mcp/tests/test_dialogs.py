"""CATIA message boxes reported with tool results and errors (the window reading itself is Windows only)."""

from catia_mcp import server
from catia_mcp.core import popups

from .conftest import call

BOX = {"title": "Error Copying Data", "text": "Selected element(s) not allowed for this operation.", "class": "#32770",
       "hwnd": 42}  # fmt: skip


def test_results_and_errors_carry_the_open_dialogs(monkeypatch):
    monkeypatch.setattr(popups, "read", lambda: [BOX])
    r = popups.attach({"ok": True})
    assert r["catia_dialogs"] == [{k: v for k, v in BOX.items() if k != "hwnd"}] and "dialog_note" in r
    msg = server._with_dialogs("Boundary failed: COM error")
    assert msg.endswith("CATIA dialog 'Error Copying Data': Selected element(s) not allowed for this operation.")

    monkeypatch.setattr(popups, "read", lambda: [])
    assert popups.attach({"ok": True}) == {"ok": True} and server._with_dialogs("x") == "x"


def test_read_dialogs_tool_reads_and_closes(tools, s, monkeypatch):
    closed = []
    monkeypatch.setattr(popups, "read", lambda: [BOX])
    monkeypatch.setattr(popups, "close", lambda hwnds: closed.extend(hwnds) or len(hwnds))
    r = call(tools, s, "catia_read_dialogs")
    assert r["count"] == 1 and r["dialogs"][0]["title"] == "Error Copying Data" and r["closed"] == 0 and not closed
    r = call(tools, s, "catia_read_dialogs", close=True)
    assert r["closed"] == 1 and closed == [42]


def test_nothing_is_read_off_windows():
    assert popups.read() == [] and popups.close([1]) == 0
