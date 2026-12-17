"""Assistant tool selection: core + most relevant tools in the prompt, the rest callable and findable."""

from __future__ import annotations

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
