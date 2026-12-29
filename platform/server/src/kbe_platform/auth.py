"""Password login for the server edition: password hashing, browser sessions (cookie) and the three roles.

Roles (User.roles holds one of them): admin (管理员, everything), developer (开发人员, the development pipeline
and the assistant) and user (普通用户, runs published tools on their own CATIA). What each role may do is defined
in permissions.py. The old 'designer' role of header mode counts as developer.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta

from kbe_shared.models import User, UserSession
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

ROLES = {"admin": "管理员", "developer": "开发人员", "user": "普通用户"}
COOKIE = "kbe_session"
SESSION_DAYS = 7  # a login lasts this long after the last request
_TOUCH_EVERY = timedelta(hours=1)  # write last_seen / extend the expiry at most this often
_ITERATIONS = 260_000
MIN_PASSWORD = 8
# failed logins per user name: after _MAX_FAILS the name is locked for _LOCK_S seconds (in memory, per process)
_MAX_FAILS = 5
_LOCK_S = 300
_fails: dict[str, tuple[int, float]] = {}


def role_of(user: User) -> str:
    roles = set(user.roles or [])
    if "admin" in roles:
        return "admin"
    if roles & {"developer", "designer"}:
        return "developer"
    return "user"


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS).hex()
    return f"pbkdf2_sha256${_ITERATIONS}${salt}${digest}"


def check_password(password: str, stored: str | None) -> bool:
    try:
        algo, iterations, salt, digest = (stored or "").split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)).hex()
    return hmac.compare_digest(got, digest)


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"密码至少 {MIN_PASSWORD} 位"
    if password.isdigit() or password.isalpha():
        return "密码要同时包含字母和数字（或符号）"
    return None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def locked(username: str) -> int:
    """Seconds the name is still locked after too many failed logins (0 = not locked)."""
    fails, until = _fails.get(username.lower(), (0, 0.0))
    return max(0, int(until - time.monotonic())) if fails >= _MAX_FAILS else 0


def note_failure(username: str) -> None:
    key = username.lower()
    fails, _ = _fails.get(key, (0, 0.0))
    _fails[key] = (fails + 1, time.monotonic() + _LOCK_S)


def note_success(username: str) -> None:
    _fails.pop(username.lower(), None)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


async def open_session(s: AsyncSession, user: User, user_agent: str = "", ip: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    s.add(
        UserSession(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=now + timedelta(days=SESSION_DAYS),
            last_seen_at=now,
            user_agent=user_agent[:200],
            ip=ip[:64],
        )
    )
    user.last_login_at = now
    return token


async def session_user(s: AsyncSession, token: str) -> User | None:
    """The user of a valid session; slides the expiry forward."""
    if not token:
        return None
    row = (await s.execute(select(UserSession).where(UserSession.token_hash == _token_hash(token)))).scalar_one_or_none()
    now = datetime.now(UTC)
    if row is None or _utc(row.expires_at) < now:
        return None
    user = await s.get(User, row.user_id)
    if user is None or user.disabled:
        return None
    if row.last_seen_at is None or now - _utc(row.last_seen_at) > _TOUCH_EVERY:
        row.last_seen_at = now
        row.expires_at = now + timedelta(days=SESSION_DAYS)
        await s.commit()
    return user


async def close_session(s: AsyncSession, token: str) -> None:
    await s.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


async def close_all_sessions(s: AsyncSession, user_id: int, keep_token: str | None = None) -> None:
    q = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token:
        q = q.where(UserSession.token_hash != _token_hash(keep_token))
    await s.execute(q)
