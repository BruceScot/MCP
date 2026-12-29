"""Execution-node hub: live WebSocket connections from KBE Bridges, request routing, MCP tunnels.

One bridge connection = one user PC = one CATIA. CATIA (COM, single-threaded) is used by
one caller at a time: tasks (for the whole run: setup -> macro -> verify), the design assistant's tool calls and
catia-mcp updates queue for it in arrival order (``conn.use``); who holds it and who waits is shown on the task,
assistant and node pages.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from kbe_shared import progress
from kbe_shared.models import BridgeToken, Node, User, utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import activity
from .mcp_client import McpClient, McpError
from .protocol import PROTOCOL_VERSION

log = logging.getLogger("kbe.nodes")


def server_url(scheme: str, netloc: str) -> str:
    """The server address as the bridge reached it (its WebSocket URL), for programs on the same PC."""
    return ("https" if scheme in ("wss", "https") else "http") + "://" + netloc


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return "kbe_" + secrets.token_urlsafe(32)


# bridge operations as the task page shows them while a stage waits for one
_OPS = {
    "build": "执行节点编译程序",
    "consent": "等待设计师在执行节点上确认",
    "file_put": "向执行节点发送文件",
    "file_get": "从执行节点读取文件",
    "restart_mcp": "重启执行节点的 catia-mcp",
}


class NodeError(RuntimeError):
    pass


class NodeConnection:
    def __init__(self, ws: WebSocket, node_id: int, user_id: int, username: str, hostname: str, hello: dict[str, Any]):
        self.ws = ws
        self.node_id = node_id
        self.user_id = user_id
        self.username = username
        self.hostname = hostname
        self.hello = hello
        self.ip = ""  # the bridge's address as the server sees it
        self.server_url = ""  # this server as the bridge reached it (programs on that PC call it back)
        self.workdir: str = hello.get("workdir", "")
        self.stack: str = (hello.get("info") or {}).get("stack") or "catia"
        self.lock = asyncio.Lock()  # FIFO: waiters get CATIA in arrival order
        self.holder: dict[str, Any] | None = None  # who uses CATIA now
        self.waiting: list[dict[str, Any]] = []  # who waits for it, in order
        self.busy_task: int | None = None
        self.updating = False  # installing a catia-mcp package (holds the lock)
        self.mcp_exits: list[str] = []  # details of catia-mcp exits on this connection
        self.package: dict[str, Any] | None = hello.get("mcp_package")  # {version, sha256} installed on the node
        self._pending: dict[str, asyncio.Future] = {}
        self._send_lock = asyncio.Lock()
        self.mcp = McpClient(self._send_mcp)
        self._init_task: asyncio.Task | None = None
        self.on_tools: Callable[[list[dict[str, Any]]], Awaitable[Any]] | None = None  # after each catia-mcp start

    async def send(self, msg: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(msg, ensure_ascii=False))

    async def _send_mcp(self, data: dict[str, Any]) -> None:
        await self.send({"type": "mcp", "data": data})

    async def request(self, op: str, args: dict[str, Any], timeout: float = 60.0) -> Any:
        rid = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self.send({"type": "req", "id": rid, "op": op, "args": args})
        try:
            with progress.doing(_OPS.get(op, f"执行节点处理：{op}")):
                return await asyncio.wait_for(fut, timeout)
        except TimeoutError as exc:
            raise NodeError(f"bridge did not answer {op} within {timeout:.0f}s") from exc
        finally:
            self._pending.pop(rid, None)

    # convenience wrappers ---------------------------------------------------
    async def get_file(self, rel_path: str, max_bytes: int = 5_000_000) -> bytes | None:
        res = await self.request("file_get", {"path": rel_path, "max_bytes": max_bytes})
        return base64.b64decode(res["content_b64"]) if res and res.get("exists") else None

    async def consent(self, title: str, summary: str, timeout: float = 120.0) -> bool:
        res = await self.request("consent", {"title": title, "summary": summary, "timeout": timeout}, timeout=timeout + 10)
        self.consent_timed_out = bool(res and res.get("timed_out"))
        return bool(res and res.get("approved"))

    def refused(self) -> str:
        """Why the last consent was not given: the designer said no, or nobody answered the dialog in time."""
        if getattr(self, "consent_timed_out", False):
            return "执行节点上的测试确认窗口无人响应，已取消本次运行；请回到 CATIA 电脑旁，在任务页面点击重试"
        return "用户拒绝了本次测试运行；可在任务页面点击重试"

    async def wait_mcp(self, timeout: float = 60.0) -> McpClient:
        try:
            await asyncio.wait_for(self.mcp.ready.wait(), timeout)
        except TimeoutError as exc:
            raise NodeError("catia-mcp on the node is not ready") from exc
        return self.mcp

    # incoming -----------------------------------------------------------------
    async def handle(self, msg: dict[str, Any]) -> None:
        t = msg.get("type")
        if t == "mcp":
            await self.mcp.feed(msg.get("data") or {})
        elif t == "res":
            fut = self._pending.get(msg.get("id", ""))
            if fut and not fut.done():
                if msg.get("ok"):
                    fut.set_result(msg.get("result"))
                else:
                    fut.set_exception(NodeError(msg.get("error") or "bridge request failed"))
        elif t == "mcp_state":
            if msg.get("state") == "ready":
                self.mcp.fail_all("catia-mcp restarted")
                self.mcp.ready.clear()  # before any reply that follows: wait_mcp must see the new tool list
                self._init_task = asyncio.create_task(self._init_mcp())
            else:
                if msg.get("state") == "exited":
                    self.mcp_exits.append(str(msg.get("detail", "")))
                    self.note("bridge", f"catia-mcp 退出：{str(msg.get('detail', ''))[-300:]}", ok=False)
                self.mcp.fail_all(f"catia-mcp {msg.get('state')}: {msg.get('detail', '')}")

    async def _init_mcp(self) -> None:
        try:
            info = await self.mcp.initialize()
            log.info("node %s: %s ready (%d tools)", self.node_id, info.get("name"), len(self.mcp.tools))
            self.note("bridge", f"catia-mcp 就绪（{len(self.mcp.tools)} 个工具）")
        except McpError as exc:
            log.warning("node %s: MCP initialize failed: %s", self.node_id, exc)
            return
        if self.on_tools:
            try:
                await self.on_tools(list(self.mcp.tools))
            except Exception:  # noqa: BLE001
                log.exception("tools listener failed")

    def close(self) -> None:
        self.mcp.fail_all("node disconnected")
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(NodeError("node disconnected"))
        if self._init_task:
            self._init_task.cancel()

    def busy_text(self) -> str:
        if self.holder:
            return f"正在{self.holder['label']}"
        return "正在更新" if self.updating else f"正在运行任务 {self.busy_task}"

    @asynccontextmanager
    async def use(self, label: str, kind: str, task_id: int | None = None, wait_s: float | None = None) -> AsyncIterator[None]:
        """Use CATIA alone, after everyone who asked before (kind: task | assistant | update). TimeoutError when
        the turn does not come within ``wait_s``."""
        me = {"label": label, "kind": kind, "task_id": task_id, "since": datetime.now(UTC).isoformat(timespec="seconds")}
        self.waiting.append(me)
        try:
            await asyncio.wait_for(self.lock.acquire(), wait_s)
        finally:
            self.waiting.remove(me)
        self.holder = me | {"since": datetime.now(UTC).isoformat(timespec="seconds")}
        t0 = time.monotonic()
        self.note("catia", f"开始：{label}")
        try:
            yield
        except BaseException as exc:
            self.note("catia", f"失败：{label}（{time.monotonic() - t0:.0f} 秒）：{str(exc) or type(exc).__name__}", ok=False)
            raise
        else:
            self.note("catia", f"完成：{label}（{time.monotonic() - t0:.0f} 秒）")
        finally:
            self.holder = None
            self.lock.release()

    def note(self, kind: str, text: str, ok: bool = True) -> None:
        activity.record(kind, text, user=self.username, ip=self.ip, host=self.hostname, ok=ok)

    def queue(self) -> dict[str, Any]:
        return {"holder": self.holder, "waiting": list(self.waiting)}

    def task_queue(self, task_id: int) -> dict[str, Any] | None:
        """Where a task stands in the CATIA queue: using it, or waiting behind ``ahead`` callers."""
        if self.holder and self.holder.get("task_id") == task_id:
            return {"state": "running", "since": self.holder["since"]}
        for i, w in enumerate(self.waiting):
            if w.get("task_id") == task_id:
                return {"state": "waiting", "ahead": i + (1 if self.holder else 0), "holder": self.holder, "since": w["since"]}
        return None

    def summary(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "user": self.username,
            "hostname": self.hostname,
            "stack": self.stack,
            "workdir": self.workdir,
            "mcp_ready": self.mcp.ready.is_set(),
            "mcp_server": self.mcp.server_info.get("name"),
            "tools": len(self.mcp.tools),
            "busy_task": self.busy_task,
            "bridge_version": self.hello.get("bridge_version"),
            "mcp_package": self.package,
            "updating": self.updating,
            "queue": self.queue(),
        }


UNUSED_TOKEN_DAYS = 7  # a downloaded installer / config whose token never connected
LOCAL_TOKEN = "local"  # the local edition's built-in bridge (local.py): never revoked automatically


def unused_too_long(t: BridgeToken) -> bool:
    if t.last_used_at is not None or t.name == LOCAL_TOKEN or t.created_at is None:
        return False
    created = t.created_at if t.created_at.tzinfo else t.created_at.replace(tzinfo=UTC)
    return utcnow() - created > timedelta(days=UNUSED_TOKEN_DAYS)


class NodeHub:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self.sm = sessionmaker
        self.conns: dict[int, NodeConnection] = {}
        self.listeners: list[Callable[[int], Awaitable[None]]] = []  # called with user_id when a node is ready
        self.tools_listeners: list[Callable[[list[dict[str, Any]]], Awaitable[Any]]] = []  # tools after each MCP start
        # once per connection, right away: package and bridge updates must not wait for catia-mcp, since a fresh
        # bridge has none until the platform pushes it
        self.connect_listeners: list[Callable[[NodeConnection], Awaitable[Any]]] = []

    def for_user(self, user_id: int, stack: str = "catia") -> NodeConnection | None:
        """The node that runs a user's tasks of a stack: their own PC (CATIA runs there), or for server-side stacks
        such as Teamcenter also a shared node of another user (e.g. one bridge next to the test server)."""
        mine = [c for c in self.conns.values() if c.stack == stack and c.user_id == user_id]
        if not mine and stack != "catia":
            mine = [c for c in self.conns.values() if c.stack == stack]
        mine.sort(key=lambda c: (not c.mcp.ready.is_set(), c.busy_task is not None))
        return mine[0] if mine else None

    async def _authenticate(self, hello: dict[str, Any], ip: str = "") -> tuple[int, str, int] | None:
        token = hello.get("token") or ""
        async with self.sm() as s:
            row = (await s.execute(select(BridgeToken).where(BridgeToken.token_hash == hash_token(token)))).scalar_one_or_none()
            if row is not None and not row.revoked and unused_too_long(row):
                row.revoked = True
                await s.commit()
                why = f"令牌“{row.name}”下载后 {UNUSED_TOKEN_DAYS} 天没有使用，已过期：请重新下载安装包"
                activity.record("bridge", why, ip=ip, ok=False)
            if row is None or row.revoked:
                return None
            row.last_used_at = utcnow()
            user = await s.get(User, row.user_id)
            if user is None or user.disabled:
                return None
            hostname = str(hello.get("hostname") or "unknown")[:200]
            row.last_ip, row.last_host = ip[:64] or row.last_ip, hostname
            if row.name != LOCAL_TOKEN:  # a new install on this PC: its earlier tokens are no longer needed
                older = (
                    (
                        await s.execute(
                            select(BridgeToken).where(
                                BridgeToken.user_id == user.id,
                                BridgeToken.id < row.id,
                                BridgeToken.revoked.is_(False),
                                BridgeToken.last_host == hostname,
                                BridgeToken.name != LOCAL_TOKEN,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for o in older:
                    o.revoked = True
                if older:
                    names = "、".join(o.name for o in older)
                    activity.record("bridge", f"作废这台电脑的旧令牌：{names}", user=user.username, ip=ip, host=hostname)
            node = (await s.execute(select(Node).where(Node.user_id == user.id, Node.hostname == hostname))).scalar_one_or_none()
            if node is None:
                node = Node(user_id=user.id, hostname=hostname)
                s.add(node)
            node.online = True
            node.last_seen_at = utcnow()
            node.ip = ip[:64] or node.ip
            node.info = {k: hello.get(k) for k in ("bridge_version", "workdir", "info")}
            await s.commit()
            return user.id, user.username, node.id

    async def _set_offline(self, node_id: int) -> None:
        async with self.sm() as s:
            node = await s.get(Node, node_id)
            if node:
                node.online = False
                node.last_seen_at = utcnow()
                await s.commit()

    async def serve(self, ws: WebSocket) -> None:
        await ws.accept()
        try:
            hello = json.loads(await asyncio.wait_for(ws.receive_text(), 20))
        except Exception:  # noqa: BLE001
            await ws.close(code=4400)
            return
        if hello.get("type") != "hello":
            await ws.close(code=4400)
            return
        ip = activity.client_ip(ws.headers, ws.client)
        auth = await self._authenticate(hello, ip)
        if auth is None:
            activity.record("bridge", "连接被拒绝：令牌无效或已吊销", ip=ip, host=str(hello.get("hostname") or ""), ok=False)
            await ws.send_text(json.dumps({"type": "reject", "reason": "invalid or revoked token"}))
            await ws.close(code=4401)
            return
        user_id, username, node_id = auth
        old = self.conns.pop(node_id, None)
        if old:  # same PC reconnected: drop the stale socket
            old.close()
        conn = NodeConnection(ws, node_id, user_id, username, str(hello.get("hostname")), hello)
        conn.ip = ip
        conn.server_url = server_url(ws.url.scheme, ws.url.netloc)
        conn.note("bridge", f"Bridge {hello.get('bridge_version') or '?'} 已连接")
        conn.on_tools = self._tools_ready
        self.conns[node_id] = conn
        await conn.send({"type": "welcome", "node_id": node_id, "user": username, "protocol": PROTOCOL_VERSION})
        log.info("node %s connected (%s@%s)", node_id, username, conn.hostname)
        notify = asyncio.create_task(self._notify_when_ready(conn))
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                await conn.handle(msg)
        except WebSocketDisconnect:
            pass
        finally:
            notify.cancel()
            conn.close()
            if self.conns.get(node_id) is conn:
                del self.conns[node_id]
                await self._set_offline(node_id)
            conn.note("bridge", "Bridge 已断开", ok=False)
            log.info("node %s disconnected", node_id)

    async def _tools_ready(self, tools: list[dict[str, Any]]) -> None:
        for cb in self.tools_listeners:
            await cb(tools)

    async def _notify_when_ready(self, conn: NodeConnection) -> None:
        for cb in self.connect_listeners:
            try:
                await cb(conn)
            except Exception:  # noqa: BLE001
                log.exception("node listener failed")
        await conn.mcp.ready.wait()
        for cb in self.listeners:
            try:
                await cb(conn.user_id)
            except Exception:  # noqa: BLE001
                log.exception("node listener failed")
