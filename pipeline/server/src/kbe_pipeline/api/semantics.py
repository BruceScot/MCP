"""Semantic review: where meaning got lost between Chinese wording and what the platform offers (docs/SEMANTICS.md).

Collected for an administrator to look at weekly and turn into glossary terms or catia-mcp descriptions:
- a model said a capability was missing but an existing tool covered it (test design / assistant);
- the assistant had to search for a tool that was not offered for the question;
- acceptance criteria no assertion covered;
- repairs escalated to the premium model;
- capability requests filed.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends
from kbe_platform.interface import get_session, require
from kbe_shared.models import CapabilityRequest, Requirement, Task, TraceEvent, User, utcnow
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/semantics", tags=["semantics"])


@router.get("/review")
async def review(
    days: int = 7, s: AsyncSession = Depends(get_session), _: User = Depends(require("semantics.view"))
) -> dict[str, Any]:
    since = utcnow() - timedelta(days=max(1, min(days, 90)))
    events = (
        (
            await s.execute(
                select(TraceEvent)
                .where(
                    TraceEvent.created_at >= since,
                    or_(
                        TraceEvent.name.in_(("capability_check", "escalation", "catia_find_tools")),
                        TraceEvent.name == "request_catia_capability",
                    ),
                    TraceEvent.kind.in_(("info", "tool")),
                )
                .order_by(TraceEvent.id.desc())
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    rechecked, searched, escalated = [], [], []
    for e in events:
        at = e.created_at.isoformat()
        if e.name == "capability_check":  # test design: claimed missing, existing tools cover it
            for c in e.output or []:
                rechecked.append({"at": at, "task_id": e.task_id, "where": "测试设计", **_match(c)})
        elif e.name == "request_catia_capability" and isinstance(e.output, dict) and e.output.get("covered"):
            need = e.input or {}
            item = {"need": need.get("title", ""), "detail": need.get("description", "")}
            item |= {"tools": e.output.get("tools", []), "how": e.output.get("how", "")}
            rechecked.append({"at": at, "task_id": None, "where": "设计助手", **item})
        elif e.name == "catia_find_tools":
            found = (e.output or {}).get("tools") if isinstance(e.output, dict) else None
            names = [ln.split("（")[0].removeprefix("- ") for ln in str(found or "").splitlines() if ln.startswith("- ")]
            searched.append({"at": at, "query": (e.input or {}).get("query", ""), "found": names})
        elif e.name == "escalation":
            escalated.append({"at": at, "task_id": e.task_id, **(e.output or {})})

    uncovered = []
    rows = await s.execute(select(Task, Requirement).join(Requirement).where(Task.updated_at >= since).order_by(Task.id.desc()))
    for task, req in rows.all():
        ts = (task.context or {}).get("test_spec") or {}
        acceptance = ((task.context or {}).get("spec") or {}).get("acceptance") or []
        # criteria left to the reviewer: no assertion, or no way to check them automatically
        manual = [
            acceptance[n - 1] if 0 < n <= len(acceptance) else m.get("how", "")
            for m in ts.get("manual_checks") or []
            for n in m.get("criteria") or [0]
        ]
        missing = list(dict.fromkeys([*(ts.get("uncovered_criteria") or []), *manual]))
        if missing:
            uncovered.append({"task_id": task.id, "title": req.title, "criteria": missing})

    q = select(CapabilityRequest).where(CapabilityRequest.created_at >= since).order_by(CapabilityRequest.id.desc())
    reqs = (await s.execute(q)).scalars().all()
    requests = [{"id": r.id, "title": r.title, "status": r.status, "at": r.created_at.isoformat()} for r in reqs]
    return {
        "days": days,
        "rechecked": rechecked,
        "searched": searched,
        "uncovered": uncovered,
        "escalated": escalated,
        "requests": requests,
    }


def _match(c: dict[str, Any]) -> dict[str, Any]:
    return {"need": c.get("need", ""), "detail": "", "tools": c.get("tools", []), "how": c.get("how", "")}
