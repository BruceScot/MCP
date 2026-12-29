"""Self-update of a packaged KBE Bridge (deploy/windows/build-bridge.ps1).

The bridge runs under the launcher ``kbe-bridge.cmd``, which sets ``KBE_BRIDGE_HOME`` to its folder::

    KBE_BRIDGE_HOME\\kbe-bridge.cmd   launcher
    KBE_BRIDGE_HOME\\app\\            the bridge (PyInstaller folder, optional python\\ for Python tools)
    KBE_BRIDGE_HOME\\staged\\         a downloaded, checked new app\\ (with staged.ok next to it)

When the platform releases a new bridge it sends ``bridge_update``: the bridge downloads the package, checks the
SHA-256, extracts its ``app/`` folder to ``staged`` and exits with RESTART_CODE. The launcher then swaps ``staged``
in for ``app`` (keeping ``app.old`` to fall back on) and starts the new version. A bridge started any other way
(Python install, development) reports ``self_update: false`` and is never asked to update.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

HOME_ENV = "KBE_BRIDGE_HOME"
RESTART_CODE = 3


class UpdateError(RuntimeError):
    pass


class UpdateRestart(Exception):
    """Leave with RESTART_CODE so that the launcher installs the staged version."""


def home() -> Path | None:
    h = os.environ.get(HOME_ENV)
    return Path(h) if h and Path(h).is_dir() else None


def remove(folder: Path, tries: int = 10) -> None:
    """Delete a folder; waits for a scanner that holds a file for a moment."""
    for i in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        if i < tries - 1:
            time.sleep(1)
    raise UpdateError(f"无法删除旧的更新文件夹 {folder}（文件被占用），请关闭占用它的程序后重启 KBE Bridge")


def stage(root: Path, data: bytes, sha256: str) -> str:
    """Check a bridge package and extract its app/ folder to root/staged; returns the version."""
    if hashlib.sha256(data).hexdigest() != sha256:
        raise UpdateError("下载的 KBE Bridge 安装包校验失败（SHA-256 不一致）")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(z.read("manifest.json").decode("utf-8-sig"))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise UpdateError(f"KBE Bridge 安装包格式不对：{exc}") from exc
    if manifest.get("kind") != "kbe-bridge":
        raise UpdateError("这不是 KBE Bridge 安装包")
    names = [n for n in z.namelist() if n.startswith("app/") and not n.endswith("/")]
    if not names:
        raise UpdateError("KBE Bridge 安装包里没有 app 文件夹")
    # Written straight into staged: renaming a folder fails with "access denied" while a virus scanner still
    # holds one of the files just written. staged.ok is written last, the launcher ignores staged without it.
    target, ready = root / "staged", root / "staged.ok"
    ready.unlink(missing_ok=True)
    shutil.rmtree(root / "staged.part", ignore_errors=True)  # left by bridges up to 0.1.6
    remove(target)
    try:
        for name in names:
            rel = Path(name[len("app/") :])
            if rel.is_absolute() or ".." in rel.parts:
                raise UpdateError(f"KBE Bridge 安装包含非法路径 {name}")
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            (target / rel).write_bytes(z.read(name))
        if "kbe-bridge.cmd" in z.namelist():  # a newer launcher takes effect at the next start
            (root / "kbe-bridge.cmd.new").write_bytes(z.read("kbe-bridge.cmd"))
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    version = str(manifest.get("version", ""))
    ready.write_text(version, encoding="utf-8")
    return version
