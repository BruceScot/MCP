"""Embedding and rerank clients (OpenAI-compatible), plus a dependency-free hashing fallback for development."""

from __future__ import annotations

import hashlib
import math
import re

import httpx

from ..config import Settings

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[一-鿿]")


def terms(text: str) -> list[str]:
    """Lower-cased words; CamelCase split; Chinese as characters + bigrams."""
    out: list[str] = []
    cjk: list[str] = []
    for m in _WORD.finditer(text):
        w = m.group()
        if "一" <= w[0] <= "鿿":
            cjk.append(w)
            continue
        if cjk:
            out += cjk + ["".join(cjk[i : i + 2]) for i in range(len(cjk) - 1)]
            cjk = []
        out.append(w.lower())
        parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", w)
        if len(parts) > 1:
            out += [p.lower() for p in parts]
    if cjk:
        out += cjk + ["".join(cjk[i : i + 2]) for i in range(len(cjk) - 1)]
    return out


def hash_embed(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    for t in terms(text):
        h = int.from_bytes(hashlib.blake2b(t.encode(), digest_size=8).digest(), "little")
        vec[h % dim] += 1.0 if (h >> 63) == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class Embedder:
    def __init__(self, settings: Settings):
        self.s = settings
        self.dim = settings.embed_dim
        self._client = (
            httpx.AsyncClient(
                base_url=settings.embed_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.embed_api_key}"},
                timeout=120,
            )
            if settings.embed_provider == "openai"
            else None
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._client is None:
            return [hash_embed(t, self.dim) for t in texts]
        out: list[list[float]] = []
        for i in range(0, len(texts), 32):
            r = await self._client.post("/embeddings", json={"model": self.s.embed_model, "input": texts[i : i + 32]})
            r.raise_for_status()
            data = sorted(r.json()["data"], key=lambda d: d["index"])
            for d in data:
                v = d["embedding"]
                if len(v) != self.dim:
                    raise ValueError(f"embedding dim {len(v)} != KBE_EMBED_DIM {self.dim}")
                out.append(v)
        return out

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()


class Reranker:
    """POST {base}/rerank {model, query, documents} -> {results: [{index, relevance_score}]} (vLLM/Jina/Cohere)."""

    def __init__(self, settings: Settings):
        self.s = settings
        self._client = (
            httpx.AsyncClient(
                base_url=settings.rerank_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.rerank_api_key}"},
                timeout=60,
            )
            if settings.rerank_provider == "openai"
            else None
        )

    @property
    def enabled(self) -> bool:
        return self._client is not None

    async def rerank(self, query: str, docs: list[str]) -> list[float] | None:
        if self._client is None or not docs:
            return None
        r = await self._client.post("/rerank", json={"model": self.s.rerank_model, "query": query, "documents": docs})
        r.raise_for_status()
        scores = [0.0] * len(docs)
        for item in r.json().get("results", []):
            scores[item["index"]] = float(item.get("relevance_score", item.get("score", 0.0)))
        return scores

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()
