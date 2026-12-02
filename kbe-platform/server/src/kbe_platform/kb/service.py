"""Knowledge base: documents/chunks with hybrid retrieval, and the CATIA API tables.

Retrieval = keyword candidates (SQL LIKE on query terms) + vector candidates when an embedding
model is configured (pgvector on PostgreSQL, in-process cosine elsewhere), merged with
reciprocal-rank fusion, plus results of the company RAG over MCP when configured, optionally
re-scored by a rerank model or by the chat model (rerank_provider=llm).

Local mode (no embedding / rerank model) = keyword retrieval; the workflow compensates by letting
the chat model expand the query into search terms first (see workflow/context.py: expand_query).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.apimodel import ApiModel, Member, load_helpers
from ..config import ASSETS_DIR, Settings
from ..models import ApiInterface, ApiMember, KnowledgeChunk, KnowledgeDoc, SystemMeta
from .chunking import split_code, split_text
from .embed import Embedder, Reranker, cosine
from .textindex import TextIndex, tokenize
from .textindex import engine as textindex_engine

KINDS = ("api", "doc", "funclib", "case", "errorfix", "rule", "code")


@dataclass
class Hit:
    chunk_id: int
    doc_id: int
    kind: str
    title: str
    text: str
    score: float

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
    def __init__(self, settings: Settings, embedder: Embedder, reranker: Reranker, is_pg: bool):
        self.settings = settings
        self.embedder = embedder
        self.reranker = reranker
        self.is_pg = is_pg
        self._api_model: ApiModel | None = None
        self.external = None  # ExternalMcpManager, for company RAG served over MCP (settings.rag_mcp_server)
        self.index = TextIndex()
        self.version = 0  # bumped on every knowledge change; the BM25 index rebuilds lazily
        self._index_lock = asyncio.Lock()

    def invalidate(self) -> None:
        """Call after documents/chunks were added, removed, enabled or disabled."""
        self.version += 1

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
    ) -> KnowledgeDoc:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        pieces = chunks if chunks is not None else (split_code(content) if is_code else split_text(content))
        if not pieces:
            pieces = [content.strip() or title]
        doc = KnowledgeDoc(kind=kind, title=title, source=source, origin=origin, meta=meta or {})
        s.add(doc)
        await s.flush()
        texts = [p if p.startswith(title) else f"{title}\n{p}" for p in pieces]
        vectors = await self.embedder.embed(texts) if self.embedder.enabled else [None] * len(texts)
        for i, (t, v) in enumerate(zip(texts, vectors, strict=True)):
            s.add(KnowledgeChunk(doc_id=doc.id, kind=kind, seq=i, text=t, embedding=v, terms=" ".join(tokenize(t))))
        await s.flush()
        self.invalidate()
        return doc

    async def delete_document(self, s: AsyncSession, doc_id: int) -> None:
        await s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))
        await s.execute(delete(KnowledgeDoc).where(KnowledgeDoc.id == doc_id))
        self.invalidate()

    # ================================================================ retrieval
    async def _ensure_index(self, s: AsyncSession) -> None:
        if self.index.built_version == self.version:
            return
        async with self._index_lock:
            version = self.version
            if self.index.built_version == version:
                return
            rows = (
                await s.execute(
                    select(KnowledgeChunk.id, KnowledgeChunk.kind, KnowledgeChunk.terms, KnowledgeChunk.text)
                    .join(KnowledgeDoc)
                    .where(KnowledgeDoc.enabled.is_(True))
                )
            ).all()
            # chunks from before the BM25 upgrade have no stored terms: tokenise on the fly (backfill persists them)
            self.index.build(((r[0], r[1], r[2] if r[2] is not None else " ".join(tokenize(r[3]))) for r in rows), version)

    async def _keyword(
        self, s: AsyncSession, query: str, kinds: list[str] | None, limit: int
    ) -> tuple[list[tuple[int, float]], set[int]]:
        """BM25 candidates and the chunk ids containing an exact API identifier of the query."""
        await self._ensure_index(s)
        return self.index.search(query, kinds, limit)

    async def _vector(self, s: AsyncSession, query: str, kinds: list[str] | None, limit: int) -> list[tuple[int, float]]:
        if not self.embedder.enabled:
            return []
        qv = (await self.embedder.embed([query]))[0]
        if self.is_pg:
            kind_sql = "AND c.kind = ANY(:kinds)" if kinds else ""
            sql = text(
                f"SELECT c.id, 1 - (c.embedding <=> CAST(:q AS vector)) AS score FROM knowledge_chunks c "
                f"JOIN knowledge_docs d ON d.id = c.doc_id WHERE d.enabled {kind_sql} "
                f"ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :n"
            )
            params: dict[str, Any] = {"q": "[" + ",".join(f"{x:.6f}" for x in qv) + "]", "n": limit}
            if kinds:
                params["kinds"] = kinds
            return [(r[0], float(r[1])) for r in (await s.execute(sql, params)).all()]
        stmt = select(KnowledgeChunk.id, KnowledgeChunk.embedding).join(KnowledgeDoc).where(KnowledgeDoc.enabled.is_(True))
        if kinds:
            stmt = stmt.where(KnowledgeChunk.kind.in_(kinds))
        scored = [(cid, cosine(qv, emb)) for cid, emb in (await s.execute(stmt.limit(50000))).all() if emb]
        scored.sort(key=lambda x: -x[1])
        return scored[:limit]

    async def search(self, s: AsyncSession, query: str, kinds: list[str] | None = None, k: int = 8, tracer=None) -> list[Hit]:
        """Hybrid search over the built-in knowledge base, merged with the company RAG (MCP) when configured."""
        if not query.strip():
            return []
        pool = max(k * 4, 20)
        kw, exact = await self._keyword(s, query, kinds, pool)
        vec = await self._vector(s, query, kinds, pool)
        fused: dict[int, float] = {}
        for ranking in (kw, vec):
            for rank, (cid, _) in enumerate(ranking):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (60 + rank)
        for cid in exact:  # an exact API identifier from the query beats fuzzy similarity
            if cid in fused:
                fused[cid] += 0.05
        ids = sorted(fused, key=lambda c: -fused[c])[: max(k * 3, 10)]
        rows = (
            await s.execute(
                select(KnowledgeChunk.id, KnowledgeChunk.doc_id, KnowledgeChunk.kind, KnowledgeDoc.title, KnowledgeChunk.text)
                .join(KnowledgeDoc)
                .where(KnowledgeChunk.id.in_(ids), KnowledgeDoc.enabled.is_(True))  # index may lag behind
            )
        ).all()
        by_id = {r[0]: r for r in rows}
        hits = [Hit(r[0], r[1], r[2], r[3], r[4], fused[r[0]]) for cid in ids if (r := by_id.get(cid))]
        remote = await self._remote(query, kinds, k, tracer)
        if remote:  # interleave: built-in and company knowledge both get a fair share before reranking
            merged: list[Hit] = []
            for i in range(max(len(hits), len(remote))):
                merged += [h for h in (hits[i : i + 1] + remote[i : i + 1])]
            hits = merged
        if not hits:
            return []
        scores = await self.reranker.rerank(query, [h.text for h in hits], k, tracer) if self.reranker.enabled else None
        if scores:
            for h, sc in zip(hits, scores, strict=True):
                h.score = sc
            # a chunk containing an API name the query spells out stays ahead of fuzzy matches after reranking
            hits.sort(key=lambda h: (h.chunk_id not in exact, -h.score))
        return hits[:k]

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
            Hit(0, 0, wanted[0] if len(wanted) == 1 else "doc", h["title"], h["text"], h["score"]) for h in parse_rag_result(raw)
        ]
        if tracer:
            await tracer({"kind": "rag", "name": f"mcp:{st.rag_mcp_server}", "input": args, "output": [h.title for h in hits]})
        return hits[:k]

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
                r.terms = " ".join(tokenize(self.search_text(r.text, r.enrichment)))
            await s.commit()
            n += len(rows)
        if n:
            self.invalidate()
        return n

    async def apply_enrichment(self, s: AsyncSession, chunk: KnowledgeChunk, enrichment: dict[str, Any]) -> None:
        chunk.enrichment = enrichment
        st = self.search_text(chunk.text, enrichment)
        chunk.terms = " ".join(tokenize(st))
        if self.embedder.enabled:
            chunk.embedding = (await self.embedder.embed([st]))[0]
        self.invalidate()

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
        return {
            "chunks": by_kind,
            "enriched": enriched,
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
            "query_expansion": self.settings.rag_query_expansion,
        }

    # ================================================================ CATIA API
    async def import_api(self, s: AsyncSession, data: dict[str, Any], *, with_chunks: bool = True) -> dict[str, int]:
        """Replace the API tables with a type-library export (see kbe-admin export-typelib)."""
        await s.execute(delete(ApiMember))
        await s.execute(delete(ApiInterface))
        old = (await s.execute(select(KnowledgeDoc.id).where(KnowledgeDoc.kind == "api"))).scalars().all()
        for did in old:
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

    async def interface_members(self, s: AsyncSession, iface: str) -> list[Member]:
        model = await self.api_model(s)
        return model.members_of(iface) if model.canonical(iface) else []

    # ================================================================ seeding
    async def seed(self, s: AsyncSession) -> list[str]:
        """Load the bundled sample API + the KBE function library when the knowledge base is empty."""
        done = []
        count = (await s.execute(select(func.count()).select_from(ApiInterface))).scalar_one()
        if count == 0:
            path = self.settings.api_db_path or ASSETS_DIR / "sample_api_v5r34.json"
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            await self.import_api(s, data)
            done.append(f"api:{path}")
        has_lib = (
            await s.execute(select(func.count()).select_from(KnowledgeDoc).where(KnowledgeDoc.kind == "funclib"))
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
            await self.add_document(
                s,
                kind="rule",
                title="KBE 代码约定",
                source="builtin",
                origin="import",
                content=(ASSETS_DIR / "coding_rules.md").read_text(encoding="utf-8"),
            )
            done.append("funclib")
        return done
