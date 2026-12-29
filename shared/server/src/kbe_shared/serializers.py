"""ORM -> JSON helpers used by the platform's and the pipeline's API."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Node, User


def dt(v) -> str | None:
    return v.isoformat() if v else None


async def user_names(s: AsyncSession, ids) -> dict[int, str]:
    """User id -> display name (or user name), for the pages."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (await s.execute(select(User).where(User.id.in_(wanted)))).scalars()
    return {u.id: u.display_name or u.username for u in rows}


async def node_names(s: AsyncSession, ids) -> dict[int, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return {n.id: n.hostname for n in (await s.execute(select(Node).where(Node.id.in_(wanted)))).scalars()}


def node(n: Node, live: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": n.id,
        "user_id": n.user_id,
        "hostname": n.hostname,
        "ip": n.ip or "",
        "stack": ((n.info or {}).get("info") or {}).get("stack") or "catia",
        "online": bool(live),
        "info": n.info,
        "last_seen_at": dt(n.last_seen_at),
        "live": live,
    }
