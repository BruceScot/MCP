"""HTTP API: OpenAI-compatible embeddings, Jina/Cohere/vLLM-style rerank (the KBE platform uses both)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import __version__
from .backends import Models

MAX_BATCH = 256


class EmbeddingsIn(BaseModel):
    model: str | None = None
    input: str | list[str]
    encoding_format: str | None = None


class RerankIn(BaseModel):
    model: str | None = None
    query: str
    documents: list[str] = Field(max_length=1000)
    top_n: int | None = None
    return_documents: bool = False


def create_app(models: Models) -> FastAPI:
    app = FastAPI(title="KBE embed service", version=__version__)
    stats = {"embed_calls": 0, "embed_texts": 0, "rerank_calls": 0, "started": time.time()}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "embedding": {"model": models.embedder.name, "dim": models.embedder.dim} if models.embedder else None,
            "rerank": {"model": models.reranker.name} if models.reranker else None,
            "sparse": {"model": models.sparse.name} if models.sparse else None,
            "stats": stats,
        }

    @app.get("/v1/models")
    async def list_models() -> dict[str, Any]:
        data = [{"id": m.name, "object": "model"} for m in (models.embedder, models.reranker) if m]
        return {"object": "list", "data": data}

    @app.post("/v1/embeddings")
    async def embeddings(body: EmbeddingsIn) -> dict[str, Any]:
        if models.embedder is None:
            raise HTTPException(404, "no embedding model loaded")
        texts = [body.input] if isinstance(body.input, str) else body.input
        if len(texts) > MAX_BATCH:
            raise HTTPException(413, f"at most {MAX_BATCH} inputs per request")
        vecs = await asyncio.to_thread(models.embedder.embed, texts)  # model work off the event loop
        stats["embed_calls"] += 1
        stats["embed_texts"] += len(texts)
        tokens = sum(len(t) for t in texts) // 2
        return {
            "object": "list",
            "model": models.embedder.name,
            "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)],
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }

    async def _rerank(body: RerankIn) -> dict[str, Any]:
        if models.reranker is None:
            raise HTTPException(404, "no rerank model loaded")
        if not body.documents:
            return {"model": models.reranker.name, "results": []}
        scores = await asyncio.to_thread(models.reranker.score, body.query, body.documents)
        stats["rerank_calls"] += 1
        order = sorted(range(len(scores)), key=lambda i: -scores[i])[: body.top_n or len(scores)]
        results = [
            {
                "index": i,
                "relevance_score": scores[i],
                **({"document": {"text": body.documents[i]}} if body.return_documents else {}),
            }
            for i in order
        ]
        return {"model": models.reranker.name, "results": results}

    @app.post("/v1/sparse")
    async def sparse(body: EmbeddingsIn) -> dict[str, Any]:
        """BGE-M3 lexical weights: {data: [{index, weights: {token: weight}}]} (KBE platform sparse_provider=openai)."""
        if models.sparse is None:
            raise HTTPException(404, "sparse encoding is off: start with --sparse")
        texts = [body.input] if isinstance(body.input, str) else body.input
        if len(texts) > MAX_BATCH:
            raise HTTPException(413, f"at most {MAX_BATCH} inputs per request")
        weights = await asyncio.to_thread(models.sparse.encode, texts)
        return {
            "object": "list",
            "model": models.sparse.name,
            "data": [{"index": i, "weights": w} for i, w in enumerate(weights)],
        }

    app.post("/v1/rerank")(_rerank)
    app.post("/rerank")(_rerank)
    return app
