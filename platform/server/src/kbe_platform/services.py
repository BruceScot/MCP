"""Application service container (built once in main.create_app, shared by API, workflow and MCP servers)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from kbe_shared.config import Settings
from kbe_shared.db import make_engine, make_sessionmaker
from kbe_shared.llm import LLMGateway, make_gateway, models_file
from kbe_shared.llm.gateway import close_later
from kbe_shared.models import TraceEvent
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .nodes.external import ExternalMcpManager
from .nodes.hub import NodeHub
from .plugin import Plugin, load


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    sm: async_sessionmaker[AsyncSession]
    llm: LLMGateway
    hub: NodeHub
    external: ExternalMcpManager
    plugin: Plugin
    kb: Any = None  # kbe_pipeline.kb.service.KnowledgeService, set by the plugin
    jobs: Any = None  # kbe_pipeline.kb.jobs.JobManager, set by the plugin
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def build(cls, settings: Settings) -> Services:
        engine = make_engine(settings)
        sm = make_sessionmaker(engine)
        mf = models_file.load(settings)
        if mf:  # embedding / rerank from models.toml, before the knowledge-base clients are created
            models_file.apply(settings, mf)
        llm = make_gateway(settings)
        svc = cls(settings, engine, sm, llm, NodeHub(sm), ExternalMcpManager(settings.external_mcp), load())
        svc.plugin.build(svc)
        return svc

    async def aclose(self) -> None:
        await self.llm.aclose()
        await self.plugin.close(self)
        await self.external.aclose()
        await self.engine.dispose()

    async def rebuild_llm(self) -> None:
        """Swap the gateway after settings changed (System page)."""
        old, self.llm = self.llm, make_gateway(self.settings)
        self.plugin.llm_changed(self)
        # Stages already running keep using the old gateway until their call returns.
        close_later(old, old.settings.llm_timeout_s + 5)

    def tracer(self, task_id: int | None, stage: str, user_id: int | None = None):
        """Async callback writing TraceEvent rows in their own transaction (kept even if the stage fails)."""

        async def _trace(ev: dict[str, Any]) -> None:
            async with self.sm() as s:
                s.add(TraceEvent(task_id=task_id, user_id=user_id, stage=stage, **clip_event(ev)))
                await s.commit()

        return _trace


def clip_event(ev: dict[str, Any], limit: int = 2_000_000) -> dict[str, Any]:
    """A trace event ready to store: JSON-safe, very long input / output cut."""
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
