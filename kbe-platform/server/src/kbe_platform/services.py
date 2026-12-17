"""Application service container (built once in main.create_app, shared by API, workflow and MCP servers)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .config import Settings
from .db import is_postgres, make_engine, make_sessionmaker
from .kb.embed import Embedder, Reranker, SparseEncoder
from .kb.jobs import JobManager
from .kb.service import KnowledgeService
from .llm import LLMGateway, make_gateway, models_file
from .llm.gateway import close_later
from .models import TraceEvent
from .nodes.external import ExternalMcpManager
from .nodes.hub import NodeHub


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    sm: async_sessionmaker[AsyncSession]
    llm: LLMGateway
    kb: KnowledgeService
    hub: NodeHub
    external: ExternalMcpManager
    jobs: JobManager
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def build(cls, settings: Settings) -> Services:
        engine = make_engine(settings)
        sm = make_sessionmaker(engine)
        mf = models_file.load(settings)
        if mf:  # embedding / rerank from models.toml, before the knowledge-base clients are created
            models_file.apply(settings, mf)
        llm = make_gateway(settings)
        kb = KnowledgeService(settings, Embedder(settings), Reranker(settings, llm), is_postgres(engine), SparseEncoder(settings))
        external = ExternalMcpManager(settings.external_mcp)
        kb.external = external
        return cls(settings, engine, sm, llm, kb, NodeHub(sm), external, JobManager())

    async def aclose(self) -> None:
        await self.llm.aclose()
        await self.kb.embedder.aclose()
        await self.kb.reranker.aclose()
        await self.kb.sparse.aclose()
        await self.jobs.stop()
        await self.external.aclose()
        await self.engine.dispose()

    async def rebuild_llm(self) -> None:
        """Swap the gateway after settings changed (System page); the reranker follows the new one."""
        old, self.llm = self.llm, make_gateway(self.settings)
        self.kb.reranker.llm = self.llm
        # Stages already running keep using the old gateway until their call returns.
        close_later(old, old.settings.llm_timeout_s + 5)

    def tracer(self, task_id: int | None, stage: str, user_id: int | None = None):
        """Async callback writing TraceEvent rows in their own transaction (kept even if the stage fails)."""

        async def _trace(ev: dict[str, Any]) -> None:
            async with self.sm() as s:
                s.add(TraceEvent(task_id=task_id, user_id=user_id, stage=stage, **_clip(ev)))
                await s.commit()

        return _trace


def _clip(ev: dict[str, Any], limit: int = 2_000_000) -> dict[str, Any]:
    import json

    out = dict(ev)
    for k in ("input", "output"):
        v = out.get(k)
        if v is not None:
            raw = json.dumps(v, ensure_ascii=False, default=str)
            if len(raw) > limit:
                out[k] = {"truncated": raw[:limit]}
            else:
                out[k] = json.loads(raw)
    return out


class Timer:
    def __enter__(self) -> Timer:
        self.t0 = time.monotonic()
        return self

    def __exit__(self, *exc: object) -> None:
        self.ms = int((time.monotonic() - self.t0) * 1000)


def start_kb_job(svc: Services, type_: str, params: dict[str, Any] | None = None):
    """Start a background knowledge-base job: embed | reembed | sparse | enrich | backfill | retokenize | chm."""
    params = params or {}

    async def run(job, progress):
        if type_ == "enrich":
            from .kb.enrich import enrich_pending

            return await enrich_pending(svc, params.get("kinds"), params.get("limit"), progress=progress)
        async with svc.sm() as s:
            if type_ == "embed":
                return {"embedded": await svc.kb.embed_missing(s, progress=progress)}
            if type_ == "reembed":
                return {"embedded": await svc.kb.reembed(s, progress=progress)}
            if type_ == "sparse":
                return {"chunks": await svc.kb.sparse_missing(s, progress=progress)}
            if type_ == "backfill":
                return {"chunks": await svc.kb.backfill_terms(s)}
            if type_ == "retokenize":
                return {"chunks": await svc.kb.retokenize(s)}
            if type_ == "chm":
                from pathlib import Path

                from .kb.chm import import_chm

                return await import_chm(
                    svc, s, Path(params["path"]), work_dir=Path(svc.settings.data_dir) / "chm", progress=progress
                )
        raise ValueError(f"unknown job type {type_}")

    return svc.jobs.start(type_, params, run)
