from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Requirement, Task, User
from ..services import Services
from ..workflow import actions
from . import serializers as ser
from .deps import current_user, get_session, get_svc

router = APIRouter(prefix="/api/requirements", tags=["requirements"])


class RequirementIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=50000)
    language: Literal["catscript", "vba", "csharp", "vbnet", "tcjava", "mcppy", "pyauto"] = "catscript"
    manual_ops: bool = False  # ask the model how it is done by hand before 选型 (off by default)


@router.post("")
async def create(
    body: RequirementIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    req, task = await actions.create_requirement(s, user, body.title, body.description, body.language, manual_ops=body.manual_ops)
    await s.commit()
    svc.extras["engine"].wake()
    return {"requirement": ser.requirement(req), "task": ser.task_brief(task)}


@router.get("")
async def list_requirements(s: AsyncSession = Depends(get_session), limit: int = 100, offset: int = 0):
    reqs = (await s.execute(select(Requirement).order_by(Requirement.id.desc()).limit(limit).offset(offset))).scalars().all()
    tasks = (await s.execute(select(Task).where(Task.requirement_id.in_([r.id for r in reqs])))).scalars().all()
    by_req: dict[int, list[Task]] = {}
    for t in tasks:
        by_req.setdefault(t.requirement_id, []).append(t)
    names = await ser.user_names(s, [r.created_by for r in reqs] + [t.owner_id for t in tasks])
    return [ser.requirement(r, sorted(by_req.get(r.id, []), key=lambda t: t.id), names) for r in reqs]


@router.get("/{rid}")
async def get(rid: int, s: AsyncSession = Depends(get_session)):
    r = await s.get(Requirement, rid)
    if r is None:
        raise HTTPException(404)
    tasks = (await s.execute(select(Task).where(Task.requirement_id == rid).order_by(Task.id))).scalars().all()
    return ser.requirement(r, list(tasks))


@router.post("/{rid}/tasks")
async def new_task(
    rid: int, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """Start a new pipeline run for an existing requirement."""
    r = await s.get(Requirement, rid)
    if r is None:
        raise HTTPException(404)
    last = (await s.execute(select(Task).where(Task.requirement_id == rid).order_by(Task.id.desc()).limit(1))).scalar()
    on = bool(last and (last.context or {}).get("manual_ops_on"))  # a new run keeps the submission's choice
    t = Task(
        requirement_id=rid, owner_id=user.id, stage="spec", status="queued", context=actions.new_task_context(r.language, on)
    )
    s.add(t)
    await s.commit()
    svc.extras["engine"].wake()
    return ser.task_brief(t)
