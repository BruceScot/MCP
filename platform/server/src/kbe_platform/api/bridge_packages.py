"""KBE Bridge for the users' PCs: a personal package (the released one with the user's config inside), a personal
config file, and the download the bridges use to update themselves. Packages are built and released on the server
(web build or kbe-admin release bridge)."""

from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from kbe_shared import serializers as ser
from kbe_shared.models import BridgePackage, BridgeToken, User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from ..nodes.hub import hash_token, new_token
from ..nodes.updates import current_bridge
from .deps import current_user, get_session

router = APIRouter(prefix="/api", tags=["bridge-packages"])

CONFIG = """\
# KBE Bridge 配置（平台生成，{when}，用户 {user}）
server_url = "{url}"
token = "{token}"
workdir = "work"            # 生成的程序、测试日志放在这里；相对路径指本文件所在文件夹下，也可以写完整路径
consent = "ask"             # ask：每次测试前弹窗确认；auto：自动同意；deny：拒绝所有测试
start_catia = false         # false：只连接已启动的 CATIA
catia_mcp_safety = "macro"
"""


def _view(p: BridgePackage | None) -> dict | None:
    if p is None:
        return None
    return {
        "id": p.id,
        "version": p.version,
        "size": p.size,
        "python": (p.manifest or {}).get("python"),
        "built_at": (p.manifest or {}).get("built_at"),
        "note": p.note,
        "published_at": ser.dt(p.published_at),
    }


@router.get("/bridge-package")
async def latest(s: AsyncSession = Depends(get_session), _: User = Depends(current_user)):
    return {"current": _view(await current_bridge(s))}


@router.get("/bridge-package/download")
async def download_latest(s: AsyncSession = Depends(get_session), _: User = Depends(current_user)):
    pkg = await current_bridge(s)
    if pkg is None or not Path(pkg.path).is_file():
        raise HTTPException(404, "管理员还没有发布 KBE Bridge 安装包")
    return FileResponse(pkg.path, media_type="application/zip", filename=f"kbe-bridge-{pkg.version}.zip")


def _origin(request: Request) -> tuple[bool, str]:
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return https, host


async def _new_token(s: AsyncSession, user: User, what: str) -> tuple[str, str]:
    token = new_token()
    when = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M")
    s.add(BridgeToken(user_id=user.id, name=f"{what} {when}", token_hash=hash_token(token), prefix=token[:10]))
    return token, when


@router.post("/bridge-config")
async def my_config(request: Request, s: AsyncSession = Depends(get_session), user: User = Depends(current_user)):
    """bridge.toml with a new token of the user and this platform's address (the token is not shown again)."""
    token, when = await _new_token(s, user, "配置文件")
    await s.commit()
    https, host = _origin(request)
    url = f"{'wss' if https else 'ws'}://{host}/ws/bridge"
    text = CONFIG.format(when=when, user=user.username, url=url, token=token)
    return PlainTextResponse(text, headers={"Content-Disposition": 'attachment; filename="bridge.toml"'})


@router.post("/bridge-installer")
async def my_installer(request: Request, s: AsyncSession = Depends(get_session), user: User = Depends(current_user)):
    """The published package with the user's bridge.toml (new token) inside: unzip it into the folder to install
    to and run install.cmd. No script downloads or unpacks anything (security software blocks that)."""
    pkg = await current_bridge(s)
    if pkg is None or not Path(pkg.path).is_file():
        raise HTTPException(404, "管理员还没有发布 KBE Bridge 安装包")
    token, when = await _new_token(s, user, "安装包")
    await s.commit()
    https, host = _origin(request)
    url = f"{'wss' if https else 'ws'}://{host}/ws/bridge"
    text = CONFIG.format(when=when, user=user.username, url=url, token=token)
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    shutil.copyfile(pkg.path, tmp)
    with zipfile.ZipFile(tmp, "a") as z:  # appends; the package itself is not recompressed
        z.writestr("bridge.toml", text.replace("\n", "\r\n").encode("utf-8"))
    return FileResponse(
        tmp,
        media_type="application/zip",
        filename=f"KBE-Bridge-{pkg.version}.zip",
        background=BackgroundTask(os.remove, tmp),
    )


@router.get("/bridge/bridge-packages/{pid}/download", include_in_schema=False)
async def bridge_download(pid: int, authorization: str = Header(default=""), s: AsyncSession = Depends(get_session)):
    """For bridges updating themselves (bridge token)."""
    token = authorization.removeprefix("Bearer ").strip()
    row = (await s.execute(select(BridgeToken).where(BridgeToken.token_hash == hash_token(token)))).scalar_one_or_none()
    if not token or row is None or row.revoked:
        raise HTTPException(401, "invalid bridge token")
    pkg = await s.get(BridgePackage, pid)
    if pkg is None or not Path(pkg.path).is_file():
        raise HTTPException(404, "package not found")
    return FileResponse(pkg.path, media_type="application/zip", filename=Path(pkg.path).name)
