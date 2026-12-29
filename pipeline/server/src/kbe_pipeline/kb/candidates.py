"""Function library candidates: CATIA API members that keep failing in tasks, for the maintainer to decide what
to wrap in the KBE function library next (Kbe.* in assets/dotnet/KbeLib.cs)."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from kbe_shared.models import KnowledgeChunk, KnowledgeDoc, Requirement, Task
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.apimodel import ApiModel
from ..codecheck.dotnet import asset

# Members that appear in almost every error text and say nothing about which operation failed
STOP = {
    "item", "items", "count", "name", "names", "parent", "value", "values", "application", "activedocument",
    "documents", "document", "type", "add", "remove", "part", "product", "products", "selection", "string",
    "length", "message", "error", "exception", "object", "update", "position",
}  # fmt: skip
VERSION = re.compile(r"未通过（第 (\d+) 版）")
WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
FUNC = re.compile(r"^    (public )?static (?!readonly)[^(=;]+?\b(\w+)\s*\(", re.M)


def wrapped_members() -> dict[str, list[str]]:
    """lower(member) -> the public Kbe functions that call it, directly or through a private helper."""
    src = asset("KbeLib.cs")
    starts = [(m.start(), m.group(2), bool(m.group(1))) for m in FUNC.finditer(src)]
    uses: dict[str, set[str]] = {}
    public: set[str] = set()
    for i, (pos, fn, pub) in enumerate(starts):
        body = src[pos : starts[i + 1][0] if i + 1 < len(starts) else len(src)]
        uses.setdefault(fn, set()).update(m.group(1).lower() for m in re.finditer(r"\.(\w+)\b", body))
        uses[fn].update("()" + m.group(1) for m in re.finditer(r"(?<![.\w])(\w+)\s*\(", body))
        if pub:
            public.add(fn)

    def closure(fn: str, seen: set[str]) -> set[str]:
        out = {u for u in uses.get(fn, set()) if not u.startswith("()")}
        for u in uses.get(fn, set()):
            h = u[2:]
            if u.startswith("()") and h in uses and h not in seen:
                out |= closure(h, seen | {h})
        return out

    result: dict[str, set[str]] = defaultdict(set)
    for fn in public:
        for member in closure(fn, {fn}):
            result[member].add(fn)
    return {k: sorted(v) for k, v in result.items()}


def _members(text: str, api: ApiModel) -> dict[str, str]:
    """lower(name) -> 'Interface.Member' (or the bare name when several interfaces have it) for API members in text."""
    found: dict[str, str] = {}
    for w in WORD.findall(text):
        key = w.lower()
        if key in STOP or key in found:
            continue
        ms = api.members_named(w)
        if ms:
            ifaces = sorted({m.interface for m in ms})
            found[key] = f"{ifaces[0]}.{ms[0].name}" if len(ifaces) == 1 else ms[0].name
    return found


def _line(text: str, word: str) -> str:
    for ln in text.splitlines():
        if re.search(rf"\b{re.escape(word)}\b", ln, re.I):
            return ln.strip()[:240]
    return text.strip().splitlines()[0][:240] if text.strip() else ""


def suggest(wrapped_by: list[str], inside: int, tasks: int, fixes: int) -> str:
    """library: fails inside a Kbe function (check the library); use_wrapper: code called the API itself although a
    Kbe function covers it (tell the model); wrap / watch: not covered yet."""
    if wrapped_by:
        return "library" if inside else "use_wrapper"
    return "wrap" if tasks >= 2 or fixes >= 2 else "watch"


async def library_candidates(s: AsyncSession, api: ApiModel, limit: int = 100) -> list[dict[str, Any]]:
    rows = (await s.execute(select(Task.id, Task.context, Requirement.title).join(Requirement))).all()
    stats: dict[str, dict[str, Any]] = {}
    for tid, ctx, title in rows:
        for e in (ctx or {}).get("journal") or []:
            if e.get("kind") != "problem":
                continue
            v = VERSION.search(e.get("title") or "")
            if not v:
                continue
            text = f"{e.get('title', '')}\n{e.get('detail', '')}"
            for key, label in _members(text, api).items():
                st = stats.setdefault(key, {"api": label, "failures": 0, "tasks": {}, "example": "", "at": "", "inside": 0})
                st["failures"] += 1
                st["inside"] += "KbeException" in text  # thrown inside a Kbe function
                st["tasks"][tid] = title
                if (e.get("at") or "") >= st["at"]:
                    st["at"] = e.get("at") or ""
                    st["example"] = _line(text, key.split(".")[-1])
    if not stats:
        return []
    fixes: dict[str, int] = defaultdict(int)
    q = select(KnowledgeChunk.doc_id, KnowledgeChunk.text).join(KnowledgeDoc).where(KnowledgeDoc.kind == "errorfix")
    seen: set[tuple[int, str]] = set()
    for did, text in (await s.execute(q)).all():
        for key in _members(text, api):
            if key in stats and (did, key) not in seen:
                seen.add((did, key))
                fixes[key] += 1
    wrapped = wrapped_members()
    out = []
    for key, st in stats.items():
        by = wrapped.get(key, [])
        n = len(st["tasks"])
        out.append(
            {
                "api": st["api"],
                "failures": st["failures"],
                "tasks": [{"id": t, "title": title} for t, title in sorted(st["tasks"].items())],
                "errorfix": fixes.get(key, 0),
                "wrapped_by": by,
                "suggest": suggest(by, st["inside"], n, fixes.get(key, 0)),
                "example": st["example"],
                "last_at": st["at"],
            }
        )
    out.sort(key=lambda r: (-len(r["tasks"]), -r["failures"], -r["errorfix"], r["api"]))
    return out[:limit]
