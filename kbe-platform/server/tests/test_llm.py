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
