"""FastAPI dependencies: services, DB session, current user.

Authentication (phase 1, development mode): the user name comes from the ``X-KBE-User``
header (default ``KBE_DEV_DEFAULT_USER``) and users are created on first use. The local
edition (KBE_LOCAL_MODE) always uses ``KBE_DEV_DEFAULT_USER``: its bridge token belongs to
the OS user, and a name typed in the browser must not become a task owner without a node.
SSO is planned as an OIDC mode behind the same ``current_user`` dependency, so routes do not change.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import Services


def get_svc(request: Request) -> Services:
    return request.app.state.svc


async def get_session(svc: Services = Depends(get_svc)) -> AsyncIterator[AsyncSession]:
    async with svc.sm() as s:
        yield s


_USER = re.compile(r"^[A-Za-z0-9_.@-]{1,100}$")


async def current_user(
    x_kbe_user: str | None = Header(default=None),
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
) -> User:
    username = svc.settings.dev_default_user if svc.settings.local_mode else x_kbe_user or svc.settings.dev_default_user
    username = username.strip()
    if not _USER.match(username):
        raise HTTPException(400, "invalid user name")
    user = (await s.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None:
        user = User(username=username, display_name=username, roles=["designer"])
        s.add(user)
        await s.commit()
    return user


def is_admin(user: User, svc: Services) -> bool:
    return svc.settings.local_mode or user.username in svc.settings.admin_users or "admin" in (user.roles or [])


async def require_admin(user: User = Depends(current_user), svc: Services = Depends(get_svc)) -> User:
    if is_admin(user, svc):
        return user
    raise HTTPException(403, "只有管理员可以修改系统设置")
