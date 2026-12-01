from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ToolRelease
from . import serializers as ser
from .deps import get_session

router = APIRouter(prefix="/api/releases", tags=["releases"])


@router.get("")
async def list_releases(s: AsyncSession = Depends(get_session), requirement_id: int | None = None):
    q = select(ToolRelease).order_by(ToolRelease.id.desc())
    if requirement_id:
        q = q.where(ToolRelease.requirement_id == requirement_id)
    return [ser.release(r) for r in (await s.execute(q)).scalars()]


@router.get("/{rid}/files/{fname}")
async def download(rid: int, fname: str, s: AsyncSession = Depends(get_session)):
    r = await s.get(ToolRelease, rid)
    if r is None or fname not in r.files:
        raise HTTPException(404)
    path = Path(r.files[fname])
    if not path.exists():
        raise HTTPException(410, "file missing on server")
    return FileResponse(path, filename=fname)
