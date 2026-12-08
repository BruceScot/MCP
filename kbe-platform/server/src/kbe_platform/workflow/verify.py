"""Evaluate test assertions: macro log + CATIA state read back through catia-mcp tools."""

from __future__ import annotations

import json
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
    checks: list[tuple[bool, str]] = field(default_factory=list)  # Kbe.Check / KBE_Check: (ok, "name: detail")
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
            elif line.startswith("CHECK OK ") or line.startswith("CHECK FAIL "):
                ok = line.startswith("CHECK OK ")
                log.checks.append((ok, line[9:] if ok else line[11:]))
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


def values_match(actual: Any, expected: Any, tol: float | None, rel: float | None = None) -> bool:
    """Numbers (units ignored, e.g. '20mm' vs '20') compare with a tolerance (absolute ``tol`` and / or relative
    ``rel``), everything else as text (booleans as true / false)."""
    if expected is None:
        return actual is not None
    a, e = _num(actual), _num(expected)
    if a is not None and e is not None and _NUMERIC_WITH_UNIT.fullmatch(str(expected)):
        if tol is None and rel is None:
            return abs(a - e) <= max(1e-3, abs(e) * 1e-6)
        return abs(a - e) <= max(tol or 0.0, (rel or 0.0) * abs(e))
    return _text(actual) == _text(expected)


def _text(v: Any) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else str(v).strip().lower()


def tree_objects(tree: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(name, type, parent name) of every object in a catia_get_tree result (part or product)."""
    out: list[tuple[str, str, str]] = []
    t = tree.get("tree", tree)

    def geo_set(gs: dict[str, Any], parent: str) -> None:
        name = gs.get("name", "")
        out.append((name, "HybridBody", parent))
        for e in gs.get("elements", []):
            out.append((e.get("name", ""), e.get("type", ""), name))
        for sub in gs.get("sets", []):
            geo_set(sub, name)

    for b in t.get("bodies", []):
        body = b.get("name", "")
        out.append((body, "Body", ""))
        for sk in b.get("sketches", []):
            out.append((sk if isinstance(sk, str) else sk.get("name", ""), "Sketch", body))
        for f in b.get("features", []):
            out.append((f.get("name", ""), f.get("type", ""), body))
    for gs in t.get("geometrical_sets", []):
        geo_set(gs, "")

    def product(p: dict[str, Any], parent: str) -> None:
        out.append((p.get("instance", ""), "Product", parent))
        for c in p.get("children", []):
            product(c, p.get("instance", ""))

    if "instance" in t:
        product(t, "")
    return out


async def snapshot(mcp: McpClient) -> list[tuple[str, str, str]]:
    """The model's objects before a run, for model_unchanged."""
    return tree_objects(await mcp.call_tool("catia_get_tree", {"max_items": 5000}))


_PATH = re.compile(r"\[([^\]=]+)=([^\]]*)\]|([^.\[\]]+)")


def dig(value: Any, path: str | None) -> Any:
    """A field inside a tool result; None when the path does not exist.

    ``a.b.0.c``: dicts by key, lists by index; ``curves[name=Spline.1].length_mm``: the first list item whose field
    has that value; ``#``: the length of a list (or the number of keys of an object), e.g. ``curves.#``."""
    for key, want, part in _PATH.findall(path or ""):
        if key:
            if not isinstance(value, list):
                return None
            value = next((x for x in value if isinstance(x, dict) and _text(x.get(key.strip(), "")) == _text(want)), None)
        elif part == "#":
            value = len(value) if isinstance(value, (list, dict)) else None
        elif isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.lstrip("-").isdigit() and -len(value) <= int(part) < len(value):
            value = value[int(part)]
        else:
            return None
        if value is None:
            return None
    return value


def missing_field(value: Any, path: str | None) -> str:
    """Why ``path`` finds nothing in ``value``: the first step that does not exist and the fields there are ("" when
    the path exists, possibly with a null value)."""
    done: list[str] = []
    for key, want, part in _PATH.findall(path or ""):
        step = f"[{key}={want}]" if key else part
        nxt = dig(value, step)
        if nxt is None and not (isinstance(value, dict) and part in value):
            here = ".".join(done) or "结果顶层"
            if isinstance(value, dict):
                return f"{here} 没有 {step}，可用字段：{', '.join(list(value)[:30])}"
            if isinstance(value, list) and key:
                names = [str(x.get(key.strip())) for x in value if isinstance(x, dict)][:20]
                return f"{here} 中没有 {key}={want} 的项，已有：{', '.join(names)}"
            return f"{here} 是 {type(value).__name__}，没有 {step}"
        value = nxt
        done.append(step)
    return ""


_REF = re.compile(r"\{result\.([^{}]+)\}")


# Values from two different calculations (the tool's own result, catia_measure) never agree more closely than this.
MIN_REL_TOLERANCE = 1e-4


def _json(text: str | None) -> Any:
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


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
    """Checks the assertions of one run. ``before``: the model's objects before that run (model_unchanged)."""

    def __init__(self, mcp: McpClient, macro: dict[str, Any], log: MacroLog, before: list | None = None):
        self.mcp = mcp
        self.macro = macro
        self.log = log
        self.before = before
        self._tree: list[tuple[str, str, str]] | None = None

    async def objects(self) -> list[tuple[str, str, str]]:
        if self._tree is None:
            self._tree = await snapshot(self.mcp)
        return self._tree

    def result(self, path: str | None) -> Any:
        """A value this run returned: a KBE_Result line of a macro / program, or a field of a catia-mcp tool's result."""
        value = self.log.results.get(path or "")
        if value is None and isinstance(self.macro.get("result"), (dict, list)):
            value = dig(self.macro["result"], path)
        return value

    def returned(self) -> str:
        """What this run did return, so a wrong reference can be corrected instead of guessed again."""
        res = self.macro.get("result")
        keys = list(self.log.results) or (list(res) if isinstance(res, dict) else [])
        return "实际返回的键：" + "、".join(keys[:30]) if keys else "这次运行没有返回结果"

    def resolve(self, value: Any) -> Any:
        """``{result.<path>}`` in an expected value or a tool argument: the value this run returned (the name of the
        object the tool created, a measured value to compare with ...). A whole-string reference keeps its type."""
        if isinstance(value, dict):
            return {k: self.resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve(v) for v in value]
        if not isinstance(value, str) or "{result." not in value:
            return value

        def get(path: str) -> Any:
            v = self.result(path)
            if v is None:
                raise Unverifiable(f"本次运行的返回结果中没有 {path}，无法引用 {{result.{path}}}（{self.returned()}）")
            return v

        whole = _REF.fullmatch(value.strip())
        if whole:
            return get(whole.group(1))
        return _REF.sub(lambda m: str(get(m.group(1))), value)

    def compare(self, label: str, value: Any, a: Assertion) -> tuple[bool, str]:
        """``value`` (read back or returned) against the assertion: order, min / max or expected (+ tolerances)."""
        if a.order:
            nums = [_num(v) for v in value] if isinstance(value, list) else []
            if not nums or None in nums:
                raise Unverifiable(f"{label[:200]} 不是数值列表，无法检查顺序")
            ok = all(_ORDER[a.order](x, y) for x, y in zip(nums, nums[1:], strict=False))
            return ok, f"{label[:300]}（要求 {_ORDER_TEXT[a.order]}）"
        if isinstance(value, (dict, list)):
            whole = _json(a.expected)
            if isinstance(whole, (dict, list)):  # e.g. warnings == []
                return value == whole, f"{label[:300]}，期望 {a.expected}"
            # comparing a whole object with a value can never pass
            raise Unverifiable(f"{label[:200]}：path 指向的是对象或列表，不是单个值（列表长度用 .#）")
        if a.min is not None or a.max is not None:
            v = _num(value)
            lo = a.min if a.min is not None else float("-inf")
            hi = a.max if a.max is not None else float("inf")
            return v is not None and lo <= v <= hi, f"{label}（要求 {a.min}~{a.max}）"
        if a.expected is not None and a.expected.strip().lower() in ("none", "null"):
            raise Unverifiable(f"{label[:200]}：expected 写成了 {a.expected}，要求非空请用 min / max，要求数值请写具体值")
        expected = self.resolve(a.expected)
        rel = max(a.rel_tolerance, MIN_REL_TOLERANCE) if a.rel_tolerance else None
        tols = [f"±{a.tolerance}" if a.tolerance is not None else "", f"相对误差 {rel}" if rel else ""]
        tol = f"（{'，'.join(x for x in tols if x)}）" if any(tols) else ""
        return values_match(value, expected, a.tolerance, rel), f"{label}，期望 {expected}{tol}"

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
        if t == "self_checks":  # the program's own checks (Kbe.Check / KBE_Check) decide
            if not self.log.checks:
                return False, "程序没有输出自检结果（Kbe.Check / KBE_Check），无法判断是否符合需求"
            failed = [c for ok, c in self.log.checks if not ok]
            if failed:
                return False, f"自检 {len(failed)}/{len(self.log.checks)} 项未通过：" + "；".join(failed[:10])
            return True, f"自检 {len(self.log.checks)} 项全部通过：" + "；".join(c for _, c in self.log.checks[:10])
        if t == "log_contains":
            return (a.text or "") in self.log.text, f"日志{'包含' if (a.text or '') in self.log.text else '不包含'} {a.text!r}"
        if t == "result_value":
            actual = self.result(a.name)
            if actual is None:
                out = self.macro.get("result")
                have = list(self.log.results) or (list(out) if isinstance(out, dict) else [])
                why = missing_field(out, a.name) if isinstance(out, (dict, list)) else ""
                return False, f"没有输出结果 {a.name}（{why or f'已有：{have}'}）"
            return self.compare(f"{a.name} = {actual}", actual, a)
        if t == "update_ok":
            r = await self.mcp.call_tool("catia_update", {})
            return bool(r.get("ok")), "更新成功" if r.get("ok") else f"更新失败：{r.get('error')}"
        if t in ("object_exists", "object_absent"):
            name, parent = self.resolve(a.name or ""), self.resolve(a.parent or "")
            objs = await self.objects()
            here = [p for n, _, p in objs if n == name]
            found = parent in here if parent else bool(here)
            want = t == "object_exists"
            where = f"在 {parent} 中" if parent else ""
            seen = f"（实际位于 {'、'.join(p or '根节点' for p in here)}）" if parent and here and not found else ""
            return found == want, f"{name} {where}{'存在' if found else '不存在'}{seen}"
        if t == "model_unchanged":  # e.g. a refused input: nothing created, nothing deleted
            if self.before is None:
                raise Unverifiable("没有这次运行之前的模型快照")
            before = {(n, ty) for n, ty, _ in self.before}
            after = {(n, ty) for n, ty, _ in await self.objects()}
            added, removed = sorted(n for n, _ in after - before), sorted(n for n, _ in before - after)
            if not added and not removed:
                return True, f"模型没有变化（{len(after)} 个对象）"
            return False, f"模型有变化：新增 {added[:10]}，删除 {removed[:10]}"
        if t == "object_count":
            objs = await self.objects()
            sel = [
                n
                for n, ty, p in objs
                if (not a.name_prefix or n.startswith(a.name_prefix))
                and (not a.parent or p == a.parent)
                and (not a.type_contains or a.type_contains.lower() in ty.lower())
                and (a.name_prefix or a.type_contains or a.parent)
            ]
            n = len(sel)
            if a.expected is not None:  # "as many as before": the expected count can come from the run's result
                exp = _num(self.resolve(a.expected))
                return exp is not None and n == exp, f"匹配 {n} 个（要求 {exp}）：{sel[:10]}"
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
            return self.compare(f"{p['name']} = {p['value']}", p["value"], a)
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
            args = self.resolve(a.args or {})
            out = await self.mcp.call_tool(a.tool or "", args)
            value = dig(out, a.path)
            if value is None and a.path and missing_field(out, a.path):  # a wrong path, not a wrong model
                raise Unverifiable(f"{a.tool} 的返回中找不到 {a.path}：{missing_field(out, a.path)}")
            shown = f"({', '.join(f'{k}={v!r}' for k, v in args.items())})" if args != (a.args or {}) else ""
            return self.compare(f"{a.tool}{shown}{'.' + a.path if a.path else ''} = {value}", value, a)
        return False, f"未知断言类型 {t}"
