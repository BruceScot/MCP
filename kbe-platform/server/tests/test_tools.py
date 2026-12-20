import json

import httpx

from kbe_platform.config import Settings
from kbe_platform.llm.gateway import LLMGateway
from kbe_platform.llm.profiles import load_profile
from kbe_platform.llm.tools import ToolDef, run_agent, validate_args


class Scripted(httpx.AsyncBaseTransport):
    def __init__(self, answers):
        self.answers = list(answers)
        self.bodies = []

    async def handle_async_request(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        a = self.answers.pop(0)
        msg = {"role": "assistant", **(a if isinstance(a, dict) else {"content": a})}
        return httpx.Response(200, json={"choices": [{"message": msg}]})


SCHEMA = {"type": "object", "properties": {"name": {"type": "string"}, "n": {"type": "integer"}}, "required": ["name"]}


def tool(calls):
    async def handler(args):
        calls.append(args)
        return {"members": ["Part.Update"]}

    return ToolDef("kb_api", "查询 API", SCHEMA, handler)


def test_validate_args():
    assert validate_args(SCHEMA, {"name": "x", "n": 1}) == []
    assert "缺少必填参数 name" in validate_args(SCHEMA, {})
    assert validate_args(SCHEMA, {"name": 3})
    assert validate_args(SCHEMA, {"name": "x", "n": True})  # bool is not an integer here
    assert validate_args(SCHEMA, "x")


async def test_emulated_tool_calling_loop():
    calls = []
    tr = Scripted(
        [
            '```json\n{"action": "call", "tool": "kb_api", "arguments": {}}\n```',  # missing required arg
            '{"action": "call", "tool": "kb_api", "arguments": {"name": "Part"}}',
            '```json\n{"action": "final", "answer": "Part 有 Update 方法"}\n```',
        ]
    )
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    r = await run_agent(
        gw,
        [{"role": "system", "content": "你是助手"}, {"role": "user", "content": "Part 怎么更新"}],
        [tool(calls)],
        purpose="assistant",
    )
    assert r.answer == "Part 有 Update 方法"
    assert calls == [{"name": "Part"}]
    assert [s["ok"] for s in r.steps] == [False, True]
    assert "tools" not in tr.bodies[0]  # plain chat completions only
    assert "## 可用工具" in tr.bodies[0]["messages"][0]["content"] and "kb_api" in tr.bodies[0]["messages"][0]["content"]
    assert tr.bodies[2]["messages"][-1]["content"].startswith("【工具结果】kb_api（成功）")


async def test_emulated_reads_native_call_markup():
    """DeepSeek sometimes answers the JSON protocol with its own call markup: it is run, not shown as the answer."""
    calls = []
    dsml = (
        '<｜DSML｜ calls>\n<｜DSML｜ invoke name="kb_api">\n'
        '<｜DSML｜ parameter name="name" string="true">Mechanism</｜DSML｜ parameter>\n'
        '<｜DSML｜ parameter name="n" string="false">2</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>'
    )
    ds = (
        '<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>kb_api\n```json\n{"name": "Part"}\n```'
        + "<｜tool▁call▁end｜>"
    )
    # site log 12-17: the JSON protocol itself wrapped in the markup (invoke "call" with "tool" and "arguments")
    wrapped = (
        '<｜DSML｜ calls>\n<｜DSML｜ invoke name="call">\n'
        '<｜DSML｜ parameter name="tool" string="true">kb_api</｜DSML｜ parameter>\n'
        '<｜DSML｜ parameter name="arguments" string="false">{"name": "Body"}</｜DSML｜ parameter>\n'
        "</｜DSML｜ invoke>\n</｜DSML｜ calls>"
    )
    final = (
        '<｜DSML｜ calls>\n<｜DSML｜ invoke name="final">\n'
        '<｜DSML｜ parameter name="answer" string="true">Mechanism 有 AddJoint</｜DSML｜ parameter>\n'
        "</｜DSML｜ invoke>\n</｜DSML｜ calls>"
    )
    tr = Scripted([dsml, ds, wrapped, final])
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    r = await run_agent(gw, [{"role": "user", "content": "旋转副怎么建"}], [tool(calls)], purpose="assistant")
    assert calls == [{"name": "Mechanism", "n": 2}, {"name": "Part"}, {"name": "Body"}]
    assert r.answer == "Mechanism 有 AddJoint"


async def test_emulated_plain_text_is_final_and_max_steps():
    gw = LLMGateway(Settings(), load_profile("maas"), transport=Scripted(["直接回答，不需要工具"]))
    r = await run_agent(gw, [{"role": "user", "content": "hi"}], [tool([])], purpose="assistant")
    assert r.answer == "直接回答，不需要工具" and not r.steps
    quoting = '建议把规则改成：\n```json\n{"rules": ["轴线和平面都由用户选择"]}\n```\n确认后点“生成结论”。'
    gw = LLMGateway(Settings(), load_profile("maas"), transport=Scripted([quoting]))
    r = await run_agent(gw, [{"role": "user", "content": "hi"}], [tool([])], purpose="assistant")
    assert r.answer == quoting  # an answer that quotes JSON is not a format error (it used to be re-asked and cut)
    loop = Scripted(['{"action": "call", "tool": "nope", "arguments": {}}'] * 3 + ["根据已查到的内容：Mechanism 有 AddJoint"])
    r = await run_agent(
        LLMGateway(Settings(), load_profile("maas"), transport=loop),
        [{"role": "user", "content": "x"}],
        [tool([])],
        purpose="assistant",
        max_steps=3,
    )
    assert r.stopped and all(not s["ok"] for s in r.steps)
    # at the limit the model answers once more without tools: the reply is kept, not replaced by a notice
    assert "Mechanism 有 AddJoint" in r.answer and "3 次工具调用" in r.answer


async def test_native_tool_calling():
    calls = []
    tr = Scripted(
        [
            {
                "content": "",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "kb_api", "arguments": '{"name": "Part"}'}}],
            },
            "好的",
        ]
    )
    gw = LLMGateway(Settings(), load_profile("medium"), transport=tr)
    r = await run_agent(gw, [{"role": "user", "content": "x"}], [tool(calls)], purpose="assistant")
    assert r.answer == "好的" and calls == [{"name": "Part"}]
    assert tr.bodies[0]["tools"][0]["function"]["name"] == "kb_api"
    assert tr.bodies[1]["messages"][-1]["role"] == "tool"


def confirm_tool(calls):
    async def handler(args):
        calls.append(args)
        return {"ok": True}

    schema = {"type": "object", "properties": {"d": {"type": "number"}}, "required": ["d"]}
    return ToolDef("move", "移动", schema, handler, confirm=True)


async def test_confirm_tool_is_returned_as_pending_not_run():
    calls = []
    tr = Scripted(
        [
            '{"action": "call", "tool": "move", "arguments": {}}',  # invalid: fed back, nothing pending
            '{"action": "call", "tool": "move", "arguments": {"d": 5}, "reason": "沿 X 移动 5 mm"}',
        ]
    )
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    r = await run_agent(gw, [{"role": "user", "content": "移动"}], [confirm_tool(calls)], purpose="assistant")
    assert r.pending == {"tool": "move", "args": {"d": 5}} and r.answer == "沿 X 移动 5 mm"
    assert calls == [] and [s["ok"] for s in r.steps] == [False]

    native = Scripted(
        [
            {
                "content": "移动 5 mm",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "move", "arguments": '{"d": 5}'}}],
            }
        ]
    )
    r = await run_agent(
        LLMGateway(Settings(), load_profile("medium"), transport=native),
        [{"role": "user", "content": "移动"}],
        [confirm_tool(calls)],
        purpose="assistant",
    )
    assert r.pending == {"tool": "move", "args": {"d": 5}} and r.answer == "移动 5 mm" and calls == []


async def test_a_reply_that_only_announces_the_next_step_is_reminded_once():
    calls = []
    announce = "当前没有直接移动单个实体的工具。我先查看圆柱草图的内容。\n<analysis>1. 调用 catia_sketch_info</analysis>"
    tr = Scripted(
        [
            announce,
            '{"action": "call", "tool": "kb_api", "arguments": {"name": "Sketch"}}',
            "<think>结果已经有了</think>草图在 XY 平面上。接下来我会移动它。",  # announced again: not reminded twice
        ]
    )
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    r = await run_agent(gw, [{"role": "user", "content": "圆柱沿 X 移动 10mm"}], [tool(calls)], purpose="assistant")
    assert calls == [{"name": "Sketch"}]
    assert "没有调用工具" in tr.bodies[1]["messages"][-1]["content"]
    assert r.answer == "草图在 XY 平面上。接下来我会移动它。"  # reasoning blocks are not shown
    # asking the user is a proper answer
    gw = LLMGateway(Settings(), load_profile("maas"), transport=Scripted(["我先确认一下：要移动多少毫米？"]))
    r = await run_agent(gw, [{"role": "user", "content": "移动圆柱"}], [tool([])], purpose="assistant")
    assert r.answer == "我先确认一下：要移动多少毫米？"
    # native function calling: the same reminder
    tr = Scripted(
        [
            "我先查一下 Part 的方法。",
            {
                "content": "",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "kb_api", "arguments": '{"name": "Part"}'}}],
            },
            "Part 有 Update 方法",
        ]
    )
    calls = []
    r = await run_agent(
        LLMGateway(Settings(), load_profile("medium"), transport=tr),
        [{"role": "user", "content": "x"}],
        [tool(calls)],
        purpose="assistant",
    )
    assert calls == [{"name": "Part"}] and r.answer == "Part 有 Update 方法"


def test_arguments_wrapped_twice_are_unwrapped():
    """Assistant log 12-20: {"arguments": {"names": [...]}} reached catia_delete as a call without 'names'."""
    from kbe_platform.llm.tools import unwrap_args

    schema = {"type": "object", "properties": {"names": {"type": "array"}}, "required": ["names"]}
    tools = {"catia_delete": ToolDef("catia_delete", "删除", schema, lambda a: a)}
    got = unwrap_args(tools, "catia_delete", {"arguments": {"names": ["A"]}, "reason": "r"})
    assert got == {"names": ["A"], "reason": "r"}
    assert unwrap_args(tools, "catia_delete", {"names": ["A"]}) == {"names": ["A"]}
    assert unwrap_args(tools, "catia_delete", {"names": '["A", "B"]'}) == {"names": ["A", "B"]}  # JSON as a string
    # a tool that really has a parameter called 'input' keeps it
    tools["t"] = ToolDef("t", "t", {"type": "object", "properties": {"input": {"type": "object"}}}, lambda a: a)
    assert unwrap_args(tools, "t", {"input": {"x": 1}}) == {"input": {"x": 1}}


def test_dsml_call_with_an_attribute_and_json_body_is_a_call():
    """Assistant log 12-20: this markup was shown to the user as the answer instead of being run."""
    from kbe_platform.llm.tools import native_markup_call

    head = '<｜DSML｜ calls> <｜DSML｜ invoke name="catia_sketch_info" string="true">'
    text = head + '{"sketch": "S", "limit": 60}</｜DSML｜ parameter> </｜DSML｜ invoke> </｜DSML｜ calls>'
    assert native_markup_call(text) == ("catia_sketch_info", {"sketch": "S", "limit": 60})
    text = (
        '<｜DSML｜ calls> <｜DSML｜ invoke name="catia_get_selection" string="true">true</｜DSML｜ parameter> </｜DSML｜ invoke>'
    )
    assert native_markup_call(text) == ("catia_get_selection", {})
