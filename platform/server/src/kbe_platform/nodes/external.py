"""Clients for external MCP servers (company agent platform services, PLM, ...): stdio and Streamable HTTP.

Reuses the transport-agnostic ``McpClient``; only the transports live here. Configured with
``KBE_EXTERNAL_MCP`` (see config.py). Connections are opened lazily and re-opened after failures.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from typing import Any

import httpx
from kbe_shared.netutil import client_kwargs

from .mcp_client import McpClient, McpError

log = logging.getLogger("kbe.mcp_ext")


class _HttpTransport:
    """MCP Streamable HTTP: every client message is a POST; replies come back as JSON or an SSE stream."""

    def __init__(self, url: str, headers: dict[str, str] | None, timeout: float):
        self.url = url
        self.client = httpx.AsyncClient(timeout=timeout, headers=headers or {}, **client_kwargs(url))
        self.session_id: str | None = None
        self.protocol: str | None = None
        self.mcp: McpClient | None = None

    async def send(self, msg: dict[str, Any]) -> None:
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        async with self.client.stream("POST", self.url, json=msg, headers=headers) as r:
            if r.status_code >= 400:
                body = (await r.aread()).decode("utf-8", "replace")[:300]
                raise McpError(f"HTTP {r.status_code}: {body}")
            sid = r.headers.get("mcp-session-id")
            if sid:
                self.session_id = sid
            ctype = r.headers.get("content-type", "")
            if r.status_code == 202 or "id" not in msg:
                await r.aread()
                return
            if "text/event-stream" in ctype:
                data: list[str] = []
                async for line in r.aiter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif not line.strip() and data:
                        await self._feed("\n".join(data))
                        data = []
                if data:
                    await self._feed("\n".join(data))
            else:
                await self._feed((await r.aread()).decode("utf-8"))

    async def _feed(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        for m in payload if isinstance(payload, list) else [payload]:
            if isinstance(m, dict) and "result" in m and isinstance(m["result"], dict) and "protocolVersion" in m["result"]:
                self.protocol = m["result"]["protocolVersion"]
            await self.mcp.feed(m)

    async def close(self) -> None:
        await self.client.aclose()


class _StdioTransport:
    def __init__(self, command: list[str], env: dict[str, str] | None):
        self.command = command
        self.env = env
        self.proc: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task | None = None
        self.mcp: McpClient | None = None

    async def start(self) -> None:
        env = {**os.environ, **(self.env or {})}
        # MCP stdio is UTF-8; Python child processes on Chinese Windows default to GBK when piped.
        env.setdefault("PYTHONIOENCODING", "utf-8")
        self.proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            limit=64 * 1024 * 1024,
        )
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                self.mcp.fail_all("external MCP process exited")
                return
            with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
                await self.mcp.feed(json.loads(line))

    async def send(self, msg: dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
            raise McpError("external MCP process is not running")
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def close(self) -> None:
        if self.reader:
            self.reader.cancel()
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            with contextlib.suppress(Exception):
                await self.proc.wait()


class ExternalMcp:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.name: str = cfg["name"]
        self.client: McpClient | None = None
        self._transport: Any = None
        self._lock = asyncio.Lock()

    async def connect(self) -> McpClient:
        async with self._lock:
            if self.client is not None and self.client.ready.is_set():
                return self.client
            await self.close()
            kind = self.cfg.get("transport", "http")
            if kind == "stdio":
                tr = _StdioTransport(list(self.cfg["command"]), self.cfg.get("env"))
                await tr.start()
            elif kind == "http":
                tr = _HttpTransport(self.cfg["url"], self.cfg.get("headers"), float(self.cfg.get("timeout", 120)))
            else:
                raise McpError(f"{self.name}: unknown transport {kind!r}")
            client = McpClient(tr.send, client_name="kbe-platform")
            tr.mcp = client
            self._transport, self.client = tr, client
            try:
                await client.initialize()
            except Exception:
                await self.close()
                raise
            log.info("external MCP %s ready: %d tools", self.name, len(client.tools))
            return client

    async def call(self, tool: str, args: dict[str, Any], timeout: float = 120) -> Any:
        client = await self.connect()
        try:
            return await client.call_tool(tool, args, timeout=timeout)
        except McpError as exc:
            if "not running" in str(exc) or "exited" in str(exc) or "HTTP 404" in str(exc):
                await self.close()  # stale session: reconnect next time
            raise

    async def tools(self) -> list[dict[str, Any]]:
        return (await self.connect()).tools

    async def close(self) -> None:
        if self._transport is not None:
            await self._transport.close()
        self._transport, self.client = None, None


class ExternalMcpManager:
    def __init__(self, configs: list[dict[str, Any]]):
        self.servers = {c["name"]: ExternalMcp(c) for c in configs}

    def get(self, name: str) -> ExternalMcp:
        if name not in self.servers:
            raise McpError(f"external MCP server {name!r} is not configured (KBE_EXTERNAL_MCP)")
        return self.servers[name]

    def assistant_tools(self) -> list[tuple[ExternalMcp, list[str]]]:
        return [(s, list(s.cfg.get("assistant_tools") or [])) for s in self.servers.values() if s.cfg.get("assistant_tools")]

    async def status(self) -> list[dict[str, Any]]:
        out = []
        for s in self.servers.values():
            try:
                tools = await asyncio.wait_for(s.tools(), 15)
                out.append({"name": s.name, "ok": True, "tools": [t["name"] for t in tools]})
            except Exception as exc:  # noqa: BLE001
                out.append({"name": s.name, "ok": False, "error": str(exc)})
        return out

    async def aclose(self) -> None:
        for s in self.servers.values():
            await s.close()
