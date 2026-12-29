"""Knowledge base: documents/chunks with hybrid retrieval, and the CATIA API tables.

Retrieval (``search``):
  recall   BM25 over jieba/identifier tokens (+ glossary expansion), dense vectors (BGE-M3) and sparse lexical
           weights (BGE-M3) when configured; company RAG over MCP when configured
  fuse     reciprocal-rank fusion x chunk prior (authority of the document x usage feedback of finished tasks)
           x language weight (cases / code / fixes of another language rank lower or are filtered out);
           only the task's technology stack and 'common' knowledge take part (stacks.py);
           a chunk containing an API name the query spells out gets a fixed bonus
  merge    API hits of the same Interface.Member (type library signature, CHM text, ...) become one API card
  rerank   rerank model or the chat model (optional); exact API hits stay first

Only *retrievable* documents take part: enabled and approved (``status`` NULL or 'approved'). Knowledge the
workflow learns by itself waits as 'pending' until an administrator approves it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kbe_shared import progress
from kbe_shared.config import Settings
from kbe_shared.models import ApiInterface, ApiMember, KnowledgeChunk, KnowledgeDoc, SystemMeta, TraceEvent
from kbe_shared.stacks import COMMON, STACKS, asset
from kbe_shared.textterms import engine as textindex_engine
from kbe_shared.textterms import index_terms
from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.apimodel import ApiModel, Member, load_helpers
from . import modules as catalog_modules
from .chunking import split_code, split_text
from .embed import Embedder, Reranker, SparseEncoder, cosine
from .textindex import SparseIndex, TextIndex

log = logging.getLogger(__name__)
# After the vector service failed, searches and new knowledge skip it for this long (keyword search only, vectors
# filled in later with "补全向量"), so an unreachable service does not make every request wait for a timeout.
VECTOR_RETRY_S = 60
QUERY_TIMEOUT_S = 10

KINDS = ("api", "doc", "funclib", "case", "errorfix", "rule", "code", "recipe", "module")
LANGUAGES = ("catscript", "vba", "csharp", "vbnet", "tcjava", "pyauto")
AUTHORITY_FACTOR = {0: 0.9, 1: 1.0, 2: 1.1, 3: 1.2}
_FAMILY = {"catscript": "vbs", "vba": "vbs", "csharp": "cs", "vbnet": "vbnet", "tcjava": "java", "pyauto": "py"}
# Without a rerank model the company RAG's scores and ours are not comparable: it gets this share of the slots.
REMOTE_SHARE = 0.4

# The code rules of the stacks (rules_csharp.md ...) are shown on the knowledge page but not retrieved: the prompts
# carry the whole file for the language every time (kb/repo.py, source "repo:<stack>/_prompt/<file>").
PROMPT_RULES = "repo:%/_prompt/%"
# documents that take part in retrieval
RETRIEVABLE = and_(
    KnowledgeDoc.enabled.is_(True),
    or_(KnowledgeDoc.status.is_(None), KnowledgeDoc.status == "approved"),
    KnowledgeDoc.source.not_like(PROMPT_RULES),
)


def default_authority(kind: str, origin: str, status: str | None) -> int:
    if kind == "rule":
        return 3
    if kind in ("api", "funclib", "module"):
        return 2
    if origin == "auto":
        return 2 if status == "approved" else 0
    if origin == "repo":  # kept in git by the stack's developers: reviewed there
        return 2
    return 1


def stack_clause(stack: str):
    """SQL filter: documents of this stack or common ones (NULL = catia, from before stacks)."""
    if stack == "catia":
        return or_(KnowledgeDoc.stack.is_(None), KnowledgeDoc.stack.in_(["catia", COMMON]))
    return KnowledgeDoc.stack.in_([stack, COMMON])


def doc_authority(d: KnowledgeDoc) -> int:
    return d.authority if d.authority is not None else default_authority(d.kind, d.origin, d.status)


def feedback_factor(stats: dict[str, int] | None) -> float:
    """0.9 .. 1.1 from the success rate of the tasks that retrieved the chunk (Laplace smoothed)."""
    if not stats or not stats.get("used"):
        return 1.0
    rate = (stats.get("ok", 0) + 1) / (stats["used"] + 2)
    return 0.9 + 0.2 * rate


def language_weight(chunk_lang: str | None, target: str | None) -> float:
    """1 = same language or neutral; 0.85 = close (CATScript / VBA); 0.5 = other language."""
    if not chunk_lang or not target or chunk_lang == target:
        return 1.0
    return 0.85 if _FAMILY.get(chunk_lang) == _FAMILY.get(target) else 0.5


_API_KEY = re.compile(r"\b([A-Z][A-Za-z0-9]+)\.([A-Z][A-Za-z0-9]+)\b")


def api_key(text_: str) -> str | None:
    """'Interface.Member' an API chunk is about (the first one), for merging API cards."""
    m = _API_KEY.search(text_[:300])  # typelib: the signature line; CHM: "CATIA 文档 Interface.Member" title
    return f"{m.group(1)}.{m.group(2)}".lower() if m else None


@dataclass
class Hit:
    chunk_id: int
    doc_id: int
    kind: str
    title: str
    text: str
    score: float
    authority: int = 1
    origin: str = ""
    language: str | None = None
    source: str = "kb"  # kb | mcp:<server>
    merged: list[int] = field(default_factory=list)  # other chunk ids folded into this API card

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def member_text(m: Member, iface_doc: str = "", base: str | None = None) -> str:
    lines = [m.signature]
    if m.doc:
        lines.append(m.doc)
    owner = f"所属接口 {m.interface}" + (f"（继承自 {base}）" if base else "")
    if iface_doc:
        owner += f"：{iface_doc}"
    lines.append(owner)
    return "\n".join(lines)


def parse_rag_result(raw: Any) -> list[dict[str, Any]]:
    """Normalise a RAG tool result: a list, or {results|items|documents|hits|data: [...]}, of str or dicts."""
    items = raw
    if isinstance(raw, dict):
        for key in ("results", "items", "documents", "hits", "data", "chunks"):
            if isinstance(raw.get(key), list):
                items = raw[key]
                break
        else:
            items = [raw]
    if isinstance(items, str):
        items = [items]
    out = []
    for i, it in enumerate(items if isinstance(items, list) else []):
        if isinstance(it, str):
            out.append({"title": f"企业知识 {i + 1}", "text": it, "score": 0.0})
            continue
        if not isinstance(it, dict):
            continue
        text_ = next((str(it[k]) for k in ("text", "content", "chunk", "page_content", "snippet") if it.get(k)), "")
        if not text_:
            continue
        title = next((str(it[k]) for k in ("title", "source", "name", "doc_name", "file") if it.get(k)), f"企业知识 {i + 1}")
        score = next(
            (float(it[k]) for k in ("score", "relevance", "relevance_score") if isinstance(it.get(k), (int, float))), 0.0
        )
        out.append({"title": title, "text": text_, "score": score})
    return out


class KnowledgeService:
    def __init__(
        self, settings: Settings, embedder: Embedder, reranker: Reranker, is_pg: bool, sparse: SparseEncoder | None = None
    ):
        self.settings = settings
        self.embedder = embedder
        self.reranker = reranker
        self.sparse = sparse or SparseEncoder(settings)
        self.is_pg = is_pg
        self._api_model: ApiModel | None = None
        self.external = None  # ExternalMcpManager, for company RAG served over MCP (settings.rag_mcp_server)
        self.index = TextIndex()
        self.sparse_index = SparseIndex()
        self.version = 0  # bumped on bulk knowledge changes; the indexes then rebuild lazily
        self._index_lock = asyncio.Lock()
        self.vector_down: dict[str, dict[str, Any]] = {}  # "embedding" / "sparse" -> {error, at, until}

    # ---------------------------------------------------------------- vector service failures
    def _skip(self, what: str) -> bool:
        down = self.vector_down.get(what)
        return bool(down) and time.monotonic() < down["until"]

    def _failed(self, what: str, exc: Exception) -> None:
        error = str(exc)[:300] or type(exc).__name__  # a timeout has no message: name it
        if what not in self.vector_down:
            log.warning("%s service unavailable, keyword search only for %d s: %s", what, VECTOR_RETRY_S, error)
        self.vector_down[what] = {
            "error": error,
            "at": datetime.now(UTC).isoformat(),
            "until": time.monotonic() + VECTOR_RETRY_S,
        }

    def _recovered(self, what: str) -> None:
        if self.vector_down.pop(what, None):
            log.info("%s service is back", what)

    async def _vectors(self, texts: list[str], timeout: float | None = None) -> list[list[float] | None]:
        """Embeddings of new chunks; None when the service is down (filled in later by the embed job)."""
        if not self.embedder.enabled or not texts or self._skip("embedding"):
            return [None] * len(texts)
        try:
            out: list[list[float] | None] = list(await self.embedder.embed(texts, timeout=timeout))
        except Exception as exc:  # noqa: BLE001 - the knowledge is stored anyway, keyword search still finds it
            self._failed("embedding", exc)
            return [None] * len(texts)
        self._recovered("embedding")
        return out

    async def _sparse_weights(self, texts: list[str], timeout: float | None = None) -> list[dict[str, float] | None]:
        if not self.sparse.enabled or not texts or self._skip("sparse"):
            return [None] * len(texts)
        try:
            out: list[dict[str, float] | None] = list(await self.sparse.encode(texts, timeout=timeout))
        except Exception as exc:  # noqa: BLE001
            self._failed("sparse", exc)
            return [None] * len(texts)
        self._recovered("sparse")
        return out

    def invalidate(self) -> None:
        """Call after bulk changes (import, re-tokenise); single documents update the index incrementally."""
        self.version += 1

    @property
    def _index_current(self) -> bool:
        return self.index.built_version == self.version

    @staticmethod
    def search_text(text_: str, enrichment: dict[str, Any] | None) -> str:
        """What gets indexed and embedded: the chunk plus its Chinese summary, questions and keywords."""
        if not enrichment:
            return text_
        extra = [enrichment.get("summary", "")] + list(enrichment.get("questions", [])) + list(enrichment.get("keywords", []))
        extra += list(enrichment.get("apis", []))
        return text_ + "\n" + "\n".join(x for x in extra if x)

    # ================================================================ documents
    async def add_document(
        self,
        s: AsyncSession,
        *,
        kind: str,
        title: str,
        content: str,
        source: str = "",
        origin: str = "manual",
        meta: dict[str, Any] | None = None,
        is_code: bool = False,
        chunks: list[str] | None = None,
        status: str | None = None,
        language: str | None = None,
        authority: int | None = None,
        stack: str | None = None,
    ) -> KnowledgeDoc:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        if language is not None and language not in LANGUAGES:
            language = None
        if stack is not None and stack not in (*STACKS, COMMON):
            raise ValueError(f"stack must be one of {(*STACKS, COMMON)}")
        pieces = (
            chunks
            if chunks is not None
            else (split_code(content, language=language, title=title) if is_code else split_text(content))
        )
        if not pieces:
            pieces = [content.strip() or title]
        doc = KnowledgeDoc(
            kind=kind,
            title=title,
            source=source,
            origin=origin,
            meta=meta or {},
            status=status,
            language=language,
            authority=authority,
            stack=stack,
        )
        s.add(doc)
        await s.flush()
        texts = [p if p.startswith(title) else f"{title}\n{p}" for p in pieces]
        vectors = await self._vectors(texts)
        sparse = await self._sparse_weights(texts)
        for i, (t, v, sp) in enumerate(zip(texts, vectors, sparse, strict=True)):
            s.add(KnowledgeChunk(doc_id=doc.id, kind=kind, seq=i, text=t, embedding=v, sparse=sp, terms=index_terms(kind, t)))
        await s.flush()
        await self.sync_docs(s, [doc.id])
        return doc

    async def delete_document(self, s: AsyncSession, doc_id: int) -> None:
        ids = (await s.execute(select(KnowledgeChunk.id).where(KnowledgeChunk.doc_id == doc_id))).scalars().all()
        await s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))
        await s.execute(delete(KnowledgeDoc).where(KnowledgeDoc.id == doc_id))
        for cid in ids:
            self.index.remove(cid)
            self.sparse_index.remove(cid)

    async def replace_chunks(self, s: AsyncSession, doc: KnowledgeDoc, pieces: list[str]) -> None:
        """New text for a document (edited during review): chunks, tokens, vectors."""
        old = (await s.execute(select(KnowledgeChunk.id).where(KnowledgeChunk.doc_id == doc.id))).scalars().all()
        for cid in old:
            self.index.remove(cid)
            self.sparse_index.remove(cid)
        await s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc.id))
        texts = [p if p.startswith(doc.title) else f"{doc.title}\n{p}" for p in pieces if p.strip()]
        vectors = await self._vectors(texts)
        sparse = await self._sparse_weights(texts)
        for i, (t, v, sp) in enumerate(zip(texts, vectors, sparse, strict=True)):
            terms = index_terms(doc.kind, t)
            s.add(KnowledgeChunk(doc_id=doc.id, kind=doc.kind, seq=i, text=t, embedding=v, sparse=sp, terms=terms))
        await s.flush()

    # ================================================================ index maintenance
    _ROW = (
        KnowledgeChunk.id,
        KnowledgeChunk.kind,
        KnowledgeChunk.terms,
        KnowledgeChunk.text,
        KnowledgeChunk.stats,
        KnowledgeChunk.sparse,
        KnowledgeDoc.language,
        KnowledgeDoc.authority,
        KnowledgeDoc.origin,
        KnowledgeDoc.status,
        KnowledgeDoc.stack,
    )

    def _index_row(self, r) -> None:
        cid, kind, terms, text_, stats, sparse, lang, auth, origin, status, stack = r
        authority = auth if auth is not None else default_authority(kind, origin, status)
        prior = AUTHORITY_FACTOR.get(authority, 1.0) * feedback_factor(stats)
        # chunks from before the BM25 upgrade have no stored terms: tokenise on the fly (backfill persists them)
        self.index.add(cid, kind, terms if terms is not None else index_terms(kind, text_), lang, prior, stack)
        if sparse:
            self.sparse_index.add(cid, sparse)

    async def _ensure_index(self, s: AsyncSession) -> None:
        if self._index_current:
            return
        async with self._index_lock:
            version = self.version
            if self.index.built_version == version:
                return
            rows = (await s.execute(select(*self._ROW).join(KnowledgeDoc).where(RETRIEVABLE))).all()
            self.index.build((), -1)
            self.sparse_index.clear()
            for r in rows:
                self._index_row(r)
            self.index.built_version = version

    async def sync_docs(self, s: AsyncSession, doc_ids: list[int]) -> None:
        """Bring the in-memory indexes in line with these documents (added, enabled / disabled, reviewed)."""
        if not self._index_current or not doc_ids:
            return  # the next search rebuilds everything anyway
        rows = (
            await s.execute(
                select(*self._ROW, KnowledgeDoc.enabled, KnowledgeDoc.id, KnowledgeDoc.source)
                .join(KnowledgeDoc)
                .where(KnowledgeChunk.doc_id.in_(doc_ids))
            )
        ).all()
        for r in rows:
            cid, status, enabled, source = r[0], r[9], r[11], r[13] or ""
            prompt_rules = source.startswith("repo:") and "/_prompt/" in source
            if enabled and status in (None, "approved") and not prompt_rules:
                self._index_row(r[:11])
            else:
                self.index.remove(cid)
                self.sparse_index.remove(cid)

    # ================================================================ retrieval
    async def _keyword(
        self, s: AsyncSession, query: str, kinds: list[str] | None, limit: int
    ) -> tuple[list[tuple[int, float]], set[int]]:
        """BM25 candidates and the chunk ids containing an exact API identifier of the query."""
        await self._ensure_index(s)
        return self.index.search(query, kinds, limit)

    async def _vector(self, s: AsyncSession, query: str, kinds: list[str] | None, limit: int) -> list[tuple[int, float]]:
        qv = (await self._vectors([query], timeout=QUERY_TIMEOUT_S))[0]
        if qv is None:
            return []
        if self.is_pg:
            kind_sql = "AND c.kind = ANY(:kinds)" if kinds else ""
            sql = text(
                f"SELECT c.id, 1 - (c.embedding <=> CAST(:q AS vector)) AS score FROM knowledge_chunks c "
                f"JOIN knowledge_docs d ON d.id = c.doc_id WHERE d.enabled AND c.embedding IS NOT NULL "
                f"AND (d.status IS NULL OR d.status = 'approved') AND d.source NOT LIKE '{PROMPT_RULES}' {kind_sql} "
                f"ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :n"
            )
            params: dict[str, Any] = {"q": "[" + ",".join(f"{x:.6f}" for x in qv) + "]", "n": limit}
            if kinds:
                params["kinds"] = kinds
            return [(r[0], float(r[1])) for r in (await s.execute(sql, params)).all()]
        stmt = select(KnowledgeChunk.id, KnowledgeChunk.embedding).join(KnowledgeDoc).where(RETRIEVABLE)
        if kinds:
            stmt = stmt.where(KnowledgeChunk.kind.in_(kinds))
        scored = [(cid, cosine(qv, emb)) for cid, emb in (await s.execute(stmt.limit(50000))).all() if emb]
        scored.sort(key=lambda x: -x[1])
        return scored[:limit]

    async def _sparse(self, query: str, kinds: list[str] | None, limit: int) -> list[tuple[int, float]]:
        if not self.sparse.enabled or not self.sparse_index.size:
            return []
        qw = (await self._sparse_weights([query], timeout=QUERY_TIMEOUT_S))[0]
        if qw is None:
            return []
        wanted = set(kinds) if kinds else None

        def allow(cid: int) -> bool:
            info = self.index.chunks.get(cid)
            return info is not None and (wanted is None or info.kind in wanted)

        return self.sparse_index.search(qw, allow, limit)

    async def similar_docs(
        self, s: AsyncSession, text_: str, kinds: list[str] | None, k: int = 3, exclude: int | None = None
    ) -> list[dict[str, Any]]:
        """Knowledge in use that looks like this text, for the review queue: keyword recall only, so a long queue
        does not call the vector and rerank models once per item."""
        kw, _ = await self._keyword(s, text_, kinds, 30)
        if not kw:
            return []
        score = dict(kw)
        rows = (
            await s.execute(
                select(KnowledgeChunk.id, KnowledgeDoc.id, KnowledgeDoc.title)
                .join(KnowledgeDoc)
                .where(KnowledgeChunk.id.in_(list(score)), RETRIEVABLE)
            )
        ).all()
        out: list[dict[str, Any]] = []
        for cid, did, title in sorted(rows, key=lambda r: -score[r[0]]):
            if did != exclude and all(x["doc_id"] != did for x in out):
                out.append({"doc_id": did, "title": title, "score": round(score[cid], 4)})
        return out[:k]

    async def search(self, s: AsyncSession, query: str, *args: Any, **kw: Any) -> list[Hit]:
        with progress.doing("查询知识库（RAG）"):
            return await self._search(s, query, *args, **kw)

    async def _search(
        self,
        s: AsyncSession,
        query: str,
        kinds: list[str] | None = None,
        k: int = 8,
        tracer=None,
        language: str | None = None,
        stack: str | None = None,
        modules: list[str] | None = None,
    ) -> list[Hit]:
        """Hybrid search over the built-in knowledge base, merged with the company RAG (MCP) when configured.
        language = the task's target language (cases / code / fixes in other languages rank lower);
        stack = the task's technology stack (only its knowledge and 'common' knowledge; None = no filter);
        modules = the CATIA modules the task's approach chose: chunks about them rank higher (never filtered)."""
        if not query.strip():
            return []
        pool = max(k * 4, 20)
        kw, exact = await self._keyword(s, query, kinds, pool)
        vec = await self._vector(s, query, kinds, pool)
        sp = await self._sparse(query, kinds, pool)
        if stack:  # recall over everything, then keep the stack's slice (the pools are wide enough)
            allowed = {stack, COMMON}

            def keep(cid: int) -> bool:
                info = self.index.chunks.get(cid)
                return info is None or info.stack in allowed  # unknown to the index: decided by the SQL below

            kw, vec, sp = ([x for x in r if keep(x[0])] for r in (kw, vec, sp))
        fused: dict[int, float] = {}
        for ranking in (kw, vec, sp):
            for rank, (cid, _) in enumerate(ranking):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (60 + rank)
        marks = catalog_modules.keywords(modules or [])
        boosted: set[int] = set()
        for cid in fused:  # authority x usage feedback x language of the task x chosen modules
            info = self.index.chunks.get(cid)
            if info is not None:
                fused[cid] *= info.prior * language_weight(info.lang, language)
                if marks and marks.intersection(info.terms):
                    fused[cid] *= catalog_modules.BOOST
                    boosted.add(cid)
        for cid in exact:  # an exact API identifier from the query beats fuzzy similarity
            if cid in fused:
                fused[cid] += 0.05
        ids = sorted(fused, key=lambda c: -fused[c])[: max(k * 3, 10)]
        rows = (
            await s.execute(
                select(
                    KnowledgeChunk.id,
                    KnowledgeChunk.doc_id,
                    KnowledgeChunk.kind,
                    KnowledgeDoc.title,
                    KnowledgeChunk.text,
                    KnowledgeDoc.authority,
                    KnowledgeDoc.origin,
                    KnowledgeDoc.status,
                    KnowledgeDoc.language,
                )
                .join(KnowledgeDoc)
                .where(KnowledgeChunk.id.in_(ids), RETRIEVABLE, *([stack_clause(stack)] if stack else []))  # index may lag
            )
        ).all()
        by_id = {r[0]: r for r in rows}
        hits = [
            Hit(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                fused[r[0]],
                authority=r[5] if r[5] is not None else default_authority(r[2], r[6], r[7]),
                origin=r[6],
                language=r[8],
            )
            for cid in ids
            if (r := by_id.get(cid))
        ]
        hits = merge_api_cards(hits)
        remote = await self._remote(query, kinds, k, tracer)
        if remote:
            hits = (
                interleave(hits, remote)  # the rerank model orders both sources on one scale
                if self.reranker.enabled
                else take_shares(hits, remote, k, REMOTE_SHARE)
            )
        if not hits:
            return []
        scores = await self._rerank(query, hits, k, tracer)
        if scores:
            for h, sc in zip(hits, scores, strict=True):
                h.score = sc * (catalog_modules.RERANK_BOOST if h.chunk_id in boosted else 1.0)
            # a chunk containing an API name the query spells out stays ahead of fuzzy matches after reranking
            hits.sort(key=lambda h: (h.chunk_id not in exact, -h.score))
        return hits[:k]

    async def _rerank(self, query: str, hits: list[Hit], k: int, tracer) -> list[float] | None:
        """Rerank scores; None (keep the fused order) when the rerank service is down - a search never fails on it."""
        if not self.reranker.enabled or self._skip("rerank"):
            return None
        try:
            scores = await self.reranker.rerank(query, [h.text for h in hits], k, tracer)
        except Exception as exc:  # noqa: BLE001 - reranking is an optimisation, the fused order is a fine answer
            self._failed("rerank", exc)
            return None
        self._recovered("rerank")
        return scores

    async def _remote(self, query: str, kinds: list[str] | None, k: int, tracer) -> list[Hit]:
        st = self.settings
        if not st.rag_mcp_server or self.external is None:
            return []
        wanted = [x for x in (kinds or st.rag_mcp_kinds) if x in st.rag_mcp_kinds]
        if not wanted:
            return []
        args = {
            key: (str(v).replace("{query}", query).replace("{kinds}", ",".join(wanted)) if isinstance(v, str) else v)
            for key, v in st.rag_mcp_args.items()
        }
        args = {key: (k if v == "{k}" else v) for key, v in args.items()}
        try:
            raw = await self.external.get(st.rag_mcp_server).call(st.rag_mcp_tool, args, timeout=60)
        except Exception as exc:  # noqa: BLE001 - the company RAG being down must not stop the pipeline
            if tracer:
                await tracer({"kind": "rag", "name": f"mcp:{st.rag_mcp_server}", "ok": False, "output": str(exc)})
            return []
        hits = [
            Hit(
                0,
                0,
                wanted[0] if len(wanted) == 1 else "doc",
                h["title"],
                h["text"],
                h["score"],
                source=f"mcp:{st.rag_mcp_server}",
            )
            for h in parse_rag_result(raw)
        ]
        if tracer:
            await tracer({"kind": "rag", "name": f"mcp:{st.rag_mcp_server}", "input": args, "output": [h.title for h in hits]})
        return hits[:k]

    # ================================================================ review of learned knowledge
    async def review_doc(
        self,
        s: AsyncSession,
        doc: KnowledgeDoc,
        decision: str,
        user: str,
        comment: str = "",
        title: str | None = None,
        content: str | None = None,
    ) -> KnowledgeDoc:
        """approve (optionally after editing title / text) or reject a pending document."""
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve or reject")
        if title:
            doc.title = title[:500]
        if content is not None and content.strip():
            await self.replace_chunks(s, doc, [content.strip()])
        doc.status = "approved" if decision == "approve" else "rejected"
        doc.review = {
            "decision": decision,
            "by": user,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "comment": comment,
            "edited": bool(title or (content and content.strip())),
        }
        await s.flush()
        await self.sync_docs(s, [doc.id])
        return doc

    async def pending_count(self, s: AsyncSession) -> int:
        return int(
            (await s.execute(select(func.count()).select_from(KnowledgeDoc).where(KnowledgeDoc.status == "pending"))).scalar_one()
        )

    # ================================================================ usage feedback
    async def record_feedback(self, s: AsyncSession, task, ok: bool) -> int:
        """Credit the chunks a finished task retrieved (trace events of kind 'rag'). A task that first needed a
        human and later succeeded moves its vote from fail to ok. Returns the number of chunks updated."""
        prev = (task.context or {}).get("kb_feedback")
        now = "ok" if ok else "fail"
        if prev == now:
            return 0
        outputs = (
            await s.execute(select(TraceEvent.output).where(TraceEvent.task_id == task.id, TraceEvent.kind == "rag"))
        ).scalars()
        ids: set[int] = set()
        for out in outputs:
            for item in out if isinstance(out, list) else []:
                if isinstance(item, dict):
                    ids.update(int(x) for x in item.get("ids", []) if isinstance(x, int) and x > 0)
        if ids:
            rows = (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.id.in_(ids)))).scalars().all()
            for c in rows:
                st = dict(c.stats or {"used": 0, "ok": 0, "fail": 0})
                if prev is None:
                    st["used"] = st.get("used", 0) + 1
                else:
                    st[prev] = max(0, st.get(prev, 0) - 1)
                st[now] = st.get(now, 0) + 1
                c.stats = st
            await s.flush()
            await self.sync_docs(s, list({c.doc_id for c in rows}))  # recompute the priors
        task.context = {**(task.context or {}), "kb_feedback": now}
        return len(ids)

    async def flagged_chunks(self, s: AsyncSession, min_used: int = 4, max_rate: float = 0.35) -> list[dict[str, Any]]:
        """Chunks that were often retrieved by tasks that failed: candidates for a review."""
        rows = (
            await s.execute(
                select(KnowledgeChunk.id, KnowledgeChunk.doc_id, KnowledgeChunk.text, KnowledgeChunk.stats, KnowledgeDoc.title)
                .join(KnowledgeDoc)
                .where(KnowledgeChunk.stats.is_not(None))
            )
        ).all()
        out = []
        for cid, did, text_, st, title in rows:
            used = (st or {}).get("used", 0)
            rate = (st or {}).get("ok", 0) / used if used else 1.0
            if used >= min_used and rate <= max_rate:
                out.append({"chunk_id": cid, "doc_id": did, "title": title, "text": text_[:300], "stats": st, "rate": rate})
        return sorted(out, key=lambda x: (x["rate"], -x["stats"]["used"]))

    # ================================================================ maintenance
    def _missing_embedding_sql(self) -> str:
        # JSON columns written before none_as_null stored the JSON literal 'null'
        return "embedding IS NULL" if self.is_pg else "(embedding IS NULL OR embedding = 'null')"

    async def count_missing_embeddings(self, s: AsyncSession) -> int:
        return int(
            (await s.execute(text(f"SELECT count(*) FROM knowledge_chunks WHERE {self._missing_embedding_sql()}"))).scalar_one()
        )

    async def embedding_changed(self, s: AsyncSession) -> bool:
        """True when the configured embedding model differs from the one the stored vectors were made with."""
        if not self.embedder.enabled:
            return False
        meta = await s.get(SystemMeta, "embedding")
        want = {"provider": self.settings.embed_provider, "model": self.settings.embed_model, "dim": self.settings.embed_dim}
        return meta is not None and (meta.value or {}) != want

    async def _set_embedding_meta(self, s: AsyncSession) -> None:
        meta = await s.get(SystemMeta, "embedding")
        if meta is None:
            meta = SystemMeta(key="embedding")
            s.add(meta)
        meta.value = {
            "provider": self.settings.embed_provider,
            "model": self.settings.embed_model,
            "dim": self.settings.embed_dim,
        }

    async def embed_missing(self, s: AsyncSession, batch: int = 32, progress=None, all_chunks: bool = False) -> int:
        """Embed chunks without a vector (all chunks when the model changed or all_chunks=True). Commits per batch."""
        if not self.embedder.enabled:
            raise RuntimeError("KBE_EMBED_PROVIDER is 'none': no embedding model configured")
        if all_chunks or await self.embedding_changed(s):
            await s.execute(text("UPDATE knowledge_chunks SET embedding = NULL"))
            await s.commit()
            s.expire_all()  # loaded chunks would otherwise keep their old vectors and skip the write
        total = await self.count_missing_embeddings(s)
        done, last = 0, 0
        while True:
            ids = (
                (
                    await s.execute(
                        text(
                            "SELECT id FROM knowledge_chunks WHERE id > :last AND "
                            f"{self._missing_embedding_sql()} ORDER BY id LIMIT :n"
                        ),
                        {"last": last, "n": batch},
                    )
                )
                .scalars()
                .all()
            )
            if not ids:
                break
            rows = (
                (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.id.in_(ids)).order_by(KnowledgeChunk.id)))
                .scalars()
                .all()
            )
            vecs = await self.embedder.embed([self.search_text(r.text, r.enrichment) for r in rows])
            for r, v in zip(rows, vecs, strict=True):
                r.embedding = v
            await s.commit()
            done += len(rows)
            last = ids[-1]
            if progress:
                await progress(done, total)
        await self._set_embedding_meta(s)
        await s.commit()
        self._recovered("embedding")
        return done

    async def reembed(self, s: AsyncSession, batch: int = 32, progress=None) -> int:
        """Recompute every chunk's embedding (after enabling or changing the embedding model)."""
        return await self.embed_missing(s, batch, progress, all_chunks=True)

    async def backfill_terms(self, s: AsyncSession, batch: int = 500) -> int:
        """Store BM25 tokens for chunks created before the index existed (or after a tokenizer change)."""
        n = 0
        while True:
            rows = (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.terms.is_(None)).limit(batch))).scalars().all()
            if not rows:
                break
            for r in rows:
                r.terms = index_terms(r.kind, self.search_text(r.text, r.enrichment))
            await s.commit()
            n += len(rows)
        if n:
            self.invalidate()
        return n

    async def retokenize(self, s: AsyncSession, batch: int = 500) -> int:
        """Recompute all BM25 tokens (after glossary words were added: jieba then keeps them as one word)."""
        await s.execute(text("UPDATE knowledge_chunks SET terms = NULL"))
        await s.commit()
        s.expire_all()
        n = await self.backfill_terms(s, batch)
        self.invalidate()
        return n

    async def sparse_missing(self, s: AsyncSession, batch: int = 32, progress=None, all_chunks: bool = False) -> int:
        """Compute BGE-M3 lexical weights for chunks without them (settings.sparse_provider)."""
        if not self.sparse.enabled:
            raise RuntimeError("KBE_SPARSE_PROVIDER is 'none': sparse retrieval is off")
        if all_chunks:
            await s.execute(text("UPDATE knowledge_chunks SET sparse = NULL"))
            await s.commit()
            s.expire_all()
        missing = "(sparse IS NULL)" if self.is_pg else "(sparse IS NULL OR sparse = 'null')"
        total = int((await s.execute(text(f"SELECT count(*) FROM knowledge_chunks WHERE {missing}"))).scalar_one())
        done, last = 0, 0
        while True:
            ids = (
                (
                    await s.execute(
                        text(f"SELECT id FROM knowledge_chunks WHERE id > :last AND {missing} ORDER BY id LIMIT :n"),
                        {"last": last, "n": batch},
                    )
                )
                .scalars()
                .all()
            )
            if not ids:
                break
            rows = (
                (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.id.in_(ids)).order_by(KnowledgeChunk.id)))
                .scalars()
                .all()
            )
            weights = await self.sparse.encode([self.search_text(r.text, r.enrichment) for r in rows])
            for r, w in zip(rows, weights, strict=True):
                r.sparse = w
            await s.commit()
            done += len(rows)
            last = ids[-1]
            if progress:
                await progress(done, total)
        self.invalidate()
        self._recovered("sparse")
        return done

    async def apply_enrichment(self, s: AsyncSession, chunk: KnowledgeChunk, enrichment: dict[str, Any]) -> None:
        chunk.enrichment = enrichment
        st = self.search_text(chunk.text, enrichment)
        chunk.terms = index_terms(chunk.kind, st)
        if self.embedder.enabled:
            chunk.embedding = (await self._vectors([st]))[0]  # None (filled in later) when the service is down
        if self.sparse.enabled:
            chunk.sparse = (await self._sparse_weights([st]))[0]
        await s.flush()
        await self.sync_docs(s, [chunk.doc_id])

    async def rag_status(self, s: AsyncSession) -> dict[str, Any]:
        by_kind = dict((await s.execute(select(KnowledgeChunk.kind, func.count()).group_by(KnowledgeChunk.kind))).all())
        enriched = dict(
            (
                await s.execute(
                    select(KnowledgeChunk.kind, func.count())
                    .where(KnowledgeChunk.enrichment.is_not(None))
                    .group_by(KnowledgeChunk.kind)
                )
            ).all()
        )
        await self._ensure_index(s)
        meta = await s.get(SystemMeta, "embedding")
        by_status = dict(
            (
                await s.execute(
                    select(func.coalesce(KnowledgeDoc.status, "approved"), func.count()).group_by(KnowledgeDoc.status)
                )
            ).all()
        )
        return {
            "chunks": by_kind,
            "enriched": enriched,
            "docs_by_status": by_status,
            "sparse": {"provider": self.settings.sparse_provider, "indexed_chunks": self.sparse_index.size},
            "keyword": {"engine": textindex_engine(), "indexed_chunks": self.index.size, "terms": len(self.index.postings)},
            "embedding": {
                "provider": self.settings.embed_provider,
                "model": self.settings.embed_model if self.embedder.enabled else None,
                "dim": self.settings.embed_dim if self.embedder.enabled else None,
                "missing": await self.count_missing_embeddings(s) if self.embedder.enabled else None,
                "model_changed": await self.embedding_changed(s),
                "stored_with": meta.value if meta else None,
            },
            "rerank": {"provider": self.settings.rerank_provider, "model": self.settings.rerank_model},
            # vector service failing right now: searches use keywords only
            "degraded": {k: {"error": v["error"], "at": v["at"]} for k, v in self.vector_down.items()},
            "query_expansion": self.settings.rag_query_expansion,
        }

    # ================================================================ CATIA API
    async def import_api(self, s: AsyncSession, data: dict[str, Any], *, with_chunks: bool = True) -> dict[str, int]:
        """Replace the API tables with a type-library export (see kbe-admin export-typelib)."""
        await s.execute(delete(ApiMember))
        await s.execute(delete(ApiInterface))
        for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source.like("chm:%")))).scalars().all():
            # the help stays; without this mark the next scan of the knowledge folder imports it again and fills
            # the descriptions of the new table
            d.meta = {k: v for k, v in (d.meta or {}).items() if k != "imported"}
        old = select(KnowledgeDoc.id).where(KnowledgeDoc.kind == "api", KnowledgeDoc.source.not_like("chm:%"))
        for did in (await s.execute(old)).scalars().all():
            await self.delete_document(s, did)
        model = ApiModel.from_dict(data, load_helpers())
        n_members = 0
        for iname, idata in data.get("interfaces", {}).items():
            s.add(ApiInterface(name=iname, base=idata.get("base"), library=idata.get("library", ""), doc=idata.get("doc", "")))
            for mname, md in idata.get("members", {}).items():
                s.add(
                    ApiMember(
                        interface=iname,
                        name=mname,
                        kind=md.get("kind", "method"),
                        params=md.get("params", []),
                        returns=md.get("returns"),
                        readonly=bool(md.get("readonly")),
                        doc=md.get("doc", ""),
                    )
                )
                n_members += 1
        await s.flush()
        if with_chunks:
            for iname, idata in data.get("interfaces", {}).items():
                members = [model.members[iname.lower()][m.lower()] for m in idata.get("members", {})]
                pieces = [member_text(m, idata.get("doc", ""), idata.get("base")) for m in members]
                header = (
                    f"接口 {iname}" + (f"（继承自 {idata['base']}）" if idata.get("base") else "") + f"：{idata.get('doc', '')}"
                )
                await self.add_document(
                    s,
                    kind="api",
                    title=f"CATIA API {iname}",
                    content="",
                    source="typelib",
                    origin="import",
                    meta={"interface": iname},
                    chunks=[header] + pieces,
                )
        meta = await s.get(SystemMeta, "api")
        if meta is None:
            meta = SystemMeta(key="api")
            s.add(meta)
        meta.value = {
            "release": data.get("release"),
            "source": data.get("source"),
            "complete": bool(data.get("complete")),
            "interfaces": len(data.get("interfaces", {})),
            "members": n_members,
        }
        self._api_model = None
        self.invalidate()
        return {"interfaces": len(data.get("interfaces", {})), "members": n_members}

    async def api_model(self, s: AsyncSession) -> ApiModel:
        if self._api_model is None:
            meta = await s.get(SystemMeta, "api")
            m = ApiModel(
                release=(meta.value or {}).get("release", "") if meta else "",
                complete=bool((meta.value or {}).get("complete")) if meta else False,
                helpers=load_helpers(),
            )
            for i in (await s.execute(select(ApiInterface))).scalars():
                m.add_interface(i.name, i.base, i.doc, i.library)
            for r in (await s.execute(select(ApiMember))).scalars():
                m.add_member(Member(r.interface, r.name, r.kind, r.params, r.returns, r.readonly, r.doc))
            self._api_model = m
        return self._api_model

    async def lookup_api(self, s: AsyncSession, names: list[str]) -> list[Member]:
        """'Interface.Member' (inheritance aware) or bare 'Member' (all interfaces having it)."""
        model = await self.api_model(s)
        out: list[Member] = []
        seen: set[tuple[str, str]] = set()
        for n in names:
            n = n.strip().strip("()")
            if not n:
                continue
            if "." in n:
                iface, mname = n.rsplit(".", 1)
                mems = [model.resolve_member(iface, mname)] if model.canonical(iface) else model.members_named(mname)
            else:
                mems = model.members_named(n)
            for m in mems[:5]:
                if m and (m.interface, m.name) not in seen:
                    seen.add((m.interface, m.name))
                    out.append(m)
        return out

    async def document_text(self, s: AsyncSession, doc_id: int) -> str:
        """The whole document from its chunks (a long recipe is stored as several chunks, each headed by the title
        unless it already starts with it: that added heading is dropped again)."""
        title = await s.scalar(select(KnowledgeDoc.title).where(KnowledgeDoc.id == doc_id)) or ""
        rows = await s.scalars(select(KnowledgeChunk.text).where(KnowledgeChunk.doc_id == doc_id).order_by(KnowledgeChunk.seq))
        head = f"{title}\n"
        return "\n".join(t[len(head) :] if title and t.startswith(head) else t for t in rows)

    async def interface_members(self, s: AsyncSession, iface: str) -> list[Member]:
        model = await self.api_model(s)
        return model.members_of(iface) if model.canonical(iface) else []

    # ================================================================ seeding
    async def seed(self, s: AsyncSession) -> list[str]:
        """Load the bundled sample API + the KBE function library when the knowledge base is empty."""
        done = []
        count = (await s.execute(select(func.count()).select_from(ApiInterface))).scalar_one()
        if count == 0:
            path = self.settings.api_db_path or asset("sample_api_v5r34.json")
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            await self.import_api(s, data)
            done.append(f"api:{path}")
        has_lib = (
            await s.execute(
                select(func.count()).select_from(KnowledgeDoc).where(KnowledgeDoc.kind == "funclib", stack_clause("catia"))
            )
        ).scalar_one()
        if not has_lib:
            helpers = load_helpers()
            pieces = [
                f"{name}({', '.join(h['params'])})" + (f" As {h['returns']}" if h.get("returns") else "") + f"\n{h['doc']}"
                for name, h in helpers.items()
            ]
            await self.add_document(
                s, kind="funclib", title="KBE 函数库与运行时", content="", source="kbe_lib.json", origin="import", chunks=pieces
            )
            done.append("funclib")  # the code rules come from the stack files (kb/repo.py)
        has_tc = (
            await s.execute(
                select(func.count())
                .select_from(KnowledgeDoc)
                .where(KnowledgeDoc.kind == "funclib", KnowledgeDoc.stack == "teamcenter")
            )
        ).scalar_one()
        if not has_tc:
            from ..codecheck import java

            pieces = [f"Kbe.{name}({', '.join(h['params'])}) -> {h['returns']}\n{h['doc']}" for name, h in java.helpers().items()]
            await self.add_document(
                s,
                kind="funclib",
                title="KBE Teamcenter 运行时（Kbe 类）",
                content="",
                source="java/kbe_lib.json",
                origin="import",
                chunks=pieces,
                stack="teamcenter",
                language="tcjava",
            )
            done.append("funclib:teamcenter")  # the code rules come from the stack files (kb/repo.py)
        has_cards = (
            await s.execute(select(func.count()).select_from(KnowledgeDoc).where(KnowledgeDoc.kind == "module"))
        ).scalar_one()
        if not has_cards:  # editable afterwards: origin manual, never overwritten by a rescan
            cards = catalog_modules.parse_cards(asset("module_cards.md").read_text(encoding="utf-8"))
            for key, (title, body) in cards.items():
                await self.add_document(
                    s,
                    kind="module",
                    title=f"模块卡片：{title}",
                    content=body,
                    source=f"builtin:module:{key}",
                    origin="manual",
                    stack="catia",
                    chunks=[f"模块卡片：{title}\n{body}"],
                )
            done.append("modules")
        return done

    async def module_cards(self, s: AsyncSession, keys: list[str]) -> str:
        """The (possibly edited) cards of the given modules, in the order given."""
        if not keys:
            return ""
        rows = (
            await s.execute(
                select(KnowledgeDoc.id, KnowledgeDoc.source, KnowledgeDoc.title, KnowledgeChunk.text)
                .join(KnowledgeChunk)
                .where(KnowledgeDoc.kind == "module", KnowledgeDoc.enabled.is_(True))
                .order_by(KnowledgeChunk.seq)
            )
        ).all()
        by_key: dict[str, list[str]] = {}
        for _, source, _title, text_ in rows:
            key = catalog_modules.card_key(source or "")
            if key:
                by_key.setdefault(key, []).append(text_)
        return "\n\n".join("\n".join(by_key[k]) for k in keys if k in by_key)


def merge_api_cards(hits: list[Hit]) -> list[Hit]:
    """Fold API hits about the same Interface.Member (signature from the type library, description from the
    CHM help, ...) into one card, so they don't take several of the k result slots."""
    out: list[Hit] = []
    cards: dict[str, Hit] = {}
    for h in hits:
        key = api_key(h.text) if h.kind == "api" else None
        if key is None:
            out.append(h)
            continue
        card = cards.get(key)
        if card is None:
            cards[key] = h
            out.append(h)
            continue
        have = set(card.text.splitlines())
        extra = [ln for ln in h.text.splitlines()[1:] if ln.strip() and ln not in have]
        if extra:
            card.text += "\n" + "\n".join(extra)
        card.merged.append(h.chunk_id)
    return out


def interleave(a: list[Hit], b: list[Hit]) -> list[Hit]:
    out: list[Hit] = []
    for i in range(max(len(a), len(b))):
        out += a[i : i + 1] + b[i : i + 1]
    return out


def take_shares(local: list[Hit], remote: list[Hit], k: int, share: float) -> list[Hit]:
    """Without a rerank model: the company RAG gets about `share` of the k slots, unused slots go to the other."""
    n_remote = min(len(remote), max(1, round(k * share)))
    n_local = min(len(local), k - n_remote)
    n_remote = min(len(remote), k - n_local)
    return interleave(local[:n_local], remote[:n_remote])
