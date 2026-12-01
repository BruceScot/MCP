"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import assistant, kb, nodes, releases, requirements, system, tasks
from .config import Settings, get_settings
from .db import init_db
from .services import Services
from .workflow.engine import WorkflowEngine

log = logging.getLogger("kbe")


def create_app(settings: Settings | None = None, *, start_engine: bool = True) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = Services.build(settings)
        app.state.svc = svc
        await init_db(svc.engine)
        async with svc.sm() as s:
            seeded = await svc.kb.seed(s)
            await s.commit()
        if seeded:
            log.info("knowledge base seeded: %s", seeded)
        engine = WorkflowEngine(svc)
        svc.extras["engine"] = engine
        if start_engine:
            await engine.start()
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
            await engine.stop()
            await svc.aclose()

    app = FastAPI(title="KBE Platform", version=__version__, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])
    for r in (system.router, requirements.router, tasks.router, nodes.router, kb.router, releases.router, assistant.router):
        app.include_router(r)

    dist = settings.web_dist
    if dist and Path(dist).is_dir():
        app.mount("/assets", StaticFiles(directory=Path(dist) / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            f = Path(dist) / path
            return FileResponse(f if path and f.is_file() else Path(dist) / "index.html")

    return app
