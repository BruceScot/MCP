"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from kbe_shared import settings_store
from kbe_shared.config import Settings, get_settings
from kbe_shared.db import init_db
from kbe_shared.llm.gateway import LLMError

from . import __version__, activity, plugin
from .api import auth, bridge_packages, builds, mcp_packages, nodes, releases, system
from .api.deps import current_user, require_admin, require_developer
from .nodes import catalog, updates
from .nodes.packages import PackageRollout
from .services import Services

log = logging.getLogger("kbe")

# Some Windows machines map .js to text/plain in the registry, which blocks ES module loading.
# (StaticFiles looks the type up per request, so registering it at import time is early enough.)
for _ext, _mime in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css")):
    mimetypes.add_type(_mime, _ext)


def _quiet_connection_resets(loop: asyncio.AbstractEventLoop) -> None:
    """Windows (Proactor loop): when a browser or local service drops a connection, closing the socket raises
    ConnectionResetError inside asyncio's own callback and is logged with a traceback (site log: ~200 a day).
    Nothing is lost, so log those at debug level; every other loop error keeps the default handling."""

    def handler(lp: asyncio.AbstractEventLoop, context: dict) -> None:
        if isinstance(context.get("exception"), ConnectionResetError):
            log.debug("connection reset by peer: %s", context.get("message"))
            return
        lp.default_exception_handler(context)

    loop.set_exception_handler(handler)


def create_app(settings: Settings | None = None, *, start_engine: bool = True) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _quiet_connection_resets(asyncio.get_running_loop())
        svc = Services.build(settings)
        app.state.svc = svc
        await init_db(svc.engine)
        async with svc.sm() as s:
            svc.extras["settings_base"] = {k: getattr(svc.settings, k) for k in settings_store.KEYS}
            applied = await settings_store.load_and_apply(svc.settings, s)
        if applied:
            await svc.rebuild_llm()
            log.info("System page settings applied: %s", ", ".join(applied))
        svc.hub.tools_listeners.append(lambda tools: catalog.remember(svc.sm, tools))
        svc.extras["packages"] = rollout = PackageRollout(svc)
        svc.hub.connect_listeners.append(rollout.ensure)
        svc.extras["bridges"] = bridges = updates.BridgeRollout(svc)
        svc.hub.connect_listeners.append(bridges.ensure)
        await svc.plugin.start(svc, start_engine)
        svc.extras["release_watch"] = asyncio.create_task(updates.watch(svc), name="kbe-release-watch")
        log.info(
            "KBE platform %s started (db=%s, llm=%s/%s)",
            __version__,
            svc.engine.dialect.name,
            settings.llm_provider,
            settings.llm_model,
        )
        try:
            yield
        finally:
            if watch := svc.extras.get("release_watch"):
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)
            await svc.plugin.stop(svc)
            await svc.aclose()

    app = FastAPI(title="KBE Platform", version=__version__, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(LLMError)
    async def llm_failed(request: Request, exc: LLMError):
        """A model call that failed (refused key, IP not allowed, service down): a readable answer, not a 500."""
        text = str(exc)
        logging.getLogger("kbe").warning("model call failed on %s: %s", request.url.path, text[:300])
        hint = ""
        if "IP" in text and ("允许" in text or "allow" in text.lower()):
            hint = (
                "模型服务只允许白名单中的 IP 调用：请在模型平台把本服务器的 IP 加入这个密钥（令牌）的允许列表，"
                "或换一个不限 IP 的密钥。"
            )
        elif "HTTP 401" in text or "HTTP 403" in text:
            hint = "模型服务拒绝了请求：请在“系统 → 模型”中检查地址和密钥，或在模型平台检查密钥的权限。"
        return JSONResponse({"detail": f"调用大模型失败。{hint}（{text[:400]}）"}, status_code=502)

    @app.middleware("http")
    async def api_log(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/api/"):
            # API answers are live state: no browser / proxy caching (pages opened by IP were served stale)
            response.headers["Cache-Control"] = "no-store"
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                activity.record(
                    "web",
                    f"{request.method} {path} → {response.status_code}",
                    user=getattr(request.state, "username", ""),
                    ip=activity.client_ip(request.headers, request.client),
                    ok=response.status_code < 400,
                )
        return response

    # who may call what (api/deps.py): developer routers need 开发人员 or 管理员; the rest check per route
    access = {"developer": [Depends(require_developer)], "admin": [Depends(require_admin)], "": []}
    login = [Depends(current_user)]
    for r, deps in (
        (system.router, []),
        (auth.router, []),
        (nodes.router, []),
        (releases.router, login),
        (mcp_packages.router, []),
        (bridge_packages.router, []),
        (builds.router, []),
        *((r, access[who]) for r, who in plugin.load().routers()),
    ):
        app.include_router(r, dependencies=deps)

    dist = settings.web_dist
    if dist and Path(dist).is_dir():
        app.mount("/assets", StaticFiles(directory=Path(dist) / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            f = Path(dist) / path
            return FileResponse(f if path and f.is_file() else Path(dist) / "index.html")

    return app
