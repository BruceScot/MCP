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
        {"id": 1, "description": "读取输入", "apis": [], "helpers": ["KBE_Arg", "KBE_ToNumber"], "behaviour": [1]},
        {
            "id": 2,
            "description": "获取零件和几何集",
            "apis": ["Part.HybridBodies"],
            "helpers": ["KBE_ActivePart", "KBE_GetOrCreateGeoSet"],
            "behaviour": [2],
        },
        {
            "id": 3,
            "description": "循环创建点",
            "apis": ["HybridShapeFactory.AddNewPointCoord", "HybridBody.AppendHybridShape"],
            "helpers": ["KBE_AddPoint"],
            "behaviour": [3],
        },
        {
            "id": 4,
            "description": "更新并输出结果",
            "apis": ["Part.Update"],
            "helpers": ["KBE_Update", "KBE_Result"],
            "behaviour": [4],
        },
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
        {"type": "macro_ok", "criteria": [1]},
        {"type": "object_exists", "name": "KBE_Points", "criteria": [2]},
        {"type": "object_count", "name_prefix": "KBE_P", "type_contains": "Point", "min": 3, "max": 3, "criteria": [3, 5]},
        {"type": "result_value", "name": "PointCount", "expected": "3", "criteria": [3]},
        {"type": "update_ok", "criteria": [4]},
    ],
    "reopen": True,
    "scenarios": [
        {
            "name": "数量为 0 时报错",
            "setup": [{"tool": "catia_new_geometrical_set", "args": {"name": "KBE_Other"}}],
            "inputs": {"Count": "0"},
            "assertions": [
                {"type": "macro_error", "text": "Count", "criteria": [1]},
                {"type": "object_count", "name_prefix": "KBE_P", "type_contains": "Point", "min": 3, "max": 3, "criteria": [5]},
            ],
        }
    ],
}


# Teamcenter (stack teamcenter, language tcjava): copy an Item under a new name.
TC_SPEC = {
    "title": "复制零件",
    "summary": "按 Item ID 找到源零件，新建一个名称为“源名称 + 后缀”的 Item，并输出新 Item ID。",
    "target_document": "any",
    "inputs": [
        {"name": "source", "type": "string", "description": "源 Item ID", "default": "000002"},
        {"name": "suffix", "type": "string", "description": "新名称后缀", "default": " KBE_TEST copy"},
    ],
    "preconditions": ["源 Item 存在"],
    "behaviour": [
        "读取输入 source、suffix",
        "用 Item ID 查询找到源 Item，读取 object_name",
        "在测试文件夹中新建 Item，名称为 object_name + suffix",
        "输出 source_name 和 new_item_id",
    ],
    "outputs": ["新 Item", "结果 source_name、new_item_id"],
    "rules": [],
    "acceptance": ["程序运行无错误", "结果 source_name 等于源 Item 的名称", "存在名称为“源名称 + 后缀”的新 Item"],
    "open_questions": [],
}
TC_PLAN = {
    "approach": "用 Kbe.findItem 查源 Item，Kbe.prop 读名称，Kbe.createItem 新建。",
    "steps": [
        {
            "id": 1,
            "description": "查找源 Item",
            "apis": ["SavedQueryService.executeSavedQueries"],
            "helpers": ["Kbe.findItem"],
            "behaviour": [1, 2],
        },
        {
            "id": 2,
            "description": "新建 Item",
            "apis": ["DataManagementService.createItems"],
            "helpers": ["Kbe.createItem"],
            "behaviour": [3, 4],
        },
    ],
    "risks": [],
}
JAVA = """{IMPORT}import com.teamcenter.soa.client.model.ModelObject;

public class KbeTool {
    public static void run() throws Exception {
        Kbe.step("find source item");
        String source = Kbe.arg("source", "000002");
        ModelObject src = Kbe.findItem(source);
        if (src == null) Kbe.fail("source item not found: " + source);
        String name = Kbe.prop(src, "object_name");
        Kbe.result("source_name", name);

        Kbe.step("create item");
        DataManagement.CreateItemsOutput out = Kbe.createItem("", name + Kbe.arg("suffix", " KBE_TEST copy"), "Item", "");
        Kbe.result("new_item_id", Kbe.prop(out.item, "item_id"));
    }
}
"""
TC_TESTSPEC = {
    "description": "复制 000002（Housing），检查结果与新 Item",
    "setup": [],
    "inputs": {"source": "000002", "suffix": " KBE_TEST copy"},
    "assertions": [
        {"type": "macro_ok", "criteria": [1]},
        {"type": "result_value", "name": "source_name", "expected": "Housing", "criteria": [2]},
        {
            "type": "tool_value",
            "tool": "tc_query",
            "args": {"query": "Item Name", "entries": {"Name": "Housing KBE_TEST copy"}},
            "path": "count",
            "expected": "1",
            "criteria": [3],
        },
    ],
}


FAKE_TOOL = '''"""Generated on the KBE platform: elements of a geometrical set."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from ..core.session import Session, iter_collection, safe_get
from ..registry import tool


@tool("gsd", tier="read")
def catia_count_geoset_elements(s: Session, geoset: Annotated[str, Field(description="Geometrical set name.")]) -> dict:
    """Count and names of the elements in a geometrical set (number of points, lines, ...)."""
    doc, part = s.part_doc()
    hb = s.find(part, geoset)
    names = [str(safe_get(x, "Name", "")) for x in iter_collection(hb.HybridShapes)]
    return {"geoset": geoset, "count": len(names), "names": names}
'''

# a catia-mcp tool requirement (language mcppy)
MCP_SPEC = {
    "title": "统计几何集中的元素",
    "summary": "新增 catia-mcp 只读工具 catia_count_geoset_elements：返回几何集中元素的数量和名称。",
    "target_document": "part",
    "inputs": [{"name": "geoset", "type": "string", "description": "几何集名称", "default": ""}],
    "preconditions": ["当前文档为 CATPart"],
    "behaviour": ["按名称查找几何集", "读取其中的元素名称", "返回 count 和 names"],
    "outputs": ["结果字段 count（元素数量）、names（元素名称）"],
    "rules": ["工具名 catia_count_geoset_elements，只读"],
    "acceptance": ["工具调用成功", "count 等于几何集中的元素数量", "几何集不存在时报错"],
    "open_questions": [],
}
MCP_PLAN = {
    "approach": "用 Session.part_doc() 和 Session.find() 找到几何集，遍历 HybridShapes 取名称。",
    "steps": [
        {"id": 1, "description": "查找几何集", "apis": ["Part.HybridBodies"], "helpers": ["Session.find"], "behaviour": [1]},
        {
            "id": 2,
            "description": "读取元素名称并返回",
            "apis": ["HybridBody.HybridShapes"],
            "helpers": ["iter_collection"],
            "behaviour": [2, 3],
        },
    ],
    "risks": [],
}
MCP_TESTSPEC = {
    "setup": [
        {"tool": "catia_new_part", "args": {}},
        {"tool": "catia_new_geometrical_set", "args": {"name": "KBE_Test"}},
        *({"tool": "catia_gsd_point", "args": {"x": i * 10, "y": 0, "z": 0, "geo_set": "KBE_Test"}} for i in range(3)),
    ],
    "tool": "catia_count_geoset_elements",
    "inputs": {"geoset": "KBE_Test"},
    "assertions": [
        {"type": "macro_ok", "criteria": [1]},
        {"type": "result_value", "name": "count", "expected": "3", "criteria": [2]},
    ],
    "reopen": False,
    "scenarios": [
        {
            "name": "几何集不存在时报错",
            "inputs": {"geoset": "NoSuchSet"},
            "assertions": [{"type": "macro_error", "text": "not found", "criteria": [3]}],
        }
    ],
    "manual_checks": [],
}

CSHARP = """using System;

public static class KbeTool
{
    public static void Run()
    {
        Kbe.Step("读取输入");
        {INT}n = {CAST}Kbe.ToNumber(Kbe.Arg("Count", "5"));
        double spacing = Kbe.ToNumber(Kbe.Arg("Spacing", "10"));
        if (n < 1) Kbe.Fail("Count 必须大于 0");
        string gap = Kbe.Ask("点间距是否合适？", "Spacing=" + spacing);
        if (gap == null) Kbe.Fail("设计师取消了 AI 判断");

        Kbe.Step("获取零件和几何集");
        dynamic part = Kbe.ActivePart();
        dynamic geoSet = Kbe.GetOrCreateGeoSet(part, "KBE_Points");

        Kbe.Step("创建点");
        for (int i = 1; i <= n; i++)
        {
            Kbe.AddPoint(part, geoSet, (i - 1) * spacing, 0, 0, "KBE_P" + i);
        }

        Kbe.Step("更新零件");
        Kbe.Update(part);
        Kbe.Result("PointCount", n);
    }
}
"""
VBNET = """Public Module KbeTool
    Public Sub Run()
        Kbe.Step("读取输入")
        Dim n As Integer = CInt(Kbe.ToNumber(Kbe.Arg("Count", "5")))
        Dim spacing As Double = Kbe.ToNumber(Kbe.Arg("Spacing", "10"))
        If n < 1 Then Kbe.Fail("Count 必须大于 0")

        Kbe.Step("获取零件和几何集")
        Dim part As Object = Kbe.ActivePart()
        Dim geoSet As Object = Kbe.GetOrCreateGeoSet(part, "KBE_Points")

        Kbe.Step("创建点")
        For i As Integer = 1 To n
            Kbe.AddPoint(part, geoSet, (i - 1) * spacing, 0, 0, "KBE_P" & i)
        Next

        Kbe.Step("更新零件")
        Kbe.Update(part)
        Kbe.Result("PointCount", n)
    End Sub
End Module
"""


PYAUTO = """def run():
    Kbe.step("读取输入")
    n = int({TO_NUMBER}(Kbe.arg("Count", "5")))
    spacing = Kbe.to_number(Kbe.arg("Spacing", "10"))
    if n < 1:
        Kbe.fail("Count 必须大于 0")

    Kbe.step("获取零件和几何集")
    part = Kbe.active_part()
    geoset = Kbe.get_or_create_geoset(part, "KBE_Points")

    Kbe.step("创建点")
    for i in range(1, n + 1):
        Kbe.add_point(part, geoset, (i - 1) * spacing, 0, 0, "KBE_P%d" % i)

    Kbe.step("更新零件")
    Kbe.update(part)
    Kbe.result("PointCount", n)
"""


RECIPE = """标题：在几何集中创建坐标点
适用：零件设计 / 创成式外形设计，激活的文档是 CATPart
调用链：
1. Document.Part → Part
2. Part.HybridBodies.Add() → 新几何集（HybridBody），设置 Name
3. Part.HybridShapeFactory.AddNewPointCoord(x, y, z) → HybridShapePointCoord（mm）
4. HybridBody.AppendHybridShape(点) → 点放进几何集
5. Part.Update() → 更新零件
要点：
- 坐标单位 mm；集合 Item 索引从 1 开始
- 创建后必须 AppendHybridShape，最后统一 Update
"""


def _code_answer(user: str, repair: bool) -> str:
    if "```python" in user:
        # first version: Kbe.ToNumber (the C# name), found by the static check
        code = PYAUTO.replace("{TO_NUMBER}", "Kbe.to_number" if repair else "Kbe.ToNumber")
        note = "Python 运行时的函数名是 Kbe.to_number，已改正。\n" if repair else ""
        return note + "```python\n" + code + "```"
    if "```java" in user:
        # first version: a missing import, found only by javac
        imp = "import com.teamcenter.services.strong.core._2006_03.DataManagement;\n" if repair else ""
        note = "缺少 DataManagement 的 import，已补上。\n" if repair else ""
        return note + "```java\n" + JAVA.replace("{IMPORT}", imp) + "```"
    if "```csharp" in user:
        # first version: implicit double -> int (CS0266), found only by the compiler
        code = CSHARP.replace("{INT}", "int ").replace("{CAST}", "(int)" if repair else "")
        note = "double 不能隐式转换为 int，已加显式转换。\n" if repair else ""
        if repair and "优化要求：" in user:  # optimising a published tool: change what was asked
            want = user.split("优化要求：", 1)[1].splitlines()[0]
            code, note = f"// optimised: {want}\n" + code, f"按优化要求修改：{want}\n"
        return note + "```csharp\n" + code + "```"
    if "```vbnet" in user:
        return "```vbnet\n" + VBNET + "```"
    if repair and "评审意见：" in user:  # a rejected review: change what the reviewer asked for
        return "按评审意见修改。\n```vba\n' reviewed\n" + CODE.replace("{SET}", "Set ") + "```"
    if repair:
        return "对象赋值缺少 Set，已修正。\n```vba\n" + CODE.replace("{SET}", "Set ") + "```"
    return "```vba\n" + CODE.replace("{SET}", "") + "```"


# "画一条样条曲线": three points and the spline through them, confirmed once
SPLINE_BATCH = {
    "steps": [
        {"tool": "catia_gsd_point", "args": {"x": 0, "y": 0, "z": 0, "name": "SP_1"}},
        {"tool": "catia_gsd_point", "args": {"x": 50, "y": 20, "z": 0, "name": "SP_2"}},
        {"tool": "catia_gsd_point", "args": {"x": 100, "y": 0, "z": 0, "name": "SP_3"}},
        {"tool": "catia_gsd_spline", "args": {"points": ["SP_1", "SP_2", "SP_3"], "name": "Spline_1"}},
    ]
}


def _assistant(body: dict[str, Any]) -> dict[str, Any]:
    msgs = body.get("messages", [])
    last_text = str(msgs[-1].get("content") or "") if msgs else ""
    move = {"instance": "Part1.1", "translation": [10, 0, 0]}  # "移动": a model change that needs confirmation
    # "爆炸图": no catia-mcp tool does that -> ask the administrators for it
    need = {"title": "生成装配爆炸图", "description": "用户要求生成当前装配的爆炸图，现有工具没有爆炸视图功能。"}
    if "坐标" in last_text:  # a mistaken request: catia_measure returns point coordinates (the platform checks)
        need = {"title": "读取点坐标", "description": "用户要读取点的坐标，没找到测量坐标的工具。"}
    if body.get("tools"):  # native function calling
        tool_names = {t["function"]["name"] for t in body["tools"]}
        if last_text.startswith("【用户已确认执行】"):
            return {"content": "已按计划执行。"}
        if ("爆炸图" in last_text or "坐标" in last_text) and "request_catia_capability" in tool_names:
            call = {"name": "request_catia_capability", "arguments": json.dumps(need, ensure_ascii=False)}
            return {"content": "", "tool_calls": [{"id": "c0", "type": "function", "function": call}]}
        if "样条" in last_text and "catia_batch" in tool_names:
            call = {"name": "catia_batch", "arguments": json.dumps(SPLINE_BATCH)}
            calls = [{"id": "c2", "type": "function", "function": call}]
            return {"content": "先建三个点，再过这三点建样条曲线。", "tool_calls": calls}
        if "移动" in last_text and "catia_move_component" in tool_names:
            call = {"name": "catia_move_component", "arguments": json.dumps(move)}
            return {"content": "把 Part1.1 沿 X 移动 10 mm。", "tool_calls": [{"id": "c1", "type": "function", "function": call}]}
        if msgs and msgs[-1]["role"] == "tool":
            return {"content": f"已查询，结果：{msgs[-1]['content'][:300]}"}
        if "catia_status" in tool_names:
            return {
                "content": "",
                "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "catia_status", "arguments": "{}"}}],
            }
        return {"content": "当前没有连接 CATIA。"}
    # emulated protocol: tools are listed in the system prompt, replies are JSON actions
    system = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
    last = last_text
    if last.startswith("【用户已确认执行】") and "- catia_screenshot：" in system:
        return {"content": '{"action": "call", "tool": "catia_screenshot", "arguments": {}}'}
    if ("爆炸图" in last or "坐标" in last) and "- request_catia_capability：" in system:
        call = {"action": "call", "tool": "request_catia_capability", "arguments": need}
        return {"content": json.dumps(call, ensure_ascii=False)}
    if "样条" in last and "- catia_batch：" in system:
        call = {"action": "call", "tool": "catia_batch", "arguments": SPLINE_BATCH, "reason": "建三个点，再过这三点建样条曲线"}
        return {"content": json.dumps(call, ensure_ascii=False)}
    if "移动" in last and "- catia_move_component：" in system:
        call = {"action": "call", "tool": "catia_move_component", "arguments": move, "reason": "把 Part1.1 沿 X 移动 10 mm"}
        return {"content": json.dumps(call, ensure_ascii=False)}
    if last.startswith("【工具结果】"):
        return {
            "content": "```json\n"
            + json.dumps({"action": "final", "answer": "已查询，结果：" + last[6:300]}, ensure_ascii=False)
            + "\n```"
        }
    if "- catia_status：" in system:
        return {"content": '```json\n{"action": "call", "tool": "catia_status", "arguments": {}}\n```'}
    return {"content": '{"action": "call", "tool": "kb_api", "arguments": {"name": "HybridShapeFactory"}}'}


def _spec_chat(body: dict[str, Any]) -> dict[str, Any]:
    """Spec discussion: look something up in the knowledge base once, then suggest a concrete change."""
    msgs = body.get("messages", [])
    last = msgs[-1] if msgs else {"role": "user", "content": ""}
    answer = "建议在 acceptance 中增加一条：“几何集 KBE_Points 中的点数等于参数 Count”。"
    looked_up = last["role"] == "tool" or str(last.get("content", "")).startswith("【工具结果】")
    if body.get("tools"):  # native function calling
        if looked_up:
            return {"content": answer}
        call = {"name": "kb_search", "arguments": json.dumps({"query": "几何集 命名规范"}, ensure_ascii=False)}
        return {"content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": call}]}
    if looked_up:
        return {"content": json.dumps({"action": "final", "answer": answer}, ensure_ascii=False)}
    return {"content": '{"action": "call", "tool": "kb_search", "arguments": {"query": "几何集 命名规范"}}'}


def _answer(purpose: str, body: dict[str, Any]) -> dict[str, Any]:
    msgs = body.get("messages", [])
    user = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
    system = str(msgs[0].get("content") if msgs else "")
    tc = "teamcenter-mcp" in user or "Teamcenter" in system
    mcp = system.startswith("你是 catia-mcp")  # a catia-mcp tool requirement (prompts/mcppy)
    if purpose == "spec":
        m = re.search(r"## 需求标题\n(.+)", user)
        base = MCP_SPEC if mcp else TC_SPEC if tc else SPEC
        spec = dict(base, title=m.group(1).strip() if m else base["title"])
        return {"content": json.dumps(spec, ensure_ascii=False)}
    if purpose == "spec_revise":
        spec = json.loads(re.search(r"## 当前规格（JSON）\n(.*?)\n## 讨论记录", user, re.S).group(1))
        spec["acceptance"] = spec.get("acceptance", []) + ["几何集 KBE_Points 中的点数等于参数 Count"]
        spec["open_questions"] = []
        return {"content": json.dumps(spec, ensure_ascii=False)}
    if purpose == "spec_chat":
        return _spec_chat(body)
    if purpose == "approach":  # a real choice only when the requirement asks for one (title contains 多方案)
        manual = "手动选型" in user
        choose = "多方案" in user
        revised = "设计师：" in user
        opts = [
            {"key": "A", "title": "用 KBE 函数库建点", "how": "Kbe.AddPoint 循环建点", "tools": ["Kbe.AddPoint"]},
            {"key": "B", "title": "直接调用 HybridShapeFactory", "how": "AddNewPointCoord + AppendHybridShape", "tools": []},
        ]
        answer = {
            "options": opts if choose else opts[:1],
            "recommended": "A",
            "reason": "函数库现成，测试可用 catia_measure 核对",
            "questions": [{"text": "点之间的间距由用户输入还是固定？", "options": ["A"]}] if choose and not revised else [],
            "need_choice": choose or manual,
            "test_how": "新建零件，运行后用 catia_measure 读回点的坐标",
            "verify_tools": ["catia_measure"],
        }
        if manual:
            for o in answer["options"]:
                o["modules"] = ["创成式外形设计"]
        return {"content": json.dumps(answer, ensure_ascii=False)}
    if purpose == "plan":
        plan = MCP_PLAN if mcp else TC_PLAN if tc else PLAN
        return {"content": "```json\n" + json.dumps(plan, ensure_ascii=False) + "\n```"}
    if purpose in ("generate", "repair"):
        if mcp:
            return {"content": "```python\n" + FAKE_TOOL + "```"}
        return {"content": _code_answer(user, purpose == "repair")}
    if purpose == "recipe":  # a call chain when the material creates points, else nothing to keep
        material = user.split("## 素材\n", 1)[-1]
        if not re.search(r"AddNewPointCoord|AddPoint|add_point", material):
            return {"content": "无配方"}
        return {"content": RECIPE}
    if purpose == "manual_ops":
        return {
            "content": "1. **工作台和许可证**：开始 → 机械设计 → 零件设计。\n"
            "2. **操作步骤**：插入 → 线框 → 点，类型选坐标，输入 X / Y / Z。\n"
            "5. **对应的自动化对象**：HybridShapeFactory.AddNewPointCoord（不确定）"
        }
    if purpose == "code_review":  # "复查" in the requirement title: the review finds the generated code incomplete once
        m = re.search(r"## 待复查的代码\n```(\w+)\n(.*?)```", user, re.S)
        if re.search(r'"title": "[^"]*复查', user) and m and "reviewed" not in m.group(2):
            mark = {"csharp": "//", "java": "//", "python": "#"}.get(m.group(1), "'")
            fixed = f"{mark} reviewed: 补上了对 Count 上限的提示\n" + m.group(2)
            return {"content": f"结论：需要修改\n- 问题：没有提示 Count 的上限；依据：规格\n```{m.group(1)}\n{fixed}```"}
        return {"content": "结论：通过"}
    if purpose == "capability_check":  # existing tools cover coordinates (catia_measure returns point xyz)
        need = user.split("## 需求", 1)[-1].split("##", 1)[0]
        covered = "坐标" in need and "catia_measure" in user
        how = "catia_measure target=点名，取结果 point（[x, y, z]）" if covered else ""
        tools = ["catia_measure"] if covered else []
        return {"content": json.dumps({"covered": covered, "tools": tools, "how": how}, ensure_ascii=False)}
    if purpose == "testlog":  # the run log: an ERROR line makes it an error, else all fine
        log = user.split("## 程序日志\n```", 1)[-1].split("```", 1)[0]
        bad = "\nERROR" in "\n" + log
        review = {
            "status": "error" if bad else "ok",
            "summary": "程序在中途报错停止" if bad else "程序正常结束，按输入建出了元素",
            "findings": [{"item": "按输入创建元素", "ok": not bad, "evidence": "END OK" if not bad else "ERROR"}],
            "problems": ["程序报错（日志中的 ERROR 行），请看出错的步骤"] if bad else [],
        }
        return {"content": json.dumps(review, ensure_ascii=False)}
    if purpose == "testspec":
        return {"content": json.dumps(MCP_TESTSPEC if mcp else TC_TESTSPEC if tc else TESTSPEC, ensure_ascii=False)}
    if purpose == "expand":
        return {
            "content": json.dumps(
                {
                    "keywords": ["几何集", "HybridBody", "坐标点", "Point", "AddNewPointCoord", "创建点"],
                    "apis": [
                        "HybridShapeFactory.AddNewPointCoord",
                        "HybridBodies.Add",
                        "HybridBody.AppendHybridShape",
                        "Part.Update",
                    ],
                },
                ensure_ascii=False,
            )
        }
    if purpose == "rerank":
        n = len(re.findall(r"^\[\d+\]", user, re.M))
        return {"content": json.dumps({"relevant": list(range(min(n, 5)))})}
    if purpose in ("assistant", "runtime_agent"):
        return _assistant(body)
    if purpose == "runtime_ask":  # first line: the conclusion the program uses
        return {"content": "12 mm\n依据：" + user.splitlines()[0][:60]}
    if purpose == "vision":
        return {"content": "看到一块矩形底板\n底板上有两个孔"}
    if purpose == "learn_fix":
        return {"content": "原因：两条边界曲线走向不一致。修复：生成点后按 X 升序排序再建样条。"}
    if purpose == "investigate":  # look at the tree once, then blame the code (the usual case)
        looked = msgs[-1]["role"] == "tool" or str(msgs[-1].get("content", "")).startswith("【工具结果】")
        if not looked and "catia_get_tree" in user + system:
            call = {"action": "call", "tool": "catia_get_tree", "arguments": {}}
        else:
            wrong = any("KBE_WrongName" in str(m.get("content")) for m in msgs)  # tests: a guessed name
            reason = "模型中没有 KBE_WrongName，点按规格建在 KBE_Points 中" if wrong else "模型中的实际状态与规格要求不一致"
            verdict = "test" if wrong else "code"
            call = {"action": "call", "tool": "report_verdict", "arguments": {"verdict": verdict, "reason": reason}}
        return {"content": "```json\n" + json.dumps(call, ensure_ascii=False) + "\n```"}
    if purpose == "requirement_draft":
        moved = "catia_move_component" in user
        draft = {
            "title": "按偏移量移动部件" if moved else "批量创建坐标点",
            "description": "前提：打开装配。\n输入：部件名（默认 Part1.1）、X 偏移（默认 10 mm）。\n步骤：沿 X 移动部件。\n"
            "完成标准：部件位置的 X 坐标增加了偏移量。",
            "language": "catscript",
            "notes": "偏移方向按对话推断为 X，请确认。",
        }
        return {"content": json.dumps(draft, ensure_ascii=False)}
    if purpose == "model_knowledge":  # a design model in the simulator: points in a geometrical set
        out = {
            "case": {"title": "坐标点定位基准", "text": "零件由一个几何集中的坐标点构成，点用作定位基准（推断）。"},
            "rules": [{"title": "定位点集中放置", "text": "定位点放在同一个几何集中，按 P1、P2 命名（推断）。"}],
            "recipe": {
                "title": "几何集中建坐标点",
                "text": "标题：几何集中建坐标点\n适用：零件设计\n调用链：\n"
                "1. Part.HybridShapeFactory.AddNewPointCoord(x, y, z) → 点\n"
                "2. HybridBody.AppendHybridShape(点) → 放入几何集\n要点：\n- 最后 Part.Update",
            },
            "questions": ["这些点的位置是由零件尺寸决定的吗？"],
        }
        if '"creation_order"' in user:  # the relations section reached the model
            out["relations"] = ["KBE_Line ← P1、P2（两点连线）"]
            out["order"] = ["建坐标点 P1、P2", "用 P1、P2 建直线 KBE_Line"]
        return {"content": json.dumps(out, ensure_ascii=False)}
    if purpose == "task_chat":  # discussion of a stopped task, and its conclusion
        if "## 讨论" in user:
            return {"content": "- 点的名称统一用 KBE_P1、KBE_P2\n- 坐标按 mm 输出，测试时用 catia_measure 读取点坐标"}
        return {"content": "停下的直接原因是测试断言没有通过。建议把点的名称统一为 KBE_P1，然后重试。"}
    if purpose == "enrich":
        apis = sorted(set(re.findall(r"\b(AddNew\w+|CreateDimension|AppendHybridShape|Update)\b", user)))[:4]
        topic = "创建坐标点" if "Point" in user else "KBE 资料"
        return {
            "content": json.dumps(
                {
                    "summary": f"这段内容说明如何{topic}。",
                    "questions": [f"怎么{topic}？", "用哪个 API？"],
                    "keywords": [topic, "CATIA"],
                    "apis": apis,
                },
                ensure_ascii=False,
            )
        }
    if purpose == "check":  # kbe-local check
        system = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
        if user.startswith("【工具结果】"):
            return {"content": '{"action": "final", "answer": "17+25=42"}'}
        if "## 可用工具" in system:
            return {"content": '{"action": "call", "tool": "add", "arguments": {"a": 17, "b": 25}}'}
        if "JSON Schema" in user:
            return {"content": '{"language": "VBA", "version": 34}'}
        return {"content": "正常"}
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
