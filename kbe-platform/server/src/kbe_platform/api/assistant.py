"""Interactive assistant: chat that operates the user's CATIA (catia-mcp via the bridge), queries the knowledge
base and uses configured company MCP services. Tool calling is native or emulated (llm/tools.py), so it also
works with plain chat-completion endpoints (MaaS / local API)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..llm.tools import ToolDef, run_agent
from ..models import User
from ..nodes.mcp_client import McpError
from ..services import Services
from ..workflow.context import kb_tools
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


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    tools: list[str] | None = None  # catia-mcp tool names; default: DEFAULT_TOOLS


def _mcp_tool(t: dict[str, Any], call) -> ToolDef:
    async def handler(args: dict[str, Any]) -> Any:
        return await call(t["name"], args)

    return ToolDef(t["name"], t.get("description") or "", t.get("inputSchema") or {"type": "object", "properties": {}}, handler)


@router.post("/chat")
async def chat(
    body: ChatIn, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    profile = svc.llm.profile
    tools: list[ToolDef] = []
    conn = svc.hub.for_user(user.id)
    if conn and conn.mcp.ready.is_set():
        by_name = {t["name"]: t for t in conn.mcp.tools}

        async def catia_call(name: str, args: dict[str, Any]) -> Any:
            if conn.lock.locked():
                raise McpError(f"CATIA 正在执行任务 {conn.busy_task}，请稍后")
            async with conn.lock:
                return await conn.mcp.call_tool(name, args, timeout=300)

        tools += [_mcp_tool(by_name[n], catia_call) for n in (body.tools or DEFAULT_TOOLS) if n in by_name]
        tools = tools[: profile.max_tools_per_step]
    has_catia = bool(tools)
    tools += kb_tools(svc.kb, s, profile.rag_doc_k)
    for server, names in svc.external.assistant_tools():
        try:
            for t in await server.tools():
                if t["name"] in names:
                    tools.append(_mcp_tool(t, lambda n, a, srv=server: srv.call(n, a)))
        except Exception:  # noqa: BLE001 - an unavailable company service must not break the assistant
            continue
    sys_msg = prompts.load("assistant") + ("" if has_catia else "\n（当前没有连接执行节点，无法操作 CATIA，只能查询知识库。）")
    messages = [{"role": "system", "content": sys_msg}] + [m.model_dump() for m in body.messages]
    result = await run_agent(svc.llm, messages, tools, purpose="assistant", tracer=svc.tracer(None, "assistant"))
    return {"answer": result.answer, "steps": result.steps, "mode": "native" if profile.native_tools else "emulated"}
