"""Interactive assistant (CATIA console): chat that operates the user's CATIA (catia-mcp via the bridge), queries the
knowledge base and uses configured company MCP services. Tool calling is native or emulated (llm/tools.py), so it also
works with plain chat-completion endpoints (MaaS / local API).

Read-only CATIA tools run directly. Tools that change the model stop the agent loop and come back as ``pending``;
the page shows the plan, and only when the user clicks "执行" is the call sent again as ``confirmed``, run, and its
result handed back to the model so it can check it and continue."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..llm.tools import ToolDef, run_agent, validate_args
from ..models import User
from ..nodes.hub import NodeConnection
from ..nodes.mcp_client import McpError
from ..services import Services
from ..workflow.context import kb_tools
from .deps import current_user, get_session, get_svc

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

GROUP_LABELS = {
    "session": "会话",
    "documents": "文档",
    "measure": "测量",
    "assembly": "装配",
    "properties": "属性与材料",
    "parameters": "参数",
    "part": "零件设计",
    "sketch": "草图",
    "gsd": "线框与曲面",
    "view": "视图",
    "export": "导出",
    "drawing": "工程图",
    "batch": "批处理",
    "script": "宏",
}

# Tool sets offered on the page (a model only handles ~12 tools well at once: profile.max_tools_per_step).
PRESETS: list[dict[str, Any]] = [
    {
        "key": "inspect",
        "label": "查询与测量",
        "tools": [
            "catia_status",
            "catia_get_tree",
            "catia_list_documents",
            "catia_list_parameters",
            "catia_measure",
            "catia_measure_body",
            "catia_measure_distance",
            "catia_measure_angle",
            "catia_list_faces",
            "catia_list_edges",
            "catia_get_properties",
            "catia_screenshot",
        ],
    },
    {
        "key": "part",
        "label": "零件修改",
        "tools": [
            "catia_status",
            "catia_get_tree",
            "catia_list_parameters",
            "catia_set_parameter",
            "catia_measure_body",
            "catia_measure_distance",
            "catia_translate_body",
            "catia_rotate_body",
            "catia_gsd_translate",
            "catia_gsd_rotate",
            "catia_update",
            "catia_screenshot",
        ],
    },
    {
        "key": "assembly",
        "label": "装配与干涉",
        "tools": [
            "catia_status",
            "catia_list_components",
            "catia_check_interference",
            "catia_measure_components",
            "catia_measure_component",
            "catia_move_component",
            "catia_set_position",
            "catia_add_constraint",
            "catia_get_properties",
            "catia_set_properties",
            "catia_fit_all",
            "catia_screenshot",
        ],
    },
    {
        "key": "properties",
        "label": "属性与材料",
        "tools": [
            "catia_status",
            "catia_get_tree",
            "catia_get_properties",
            "catia_set_properties",
            "catia_apply_material",
            "catia_list_parameters",
            "catia_set_parameter",
            "catia_create_parameter",
            "catia_measure_body",
            "catia_save",
            "catia_screenshot",
        ],
    },
    {
        "key": "model",
        "label": "建模",
        "tools": [
            "catia_status",
            "catia_new_part",
            "catia_get_tree",
            "catia_create_sketch",
            "catia_pad",
            "catia_pocket",
            "catia_fillet",
            "catia_gsd_point",
            "catia_measure_body",
            "catia_update",
            "catia_batch",
            "catia_screenshot",
        ],
    },
]
DEFAULT_TOOLS: list[str] = PRESETS[0]["tools"]


def tool_info(t: dict[str, Any]) -> dict[str, Any]:
    """Group / tier of a catia-mcp tool from its _meta (catia-mcp >= this version) or its annotations."""
    meta = t.get("_meta") or {}
    ann = t.get("annotations") or {}
    tier = meta.get("catia-mcp/tier") or ("read" if ann.get("readOnlyHint") else "write")
    return {
        "name": t["name"],
        "title": ann.get("title") or t["name"].removeprefix("catia_").replace("_", " "),
        "description": (t.get("description") or "").strip().splitlines()[0] if t.get("description") else "",
        "group": meta.get("catia-mcp/group") or "other",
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
    tools: list[str] | None = None  # catia-mcp tool names; default: DEFAULT_TOOLS
    confirmed: Confirmed | None = None  # a pending call the user approved: run it first, then continue


def _mcp_tool(t: dict[str, Any], call, confirm: bool = False) -> ToolDef:
    async def handler(args: dict[str, Any]) -> Any:
        return await call(t["name"], args)

    schema = t.get("inputSchema") or {"type": "object", "properties": {}}
    return ToolDef(t["name"], t.get("description") or "", schema, handler, confirm=confirm)


def _ready(conn: NodeConnection | None) -> bool:
    return bool(conn and conn.mcp.ready.is_set())


def _node(conn: NodeConnection | None) -> dict[str, Any]:
    if conn is None:
        return {"connected": False, "ready": False}
    return {"connected": True, "ready": _ready(conn), "hostname": conn.hostname, "busy_task": conn.busy_task}


async def _call(conn: NodeConnection, name: str, args: dict[str, Any], images: list[dict[str, str]] | None = None) -> Any:
    if conn.lock.locked():
        raise McpError(f"CATIA 正在执行任务 {conn.busy_task}，请稍后")
    async with conn.lock:
        return await conn.mcp.call_tool(name, args, timeout=300, images=images)


@router.get("/tools")
async def list_tools(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    """CATIA tools of the user's node, grouped, plus the presets the page offers."""
    conn = svc.hub.for_user(user.id)
    infos = [tool_info(t) for t in conn.mcp.tools] if _ready(conn) else []
    available = {i["name"] for i in infos}
    order = list(GROUP_LABELS)
    groups: dict[str, list[dict[str, Any]]] = {}
    for i in infos:
        groups.setdefault(i["group"], []).append(i)
    return {
        "node": _node(conn),
        "limit": svc.llm.profile.max_tools_per_step,
        "groups": [
            {"group": g, "label": GROUP_LABELS.get(g, g), "tools": groups[g]}
            for g in sorted(groups, key=lambda g: order.index(g) if g in order else len(order))
        ],
        "presets": [{**p, "tools": [n for n in p["tools"] if n in available]} for p in PRESETS],
    }


@router.post("/status")
async def status(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    """Run catia_status on the user's node (read-only)."""
    conn = svc.hub.for_user(user.id)
    if not _ready(conn):
        return {"node": _node(conn), "catia": None}
    try:
        return {"node": _node(conn), "catia": await _call(conn, "catia_status", {})}
    except Exception as exc:  # noqa: BLE001 - shown on the page
        return {"node": _node(conn), "catia": None, "error": str(exc)}


def _text(result: Any, limit: int = 8000) -> str:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "...(已截断)"


@router.post("/chat")
async def chat(
    body: ChatIn, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    profile = svc.llm.profile
    tracer = svc.tracer(None, "assistant")
    images: list[dict[str, str]] = []
    catia: dict[str, ToolDef] = {}
    infos: dict[str, dict[str, Any]] = {}
    omitted: list[str] = []
    conn = svc.hub.for_user(user.id)
    if conn is not None and _ready(conn):
        by_name = {t["name"]: t for t in conn.mcp.tools}

        async def catia_call(name: str, args: dict[str, Any]) -> Any:
            return await _call(conn, name, args, images)

        wanted = [n for n in dict.fromkeys(body.tools or DEFAULT_TOOLS) if n in by_name]
        omitted = wanted[profile.max_tools_per_step :]
        for n in wanted[: profile.max_tools_per_step]:
            infos[n] = tool_info(by_name[n])
            catia[n] = _mcp_tool(by_name[n], catia_call, confirm=infos[n]["confirm"])
    tools: list[ToolDef] = list(catia.values()) + kb_tools(svc.kb, s, profile.rag_doc_k)
    for server, names in svc.external.assistant_tools():
        try:
            for t in await server.tools():
                if t["name"] in names:
                    tools.append(_mcp_tool(t, lambda n, a, srv=server: srv.call(n, a)))
        except Exception:  # noqa: BLE001 - an unavailable company service must not break the assistant
            continue
    sys_msg = prompts.load("assistant") + ("" if catia else "\n（当前没有连接执行节点，无法操作 CATIA，只能查询知识库。）")
    messages = [{"role": "system", "content": sys_msg}] + [m.model_dump() for m in body.messages]

    steps: list[dict[str, Any]] = []
    if body.confirmed:
        name, args = body.confirmed.tool, body.confirmed.args
        tool = catia.get(name)
        if tool is None:
            raise HTTPException(409, f"无法执行 {name}：执行节点未连接，或该工具不在当前选中的工具中")
        problems = validate_args(tool.parameters, args)
        if problems:
            raise HTTPException(422, "参数不合法：" + "；".join(problems))
        try:
            result, ok = await tool.handler(args), True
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

    result = await run_agent(svc.llm, messages, tools, purpose="assistant", tracer=tracer)
    steps += result.steps
    pending = None
    if result.pending:
        info = infos.get(result.pending["tool"], {})
        pending = {**result.pending, "title": info.get("title"), "group": info.get("group"), "tier": info.get("tier")}
    answer = result.answer or (f"准备执行 {pending['tool']}，请确认。" if pending else "")
    return {
        "answer": answer,
        "steps": steps,
        "pending": pending,
        "images": images,
        "omitted": omitted,
        "mode": "native" if profile.native_tools else "emulated",
    }
