"""Connects the pipeline to the platform (kbe_platform.plugin.Plugin): what to build, start, serve and run."""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Any

from kbe_platform.interface import Plugin
from kbe_shared.db import is_postgres
from kbe_shared.models import SystemMeta

from . import capabilities, cli, prompt_store
from .codecheck.languages import get_language
from .kb import glossary, library, recipes
from .kb.embed import Embedder, Reranker, SparseEncoder
from .kb.jobs import JobManager, start_kb_job
from .kb.service import KnowledgeService
from .workflow.engine import WorkflowEngine

log = logging.getLogger("kbe")


class PipelinePlugin(Plugin):
    def build(self, svc: Any) -> None:
        st = svc.settings
        svc.kb = KnowledgeService(st, Embedder(st), Reranker(st, svc.llm), is_postgres(svc.engine), SparseEncoder(st))
        svc.kb.external = svc.external
        svc.jobs = JobManager()

    async def start(self, svc: Any, start_engine: bool) -> None:
        async with svc.sm() as s:
            await glossary.load(s)  # custom glossary terms (Knowledge page) before anything is tokenised
            await prompt_store.reload(s)  # prompt versions published on the web
            if retired := await recipes.retire_textbook(svc.settings, s):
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
            log.info("embedding missing vectors in the background (%s)", svc.settings.embed_model)
        if seeded:
            log.info("knowledge base seeded: %s", seeded)
        svc.extras["engine"] = engine = WorkflowEngine(svc)
        svc.hub.tools_listeners.append(lambda tools: capabilities.on_node_tools(svc.sm, tools))
        if start_engine:
            await engine.start()
            svc.extras["library_loop"] = asyncio.create_task(library.run_forever(svc), name="kb-library")

    async def stop(self, svc: Any) -> None:
        if loop := svc.extras.get("library_loop"):
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        if engine := svc.extras.get("engine"):
            await engine.stop()

    async def close(self, svc: Any) -> None:
        await svc.kb.embedder.aclose()
        await svc.kb.reranker.aclose()
        await svc.kb.sparse.aclose()
        await svc.jobs.stop()

    def llm_changed(self, svc: Any) -> None:
        svc.kb.reranker.llm = svc.llm

    async def reload(self, s: Any) -> None:
        await prompt_store.reload(s)

    def routers(self) -> list:
        from .api import assistant, kb, prompts, requirements, runtime, semantics, tasks, toolgen
        from .api import capabilities as capabilities_api

        return [
            (requirements.router, "developer"),
            (tasks.router, "developer"),
            (kb.router, "admin"),  # developers do not see the knowledge base
            (assistant.router, "developer"),
            (capabilities_api.router, "developer"),
            (semantics.router, ""),
            (toolgen.router, ""),
            (prompts.router, ""),
            (runtime.router, ""),  # a running KBE program: run token, not a login
        ]

    def add_commands(self, sub: argparse._SubParsersAction) -> None:
        cli.add_commands(sub)

    async def init_db(self, svc: Any, s: Any) -> Any:
        return await svc.kb.seed(s)

    def language(self, key: str) -> tuple[str, bool]:
        from .workflow.manual_run import runnable

        stack = get_language(key).stack
        return stack, runnable(key, stack)

    async def run_release(self, svc: Any, s: Any, release: Any, user: Any) -> dict[str, Any]:
        from .workflow.manual_run import release_run

        return await release_run(svc, s, release, user)
