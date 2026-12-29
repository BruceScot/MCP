"""Minimal MCP client (JSON-RPC 2.0) over an arbitrary message transport.

The platform talks to catia-mcp through the bridge tunnel, so instead of the SDK's
stdio/HTTP transports we only need: initialize, tools/list, tools/call, answering pings.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from collections.abc import Awaitable, Callable
from typing import Any

from kbe_shared import progress

from .protocol import MCP_PROTOCOL_VERSION

Send = Callable[[dict[str, Any]], Awaitable[None]]


class McpError(RuntimeError):
    pass


class ToolCallError(McpError):
    """The tool ran and reported an error (isError=true)."""


class McpClient:
    def __init__(self, send: Send, client_name: str = "kbe-platform"):
        self._send = send
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self.client_name = client_name
        self.server_info: dict[str, Any] = {}
        self.tools: list[dict[str, Any]] = []
        self.ready = asyncio.Event()

    # ------------------------------------------------------------ transport
    async def feed(self, msg: dict[str, Any]) -> None:
        """Handle one JSON-RPC message coming from the server."""
        if "method" in msg:
            if "id" in msg:  # server -> client request
                if msg["method"] == "ping":
                    await self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                else:
                    await self._send(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32601, "message": f"method {msg['method']} not supported"},
                        }
                    )
            return  # notifications (logging, progress, list_changed) are ignored
        fut = self._pending.pop(msg.get("id"), None)
        if fut and not fut.done():
            if "error" in msg:
                fut.set_exception(McpError(msg["error"].get("message", str(msg["error"]))))
            else:
                fut.set_result(msg.get("result"))

    def fail_all(self, reason: str) -> None:
        self.ready.clear()
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(McpError(reason))
        self._pending.clear()

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 120.0) -> Any:
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError as exc:
            self._pending.pop(rid, None)
            raise McpError(f"{method}: no answer within {timeout:.0f}s") from exc

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ------------------------------------------------------------- protocol
    async def initialize(self) -> dict[str, Any]:
        result = await self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": "0.1"},
            },
            timeout=60,
        )
        self.server_info = result.get("serverInfo", {}) | {
            "protocolVersion": result.get("protocolVersion"),
            "instructions": result.get("instructions", ""),
        }
        await self.notify("notifications/initialized")
        self.tools = await self.list_tools()
        self.ready.set()
        return self.server_info

    async def list_tools(self) -> list[dict[str, Any]]:
        tools, cursor = [], None
        while True:
            res = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 600.0,
        images: list[dict[str, str]] | None = None,
    ) -> Any:
        """Returns the structured result (structuredContent, or JSON parsed from text content).
        Image contents (screenshots) are appended to ``images`` as {mimeType, data} when a list is given."""
        with progress.doing(f"执行节点运行工具：{name}"):
            res = await self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
        if images is not None:
            images += [
                {"mimeType": c.get("mimeType", "image/png"), "data": c.get("data", "")}
                for c in res.get("content", [])
                if c.get("type") == "image"
            ]
        payload = decode_tool_result(res)
        if res.get("isError"):
            raise ToolCallError(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False))
        return payload


def decode_tool_result(res: dict[str, Any]) -> Any:
    sc = res.get("structuredContent")
    if sc is not None:
        # FastMCP wraps non-object returns as {"result": ...}
        return sc["result"] if isinstance(sc, dict) and set(sc) == {"result"} else sc
    texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
    images = [c for c in res.get("content", []) if c.get("type") == "image"]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return texts[0]
    if texts:
        return "\n".join(texts)
    if images:
        return {"images": len(images)}
    return None
