from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from kbe_shared import serializers as ser
from kbe_shared.models import BridgeToken, Node, User
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import activity
from ..nodes.hub import hash_token, new_token, unused_too_long
from ..services import Services
from .deps import can, current_user, get_session, get_svc

router = APIRouter(tags=["nodes"])


@router.websocket("/ws/bridge")
async def bridge_ws(ws: WebSocket):
    await ws.app.state.svc.hub.serve(ws)


@router.get("/api/nodes")
async def list_nodes(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    """All nodes for admins; one's own PCs for everybody else."""
    q = select(Node).order_by(Node.id)
    if not can(user, svc, "nodes.manage"):
        q = q.where(Node.user_id == user.id)
    rows = (await s.execute(q)).scalars().all()
    users = {u.id: u.username for u in (await s.execute(select(User))).scalars()}
    out = []
    for n in rows:
        conn = svc.hub.conns.get(n.id)
        update = svc.extras["bridges"].status.get(n.id) if conn else None
        out.append(ser.node(n, conn.summary() if conn else None) | {"user": users.get(n.user_id), "bridge_update": update})
    return out


@router.get("/api/nodes/{nid}/tools")
async def node_tools(nid: int, svc: Services = Depends(get_svc), user: User = Depends(current_user)):
    conn = svc.hub.conns.get(nid)
    if conn is None or (conn.user_id != user.id and not can(user, svc, "nodes.manage")):
        raise HTTPException(404, "node offline")
    return [{"name": t["name"], "description": t.get("description", "")} for t in conn.mcp.tools]


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@router.post("/api/bridge-tokens")
async def create_token(body: TokenIn, s: AsyncSession = Depends(get_session), user: User = Depends(current_user)):
    token = new_token()
    s.add(BridgeToken(user_id=user.id, name=body.name, token_hash=hash_token(token), prefix=token[:10]))
    await s.commit()
    return {"token": token, "note": "只显示这一次，请填入 KBE Bridge 配置"}


@router.get("/api/bridge-tokens")
async def list_tokens(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    """One's own tokens; admins see everybody's, with the computer that last used each."""
    admin = can(user, svc, "nodes.manage")
    q = select(BridgeToken).order_by(BridgeToken.id)
    if not admin:
        q = q.where(BridgeToken.user_id == user.id)
    users = {u.id: u.username for u in (await s.execute(select(User))).scalars()}
    rows = list((await s.execute(q)).scalars())
    stale = [t for t in rows if not t.revoked and unused_too_long(t)]
    for t in stale:  # downloaded but never connected for a week: expire it (a new download gets a new one)
        t.revoked = True
    if stale:
        await s.commit()
    return [
        {
            "id": t.id,
            "user": users.get(t.user_id),
            "mine": t.user_id == user.id,
            "name": t.name,
            "prefix": t.prefix,
            "revoked": t.revoked,
            "created_at": ser.dt(t.created_at),
            "last_used_at": ser.dt(t.last_used_at),
            "last_ip": t.last_ip or "",
            "last_host": t.last_host or "",
        }
        for t in rows
    ]


@router.delete("/api/bridge-tokens/{tid}")
async def revoke_token(
    tid: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    t = await s.get(BridgeToken, tid)
    if t is None or (t.user_id != user.id and not can(user, svc, "nodes.manage")):
        raise HTTPException(404)
    t.revoked = True
    await s.commit()
    return {"ok": True}


@router.get("/api/activity")
async def activity_log(
    q: str = "",
    limit: int = 300,
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Recent operations of all users (admin, for debugging): web changes, bridge connects, CATIA use."""
    if not can(user, svc, "nodes.manage"):
        raise HTTPException(403, "只有管理员可以查看操作记录")
    return {"entries": activity.entries(max(1, min(limit, 2000)), q), "keep": 2000}
