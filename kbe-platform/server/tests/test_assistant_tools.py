"""Assistant tool selection: core + most relevant tools in the prompt, the rest callable and findable."""

from __future__ import annotations

import json

import pytest

from kbe_platform.api.assistant import CORE_TOOLS, FIND_TOOL, SHOWN_TOOLS, _find_tool, _split_tools
from kbe_platform.llm.tools import ToolDef, run_agent
from kbe_platform.nodes.catalog import ToolCatalog

registry = pytest.importorskip("catia_mcp.registry")


def _real_tools() -> list[dict]:
    """The tool list a node with the real catia-mcp reports (descriptions, groups, tiers)."""
    return [
        {"name": s.name, "description": s.description, "_meta": {"catia-mcp/group": s.group, "catia-mcp/tier": s.tier}}
        for s in registry.load_all().values()
    ]


def _defs(tools: list[dict]) -> dict[str, ToolDef]:
    async def handler(args):
        return {"ok": True, "args": args}

    return {t["name"]: ToolDef(t["name"], t["description"], {"type": "object", "properties": {}}, handler) for t in tools}


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("测量点 KBE_P1 的坐标", "catia_measure"),
        ("把组件 Part1.1 沿 X 方向移动 10 mm", "catia_move_component"),
        ("检查装配中零件之间有没有干涉", "catia_check_interference"),
        ("把零件的材料设置为钢", "catia_apply_material"),
        ("两个零件之间的最小距离是多少", "catia_measure_components"),
        ("对于每个随机点，创建与曲面相切的平面", "catia_gsd_plane_tangent"),  # site log 12-17
        ("在曲线上创建螺旋线", "catia_gsd_helix"),
        ("提取实体的一个面", "catia_gsd_extract"),
    ],
)
def test_relevant_tools_are_listed(question, expected):
    tools = _real_tools()
    if expected not in {t["name"] for t in tools}:
        pytest.skip(f"{expected} not in this catia-mcp")
    shown, hidden = _split_tools(ToolCatalog(tools), _defs(tools), question)
    names = [d.name for d in shown]
    assert expected in names, names
    assert names[0] == "catia_status" and len(shown) <= len(CORE_TOOLS) + SHOWN_TOOLS and len(shown) + len(hidden) == len(tools)


async def test_hidden_tools_are_found_and_callable():
    tools = _real_tools()
    catalog = ToolCatalog(tools)
    defs = _defs(tools)
    shown, hidden = _split_tools(catalog, defs, "当前打开了什么文档")
    target = next(d.name for d in hidden if d.name == "catia_measure") if "catia_measure" in {d.name for d in hidden} else None
    assert target, "catia_measure should not be listed for an unrelated question"
    found = await _find_tool(catalog).handler({"query": "点的坐标"})
    assert "catia_measure" in found["tools"]

    calls = iter(
        [
            {"content": '{"action": "call", "tool": "catia_find_tools", "arguments": {"query": "点的坐标"}}'},
            {"content": '{"action": "call", "tool": "catia_measure", "arguments": {"target": "P1"}}'},
            {"content": '{"action": "final", "answer": "done"}'},
        ]
    )
    prompts: list[str] = []

    class Llm:
        class profile:  # noqa: N801
            native_tools = False
            assistant_max_steps = 6

        async def chat(self, msgs, **kw):
            prompts.append(msgs[0]["content"])
            return next(calls)

    result = await run_agent(
        Llm(), [{"role": "system", "content": "s"}], [*shown, _find_tool(catalog)], purpose="assistant", hidden=hidden
    )
    assert result.answer == "done" and [s["tool"] for s in result.steps] == [FIND_TOOL, "catia_measure"]
    assert all(s["ok"] for s in result.steps)
    assert "- catia_measure：" not in prompts[0]  # not listed, still callable


def test_assistant_conversation_becomes_a_requirement_draft(tmp_path):
    from fastapi.testclient import TestClient

    from kbe_platform.config import Settings
    from kbe_platform.main import create_app

    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path / "d", llm_provider="fake")
    with TestClient(create_app(settings, start_engine=False)) as c:
        body = {
            "messages": [
                {"role": "user", "content": "把 Part1.1 沿 X 移动 10"},
                {"role": "assistant", "content": "已移动"},
            ],
            "steps": [{"tool": "catia_move_component", "args": {"name": "Part1.1", "dx": 10}, "ok": True}],
        }
        r = c.post("/api/assistant/to-requirement", json=body)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["title"] == "按偏移量移动部件" and d["language"] == "catscript" and "完成标准" in d["description"]
        calls = c.app.state.svc.llm._transport.calls
        prompt = next(b for p, b in calls if p == "requirement_draft")["messages"][0]["content"]
        assert "catia_move_component" in prompt and "Part1.1 沿 X 移动 10" in prompt
        assert c.post("/api/assistant/to-requirement", json={"messages": []}).status_code == 422


def test_a_refused_model_call_is_a_readable_error(tmp_path, monkeypatch):
    """The model service refuses the server's IP: the page gets the reason and what to do, not a 500."""
    from fastapi.testclient import TestClient

    from kbe_platform.config import Settings
    from kbe_platform.llm.gateway import LLMError
    from kbe_platform.main import create_app

    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path / "d", llm_provider="fake")
    with TestClient(create_app(settings, start_engine=False)) as c:

        async def refused(*a, **kw):
            raise LLMError('LLM HTTP 403: {"error":{"code":"access_denied","message":"您的 IP 不在令牌允许访问的列表中"}}')

        monkeypatch.setattr(c.app.state.svc.llm, "chat", refused)
        r = c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "你好"}]})
        assert r.status_code == 502, r.text
        assert "白名单" in r.json()["detail"] and "access_denied" in r.json()["detail"]


async def test_a_copied_plan_line_and_made_up_batch_steps_are_handled():
    """Site log 12-17: the model copied the page's "【计划调用】" history line instead of answering in JSON, with a
    batch step for a tool that does not exist; batch steps carried a "reason" catia-mcp rejects."""
    from kbe_platform.api.assistant import _batch_tool

    sent = []

    async def run_batch(args):
        sent.append(args)
        return {"ok": True}

    batch = _batch_tool(
        ToolDef("catia_batch", "d", {"type": "object", "properties": {"steps": {"type": "array"}}}, run_batch, confirm=True),
        {
            "catia_batch": ToolDef("catia_batch", "", {}, None),
            "catia_gsd_point": ToolDef(
                "catia_gsd_point",
                "",
                {"type": "object", "properties": {k: {"type": "number"} for k in "xyz"}},
                None,
                confirm=True,
            ),
        },
    )
    made_up = {"steps": [{"tool": "catia_gsd_plane_tangent", "args": {}}]}
    good = {"steps": [{"tool": "catia_gsd_point", "args": {"x": 1, "y": 2, "z": 3, "reason": "输入点"}}]}
    calls = iter(
        [
            {"content": "准备执行 catia_batch，请确认。\n【计划调用】catia_batch 参数：" + json.dumps(made_up)},
            {"content": json.dumps({"action": "call", "tool": "catia_batch", "arguments": good})},
        ]
    )

    class Llm:
        class profile:  # noqa: N801
            native_tools = False
            assistant_max_steps = 6

        async def chat(self, msgs, **kw):
            return next(calls)

    result = await run_agent(Llm(), [{"role": "system", "content": "s"}], [batch], purpose="assistant")
    assert result.steps[0]["tool"] == "catia_batch" and not result.steps[0]["ok"]  # rejected before asking the user
    assert "catia_gsd_plane_tangent" in str(result.steps[0]["result"])
    assert result.pending == {"tool": "catia_batch", "args": good}  # the corrected call waits for the user
    await batch.handler(good)
    assert sent[0]["steps"][0]["args"] == {"x": 1, "y": 2, "z": 3}


async def test_batch_step_arguments_are_checked_before_the_user_is_asked():
    """Assistant log 12-26: a catia_set_visibility step with wrong arguments was confirmed, then failed."""
    from kbe_platform.api.assistant import _batch_tool

    vis = {
        "type": "object",
        "properties": {"elements": {"type": "array"}, "show": {"type": "boolean"}},
        "required": ["elements"],
        "additionalProperties": False,
    }
    batch = _batch_tool(
        ToolDef("catia_batch", "d", {"type": "object", "properties": {"steps": {"type": "array"}}}, None, confirm=True),
        {
            "catia_batch": ToolDef("catia_batch", "", {}, None),
            "catia_set_visibility": ToolDef("catia_set_visibility", "", vis, None, confirm=True),
            "catia_gsd_inspect": ToolDef("catia_gsd_inspect", "", {}, None),
        },
    )
    assert batch.confirm({"steps": [{"tool": "catia_set_visibility", "args": {}}]}) is True
    read_only = {"steps": [{"tool": "catia_gsd_inspect", "args": {"target": "A"}}, {"tool": "catia_gsd_inspect"}]}
    assert batch.confirm(read_only) is False  # assistant log 12-26: inspect steps run without asking
    bad = {"steps": [{"tool": "catia_set_visibility", "args": {"target": "P", "visible": False, "reason": "隐藏"}}]}
    problem = batch.check(bad)
    assert "第 1 步 catia_set_visibility" in problem and "缺少必填参数 elements" in problem and "未知参数 target" in problem
    assert "它的参数：elements（必填）、show" in problem  # assistant log 12-27: corrected in one go, not one key at a time
    del vis["additionalProperties"]  # as catia-mcp publishes it; the batch still rejects unknown keys
    wrong = {"steps": [{"tool": "catia_set_visibility", "args": {"elements": ["P"], "visible": False}}]}
    assert "未知参数 visible" in batch.check(wrong)
    good = {"steps": [{"tool": "catia_set_visibility", "args": {"elements": ["P"], "show": False, "reason": "隐藏"}}]}
    assert batch.check(good) is None


async def test_an_empty_reply_is_asked_again_and_tool_search_is_capped():
    """Site log 12-19: a reasoning model replied nothing (all in reasoning_content), and eight reworded
    catia_find_tools searches used up the tool budget."""
    from kbe_platform.api.assistant import MAX_TOOL_SEARCHES, _find_tool

    class Catalog:
        def search(self, query, k=8):
            return []

    find = _find_tool(Catalog())
    for _ in range(MAX_TOOL_SEARCHES):
        assert "不要再查" not in (await find.handler({"query": "x"}))["message"]
    assert "不要再查" in (await find.handler({"query": "x"}))["message"]

    seen = []
    calls = iter([{"content": "", "reasoning_content": "should call catia_status"}, {"content": "好的，已完成。"}])

    class Llm:
        class profile:  # noqa: N801
            native_tools = False
            assistant_max_steps = 6

        async def chat(self, msgs, **kw):
            seen.append(msgs[-1]["content"])
            return next(calls)

    result = await run_agent(
        Llm(), [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}], [], purpose="assistant"
    )
    assert result.answer == "好的，已完成。" and "回复是空的" in seen[1]

    # empty twice (site log 12-19, after a failed step): the answer says where it stopped, not a blank bubble
    calls = iter([{"content": ""}, {"content": ""}])
    result = await run_agent(
        Llm(), [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}], [], purpose="assistant"
    )
    assert result.answer.startswith("（模型没有给出回复")
    from kbe_platform.llm.tools import _empty_answer

    assert "catia_batch 失败：no iso" in _empty_answer([{"tool": "catia_batch", "ok": False, "result": "no iso"}])


def test_assistant_thinking_is_live_and_the_turn_can_be_stopped(tmp_path, monkeypatch):
    """While a turn runs the page reads the model's reasoning; the stop button ends the turn."""
    import asyncio
    import threading
    import time

    from fastapi.testclient import TestClient

    from kbe_platform import progress
    from kbe_platform.config import Settings
    from kbe_platform.llm.gateway import read_sse
    from kbe_platform.main import create_app

    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path / "d", llm_provider="fake")
    with TestClient(create_app(settings, start_engine=False)) as c:

        async def slow(*a, **kw):
            async def lines():
                yield 'data: {"choices": [{"delta": {"reasoning_content": "先查知识库"}}]}'
                yield "data: [DONE]"

            await read_sse(lines())  # the streamed reasoning goes to the live buffer
            await asyncio.sleep(30)

        monkeypatch.setattr(c.app.state.svc.llm, "chat", slow)
        assert c.get("/api/assistant/live").json() is None
        out: dict = {}
        th = threading.Thread(
            target=lambda: out.update(
                c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "建个点"}]}).json()
            )
        )
        th.start()
        live = None
        for _ in range(100):
            live = c.get("/api/assistant/live").json()
            if live and live["thinking"]:
                break
            time.sleep(0.05)
        assert live and "先查知识库" in live["thinking"]
        assert c.post("/api/assistant/stop").json() == {"stopped": True}
        th.join(10)
        assert out["stopped"] and "先查知识库" in out["thinking"] and "已停止" in out["answer"]
        assert c.post("/api/assistant/stop").json() == {"stopped": False}
        assert progress.live_of("assistant:1") is None


def test_a_dsml_json_wrapper_is_unwrapped():
    """Assistant log 12-26: the model wrote <invoke name="json"> with command and arguments parameters."""
    from kbe_platform.llm.tools import native_markup_call

    text = (
        '<｜DSML｜ calls> <｜DSML｜ invoke name="json"> '
        '<｜DSML｜ parameter name="command" string="true">catia_find_tools</｜DSML｜ parameter> '
        '<｜DSML｜ parameter name="arguments" string="false">{"query": "split"}</｜DSML｜ parameter> '
        "</｜DSML｜ invoke> </｜DSML｜ calls>"
    )
    assert native_markup_call(text) == ("catia_find_tools", {"query": "split"})

    text = (
        '<｜DSML｜ invoke name="json"> <｜DSML｜ parameter name="command" string="true">'
        '{"action": "call", "tool": "catia_get_tree", "arguments": {"depth": 3}}</｜DSML｜ parameter> </｜DSML｜ invoke>'
    )
    assert native_markup_call(text) == ("catia_get_tree", {"depth": 3})


def test_dsml_with_doubled_bars_and_an_action_wrapper_is_read():
    """Assistant log 12-27: <｜｜DSML｜｜ ...> tags, and <invoke name="action">call</parameter> + tool / arguments."""
    from kbe_platform.llm.tools import native_markup_call

    text = (
        '<｜｜DSML｜｜ calls> <｜｜DSML｜｜ invoke name="catia_get_tree"> '
        '<｜｜DSML｜｜ parameter name="max_items" string="false">200</｜｜DSML｜｜ parameter> '
        "</｜｜DSML｜｜ invoke> </｜｜DSML｜｜ calls>"
    )
    assert native_markup_call(text) == ("catia_get_tree", {"max_items": 200})
    text = (
        '<｜｜DSML｜｜ calls> <｜｜DSML｜｜ invoke name="action" string="true">call</｜｜DSML｜｜ parameter> '
        '<｜｜DSML｜｜ parameter name="tool" string="true">catia_find_tools</｜｜DSML｜｜ parameter> '
        '<｜｜DSML｜｜ parameter name="arguments" string="false">{"query": "测量实体体积"}</｜｜DSML｜｜ parameter> '
        "</｜｜DSML｜｜ invoke> </｜｜DSML｜｜ calls>"
    )
    assert native_markup_call(text) == ("catia_find_tools", {"query": "测量实体体积"})


def test_an_empty_capability_request_is_not_filed():
    """Assistant log 12-27: the model filed a request titled "test" instead of using the tools it had."""
    from kbe_platform.api.assistant import _request_tool

    check = _request_tool(None, None, None, None, None).check
    assert "没有提交" in check({"title": "test", "description": "test"})
    assert check({"title": "生成装配爆炸图", "description": "用户要求生成当前装配的爆炸图，现有工具没有爆炸视图功能。"}) is None
