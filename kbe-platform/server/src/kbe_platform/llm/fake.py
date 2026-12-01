"""Deterministic fake LLM (httpx transport) for development, demos and tests: KBE_LLM_PROVIDER=fake.

It answers each pipeline purpose with a fixed, valid artefact for a "create N points" tool.
The first generated code deliberately contains a missing ``Set`` so the repair loop is exercised.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

SPEC = {
    "title": "批量创建坐标点",
    "summary": "在几何集 KBE_Points 中沿 X 方向等间距创建 N 个点，并输出点数。",
    "target_document": "part",
    "inputs": [
        {"name": "Count", "type": "integer", "description": "点的数量", "default": "5"},
        {"name": "Spacing", "type": "length", "description": "点间距 mm", "default": "10"},
    ],
    "preconditions": ["当前文档为 CATPart"],
    "behaviour": [
        "读取输入参数 Count、Spacing",
        "查找或创建几何集 KBE_Points",
        "沿 X 方向从 0 开始等间距创建 Count 个点，命名 KBE_P1..KBE_Pn",
        "更新零件并输出点数",
    ],
    "outputs": ["几何集 KBE_Points 中的点", "结果 PointCount"],
    "rules": ["点命名为 KBE_P<序号>"],
    "acceptance": ["宏运行无错误", "几何集 KBE_Points 存在", "点的数量等于 Count", "零件更新无错误"],
    "open_questions": [],
}
PLAN = {
    "approach": "使用 KBE 函数库获取零件和几何集，循环调用 KBE_AddPoint 创建点。",
    "steps": [
        {"id": 1, "description": "读取输入", "apis": [], "helpers": ["KBE_Arg", "KBE_ToNumber"]},
        {
            "id": 2,
            "description": "获取零件和几何集",
            "apis": ["Part.HybridBodies"],
            "helpers": ["KBE_ActivePart", "KBE_GetOrCreateGeoSet"],
        },
        {
            "id": 3,
            "description": "循环创建点",
            "apis": ["HybridShapeFactory.AddNewPointCoord", "HybridBody.AppendHybridShape"],
            "helpers": ["KBE_AddPoint"],
        },
        {"id": 4, "description": "更新并输出结果", "apis": ["Part.Update"], "helpers": ["KBE_Update", "KBE_Result"]},
    ],
    "risks": [],
}
CODE = """Sub KBEMain()
    Dim part As Part
    Dim geoSet As HybridBody
    Dim n, spacing, i

    KBE_Step "读取输入"
    n = CInt(KBE_ToNumber(KBE_Arg("Count", "5")))
    spacing = KBE_ToNumber(KBE_Arg("Spacing", "10"))
    If n < 1 Then KBE_Fail "Count 必须大于 0"

    KBE_Step "获取零件和几何集"
    {SET}part = KBE_ActivePart()
    Set geoSet = KBE_GetOrCreateGeoSet(part, "KBE_Points")

    KBE_Step "创建点"
    For i = 1 To n
        KBE_AddPoint part, geoSet, (i - 1) * spacing, 0, 0, "KBE_P" & i
    Next

    KBE_Step "更新零件"
    KBE_Update part
    KBE_Result "PointCount", n
End Sub
"""
TESTSPEC = {
    "description": "新建零件，创建 3 个间距 20mm 的点",
    "setup": [{"tool": "catia_new_part", "args": {}}],
    "inputs": {"Count": "3", "Spacing": "20"},
    "assertions": [
        {"type": "macro_ok"},
        {"type": "object_exists", "name": "KBE_Points"},
        {"type": "object_count", "name_prefix": "KBE_P", "type_contains": "Point", "min": 3, "max": 3},
        {"type": "result_value", "name": "PointCount", "expected": "3"},
        {"type": "update_ok"},
    ],
}


def _answer(purpose: str, body: dict[str, Any]) -> dict[str, Any]:
    msgs = body.get("messages", [])
    if purpose == "spec":
        user = next((m["content"] for m in msgs if m["role"] == "user"), "")
        m = re.search(r"## 需求标题\n(.+)", user)
        spec = dict(SPEC, title=m.group(1).strip() if m else SPEC["title"])
        return {"content": json.dumps(spec, ensure_ascii=False)}
    if purpose == "plan":
        return {"content": "```json\n" + json.dumps(PLAN, ensure_ascii=False) + "\n```"}
    if purpose == "generate":
        return {"content": "```vba\n" + CODE.replace("{SET}", "") + "```"}
    if purpose == "repair":
        return {"content": "对象赋值缺少 Set，已修正。\n```vba\n" + CODE.replace("{SET}", "Set ") + "```"}
    if purpose == "testspec":
        return {"content": json.dumps(TESTSPEC, ensure_ascii=False)}
    if purpose == "assistant":
        tool_names = {t["function"]["name"] for t in body.get("tools", [])}
        if msgs and msgs[-1]["role"] == "tool":
            return {"content": f"已查询，结果：{msgs[-1]['content'][:300]}"}
        if "catia_status" in tool_names:
            return {
                "content": "",
                "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "catia_status", "arguments": "{}"}}],
            }
        return {"content": "当前没有连接 CATIA。"}
    return {"content": "{}"}


class FakeTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        purpose = request.headers.get("X-KBE-Purpose", "")
        self.calls.append((purpose, body))
        msg = {"role": "assistant", **_answer(purpose, body)}
        data = {
            "id": "fake",
            "object": "chat.completion",
            "model": body.get("model"),
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
            "usage": {
                "prompt_tokens": sum(len(m.get("content") or "") for m in body.get("messages", [])) // 2,
                "completion_tokens": len(msg.get("content") or "") // 2,
            },
        }
        return httpx.Response(200, json=data)
