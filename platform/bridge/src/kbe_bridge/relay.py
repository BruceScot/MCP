"""The bridge loop: outbound WebSocket to the platform <-> local catia-mcp (stdio) + file/consent requests."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import shutil
from collections import deque
from pathlib import Path
from typing import Any

import websockets

from . import __version__
from .builder import build, build_loader, discover
from .config import BridgeConfig
from .consent import ask
from .files import FileOpError, file_get, file_put
from .javabuild import build_java, discover_java
from .packages import PackageStore, download, ext_suffix, http_base
from .selfupdate import UpdateRestart, stage
from .selfupdate import home as update_home

log = logging.getLogger("kbe.bridge")
LINE_LIMIT = 64 * 1024 * 1024  # screenshots / big trees come back as one JSON line
DEV_MODULE = re.compile(r"gen_[A-Za-z0-9_]{1,60}")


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
        self.java = discover_java(cfg.javac, cfg.soa_libs_dir(), cfg.java_release)
        self.packages = PackageStore(cfg.packages_dir)
        self.stderr_tail: deque[str] = deque(maxlen=8)  # reported when catia-mcp exits
        self.dev_tools = False  # catia-mcp runs with the generated tool modules under test (never after a restart)
        self.restart_for_update = False  # a new bridge is staged: leave so that the launcher installs it

    def package(self) -> dict[str, Any] | None:
        return self.packages.current() if self.cfg.uses_packages else None

    def _package_info(self) -> dict[str, Any] | None:
        p = self.package()
        return {"version": p["version"], "sha256": p["sha256"]} if p else None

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
        self.stderr_tail.clear()
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.cfg.mcp_env(
                (self.package() or {}).get("dir"),
                str(self.dev_dir) if self.dev_tools else None,
                (self.package() or {}).get("version"),
            ),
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
                    tail = " | ".join(self.stderr_tail)[-1500:]
                    detail = f"exit code {code}" + (f": {tail}" if tail else "")
                    await self.send({"type": "mcp_state", "state": "exited", "detail": detail})
                    self.dev_tools = False  # a module under test that crashed catia-mcp is not loaded again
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
            text = line.decode("utf-8", "replace").rstrip()
            self.stderr_tail.append(text)
            log.info("[catia-mcp] %s", text)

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
                result = await ask(
                    self.cfg.consent, args.get("title", "KBE"), args.get("summary", ""), float(args.get("timeout", 120))
                )
            elif op == "build" and args.get("language") == "tcjava":
                result = await build_java(self.cfg.workdir, self.java, args, float(args.get("timeout", 180)))
            elif op == "loader":
                result = await build_loader(self.cfg.workdir, self.toolchain, args)
            elif op == "build":
                result = await build(self.cfg.workdir, self.toolchain, args, float(args.get("timeout", 180)))
            elif op == "restart_mcp":
                await self.stop_mcp()
                await self.start_mcp()
                result = {"restarted": True}
            elif op == "mcp_dev":
                result = await self.load_dev_tools(args.get("modules") or {})
            elif op == "mcp_install":
                result = await self.install_package(args)
            elif op == "bridge_update":
                result = await self.update_bridge(args)
            elif op == "mcp_rollback":
                previous = self.packages.rollback()
                await self.stop_mcp()
                await self.start_mcp()
                result = {"package": previous and {k: previous[k] for k in ("version", "sha256")}}
            else:
                raise FileOpError(f"unknown op {op!r}")
            await self.send({"type": "res", "id": rid, "ok": True, "result": result})
            if op == "bridge_update":
                await asyncio.sleep(1)  # let the reply reach the platform, then hand over to the launcher
                if self.ws is not None:
                    await self.ws.close()
        except Exception as exc:  # noqa: BLE001 - report to the server
            log.warning("request %s failed: %s", op, exc)
            await self.send({"type": "res", "id": rid, "ok": False, "error": str(exc)})

    async def install_package(self, args: dict[str, Any]) -> dict[str, Any]:
        """Download, check and activate a catia-mcp package, then restart catia-mcp on it (the platform holds
        the node's CATIA lock meanwhile, so no tool call is cut off)."""
        if not self.cfg.uses_packages:
            raise FileOpError("this bridge runs the CATIA simulator or a custom catia-mcp command")
        url = http_base(self.cfg.server_url) + args["path"]
        data = await asyncio.to_thread(download, url, self.cfg.token)
        entry = await asyncio.to_thread(self.packages.install, data, args["sha256"])
        self.packages.activate(entry)
        log.info("catia-mcp package %s installed; restarting catia-mcp", entry["version"])
        await self.stop_mcp()
        await self.start_mcp()
        return {"package": {"version": entry["version"], "sha256": entry["sha256"]}}

    async def update_bridge(self, args: dict[str, Any]) -> dict[str, Any]:
        """Download and stage a new bridge; the launcher swaps it in after this process exits."""
        root = update_home()
        if root is None:
            raise FileOpError("这个 Bridge 不是用 kbe-bridge.cmd 启动的，不能自动更新，请重新下载安装")
        url = http_base(self.cfg.server_url) + args["path"]
        data = await asyncio.to_thread(download, url, self.cfg.token)
        version = await asyncio.to_thread(stage, root, data, args["sha256"])
        self.restart_for_update = True
        log.info("KBE Bridge %s staged; restarting through the launcher", version)
        return {"staged": version}

    @property
    def dev_dir(self) -> Path:
        return self.cfg.workdir / "kbe_dev_tools"

    async def load_dev_tools(self, modules: dict[str, str]) -> dict[str, Any]:
        """Restart catia-mcp with the given generated tool modules loaded (``{}`` = back to the normal tools)."""
        if self.cfg.stack != "catia":
            raise FileOpError("only a CATIA node can load catia-mcp tool modules")
        for name in modules:
            if not DEV_MODULE.fullmatch(name):
                raise FileOpError(f"bad module name {name!r} (gen_ + letters, digits, _)")
        shutil.rmtree(self.dev_dir, ignore_errors=True)
        if modules:
            self.dev_dir.mkdir(parents=True, exist_ok=True)
            for name, code in modules.items():
                (self.dev_dir / f"{name}.py").write_text(code, encoding="utf-8")
        self.dev_tools = bool(modules)
        await self.stop_mcp()
        await self.start_mcp()
        return {"modules": sorted(modules)}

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
                    "mcp_package": self._package_info(),
                    "info": {
                        "consent": self.cfg.consent,
                        "stack": self.cfg.stack,
                        "fake_catia": self.cfg.fake_catia,
                        "fake_teamcenter": self.cfg.fake_teamcenter,
                        "dotnet": self.toolchain.capabilities(),
                        "java": self.java.capabilities(),
                        "packages": self.cfg.uses_packages,
                        "ext_suffix": ext_suffix(),
                        "mcp_dev": self.cfg.stack == "catia",
                        "self_update": update_home() is not None,
                        "with_platform": self.cfg.with_platform,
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
        from .diagnose import ELEVATED_WARNING, is_elevated

        if self.cfg.stack == "catia" and not self.cfg.fake_catia and is_elevated():
            log.warning(ELEVATED_WARNING)
        delay = 1.0
        while True:
            try:
                await self.session()
                delay = 1.0
                if self.restart_for_update:
                    raise UpdateRestart
            except Rejected as exc:
                log.error("server rejected the bridge: %s (check the token)", exc)
                raise
            except (OSError, websockets.exceptions.WebSocketException, TimeoutError) as exc:
                if self.restart_for_update:
                    raise UpdateRestart from exc
                log.warning("connection lost: %s; reconnecting in %.0f s", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)
