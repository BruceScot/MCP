"""Build and release the programs of the users' PCs from the web (admins): the KBE Bridge package
(deploy/windows/build-bridge.ps1, Windows only) and the catia-mcp package (stacks/catia/mcp/scripts/build_package.py).

A build runs on the platform server as a child process, one at a time; its output goes to data_dir/builds/<id>.log.
A finished build is registered and released like `kbe-admin release`, so the bridges update themselves."""

from __future__ import annotations

import asyncio
import locale
import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from kbe_shared.config import Settings
from kbe_shared.llm.models_file import REPO_ROOT

log = logging.getLogger("kbe.builds")

BRIDGE_SCRIPT = REPO_ROOT / "platform" / "deploy" / "windows" / "build-bridge.ps1"
BRIDGE_SOURCE = REPO_ROOT / "platform" / "bridge"
BRIDGE_INIT = BRIDGE_SOURCE / "src" / "kbe_bridge" / "__init__.py"
WHAT = {"bridge": "KBE Bridge 安装包", "mcp": "catia-mcp 包"}
VERSION = re.compile(r"^\d+(\.\d+){1,3}$")


def source_dir(settings: Settings) -> Path | None:
    """The catia-mcp checkout (src/catia_mcp + scripts/build_package.py), or None."""
    for d in (settings.catia_mcp_src, REPO_ROOT / "stacks" / "catia" / "mcp"):
        if d and (Path(d) / "src" / "catia_mcp" / "registry.py").is_file():
            return Path(d)
    return None


def compiler_available() -> bool:
    return find_spec("nuitka") is not None


def base_version(src: Path) -> str:
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", (src / "src" / "catia_mcp" / "__init__.py").read_text("utf-8"))
    return m.group(1) if m else "0"


@dataclass
class Build:
    id: int
    what: str
    version: str
    options: dict[str, Any]
    user: str
    state: str = "running"  # running | ok | failed
    detail: str = ""
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    finished_at: str | None = None
    log_path: Path | None = None
    result: dict[str, Any] | None = None

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "what": self.what,
            "label": WHAT[self.what],
            "version": self.version,
            "options": self.options,
            "user": self.user,
            "state": self.state,
            "detail": self.detail,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
        }


def bump(version: str | None, fallback: str) -> str:
    """The next patch version after the released one (1.4.0 -> 1.4.1)."""
    if not version or not VERSION.match(version):
        return fallback
    parts = version.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def source_version(path: Path) -> str:
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", path.read_text("utf-8")) if path.is_file() else None
    return m.group(1) if m else "0.1.0"


def can_build(what: str, mcp_src: Path | None) -> str:
    """Empty when the server can build it, otherwise why not."""
    if what == "bridge":
        if sys.platform != "win32":
            return "KBE Bridge 安装包只能在 Windows 服务器上打包（需要 PowerShell 和 PyInstaller）"
        if not BRIDGE_SCRIPT.is_file() or not (BRIDGE_SOURCE / "pyproject.toml").is_file():
            return f"服务器上没有 Bridge 源码和打包脚本（{BRIDGE_SCRIPT}）"
        if mcp_src is None:
            return "服务器上没有 catia-mcp 源码（Bridge 打包时要安装它依赖的库）"
        return ""
    if mcp_src is None:
        return "服务器上没有 catia-mcp 源码：设置 KBE_CATIA_MCP_SRC"
    return ""


def command(what: str, version: str, options: dict[str, Any], out: Path, mcp_src: Path) -> list[str]:
    """The build command. Both use this server's Python, so the bridge and the catia-mcp package match."""
    if what == "bridge":
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BRIDGE_SCRIPT)]
        cmd += ["-Out", str(out), "-Version", version, "-Python", sys.executable]
        if options.get("with_python"):
            cmd.append("-WithPython")
        return cmd
    cmd = [sys.executable, str(mcp_src / "scripts" / "build_package.py"), "--version", version, "--dist", str(out)]
    if options.get("source"):
        cmd.append("--source-for-testing")
    return cmd


class Builder:
    """The builds since the server started (the logs stay on disk)."""

    def __init__(self, svc: Any):
        self.svc = svc
        self.builds: list[Build] = []
        self._task: asyncio.Task | None = None

    def folder(self) -> Path:
        d = Path(self.svc.settings.data_dir) / "builds"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def running(self) -> Build | None:
        return next((b for b in self.builds if b.state == "running"), None)

    def start(self, what: str, version: str, options: dict[str, Any], user_id: int, user: str, mcp_src: Path) -> Build:
        b = Build(id=len(self.builds) + 1, what=what, version=version, options=options, user=user)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        b.log_path = self.folder() / f"{stamp}-{what}-{version}.log"
        self.builds.append(b)
        self._task = asyncio.create_task(self._run(b, user_id, mcp_src), name=f"kbe-build-{b.id}")
        return b

    async def _run(self, b: Build, user_id: int, mcp_src: Path) -> None:
        # a new folder per build: build numbers start again after a restart, and an earlier build's files can still
        # be held (a scanner, or a build process that outlived a restart)
        out = self.folder() / f"out-{b.log_path.stem}"  # type: ignore[union-attr]
        out.mkdir(parents=True, exist_ok=True)
        try:
            cmd = command(b.what, b.version, b.options, out, mcp_src)
            with b.log_path.open("w", encoding="utf-8") as f:  # type: ignore[union-attr]
                f.write("$ " + " ".join(cmd) + "\n\n")
                f.flush()
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=f,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=str(mcp_src if b.what == "mcp" else REPO_ROOT),
                    env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
                )
                code = await proc.wait()
            if code != 0:
                raise RuntimeError(f"打包失败（退出码 {code}），见日志")
            zips = sorted(out.glob("*.zip"), key=lambda p: p.stat().st_mtime)
            if not zips:
                raise RuntimeError("打包结束了，但没有生成 zip 包，见日志")
            b.result = await self._release(b, zips[-1], user_id)
            b.state, b.detail = "ok", f"已发布 {WHAT[b.what]} {b.result.get('version')}"
            shutil.rmtree(out / "work", ignore_errors=True)  # venv and PyInstaller files: hundreds of MB
            log.info("build %s: %s", b.id, b.detail)
        except Exception as exc:  # noqa: BLE001 - shown on the page
            b.state, b.detail = "failed", str(exc)
            log.warning("build %s (%s %s) failed: %s", b.id, b.what, b.version, exc)
        finally:
            b.finished_at = datetime.now(UTC).isoformat(timespec="seconds")

    async def _release(self, b: Build, path: Path, user_id: int) -> dict[str, Any]:
        from .. import admin_ops

        note = f"网页打包 #{b.id}（{b.user}）"
        async with self.svc.sm() as s:
            if b.what == "bridge":
                res = await admin_ops.release_bridge(s, Path(self.svc.settings.data_dir), path, None, note)
            else:
                res = await admin_ops.release_mcp(s, Path(self.svc.settings.data_dir), path, None, note, owner_id=user_id)
            await s.commit()
        return res

    def log_text(self, build_id: int, tail: int = 200_000) -> str:
        b = next((x for x in self.builds if x.id == build_id), None)
        if b is None or b.log_path is None or not b.log_path.is_file():
            return ""
        return decode(b.log_path.read_bytes()[-tail:])


def decode(data: bytes) -> str:
    """Python writes UTF-8 (PYTHONUTF8); PowerShell and Windows tools write the console code page (e.g. GBK)."""
    tries = ["utf-8", locale.getpreferredencoding(False) or "utf-8", "gbk"]
    out = []
    for line in data.splitlines(keepends=True):
        for enc in tries:
            try:
                out.append(line.decode(enc))
                break
            except (UnicodeDecodeError, LookupError):
                continue
        else:
            out.append(line.decode("utf-8", errors="replace"))
    return "".join(out)
