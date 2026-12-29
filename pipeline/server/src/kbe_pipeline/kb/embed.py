"""Embedding and rerank clients (OpenAI-compatible), plus a dependency-free hashing fallback for development."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re

import httpx
from kbe_shared.config import Settings
from kbe_shared.netutil import client_kwargs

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


def _checked(r: httpx.Response) -> None:
    """Keep the service's error body: a bare HTTP status hides which parameter or model is wrong."""
    if r.is_error:
        raise RuntimeError(f"向量服务 HTTP {r.status_code}: {r.text[:300]}")


class Embedder:
    def __init__(self, settings: Settings):
        self.s = settings
        self.dim = settings.embed_dim
        self._client = (
            httpx.AsyncClient(
                base_url=settings.embed_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.embed_api_key}"},
                timeout=120,
                **client_kwargs(settings.embed_base_url),
            )
            if settings.embed_provider == "openai"
            else None
        )

    @property
    def enabled(self) -> bool:
        return self.s.embed_provider != "none"

    async def embed(self, texts: list[str], timeout: float | None = None) -> list[list[float]]:
        if not texts:
            return []
        if not self.enabled:
            raise RuntimeError("no embedding model configured (KBE_EMBED_PROVIDER=none)")
        if self._client is None:
            return [hash_embed(t, self.dim) for t in texts]
        out: list[list[float]] = []
        for i in range(0, len(texts), 32):
            r = await _post_retrying(
                self._client,
                "/embeddings",
                {"model": self.s.embed_model, "input": texts[i : i + 32]},
                timeout or 120,
            )
            _checked(r)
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


async def _post_retrying(client: httpx.AsyncClient, path: str, body: dict, timeout: float) -> httpx.Response:
    """Site log: the first request after start failed with ReadError (a pooled connection the local service had
    already closed). Retry such connection drops twice; a timeout or an HTTP error is not retried."""
    for attempt in range(3):
        try:
            return await client.post(path, json=body, timeout=timeout)
        except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError):
            if attempt == 2:
                raise
            await asyncio.sleep(1 + attempt)
    raise AssertionError("unreachable")


class SparseEncoder:
    """BGE-M3 lexical weights. openai: POST {embed_base_url}/sparse {model, input} -> {data: [{index, weights}]}
    (kbe-embed started with --sparse). hash: term-frequency stub for tests."""

    def __init__(self, settings: Settings):
        self.s = settings
        self._client = (
            httpx.AsyncClient(
                base_url=settings.embed_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.embed_api_key}"},
                timeout=120,
                **client_kwargs(settings.embed_base_url),
            )
            if settings.sparse_provider == "openai"
            else None
        )

    @property
    def enabled(self) -> bool:
        return self.s.sparse_provider != "none"

    async def encode(self, texts: list[str], timeout: float | None = None) -> list[dict[str, float]]:
        if not texts:
            return []
        if self._client is None:
            out = []
            for t in texts:
                ts = terms(t)
                n = len(ts) or 1
                w: dict[str, float] = {}
                for x in ts:
                    w[x] = w.get(x, 0.0) + 1.0 / n
                out.append({k: round(min(v * 4, 1.0), 4) for k, v in w.items()})
            return out
        res: list[dict[str, float]] = []
        for i in range(0, len(texts), 32):
            r = await _post_retrying(
                self._client, "/sparse", {"model": self.s.embed_model, "input": texts[i : i + 32]}, timeout or 120
            )
            _checked(r)
            res += [d["weights"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        return res

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()


RERANK_PROMPT = """从下面编号的资料中，选出对回答“查询”真正有用的条目，按相关度从高到低排列，最多 {k} 条。
只输出 JSON：{{"relevant": [编号, ...]}}

## 查询
{query}

## 资料
{docs}"""


class Reranker:
    """openai: POST {base}/rerank {model, query, documents} -> {results: [{index, relevance_score}]} (vLLM/Jina/Cohere).
    llm: the chat model picks and orders the relevant candidates (no rerank model needed, costs one LLM call).
    """

    def __init__(self, settings: Settings, llm=None):
        self.s = settings
        self.llm = llm
        self._client = (
            httpx.AsyncClient(
                base_url=settings.rerank_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.rerank_api_key}"},
                timeout=60,
                **client_kwargs(settings.rerank_base_url),
            )
            if settings.rerank_provider == "openai"
            else None
        )

    @property
    def enabled(self) -> bool:
        return self._client is not None or (self.s.rerank_provider == "llm" and self.llm is not None)

    async def rerank(self, query: str, docs: list[str], k: int = 8, tracer=None) -> list[float] | None:
        if not docs or not self.enabled:
            return None
        if self._client is None:
            return await self._llm_rerank(query, docs, k, tracer)
        body = {"model": self.s.rerank_model, "query": query, "documents": docs}
        r = await _post_retrying(self._client, "/rerank", body, self._client.timeout.read or 60)
        _checked(r)
        scores = [0.0] * len(docs)
        for item in r.json().get("results", []):
            scores[item["index"]] = float(item.get("relevance_score", item.get("score", 0.0)))
        return scores

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()

    async def _llm_rerank(self, query: str, docs: list[str], k: int, tracer) -> list[float] | None:
        from kbe_shared.llm.gateway import extract_json

        listing = "\n".join(f"[{i}] " + d[:300].replace("\n", " ") for i, d in enumerate(docs))
        prompt = RERANK_PROMPT.format(k=k, query=query[:1500], docs=listing)
        try:
            msg = await self.llm.chat([{"role": "user", "content": prompt}], purpose="rerank", tracer=tracer, temperature=0)
            order = [int(i) for i in extract_json(msg.get("content") or "").get("relevant", [])]
        except Exception:  # noqa: BLE001 - reranking is an optimisation: fall back to the fused order
            return None
        scores = [0.0] * len(docs)
        for rank, i in enumerate(order):
            if 0 <= i < len(docs) and scores[i] == 0.0:
                scores[i] = 1.0 - rank / (len(order) + 1)
        return scores
