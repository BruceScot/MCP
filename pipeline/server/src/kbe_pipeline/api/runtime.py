"""Endpoints a running KBE program calls (``Kbe.Ask`` / ``Kbe.Look`` / ``Kbe.Agent``), authorised by the run token in
the ``X-KBE-Run`` header (see runtime_ai.py). Answers are plain text: the first line is OK / PENDING / DONE /
CANCELLED / ERROR, the rest is the text, so the C# 5 runtime reads them without a JSON parser."""

from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import PlainTextResponse
from kbe_platform.interface import Services, get_session, get_svc
from kbe_shared.llm.gateway import LLMError
from kbe_shared.llm.tools import ToolDef, run_agent
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..runtime_ai import TOKENS, Grant
from ..workflow.context import kb_tools
from .assistant import BATCH, _batch_plan, _describe, _mcp_tool, _text, tool_info

router = APIRouter(prefix="/api/runtime", tags=["runtime"])

MAX_IMAGE_BYTES = 8 * 1024 * 1024
NO_AGENT_TIERS = ("macro", "dangerous")  # the program's AI does not run macros / other programs


def _reply(status: str, text: str = "") -> PlainTextResponse:
    return PlainTextResponse(f"{status}\n{text}".rstrip("\n") + "\n")


def _grant(token: str | None = Header(None, alias="X-KBE-Run")) -> Grant:
    g = TOKENS.get(token or "")
    if g is None:
        raise HTTPException(401, "运行令牌无效或已过期：AI 功能只能在平台启动的运行中使用")
    return g


async def _trace(svc: Services, g: Grant, ev: dict[str, Any]) -> None:
    await svc.tracer(g.task_id, "runtime", g.user_id)(ev)


def _note(svc: Services, g: Grant, text: str, ok: bool = True) -> None:
    conn = svc.hub.conns.get(g.node_id)
    if conn is not None:
        conn.note("runtime", f"{g.label}：{text}", ok=ok)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=20000)
    context: str = Field("", max_length=50000)  # data the program collected (measurements, names ...)


@router.post("/ask")
async def ask(body: AskIn, g: Grant = Depends(_grant), svc: Services = Depends(get_svc)):
    """Reasoning: the program asks a question it cannot decide by code; the user confirms the answer in the program."""
    msgs = [
        {"role": "system", "content": prompts.load("runtime_ask")},
        {"role": "user", "content": body.question + (f"\n\n【程序提供的数据】\n{body.context}" if body.context else "")},
    ]
    _note(svc, g, "Kbe.Ask " + body.question[:80])
    try:
        msg = await svc.llm.chat(msgs, purpose="runtime_ask", tracer=svc.tracer(g.task_id, "runtime", g.user_id))
    except LLMError as exc:
        return _reply("ERROR", f"大模型调用失败：{exc}")
    return _reply("OK", (msg.get("content") or "").strip())


class LookIn(BaseModel):
    question: str = Field(min_length=1, max_length=20000)
    image_b64: str = Field(min_length=1)
    mime: str = "image/jpeg"


@router.post("/look")
async def look(body: LookIn, g: Grant = Depends(_grant), svc: Services = Depends(get_svc)):
    """Vision: the program captured the CATIA view and asks about it."""
    if not svc.llm.has_role("vision"):
        return _reply("ERROR", "平台没有配置视觉模型（系统 → 大模型 中给能看图的模型分配“视觉模型”角色）")
    try:
        size = len(base64.b64decode(body.image_b64, validate=True))
    except ValueError:
        return _reply("ERROR", "图片不是有效的 base64")
    if size > MAX_IMAGE_BYTES:
        return _reply("ERROR", f"图片太大（{size // 1024} KB）")
    _note(svc, g, "Kbe.Look " + body.question[:80])
    content = [
        {"type": "text", "text": prompts.render("runtime_look", question=body.question)},
        {"type": "image_url", "image_url": {"url": f"data:{body.mime};base64,{body.image_b64}"}},
    ]
    try:
        msg = await svc.llm.chat(
            [{"role": "user", "content": content}], purpose="vision", tracer=svc.tracer(g.task_id, "runtime", g.user_id)
        )
    except LLMError as exc:
        return _reply("ERROR", f"视觉模型调用失败：{exc}")
    return _reply("OK", (msg.get("content") or "").strip())


class AgentIn(BaseModel):
    goal: str = Field(min_length=1, max_length=20000)
    context: str = Field("", max_length=50000)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class ConfirmIn(BaseModel):
    approve: bool
    note: str = Field("", max_length=5000)  # with approve=false: what to do instead (empty: stop)


def _tools(svc: Services, g: Grant, s: AsyncSession, question: str) -> tuple[list[ToolDef], dict[str, dict]]:
    """catia-mcp tools on the user's node, called directly: the running program already holds this CATIA's queue."""
    conn = svc.hub.conns.get(g.node_id)
    if conn is None or not conn.mcp.ready.is_set():
        raise HTTPException(409, "执行节点未连接")

    async def call(name: str, args: dict[str, Any]) -> Any:
        images: list[dict[str, str]] = []
        result = await conn.mcp.call_tool(name, args, timeout=300, images=images)
        if images and svc.llm.has_role("vision"):
            tracer = svc.tracer(g.task_id, "runtime", g.user_id)
            return {"result": result, "screenshot_description": await _describe(svc, images[-1], question, tracer)}
        return result

    infos: dict[str, dict] = {}
    tools: list[ToolDef] = []
    for t in conn.mcp.tools:
        info = tool_info(t)
        if info["tier"] in NO_AGENT_TIERS:
            continue
        infos[t["name"]] = info
        tools.append(_mcp_tool(t, call, confirm=info["confirm"]))
    return tools + kb_tools(svc.kb, s, svc.llm.route("runtime_agent").profile.rag_doc_k), infos


def _plan_text(pending: dict[str, Any], infos: dict[str, dict]) -> str:
    """What the user confirms in the program's dialog."""
    lines = [pending.get("text") or pending.get("reason") or "AI 准备修改模型："]
    if pending["tool"] == BATCH:
        for i, st in enumerate(_batch_plan(pending["args"], infos)["steps"], 1):
            lines.append(f"{i}. {st['title'] or st['tool']}：{json.dumps(st['args'], ensure_ascii=False)}")
    else:
        title = (infos.get(pending["tool"]) or {}).get("title") or pending["tool"]
        lines.append(f"{title}（{pending['tool']}）：{json.dumps(pending['args'], ensure_ascii=False)}")
    return "\n".join(lines)


async def _continue(svc: Services, g: Grant, s: AsyncSession) -> PlainTextResponse:
    question = next((m["content"] for m in g.messages if m["role"] == "user"), "")
    tools, infos = _tools(svc, g, s, str(question))
    tracer = svc.tracer(g.task_id, "runtime", g.user_id)
    try:
        result = await run_agent(svc.llm, g.messages, tools, purpose="runtime_agent", tracer=tracer)
    except LLMError as exc:
        g.messages, g.pending = [], None
        return _reply("ERROR", f"大模型调用失败：{exc}")
    for st in result.steps:  # what the AI looked at, kept in the conversation for the next round
        g.messages.append({"role": "user", "content": f"【工具结果】{st.get('tool')}：{str(st.get('result'))[:3000]}"})
    if result.pending:
        g.pending = {**result.pending, "text": result.answer}
        return _reply("PENDING", _plan_text(g.pending, infos))
    g.messages.append({"role": "assistant", "content": result.answer})
    g.pending = None
    return _reply("DONE", result.answer or "（AI 没有给出结论）")


@router.post("/agent")
async def agent(
    body: AgentIn, g: Grant = Depends(_grant), s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)
):
    """Start a task for the AI on this CATIA. PENDING: a model change to confirm (/agent/confirm); DONE: the answer."""
    _note(svc, g, "Kbe.Agent " + body.goal[:80])
    g.messages = [
        {"role": "system", "content": prompts.load("runtime_agent")},
        {"role": "user", "content": body.goal + (f"\n\n【程序提供的数据】\n{body.context}" if body.context else "")},
    ]
    g.pending = None
    return await _continue(svc, g, s)


@router.post("/agent/confirm")
async def confirm(
    body: ConfirmIn, g: Grant = Depends(_grant), s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)
):
    """The user's answer to a PENDING change: run it and continue, or stop / redirect."""
    if g.pending is None:
        return _reply("ERROR", "没有等待确认的操作")
    pending, g.pending = g.pending, None
    if not body.approve:
        await _trace(
            svc, g, {"kind": "tool", "name": pending["tool"], "ok": False, "input": pending["args"], "output": "用户取消"}
        )
        if not body.note.strip():
            g.messages = []
            _note(svc, g, f"用户取消了 {pending['tool']}")
            return _reply("CANCELLED", "用户取消了 AI 的操作")
        g.messages.append({"role": "user", "content": f"【用户没有同意这一步】{pending['tool']}。用户的意见：{body.note}"})
        return await _continue(svc, g, s)
    tools, _ = _tools(svc, g, s, "")
    tool = next((t for t in tools if t.name == pending["tool"]), None)
    if tool is None:
        return _reply("ERROR", f"节点上没有工具 {pending['tool']}")
    try:
        result = await tool.handler(pending["args"])
        ok = not (isinstance(result, dict) and result.get("ok") is False)
    except Exception as exc:  # noqa: BLE001 - reported to the model and the user
        result, ok = {"error": str(exc)}, False
    await _trace(svc, g, {"kind": "tool", "name": pending["tool"], "ok": ok, "input": pending["args"], "output": result})
    _note(svc, g, f"用户确认执行 {pending['tool']}（{'成功' if ok else '失败'}）", ok=ok)
    g.messages.append(
        {
            "role": "user",
            "content": f"【用户已确认执行】{pending['tool']}（{'成功' if ok else '失败'}）：\n{_text(result)}\n"
            "请检查结果后继续；还需修改模型时同样先提出下一步，全部完成后给出结论。",
        }
    )
    return await _continue(svc, g, s)


@router.post("/agent/message")
async def message(
    body: MessageIn, g: Grant = Depends(_grant), s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)
):
    """The designer's next message in the program's conversation window (after a conclusion or an error)."""
    if not g.messages:
        return _reply("ERROR", "对话已结束，请重新运行这一步")
    if g.pending is not None:  # a new instruction replaces the planned step
        g.pending = None
    _note(svc, g, "Kbe.Agent 设计师：" + body.text[:80])
    g.messages.append({"role": "user", "content": f"【设计师】{body.text}"})
    return await _continue(svc, g, s)
