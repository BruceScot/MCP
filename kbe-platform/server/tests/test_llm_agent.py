"""Pydantic AI over the gateway (llm/agent.py) and the live progress of a running stage (progress.py)."""

import json

import httpx
import pytest
from pydantic import BaseModel
from pydantic_ai import Agent

from kbe_platform import progress
from kbe_platform.config import Settings
from kbe_platform.llm import agent as llm_agent
from kbe_platform.llm.gateway import LLMError, LLMGateway
from kbe_platform.llm.profiles import load_profile


class Out(BaseModel):
    a: int


def gateway(answers: list[str], calls: list[dict], seen: list | None = None) -> LLMGateway:
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content))
        if seen is not None:
            seen.append(progress.of(7))
        text = answers[min(len(calls), len(answers)) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {}})

    s = Settings(llm_base_url="http://llm/v1", llm_api_key="k", llm_model="m")
    return LLMGateway(s, load_profile(s.llm_profile), transport=httpx.MockTransport(handler))


async def test_an_agent_answer_is_read_from_prose_and_corrected_in_chinese():
    calls: list[dict] = []
    events: list[str] = []

    async def tracer(ev):
        events.append(ev["name"])

    gw = gateway(['好的：\n```json\n{"a": "x"}\n```', '结果如下 {"a": 3} 以上'], calls)
    out = await llm_agent.run(
        Agent(output_type=llm_agent.prompted(Out)), "问题", gateway=gw, purpose="approach", system="系统", tracer=tracer
    )
    assert out == Out(a=3)
    assert events == ["approach", "approach#retry1"]  # traced and named as before
    msgs = calls[-1]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[0]["content"] == "系统"
    assert msgs[1]["content"].startswith("问题") and "JSON Schema" in msgs[1]["content"]  # schema in the prompt
    assert msgs[3]["content"].startswith("上面的输出不合法")  # the framework's feedback, in Chinese
    assert "pyai" not in json.dumps(calls, ensure_ascii=False)  # no framework framing sent to the model
    assert "tools" not in calls[-1]  # no function calling


async def test_every_structured_output_runs_through_the_framework():
    calls: list[dict] = []
    gw = gateway(['{"a": "x"}', '{"a": 5}'], calls)
    history = [
        {"role": "system", "content": "系统"},
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
    ]
    assert await gw.structured(history, Out, purpose="plan") == Out(a=5)
    msgs = calls[-1]["messages"]
    assert [m["content"][:3] for m in msgs[:4]] == ["系统", "第一问", "第一答", "第二问"]
    assert "JSON Schema" in msgs[3]["content"] and "JSON Schema" not in msgs[1]["content"]  # on the last prompt
    assert msgs[-1]["content"].startswith("上面的输出不合法")


async def test_an_agent_that_never_answers_validly_fails_like_the_gateway():
    calls: list[dict] = []
    with pytest.raises(LLMError):
        await llm_agent.run(
            Agent(output_type=llm_agent.prompted(Out)), "问题", gateway=gateway(["不知道"], calls), purpose="approach", system="s"
        )
    assert len(calls) == load_profile(Settings().llm_profile).json_retries + 1


async def test_a_running_stage_shows_what_it_is_doing():
    calls: list[dict] = []
    seen: list = []
    gw = gateway(["ok"], calls, seen)
    assert progress.of(7) is None
    await gw.chat([{"role": "user", "content": "x"}], purpose="approach")  # not in a stage: nothing shown
    with progress.running(7):
        assert progress.of(7)["text"] == "处理中"
        with progress.doing("查询知识库（RAG）"):
            await gw.chat([{"role": "user", "content": "x"}], purpose="code_review#retry1")
            assert progress.of(7)["text"] == "查询知识库（RAG）"  # the outer step shows again
    assert progress.of(7) is None
    assert seen[0] is None and seen[1]["text"] == "大模型思考中：复查代码（重试）"


def test_non_admins_get_task_data_without_code():
    from kbe_platform.api.serializers import HIDDEN, hide_code

    ctx = {
        "task_chat": [{"role": "assistant", "text": "改成这样：\n```vb\nSub X()\nEnd Sub\n```\n再试一次"}],
        "test_spec": {"setup": [{"catscript": "Sub CATMain()\nEnd Sub", "note": "新建零件"}], "source": "ai"},
        "approach": {"tools": ["Kbe.AddPoint"]},
    }
    out = hide_code(ctx)
    assert out["task_chat"][0]["text"] == f"改成这样：\n{HIDDEN}\n再试一次"
    assert out["test_spec"]["setup"][0] == {"catscript": HIDDEN, "note": "新建零件"}
    assert out["test_spec"]["source"] == "ai" and out["approach"] == ctx["approach"]  # names of functions stay
