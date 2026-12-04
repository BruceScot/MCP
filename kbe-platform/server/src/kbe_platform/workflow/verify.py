"""Evaluate test assertions: macro log + CATIA state read back through catia-mcp tools."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..nodes.catalog import tier_of
from ..nodes.mcp_client import McpClient, McpError
from .schemas import Assertion

_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


@dataclass
class MacroLog:
    text: str = ""
    steps: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    results: dict[str, str] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    ended_ok: bool = False
    started: bool = False

    @classmethod
    def parse(cls, text: str | None) -> MacroLog:
        log = cls(text=text or "")
        for raw in (text or "").splitlines():
            line = raw.strip()
            if line == "START":
                log.started = True
            elif line.startswith("STEP "):
                log.steps.append(line[5:])
            elif line.startswith("ERROR"):
                log.errors.append(line)
            elif line.startswith("RESULT "):
                k, _, v = line[7:].partition("=")
                log.results[k.strip()] = v.strip()
            elif line.startswith("MESSAGE "):
                log.messages.append(line[8:])
            elif line == "END OK":
                log.ended_ok = True
        return log


def _num(text: str | float | int | None) -> float | None:
    if isinstance(text, (int, float)):
        return float(text)
    m = _NUM.search(str(text or ""))
    return float(m.group()) if m else None


_NUMERIC_WITH_UNIT = re.compile(r"\s*[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*[A-Za-z°²³]*\s*")


def values_match(actual: Any, expected: str | None, tol: float | None) -> bool:
    """Numbers (units ignored, e.g. '20mm' vs '20') compare with a tolerance, everything else as text."""
    if expected is None:
        return actual is not None
    a, e = _num(actual), _num(expected)
    if a is not None and e is not None and _NUMERIC_WITH_UNIT.fullmatch(str(expected)):
        return abs(a - e) <= (tol if tol is not None else max(1e-3, abs(e) * 1e-6))
    return str(actual).strip().lower() == str(expected).strip().lower()


def tree_objects(tree: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, type) of every object in a catia_get_tree result (part or product)."""
    out: list[tuple[str, str]] = []
    t = tree.get("tree", tree)

    def geo_set(gs: dict[str, Any]) -> None:
        out.append((gs.get("name", ""), "HybridBody"))
        for e in gs.get("elements", []):
            out.append((e.get("name", ""), e.get("type", "")))
        for sub in gs.get("sets", []):
            geo_set(sub)

    for b in t.get("bodies", []):
        out.append((b.get("name", ""), "Body"))
        for sk in b.get("sketches", []):
            out.append((sk if isinstance(sk, str) else sk.get("name", ""), "Sketch"))
        for f in b.get("features", []):
            out.append((f.get("name", ""), f.get("type", "")))
    for gs in t.get("geometrical_sets", []):
        geo_set(gs)

    def product(p: dict[str, Any]) -> None:
        out.append((p.get("instance", ""), "Product"))
        for c in p.get("children", []):
            product(c)

    if "instance" in t:
        product(t)
    return out


def dig(value: Any, path: str | None) -> Any:
    """``a.b.0.c`` inside a tool result (dicts by key, lists by index); None when the path does not exist."""
    for part in [x for x in (path or "").split(".") if x]:
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.lstrip("-").isdigit() and -len(value) <= int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


class MissingTool(Exception):
    pass


class Unverifiable(Exception):
    """The assertion is malformed for what the tool returns: no verdict on the code."""


_ORDER = {
    "increasing": lambda x, y: x < y,
    "decreasing": lambda x, y: x > y,
    "non_decreasing": lambda x, y: x <= y,
    "non_increasing": lambda x, y: x >= y,
}
_ORDER_TEXT = {"increasing": "严格递增", "decreasing": "严格递减", "non_decreasing": "不减", "non_increasing": "不增"}


class Verifier:
    def __init__(self, mcp: McpClient, macro: dict[str, Any], log: MacroLog):
        self.mcp = mcp
        self.macro = macro
        self.log = log
        self._tree: list[tuple[str, str]] | None = None

    async def objects(self) -> list[tuple[str, str]]:
        if self._tree is None:
            self._tree = tree_objects(await self.mcp.call_tool("catia_get_tree", {"max_items": 5000}))
        return self._tree

    async def check(self, a: Assertion) -> dict[str, Any]:
        error = False  # the check itself could not be carried out (not a verdict on the code)
        try:
            ok, detail = await self._check(a)
        except McpError as exc:
            ok, detail, error = False, f"工具调用失败：{exc}", True
        except Unverifiable as exc:
            ok, detail, error = False, f"断言无法判断：{exc}", True
        except MissingTool as exc:
            out = {"assertion": a.model_dump(exclude_none=True), "ok": False, "error": True, "missing_tool": str(exc)}
            return out | {"detail": f"执行节点的 catia-mcp 没有工具 {exc}"}
        if detail.startswith("未知断言类型") or detail.startswith("tool_value 只能"):
            error = True
        out = {"assertion": a.model_dump(exclude_none=True), "ok": ok, "detail": detail}
        return out | {"error": True} if error else out

    async def _check(self, a: Assertion) -> tuple[bool, str]:
        t = a.type
        if t == "macro_ok":
            if not self.macro.get("ok"):
                return False, f"宏执行失败：{self.macro.get('error')}"
            if self.log.errors:
                return False, self.log.errors[0]
            if self.log.text and not self.log.ended_ok:
                return False, "日志中没有 END OK（宏可能中途退出）"
            return True, "宏运行完成"
        if t == "macro_error":  # the tool must refuse (bad input): it reports an error and stops
            errors = [str(self.macro.get("error") or ""), *self.log.errors]
            failed = not self.macro.get("ok") or bool(self.log.errors)
            if not failed:
                return False, "期望工具报错，但运行成功了"
            if a.text and not any(a.text in e for e in errors):
                return False, f"工具报错了，但报错中没有 {a.text!r}：{next(e for e in errors if e)[:200]}"
            return True, f"工具按预期报错：{next(e for e in errors if e)[:200]}"
        if t == "log_contains":
            return (a.text or "") in self.log.text, f"日志{'包含' if (a.text or '') in self.log.text else '不包含'} {a.text!r}"
        if t == "result_value":
            actual = self.log.results.get(a.name or "")
            if actual is None and isinstance(self.macro.get("result"), (dict, list)):  # a catia-mcp tool's result
                actual = dig(self.macro["result"], a.name)
            if actual is None:
                return False, f"没有输出结果 {a.name}（已有：{list(self.log.results)}）"
            return values_match(actual, a.expected, a.tolerance), f"{a.name} = {actual}，期望 {a.expected}"
        if t == "update_ok":
            r = await self.mcp.call_tool("catia_update", {})
            return bool(r.get("ok")), "更新成功" if r.get("ok") else f"更新失败：{r.get('error')}"
        if t in ("object_exists", "object_absent"):
            names = [n for n, _ in await self.objects()]
            found = (a.name or "") in names
            want = t == "object_exists"
            return found == want, f"{a.name} {'存在' if found else '不存在'}"
        if t == "object_count":
            objs = await self.objects()
            sel = [
                n
                for n, ty in objs
                if (not a.name_prefix or n.startswith(a.name_prefix))
                and (not a.type_contains or a.type_contains.lower() in ty.lower())
                and (a.name_prefix or a.type_contains)
            ]
            n = len(sel)
            lo = a.min if a.min is not None else 0
            hi = a.max if a.max is not None else float("inf")
            return lo <= n <= hi, f"匹配 {n} 个（要求 {lo}~{hi}）：{sel[:10]}"
        if t == "parameter_value":
            r = await self.mcp.call_tool("catia_list_parameters", {"contains": a.name, "limit": 50})
            params = r.get("parameters", [])
            exact = [p for p in params if p["name"].replace("/", "\\").split("\\")[-1] == a.name or p["name"] == a.name]
            cand = exact or params
            if not cand:
                return False, f"没有参数 {a.name}"
            p = cand[0]
            return values_match(p["value"], a.expected, a.tolerance), f"{p['name']} = {p['value']}，期望 {a.expected}"
        if t == "volume_between":
            r = await self.mcp.call_tool("catia_measure_body", {"body": a.body} if a.body else {})
            v = r.get("volume_mm3")
            if v is None:
                return False, f"无法测量体积：{r}"
            lo = a.min if a.min is not None else float("-inf")
            hi = a.max if a.max is not None else float("inf")
            return lo <= v <= hi, f"体积 {v} mm³（要求 {a.min}~{a.max}）"
        if t == "tool_value":
            spec = next((x for x in self.mcp.tools if x.get("name") == a.tool), None)
            if spec is None:
                raise MissingTool(a.tool or "(未填写工具名)")
            if tier_of(spec) != "read":
                return False, f"tool_value 只能使用只读工具，{a.tool} 会修改模型"
            value = dig(await self.mcp.call_tool(a.tool or "", a.args or {}), a.path)
            label = f"{a.tool}{'.' + a.path if a.path else ''} = {value}"
            if a.order:
                nums = [_num(v) for v in value] if isinstance(value, list) else []
                if not nums or None in nums:
                    raise Unverifiable(f"{label} 不是数值列表，无法检查顺序")
                pairs = list(zip(nums, nums[1:], strict=False))
                ok = all(_ORDER[a.order](x, y) for x, y in pairs)
                return ok, f"{label[:300]}（要求 {_ORDER_TEXT[a.order]}）"
            if isinstance(value, (dict, list)):  # comparing a whole object with a value can never pass
                raise Unverifiable(f"{label[:200]}：path 指向的是对象或列表，不是单个值")
            if a.min is not None or a.max is not None:
                v = _num(value)
                lo = a.min if a.min is not None else float("-inf")
                hi = a.max if a.max is not None else float("inf")
                return v is not None and lo <= v <= hi, f"{label}（要求 {a.min}~{a.max}）"
            return values_match(value, a.expected, a.tolerance), f"{label}，期望 {a.expected}"
        return False, f"未知断言类型 {t}"
