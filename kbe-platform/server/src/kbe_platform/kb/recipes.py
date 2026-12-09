"""Operation recipes: language-neutral CATIA call chains for Automation programs (C#, Python).

Drafted by the chat model from a recorded macro (designer assistant), from textbook sections in the knowledge base,
or from a released tool that passed its test in CATIA. Every draft waits for an administrator on the knowledge
review page (drafts from trusted sections can be approved at once, see auto_approve); approved recipes are
retrieved next to cases when C# / Python code is planned, generated and repaired.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..models import KnowledgeChunk, KnowledgeDoc

RECIPE_LANGS = ("csharp", "pyauto")
SOURCES = {"macro": "录制宏", "textbook": "教材", "task": "已发布工具，CATIA 中测试通过"}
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


_CHAIN = re.compile(r"调用链[:：](.*?)(?:要点[:：]|$)", re.S)
_MEMBER = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)")


def unsupported_members(recipe: str, material: str) -> list[str]:
    """Members the recipe's call chain uses that the source material never mentions (a model invention)."""
    m = _CHAIN.search(recipe)
    names = dict.fromkeys(_MEMBER.findall(m.group(1) if m else recipe))
    return [n for n in names if not re.search(rf"\b{re.escape(n)}\b", material[:MAX_MATERIAL])]


async def auto_approve(svc: Any, s: AsyncSession, doc: KnowledgeDoc, material: str, user: str) -> list[str]:
    """Approve a recipe drafted from trusted material (official samples) unless its call chain names a member the
    material does not contain; such a recipe stays pending. Returns those members ([] = approved)."""
    text = "\n".join((await s.execute(select(KnowledgeChunk.text).where(KnowledgeChunk.doc_id == doc.id))).scalars())
    missing = unsupported_members(text, material)
    if not missing:
        await svc.kb.review_doc(s, doc, "approve", user, "自动采纳：调用链中的成员都出现在原资料中")
    return missing
