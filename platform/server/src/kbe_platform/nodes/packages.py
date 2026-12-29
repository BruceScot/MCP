"""Publishing catia-mcp packages to the nodes without stopping anything.

An administrator uploads a package built by ``stacks/catia/mcp/scripts/build_package.py`` (compiled: the designer PCs get
no source) and publishes it. Every connected bridge that runs real catia-mcp, and every bridge that connects later,
is brought to the published package of its Python tag:

1. wait for the node's CATIA lock (a running test or assistant call finishes first), keep it during the update;
2. the bridge downloads the package (bridge token), checks it, makes it current and restarts only catia-mcp;
3. the platform waits for catia-mcp to come back with its tool list. If it does not, the bridge rolls back.

Capability requests waiting for the new tools are published by ``capabilities.on_node_tools`` when step 3 reads
the tool list.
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

from kbe_shared.models import McpPackage, SystemMeta, utcnow
from sqlalchemy import select

from .hub import NodeConnection

log = logging.getLogger("kbe.packages")

CURRENT_KEY = "mcp_packages_current"  # SystemMeta: {ext_suffix: package id}
READY_TIMEOUT = 90.0


class PackageInvalid(ValueError):
    pass


def read_manifest(data: bytes) -> dict[str, Any]:
    """Validate an uploaded package; returns its manifest."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(z.read("manifest.json").decode("utf-8-sig"))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise PackageInvalid(f"不是 catia-mcp 包（缺少 manifest.json 或不是 zip）：{exc}") from exc
    for key in ("version", "ext_suffix", "files"):
        if not manifest.get(key):
            raise PackageInvalid(f"manifest.json 缺少 {key}")
    if not any(n.split("/")[0].startswith("catia_mcp") for n in manifest["files"]):
        raise PackageInvalid("包中没有 catia_mcp 模块")
    for name, digest in manifest["files"].items():
        try:
            content = z.read(f"files/{name}")
        except KeyError as exc:
            raise PackageInvalid(f"包中缺少文件 {name}") from exc
        if hashlib.sha256(content).hexdigest() != digest:
            raise PackageInvalid(f"{name} 与 manifest 中的校验值不一致")
    return manifest


class PackageRollout:
    def __init__(self, svc: Any):
        self.svc = svc
        self.status: dict[int, dict[str, Any]] = {}  # node_id -> {"state", "detail", "package_id"}
        self.failed: set[tuple[int, int]] = set()  # (node_id, package id): not retried until published again
        self._running: dict[int, asyncio.Task] = {}

    # ------------------------------------------------------------------ store
    def storage(self) -> Path:
        p = Path(self.svc.settings.data_dir) / "mcp_packages"
        p.mkdir(parents=True, exist_ok=True)
        return p

    async def current_ids(self) -> dict[str, int]:
        async with self.svc.sm() as s:
            row = await s.get(SystemMeta, CURRENT_KEY)
            return dict(row.value or {}) if row else {}

    async def target(self, suffix: str | None) -> McpPackage | None:
        """Published package for a node: compiled for its Python tag, else a source package (tests / demos)."""
        ids = await self.current_ids()
        pid = ids.get(suffix or "") or ids.get("source")
        if pid is None:
            return None
        async with self.svc.sm() as s:
            return await s.get(McpPackage, pid)

    async def publish(self, package_id: int) -> None:
        async with self.svc.sm() as s:
            await mark_published(s, await s.get(McpPackage, package_id))
            await s.commit()
        self.failed = {f for f in self.failed if f[1] != package_id}
        for conn in list(self.svc.hub.conns.values()):
            await self.ensure(conn)

    # ---------------------------------------------------------------- rollout
    def _set(self, conn: NodeConnection, state: str, detail: str = "", package_id: int | None = None) -> None:
        self.status[conn.node_id] = {"state": state, "detail": detail, "package_id": package_id}

    async def ensure(self, conn: NodeConnection, force: bool = False) -> None:
        """Bring a node to its published package (in the background)."""
        info = conn.hello.get("info") or {}
        if not info.get("packages"):
            why = (
                "平台自带的 Bridge，catia-mcp 随平台代码更新"
                if info.get("with_platform")
                else "模拟 CATIA 或自定义 catia-mcp 命令"
            )
            self._set(conn, "skipped", f"{why}，不下发")
            return
        pkg = await self.target(info.get("ext_suffix"))
        if pkg is None:
            self._set(conn, "none", f"还没有发布适用于 {info.get('ext_suffix')} 的 catia-mcp 包")
            return
        if conn.package and conn.package.get("sha256") == pkg.sha256:
            self._set(conn, "ok", f"已是 {pkg.version}", pkg.id)
            return
        if (conn.node_id, pkg.id) in self.failed and not force:
            return
        running = self._running.get(conn.node_id)
        if running and not running.done():
            return
        self._set(conn, "waiting", "等待 CATIA 空闲后更新", pkg.id)
        task = asyncio.create_task(self._install(conn, pkg), name=f"kbe-mcp-update-{conn.node_id}")
        self._running[conn.node_id] = task

    @staticmethod
    async def _wait_ready(conn: NodeConnection) -> None:
        """catia-mcp back with its tools; fails early when it keeps exiting (the bridge restarts it every 3 s)."""
        exits = len(conn.mcp_exits)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + READY_TIMEOUT
        while not conn.mcp.ready.is_set():
            if len(conn.mcp_exits) - exits >= 2:
                raise RuntimeError(f"新的 catia-mcp 启动后退出（{conn.mcp_exits[-1][-500:]}）")
            if loop.time() > deadline:
                raise RuntimeError(f"新的 catia-mcp {READY_TIMEOUT:.0f} 秒内没有就绪")
            await asyncio.sleep(0.2)

    async def _install(self, conn: NodeConnection, pkg: McpPackage) -> None:
        async with conn.use(f"更新 catia-mcp 到 {pkg.version}", "update"):
            if self.svc.hub.conns.get(conn.node_id) is not conn:
                return  # reconnected meanwhile: the new connection gets its own rollout
            conn.updating = True
            self._set(conn, "installing", f"正在安装 {pkg.version}", pkg.id)
            try:
                res = await conn.request(
                    "mcp_install", {"path": f"/api/bridge/mcp-packages/{pkg.id}/download", "sha256": pkg.sha256}, timeout=600
                )
                await self._wait_ready(conn)
                if not conn.mcp.tools:
                    raise RuntimeError("新的 catia-mcp 没有提供任何工具")
                conn.package = res.get("package")
                self._set(conn, "ok", f"已更新到 {pkg.version}（{len(conn.mcp.tools)} 个工具）", pkg.id)
                log.info("node %s: catia-mcp package %s installed", conn.node_id, pkg.version)
            except Exception as exc:  # noqa: BLE001 - reported on the nodes page
                self.failed.add((conn.node_id, pkg.id))
                detail = str(exc) or type(exc).__name__
                log.warning("node %s: catia-mcp package %s failed: %s", conn.node_id, pkg.version, detail)
                try:
                    back = await conn.request("mcp_rollback", {}, timeout=120)
                    conn.package = back.get("package")
                    detail += "；已回滚到上一版本"
                except Exception as rb:  # noqa: BLE001
                    detail += f"；回滚失败：{rb}"
                self._set(conn, "failed", f"安装 {pkg.version} 失败：{detail}", pkg.id)
            finally:
                conn.updating = False


async def mark_published(s: Any, pkg: McpPackage) -> None:
    """Make a package the current one of its Python tag (the caller commits). Also used by ``kbe-admin release``
    in another process: the server notices the new release epoch and rolls it out (updates.watch)."""
    from .updates import bump_epoch

    row = await s.get(SystemMeta, CURRENT_KEY)
    if row is None:
        row = SystemMeta(key=CURRENT_KEY, value={})
        s.add(row)
    row.value = {**(row.value or {}), pkg.ext_suffix: pkg.id}
    pkg.published_at = utcnow()
    await bump_epoch(s)


async def load_packages(svc: Any) -> list[McpPackage]:
    async with svc.sm() as s:
        return list((await s.execute(select(McpPackage).order_by(McpPackage.id.desc()))).scalars().all())
