"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, capabilities, settings_store
from .api import assistant, kb, mcp_packages, nodes, releases, requirements, semantics, system, tasks, toolgen
from .api import capabilities as capabilities_api
from .config import Settings, get_settings
from .db import init_db
from .kb import glossary as kb_glossary
from .kb import library
from .models import SystemMeta
from .nodes import catalog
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
        svc.hub.ready_listeners.append(rollout.ensure)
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
            if loop := svc.extras.get("library_loop"):
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
            await engine.stop()
            await svc.aclose()

    app = FastAPI(title="KBE Platform", version=__version__, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])
    for r in (
        system.router,
        requirements.router,
        tasks.router,
        nodes.router,
        kb.router,
        releases.router,
        assistant.router,
        capabilities_api.router,
        mcp_packages.router,
        semantics.router,
        toolgen.router,
    ):
        app.include_router(r)

    dist = settings.web_dist
    if dist and Path(dist).is_dir():
        app.mount("/assets", StaticFiles(directory=Path(dist) / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            f = Path(dist) / path
            return FileResponse(f if path and f.is_file() else Path(dist) / "index.html")

    return app
