"""Checks of a test design before CATIA is used: what can be found from the tool schemas alone.

Each problem found here would otherwise cost a full test run in CATIA (and often leave test documents behind):
an unknown tool, a missing required argument, a scenario that calls a modelling tool as the program under test,
or an expected value written for a quantity CATIA only estimates.
"""

from __future__ import annotations

import re
from typing import Any

from .schemas import Assertion, TestSpec

# Interference depth comes from the DMU mesh: an estimate (clash values are negative), never a value to predict.
_ESTIMATED = re.compile(r"(^|\.)value_mm$|penetrat|穿透", re.I)
_NUMBER = re.compile(r"^\s*[-+]?\d+(\.\d+)?\s*(mm)?\s*$")


def _args_problems(where: str, tool: str, args: dict[str, Any], schemas: dict[str, dict]) -> list[str]:
    if tool not in schemas:
        return [f"{where}：没有工具 {tool}"]
    schema = schemas[tool] or {}
    props = schema.get("properties") or {}
    out = []
    missing = [k for k in schema.get("required") or [] if k not in args]
    if missing:
        out.append(f"{where}：{tool} 缺少必填参数 {', '.join(missing)}（参数：{', '.join(props)}）")
    unknown = [k for k in args if props and k not in props]
    if unknown and schema.get("additionalProperties") is not True:
        out.append(f"{where}：{tool} 没有参数 {', '.join(unknown)}（参数：{', '.join(props)}）")
    return out


def _estimated_literal(a: Assertion) -> bool:
    field = a.path if a.type == "tool_value" else a.name if a.type in ("result_value", "parameter_value") else None
    return bool(field and a.expected and _ESTIMATED.search(field) and _NUMBER.match(a.expected))


def problems(ts: TestSpec, schemas: dict[str, dict], *, catia: bool, mcp_tool: bool) -> list[str]:
    """schemas: tool name -> inputSchema of the node's tools (empty when no node is connected: tools not checked)."""
    out: list[str] = []
    runs = [("主运行", ts.setup, ts.assertions, None)] + [
        (f"场景“{sc.name}”", sc.setup, sc.assertions, sc.tool) for sc in ts.scenarios
    ]
    for where, setup, assertions, tool in runs:
        if tool and not mcp_tool:
            out.append(
                f"{where}：tool = {tool} 只用于 catia-mcp 工具需求（被测程序不是工具）。"
                "在两次运行之间修改测试模型（如移动零件），请把这些步骤写进该场景的 setup，tool 留空"
            )
        if schemas and catia:
            for i, st in enumerate(setup, 1):
                out += _args_problems(f"{where} setup 第 {i} 步", st.tool, st.args, schemas)
        for a in assertions:
            if a.type == "tool_value" and a.tool and schemas:
                out += _args_problems(f"{where} 的 tool_value 断言", a.tool, a.args or {}, schemas)
            if _estimated_literal(a):
                out.append(
                    f"{where}：断言把 {a.path or a.name} 写死为 {a.expected}。干涉穿透深度是 DMU 网格的估计值"
                    "（干涉为负值），无法预先算准：请与 catia_check_interference（旋转过程用 catia_rotation_sweep）返回的值比较"
                    '（expected = "{result.键}"，rel_tolerance 至少 0.01，注意程序输出与工具返回的正负号是否一致），'
                    "或只用 max / min 检查有无干涉"
                )
    return list(dict.fromkeys(out))
