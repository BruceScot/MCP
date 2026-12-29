"""Offline enrichment: the chat model writes a Chinese summary, likely questions, keywords and the CATIA APIs
used for each chunk. Indexed and embedded together with the chunk, this bridges Chinese requirements and
English API documentation / code - the biggest retrieval gain when no domain-tuned models exist.

Uses whatever chat model the platform is configured with (a local model works); resumable (only chunks
with ``enrichment IS NULL`` are processed), bounded concurrency, results validated against the API model.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from kbe_shared.models import KnowledgeChunk
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import prompts

DEFAULT_KINDS = ["code", "doc", "rule", "case"]


class Enrichment(BaseModel):
    summary: str = Field(description="用中文一两句话说明这段内容是什么、做什么")
    questions: list[str] = Field(default_factory=list, description="设计师可能用来找到这段内容的 3 个中文问题")
    keywords: list[str] = Field(default_factory=list, description="5~10 个中英文关键词（术语、对象名、特征名）")
    apis: list[str] = Field(default_factory=list, description="内容中用到的 CATIA API，写成 接口.成员 或 成员名")


async def enrich_pending(
    svc, kinds: list[str] | None = None, limit: int | None = None, concurrency: int = 3, progress=None
) -> dict[str, Any]:
    kinds = kinds or DEFAULT_KINDS
    async with svc.sm() as s:
        q = select(KnowledgeChunk.id).where(KnowledgeChunk.enrichment.is_(None), KnowledgeChunk.kind.in_(kinds))
        ids = list((await s.execute(q.order_by(KnowledgeChunk.id))).scalars().all())
    if limit:
        ids = ids[:limit]
    total, done, failed = len(ids), 0, 0
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()

    async def one(cid: int) -> None:
        nonlocal done, failed
        async with sem:
            async with svc.sm() as s:
                chunk = await s.get(KnowledgeChunk, cid)
                if chunk is None or chunk.enrichment is not None:
                    return
                try:
                    enr = await svc.llm.structured(
                        [{"role": "user", "content": prompts.render("enrich", kind=chunk.kind, text=chunk.text[:6000])}],
                        Enrichment,
                        purpose="enrich",
                    )
                except Exception:  # noqa: BLE001 - leave it for the next run
                    async with lock:
                        failed += 1
                    return
                apis = []
                for a in enr.apis:
                    found = await svc.kb.lookup_api(s, [a])
                    apis += [f"{m.interface}.{m.name}" for m in found[:2]]
                data = enr.model_dump() | {
                    "apis": list(dict.fromkeys(apis)),
                    "model": svc.settings.llm_model,
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                }
                await svc.kb.apply_enrichment(s, chunk, data)
                await s.commit()
        async with lock:
            done += 1
            if progress:
                await progress(done + failed, total)

    await asyncio.gather(*(one(c) for c in ids))
    return {"enriched": done, "failed": failed, "total": total}
