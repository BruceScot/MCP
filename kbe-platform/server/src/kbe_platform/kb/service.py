"""Knowledge base: documents/chunks with hybrid retrieval, and the CATIA API tables.

Retrieval = keyword candidates (SQL LIKE on query terms) + vector candidates when an embedding
model is configured (pgvector on PostgreSQL, in-process cosine elsewhere), merged with
reciprocal-rank fusion, plus results of the company RAG over MCP when configured, optionally
re-scored by a rerank model or by the chat model (rerank_provider=llm).

Local mode (no embedding / rerank model) = keyword retrieval; the workflow compensates by letting
the chat model expand the query into search terms first (see workflow/context.py: expand_query).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.apimodel import ApiModel, Member, load_helpers
from ..config import ASSETS_DIR, Settings
from ..models import ApiInterface, ApiMember, KnowledgeChunk, KnowledgeDoc, SystemMeta
from .chunking import split_code, split_text
from .embed import Embedder, Reranker, cosine, terms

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


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{5,}")


def _identifiers(query: str) -> list[str]:
    """API-like words of the query (CamelCase or with '_' or digits), e.g. AddNewPointCoord, KBE_Arg."""
    return [w for w in _IDENT.findall(query) if re.search(r"[a-z][A-Z]|_|\d", w)][:6]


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
            s.add(KnowledgeChunk(doc_id=doc.id, kind=kind, seq=i, text=t, embedding=v))
        await s.flush()
        return doc

    async def delete_document(self, s: AsyncSession, doc_id: int) -> None:
        await s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))
        await s.execute(delete(KnowledgeDoc).where(KnowledgeDoc.id == doc_id))

    # ================================================================ retrieval
    async def _keyword(
        self, s: AsyncSession, query: str, kinds: list[str] | None, limit: int
    ) -> tuple[list[tuple[int, float]], set[int]]:
        """Keyword candidates and the chunk ids containing an exact API identifier of the query."""
        qterms = sorted({t for t in terms(query) if len(t) >= 2}, key=len, reverse=True)[:8]
        if not qterms:
            return [], set()
        stmt = (
            select(KnowledgeChunk.id, KnowledgeChunk.text)
            .join(KnowledgeDoc)
            .where(KnowledgeDoc.enabled.is_(True))
            .where(or_(*[KnowledgeChunk.text.ilike(f"%{t}%") for t in qterms]))
            .limit(400)
        )
        if kinds:
            stmt = stmt.where(KnowledgeChunk.kind.in_(kinds))
        rows = (await s.execute(stmt)).all()
        idents = [re.compile(rf"(?<![A-Za-z0-9_]){re.escape(w)}(?![A-Za-z0-9_])", re.I) for w in _identifiers(query)]
        scored = []
        exact: set[int] = set()
        for cid, txt in rows:
            low = txt.lower()
            score = sum(min(low.count(t.lower()), 3) * (1 + len(t) / 6) for t in qterms)
            if any(rx.search(txt) for rx in idents):
                exact.add(cid)
            scored.append((cid, score))
        scored.sort(key=lambda x: -x[1])
        return scored[:limit], exact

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
                .where(KnowledgeChunk.id.in_(ids))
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
            hits.sort(key=lambda h: -h.score)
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

    async def reembed(self, s: AsyncSession, batch: int = 64) -> int:
        """Recompute every chunk's embedding (after enabling or changing the embedding model)."""
        if not self.embedder.enabled:
            raise RuntimeError("KBE_EMBED_PROVIDER is 'none': nothing to embed")
        n, last = 0, 0
        while True:
            rows = (
                (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.id > last).order_by(KnowledgeChunk.id).limit(batch)))
                .scalars()
                .all()
            )
            if not rows:
                return n
            vecs = await self.embedder.embed([r.text for r in rows])
            for r, v in zip(rows, vecs, strict=True):
                r.embedding = v
            await s.flush()
            n += len(rows)
            last = rows[-1].id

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
