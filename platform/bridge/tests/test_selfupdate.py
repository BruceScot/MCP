"""Packaged bridge: a released update is checked and staged for the launcher (kbe-bridge.cmd)."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from kbe_bridge import selfupdate


def package(version="0.2.0", extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "kbe-bridge", "version": version}))
        z.writestr("app/kbe-bridge.exe", b"MZ")
        z.writestr("app/_internal/x.dll", b"dll")
        z.writestr("kbe-bridge.cmd", "@echo off\r\n")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def test_stage_extracts_app_and_marks_it_ready(tmp_path):
    data = package()
    assert selfupdate.stage(tmp_path, data, hashlib.sha256(data).hexdigest()) == "0.2.0"
    assert (tmp_path / "staged" / "kbe-bridge.exe").read_bytes() == b"MZ"
    assert (tmp_path / "staged" / "_internal" / "x.dll").exists()
    assert (tmp_path / "staged.ok").read_text(encoding="utf-8") == "0.2.0"
    assert (tmp_path / "kbe-bridge.cmd.new").exists()


def test_stage_never_renames_the_folder(tmp_path, monkeypatch):
    """Windows refuses to rename a folder while a virus scanner holds a file in it (WinError 5 on two PCs)."""

    def denied(self, target):
        raise PermissionError(13, "access denied")

    monkeypatch.setattr("pathlib.Path.rename", denied)
    monkeypatch.setattr("pathlib.Path.replace", denied)
    (tmp_path / "staged.part").mkdir()
    (tmp_path / "staged").mkdir()
    (tmp_path / "staged" / "old.dll").write_bytes(b"old")
    data = package()
    selfupdate.stage(tmp_path, data, hashlib.sha256(data).hexdigest())
    assert not (tmp_path / "staged.part").exists() and not (tmp_path / "staged" / "old.dll").exists()
    assert (tmp_path / "staged" / "kbe-bridge.exe").exists() and (tmp_path / "staged.ok").exists()


def test_stage_stops_when_the_old_folder_is_held(tmp_path, monkeypatch):
    (tmp_path / "staged").mkdir()
    (tmp_path / "staged.ok").write_text("0.1.9", encoding="utf-8")
    monkeypatch.setattr(selfupdate.shutil, "rmtree", lambda *a, **k: None)
    monkeypatch.setattr(selfupdate.time, "sleep", lambda s: None)
    data = package()
    with pytest.raises(selfupdate.UpdateError, match="占用"):
        selfupdate.stage(tmp_path, data, hashlib.sha256(data).hexdigest())
    assert not (tmp_path / "staged.ok").exists()  # the launcher must not install a half-replaced folder


def test_stage_rejects_bad_packages(tmp_path):
    data = package()
    with pytest.raises(selfupdate.UpdateError, match="SHA-256"):
        selfupdate.stage(tmp_path, data, "0" * 64)
    evil = package(extra={"app/../../evil.txt": "x"})
    with pytest.raises(selfupdate.UpdateError, match="非法路径"):
        selfupdate.stage(tmp_path, evil, hashlib.sha256(evil).hexdigest())
    assert not (tmp_path / "staged.ok").exists() and not (tmp_path / "staged").exists()


def test_home_only_under_the_launcher(tmp_path, monkeypatch):
    monkeypatch.delenv(selfupdate.HOME_ENV, raising=False)
    assert selfupdate.home() is None
    monkeypatch.setenv(selfupdate.HOME_ENV, str(tmp_path))
    assert selfupdate.home() == tmp_path


def test_the_installed_bridge_logs_next_to_itself(tmp_path, monkeypatch):
    from kbe_bridge.__main__ import log_dir, utf8_console

    monkeypatch.setenv("KBE_BRIDGE_HOME", str(tmp_path))
    assert log_dir() == tmp_path / "logs"
    monkeypatch.delenv("KBE_BRIDGE_HOME")
    assert log_dir() is None  # run from source: no log file unless configured
    utf8_console()  # never fails, whatever the console
