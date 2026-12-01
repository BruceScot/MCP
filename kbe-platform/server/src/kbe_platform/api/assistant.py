"""Interactive assistant: chat that operates the user's CATIA through catia-mcp (via the bridge) and queries the KB."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..models import User
from ..nodes.mcp_client import McpError
from ..services import Services
from .deps import current_user, get_session, get_svc

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

DEFAULT_TOOLS = [
    "catia_status",
    "catia_get_tree",
    "catia_list_parameters",
    "catia_set_parameter",
    "catia_measure_body",
    "catia_measure_distance",
    "catia_list_documents",
    "catia_new_part",
    "catia_create_sketch",
    "catia_pad",
    "catia_gsd_point",
    "catia_update",
    "catia_batch",
]
LOCAL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "kb_search",
            "description": "检索 KBE 知识库（API 文档、函数库、设计规范、案例、修复经验）",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "kinds": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["api", "doc", "funclib", "case", "errorfix", "rule", "code"]},
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kb_api",
            "description": "精确查询 CATIA API：接口名（列出全部成员）或 接口.成员 / 成员名",
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        },
    },
]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    tools: list[str] | None = None  # catia-mcp tool names; default: DEFAULT_TOOLS


def _openai_tool(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": (t.get("description") or "")[:1000],
            "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
        },
    }


@router.post("/chat")
async def chat(
    body: ChatIn, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    profile = svc.llm.profile
    if not profile.native_tools:
        raise HTTPException(400, "当前模型档案不支持原生工具调用（native_tools=false），交互助手不可用")
    conn = svc.hub.for_user(user.id)
    wanted = body.tools or DEFAULT_TOOLS
    catia_tools = []
    if conn and conn.mcp.ready.is_set():
        by_name = {t["name"]: t for t in conn.mcp.tools}
        catia_tools = [_openai_tool(by_name[n]) for n in wanted if n in by_name][: profile.max_tools_per_step]
    tools = catia_tools + LOCAL_TOOLS
    trace = svc.tracer(None, "assistant")
    sys_msg = prompts.load("assistant") + ("" if catia_tools else "\n（当前没有连接执行节点，无法操作 CATIA，只能查询知识库。）")
    messages: list[dict[str, Any]] = [{"role": "system", "content": sys_msg}] + [m.model_dump() for m in body.messages]
    steps: list[dict[str, Any]] = []
    for _ in range(profile.assistant_max_steps):
        msg = await svc.llm.chat(messages, purpose="assistant", tools=tools, tracer=trace)
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
        if not calls:
            return {"answer": msg.get("content") or "", "steps": steps}
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            ok, result = True, None
            try:
                if name == "kb_search":
                    hits = await svc.kb.search(s, args.get("query", ""), args.get("kinds"), profile.rag_doc_k)
                    result = [{"title": h.title, "text": h.text[:1500]} for h in hits]
                elif name == "kb_api":
                    mems = await svc.kb.lookup_api(s, [args.get("name", "")])
                    if not mems:
                        mems = await svc.kb.interface_members(s, args.get("name", ""))
                    result = [m.signature for m in mems[:60]]
                elif conn and any(t["function"]["name"] == name for t in catia_tools):
                    if conn.lock.locked():
                        raise McpError(f"CATIA 正在执行任务 {conn.busy_task}，请稍后")
                    async with conn.lock:
                        result = await conn.mcp.call_tool(name, args, timeout=300)
                else:
                    raise McpError(f"工具 {name} 不可用")
            except McpError as exc:
                ok, result = False, {"error": str(exc)}
            await trace({"kind": "tool", "name": name, "ok": ok, "input": args, "output": result})
            text = json.dumps(result, ensure_ascii=False, default=str)
            steps.append({"tool": name, "args": args, "ok": ok, "result": text[:2000]})
            messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": text[:8000]})
    return {"answer": "（已达到单次对话的工具调用上限，请缩小问题范围后继续）", "steps": steps}
