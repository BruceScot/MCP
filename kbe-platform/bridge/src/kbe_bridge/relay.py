"""The bridge loop: outbound WebSocket to the platform <-> local catia-mcp (stdio) + file/consent requests."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import websockets

from . import __version__
from .builder import build, discover
from .config import BridgeConfig
from .consent import ask
from .files import FileOpError, file_get, file_put

log = logging.getLogger("kbe.bridge")
LINE_LIMIT = 64 * 1024 * 1024  # screenshots / big trees come back as one JSON line


class Rejected(RuntimeError):
    """The server refused our token: retrying will not help."""


class Bridge:
    def __init__(self, cfg: BridgeConfig):
        self.cfg = cfg
        self.ws: Any = None
        self.proc: asyncio.subprocess.Process | None = None
        self._send_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self.node_id: int | None = None
        self.toolchain = discover(cfg.dotnet_compiler, cfg.dotnet_interop_dir, fake=cfg.fake_catia)

    # ------------------------------------------------------------------ io
    async def send(self, msg: dict[str, Any]) -> None:
        if self.ws is None:
            return
        async with self._send_lock:
            await self.ws.send(json.dumps(msg, ensure_ascii=False))

    async def start_mcp(self) -> None:
        cmd = self.cfg.mcp_cmd()
        self.cfg.workdir.mkdir(parents=True, exist_ok=True)
        log.info("starting catia-mcp: %s", " ".join(cmd))
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.cfg.mcp_env(),
            cwd=str(self.cfg.workdir),
            limit=LINE_LIMIT,
        )
        await self.send({"type": "mcp_state", "state": "ready"})

    async def stop_mcp(self) -> None:
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 10)

    async def pump_stdout(self) -> None:
        while True:
            proc = self.proc
            if proc is None or proc.stdout is None:
                await asyncio.sleep(0.2)
                continue
            line = await proc.stdout.readline()
            if not line:
                code = await proc.wait()
                if self.proc is proc:
                    log.warning("catia-mcp exited with %s; restarting in 3 s", code)
                    await self.send({"type": "mcp_state", "state": "exited", "detail": f"exit code {code}"})
                    await asyncio.sleep(3)
                    if self.proc is proc:
                        await self.start_mcp()
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                log.debug("catia-mcp stdout (not JSON): %s", line[:200])
                continue
            await self.send({"type": "mcp", "data": data})

    async def pump_stderr(self) -> None:
        while True:
            proc = self.proc
            if proc is None or proc.stderr is None:
                await asyncio.sleep(0.2)
                continue
            line = await proc.stderr.readline()
            if not line:
                await asyncio.sleep(0.2)
                continue
            log.info("[catia-mcp] %s", line.decode("utf-8", "replace").rstrip())

    async def to_mcp(self, data: dict[str, Any]) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            if "id" in data and "method" in data:
                await self.send(
                    {
                        "type": "mcp",
                        "data": {
                            "jsonrpc": "2.0",
                            "id": data["id"],
                            "error": {"code": -32000, "message": "catia-mcp is not running"},
                        },
                    }
                )
            return
        proc.stdin.write((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))
        await proc.stdin.drain()

    # ------------------------------------------------------------ requests
    async def handle_request(self, msg: dict[str, Any]) -> None:
        rid, op, args = msg.get("id"), msg.get("op"), msg.get("args") or {}
        try:
            if op == "file_put":
                result = file_put(self.cfg.workdir, args)
            elif op == "file_get":
                result = file_get(self.cfg.workdir, args)
            elif op == "consent":
                result = {
                    "approved": await ask(
                        self.cfg.consent, args.get("title", "KBE"), args.get("summary", ""), float(args.get("timeout", 120))
                    )
                }
            elif op == "build":
                result = await build(self.cfg.workdir, self.toolchain, args, float(args.get("timeout", 180)))
            elif op == "restart_mcp":
                await self.stop_mcp()
                await self.start_mcp()
                result = {"restarted": True}
            else:
                raise FileOpError(f"unknown op {op!r}")
            await self.send({"type": "res", "id": rid, "ok": True, "result": result})
        except Exception as exc:  # noqa: BLE001 - report to the server
            log.warning("request %s failed: %s", op, exc)
            await self.send({"type": "res", "id": rid, "ok": False, "error": str(exc)})

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ---------------------------------------------------------------- main
    async def session(self) -> None:
        async with websockets.connect(self.cfg.server_url, max_size=LINE_LIMIT, ping_interval=20, ping_timeout=60) as ws:
            self.ws = ws
            await self.send(
                {
                    "type": "hello",
                    "token": self.cfg.token,
                    "hostname": self.cfg.hostname,
                    "bridge_version": __version__,
                    "workdir": str(self.cfg.workdir),
                    "info": {
                        "consent": self.cfg.consent,
                        "fake_catia": self.cfg.fake_catia,
                        "dotnet": self.toolchain.capabilities(),
                    },
                }
            )
            reply = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if reply.get("type") != "welcome":
                raise Rejected(reply.get("reason", "rejected"))
            self.node_id = reply.get("node_id")
            log.info("connected to %s as node %s (user %s)", self.cfg.server_url, self.node_id, reply.get("user"))
            await self.start_mcp()
            pumps = [asyncio.create_task(self.pump_stdout()), asyncio.create_task(self.pump_stderr())]
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    if msg.get("type") == "mcp":
                        await self.to_mcp(msg.get("data") or {})
                    elif msg.get("type") == "req":
                        self._spawn(self.handle_request(msg))
            finally:
                for p in pumps:
                    p.cancel()
                for t in list(self._tasks):
                    t.cancel()
                await self.stop_mcp()
                self.ws = None

    async def run_forever(self) -> None:
        delay = 1.0
        while True:
            try:
                await self.session()
                delay = 1.0
            except Rejected as exc:
                log.error("server rejected the bridge: %s (check the token)", exc)
                raise
            except (OSError, websockets.exceptions.WebSocketException, TimeoutError) as exc:
                log.warning("connection lost: %s; reconnecting in %.0f s", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)
