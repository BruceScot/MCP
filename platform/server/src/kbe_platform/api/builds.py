"""Admins build and release the programs of the users' PCs from the web (nodes/builds.py)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from kbe_shared import serializers as ser
from kbe_shared.models import BridgePackage, McpPackage, User
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..nodes import builds, updates
from ..services import Services
from .deps import get_session, get_svc, require

router = APIRouter(prefix="/api", tags=["builds"])


def builder(svc: Services) -> builds.Builder:
    if "builds" not in svc.extras:
        svc.extras["builds"] = builds.Builder(svc)
    return svc.extras["builds"]


@router.get("/builds")
async def overview(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _: User = Depends(require("programs.publish"))
):
    src = builds.source_dir(svc.settings)
    bridge = await updates.current_bridge(s)
    mcp = (
        (await s.execute(select(McpPackage).where(McpPackage.published_at.is_not(None)).order_by(McpPackage.published_at.desc())))
        .scalars()
        .first()
    )
    bridge_pkgs = (await s.execute(select(BridgePackage).order_by(BridgePackage.id.desc()).limit(10))).scalars().all()
    b = builder(svc)
    return {
        "bridge": {
            "current": bridge.version if bridge else None,
            "next_version": builds.bump(bridge.version if bridge else None, builds.source_version(builds.BRIDGE_INIT)),
            "blocked": builds.can_build("bridge", src),
            "packages": [
                {
                    "id": p.id,
                    "version": p.version,
                    "size": p.size,
                    "note": p.note,
                    "python": (p.manifest or {}).get("python"),
                    "created_at": ser.dt(p.created_at),
                    "published_at": ser.dt(p.published_at),
                    "current": bridge is not None and p.id == bridge.id,
                }
                for p in bridge_pkgs
            ],
        },
        "mcp": {
            "current": mcp.version if mcp else None,
            "next_version": builds.bump(mcp.version if mcp else None, builds.base_version(src) if src else "0.1.0"),
            "blocked": builds.can_build("mcp", src),
            "compiler": builds.compiler_available(),
        },
        "running": (r.view() if (r := b.running()) else None),
        "builds": [x.view() for x in reversed(b.builds)],
    }


class BuildIn(BaseModel):
    what: str
    version: str
    with_python: bool = False  # bridge: embedded Python + pywin32 for Python KBE tools
    source: bool = False  # catia-mcp: source package (no compiler; tests and pilots only)


@router.post("/builds")
async def start(body: BuildIn, svc: Services = Depends(get_svc), admin: User = Depends(require("programs.publish"))):
    if body.what not in builds.WHAT:
        raise HTTPException(422, "只能打包 bridge 或 mcp")
    if not builds.VERSION.match(body.version.strip()):
        raise HTTPException(422, "版本号写成 1.2.3 这样的数字")
    src = builds.source_dir(svc.settings)
    if why := builds.can_build(body.what, src):
        raise HTTPException(409, why)
    b = builder(svc)
    if (r := b.running()) is not None:
        raise HTTPException(409, f"正在打包 {r.view()['label']} {r.version}，完成后再试")
    options = {"with_python": body.with_python} if body.what == "bridge" else {"source": body.source}
    job = b.start(body.what, body.version.strip(), options, admin.id, admin.display_name or admin.username, src)  # type: ignore[arg-type]
    return job.view()


@router.get("/builds/{bid}/log")
async def build_log(bid: int, svc: Services = Depends(get_svc), _: User = Depends(require("programs.publish"))):
    return PlainTextResponse(builder(svc).log_text(bid))


@router.post("/bridge-packages/{pid}/publish")
async def publish_bridge(pid: int, s: AsyncSession = Depends(get_session), _: User = Depends(require("programs.publish"))):
    """Release an earlier KBE Bridge package again (e.g. go back after a bad one)."""
    pkg = await s.get(BridgePackage, pid)
    if pkg is None:
        raise HTTPException(404, "没有这个安装包")
    await updates.publish_bridge(s, pkg)
    await s.commit()
    return {"ok": True, "version": pkg.version}
