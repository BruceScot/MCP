"""catia-mcp packages: upload, publish, per-node rollout status, and the download used by the bridges."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from kbe_shared.models import BridgeToken, McpPackage, User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..nodes.hub import hash_token
from ..nodes.packages import PackageInvalid, PackageRollout, load_packages, read_manifest
from ..services import Services
from .deps import can, current_user, get_session, get_svc, password_login, require

SERVER_ONLY = "程序只能在平台服务器上打包：用“程序发布”中的“打包并发布”，或在服务器上运行 kbe-admin release mcp <包文件>"


def server_only(svc: Services) -> None:
    """Production (password login): packages are built on the server (web build or kbe-admin), not uploaded."""
    if password_login(svc):
        raise HTTPException(403, SERVER_ONLY)


router = APIRouter(prefix="/api", tags=["mcp-packages"])


def rollout(svc: Services) -> PackageRollout:
    return svc.extras["packages"]


@router.get("/mcp-packages")
async def list_packages(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    ro = rollout(svc)
    current = await ro.current_ids()
    users = {}
    pkgs = await load_packages(svc)
    async with svc.sm() as s:
        for u in (await s.execute(select(User).where(User.id.in_({p.uploaded_by for p in pkgs})))).scalars():
            users[u.id] = u.display_name or u.username
    nodes = []
    for conn in svc.hub.conns.values():
        if conn.stack != "catia":  # catia-mcp packages only go to CATIA nodes
            continue
        info = conn.hello.get("info") or {}
        nodes.append(
            {
                "node_id": conn.node_id,
                "hostname": conn.hostname,
                "user": conn.username,
                "ext_suffix": info.get("ext_suffix"),
                "installed": conn.package,
                **ro.status.get(conn.node_id, {"state": "unknown", "detail": ""}),
            }
        )
    return {
        "admin": can(user, svc, "programs.publish"),
        "server_only": password_login(svc),
        "packages": [
            {
                "id": p.id,
                "version": p.version,
                "ext_suffix": p.ext_suffix,
                "compiled": p.ext_suffix != "source",
                "sha256": p.sha256,
                "size": p.size,
                "tools": [t["name"] for t in p.manifest.get("tools", [])],
                "built_at": p.manifest.get("built_at"),
                "note": p.note,
                "uploaded_by": users.get(p.uploaded_by),
                "created_at": p.created_at.isoformat(),
                "updated_at": (p.updated_at or p.created_at).isoformat(),
                "published_at": p.published_at.isoformat() if p.published_at else None,
                "current": current.get(p.ext_suffix) == p.id,
            }
            for p in pkgs
        ],
        "nodes": sorted(nodes, key=lambda n: n["node_id"]),
    }


@router.post("/mcp-packages")
async def upload(
    file: UploadFile,
    note: str = "",
    s: AsyncSession = Depends(get_session),
    admin: User = Depends(require("programs.publish")),
    svc: Services = Depends(get_svc),
):
    server_only(svc)
    data = await file.read()
    try:
        manifest = read_manifest(data)
    except PackageInvalid as exc:
        raise HTTPException(422, str(exc)) from exc
    digest = hashlib.sha256(data).hexdigest()
    if (await s.execute(select(McpPackage).where(McpPackage.sha256 == digest))).scalar_one_or_none():
        raise HTTPException(409, "这个包已经上传过")
    pkg = add_package(s, svc, data, manifest, note, admin.id)
    await s.commit()
    return {"id": pkg.id, "version": pkg.version, "ext_suffix": pkg.ext_suffix, "tools": len(manifest.get("tools", []))}


def add_package(s: AsyncSession, svc: Services, data: bytes, manifest: dict, note: str, user_id: int) -> McpPackage:
    """Store a checked package (uploaded, or built from AI-generated tools); the caller commits."""
    digest = hashlib.sha256(data).hexdigest()
    path = rollout(svc).storage() / f"catia-mcp-{digest[:12]}.zip"
    path.write_bytes(data)
    pkg = McpPackage(
        version=str(manifest["version"])[:50],
        ext_suffix=str(manifest["ext_suffix"])[:80],
        sha256=digest,
        size=len(data),
        path=str(path),
        manifest={k: v for k, v in manifest.items() if k != "files"} | {"file_count": len(manifest["files"])},
        note=note,
        uploaded_by=user_id,
    )
    s.add(pkg)
    return pkg


@router.post("/mcp-packages/{pid}/publish")
async def publish(
    pid: int,
    s: AsyncSession = Depends(get_session),
    _: User = Depends(require("programs.publish")),
    svc: Services = Depends(get_svc),
):
    if await s.get(McpPackage, pid) is None:
        raise HTTPException(404, "没有这个包")
    await rollout(svc).publish(pid)
    return {"ok": True}


@router.post("/mcp-packages/nodes/{node_id}/retry")
async def retry_node(node_id: int, _: User = Depends(require("programs.publish")), svc: Services = Depends(get_svc)):
    conn = svc.hub.conns.get(node_id)
    if conn is None:
        raise HTTPException(404, "执行节点不在线")
    await rollout(svc).ensure(conn, force=True)
    return {"ok": True}


@router.get("/bridge/mcp-packages/{pid}/download", include_in_schema=False)
async def download(pid: int, authorization: str = Header(default=""), s: AsyncSession = Depends(get_session)) -> FileResponse:
    """For bridges only (bridge token)."""
    token = authorization.removeprefix("Bearer ").strip()
    row = (await s.execute(select(BridgeToken).where(BridgeToken.token_hash == hash_token(token)))).scalar_one_or_none()
    if not token or row is None or row.revoked:
        raise HTTPException(401, "invalid bridge token")
    pkg = await s.get(McpPackage, pid)
    if pkg is None or not Path(pkg.path).is_file():
        raise HTTPException(404, "package not found")
    return FileResponse(pkg.path, media_type="application/zip", filename=Path(pkg.path).name)
