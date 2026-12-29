"""Domain glossary (Chinese CATIA term -> English search tokens): built-in terms (assets/glossary.json) plus
terms edited on the Knowledge page, and candidates mined from the knowledge base for an administrator to
confirm.

Mining: Chinese words and English API-name parts that occur together in the same place - the enrichment of a
chunk (Chinese summary / keywords next to the CATIA APIs it uses) or an API description (Chinese interface /
member doc next to the interface / member name) - with a cosine-style association score. No model call.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from kbe_shared.models import ApiInterface, ApiMember, KnowledgeChunk, SystemMeta
from kbe_shared.textterms import _CAMEL, STOP, builtin_glossary, glossary, set_custom_glossary, tokenize
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

META_KEY = "glossary"
_GENERIC_EN = {"add", "new", "get", "set", "item", "count", "name", "value", "the", "and", "for", "from", "with", "type"}


def _store(meta: SystemMeta | None) -> dict[str, Any]:
    v = dict(meta.value or {}) if meta else {}
    return {"terms": v.get("terms", {}), "removed": v.get("removed", []), "candidates": v.get("candidates", [])}


async def load(s: AsyncSession) -> dict[str, Any]:
    data = _store(await s.get(SystemMeta, META_KEY))
    set_custom_glossary(data["terms"], data["removed"])
    return data


async def save(s: AsyncSession, data: dict[str, Any]) -> None:
    meta = await s.get(SystemMeta, META_KEY)
    if meta is None:
        meta = SystemMeta(key=META_KEY)
        s.add(meta)
    meta.value = {"terms": data["terms"], "removed": data["removed"], "candidates": data["candidates"]}
    set_custom_glossary(data["terms"], data["removed"])


def view(data: dict[str, Any]) -> dict[str, Any]:
    builtin = builtin_glossary()
    return {
        "builtin": {k: v for k, v in builtin.items() if k not in set(data["removed"])},
        "custom": data["terms"],
        "removed": data["removed"],
        "candidates": data["candidates"],
        "effective": len(glossary()),
    }


def _zh_words(text: str) -> set[str]:
    return {t for t in tokenize(text) if "一" <= t[0] <= "鿿" and len(t) >= 2 and t not in STOP}


def _en_parts(names: list[str]) -> set[str]:
    out: set[str] = set()
    for n in names:
        for part in re.split(r"[._]", n):
            out.update(p.lower() for p in _CAMEL.findall(part) if len(p) >= 3)
    return out - _GENERIC_EN


async def mine(s: AsyncSession, min_support: int = 2, min_score: float = 0.3, per_term: int = 3) -> list[dict[str, Any]]:
    """Candidate glossary entries {zh, en: [...], score, support} not yet in the glossary."""
    pairs: list[tuple[set[str], set[str]]] = []
    for enr in (await s.execute(select(KnowledgeChunk.enrichment).where(KnowledgeChunk.enrichment.is_not(None)))).scalars():
        if not isinstance(enr, dict):
            continue
        zh = _zh_words(" ".join([enr.get("summary", "")] + list(enr.get("keywords", []))))
        en = _en_parts(list(enr.get("apis", [])))
        if zh and en:
            pairs.append((zh, en))
    for name, doc in (await s.execute(select(ApiInterface.name, ApiInterface.doc))).all():
        if doc:
            pairs.append((_zh_words(doc), _en_parts([name])))
    for name, doc in (await s.execute(select(ApiMember.name, ApiMember.doc))).all():
        if doc:
            pairs.append((_zh_words(doc), _en_parts([name])))
    c_zh: Counter[str] = Counter()
    c_en: Counter[str] = Counter()
    c_pair: Counter[tuple[str, str]] = Counter()
    for zh, en in pairs:
        c_zh.update(zh)
        c_en.update(en)
        c_pair.update((z, e) for z in zh for e in en)
    gl = glossary()
    by_zh: dict[str, list[tuple[str, float, int]]] = {}
    for (z, e), n in c_pair.items():
        if n < min_support or e in gl.get(z, []):
            continue
        score = n / math.sqrt(c_zh[z] * c_en[e])
        if score >= min_score:
            by_zh.setdefault(z, []).append((e, score, n))
    out = []
    for z, lst in by_zh.items():
        lst.sort(key=lambda x: (-x[1], -x[2]))
        best = lst[:per_term]
        out.append(
            {
                "zh": z,
                "en": [e for e, _, _ in best],
                "score": round(best[0][1], 3),
                "support": best[0][2],
                "existing": gl.get(z, []),
            }
        )
    out.sort(key=lambda x: (-x["score"], -x["support"]))
    return out[:200]
