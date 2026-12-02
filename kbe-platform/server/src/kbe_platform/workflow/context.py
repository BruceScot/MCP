"""Builds the retrieved context (API, function library, cases, rules, fixes) that goes into prompts."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..codecheck.apimodel import load_helpers
from ..config import ASSETS_DIR
from ..kb.service import KnowledgeService
from ..llm.gateway import LLMGateway
from ..llm.profiles import ModelProfile
from .schemas import QueryExpansion


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 20] + "\n...(已截断)"


def funclib_text() -> str:
    rows = []
    for name, h in load_helpers().items():
        sig = f"{name}({', '.join(h['params'])})" + (f" As {h['returns']}" if h.get("returns") else "")
        rows.append(f"- `{sig}`：{h['doc']}")
    return "\n".join(rows)


def rules_text() -> str:
    return (ASSETS_DIR / "coding_rules.md").read_text(encoding="utf-8")


def spec_query(spec: dict[str, Any]) -> str:
    parts = [spec.get("title", ""), spec.get("summary", "")] + spec.get("behaviour", []) + spec.get("outputs", [])
    return "\n".join(p for p in parts if p)


async def api_context(
    kb: KnowledgeService,
    s: AsyncSession,
    profile: ModelProfile,
    *,
    names: list[str] | None = None,
    query: str = "",
    tracer=None,
) -> str:
    """Exact members for the names the plan/checker mentions + semantic search over the API docs."""
    lines: list[str] = []
    seen: set[str] = set()
    model = await kb.api_model(s)

    def lib(iface: str) -> str:
        name = (model.interfaces.get(model.canonical(iface) or "", {}) or {}).get("library") or ""
        return f"[{name}] " if name else ""

    for m in await kb.lookup_api(s, names or []):
        sig = m.signature
        if sig not in seen:
            seen.add(sig)
            lines.append(f"- {lib(m.interface)}`{sig}`" + (f"：{m.doc}" if m.doc else ""))
    if query:
        hits = await kb.search(s, query, kinds=["api"], k=profile.rag_api_k)
        for h in hits:
            first = h.text.split("\n")[1] if "\n" in h.text else h.text
            if first not in seen:
                seen.add(first)
                lines.append("- `" + first + "`" + ("：" + " ".join(h.text.split("\n")[2:3]) if h.text.count("\n") > 1 else ""))
        if tracer:
            await tracer(
                {"kind": "rag", "name": "api", "input": {"query": query, "names": names}, "output": [h.title for h in hits]}
            )
    limit = max(10, profile.rag_api_k * 2)
    return "\n".join(lines[:limit]) or "（无）"


async def doc_context(
    kb: KnowledgeService,
    s: AsyncSession,
    profile: ModelProfile,
    query: str,
    kinds: list[str],
    tracer=None,
    k: int | None = None,
) -> str:
    hits = await kb.search(s, query, kinds=kinds, k=k or profile.rag_doc_k, tracer=tracer)
    if tracer:
        await tracer(
            {
                "kind": "rag",
                "name": ",".join(kinds),
                "input": {"query": query},
                "output": [{"title": h.title, "score": round(h.score, 4)} for h in hits],
            }
        )
    if not hits:
        return "（无）"
    per = max(400, profile.prompt_char_budget // (4 * max(1, len(hits))))
    return "\n\n".join(f"### {h.title}\n{clip(h.text, per)}" for h in hits)


async def expand_query(llm: LLMGateway, text: str, tracer=None) -> QueryExpansion:
    """Let the chat model bridge the gap a missing embedding model leaves: Chinese requirement -> search terms
    in both languages + candidate CATIA API names (checked against the API tables by the caller)."""
    return await llm.structured(
        [{"role": "user", "content": prompts.render("expand", text=text[:4000])}],
        QueryExpansion,
        purpose="expand",
        tracer=tracer,
    )


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
