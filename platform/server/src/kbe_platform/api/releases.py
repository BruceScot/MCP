"""Tool library: published KBE tools. Everybody signed in can see them and run the C# / VB.NET ones on their own
CATIA; only admins can download the files (source code, programs, README).

Every publish of a requirement is a version; one of them is the current version (the newest, unless an admin
rolled back). Users run the current version; admins can run, download and switch to any version."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from kbe_shared import serializers as ser
from kbe_shared.models import Requirement, ToolRelease, User
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..plugin import ManualRunError
from ..services import Services
from .deps import can, current_user, get_session, get_svc, require

router = APIRouter(prefix="/api/releases", tags=["releases"])


@router.get("")
async def list_releases(
    s: AsyncSession = Depends(get_session),
    requirement_id: int | None = None,
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    q = select(ToolRelease).order_by(ToolRelease.id.desc())
    if requirement_id:
        q = q.where(ToolRelease.requirement_id == requirement_id)
    rows = (await s.execute(q)).scalars().all()
    ids = {x.requirement_id for x in rows}
    reqs = {r.id: r for r in (await s.execute(select(Requirement).where(Requirement.id.in_(ids)))).scalars()}
    current: dict[int, int] = {}  # requirement -> current release (the newest when none was set)
    for r in rows:
        current[r.requirement_id] = max(current.get(r.requirement_id, 0), r.id)
    current |= {i: r.current_release_id for i, r in reqs.items() if r.current_release_id is not None}
    names = await ser.user_names(s, [r.released_by for r in rows])
    admin = can(user, svc, "releases.manage")
    out = []
    for r in rows:
        req = reqs.get(r.requirement_id)
        stack, runnable = svc.plugin.language(req.language) if req else ("", False)
        item = release(r, req, names, stack)
        item["runnable"] = runnable
        item["current"] = r.id == current.get(r.requirement_id)
        if not admin:
            item["files"] = []  # downloads are for admins only
        out.append(item)
    return out


@router.get("/{rid}/files/{fname}")
async def download(rid: int, fname: str, s: AsyncSession = Depends(get_session), _: User = Depends(require("releases.manage"))):
    r = await s.get(ToolRelease, rid)
    if r is None or fname not in r.files:
        raise HTTPException(404)
    path = Path(r.files[fname])
    if not path.exists():
        raise HTTPException(410, "file missing on server")
    return FileResponse(path, filename=fname)


@router.post("/{rid}/run")
async def run(
    rid: int, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """Start the tool on the caller's own PC (their KBE Bridge and CATIA); its dialog opens in front of CATIA."""
    r = await s.get(ToolRelease, rid)
    if r is None:
        raise HTTPException(404, "没有这个工具")
    if not can(user, svc, "releases.manage") and r.id != await _current_id(s, r.requirement_id):
        raise HTTPException(403, "只能运行工具的当前版本")
    try:
        return await svc.plugin.run_release(svc, s, r, user)
    except ManualRunError as exc:
        raise HTTPException(409, str(exc)) from exc


async def _current_id(s: AsyncSession, requirement_id: int) -> int | None:
    req = await s.get(Requirement, requirement_id)
    if req is not None and req.current_release_id is not None:
        return req.current_release_id
    q = select(func.max(ToolRelease.id)).where(ToolRelease.requirement_id == requirement_id)
    return (await s.execute(q)).scalar_one()


@router.post("/{rid}/current")
async def make_current(rid: int, s: AsyncSession = Depends(get_session), _: User = Depends(require("releases.manage"))):
    """Admins: make this version the one users run (e.g. roll back to an earlier version)."""
    r = await s.get(ToolRelease, rid)
    if r is None:
        raise HTTPException(404, "没有这个工具")
    req = await s.get(Requirement, r.requirement_id)
    req.current_release_id = r.id
    await s.commit()
    return {"ok": True, "current": r.id, "version": r.version}


def release(
    r: ToolRelease, req: Requirement | None = None, names: dict[int, str] | None = None, stack: str = ""
) -> dict[str, Any]:
    return {
        "id": r.id,
        "requirement_id": r.requirement_id,
        "title": req.title if req else "",
        "language": req.language if req else "",
        "stack": stack,
        "released_by_name": (names or {}).get(r.released_by, ""),
        "task_id": r.task_id,
        "name": r.name,
        "version": r.version,
        "notes": r.notes or "",
        "files": sorted(r.files),
        "released_by": r.released_by,
        "created_at": ser.dt(r.created_at),
        "updated_at": ser.dt(r.updated_at or r.created_at),
    }
