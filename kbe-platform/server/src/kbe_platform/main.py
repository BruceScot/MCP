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

from . import __version__, activity, capabilities, prompt_store, settings_store
from .api import (
    assistant,
    auth,
    bridge_packages,
    builds,
    kb,
    mcp_packages,
    nodes,
    prompts,
    releases,
    requirements,
    runtime,
    semantics,
    system,
    tasks,
    toolgen,
)
from .api import capabilities as capabilities_api
from .api.deps import current_user, require_admin, require_developer
from .config import Settings, get_settings
from .db import init_db
from .kb import glossary as kb_glossary
from .kb import library, recipes
from .llm.gateway import LLMError
from .models import SystemMeta
from .nodes import catalog, updates
from .nodes.packages import PackageRollout
from .services import Services, start_kb_job
from .workflow.engine import WorkflowEngine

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
            await kb_glossary.load(s)  # custom glossary terms (Knowledge page) before anything is tokenised
            await prompt_store.reload(s)  # prompt versions published on the web
            if retired := await recipes.retire_textbook(settings, s):
                log.info("%d textbook recipes switched off (Knowledge page: search the title for 教材)", retired)
            seeded = await svc.kb.seed(s)
            await s.commit()
            backfilled = await svc.kb.backfill_terms(s)
            embed_needed = svc.kb.embedder.enabled and (
                await svc.kb.embedding_changed(s) or await svc.kb.count_missing_embeddings(s) > 0
            )
            if svc.kb.embedder.enabled and not embed_needed and await s.get(SystemMeta, "embedding") is None:
                await svc.kb._set_embedding_meta(s)  # vectors were made with the current model all along
                await s.commit()
        if backfilled:
            log.info("BM25 terms stored for %d existing chunks", backfilled)
        if embed_needed:  # new or changed embedding model: vectorise in the background, search works meanwhile
            start_kb_job(svc, "embed")
            log.info("embedding missing vectors in the background (%s)", settings.embed_model)
        if applied:
            await svc.rebuild_llm()
            log.info("System page settings applied: %s", ", ".join(applied))
        if seeded:
            log.info("knowledge base seeded: %s", seeded)
        engine = WorkflowEngine(svc)
        svc.extras["engine"] = engine
        svc.hub.tools_listeners.append(lambda tools: catalog.remember(svc.sm, tools))
        svc.hub.tools_listeners.append(lambda tools: capabilities.on_node_tools(svc.sm, tools))
        svc.extras["packages"] = rollout = PackageRollout(svc)
        svc.hub.connect_listeners.append(rollout.ensure)
        svc.extras["bridges"] = bridges = updates.BridgeRollout(svc)
        svc.hub.connect_listeners.append(bridges.ensure)
        svc.extras["release_watch"] = asyncio.create_task(updates.watch(svc), name="kbe-release-watch")
        if start_engine:
            await engine.start()
            svc.extras["library_loop"] = asyncio.create_task(library.run_forever(svc), name="kb-library")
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
            for key in ("library_loop", "release_watch"):
                if loop := svc.extras.get(key):
                    loop.cancel()
                    await asyncio.gather(loop, return_exceptions=True)
            await engine.stop()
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
    developer = [Depends(require_developer)]
    admin = [Depends(require_admin)]
    login = [Depends(current_user)]
    for r, deps in (
        (system.router, []),
        (auth.router, []),
        (requirements.router, developer),
        (tasks.router, developer),
        (nodes.router, []),
        (kb.router, admin),  # developers do not see the knowledge base
        (releases.router, login),
        (assistant.router, developer),
        (capabilities_api.router, developer),
        (mcp_packages.router, []),
        (semantics.router, []),
        (toolgen.router, []),
        (prompts.router, []),
        (bridge_packages.router, []),
        (builds.router, []),
        (runtime.router, []),  # a running KBE program: run token, not a login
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
