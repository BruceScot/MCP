"""Builds the retrieved context (API, function library, cases, rules, fixes) that goes into prompts."""

from __future__ import annotations

import json
import re
from typing import Any

from kbe_shared.llm.gateway import LLMGateway
from kbe_shared.llm.profiles import ModelProfile
from kbe_shared.llm.tools import ToolDef
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..kb.service import Hit, KnowledgeService
from .schemas import QueryExpansion


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 20] + "\n...(已截断)"


def spec_query(spec: dict[str, Any]) -> str:
    parts = [spec.get("title", ""), spec.get("summary", "")] + spec.get("behaviour", []) + spec.get("outputs", [])
    return "\n".join(p for p in parts if p)


# How retrieved material is labelled in prompts: the model should follow rules, adapt cases, and know what
# has been checked by a person.
KIND_LABELS = {
    "rule": "规范｜必须遵守",
    "module": "模块卡片｜能做什么、入口和常见的坑",
    "funclib": "KBE 函数库｜可直接调用",
    "api": "API 参考",
    "case": "案例｜参考写法",
    "code": "历史代码｜参考写法",
    "errorfix": "修复经验｜参考",
    "recipe": "操作配方｜调用链参考",
    "doc": "文档｜参考",
}
LANG_LABELS = {"catscript": "CATScript", "vba": "VBA", "csharp": "C#", "vbnet": "VB.NET", "tcjava": "Java", "pyauto": "Python"}


def hit_label(h: Hit) -> str:
    if h.source.startswith("mcp:"):
        return "企业知识库｜参考"
    parts = [KIND_LABELS.get(h.kind, h.kind)]
    if h.language:
        parts.append(LANG_LABELS.get(h.language, h.language))
    if h.origin == "auto":
        parts.append("已审核" if h.authority >= 2 else "未审核")
    return "｜".join(parts)


def trace_hits(hits: list[Hit]) -> list[dict[str, Any]]:
    """What a rag trace event records: enough to show the result and to credit the chunks later (feedback)."""
    return [
        {
            "title": h.title,
            "score": round(h.score, 4),
            "ids": [h.chunk_id, *h.merged] if h.chunk_id else [],
            "label": hit_label(h),
        }
        for h in hits
    ]


async def api_context(
    kb: KnowledgeService,
    s: AsyncSession,
    profile: ModelProfile,
    *,
    names: list[str] | None = None,
    query: str = "",
    tracer=None,
    stack: str = "catia",
    hits_out: list[Hit] | None = None,
    modules: list[str] | None = None,
) -> str:
    """Exact members for the names the plan/checker mentions + semantic search over the API docs.
    The API tables (exact member lookup) hold the CATIA type library; other stacks use the API documents only.
    hits_out, when given, receives the API document hits."""
    lines: list[str] = []
    seen: set[str] = set()
    model = await kb.api_model(s)

    def lib(iface: str) -> str:
        name = (model.interfaces.get(model.canonical(iface) or "", {}) or {}).get("library") or ""
        return f"[{name}] " if name else ""

    for m in await kb.lookup_api(s, names or []) if stack == "catia" else []:
        sig = m.signature
        if sig not in seen:
            seen.add(sig)
            lines.append(f"- {lib(m.interface)}`{sig}`" + (f"：{m.doc}" if m.doc else ""))
    if query:
        hits = await kb.search(s, query, kinds=["api"], k=profile.rag_api_k, stack=stack, modules=modules)
        if hits_out is not None:
            hits_out.extend(hits)
        for h in hits:
            body = h.text.split("\n")[1:] if "\n" in h.text else [h.text]
            first = body[0] if body else h.text
            if first not in seen:
                seen.add(first)
                rest = " ".join(x for x in body[1:3] if x)
                lines.append("- `" + first + "`" + ("：" + rest if rest else ""))
        if tracer:
            await tracer({"kind": "rag", "name": "api", "input": {"query": query, "names": names}, "output": trace_hits(hits)})
    limit = max(10, profile.rag_api_k * 2)
    missing = absent_members(model, names or []) if stack == "catia" else []
    return "\n".join(lines[:limit] + missing) or "（无）"


def absent_members(model: Any, names: list[str]) -> list[str]:
    """``Interface.Member`` names the type library does not have, with the members the object really has: the
    interface itself, or what a factory method returns (``AddNewBlend.FirstCurve`` -> HybridShapeBlend)."""
    out: list[str] = []
    for n in dict.fromkeys(x.strip().strip("()") for x in names):
        if "." not in n:
            continue
        owner, member = n.rsplit(".", 1)
        iface = model.canonical(owner)
        if not iface:
            returns = [m.returns for m in model.members_named(owner) if m.returns and model.canonical(m.returns)]
            iface = model.canonical(returns[0]) if returns else None
        if not iface or model.resolve_member(iface, member):
            continue
        members = [m.name for m in model.members_of(iface)]
        out.append(
            f"- 注意：{iface} 没有成员 {member}（{n} 不存在）。{iface} 的全部成员：{'、'.join(members[:80])}"
            + ("……" if len(members) > 80 else "")
        )
    return out


async def doc_context(
    kb: KnowledgeService,
    s: AsyncSession,
    profile: ModelProfile,
    query: str,
    kinds: list[str],
    tracer=None,
    k: int | None = None,
    language: str | None = None,
    stack: str | None = None,
    hits_out: list[Hit] | None = None,
    modules: list[str] | None = None,
) -> str:
    """Retrieved material as labelled sections, rules first: 【规范｜必须遵守】 / 【案例｜C#｜已审核】 ...
    hits_out, when given, receives the hits."""
    hits = await kb.search(
        s, query, kinds=kinds, k=k or profile.rag_doc_k, tracer=tracer, language=language, stack=stack, modules=modules
    )
    if hits_out is not None:
        hits_out.extend(hits)
    if tracer:
        await tracer(
            {
                "kind": "rag",
                "name": ",".join(kinds),
                "input": {"query": query, "language": language, "stack": stack, "modules": modules},
                "output": trace_hits(hits),
            }
        )
    return await format_hits(kb, s, profile, hits)


async def format_hits(kb: KnowledgeService, s: AsyncSession, profile: ModelProfile, hits: list[Hit]) -> str:
    """Hits as labelled sections, rules first; a recipe whole (its chunks once)."""
    if not hits:
        return "（无）"
    order = {"rule": 0, "module": 1, "funclib": 2, "api": 3, "errorfix": 4, "recipe": 5, "case": 6, "code": 7, "doc": 8}
    hits = sorted(hits, key=lambda h: order.get(h.kind, 9))  # stable: keeps the ranking inside a kind
    per = max(400, profile.prompt_char_budget // (4 * max(1, len(hits))))
    parts, seen = [], set()
    for h in hits:
        if h.kind == "recipe" and h.source == "kb":  # a call chain is only of use whole (stored as several chunks)
            if h.doc_id in seen:
                continue
            seen.add(h.doc_id)
            body = await kb.document_text(s, h.doc_id)
        else:
            body = clip(h.text, per)
        parts.append(f"### 【{hit_label(h)}】{h.title}\n{body}")
    return "\n\n".join(parts)


_ITEM = re.compile(r"^\s*(?:\d+|[一二三四五六七八九十]+)\s*[.、．)）]")


def requirement_items(text: str) -> list[str]:
    """The numbered items of a requirement (1. ... 2. ...), each with the lines that follow it; [] without items.
    A recipe matches one step: searched with the whole multi-step text it loses its place to the others."""
    items: list[list[str]] = []
    for line in text.splitlines():
        if _ITEM.match(line):
            items.append([line])
        elif items and line.strip():
            items[-1].append(line)
    return ["\n".join(x).strip() for x in items if "".join(x).strip()]


def repair_queries(failure: dict[str, Any], spec_q: str) -> dict[str, Any]:
    """Retrieval for a repair depends on what failed:
    static / compile  -> the members and types named in the errors (exact API lookup) + fixes of that error
    runtime           -> the failing step, the error message and the APIs it mentions
    assertion         -> cases of the same behaviour (what correct code looks like) + fixes
    review            -> the reviewer's comment against the spec"""
    kind = failure.get("kind", "")
    summary = failure.get("summary", "") or ""
    detail = str(failure.get("detail") or "")
    members = list(failure.get("members", []))
    mentioned = re.findall(r"\b([A-Z][A-Za-z0-9]+\.[A-Z][A-Za-z0-9]+)\b", summary + "\n" + detail[:4000])
    names = list(dict.fromkeys(members + mentioned))[:20]
    if kind in ("static", "compile"):
        return {
            "api_query": " ".join(names) + "\n" + summary[:400],
            "names": names,
            "fix_query": f"{kind} {summary[:800]}",
            "case_query": "",
        }
    if kind == "runtime":
        step = re.findall(r"(?:步骤|step)[:：\s]*([^\n]{1,80})", summary + "\n" + detail[:2000], re.I)
        return {
            "api_query": " ".join(step[:2]) + "\n" + summary[:500],
            "names": names,
            "fix_query": f"运行错误 {summary[:800]}",
            "case_query": "",
        }
    if kind == "assertion":
        return {
            "api_query": spec_q[:600] + "\n" + summary[:300],
            "names": names,
            "fix_query": f"验证失败 {summary[:600]}",
            "case_query": spec_q[:800] + "\n" + summary[:300],
        }
    return {"api_query": spec_q[:600] + "\n" + summary[:400], "names": names, "fix_query": summary[:800], "case_query": ""}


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


_KINDS = ["api", "doc", "funclib", "case", "errorfix", "rule", "code", "recipe", "module"]


def kb_tools(kb: KnowledgeService, s: AsyncSession, k: int, hits_out: list[Hit] | None = None) -> list[ToolDef]:
    """kb_search / kb_api for chats with (native or emulated) tool calling: the assistant, the spec discussion.
    hits_out, when given, receives the hits of every search."""

    async def kb_search(args: dict[str, Any]) -> Any:
        hits = await kb.search(s, args.get("query", ""), args.get("kinds"), k)
        if hits_out is not None:
            hits_out.extend(hits)
        out, seen = [], set()
        for h in hits:
            # a call chain is only of use whole: long recipes are stored as several chunks
            if h.kind == "recipe" and h.source == "kb":
                if h.doc_id in seen:
                    continue
                seen.add(h.doc_id)
                out.append({"title": h.title, "kind": h.kind, "text": await kb.document_text(s, h.doc_id)})
            else:
                out.append({"title": h.title, "kind": h.kind, "text": h.text[:1500]})
        return out

    async def kb_api(args: dict[str, Any]) -> Any:
        name = str(args.get("name", "")).strip()
        mems = (await kb.interface_members(s, name) if "." not in name else []) or await kb.lookup_api(s, [name])
        return [m.signature for m in mems[:60]] or "API 库中没有找到"

    return [
        ToolDef(
            "kb_search",
            "检索 KBE 知识库（API 文档、函数库、设计规范、操作配方、案例、修复经验）；操作配方返回全文",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索内容"},
                    "kinds": {"type": "array", "items": {"type": "string", "enum": _KINDS}, "description": "限定类型"},
                },
                "required": ["query"],
            },
            kb_search,
        ),
        ToolDef(
            "kb_api",
            "精确查询 CATIA API：接口名（列出全部成员）或 接口.成员 / 成员名",
            {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
            kb_api,
        ),
    ]
