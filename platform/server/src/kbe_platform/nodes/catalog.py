"""The catia-mcp tool catalog as the models see it: complete descriptions, searchable in Chinese.

Tool descriptions are English; requirements and acceptance criteria are Chinese. A truncated, untranslated tool
list made the test-design model miss tools that exist (``catia_measure`` returns point coordinates, but its first
60 characters did not say so). Here every tool is indexed with its full description and parameter descriptions,
English words are bridged to Chinese through the knowledge-base glossary, and prompts get the full text of the
tools most relevant to the text at hand (plus the names of all others).

The last tool list any node reported is kept (SystemMeta), so stages that run while no node is connected still
know what catia-mcp offers.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from kbe_shared.models import SystemMeta, utcnow
from kbe_shared.stacks import stack_of_tools
from kbe_shared.textterms import query_terms, reverse_glossary, tokenize

CATALOG_KEY = "mcp_tool_catalog"
GROUP_LABELS = {
    "session": "会话",
    "documents": "文档",
    "measure": "测量",
    "assembly": "装配",
    "properties": "属性与材料",
    "parameters": "参数",
    "part": "零件设计",
    "sketch": "草图",
    "gsd": "线框与曲面",
    "view": "视图",
    "export": "导出",
    "drawing": "工程图",
    "batch": "批处理",
    "script": "宏",
    "query": "查询",
    "data": "数据",
    "program": "程序",
}


def _meta(tool: dict[str, Any], name: str) -> str | None:
    """catia-mcp/tier, teamcenter-mcp/tier ...: every KBE MCP server uses <server>/<name>."""
    return next((v for k, v in (tool.get("_meta") or {}).items() if k.endswith("/" + name)), None)


def tier_of(tool: dict[str, Any]) -> str:
    tier = _meta(tool, "tier")
    if tier:
        return tier
    return "read" if (tool.get("annotations") or {}).get("readOnlyHint") else "write"


def group_of(tool: dict[str, Any]) -> str:
    return _meta(tool, "group") or "other"


def params_of(tool: dict[str, Any]) -> list[tuple[str, str, bool]]:
    schema = tool.get("inputSchema") or {}
    required = set(schema.get("required") or [])
    out = []
    for name, p in (schema.get("properties") or {}).items():
        desc = (p.get("description") or "").replace("\n", " ").strip()
        out.append((name, desc, name in required))
    return out


def describe(tool: dict[str, Any], params: bool = True) -> str:
    """Full description of one tool for a prompt (no truncation: the details are what the model needs)."""
    text = re.sub(r"\s+", " ", (tool.get("description") or "").strip())
    label = GROUP_LABELS.get(group_of(tool), group_of(tool))
    line = f"- {tool['name']}（{label}，{'只读' if tier_of(tool) == 'read' else '修改模型'}）：{text}"
    if params:
        ps = [f"{n}{'（必填）' if req else ''}{'：' + d if d else ''}" for n, d, req in params_of(tool)]
        if ps:
            line += "\n  参数：" + "；".join(ps)
    return line


def brief(tool: dict[str, Any]) -> str:
    """One line per tool: name and the whole first sentence of its description."""
    first = re.split(r"(?<=[.。])\s", (tool.get("description") or "").strip(), maxsplit=1)[0]
    first = re.sub(r"\s+", " ", first)
    return f"- {tool['name']}：{first}"


@dataclass
class ToolCatalog:
    tools: list[dict[str, Any]]
    _docs: list[Counter] = field(default_factory=list, repr=False)
    _idf: dict[str, float] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        rev = reverse_glossary()
        df: Counter = Counter()
        for t in self.tools:
            text = " ".join([t["name"].replace("_", " "), t.get("description") or ""] + [f"{n} {d}" for n, d, _ in params_of(t)])
            toks = tokenize(text)
            toks += [zh for tok in toks for zh in rev.get(tok, [])]  # point -> 点, measure -> 测量
            toks.append(GROUP_LABELS.get(group_of(t), ""))
            c = Counter(x for x in toks if x)
            self._docs.append(c)
            df.update(c.keys())
        n = max(len(self.tools), 1)
        self._idf = {tok: math.log(1 + n / f) for tok, f in df.items()}

    def __bool__(self) -> bool:
        return bool(self.tools)

    def names(self) -> set[str]:
        return {t["name"] for t in self.tools}

    def get(self, name: str) -> dict[str, Any] | None:
        return next((t for t in self.tools if t["name"] == name), None)

    def search(self, query: str, k: int = 8, tier: str | None = None, exclude: set[str] = frozenset()) -> list[dict]:
        """Tools ranked by weighted token overlap (query tokens + glossary translations, idf-weighted)."""
        q = query_terms(query)
        scored = []
        for t, doc in zip(self.tools, self._docs, strict=True):
            if t["name"] in exclude or (tier and tier_of(t) != tier):
                continue
            s = sum(w * self._idf.get(tok, 0) * (1 + math.log(doc[tok])) for tok, w in q.items() if doc.get(tok))
            if s > 0:
                scored.append((s, t))
        scored.sort(key=lambda x: -x[0])
        return [t for _, t in scored[:k]]

    def prompt(self, query: str, tier: str | None = None, k: int = 8) -> str:
        """Prompt section: full text of the most relevant tools, then every other tool in one line."""
        if not self.tools:
            return "（没有可用的 MCP 工具清单）"
        top = self.search(query, k, tier)
        rest = [t for t in self.tools if t not in top and (not tier or tier_of(t) == tier)]
        out = ["与本任务最相关的工具（完整说明）："] + [describe(t) for t in top] if top else []
        if rest:
            out += ["", "其他工具（名称和用途）："] + [brief(t) for t in rest]
        return "\n".join(out)


def catalog_key(stack: str) -> str:
    return CATALOG_KEY if stack == "catia" else f"{CATALOG_KEY}:{stack}"


async def remember(sm, tools: list[dict[str, Any]]) -> None:
    """Keep the latest tool list a node reported, per stack (for stages that run while no node is connected)."""
    key = catalog_key(stack_of_tools(tools))
    async with sm() as s:
        row = await s.get(SystemMeta, key)
        if row is None:
            row = SystemMeta(key=key, value={})
            s.add(row)
        row.value = {"tools": tools, "at": utcnow().isoformat()}
        await s.commit()


async def load(svc: Any, conn: Any = None, stack: str = "catia") -> ToolCatalog:
    """Tools of the given node if it is ready, else the last list any node of the stack reported."""
    if conn is not None and conn.mcp.ready.is_set() and conn.mcp.tools:
        return ToolCatalog(list(conn.mcp.tools))
    async with svc.sm() as s:
        row = await s.get(SystemMeta, catalog_key(stack))
        return ToolCatalog(list((row.value or {}).get("tools", [])) if row else [])
