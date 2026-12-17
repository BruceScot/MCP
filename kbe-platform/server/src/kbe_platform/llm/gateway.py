"""LLM gateway: one place for every model call (OpenAI-compatible HTTP API).

* ``chat``      - plain completion (optionally with OpenAI tools)
* ``structured`` - completion validated against a pydantic model, re-asking with the
  validation error when the model returns invalid JSON (important for mid-size models)
* ``code``      - completion from which a fenced code block is extracted

Every call is reported to an optional ``tracer`` callback (stored as TraceEvent rows).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .. import progress
from ..config import Settings
from ..netutil import client_kwargs
from . import models_file
from .models_file import ModelsFile
from .profiles import ModelProfile, load_profile

log = logging.getLogger("kbe.llm")

Message = dict[str, Any]
T = TypeVar("T", bound=BaseModel)
Tracer = Callable[[dict[str, Any]], Awaitable[None]]


class LLMError(RuntimeError):
    pass


_closing: set[asyncio.Task] = set()


def close_later(closable: Any, delay: float) -> None:
    """Close an HTTP client / gateway after in-flight requests had ``delay`` seconds to finish."""

    async def _run() -> None:
        await asyncio.sleep(delay)
        try:
            await closable.aclose()
        except Exception:  # noqa: BLE001
            pass

    try:
        task = asyncio.get_running_loop().create_task(_run())
    except RuntimeError:  # no loop (shutdown): nothing in flight any more
        return
    _closing.add(task)
    task.add_done_callback(_closing.discard)


_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+-]*)[ \t]*\n(.*?)```", re.S)
_RETRY_DELAYS = (0.5, 1.0, 2.0)
_RETRY_STATUS = {502, 503, 504}  # gateway / upstream hiccups; 429 is not retried (site: quota exhausted)


def extract_json(text: str) -> Any:
    """Parse JSON from a model answer that may wrap it in prose or ``` fences."""
    for m in _FENCE.finditer(text):
        try:
            return json.loads(m.group(2))
        except json.JSONDecodeError:
            continue
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    raise json.JSONDecodeError("no JSON object found", text, 0)


_LOOKS_LIKE_CODE = re.compile(
    r"^\s*(Sub|Function|Dim|Option|Imports|Public|Private|Module|using|import|from|def|class|public|static)\b", re.M
)


def extract_code(text: str, prefer: tuple[str, ...] = ("vba", "vb", "vbscript", "catscript", "basic")) -> str:
    blocks = [(m.group(1).lower(), m.group(2)) for m in _FENCE.finditer(text)]
    for lang, body in blocks:
        if lang in prefer:
            return body.strip("\n")
    if blocks:
        return max(blocks, key=lambda b: len(b[1]))[1].strip("\n")
    text = text.strip()  # no code block: only an answer that is code itself (not "失败" or an explanation)
    return text if _LOOKS_LIKE_CODE.search(text) else ""


async def read_sse(lines: AsyncIterator[str]) -> dict[str, Any]:
    """A streamed chat completion (``data: {...}`` lines) assembled into the non-streamed response shape."""
    content: list[str] = []
    reasoning: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    finish, usage, role = None, None, "assistant"
    async for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        chunk = json.loads(data)
        if chunk.get("error"):
            raise LLMError(f"LLM stream error: {json.dumps(chunk['error'], ensure_ascii=False)[:500]}")
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            role = delta.get("role") or role
            content.append(delta.get("content") or "")
            reasoning.append(delta.get("reasoning_content") or "")
            for tc in delta.get("tool_calls") or []:
                call = calls.setdefault(tc.get("index", 0), {"type": "function", "function": {"name": "", "arguments": ""}})
                call["id"] = tc.get("id") or call.get("id")
                fn = tc.get("function") or {}
                call["function"]["name"] += fn.get("name") or ""
                call["function"]["arguments"] += fn.get("arguments") or ""
            finish = choice.get("finish_reason") or finish
    message: dict[str, Any] = {"role": role, "content": "".join(content)}
    if any(reasoning):
        message["reasoning_content"] = "".join(reasoning)
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"choices": [{"message": message, "finish_reason": finish}], "usage": usage or {}}


class LLMGateway:
    models_file: ModelsFile | None = None  # set on RoutedGateway
    _no_temperature = False  # the model refused a temperature: requests carry none
    _no_stream_options = False  # the server refused stream_options (usage is then unknown unless sent anyway)

    def __init__(self, settings: Settings, profile: ModelProfile, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.profile = profile
        self._transport = transport
        self._client = self._new_client()

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.settings.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
            timeout=self.settings.llm_timeout_s,
            transport=self._transport,
            # New TLS handshakes behind the corporate proxy are the flaky part; keep pooled connections.
            limits=httpx.Limits(keepalive_expiry=120.0),
            **client_kwargs(self.settings.llm_base_url),
        )

    async def _reset_client(self) -> None:
        # httpx reads the system proxy once per client; a rebuilt client picks up runtime changes.
        # Other workers may still be waiting on the old client: close it only after they had time to finish.
        old, self._client = self._client, self._new_client()
        close_later(old, self.settings.llm_timeout_s + 5)

    async def aclose(self) -> None:
        await self._client.aclose()

    def has_role(self, role: str) -> bool:
        """One model does everything (no models.toml)."""
        return role == "reasoning"

    def route(self, purpose: str, role: str | None = None) -> LLMGateway:
        """The gateway that serves this purpose: this one (no models.toml)."""
        return self

    # ------------------------------------------------------------------ raw
    async def _complete(self, body: dict[str, Any], purpose: str) -> dict[str, Any]:
        """Streamed (SSE) so that gateways which cut non-streamed requests after 60 s let long answers through;
        a server that ignores ``stream`` and answers with plain JSON works as well."""
        body = body | {"stream": True}
        if not self._no_stream_options:
            body["stream_options"] = {"include_usage": True}
        # The purpose header lets gateways/proxies (and the fake model) tell calls apart.
        for attempt in range(len(_RETRY_DELAYS) + 1):
            try:
                async with self._client.stream("POST", "/chat/completions", json=body, headers={"X-KBE-Purpose": purpose}) as r:
                    if r.status_code >= 400:
                        status, text = r.status_code, (await r.aread()).decode("utf-8", "replace")
                    elif "text/event-stream" in r.headers.get("content-type", ""):
                        return await read_sse(r.aiter_lines())
                    else:
                        return json.loads(await r.aread())
                if status not in _RETRY_STATUS or attempt == len(_RETRY_DELAYS):
                    break
                # site log: the company gateway answered 504 (its 60 s limit) twice, then the same call went through
                log.warning("LLM HTTP %s for %s; retrying in %s s", status, purpose, _RETRY_DELAYS[attempt])
                await asyncio.sleep(_RETRY_DELAYS[attempt])
            except httpx.TransportError:
                if attempt == len(_RETRY_DELAYS):
                    raise
                await self._reset_client()
                await asyncio.sleep(_RETRY_DELAYS[attempt])
        unsupported = next((k for k in ("temperature", "stream_options") if k in body and k in text.lower()), None)
        if status == 400 and unsupported:
            # Some models only take their fixed temperature (kimi-k3: "Parameter 'temperature'=0.1 is not
            # supported"), some servers reject stream_options: resend without it, and leave it out from now on
            log.warning("model %s refuses the %s parameter; sending none from now on", body.get("model"), unsupported)
            if unsupported == "temperature":
                self._no_temperature = True
            else:
                self._no_stream_options = True
            return await self._complete({k: v for k, v in body.items() if k != unsupported}, purpose)
        raise LLMError(f"LLM HTTP {status}: {text[:500]}")

    async def chat(
        self,
        messages: list[Message],
        *,
        purpose: str,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
        tracer: Tracer | None = None,
        temperature: float | None = None,
        role: str | None = None,
    ) -> Message:
        body: dict[str, Any] = {"model": self.settings.llm_model, "messages": messages}
        if not self._no_temperature:
            body["temperature"] = self.profile.temperature if temperature is None else temperature
        if self.profile.max_output_tokens:  # only when configured: no limit of our own otherwise
            body["max_tokens"] = self.profile.max_output_tokens
        if tools:
            body["tools"] = tools
        if response_format:
            body["response_format"] = response_format
        if extra_body:
            body.update(extra_body)
        t0 = time.monotonic()
        ok, out, usage = True, None, {}
        try:
            with progress.doing(progress.llm(purpose)):
                data = await self._complete(body, purpose.split("#")[0])
            usage = data.get("usage") or {}
            choice = data["choices"][0]
            msg = choice.get("message") or {}
            out = dict(msg) | {"finish_reason": choice.get("finish_reason")}
            return msg
        except Exception as exc:
            ok, out = False, {"error": str(exc) or repr(exc)}
            raise
        finally:
            if tracer:
                await tracer(
                    {
                        "kind": "llm",
                        "name": purpose,
                        "ok": ok,
                        "input": {
                            "model": self.settings.llm_model,
                            "messages": messages,
                            "tools": [t["function"]["name"] for t in tools or []],
                        },
                        "output": out,
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                        "tokens_in": int(usage.get("prompt_tokens") or 0),
                        "tokens_out": int(usage.get("completion_tokens") or 0),
                    }
                )

    # ------------------------------------------------------------ structured
    def format_args(self, name: str, schema: dict[str, Any]) -> tuple[dict | None, dict | None]:
        """(response_format, extra body) asking the server for JSON, as far as the profile says it can."""
        mode = self.profile.structured_output
        if mode == "json_schema":
            return {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}, None
        if mode == "guided_json":
            return None, {"guided_json": schema}
        if mode == "json_object":
            return {"type": "json_object"}, None
        return None, None

    async def structured(
        self, messages: list[Message], model: type[T], *, purpose: str, tracer: Tracer | None = None, role: str | None = None
    ) -> T:
        schema_text = json.dumps(model.model_json_schema(), ensure_ascii=False)
        msgs = list(messages)
        msgs[-1] = {
            **msgs[-1],
            "content": f"{msgs[-1]['content']}\n\n只输出一个符合以下 JSON Schema 的 JSON 对象，不要输出其他文字：\n{schema_text}",
        }
        response_format, extra = self.format_args(model.__name__, model.model_json_schema())
        last_error = ""
        for attempt in range(self.profile.json_retries + 1):
            msg = await self.chat(
                msgs,
                purpose=purpose if attempt == 0 else f"{purpose}#retry{attempt}",
                response_format=response_format,
                extra_body=extra,
                tracer=tracer,
            )
            content = msg.get("content") or ""
            try:
                return model.model_validate(extract_json(content))
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)[:2000]
                msgs = msgs + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"上面的输出不合法：{last_error}\n请修正后只输出合法的 JSON。"},
                ]
        raise LLMError(f"{purpose}: model did not return valid {model.__name__}: {last_error}")

    async def code(
        self,
        messages: list[Message],
        *,
        purpose: str,
        tracer: Tracer | None = None,
        fences: tuple[str, ...] | None = None,
        role: str | None = None,
    ) -> tuple[str, str]:
        """Returns (code, full answer text). ``fences``: preferred code-block languages, e.g. ("csharp", "cs")."""
        msgs = messages
        for attempt in range(2):
            msg = await self.chat(msgs, purpose=purpose if attempt == 0 else f"{purpose}#retry{attempt}", tracer=tracer)
            text = msg.get("content") or ""
            code = extract_code(text, fences) if fences else extract_code(text)
            if code:
                return code, text
            # Reasoning models can spend the whole max_tokens budget thinking and return empty content.
            msgs = list(messages) + [
                {"role": "assistant", "content": text or "(空回复)"},
                {
                    "role": "user",
                    "content": "上一条回复没有包含代码块。请直接输出完整代码，放在一个 ``` 代码块中，不要只写分析或说明。",
                },
            ]
        raise LLMError(f"{purpose}: no code in model answer")


class RoutedGateway(LLMGateway):
    """Same calls as LLMGateway; each call goes to the model of its role (models.toml): by purpose, or ``role=``
    when the caller asks for one (e.g. premium for late repairs; an unconfigured role falls back by purpose)."""

    def __init__(self, mf: ModelsFile, gateways: dict[str, LLMGateway]):
        self.models_file = mf
        self.gateways = gateways
        self.settings, self.profile = gateways["reasoning"].settings, gateways["reasoning"].profile

    def has_role(self, role: str) -> bool:
        return role in self.gateways

    def route(self, purpose: str, role: str | None = None) -> LLMGateway:
        if role not in self.gateways:
            role = self.models_file.role_of(purpose.split("#")[0])
        return self.gateways[role]

    async def aclose(self) -> None:
        for g in self.gateways.values():
            await g.aclose()

    async def chat(self, messages: list[Message], *, purpose: str, role: str | None = None, **kw: Any) -> Message:
        return await self.route(purpose, role).chat(messages, purpose=purpose, **kw)

    async def structured(self, messages: list[Message], model: type[T], *, purpose: str, role: str | None = None, **kw: Any) -> T:
        return await self.route(purpose, role).structured(messages, model, purpose=purpose, **kw)

    async def code(self, messages: list[Message], *, purpose: str, role: str | None = None, **kw: Any) -> tuple[str, str]:
        gw = self.route(purpose, role)
        try:
            return await gw.code(messages, purpose=purpose, **kw)
        except LLMError:
            fallback = self.route(purpose)
            if fallback is gw:
                raise
            # the escalation model gave no code (e.g. spent its whole output on reasoning): the usual model answers
            return await fallback.code(messages, purpose=f"{purpose}#fallback", **kw)


def make_gateway(settings: Settings) -> LLMGateway:
    """models.toml (several models by role) when present, else the single llm_* model."""
    mf = models_file.load(settings)
    if mf is not None:
        models_file.apply(settings, mf, kb=False)  # the file wins over env / kbe-local.toml / System page
        return RoutedGateway(mf, {r: _single(mf.settings_for(settings, r)) for r in mf.models})
    return _single(settings)


def _single(settings: Settings) -> LLMGateway:
    profile = load_profile(settings.llm_profile)
    if settings.llm_max_output_tokens:
        profile.max_output_tokens = settings.llm_max_output_tokens
    if settings.llm_native_tools is not None:
        profile.native_tools = settings.llm_native_tools
    if settings.llm_provider == "fake":
        from .fake import FakeTransport

        return LLMGateway(settings, profile, transport=FakeTransport())
    return LLMGateway(settings, profile)
