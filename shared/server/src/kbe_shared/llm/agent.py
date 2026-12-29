"""Pydantic AI on top of the LLM gateway.

Stages can be written as Pydantic AI agents (prompt, output type, output validators in one place) while every
model call still goes through ``LLMGateway.chat``: streamed, retried on gateway hiccups, routed by purpose
(models.toml) and traced. ``GatewayModel`` is that bridge.

Only plain chat completions are used (no function calling, no guided decoding):

* structured output is ``PromptedOutput``: the JSON Schema goes into the prompt and the reply text is parsed;
  answers with prose around the JSON are cut down to the JSON before the framework validates them
* the framework's validation feedback is sent in Chinese, as ``LLMGateway.structured`` did
* function tools are not supported yet (tool use stays in ``llm/tools.py``)

Every structured output of the platform runs here: ``LLMGateway.structured`` is ``structured`` below.
"""

from __future__ import annotations

import json
import os

# No start-up banner and no daily update check (a call to the internet) from the framework.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

from typing import Any, TypeVar  # noqa: E402

from pydantic_ai import Agent, PromptedOutput  # noqa: E402
from pydantic_ai.exceptions import AgentRunError  # noqa: E402
from pydantic_ai.messages import (  # noqa: E402
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters  # noqa: E402
from pydantic_ai.settings import ModelSettings  # noqa: E402

from .gateway import LLMError, LLMGateway, Message, Tracer, extract_json  # noqa: E402

T = TypeVar("T")

OUTPUT_TEMPLATE = "只输出一个符合以下 JSON Schema 的 JSON 对象，不要输出其他文字：\n{schema}"
RETRY_TEMPLATE = "上面的输出不合法：{error}\n请修正后只输出合法的 JSON。"


def prompted(output_type: type) -> PromptedOutput:
    """Structured output by prompt (the platform's only way): the schema is added to the last user message."""
    return PromptedOutput(output_type, template=OUTPUT_TEMPLATE)


class GatewayModel(Model):
    """A Pydantic AI model whose requests are ``gateway.chat`` calls (one per model turn)."""

    # Validation feedback reaches us as it is (sent in Chinese below), and no English notes about the framework's
    # message framing are added to the conversation.
    _renders_retry_feedback = True
    _announces_lookalike_notes = False

    def __init__(self, gateway: LLMGateway, *, purpose: str, tracer: Tracer | None = None, role: str | None = None):
        super().__init__()
        route = getattr(gateway, "route", None)  # RoutedGateway: the model of this purpose's role
        self.gateway = route(purpose, role) if route else gateway
        self.purpose = purpose
        self.tracer = tracer

    @property
    def model_name(self) -> str:
        return self.gateway.settings.llm_model

    @property
    def system(self) -> str:
        return "kbe-gateway"

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        params = model_request_parameters
        if params.function_tools or params.output_tools:
            raise NotImplementedError("GatewayModel: function tools are not supported (use llm/tools.py)")
        prompted_output = params.output_mode == "prompted" and params.output_object is not None
        response_format = extra = None
        tail = ""
        if prompted_output:
            schema = params.output_object.json_schema
            tail = (params.prompted_output_template or OUTPUT_TEMPLATE).format(schema=json.dumps(schema, ensure_ascii=False))
            response_format, extra = self.gateway.format_args(params.output_object.name or "Output", schema)
        turns = sum(isinstance(m, ModelResponse) for m in messages)
        msg = await self.gateway.chat(
            to_openai(messages, tail),
            purpose=self.purpose if turns == 0 else f"{self.purpose}#retry{turns}",
            response_format=response_format,
            extra_body=extra,
            tracer=self.tracer,
        )
        text = msg.get("content") or ""
        if prompted_output:
            try:  # prose or ``` fences around the JSON (mid-size models): hand the framework the JSON only
                text = json.dumps(extract_json(text), ensure_ascii=False)
            except json.JSONDecodeError:
                pass  # the framework's validation error goes back to the model
        return ModelResponse(parts=[TextPart(text)], model_name=self.model_name, finish_reason=None)


def to_openai(messages: list[ModelMessage], tail: str = "") -> list[Message]:
    """Pydantic AI messages as chat-completion messages; ``tail`` (the output instructions) ends the last user
    prompt (not the validation feedback after it)."""
    out: list[Message] = []
    prompt_at: int | None = None
    instructions = next((m.instructions for m in reversed(messages) if isinstance(m, ModelRequest) and m.instructions), None)
    if instructions:
        out.append({"role": "system", "content": instructions})
    for m in messages:
        if isinstance(m, ModelResponse):
            out.append({"role": "assistant", "content": "".join(p.content for p in m.parts if isinstance(p, TextPart))})
            continue
        for p in m.parts:
            if isinstance(p, SystemPromptPart):
                out.append({"role": "system", "content": p.content})
            elif isinstance(p, UserPromptPart):
                content = p.content if isinstance(p.content, str) else "".join(c for c in p.content if isinstance(c, str))
                out.append({"role": "user", "content": content})
                prompt_at = len(out) - 1
            elif isinstance(p, RetryFeedbackPart | RetryPromptPart):
                error = p.content if isinstance(p.content, str) else json.dumps(p.content, ensure_ascii=False, default=str)
                out.append({"role": "user", "content": RETRY_TEMPLATE.format(error=error[:2000])})
    if tail and prompt_at is not None:
        out[prompt_at] = {**out[prompt_at], "content": f"{out[prompt_at]['content']}\n\n{tail}"}
    return out


async def run(
    agent: Agent[Any, T],
    prompt: str,
    *,
    gateway: LLMGateway,
    purpose: str,
    system: str,
    tracer: Tracer | None = None,
    role: str | None = None,
    history: list[ModelMessage] | None = None,
) -> T:
    """One agent run over the gateway; output retries as configured for the model (profile.json_retries).
    The framework's failures (no valid output after the retries) are LLMErrors like the gateway's own."""
    model = GatewayModel(gateway, purpose=purpose, tracer=tracer, role=role)
    try:
        result = await agent.run(
            prompt,
            instructions=system or None,
            message_history=history or None,
            model=model,
            retries=model.gateway.profile.json_retries,
        )
    except AgentRunError as exc:
        raise LLMError(f"{purpose}: {exc}") from exc
    return result.output


_AGENTS: dict[type, Agent[Any, Any]] = {}


def agent_for(output_type: type[T]) -> Agent[Any, T]:
    """One agent per output type (the agents hold no state between runs)."""
    if output_type not in _AGENTS:
        _AGENTS[output_type] = Agent(output_type=prompted(output_type), name=output_type.__name__)
    return _AGENTS[output_type]


def from_openai(messages: list[Message]) -> tuple[str, list[ModelMessage], str]:
    """Chat-completion messages as (system, earlier turns, last user prompt) for an agent run."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system" and m.get("content"))
    turns = [m for m in messages if m["role"] != "system"]
    if not turns or turns[-1]["role"] != "user":
        raise ValueError("structured output needs a user message last")
    history: list[ModelMessage] = []
    for m in turns[:-1]:
        if m["role"] == "assistant":
            history.append(ModelResponse(parts=[TextPart(m.get("content") or "")]))
        else:
            history.append(ModelRequest(parts=[UserPromptPart(m.get("content") or "")]))
    return system, history, turns[-1].get("content") or ""


async def structured(
    gateway: LLMGateway, messages: list[Message], output_type: type[T], *, purpose: str, tracer: Tracer | None = None
) -> T:
    """``LLMGateway.structured`` as an agent run: same messages in, validated ``output_type`` out."""
    system, history, prompt = from_openai(messages)
    agent = agent_for(output_type)
    return await run(agent, prompt, gateway=gateway, purpose=purpose, system=system, tracer=tracer, history=history)
