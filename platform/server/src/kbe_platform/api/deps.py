"""FastAPI dependencies: services, DB session, current user and permission checks.

Authentication by KBE_AUTH_MODE:
- password (server default): a browser session cookie from the login page (auth.py); no session = 401.
- header (development and tests): the user name comes from the ``X-KBE-User`` header (default
  ``KBE_DEV_DEFAULT_USER``) and users are created on first use.
The local edition (KBE_LOCAL_MODE) always uses ``KBE_DEV_DEFAULT_USER``: its bridge token belongs to the OS user,
and a name typed in the browser must not become a task owner without a node.
SSO is planned as an OIDC mode behind the same ``current_user`` dependency, so routes do not change.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import cache

from fastapi import Depends, Header, HTTPException, Request
from kbe_shared.models import User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import auth, permissions
from ..services import Services


def get_svc(request: Request) -> Services:
    return request.app.state.svc


async def get_session(svc: Services = Depends(get_svc)) -> AsyncIterator[AsyncSession]:
    async with svc.sm() as s:
        yield s


_USER = re.compile(r"^[A-Za-z0-9_.@-]{1,100}$")


async def current_user(
    request: Request,
    x_kbe_user: str | None = Header(default=None),
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
) -> User:
    if password_login(svc):
        user = await auth.session_user(s, request.cookies.get(auth.COOKIE, ""))
        if user is None:
            raise HTTPException(401, "请先登录")
        request.state.username = user.username  # for the activity log
        return user
    username = svc.settings.dev_default_user if svc.settings.local_mode else x_kbe_user or svc.settings.dev_default_user
    username = username.strip()
    if not _USER.match(username):
        raise HTTPException(400, "invalid user name")
    user = (await s.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None:
        user = User(username=username, display_name=username, roles=["designer"])
        s.add(user)
        await s.commit()
    request.state.username = user.username
    return user


def password_login(svc: Services) -> bool:
    return svc.settings.auth_mode == "password" and not svc.settings.local_mode


def role(user: User, svc: Services) -> str:
    if svc.settings.local_mode or (not password_login(svc) and user.username in svc.settings.admin_users):
        return "admin"
    return auth.role_of(user)


def can(user: User, svc: Services, permission: str) -> bool:
    """Whether the user has a permission of permissions.py."""
    return permissions.allowed(role(user, svc), permission)


@cache
def require(permission: str) -> Callable[..., Awaitable[User]]:
    """Dependency for a route: the current user, or 403 without the permission. A misspelt name fails at start-up."""
    label = permissions.PERMISSIONS[permission][0]

    async def check(user: User = Depends(current_user), svc: Services = Depends(get_svc)) -> User:
        if can(user, svc, permission):
            return user
        raise HTTPException(403, f"没有权限：{label}。需要时请联系管理员")

    return check
