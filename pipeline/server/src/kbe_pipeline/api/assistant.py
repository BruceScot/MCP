"""Interactive assistant (CATIA console): chat that operates the user's CATIA (catia-mcp via the bridge), queries the
knowledge base and uses configured company MCP services. Tool calling is native or emulated (llm/tools.py), so it also
works with plain chat-completion endpoints (MaaS / local API).

Read-only CATIA tools run directly. Tools that change the model stop the agent loop and come back as ``pending``;
the page shows the plan, and only when the user clicks "执行" is the call sent again as ``confirmed``, run, and its
result handed back to the model so it can check it and continue."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from kbe_platform.interface import (
    GROUP_LABELS,
    McpError,
    NodeConnection,
    Services,
    ToolCatalog,
    current_user,
    describe,
    get_session,
    get_svc,
    group_of,
    tier_of,
)
from kbe_shared import progress
from kbe_shared.llm.gateway import LLMError
from kbe_shared.llm.tools import ToolDef, _empty_answer, param_names, run_agent, validate_args
from kbe_shared.models import TraceEvent, User
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import capabilities, prompts
from ..codecheck.languages import catia_rules
from ..workflow.context import kb_tools
from . import serializers as ser

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


def tool_info(t: dict[str, Any]) -> dict[str, Any]:
    """Group / tier of a catia-mcp tool from its _meta (catia-mcp >= this version) or its annotations."""
    ann = t.get("annotations") or {}
    tier = tier_of(t)
    return {
        "name": t["name"],
        "title": ann.get("title") or t["name"].removeprefix("catia_").replace("_", " "),
        "description": (t.get("description") or "").strip().splitlines()[0] if t.get("description") else "",
        "group": group_of(t),
        "tier": tier,
        "confirm": tier != "read",
    }


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Confirmed(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    confirmed: Confirmed | None = None  # a pending call the user approved: run it first, then continue


def _mcp_tool(t: dict[str, Any], call, confirm: bool = False) -> ToolDef:
    async def handler(args: dict[str, Any]) -> Any:
        return await call(t["name"], args)

    schema = t.get("inputSchema") or {"type": "object", "properties": {}}
    return ToolDef(t["name"], t.get("description") or "", schema, handler, confirm=confirm)


def _batch_tool(tool: ToolDef, known: dict[str, ToolDef]) -> ToolDef:
    """catia_batch, checked before the user is asked: every step names an existing tool (site log 12-17: a made-up
    catia_gsd_plane_tangent) and its arguments fit that tool's schema (assistant log 12-26: the user confirmed a
    batch whose catia_set_visibility step had wrong arguments, it failed, and had to confirm again); the "reason"
    some models add to each step is dropped (catia-mcp rejects extra keys). A batch of read-only steps runs without
    asking the user (assistant log 12-26: two catia_gsd_inspect steps waited for confirmation)."""

    def check(args: dict[str, Any]) -> str | None:
        steps = args.get("steps") if isinstance(args.get("steps"), list) else []
        unknown = sorted({str(st.get("tool")) for st in steps if isinstance(st, dict) and st.get("tool") not in known})
        if unknown:
            return (
                f"没有这些工具：{'、'.join(unknown)}。请先用 catia_find_tools 查找可用的工具；"
                "确实没有时用 request_catia_capability 提出需求"
            )
        problems = []
        for i, st in enumerate(steps, 1):
            if not isinstance(st, dict):
                continue
            step_args = {k: v for k, v in (st.get("args") or {}).items() if k != "reason"}
            schema = known[st["tool"]].parameters
            # catia-mcp rejects unknown keys in a batch although the published schema does not say so (log 12-27)
            strict = {**schema, "additionalProperties": False}
            if found := validate_args(strict, step_args):
                problems.append(f"第 {i} 步 {st['tool']}：{'，'.join(found)}（它的参数：{param_names(schema)}）")
        if problems:
            joined = "；".join(problems)
            return f"catia_batch 的参数不合法（还没有执行，也没有请用户确认）：{joined}。请按工具说明改正后重新提交"
        return None

    async def handler(args: dict[str, Any]) -> Any:
        steps = [
            {**st, "args": {k: v for k, v in (st.get("args") or {}).items() if k != "reason"}} if isinstance(st, dict) else st
            for st in args.get("steps") or []
        ]
        return await tool.handler({**args, "steps": steps})

    def confirm(args: dict[str, Any]) -> bool:
        steps = args.get("steps") if isinstance(args.get("steps"), list) else []
        tools = [known.get(st.get("tool")) if isinstance(st, dict) else None for st in steps]
        return not steps or any(t is None or t.confirm for t in tools)

    return ToolDef(tool.name, tool.description, tool.parameters, handler, confirm=confirm, check=check)


REQUEST_TOOL = "request_catia_capability"
REQUEST_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "需要的 CATIA 功能，一句话"},
        "description": {"type": "string", "description": "用户想做什么、需要的输入和输出、现有工具为什么做不到"},
    },
    "required": ["title", "description"],
}


# Listed in every prompt; the others are found by relevance (and with catia_find_tools), so a mid-size model is not
# handed ~90 tool descriptions at once.
QUEUE_WAIT_S = 600  # the assistant waits this long for CATIA behind tests before giving up
CORE_TOOLS = (
    "catia_status",
    "catia_get_tree",
    "catia_list_documents",
    "catia_screenshot",
    "catia_batch",
    "catia_analyze_part",
)
BATCH = "catia_batch"  # several model changes in one call: the user confirms them once
_TIER_ORDER = ("read", "write", "macro", "dangerous")
SHOWN_TOOLS = 14
FIND_TOOL = "catia_find_tools"
MAX_TOOL_SEARCHES = 3  # per question
# runs a program the platform built (tests, the tool library): the assistant has no program to give it
NOT_FOR_ASSISTANT = {"catia_run_program"}


def _split_tools(catalog: ToolCatalog, catia: dict[str, ToolDef], query: str) -> tuple[list[ToolDef], list[ToolDef]]:
    """(listed in the prompt, callable but not listed): core tools plus the most relevant ones for the conversation."""
    names = [n for n in CORE_TOOLS if n in catia]
    names += [t["name"] for t in catalog.search(query, k=SHOWN_TOOLS, exclude=set(names))]
    shown = [catia[n] for n in names if n in catia]
    return shown, [d for n, d in catia.items() if n not in names]


def _find_tool(catalog: ToolCatalog) -> ToolDef:
    searches = [0]

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        searches[0] += 1
        if searches[0] > MAX_TOOL_SEARCHES:
            # site log 12-19: eight searches with reworded queries used up the whole tool budget
            return {
                "tools": [],
                "message": f"本轮已经查找了 {MAX_TOOL_SEARCHES} 次，不要再查。用已经找到的工具完成；"
                "确实没有合适的工具时，直接告诉用户缺少什么能力。",
            }
        found = catalog.search(str(args.get("query", "")), k=8)
        if not found:
            return {"tools": [], "message": "没有找到相关工具，可以换个说法（中文或英文）再查"}
        return {"tools": "\n".join(describe(t) for t in found), "message": "以上工具都可以直接调用"}

    schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "要做的事，例如“测量两点距离”“修改零件材料”"}},
        "required": ["query"],
    }
    return ToolDef(
        FIND_TOOL,
        "按用途查找 CATIA 工具（上面只列出了与当前问题最相关的一部分，还有更多工具）。没有合适的工具时先用它查找。",
        schema,
        handler,
    )


def _request_tool(s: AsyncSession, user: User, svc: Services, catalog: ToolCatalog, tracer: Any) -> ToolDef:
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        match = await capabilities.check_existing(svc.llm, catalog, args["title"], args["description"], tracer=tracer)
        if match:  # an existing tool does it: no request, the model carries on with it
            return {
                "final": False,
                "covered": True,
                "tools": match.tools,
                "how": match.how,
                "message": f"不需要提交需求：现有工具 {'、'.join(match.tools)} 可以做到。{match.how} 请用这些工具继续。",
            }
        req = await capabilities.file_request(
            s, title=args["title"], description=args["description"], source="assistant", user_id=user.id
        )
        await s.commit()
        return {
            "request_id": req.id,
            "title": req.title,
            "message": f"现有的 CATIA 工具无法完成这一步，已暂停并向管理员提交能力需求 #{req.id}：{req.title}。"
            "管理员发布新功能后会在平台内通知你，届时可以回到这里重新提问。",
        }

    def check(args: dict[str, Any]) -> str | None:
        # assistant log 12-27: a request titled "test" ended the question although the tools could answer it
        text = str(args.get("description", "")).strip()
        if len(text) < 10 or text.lower() == str(args.get("title", "")).strip().lower():
            return (
                "能力需求没有写清楚，没有提交。先用现有工具完成用户的要求（例如先用 catia_get_selection 取选中的元素）；"
                "确实做不到时，description 写明用户想做什么、需要的输入和输出、现有工具为什么做不到"
            )
        return None

    return ToolDef(
        REQUEST_TOOL,
        "现有 CATIA 工具都无法完成用户的要求时调用：暂停当前操作，向管理员提交新增 catia-mcp 功能的需求。"
        "只在确实没有合适工具（包括组合使用）时调用。",
        REQUEST_SCHEMA,
        handler,
        final=True,
        check=check,
    )


class DraftStep(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool | None = None


class DraftIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    steps: list[DraftStep] = Field(default_factory=list)  # the CATIA calls made in the conversation


class RequirementDraft(BaseModel):
    title: str = Field(description="工具做什么，一句话")
    description: str = Field(description="需求描述：前提、输入（含默认值）、步骤、输出与完成标准")
    language: Literal["catscript", "vba", "csharp", "vbnet", "tcjava", "mcppy", "pyauto"] = "catscript"
    notes: str = Field("", description="需要设计师确认的推断")


@router.post("/to-requirement")
async def to_requirement(body: DraftIn, svc: Services = Depends(get_svc), me: User = Depends(current_user)):
    """Turn what the designer did by hand in the assistant into a KBE tool requirement (a draft to edit and submit)."""
    conversation = "\n\n".join(f"【{'设计师' if m.role == 'user' else '助手'}】{m.content}" for m in body.messages[-30:])
    steps = "\n".join(
        f"{i}. {st.tool} {json.dumps(st.args, ensure_ascii=False)}{'（失败）' if st.ok is False else ''}"
        for i, st in enumerate(body.steps[-60:], 1)
    )
    user = prompts.render("requirement_draft", conversation=conversation[-12000:], steps=steps or "（没有执行 CATIA 操作）")
    tracer = svc.tracer(None, "assistant", me.id)
    messages = [{"role": "user", "content": user}]
    draft = await svc.llm.structured(messages, RequirementDraft, purpose="requirement_draft", tracer=tracer)
    return draft.model_dump()


def _ready(conn: NodeConnection | None) -> bool:
    return bool(conn and conn.mcp.ready.is_set())


def _node(conn: NodeConnection | None) -> dict[str, Any]:
    if conn is None:
        return {"connected": False, "ready": False}
    return {
        "connected": True,
        "ready": _ready(conn),
        "hostname": conn.hostname,
        "busy_task": conn.busy_task,
        "queue": conn.queue(),
    }


async def _call(conn: NodeConnection, name: str, args: dict[str, Any], images: list[dict[str, str]] | None = None) -> Any:
    """Queues behind tests and other calls for the same CATIA (a test run can take minutes)."""
    try:
        async with conn.use(f"设计助手调用 {name}", "assistant", wait_s=QUEUE_WAIT_S):
            return await conn.mcp.call_tool(name, args, timeout=300, images=images)
    except TimeoutError as exc:
        raise McpError(f"CATIA {conn.busy_text()}，排队超过 {QUEUE_WAIT_S // 60} 分钟，请稍后再试") from exc


@router.get("/trace")
async def trace(
    hours: float = 24,
    since: str | None = None,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
) -> list[dict[str, Any]]:
    """This user's design-assistant model calls and tool calls of the last hours (for the exported log).

    since: ISO time the conversation was cleared; older calls are left out.
    """
    start = datetime.now(UTC) - timedelta(hours=max(0.1, min(hours, 24 * 7)))
    if since:
        try:
            cleared = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(422, "since 不是有效时间") from exc
        if cleared.tzinfo is None:
            cleared = cleared.replace(tzinfo=UTC)
        start = max(start, cleared)
    rows = (
        await s.execute(
            select(TraceEvent)
            .where(TraceEvent.stage == "assistant", TraceEvent.user_id == user.id, TraceEvent.created_at >= start)
            .order_by(TraceEvent.id.desc())
            .limit(5000)
        )
    ).scalars()
    return [
        {
            "at": t.created_at.isoformat(),
            "kind": t.kind,
            "name": t.name,
            "ok": t.ok,
            "duration_ms": t.duration_ms,
            "tokens_in": t.tokens_in,
            "tokens_out": t.tokens_out,
            "input": t.input,
            "output": t.output,
        }
        for t in reversed(list(rows))
    ]


@router.get("/tools")
async def list_tools(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    """Every CATIA tool the user's node currently offers, grouped (confirm=true: changes the model)."""
    conn = svc.hub.for_user(user.id)
    infos = [tool_info(t) for t in conn.mcp.tools] if _ready(conn) else []
    order = list(GROUP_LABELS)
    groups: dict[str, list[dict[str, Any]]] = {}
    for i in infos:
        groups.setdefault(i["group"], []).append(i)
    return {
        "node": _node(conn),
        "groups": [
            {"group": g, "label": GROUP_LABELS.get(g, g), "tools": groups[g]}
            for g in sorted(groups, key=lambda g: order.index(g) if g in order else len(order))
        ],
    }


@router.post("/status")
async def status(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    """Run catia_status on the user's node (read-only)."""
    conn = svc.hub.for_user(user.id)
    if not _ready(conn):
        return {"node": _node(conn), "catia": None}
    if conn.holder or conn.waiting:  # CATIA is in use: do not queue a status check behind it (the page polls)
        return {"node": _node(conn), "catia": None, "busy": True}
    try:
        return {"node": _node(conn), "catia": await _call(conn, "catia_status", {})}
    except Exception as exc:  # noqa: BLE001 - shown on the page
        return {"node": _node(conn), "catia": None, "error": str(exc)}


async def _describe(svc: Services, image: dict[str, str], question: str, tracer: Any) -> str:
    content = [
        {"type": "text", "text": prompts.render("vision_describe", question=question[:1000])},
        {"type": "image_url", "image_url": {"url": f"data:{image['mimeType']};base64,{image['data']}"}},
    ]
    try:
        msg = await svc.llm.chat([{"role": "user", "content": content}], purpose="vision", tracer=tracer)
        return (msg.get("content") or "").strip() or "（视觉模型没有返回描述）"
    except Exception as exc:  # noqa: BLE001 - the screenshot is still shown to the user
        return f"（截图描述失败：{exc}）"


def _batch_plan(args: dict[str, Any], infos: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The steps of a catia_batch call for the confirmation card, and the highest tier among them."""
    steps = []
    for st in args.get("steps") or []:
        info = infos.get(str(st.get("tool")), {}) if isinstance(st, dict) else {}
        steps.append({"tool": st.get("tool"), "title": info.get("title"), "tier": info.get("tier"), "args": st.get("args") or {}})
    tiers = [t["tier"] for t in steps if t["tier"] in _TIER_ORDER] or ["write"]
    return {"steps": steps, "tier": max(tiers, key=_TIER_ORDER.index)}


def _text(result: Any, limit: int = 8000) -> str:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "...(已截断)"


_running: dict[int, asyncio.Future] = {}  # user id -> the assistant turn running for them


@router.post("/stop")
async def stop(user: User = Depends(current_user)):
    """Stop the user's running assistant turn (a tool call already sent to CATIA still finishes there)."""
    job = _running.get(user.id)
    if job is None or job.done():
        return {"stopped": False}
    job.cancel()
    return {"stopped": True}


@router.get("/live")
async def live_thinking(user: User = Depends(current_user)):
    """The thinking and tool steps of the user's running assistant turn, or null."""
    return progress.live_of(f"assistant:{user.id}")


@router.post("/chat")
async def chat(
    body: ChatIn, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    profile = svc.llm.route("assistant").profile
    tracer = svc.tracer(None, "assistant", user.id)
    images: list[dict[str, str]] = []
    catia: dict[str, ToolDef] = {}
    infos: dict[str, dict[str, Any]] = {}
    conn = svc.hub.for_user(user.id)
    if conn is not None and _ready(conn):

        async def catia_call(name: str, args: dict[str, Any]) -> Any:
            before = len(images)
            result = await _call(conn, name, args, images)
            if len(images) > before and svc.llm.has_role("vision"):  # text-only models get the picture in words
                question = next((m.content for m in reversed(body.messages) if m.role == "user"), "")
                return {"result": result, "screenshot_description": await _describe(svc, images[-1], question, tracer)}
            return result

        for t in conn.mcp.tools:
            if t["name"] in NOT_FOR_ASSISTANT:
                continue
            infos[t["name"]] = tool_info(t)
            catia[t["name"]] = _mcp_tool(t, catia_call, confirm=infos[t["name"]]["confirm"])
        if BATCH in catia:
            catia[BATCH] = _batch_tool(catia[BATCH], dict(catia))
    kb_hits: list = []
    tools: list[ToolDef] = kb_tools(svc.kb, s, profile.rag_doc_k, kb_hits)
    hidden: list[ToolDef] = []
    if catia:
        catalog = ToolCatalog([t for t in conn.mcp.tools if t["name"] in catia])
        recent = [m.content for m in body.messages if m.role == "user"][-3:]
        shown, hidden = _split_tools(catalog, catia, "\n".join(recent + ([body.confirmed.tool] if body.confirmed else [])))
        tools = shown + tools + [_find_tool(catalog), _request_tool(s, user, svc, catalog, tracer)]
    for server, names in svc.external.assistant_tools():
        try:
            for t in await server.tools():
                if t["name"] in names:
                    tools.append(_mcp_tool(t, lambda n, a, srv=server: srv.call(n, a)))
        except Exception:  # noqa: BLE001 - an unavailable company service must not break the assistant
            continue
    sys_msg = prompts.load("assistant") + ("" if catia else "\n（当前没有连接执行节点，无法操作 CATIA，只能查询知识库。）")
    sys_msg += "\n\n" + catia_rules(programs=False)
    messages = [{"role": "system", "content": sys_msg}] + [m.model_dump() for m in body.messages]

    steps: list[dict[str, Any]] = []
    if body.confirmed:
        name, args = body.confirmed.tool, body.confirmed.args
        tool = catia.get(name)
        if tool is None:
            raise HTTPException(409, f"无法执行 {name}：执行节点未连接，或节点上没有这个工具")
        problems = validate_args(tool.parameters, args)
        if problems:
            raise HTTPException(422, "参数不合法：" + "；".join(problems))
        try:
            result = await tool.handler(args)
            ok = not (isinstance(result, dict) and result.get("ok") is False)  # e.g. a batch step failed
        except Exception as exc:  # noqa: BLE001 - reported to the model and the user
            result, ok = {"error": str(exc)}, False
        text = _text(result)
        steps.append({"tool": name, "args": args, "ok": ok, "result": text[:2000], "confirmed": True})
        await tracer({"kind": "tool", "name": name, "ok": ok, "input": args, "output": result})
        messages.append(
            {
                "role": "user",
                "content": f"【用户已确认执行】{name}（{'成功' if ok else '失败'}）：\n{text}\n"
                "请检查结果（必要时用只读工具复查）后继续；如还需修改模型，同样先提出下一步。",
            }
        )

    key = f"assistant:{user.id}"
    with progress.live(key) as live:
        job = asyncio.ensure_future(run_agent(svc.llm, messages, tools, purpose="assistant", tracer=tracer, hidden=hidden))
        _running[user.id] = job
        try:
            result = await job
        except asyncio.CancelledError:
            if not job.cancelled():  # the request itself was cancelled
                raise
            await tracer({"kind": "tool", "name": "stop", "ok": True, "input": {}, "output": "用户停止"})
            return {
                "answer": "（已停止。已经发给 CATIA 的操作仍会执行完。）",
                "steps": steps
                + [{"tool": st["text"].removeprefix("调用 "), "args": {}, "ok": st["ok"], "result": ""} for st in live["steps"]],
                "pending": None,
                "images": images,
                "thinking": live["thinking"],
                "knowledge": _knowledge(kb_hits),
                "stopped": True,
                "mode": "native" if profile.native_tools else "emulated",
            }
        finally:
            if _running.get(user.id) is job:
                _running.pop(user.id)
    steps += result.steps
    pending = None
    if result.pending:
        info = infos.get(result.pending["tool"], {})
        pending = {**result.pending, "title": info.get("title"), "group": info.get("group"), "tier": info.get("tier")}
        if pending["tool"] == BATCH:
            pending |= _batch_plan(pending["args"], infos)
    answer = result.answer or (f"准备执行 {pending['tool']}，请确认。" if pending else "")
    if not result.steps and steps and answer.startswith("（模型没有给出回复，"):  # report the confirmed step instead
        answer = _empty_answer(steps)
    return {
        "answer": answer,
        "steps": steps,
        "pending": pending,
        "images": images,
        "thinking": live["thinking"],
        "knowledge": _knowledge(kb_hits),
        "capability_request": result.final if result.final and "request_id" in result.final else None,
        "mode": "native" if profile.native_tools else "emulated",
    }


def _knowledge(hits: list) -> list[dict[str, Any]]:
    """The knowledge documents this answer's searches hit, once each, in knowledge-base priority order (as on the
    task page); company knowledge (no document here) is left out."""
    order = {"rule": 0, "module": 1, "funclib": 2, "api": 3, "errorfix": 4, "recipe": 5, "case": 6, "code": 7, "doc": 8}
    out: dict[int, dict[str, Any]] = {}
    for h in hits:
        if h.source == "kb" and h.doc_id not in out:
            out[h.doc_id] = {"doc_id": h.doc_id, "kind": h.kind, "title": h.title}
    return sorted(out.values(), key=lambda d: order.get(d["kind"], 9))


# ------------------------------------------------------------------ design model -> knowledge drafts
class KnowledgeDraftOut(BaseModel):
    title: str = Field(description="标题，二十字以内")
    text: str = Field(description="正文")


class ModelKnowledge(BaseModel):
    case: KnowledgeDraftOut = Field(description="案例：这个设计数模的构成、关键尺寸和意图")
    rules: list[KnowledgeDraftOut] = Field(default_factory=list, max_length=8, description="可检查的设计规则，最多 8 条")
    recipe: KnowledgeDraftOut | None = Field(None, description="重建这类结构的调用链配方；看不出建模过程时为 null")
    questions: list[str] = Field(default_factory=list, description="需要设计师确认的地方")
    relations: list[str] = Field(
        default_factory=list, max_length=30, description="元素之间的关系：被建立的元素 ← 用到的元素（关系说明）"
    )
    order: list[str] = Field(default_factory=list, description="重建时的操作顺序，被引用的元素在前")


RELATION_KEYS = ("dependencies", "creation_order", "formulas")


class ModelKnowledgeIn(BaseModel):
    note: str = Field("", max_length=4000)


@router.post("/model-knowledge")
async def model_knowledge(
    body: ModelKnowledgeIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    me: User = Depends(current_user),
):
    """The design model open in the designer's CATIA (and what they selected in it) -> a case, design rules and a
    recipe, all pending: nothing is retrieved before an administrator approves it on the knowledge review page."""
    conn = svc.hub.for_user(me.id)
    if not _ready(conn):
        raise HTTPException(409, "执行节点未连接或未就绪：请先启动本机 Bridge 和 CATIA")
    tracer = svc.tracer(None, "assistant", me.id)
    try:
        analysis = await _call(conn, "catia_analyze_part", {})
    except McpError as exc:
        raise HTTPException(409, f"分析数模失败（请在 CATIA 中打开要整理的零件，并设为当前文档）：{exc}") from exc
    try:
        selection = await _call(conn, "catia_get_selection", {"details": True})
    except McpError:
        selection = None
    images: list[dict[str, str]] = []
    picture = "（没有截图）"
    try:
        await _call(conn, "catia_screenshot", {"view": "iso"}, images)
    except McpError:
        pass
    if images and svc.llm.has_role("vision"):
        picture = await _describe(svc, images[-1], "这个设计数模是什么零件或检具？有哪些主要结构和特征？", tracer)
    elif images:
        picture = "（没有配置视觉模型，截图未使用）"
    document = str((analysis or {}).get("document") or "未命名数模")
    analysis = dict(analysis or {})
    relations = {k: analysis.pop(k) for k in RELATION_KEYS if k in analysis}  # its own section: not cut off
    user = prompts.render(
        "model_knowledge",
        note=body.note.strip() or "（无）",
        analysis=_text(analysis, 20000),
        relations=_text(relations, 12000) if relations else "（分析中没有关系信息：catia-mcp 版本较旧）",
        selection=_text(selection, 6000) if selection and selection.get("count") else "（没有选中）",
        picture=picture,
    )
    try:
        messages = [{"role": "user", "content": user}]
        out = await svc.llm.structured(messages, ModelKnowledge, purpose="model_knowledge", tracer=tracer)
    except LLMError as exc:
        raise HTTPException(502, f"大模型调用失败：{exc}") from exc
    by = me.display_name or me.username
    meta = {"from_model": document, "drafted_by": by, "questions": out.questions}
    where = f"来源：设计数模 {document}（{by} 整理，待审核）"
    case = out.case.text
    if out.relations:
        case += "\n\n元素之间的关系：\n" + "\n".join(f"- {r}" for r in out.relations)
    if out.order:
        case += "\n\n建模顺序：\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(out.order, 1))
    drafts = [("case", f"案例：{out.case.title}", case)]
    drafts += [("rule", f"规则：{r.title}", r.text) for r in out.rules]
    if out.recipe:
        drafts.append(("recipe", f"配方：{out.recipe.title}（设计数模）", out.recipe.text))
    docs = []
    for kind, title, text in drafts:
        docs.append(
            await svc.kb.add_document(
                s,
                kind=kind,
                title=title[:200],
                content="",
                source=f"model:{document}",
                origin="auto",
                meta=meta | ({"recipe_from": "model", "verified": False} if kind == "recipe" else {}),
                chunks=[f"{text}\n{where}"],
                status="pending",
                stack="catia",
            )
        )
    await s.commit()
    return {
        "document": document,
        "picture": picture,
        "questions": out.questions,
        "relations": out.relations,
        "order": out.order,
        "drafts": [ser.kdoc(d, 1) for d in docs],
        "images": images[-1:],
    }
