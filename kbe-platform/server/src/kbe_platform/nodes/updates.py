"""Program releases that reach the users' PCs: KBE Bridge packages and the release epoch.

Releasing is done on the server only (``kbe-admin release mcp|bridge``, cli.py): the web pages show what is
released but cannot release. ``kbe-admin`` runs in its own process, so every release (and every prompt published
on the web) increments the release epoch in the database; ``watch`` in the server notices it within seconds and
brings the connected bridges up to date (catia-mcp: nodes/packages.py; the bridge itself: BridgeRollout) and
reloads the published prompts. Bridges that connect later are updated when they say hello.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..models import BridgePackage, SystemMeta, utcnow
from .hub import NodeConnection

log = logging.getLogger("kbe.updates")

EPOCH_KEY = "release_epoch"
BRIDGE_KEY = "bridge_package_current"  # SystemMeta: package id
WATCH_S = 5.0


class BridgePackageInvalid(ValueError):
    pass


async def bump_epoch(s: Any) -> None:
    row = await s.get(SystemMeta, EPOCH_KEY)
    if row is None:
        s.add(SystemMeta(key=EPOCH_KEY, value=1))
    else:
        row.value = int(row.value or 0) + 1


async def epoch(s: Any) -> int:
    row = await s.get(SystemMeta, EPOCH_KEY)
    return int(row.value or 0) if row else 0


def read_bridge_manifest(data: bytes) -> dict[str, Any]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(z.read("manifest.json").decode("utf-8-sig"))
        names = z.namelist()
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise BridgePackageInvalid(f"不是 KBE Bridge 安装包（build-bridge.ps1 的产物）：{exc}") from exc
    if manifest.get("kind") != "kbe-bridge" or not manifest.get("version"):
        raise BridgePackageInvalid("manifest.json 不是 KBE Bridge 的（kind 应为 kbe-bridge，且要有 version）")
    if "app/kbe-bridge.exe" not in names:
        raise BridgePackageInvalid("安装包里没有 app/kbe-bridge.exe")
    return manifest


def bridge_storage(data_dir: Path) -> Path:
    p = Path(data_dir) / "bridge_packages"
    p.mkdir(parents=True, exist_ok=True)
    return p


async def add_bridge_package(s: Any, data_dir: Path, data: bytes, note: str = "") -> BridgePackage:
    manifest = read_bridge_manifest(data)
    digest = hashlib.sha256(data).hexdigest()
    if (await s.execute(select(BridgePackage).where(BridgePackage.sha256 == digest))).scalar_one_or_none():
        raise BridgePackageInvalid("这个安装包已经登记过")
    path = bridge_storage(data_dir) / f"kbe-bridge-{manifest['version']}-{digest[:8]}.zip"
    path.write_bytes(data)
    pkg = BridgePackage(
        version=str(manifest["version"])[:50], sha256=digest, size=len(data), path=str(path), manifest=manifest, note=note
    )
    s.add(pkg)
    await s.flush()
    return pkg


async def publish_bridge(s: Any, pkg: BridgePackage) -> None:
    row = await s.get(SystemMeta, BRIDGE_KEY)
    if row is None:
        s.add(SystemMeta(key=BRIDGE_KEY, value=pkg.id))
    else:
        row.value = pkg.id
    pkg.published_at = utcnow()
    await bump_epoch(s)


async def current_bridge(s: Any) -> BridgePackage | None:
    row = await s.get(SystemMeta, BRIDGE_KEY)
    return await s.get(BridgePackage, int(row.value)) if row and row.value else None


class BridgeRollout:
    """Brings bridges started by the launcher to the released version (they restart themselves)."""

    def __init__(self, svc: Any):
        self.svc = svc
        self.status: dict[int, dict[str, Any]] = {}  # node_id -> {"state", "detail"}
        self._running: dict[int, asyncio.Task] = {}

    async def ensure(self, conn: NodeConnection) -> None:
        async with self.svc.sm() as s:
            pkg = await current_bridge(s)
        have = str(conn.hello.get("bridge_version") or "")
        if (conn.hello.get("info") or {}).get("with_platform"):
            self.status[conn.node_id] = {"state": "ok", "detail": "平台自带的 Bridge，随平台代码更新"}
            return
        if pkg is None:
            self.status[conn.node_id] = {"state": "none", "detail": "还没有发布 KBE Bridge 安装包"}
            return
        if have == pkg.version:
            self.status[conn.node_id] = {"state": "ok", "detail": f"已是最新版 {pkg.version}"}
            return
        if not (conn.hello.get("info") or {}).get("self_update"):
            self.status[conn.node_id] = {
                "state": "manual",
                "detail": f"当前 {have or '未知'}，最新 {pkg.version}：这台电脑的 Bridge 不能自动更新，请重新下载安装",
            }
            return
        running = self._running.get(conn.node_id)
        if running and not running.done():
            return
        self.status[conn.node_id] = {"state": "waiting", "detail": f"等待 CATIA 空闲后更新到 {pkg.version}"}
        self._running[conn.node_id] = asyncio.create_task(self._update(conn, pkg), name=f"kbe-bridge-update-{conn.node_id}")

    async def _update(self, conn: NodeConnection, pkg: BridgePackage) -> None:
        try:
            async with conn.use(f"更新 KBE Bridge 到 {pkg.version}", "update"):
                if self.svc.hub.conns.get(conn.node_id) is not conn:
                    return
                conn.updating = True
                self.status[conn.node_id] = {"state": "installing", "detail": f"正在下载 {pkg.version}"}
                await conn.request(
                    "bridge_update", {"path": f"/api/bridge/bridge-packages/{pkg.id}/download", "sha256": pkg.sha256}, timeout=900
                )
                self.status[conn.node_id] = {"state": "restarting", "detail": f"已下载 {pkg.version}，Bridge 正在重启"}
                log.info("node %s: KBE Bridge %s staged, restarting", conn.node_id, pkg.version)
        except Exception as exc:  # noqa: BLE001 - shown on the nodes page
            self.status[conn.node_id] = {"state": "failed", "detail": f"更新到 {pkg.version} 失败：{exc}"}
            log.warning("node %s: KBE Bridge update failed: %s", conn.node_id, exc)
        finally:
            conn.updating = False


async def watch(svc: Any) -> None:
    """Follow releases made by kbe-admin (another process) and prompts published on the web."""
    from .. import prompt_store

    seen: int | None = None
    while True:
        try:
            async with svc.sm() as s:
                now = await epoch(s)
                if now != seen:
                    if seen is not None:
                        log.info("release epoch %s -> %s: updating nodes and prompts", seen, now)
                    await prompt_store.reload(s)
                    if seen is not None:
                        for conn in list(svc.hub.conns.values()):
                            await svc.extras["packages"].ensure(conn)
                            await svc.extras["bridges"].ensure(conn)
                    seen = now
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep watching
            log.exception("release watch failed")
        await asyncio.sleep(WATCH_S)
