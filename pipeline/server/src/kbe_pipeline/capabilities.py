"""Missing catia-mcp capabilities: requests to the administrators and in-platform notifications.

When a task or the assistant needs something catia-mcp cannot do, the work stops with a reason and a request is
filed here (who, when, what for). Administrators see it on the "能力需求" page, accept it with the name(s) of the
catia-mcp tool(s) that will provide it, and publish. A request is marked published, and every requester notified,
either by the administrator or automatically when a node connects whose catia-mcp offers all of those tools.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from kbe_platform.interface import ToolCatalog, describe
from kbe_shared.models import CapabilityRequest, Notification, Task, User, utcnow
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import prompts

log = logging.getLogger("kbe.capabilities")

OPEN = ("open", "accepted")


class CapabilityMatch(BaseModel):
    covered: bool = Field(description="现有工具（单个或组合）能否满足这项需求")
    tools: list[str] = Field(default_factory=list, description="能满足需求的工具名")
    how: str = Field("", description="怎么调用这些工具、取结果中的哪个字段")


async def check_existing(
    llm: Any, catalog: ToolCatalog, title: str, description: str, tier: str | None = None, tracer: Any = None
) -> CapabilityMatch | None:
    """Before filing a request: does an existing tool already do it? A model saying "no tool can do this" is
    often a language / wording mismatch (Chinese need, English tool text). Returns the match, or None (missing)."""
    candidates = catalog.search(f"{title}\n{description}", k=8, tier=tier)
    if not candidates:
        return None
    user = prompts.render("capability_check", need=f"{title}\n{description}", tools="\n".join(describe(t) for t in candidates))
    m = await llm.structured([{"role": "user", "content": user}], CapabilityMatch, purpose="capability_check", tracer=tracer)
    names = {t["name"] for t in candidates}
    m.tools = [t for t in m.tools if t in names]
    return m if m.covered and m.tools else None


def _stamp(at: datetime) -> str:
    return at.astimezone().strftime("%Y-%m-%d %H:%M")


async def _name(s: AsyncSession, user_id: int | None) -> str:
    user = await s.get(User, user_id) if user_id else None
    return (user.display_name or user.username) if user else "系统"


def _where(task_id: int | None) -> str:
    return f"任务 #{task_id}" if task_id else "设计助手"


async def file_request(
    s: AsyncSession,
    *,
    title: str,
    description: str,
    source: str,
    user_id: int,
    task_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> CapabilityRequest:
    """File a request (or join an open one with the same title) and notify the administrators."""
    title = title.strip()[:300] or "未命名的 CATIA 能力"
    same = (await s.execute(select(CapabilityRequest).where(CapabilityRequest.status.in_(OPEN)))).scalars().all()
    existing = next((r for r in same if r.title.strip().lower() == title.lower()), None)
    now = utcnow()
    who = await _name(s, user_id)
    if existing is not None:
        if existing.requested_by != user_id or existing.task_id != task_id:
            seen = {(r.get("user_id"), r.get("task_id")) for r in existing.requesters}
            if (user_id, task_id) not in seen:
                existing.requesters = [*existing.requesters, {"user_id": user_id, "task_id": task_id, "at": now.isoformat()}]
                s.add(_admin_note(existing, f"{who} 也需要这项能力（{_where(task_id)}，{_stamp(now)}）"))
        await s.flush()
        return existing
    req = CapabilityRequest(
        title=title,
        description=description.strip(),
        source=source,
        requested_by=user_id,
        task_id=task_id,
        details=details or {},
        requesters=[],
        tool_names=[],
    )
    s.add(req)
    await s.flush()
    s.add(_admin_note(req, f"需求人：{who}（{_where(task_id)}），时间：{_stamp(now)}\n\n{req.description}"))
    await s.flush()
    log.info("capability request #%s filed by %s: %s", req.id, who, title)
    return req


def _admin_note(req: CapabilityRequest, body: str) -> Notification:
    return Notification(
        user_id=None,
        kind="capability_request",
        title=f"CATIA 能力需求 #{req.id}：{req.title}",
        body=body,
        link=f"/capabilities?id={req.id}",
    )


def _requesters(req: CapabilityRequest) -> list[tuple[int, int | None]]:
    out = [(req.requested_by, req.task_id)]
    for r in req.requesters or []:
        if (r.get("user_id"), r.get("task_id")) not in out:
            out.append((r.get("user_id"), r.get("task_id")))
    return out


async def resume_tasks(s: AsyncSession, req: CapabilityRequest) -> set[int]:
    """Tasks stopped for this request go on from where they stopped once all their requests are published."""
    resumed = set()
    for _, task_id in _requesters(req):
        task = await s.get(Task, task_id) if task_id else None
        blocker = (task.context or {}).get("blocker") or {} if task is not None else {}
        if task is None or task.status != "needs_human" or req.id not in blocker.get("requests", []):
            continue
        others = [await s.get(CapabilityRequest, i) for i in blocker["requests"] if i != req.id]
        if all(o is None or o.status == "published" for o in others):
            task.context = {k: v for k, v in task.context.items() if k not in ("blocker", "capability_rechecked")}
            task.stage = blocker.get("stage") or task.stage
            task.status, task.message, task.updated_at = "queued", f"能力需求 #{req.id} 已发布，继续", utcnow()
            resumed.add(task_id)
    return resumed


async def _notify_requesters(s: AsyncSession, req: CapabilityRequest, kind: str, title: str, body: str) -> None:
    resumed = await resume_tasks(s, req) if kind == "capability_published" else set()
    for user_id, task_id in _requesters(req):
        if task_id in resumed:
            how = "任务已自动继续。"
        else:
            how = "请打开任务点“重试”继续。" if task_id else "可以回到设计助手重新提问。"
        s.add(
            Notification(
                user_id=user_id,
                kind=kind,
                title=title,
                body=body + ("\n\n" + how if kind == "capability_published" else ""),
                link=f"/tasks/{task_id}" if task_id else "/assistant",
            )
        )


async def publish(s: AsyncSession, req: CapabilityRequest, by: int | None, tool_names: list[str], note: str = "") -> None:
    req.status = "published"
    req.tool_names = tool_names or req.tool_names
    req.admin_note = note or req.admin_note
    req.resolved_by, req.resolved_at = by, utcnow()
    tools = "、".join(req.tool_names) or "（未注明）"
    body = f"管理员已发布 catia-mcp 新功能：{tools}。" + (f"\n说明：{req.admin_note}" if req.admin_note else "")
    await _notify_requesters(s, req, "capability_published", f"能力需求 #{req.id} 已发布：{req.title}", body)
    await s.flush()


async def reject(s: AsyncSession, req: CapabilityRequest, by: int, note: str) -> None:
    req.status = "rejected"
    req.admin_note = note
    req.resolved_by, req.resolved_at = by, utcnow()
    body = f"管理员不提供这项功能。{('理由：' + note + '。') if note else ''}请人工处理相关任务。"
    await _notify_requesters(s, req, "capability_rejected", f"能力需求 #{req.id} 未被采纳：{req.title}", body)
    await s.flush()


async def on_node_tools(sm: async_sessionmaker[AsyncSession], tools: list[dict[str, Any]] | list[str]) -> int:
    """A node's catia-mcp (re)started with these tools: publish accepted requests they now satisfy."""
    available = {t if isinstance(t, str) else t["name"] for t in tools}
    n = 0
    async with sm() as s:
        accepted = (await s.execute(select(CapabilityRequest).where(CapabilityRequest.status == "accepted"))).scalars().all()
        for req in accepted:
            if req.tool_names and set(req.tool_names) <= available:
                await publish(s, req, None, req.tool_names, req.admin_note)
                n += 1
        await s.commit()
    return n


def visible_to(user_id: int, admin: bool):
    """Notification filter: the user's own, plus the administrators' shared ones for an administrator."""
    return or_(Notification.user_id == user_id, Notification.user_id.is_(None)) if admin else Notification.user_id == user_id
