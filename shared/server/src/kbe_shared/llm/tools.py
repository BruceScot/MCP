"""Tool calling (function calling) on top of the LLM gateway.

* native   - the model server supports OpenAI ``tools`` (profile.native_tools = true)
* emulated - plain chat completions (company MaaS, local API): the tool list and a strict JSON reply
             protocol are put into the prompt; the platform parses the reply, validates the arguments
             against the tool's JSON schema, runs the tool and feeds the result back.

Both strategies share ``ToolDef`` and return the same ``AgentResult``, so callers (the assistant,
future agentic stages) do not care which one the model supports. Tools typically come from MCP
servers (catia-mcp through the bridge, company MCP services) or are local Python functions.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .. import progress
from .gateway import LLMGateway, Message, Tracer, extract_json

Handler = Callable[[dict[str, Any]], Awaitable[Any]]

EMULATED_PROTOCOL = """\
## 工具使用规则
你可以调用下面列出的工具。每次回复**只能**是以下两种 JSON 之一，放在 ```json 代码块中，不要输出其他文字：
1. 调用一个工具：{{"action": "call", "tool": "工具名", "arguments": {{参数}}}}
2. 给出最终回答：{{"action": "final", "answer": "给用户的回答"}}
每次只调用一个工具；工具结果会以“【工具结果】”消息返回给你，然后你再决定下一步。不要编造工具结果。

## 可用工具
{tools}
"""


# Reasoning some models write into the answer itself: kept in the trace, not shown to the user.
_REASONING = re.compile(r"<(analysis|think|thinking|reasoning)>.*?(</\1>|$)", re.S | re.I)
# A reply that only announces the next step ("我先查看草图……") instead of calling the tool.
_ANNOUNCE = re.compile(r"我先|我来|让我|接下来|下一步|然后我|我将|我会|先(查看|查询|查找|读取|调用|确认|检查|获取|看一下|列出)")
_ASKS_USER = re.compile(r"[?？]|吗[。.！!]?$|请(告诉|提供|确认|选择)|是否需要")
NUDGE = (
    "你上一条回复只说了接下来要做什么，没有调用工具，用户还在等结果。需要操作就直接调用工具（{how}）；"
    "只有需要用户补充信息、或者已经全部完成时，才给出最终回答。"
)


def clean_answer(text: str) -> str:
    return _REASONING.sub("", text or "").strip()


# Some models (DeepSeek) answer a tool list with their own native call markup in the text instead of the JSON
# protocol, e.g. <｜DSML｜invoke name="kb_search"><｜DSML｜parameter name="query" string="true">…</｜DSML｜parameter>
# or <｜tool▁call▁begin｜>function<｜tool▁sep｜>kb_search ```json {...}``` <｜tool▁call▁end｜>; read the first call.
_BAR = r"[|｜]+"  # assistant log 12-27: doubled bars, <｜｜DSML｜｜ invoke ...>
# assistant log 12-20: '<｜DSML｜ invoke name="catia_sketch_info" string="true">{"sketch": ...}</｜DSML｜ parameter>' (an
# attribute after the name, the arguments as JSON in the body, no parameter tags) was shown to the user as the answer
_DSML_INVOKE = re.compile(
    rf"<{_BAR}DSML{_BAR}\s*invoke\s+name=\"([^\"]+)\"[^>]*>(.*?)(?:</{_BAR}DSML{_BAR}\s*invoke\s*>|$)", re.S
)
_DSML_TAG = re.compile(rf"</?{_BAR}DSML{_BAR}[^>]*>")
_DSML_PARAM = re.compile(
    rf"<{_BAR}DSML{_BAR}\s*parameter\s+name=\"([^\"]+)\"([^>]*)>(.*?)</{_BAR}DSML{_BAR}\s*parameter\s*>", re.S
)
_DS_CALL = re.compile(
    r"<[|｜]tool▁call▁begin[|｜]>\s*(?:function)?\s*<[|｜]tool▁sep[|｜]>\s*([\w.\-]+)\s*(.*?)(?:<[|｜]tool▁call▁end[|｜]>|$)",
    re.S,
)


# The design assistant page writes an earlier turn's proposed call into the history as
# "【计划调用】<tool> 参数：{...}"; a model may copy that line instead of answering in JSON (site log 12-17).
_PLAN_LINE = re.compile(r"【计划调用】\s*([A-Za-z_][\w.\-]*)\s*参数[:：]\s*(\{.*)", re.S)


def plan_line_call(text: str) -> tuple[str, dict[str, Any]] | None:
    m = _PLAN_LINE.search(text or "")
    if not m:
        return None
    try:
        args = extract_json(m.group(2))
    except json.JSONDecodeError:
        return None
    return (m.group(1), args) if isinstance(args, dict) else None


def native_markup_call(text: str) -> tuple[str, dict[str, Any]] | None:
    """The first tool call written in a model's native markup, or None."""
    m = _DSML_INVOKE.search(text or "")
    if m:
        args: dict[str, Any] = {}
        for name, attrs, value in _DSML_PARAM.findall(m.group(2)):
            value = value.strip()
            if 'string="false"' in attrs:
                try:
                    value = json.loads(value)
                except json.JSONDecodeError:
                    pass
            args[name] = value
        if not args:
            body = _DSML_TAG.sub("", m.group(2)).strip()
            try:
                found = extract_json(body) if "{" in body else {}
            except json.JSONDecodeError:
                found = {}
            args = found if isinstance(found, dict) else {}
        name = m.group(1)
        # assistant log 12-26: <invoke name="json"> with parameters command=<tool> and arguments={...}
        inner = args.get("command") or args.get("tool") or args.get("name") or args.get("message")
        # assistant log 12-27: <invoke name="action">call</parameter> with parameters tool and arguments
        if name in ("json", "call", "tool", "action") and isinstance(inner, str) and inner.lstrip().startswith("{"):
            # ... or the whole simulated-protocol call as one parameter: {"action": "call", "tool": ..., "arguments": ...}
            try:
                call = extract_json(inner)
            except json.JSONDecodeError:
                call = {}
            if isinstance(call, dict) and isinstance(call.get("tool"), str):
                inner, args = call["tool"], {"arguments": call.get("arguments") or {}}
        if name in ("json", "call", "tool", "action") and isinstance(inner, str):
            inner_args = args.get("arguments") or args.get("args") or {}
            if isinstance(inner_args, str):
                try:
                    inner_args = json.loads(inner_args)
                except json.JSONDecodeError:
                    inner_args = {}
            return inner, inner_args if isinstance(inner_args, dict) else {}
        return name, args
    m = _DS_CALL.search(text or "")
    if m:
        try:
            args = extract_json(m.group(2))
        except json.JSONDecodeError:
            args = {}
        return m.group(1), args if isinstance(args, dict) else {}
    return None


def announces_action(text: str) -> bool:
    """The model said what it will do next but did not do it (and is not asking the user anything)."""
    tail = clean_answer(text)[-160:]
    if "【操作】" in tail:  # the task discussion's request for a platform operation (task_chat.take_action)
        return False
    return bool(tail) and bool(_ANNOUNCE.search(tail)) and not _ASKS_USER.search(tail)


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    # changes the model: stop and ask the user before running it; a function decides from the arguments
    # (catia_batch of read-only steps runs at once, assistant log 12-26)
    confirm: bool | Callable[[dict[str, Any]], bool] = False
    final: bool = False  # ends the loop once run (unless its result says "final": False); "message" is the answer
    check: Callable[[dict[str, Any]], str | None] | None = None  # extra argument check: a problem, or None

    def openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description[:1000], "parameters": self.parameters},
        }

    def prompt_line(self, max_schema_chars: int = 600) -> str:
        props = self.parameters.get("properties", {}) or {}
        required = set(self.parameters.get("required", []) or [])
        args = []
        for name, p in props.items():
            t = p.get("type") or ("/".join(x.get("type", "?") for x in p.get("anyOf", []) if isinstance(x, dict)) or "any")
            desc = (p.get("description") or "").replace("\n", " ")[:80]
            args.append(f"{name}: {t}{'（必填）' if name in required else ''}{'，' + desc if desc else ''}")
        first = (self.description or "").strip().splitlines()[0] if self.description else ""
        line = f"- {self.name}：{first}"
        if args:
            sig = "；".join(args)
            line += f"\n  参数：{sig[:max_schema_chars]}"
        return line


@dataclass
class AgentResult:
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    stopped: bool = False  # hit max_steps
    pending: dict[str, Any] | None = None  # {"tool", "args"}: a confirm-tool call waiting for the user
    final: dict[str, Any] | None = None  # result of a ``final`` tool that ended the loop


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate_args(schema: dict[str, Any], args: Any) -> list[str]:
    """Small JSON-schema check (top level): object, required keys, primitive types, enums, unknown keys."""
    if not isinstance(args, dict):
        return ["arguments 必须是 JSON 对象"]
    errors = []
    props = schema.get("properties", {}) or {}
    for r in schema.get("required", []) or []:
        if r not in args:
            errors.append(f"缺少必填参数 {r}")
    for k, v in args.items():
        p = props.get(k)
        if p is None:
            if props and schema.get("additionalProperties") is False:
                errors.append(f"未知参数 {k}")
            continue
        types = (
            [p["type"]] if isinstance(p.get("type"), str) else [x.get("type") for x in p.get("anyOf", []) if isinstance(x, dict)]
        )
        types = [t for t in types if t]
        if v is None and "null" in types:
            continue
        py = tuple(x for t in types if t in _TYPES for x in (_TYPES[t] if isinstance(_TYPES[t], tuple) else (_TYPES[t],)))
        if py and (not isinstance(v, py) or (isinstance(v, bool) and bool not in py)):
            errors.append(f"参数 {k} 类型应为 {'/'.join(types)}")
        if "enum" in p and v not in p["enum"]:
            errors.append(f"参数 {k} 取值应为 {p['enum']}")
    return errors


def param_names(schema: dict[str, Any]) -> str:
    """The parameters of a tool, for its "wrong arguments" message: the model corrects them in one go (assistant log
    12-27: catia_set_visibility took three tries, target -> visible -> show)."""
    required = schema.get("required", []) or []
    return "、".join(f"{k}（必填）" if k in required else k for k in schema.get("properties", {}) or {})


def _result_text(result: Any, limit: int = 8000) -> str:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "...(已截断)"


_WRAPPERS = ("arguments", "args", "parameters", "input")


def unwrap_args(tools: dict[str, ToolDef], name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Assistant log 12-20: the model sent {"arguments": {...}} inside the arguments; the tool then saw no
    parameters (catia_delete: 'names' missing; catia_get_tree silently ran on the wrong document)."""
    tool = tools.get(name)
    props = (tool.parameters.get("properties") or {}) if tool else {}
    inner = [k for k in args if k in _WRAPPERS and k not in props and isinstance(args[k], dict)]
    if len(inner) == 1 and all(k in inner or k == "reason" for k in args):
        args = {**args[inner[0]], **({"reason": args["reason"]} if "reason" in args else {})}
    # same log: solids='["Body.3"]', margin='0' (JSON written as a string) for an array / a number parameter
    out = dict(args)
    for k, v in args.items():
        want = (props.get(k) or {}).get("type")
        if isinstance(v, str) and want in ("array", "object", "number", "integer", "boolean"):
            try:
                parsed = json.loads(v)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, _TYPES[want]) and not (want != "boolean" and isinstance(parsed, bool)):
                out[k] = parsed
    return out


def _check_call(tools: dict[str, ToolDef], name: str, args: dict[str, Any]) -> str | None:
    tool = tools.get(name)
    if tool is None:
        return f"没有工具 {name}，可用工具：{', '.join(tools)}"
    problems = validate_args(tool.parameters, args)
    if problems:
        return f"参数不合法：{'；'.join(problems)}。{name} 的参数：{param_names(tool.parameters)}"
    return tool.check(args) if tool.check else None


def _final(tools: dict[str, ToolDef], name: str, ok: bool, result: Any, steps: list[dict[str, Any]]) -> AgentResult | None:
    if not (ok and name in tools and tools[name].final and isinstance(result, dict)) or result.get("final") is False:
        return None
    return AgentResult(str(result.get("message", "")), steps, final=result)


def _needs_confirm(tools: dict[str, ToolDef], name: str, args: dict[str, Any]) -> bool:
    if name not in tools:
        return False
    confirm = tools[name].confirm
    if callable(confirm):
        confirm = confirm(args)
    return bool(confirm) and _check_call(tools, name, args) is None


async def _run_tool(tools: dict[str, ToolDef], name: str, args: dict[str, Any]) -> tuple[bool, Any]:
    problem = _check_call(tools, name, args)
    if problem:
        return False, {"error": problem}
    tool = tools[name]
    try:
        return True, await tool.handler(args)
    except Exception as exc:  # noqa: BLE001 - the model needs to see the error
        return False, {"error": str(exc)}


def _empty_answer(steps: list[dict[str, Any]]) -> str:
    last = steps[-1] if steps else None
    if not last:
        return "（模型没有给出回复，请换个说法再试一次。）"
    state = "成功" if last.get("ok") else "失败"
    result = str(last.get("result") or "")[:600]
    return f"（模型没有给出回复。最后一步 {last['tool']} {state}：{result}）\n可以补充说明后再试一次。"


async def run_agent(
    llm: LLMGateway,
    messages: list[Message],
    tools: list[ToolDef],
    *,
    purpose: str,
    tracer: Tracer | None = None,
    max_steps: int | None = None,
    native: bool | None = None,
    hidden: list[ToolDef] | None = None,
) -> AgentResult:
    """Loop: model -> tool call -> result -> model ... until a final answer or max_steps.

    A valid call of a ``confirm`` tool is not run: the loop stops and returns it as ``pending``
    (with whatever text the model wrote alongside), so the caller can ask the user first.
    A successful call of a ``final`` tool ends the loop with its result.
    ``hidden`` tools can be called but are not listed in the prompt (the model finds them with a search tool);
    with native function calling they are declared like the others."""
    route = getattr(llm, "route", None)  # the model that serves this purpose (models.toml may route it elsewhere)
    profile = route(purpose).profile if route else llm.profile
    native = profile.native_tools if native is None else native
    max_steps = max_steps or profile.assistant_max_steps
    if native:
        tools = list(tools) + list(hidden or [])
    by_name = {t.name: t for t in [*(hidden or []), *tools]}
    msgs = list(messages)
    steps: list[dict[str, Any]] = []
    nudged = False  # one reminder per turn when the model only announces its next step

    async def record(name: str, args: dict[str, Any], ok: bool, result: Any) -> str:
        text = _result_text(result)
        steps.append({"tool": name, "args": args, "ok": ok, "result": text[:2000]})
        progress.step(f"调用 {name}", ok)
        if tracer:
            await tracer({"kind": "tool", "name": name, "ok": ok, "input": args, "output": result})
        return text

    if native:
        for _ in range(max_steps):
            msg = await llm.chat(msgs, purpose=purpose, tools=[t.openai() for t in tools] or None, tracer=tracer)
            calls = msg.get("tool_calls") or []
            msgs.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls:
                if not nudged and announces_action(msg.get("content") or ""):
                    nudged = True
                    msgs.append({"role": "user", "content": NUDGE.format(how="调用函数")})
                    continue
                return AgentResult(clean_answer(msg.get("content") or ""), steps)
            for call in calls:
                fn = call.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                args = unwrap_args(by_name, fn.get("name", ""), args) if isinstance(args, dict) else {}
                if _needs_confirm(by_name, fn.get("name", ""), args):
                    pending = {"tool": fn["name"], "args": args}
                    return AgentResult(clean_answer(msg.get("content") or ""), steps, pending=pending)
                ok, result = await _run_tool(by_name, fn.get("name", ""), args)
                text = await record(fn.get("name", ""), args, ok, result)
                done = _final(by_name, fn.get("name", ""), ok, result, steps)
                if done:
                    return done
                msgs.append({"role": "tool", "tool_call_id": call.get("id", fn.get("name", "")), "content": text})
        return await _answer_at_limit(llm, msgs, steps, purpose, tracer, max_steps)

    # ---- emulated ------------------------------------------------------------------------
    protocol = EMULATED_PROTOCOL.format(tools="\n".join(t.prompt_line() for t in tools) or "（无）")
    if msgs and msgs[0]["role"] == "system":
        msgs[0] = {"role": "system", "content": msgs[0]["content"] + "\n\n" + protocol}
    else:
        msgs.insert(0, {"role": "system", "content": protocol})
    format_errors = 0
    empty_retried = False
    for _ in range(max_steps):
        msg = await llm.chat(msgs, purpose=purpose, tracer=tracer)
        content = msg.get("content") or ""
        msgs.append({"role": "assistant", "content": content})
        if not clean_answer(content) and not empty_retried:
            # reasoning models sometimes put the whole step in reasoning_content and reply nothing
            # (site log 12-19): an empty reply is not an answer; ask once more
            empty_retried = True
            msgs.append({"role": "user", "content": "你的回复是空的。" + NUDGE.format(how='输出 {"action": "call", ...}')})
            continue
        if not clean_answer(content):  # empty again (site log 12-19): say where it stopped instead of a blank answer
            return AgentResult(_empty_answer(steps), steps)
        try:
            data = extract_json(clean_answer(content))
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or data.get("action") not in ("call", "final"):
            native_call = native_markup_call(content)
            if native_call and native_call[0] in ("call", "final"):
                # the JSON protocol written in the model's markup (site log 12-17: <invoke name="call"> with the
                # parameters "tool" and "arguments"): read it as the JSON form
                data = {"action": native_call[0], **native_call[1]}
                if isinstance(data.get("arguments"), str):
                    try:
                        data["arguments"] = json.loads(data["arguments"])
                    except json.JSONDecodeError:
                        data["arguments"] = {}
            elif native_call and native_call[0] in by_name:  # the model's own call markup: run it like the JSON form
                data = {"action": "call", "tool": native_call[0], "arguments": native_call[1]}
            elif plan := plan_line_call(content):  # the history's plan line, copied: it is the call the model means
                data = {"action": "call", "tool": plan[0], "arguments": plan[1]}
        if not isinstance(data, dict) or data.get("action") not in ("call", "final"):
            # A plain-text reply is taken as the final answer (mid-size models often skip the JSON for it),
            # unless it looks like a broken tool call, or only announces the next step (reminded once).
            # A reply that only quotes some JSON (a spec fragment) is plain text too: it used to be sent back as a
            # format error, and the re-answer squeezed into {"action": "final"} lost most of the text.
            if '"action"' not in content and format_errors == 0:
                if not nudged and announces_action(content):
                    nudged = True
                    msgs.append({"role": "user", "content": NUDGE.format(how='输出 {"action": "call", ...}')})
                    continue
                return AgentResult(clean_answer(content), steps)
            format_errors += 1
            msgs.append(
                {
                    "role": "user",
                    "content": "回复格式不对。请只输出一个 JSON：调用工具用 "
                    '{"action": "call", "tool": ..., "arguments": {...}}，回答用 {"action": "final", "answer": ...}。',
                }
            )
            continue
        if data["action"] == "final":
            return AgentResult(clean_answer(str(data.get("answer", ""))), steps)
        name = str(data.get("tool", ""))
        args = data.get("arguments") or {}
        args = unwrap_args(by_name, name, args) if isinstance(args, dict) else {}
        if _needs_confirm(by_name, name, args):
            return AgentResult(clean_answer(str(data.get("reason", ""))), steps, pending={"tool": name, "args": args})
        ok, result = await _run_tool(by_name, name, args)
        text = await record(name, args, ok, result)
        done = _final(by_name, name, ok, result, steps)
        if done:
            return done
        msgs.append({"role": "user", "content": f"【工具结果】{name}（{'成功' if ok else '失败'}）：\n{text}"})
    return await _answer_at_limit(llm, msgs, steps, purpose, tracer, max_steps)


async def _answer_at_limit(
    llm: LLMGateway, msgs: list[Message], steps: list[dict[str, Any]], purpose: str, tracer: Tracer | None, max_steps: int
) -> AgentResult:
    """The tool budget is spent: one more call without tools, so the reply uses what was found instead of being lost."""
    msgs = [
        *[m for m in msgs if m["role"] != "tool" and not m.get("tool_calls")],
        {
            "role": "user",
            "content": f"工具调用次数已用完（{max_steps} 次）。不要再调用工具，根据上面已经查到的内容直接回答；"
            "没查清的地方明确说出来。只输出回答正文。",
        },
    ]
    msg = await llm.chat(msgs, purpose=purpose, tracer=tracer)
    answer = clean_answer(msg.get("content") or "").strip()
    try:  # an emulated-protocol habit: {"action": "final", "answer": ...}
        data = extract_json(answer)
        if isinstance(data, dict) and data.get("action") == "final":
            answer = clean_answer(str(data.get("answer", ""))).strip()
    except json.JSONDecodeError:
        pass
    note = f"（查资料用完了 {max_steps} 次工具调用，以下根据已查到的内容回答）"
    if not answer:
        answer = "（已达到工具调用次数上限，没有得到回答，请换个问法或缩小问题）"
        return AgentResult(answer, steps, stopped=True)
    return AgentResult(f"{note}\n{answer}", steps, stopped=True)
