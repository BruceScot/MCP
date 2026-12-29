"""Operation recipes: language-neutral CATIA call chains for Automation programs (C#, Python).

Drafted by the chat model from a recorded macro (designer assistant), from textbook sections in the knowledge base,
or from a released tool that passed its test in CATIA. Every draft waits for an administrator on the knowledge
review page (drafts from trusted sections can be approved at once, see auto_approve); approved recipes are
retrieved next to cases when C# / Python code is planned, generated and repaired.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from kbe_shared.models import KnowledgeChunk, KnowledgeDoc, SystemMeta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from . import recipe_refs

RECIPE_LANGS = ("csharp", "pyauto")
SOURCES = {"macro": "录制宏", "textbook": "教材", "task": "已发布工具，CATIA 中测试通过", "model": "设计数模"}
MAX_MATERIAL = 12000
_TITLE = re.compile(r"^\s*标题[:：]\s*(.+)$", re.M)


async def draft(
    svc: Any,
    s: AsyncSession,
    *,
    origin: str,
    material: str,
    title: str = "",
    source: str = "",
    meta: dict[str, Any] | None = None,
    tracer: Any = None,
) -> KnowledgeDoc | None:
    """A pending recipe drafted from the material, or None when the material has no CATIA call chain."""
    user = prompts.render("recipe", source=SOURCES[origin], title=title or "（无）", material=material[:MAX_MATERIAL])
    msg = await svc.llm.chat([{"role": "user", "content": user}], purpose="recipe", tracer=tracer)
    text = (msg.get("content") or "").strip().strip("`").strip()
    m = _TITLE.search(text)
    if not text or text.startswith("无配方") or m is None:
        return None
    name = m.group(1).strip()[:80]
    return await svc.kb.add_document(
        s,
        kind="recipe",
        title=f"配方：{name}（{SOURCES[origin].split('，')[0]}）",
        content="",
        source=source,
        origin="auto",
        meta={"recipe_from": origin, "verified": origin == "task", **(meta or {})},
        chunks=[f"{text}\n来源：{SOURCES[origin]}" + (f"《{title}》" if title else "")],
        status="pending",
        stack="catia",
    )


# up to the next section: 检查 in the common format, 要点 in older recipes
_CHAIN = re.compile(r"调用链[^\n:：]*[:：](.*?)(?:^(?:检查|要点|可衔接)[:：]|\Z)", re.S | re.M)
_MEMBER = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)")


def unsupported_members(recipe: str, material: str) -> list[str]:
    """Members the recipe's call chain uses that the source material never mentions (a model invention)."""
    m = _CHAIN.search(recipe)
    names = dict.fromkeys(_MEMBER.findall(m.group(1) if m else recipe))
    return [n for n in names if not re.search(rf"\b{re.escape(n)}\b", material[:MAX_MATERIAL])]


async def auto_approve(svc: Any, s: AsyncSession, doc: KnowledgeDoc, material: str, user: str, hold: bool = False) -> list[str]:
    """Approve a recipe drafted from trusted material (official samples) unless its call chain names a member the
    material does not contain (or hold: a near duplicate); such a recipe stays pending. Returns those members."""
    text = "\n".join((await s.execute(select(KnowledgeChunk.text).where(KnowledgeChunk.doc_id == doc.id))).scalars())
    missing = unsupported_members(text, material)
    if not missing and not hold:
        await svc.kb.review_doc(s, doc, "approve", user, "自动采纳：调用链中的成员都出现在原资料中")
    return missing


# ------------------------------------------------------------------ which documents already have recipes; duplicates
def sample_filter() -> Any:
    """Documents that are macro samples (official CAA samples and the like): they hold a CATScript / VBA entry point."""
    has_main = select(KnowledgeChunk.id).where(KnowledgeChunk.doc_id == KnowledgeDoc.id, KnowledgeChunk.text.ilike("%CATMain%"))
    return (KnowledgeDoc.kind == "doc") & has_main.exists()


async def made_from(s: AsyncSession, doc_ids: list[int]) -> dict[int, list[int]]:
    """Source document id -> ids of the recipes drafted from it (source 'doc:<id>', any review status)."""
    if not doc_ids:
        return {}
    keys = [f"doc:{i}" for i in doc_ids]
    q = select(KnowledgeDoc.id, KnowledgeDoc.source).where(KnowledgeDoc.kind == "recipe", KnowledgeDoc.source.in_(keys))
    rows = (await s.execute(q)).all()
    out: dict[int, list[int]] = {}
    for rid, src in rows:
        out.setdefault(int(src.split(":", 1)[1]), []).append(rid)
    return out


def chain_members(text: str) -> set[str]:
    m = _CHAIN.search(text)
    return set(_MEMBER.findall(m.group(1) if m else text))


def similarity(a: str, b: str) -> float:
    """Two recipes are alike when their call chains use (nearly) the same members; short chains compare as text."""
    ma, mb = chain_members(a), chain_members(b)
    if len(ma) >= 2 and len(mb) >= 2:
        return len(ma & mb) / len(ma | mb)
    ca, cb = (_CHAIN.search(t) for t in (a, b))
    return difflib.SequenceMatcher(None, ca.group(1) if ca else a, cb.group(1) if cb else b).ratio()


DUPLICATE = 0.8


async def recipe_texts(s: AsyncSession) -> list[tuple[KnowledgeDoc, str]]:
    docs = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.kind == "recipe").order_by(KnowledgeDoc.id))).scalars().all()
    rows = (
        await s.execute(
            select(KnowledgeChunk.doc_id, KnowledgeChunk.text)
            .where(KnowledgeChunk.doc_id.in_([d.id for d in docs]))
            .order_by(KnowledgeChunk.seq)
        )
    ).all()
    text: dict[int, str] = {}
    for did, t in rows:
        text[did] = text.get(did, "") + t
    return [(d, text.get(d.id, "")) for d in docs]


async def duplicate_of(s: AsyncSession, doc: KnowledgeDoc) -> tuple[KnowledgeDoc, float] | None:
    """The most similar other recipe when it is a near duplicate of this one."""
    items = await recipe_texts(s)
    mine = next((t for d, t in items if d.id == doc.id), "")
    best = max(((d, similarity(mine, t)) for d, t in items if d.id != doc.id), key=lambda x: x[1], default=None)
    return best if best and best[1] >= DUPLICATE else None


def _keep_rank(d: KnowledgeDoc) -> tuple:
    """Which recipe of a duplicate group to keep: approved, verified in CATIA, most cited, oldest."""
    return (d.status in (None, "approved"), bool((d.meta or {}).get("verified")), d.ref_count or 0, -d.id)


async def duplicate_groups(s: AsyncSession) -> list[list[dict[str, Any]]]:
    """Groups of near-duplicate recipes (single linkage at DUPLICATE); the first of each group is the one to keep."""
    items = await recipe_texts(s)
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    score: dict[int, float] = {}
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            sim = similarity(items[i][1], items[j][1])
            if sim >= DUPLICATE:
                parent[root(j)] = root(i)
                score[i], score[j] = max(score.get(i, 0), sim), max(score.get(j, 0), sim)
    groups: dict[int, list[int]] = {}
    for i in range(len(items)):
        groups.setdefault(root(i), []).append(i)
    out = []
    for idx in groups.values():
        if len(idx) < 2:
            continue
        idx.sort(key=lambda i: _keep_rank(items[i][0]), reverse=True)
        out.append(
            [
                {
                    "id": items[i][0].id,
                    "title": items[i][0].title,
                    "status": items[i][0].status or "approved",
                    "ref_count": items[i][0].ref_count or 0,
                    "source": items[i][0].source,
                    "similarity": round(score.get(i, 0), 2),
                    "keep": n == 0,
                }
                for n, i in enumerate(idx)
            ]
        )
    return out


async def retire_textbook(settings: Any, s: AsyncSession) -> int:
    """Once per database: switch off the recipes drafted from textbooks and samples (designer 12-27: in 33 tasks they
    were retrieved 135 times and never cited; most are a single API call). Nothing is deleted. A recipe with a
    reference program passed a test in CATIA and stays on, and whatever is switched on again later stays on."""
    if await s.get(SystemMeta, "textbook_recipes_retired") is not None:
        return 0
    q = select(KnowledgeDoc).where(
        KnowledgeDoc.kind == "recipe",
        KnowledgeDoc.enabled.is_(True),
        KnowledgeDoc.status.is_(None) | (KnowledgeDoc.status == "approved"),
    )
    docs = [d for d in (await s.execute(q)).scalars() if (d.meta or {}).get("recipe_from") == "textbook"]
    docs = [d for d in docs if not any((recipe_refs.root(settings) / recipe_refs.key(d)).glob("*.json"))]
    for d in docs:
        d.enabled = False
    s.add(SystemMeta(key="textbook_recipes_retired", value={"ids": [d.id for d in docs]}))
    return len(docs)


async def draft_from_doc(svc: Any, s: AsyncSession, did: int, *, auto: bool, user: str) -> dict[str, Any]:
    """One knowledge-base document -> a recipe draft; approved at once with auto when the chain is supported by the
    document and the recipe is not a near duplicate of an existing one."""
    d = await s.get(KnowledgeDoc, did)
    if d is None or d.kind != "doc":
        return {"doc_id": did, "ok": False, "error": "不是文档类资料"}
    q = select(KnowledgeChunk.text).where(KnowledgeChunk.doc_id == did).order_by(KnowledgeChunk.seq)
    text_ = "\n".join((await s.execute(q)).scalars().all())
    r = await draft(svc, s, origin="textbook", material=text_, title=d.title, source=f"doc:{did}", meta={"doc_id": did})
    if r is None:
        await s.commit()
        return {"doc_id": did, "ok": False, "error": "没有调用链"}
    dup = await duplicate_of(s, r)
    if dup:
        r.meta = {**(r.meta or {}), "duplicate_of": dup[0].id}
    missing = await auto_approve(svc, s, r, text_, user, hold=dup is not None) if auto else []
    await s.commit()
    out = {"doc_id": did, "ok": True, "approved": r.status == "approved", "unsupported": missing, "recipe": r}
    if dup:
        out["duplicate_of"] = {"id": dup[0].id, "title": dup[0].title, "similarity": round(dup[1], 2)}
    return out


async def draft_many(svc: Any, s: AsyncSession, doc_ids: list[int], *, auto: bool, redo: bool, user: str, progress=None):
    """Background job: recipes for many documents, skipping those that already have one unless redo."""
    done = {} if redo else await made_from(s, doc_ids)
    res = {"drafted": 0, "approved": 0, "pending": 0, "duplicates": 0, "no_chain": 0, "skipped": 0, "failed": 0}
    errors: list[str] = []
    for n, did in enumerate(doc_ids, 1):
        if did in done:
            res["skipped"] += 1
        else:
            try:
                r = await draft_from_doc(svc, s, did, auto=auto, user=user)
                r.pop("recipe", None)
            except Exception as exc:  # noqa: BLE001 - one bad document does not stop the batch
                await s.rollback()
                res["failed"] += 1
                errors.append(f"#{did}: {exc}"[:300])
                r = None
            if r is not None:
                if not r["ok"]:
                    res["no_chain" if r["error"] == "没有调用链" else "failed"] += 1
                else:
                    res["drafted"] += 1
                    res["approved" if r["approved"] else "pending"] += 1
                    res["duplicates"] += "duplicate_of" in r
        if progress:
            await progress(n, len(doc_ids))
    return res | {"errors": errors[:20]}
