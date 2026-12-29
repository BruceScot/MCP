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
    part, target = root / "staged.part", root / "staged"
    shutil.rmtree(part, ignore_errors=True)
    try:
        for name in names:
            rel = Path(name[len("app/") :])
            if rel.is_absolute() or ".." in rel.parts:
                raise UpdateError(f"KBE Bridge 安装包含非法路径 {name}")
            (part / rel).parent.mkdir(parents=True, exist_ok=True)
            (part / rel).write_bytes(z.read(name))
        if "kbe-bridge.cmd" in z.namelist():  # a newer launcher takes effect at the next start
            (part.parent / "kbe-bridge.cmd.new").write_bytes(z.read("kbe-bridge.cmd"))
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    shutil.rmtree(target, ignore_errors=True)
    part.rename(target)
    version = str(manifest.get("version", ""))
    (root / "staged.ok").write_text(version, encoding="utf-8")
    return version
