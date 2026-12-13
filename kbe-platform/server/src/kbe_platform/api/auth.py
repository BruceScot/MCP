"""Register, log in / out, change password; user administration (admin)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import auth
from ..models import Node, User
from ..services import Services
from . import serializers as ser
from .deps import current_user, get_session, get_svc, password_login, require_admin, role

router = APIRouter(prefix="/api", tags=["auth"])

_NAME = re.compile(r"^[A-Za-z0-9_.@-]{2,100}$")


def _need_password_mode(svc: Services) -> None:
    if not password_login(svc):
        raise HTTPException(409, "当前不是密码登录模式（单机版或开发模式不需要登录）")


def _set_cookie(request: Request, response: Response, token: str) -> None:
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    response.set_cookie(
        auth.COOKIE,
        token,
        max_age=auth.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=https,
        path="/",
    )


def user_view(u: User, svc: Services) -> dict:
    r = role(u, svc)
    return {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name or u.username,
        "role": r,
        "role_name": auth.ROLES[r],
        "disabled": bool(u.disabled),
        "has_password": bool(u.password_hash),
        "last_login_at": ser.dt(u.last_login_at),
        "created_at": ser.dt(u.created_at),
    }


@router.get("/auth/config")
async def auth_config(svc: Services = Depends(get_svc)):
    """Public: what the login page should show."""
    return {"login": password_login(svc), "local": svc.settings.local_mode, "min_password": auth.MIN_PASSWORD}


class RegisterIn(BaseModel):
    username: str = Field(min_length=2, max_length=100)
    display_name: str = Field(default="", max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.post("/auth/register")
async def register(
    body: RegisterIn,
    request: Request,
    response: Response,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
):
    """Self registration creates a 普通用户; an admin gives developer or admin rights."""
    _need_password_mode(svc)
    name = body.username.strip()
    if not _NAME.match(name):
        raise HTTPException(422, "用户名只能用字母、数字和 _ . @ -，2～100 个字符")
    if problem := auth.password_problem(body.password):
        raise HTTPException(422, problem)
    if (await s.execute(select(User).where(func.lower(User.username) == name.lower()))).scalar_one_or_none():
        raise HTTPException(409, "这个用户名已被使用")
    user = User(
        username=name,
        display_name=body.display_name.strip() or name,
        roles=["user"],
        password_hash=auth.hash_password(body.password),
        disabled=False,
    )
    s.add(user)
    await s.flush()
    token = await auth.open_session(s, user, request.headers.get("user-agent", ""), _ip(request))
    await s.commit()
    _set_cookie(request, response, token)
    return user_view(user, svc)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


@router.post("/auth/login")
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
):
    _need_password_mode(svc)
    name = body.username.strip()
    if wait := auth.locked(name):
        raise HTTPException(429, f"密码错误次数过多，请 {wait // 60 + 1} 分钟后再试")
    user = (await s.execute(select(User).where(func.lower(User.username) == name.lower()))).scalar_one_or_none()
    if user is None or not auth.check_password(body.password, user.password_hash):
        auth.note_failure(name)
        raise HTTPException(401, "用户名或密码不对")
    if user.disabled:
        raise HTTPException(403, "账号已停用，请联系管理员")
    auth.note_success(name)
    token = await auth.open_session(s, user, request.headers.get("user-agent", ""), _ip(request))
    await s.commit()
    _set_cookie(request, response, token)
    return user_view(user, svc)


@router.post("/auth/logout")
async def logout(request: Request, response: Response, s: AsyncSession = Depends(get_session)):
    token = request.cookies.get(auth.COOKIE, "")
    if token:
        await auth.close_session(s, token)
        await s.commit()
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


class PasswordIn(BaseModel):
    old: str = Field(default="", max_length=200)
    new: str = Field(min_length=1, max_length=200)


@router.post("/auth/password")
async def change_password(
    body: PasswordIn,
    request: Request,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Own password; other logins of the user are closed."""
    _need_password_mode(svc)
    if not auth.check_password(body.old, user.password_hash):
        raise HTTPException(403, "原密码不对")
    if problem := auth.password_problem(body.new):
        raise HTTPException(422, problem)
    user.password_hash = auth.hash_password(body.new)
    await auth.close_all_sessions(s, user.id, keep_token=request.cookies.get(auth.COOKIE))
    await s.commit()
    return {"ok": True}


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")


# ---------------------------------------------------------------- users (admin)
@router.get("/users")
async def list_users(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _: User = Depends(require_admin)):
    users = (await s.execute(select(User).order_by(User.id))).scalars().all()
    nodes = dict((await s.execute(select(Node.user_id, func.count()).group_by(Node.user_id))).all())
    return [user_view(u, svc) | {"nodes": nodes.get(u.id, 0)} for u in users]


class UserPatch(BaseModel):
    role: str | None = None
    disabled: bool | None = None
    display_name: str | None = Field(default=None, max_length=200)


async def _admins_left(s: AsyncSession, without: int) -> int:
    rows = (await s.execute(select(User).where(User.id != without))).scalars().all()
    return sum(1 for u in rows if "admin" in (u.roles or []) and not u.disabled)


@router.patch("/users/{uid}")
async def patch_user(
    uid: int,
    body: UserPatch,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    admin: User = Depends(require_admin),
):
    u = await s.get(User, uid)
    if u is None:
        raise HTTPException(404, "没有这个用户")
    losing_admin = (body.role is not None and body.role != "admin") or body.disabled
    if losing_admin and "admin" in (u.roles or []) and not await _admins_left(s, u.id):
        raise HTTPException(409, "至少要保留一个可用的管理员")
    if body.role is not None:
        if body.role not in auth.ROLES:
            raise HTTPException(422, "角色只能是 admin / developer / user")
        u.roles = [body.role]
    if body.disabled is not None:
        if u.id == admin.id and body.disabled:
            raise HTTPException(409, "不能停用自己的账号")
        u.disabled = body.disabled
        if body.disabled:
            await auth.close_all_sessions(s, u.id)
    if body.display_name is not None:
        u.display_name = body.display_name.strip() or u.username
    await s.commit()
    return user_view(u, svc)


class ResetIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@router.post("/users/{uid}/password")
async def reset_password(
    uid: int,
    body: ResetIn,
    s: AsyncSession = Depends(get_session),
    _: User = Depends(require_admin),
):
    """An admin sets a new password (e.g. forgotten); the user's logins are closed."""
    u = await s.get(User, uid)
    if u is None:
        raise HTTPException(404, "没有这个用户")
    if problem := auth.password_problem(body.password):
        raise HTTPException(422, problem)
    u.password_hash = auth.hash_password(body.password)
    await auth.close_all_sessions(s, u.id)
    await s.commit()
    return {"ok": True}
