from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from kbe_platform.interface import Services, client_ip, current_user, get_session, get_svc
from kbe_shared import serializers as shared_ser
from kbe_shared.models import Node, Requirement, Task, TestRun, User
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..workflow import actions
from . import serializers as ser

router = APIRouter(prefix="/api/requirements", tags=["requirements"])


class RequirementIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=50000)
    language: Literal["catscript", "vba", "csharp", "vbnet", "tcjava", "mcppy", "pyauto"] = "catscript"
    manual_ops: bool = False  # ask the model how it is done by hand before 选型 (off by default)
    ref_tools: list[int] = Field(default_factory=list, max_length=5)  # published tools to reuse (requirement ids)


@router.post("")
async def create(
    body: RequirementIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    req, task = await actions.create_requirement(
        s, user, body.title, body.description, body.language, manual_ops=body.manual_ops, ref_tools=body.ref_tools
    )
    await s.commit()
    svc.extras["engine"].wake()
    return {"requirement": ser.requirement(req), "task": ser.task_brief(task)}


@router.get("")
async def list_requirements(
    request: Request,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    limit: int = 100,
    offset: int = 0,
):
    reqs = (await s.execute(select(Requirement).order_by(Requirement.id.desc()).limit(limit).offset(offset))).scalars().all()
    tasks = (await s.execute(select(Task).where(Task.requirement_id.in_([r.id for r in reqs])))).scalars().all()
    by_req: dict[int, list[Task]] = {}
    for t in tasks:
        by_req.setdefault(t.requirement_id, []).append(t)
    names = await shared_ser.user_names(s, [r.created_by for r in reqs] + [t.owner_id for t in tasks])
    places = await _task_nodes(s, tasks, user, client_ip(request.headers, request.client))
    return [ser.requirement(r, sorted(by_req.get(r.id, []), key=lambda t: t.id), names, places) for r in reqs]


async def _task_nodes(s: AsyncSession, tasks: list[Task], user: User, ip: str) -> dict[int, dict]:
    """Per task: the computer (Bridge) that ran its last test, and whether it is the browser's computer - the
    user's Bridge connects from the same address as their browser (designer 12-23: "我的任务" = user + this PC).
    A task not tested yet counts as here when it is the user's and one of their Bridges is on this computer."""
    ids = [t.id for t in tasks]
    last: dict[int, int] = {}
    if ids:
        rows = await s.execute(
            select(TestRun.task_id, TestRun.node_id)
            .where(TestRun.task_id.in_(ids), TestRun.node_id.is_not(None))
            .order_by(TestRun.id)
        )
        last = {tid: nid for tid, nid in rows.all()}
    nodes = {n.id: n for n in (await s.execute(select(Node).where(Node.id.in_(set(last.values()))))).scalars()} if last else {}
    here = set((await s.execute(select(Node.id).where(Node.user_id == user.id, Node.ip == ip))).scalars()) if ip else set()
    out = {}
    for t in tasks:
        nid = last.get(t.id)
        on_here = (nid in here) if nid else bool(here)
        out[t.id] = {"node_host": nodes[nid].hostname if nid in nodes else "", "here": t.owner_id == user.id and on_here}
    return out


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
    old = (last.context or {}) if last else {}  # a new run keeps the submission's choices
    ctx = actions.new_task_context(r.language, bool(old.get("manual_ops_on")), old.get("ref_tools"))
    t = Task(requirement_id=rid, owner_id=user.id, stage="spec", status="queued", context=ctx)
    s.add(t)
    await s.commit()
    svc.extras["engine"].wake()
    return ser.task_brief(t)
