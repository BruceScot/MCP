import json

import httpx
import pytest

from kbe_platform.config import Settings
from kbe_platform.llm.gateway import LLMError, LLMGateway, extract_code, extract_json
from kbe_platform.llm.profiles import load_profile
from kbe_platform.workflow.schemas import RequirementSpec


def test_extract_json_and_code():
    assert extract_json('blah ```json\n{"a": 1}\n``` tail') == {"a": 1}
    assert extract_json('Here: {"a": [1, 2]} ok') == {"a": [1, 2]}
    assert extract_code("text\n```vba\nSub KBEMain()\nEnd Sub\n```\nmore") == "Sub KBEMain()\nEnd Sub"
    assert extract_code("```\nx\n```") == "x"
    assert extract_code("失败") == "" and extract_code("没有找到修复办法。") == ""  # an answer without code
    assert extract_code("Sub KBEMain()\nEnd Sub") == "Sub KBEMain()\nEnd Sub"


class Scripted(httpx.AsyncBaseTransport):
    def __init__(self, answers):
        self.answers = list(answers)
        self.bodies = []

    async def handle_async_request(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": self.answers.pop(0)}}]})


async def test_structured_retries_with_validation_error():
    good = json.dumps({"title": "t", "summary": "s"})
    tr = Scripted(["not json at all", '{"title": 1}', good])
    gw = LLMGateway(Settings(), load_profile("medium"), transport=tr)
    spec = await gw.structured([{"role": "user", "content": "x"}], RequirementSpec, purpose="spec")
    assert spec.title == "t"
    assert len(tr.bodies) == 3
    assert "不合法" in tr.bodies[-1]["messages"][-1]["content"]
    assert tr.bodies[0]["response_format"]["type"] == "json_schema"


async def test_structured_gives_up_and_guided_json_profile():
    tr = Scripted(["x"] * 5)
    gw = LLMGateway(Settings(), load_profile("small"), transport=tr)
    with pytest.raises(LLMError):
        await gw.structured([{"role": "user", "content": "x"}], RequirementSpec, purpose="spec")
    assert "guided_json" in tr.bodies[0] and "response_format" not in tr.bodies[0]


async def test_a_model_that_refuses_the_temperature_gets_none():
    """kimi-k3 answers 400 "Parameter 'temperature'=0.1 is not supported": resend without it, and keep leaving it out."""

    class FixedTemperature(httpx.AsyncBaseTransport):
        def __init__(self):
            self.bodies = []

        async def handle_async_request(self, request):
            body = json.loads(request.content)
            self.bodies.append(body)
            if "temperature" in body:
                msg = f"Parameter 'temperature'={body['temperature']} is not supported for kimi-k3 model."
                return httpx.Response(400, json={"error": {"message": msg, "type": "invalid_request_error"}})
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    tr = FixedTemperature()
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    assert (await gw.chat([{"role": "user", "content": "x"}], purpose="repair", temperature=0.1))["content"] == "ok"
    assert (await gw.chat([{"role": "user", "content": "y"}], purpose="repair"))["content"] == "ok"
    assert ["temperature" in b for b in tr.bodies] == [True, False, False]  # learned once, not asked again


async def test_other_bad_requests_still_fail():
    class Bad(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return httpx.Response(400, json={"error": {"message": "context length exceeded"}})

    gw = LLMGateway(Settings(), load_profile("maas"), transport=Bad())
    with pytest.raises(LLMError, match="context length"):
        await gw.chat([{"role": "user", "content": "x"}], purpose="repair")


async def test_gateway_timeouts_are_retried_but_quota_errors_are_not(monkeypatch):
    """Site log: the company gateway answered 504 twice, then the same call went through; 429 quota is final."""
    import kbe_platform.llm.gateway as g

    monkeypatch.setattr(g, "_RETRY_DELAYS", (0, 0, 0))

    class Flaky(httpx.AsyncBaseTransport):
        def __init__(self, statuses):
            self.statuses = list(statuses)
            self.calls = 0

        async def handle_async_request(self, request):
            self.calls += 1
            status = self.statuses.pop(0) if self.statuses else 200
            if status != 200:
                return httpx.Response(status, text="<html>gateway</html>")
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    tr = Flaky([504, 504])
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    assert (await gw.chat([{"role": "user", "content": "x"}], purpose="repair"))["content"] == "ok" and tr.calls == 3
    tr = Flaky([429])
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    with pytest.raises(LLMError, match="429"):
        await gw.chat([{"role": "user", "content": "x"}], purpose="repair")
    assert tr.calls == 1


def _sse(*chunks) -> bytes:
    return "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks).encode() + b"data: [DONE]\n\n"


async def test_calls_are_streamed_and_assembled():
    """Gateways cut non-streamed requests after 60 s: every call asks for a stream and assembles the deltas."""

    class Streaming(httpx.AsyncBaseTransport):
        def __init__(self):
            self.bodies = []

        async def handle_async_request(self, request):
            self.bodies.append(json.loads(request.content))
            body = _sse(
                {"choices": [{"delta": {"role": "assistant", "reasoning_content": "想一想"}}]},
                {"choices": [{"delta": {"content": "第一段，"}}]},
                {"choices": [{"delta": {"content": "第二段"}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5}},
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    tr, events = Streaming(), []

    async def tracer(e):
        events.append(e)

    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    msg = await gw.chat([{"role": "user", "content": "x"}], purpose="spec", tracer=tracer)
    assert msg["content"] == "第一段，第二段" and msg["reasoning_content"] == "想一想"
    assert tr.bodies[0]["stream"] is True and tr.bodies[0]["stream_options"] == {"include_usage": True}
    assert (events[0]["tokens_in"], events[0]["tokens_out"]) == (12, 5)
    assert events[0]["output"]["finish_reason"] == "stop"


async def test_streamed_tool_calls_and_servers_without_stream_options():
    class NoStreamOptions(httpx.AsyncBaseTransport):
        def __init__(self):
            self.bodies = []

        async def handle_async_request(self, request):
            body = json.loads(request.content)
            self.bodies.append(body)
            if "stream_options" in body:
                return httpx.Response(400, json={"error": {"message": "unknown field stream_options"}})
            call = {"index": 0, "id": "c1", "function": {"name": "kb_search", "arguments": '{"query":'}}
            more = {"index": 0, "function": {"arguments": ' "spline"}'}}
            content = _sse({"choices": [{"delta": {"tool_calls": [call]}}]}, {"choices": [{"delta": {"tool_calls": [more]}}]})
            return httpx.Response(200, headers={"content-type": "text/event-stream; charset=utf-8"}, content=content)

    tr = NoStreamOptions()
    gw = LLMGateway(Settings(), load_profile("maas"), transport=tr)
    msg = await gw.chat([{"role": "user", "content": "x"}], purpose="assistant")
    assert msg["tool_calls"][0]["function"] == {"name": "kb_search", "arguments": '{"query": "spline"}'}
    await gw.chat([{"role": "user", "content": "y"}], purpose="assistant")
    assert ["stream_options" in b for b in tr.bodies] == [True, False, False]


async def test_an_error_inside_the_stream_fails_the_call():
    class Broken(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            content = _sse({"error": {"message": "upstream timeout"}})
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)

    gw = LLMGateway(Settings(), load_profile("maas"), transport=Broken())
    with pytest.raises(LLMError, match="upstream timeout"):
        await gw.chat([{"role": "user", "content": "x"}], purpose="spec")


async def test_embedding_calls_survive_a_dropped_connection(monkeypatch):
    """Site log: the first embedding request after start failed with ReadError (connection the service had closed)."""
    import kbe_platform.kb.embed as e

    async def no_wait(_):
        return None

    monkeypatch.setattr(e.asyncio, "sleep", no_wait)

    class Drops(httpx.AsyncBaseTransport):
        calls = 0

        async def handle_async_request(self, request):
            Drops.calls += 1
            if Drops.calls == 1:
                raise httpx.ReadError("connection reset")
            return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(base_url="http://embed", transport=Drops()) as c:
        assert (await e._post_retrying(c, "/embeddings", {"input": []}, 5)).status_code == 200
    assert Drops.calls == 2
