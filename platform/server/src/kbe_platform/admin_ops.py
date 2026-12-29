"""Server-side administration used by ``kbe-admin`` (cli.py): accounts and program releases.

Releasing programs to the users' PCs is deliberately only possible here, on the server: the web pages show what
is released but cannot release. The running server notices a release through the release epoch (nodes/updates.py).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from kbe_shared.models import BridgePackage, McpPackage, User
from sqlalchemy import func, select

from . import auth
from .nodes import updates
from .nodes.packages import PackageInvalid, mark_published, read_manifest


class AdminError(RuntimeError):
    pass


async def _user(s: Any, name: str) -> User:
    u = (await s.execute(select(User).where(func.lower(User.username) == name.lower()))).scalar_one_or_none()
    if u is None:
        raise AdminError(f"没有用户 {name}")
    return u


async def user_add(s: Any, name: str, role: str, password: str, display: str = "") -> dict:
    if role not in auth.ROLES:
        raise AdminError("角色只能是 admin / developer / user")
    if problem := auth.password_problem(password):
        raise AdminError(problem)
    existing = (await s.execute(select(User).where(func.lower(User.username) == name.lower()))).scalar_one_or_none()
    if existing is not None:  # e.g. a user from header / local mode: give it a password and a role
        existing.roles, existing.password_hash, existing.disabled = [role], auth.hash_password(password), False
        if display:
            existing.display_name = display
        return {"updated": existing.username, "role": role}
    s.add(User(username=name, display_name=display or name, roles=[role], password_hash=auth.hash_password(password)))
    return {"created": name, "role": role}


async def user_password(s: Any, name: str, password: str) -> dict:
    if problem := auth.password_problem(password):
        raise AdminError(problem)
    u = await _user(s, name)
    u.password_hash = auth.hash_password(password)
    await auth.close_all_sessions(s, u.id)
    return {"password_set": u.username}


async def user_role(s: Any, name: str, role: str) -> dict:
    if role not in auth.ROLES:
        raise AdminError("角色只能是 admin / developer / user")
    u = await _user(s, name)
    u.roles = [role]
    return {"user": u.username, "role": role}


async def user_list(s: Any) -> list[dict]:
    rows = (await s.execute(select(User).order_by(User.id))).scalars().all()
    return [
        {
            "username": u.username,
            "role": auth.role_of(u),
            "password": bool(u.password_hash),
            "disabled": bool(u.disabled),
            "last_login_at": u.last_login_at,
        }
        for u in rows
    ]


async def release_mcp(
    s: Any, data_dir: Path, path: Path | None, package_id: int | None, note: str, owner_id: int | None = None
) -> dict:
    """Register a catia-mcp package file (or take an already registered one, e.g. built by AI tool generation)
    and make it current: connected bridges install it when their CATIA is idle."""
    from .api.mcp_packages import add_package  # needs only storage; svc-free use below

    if package_id is not None:
        pkg = await s.get(McpPackage, package_id)
        if pkg is None:
            raise AdminError(f"没有 catia-mcp 包 #{package_id}")
    else:
        data = Path(path).read_bytes()
        try:
            manifest = read_manifest(data)
        except PackageInvalid as exc:
            raise AdminError(str(exc)) from exc
        digest = hashlib.sha256(data).hexdigest()
        pkg = (await s.execute(select(McpPackage).where(McpPackage.sha256 == digest))).scalar_one_or_none()
        if pkg is None:
            if owner_id is None:
                users = (await s.execute(select(User).order_by(User.id))).scalars().all()
                owner = next((u for u in users if "admin" in (u.roles or [])), users[0] if users else None)
                if owner is None:
                    raise AdminError("还没有用户：先用 kbe-admin user-add 建一个管理员")
                owner_id = owner.id
            pkg = add_package(s, _Storage(data_dir), data, manifest, note, owner_id)
            await s.flush()
    await mark_published(s, pkg)
    return {"released": "catia-mcp", "id": pkg.id, "version": pkg.version, "ext_suffix": pkg.ext_suffix}


async def release_bridge(s: Any, data_dir: Path, path: Path | None, package_id: int | None, note: str) -> dict:
    if package_id is not None:
        pkg = await s.get(BridgePackage, package_id)
        if pkg is None:
            raise AdminError(f"没有 KBE Bridge 安装包 #{package_id}")
    else:
        data = Path(path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        pkg = (await s.execute(select(BridgePackage).where(BridgePackage.sha256 == digest))).scalar_one_or_none()
        if pkg is None:
            try:
                pkg = await updates.add_bridge_package(s, data_dir, data, note)
            except updates.BridgePackageInvalid as exc:
                raise AdminError(str(exc)) from exc
    await updates.publish_bridge(s, pkg)
    return {"released": "kbe-bridge", "id": pkg.id, "version": pkg.version}


async def release_list(s: Any) -> dict:
    current_bridge = await updates.current_bridge(s)
    mcp = (await s.execute(select(McpPackage).order_by(McpPackage.id.desc()))).scalars().all()
    bridges = (await s.execute(select(BridgePackage).order_by(BridgePackage.id.desc()))).scalars().all()
    return {
        "catia_mcp": [
            {"id": p.id, "version": p.version, "ext_suffix": p.ext_suffix, "published_at": p.published_at} for p in mcp
        ],
        "kbe_bridge": [
            {"id": p.id, "version": p.version, "current": current_bridge is not None and p.id == current_bridge.id}
            for p in bridges
        ],
    }


class _Storage:
    """The bits of Services that add_package uses (storage folder), for kbe-admin."""

    def __init__(self, data_dir: Path):
        self.extras = {"packages": self}
        self._dir = Path(data_dir) / "mcp_packages"

    def storage(self) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir
