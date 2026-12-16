"""catia-mcp packages pushed by the platform (compiled, built with stacks/catia/mcp/scripts/build_package.py).

Packages live next to the bridge config (``%APPDATA%\\KBE\\mcp_packages``), not in the CATIA work folder. Each
install is checked (package SHA-256 from the platform, then every file against the manifest), extracted into its
own folder and only then made current; the previous one is kept for rollback. ``kbe-bridge mcp`` puts the current
package in front of ``sys.path``, so restarting the catia-mcp subprocess is enough to switch versions.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sysconfig
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

KEEP = 3  # package folders kept on disk (current, previous and one more)


class PackageError(RuntimeError):
    pass


def ext_suffix() -> str:
    """Python tag the compiled module must match, e.g. ``.cp313-win_amd64.pyd``."""
    return sysconfig.get_config_var("EXT_SUFFIX") or ""


def http_base(server_url: str) -> str:
    """ws://host:8080/ws/bridge -> http://host:8080"""
    u = urlsplit(server_url)
    return urlunsplit(("https" if u.scheme == "wss" else "http", u.netloc, "", "", ""))


def download(url: str, token: str, timeout: float = 300) -> bytes:
    # no system proxy: the platform is on the company network (see netutil.py on the server)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with opener.open(req, timeout=timeout) as r:
        return r.read()


class PackageStore:
    def __init__(self, root: Path):
        self.root = root
        self.state_file = root / "current.json"

    def _state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def _write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def current(self) -> dict[str, Any] | None:
        """{"version", "sha256", "dir", "tools"} of the active package, if its folder is still there."""
        cur = self._state().get("current")
        return cur if cur and Path(cur["dir"]).is_dir() else None

    def install(self, data: bytes, sha256: str) -> dict[str, Any]:
        """Check and extract a package; returns its entry (not yet current)."""
        if hashlib.sha256(data).hexdigest() != sha256:
            raise PackageError("下载的 catia-mcp 包校验失败（SHA-256 不一致）")
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            manifest = json.loads(z.read("manifest.json").decode("utf-8-sig"))
        except (zipfile.BadZipFile, KeyError, ValueError) as exc:
            raise PackageError(f"catia-mcp 包格式不对：{exc}") from exc
        tag = manifest.get("ext_suffix")
        if tag != "source" and tag != ext_suffix():
            raise PackageError(f"catia-mcp 包是为 {tag} 编译的，本机 Bridge 需要 {ext_suffix()}")
        target = self.root / f"{manifest['version']}-{sha256[:8]}"
        tmp = target.with_name(target.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            for name, digest in manifest.get("files", {}).items():
                rel = Path(name)
                if rel.is_absolute() or ".." in rel.parts:
                    raise PackageError(f"catia-mcp 包含非法路径 {name}")
                content = z.read(f"files/{name}")
                if hashlib.sha256(content).hexdigest() != digest:
                    raise PackageError(f"catia-mcp 包中的 {name} 校验失败")
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp / rel).write_bytes(content)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(target, ignore_errors=True)
        tmp.rename(target)
        return {
            "version": manifest["version"],
            "sha256": sha256,
            "dir": str(target),
            "tools": [t["name"] for t in manifest.get("tools", [])],
        }

    def activate(self, entry: dict[str, Any]) -> None:
        state = self._state()
        previous = state.get("current")
        if previous and previous.get("sha256") == entry["sha256"]:
            previous = state.get("previous")
        self._write({"current": entry, "previous": previous})
        self._prune({entry["dir"], (previous or {}).get("dir")})

    def rollback(self) -> dict[str, Any] | None:
        """Make the previous package current again (None: there was none, catia-mcp runs without a package)."""
        state = self._state()
        previous = state.get("previous")
        if previous and not Path(previous["dir"]).is_dir():
            previous = None
        self._write({"current": previous, "previous": None})
        return previous

    def _prune(self, keep: set[str | None]) -> None:
        dirs = sorted((p for p in self.root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in dirs[KEEP:]:
            if str(p) not in keep:
                shutil.rmtree(p, ignore_errors=True)
