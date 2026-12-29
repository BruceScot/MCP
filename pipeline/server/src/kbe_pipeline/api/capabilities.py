"""Capability requests (missing catia-mcp functions) and in-platform notifications."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from kbe_platform.interface import Services, can, current_user, get_session, get_svc, require
from kbe_shared.models import CapabilityRequest, Notification, User, utcnow
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import capabilities
from ..workflow import actions

router = APIRouter(prefix="/api", tags=["capabilities"])


async def _users(s: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = (await s.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    return {u.id: u.display_name or u.username for u in rows}


def _out(r: CapabilityRequest, names: dict[int, str], available: set[str]) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "description": r.description,
        "source": r.source,
        "status": r.status,
        "requested_by": names.get(r.requested_by, str(r.requested_by)),
        "task_id": r.task_id,
        "created_at": r.created_at.isoformat(),
        "details": r.details,
        "requesters": [{**x, "user": names.get(x.get("user_id"), str(x.get("user_id")))} for x in (r.requesters or [])],
        "tool_names": r.tool_names,
        "requirement_id": (r.details or {}).get("requirement_id"),
        "develop_task_id": (r.details or {}).get("develop_task_id"),
        "tools_online": [t for t in r.tool_names if t in available],
        "admin_note": r.admin_note,
        "resolved_by": names.get(r.resolved_by) if r.resolved_by else None,
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
    }


@router.get("/capabilities")
async def list_requests(
    s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """Administrators see every request; a designer sees the ones they filed or joined."""
    rows = (await s.execute(select(CapabilityRequest).order_by(CapabilityRequest.id.desc()))).scalars().all()
    admin = can(user, svc, "capabilities.manage")
    if not admin:
        rows = [r for r in rows if r.requested_by == user.id or any(x.get("user_id") == user.id for x in r.requesters)]
    ids = {r.requested_by for r in rows} | {r.resolved_by for r in rows if r.resolved_by}
    ids |= {x.get("user_id") for r in rows for x in r.requesters}
    names = await _users(s, ids)
    available = {t["name"] for c in svc.hub.conns.values() if c.mcp.ready.is_set() for t in c.mcp.tools}
    return {"admin": admin, "requests": [_out(r, names, available) for r in rows]}


class Decision(BaseModel):
    action: Literal["accept", "publish", "reject", "reopen"]
    tool_names: list[str] = Field(default_factory=list)
    note: str = ""


@router.post("/capabilities/{rid}")
async def decide(
    rid: int,
    body: Decision,
    s: AsyncSession = Depends(get_session),
    admin: User = Depends(require("capabilities.manage")),
    svc: Services = Depends(get_svc),
):
    req = await s.get(CapabilityRequest, rid)
    if req is None:
        raise HTTPException(404, "没有这个需求")
    tools = [t.strip() for t in body.tool_names if t.strip()]
    if body.action == "accept":
        if not tools:
            raise HTTPException(422, "请填写将提供这项能力的 catia-mcp 工具名")
        req.status, req.tool_names, req.admin_note = "accepted", tools, body.note or req.admin_note
        await s.flush()
        # already on a connected node (e.g. published before accepting): publish now
        online = {t["name"] for c in svc.hub.conns.values() if c.mcp.ready.is_set() for t in c.mcp.tools}
        if set(tools) <= online:
            await capabilities.publish(s, req, admin.id, tools, req.admin_note)
    elif body.action == "publish":
        await capabilities.publish(s, req, admin.id, tools, body.note)
    elif body.action == "reject":
        await capabilities.reject(s, req, admin.id, body.note)
    else:
        req.status, req.resolved_by, req.resolved_at = "open", None, None
    await s.commit()
    return {"ok": True, "status": req.status}


@router.post("/capabilities/{rid}/develop")
async def develop(
    rid: int,
    s: AsyncSession = Depends(get_session),
    admin: User = Depends(require("capabilities.manage")),
    svc: Services = Depends(get_svc),
):
    """Turn a request into a requirement for a catia-mcp tool (language mcppy): it goes through the usual pipeline,
    and once the reviewed tool is built and on the nodes, the request is published and the waiting tasks go on."""
    req = await s.get(CapabilityRequest, rid)
    if req is None:
        raise HTTPException(404, "没有这个需求")
    if (req.details or {}).get("requirement_id"):
        raise HTTPException(409, f"已经转为开发需求 #{req.details['requirement_id']}")
    if req.status not in capabilities.OPEN:
        raise HTTPException(409, "只有未完成的能力需求可以转为开发需求")
    lines = [req.description]
    reason = (req.details or {}).get("reason")
    if reason:
        lines.append(f"提出原因：{reason}")
    if req.task_id:
        lines.append(f"来源：任务 #{req.task_id}（{(req.details or {}).get('requirement', '')}）")
    r, task = await actions.create_requirement(
        s, admin, f"catia-mcp 工具：{req.title}"[:300], "\n".join(lines), "mcppy", capability_request_id=req.id
    )
    req.details = {**(req.details or {}), "requirement_id": r.id, "develop_task_id": task.id}
    req.admin_note = req.admin_note or f"已转为 MCP 开发需求 #{r.id}，评审后由管理员构建发布"
    await s.commit()
    svc.extras["engine"].wake()
    return {"requirement_id": r.id, "task_id": task.id}


@router.get("/notifications")
async def notifications(
    s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    cond = capabilities.visible_to(user.id, can(user, svc, "capabilities.manage"))
    rows = (await s.execute(select(Notification).where(cond).order_by(Notification.id.desc()).limit(100))).scalars().all()
    unread = (
        await s.execute(select(func.count()).select_from(Notification).where(cond, Notification.read_at.is_(None)))
    ).scalar()
    return {
        "unread": unread,
        "items": [
            {
                "id": n.id,
                "kind": n.kind,
                "title": n.title,
                "body": n.body,
                "link": n.link,
                "created_at": n.created_at.isoformat(),
                "read": n.read_at is not None,
                "for_admins": n.user_id is None,
            }
            for n in rows
        ],
    }


class ReadIn(BaseModel):
    ids: list[int] | None = None  # None: all


@router.post("/notifications/read")
async def mark_read(
    body: ReadIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    cond = [capabilities.visible_to(user.id, can(user, svc, "capabilities.manage")), Notification.read_at.is_(None)]
    if body.ids is not None:
        cond.append(Notification.id.in_(body.ids))
    await s.execute(update(Notification).where(*cond).values(read_at=utcnow()))
    await s.commit()
    return {"ok": True}
