"""KBE Bridge for the users' PCs: a personal installer (asks only for a folder), the released package, a personal
config file, and the download the bridges use to update themselves. Packages are built and released on the server
(web build or kbe-admin release bridge)."""

from __future__ import annotations

import base64
import textwrap
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BridgePackage, BridgeToken, User
from ..nodes.hub import hash_token, new_token
from ..nodes.updates import current_bridge
from . import serializers as ser
from .deps import current_user, get_session

router = APIRouter(prefix="/api", tags=["bridge-packages"])

CONFIG = """\
# KBE Bridge 配置（平台生成，{when}，用户 {user}）
server_url = "{url}"
token = "{token}"
workdir = "D:/KBE_Work"     # 生成的程序、测试日志放在这里，可以改成本机其他文件夹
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


# The installer: PowerShell (UTF-8, Chinese messages; no curly quotes: PowerShell reads them as string quotes)
# carried base64-encoded in an ASCII-only .cmd, so that cmd.exe
# never parses non-ASCII text and the user only double-clicks one file. {..} are filled in, {{ }} are braces.
INSTALLER_PS = r"""
$ErrorActionPreference = 'Stop'
$Server = '{server}'; $Ws = '{ws}'; $Token = '{token}'; $PkgId = {pkg_id}; $Sha = '{sha}'; $Version = '{version}'
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
function Say($text, $icon = 'Information') {{
  [void][System.Windows.Forms.MessageBox]::Show($text, 'KBE Bridge 安装', 'OK', $icon)
}}
try {{
  $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
  $dlg.Description = '选择 KBE Bridge 的安装文件夹（程序、配置和工作文件都放在这里，不需要管理员权限的位置）'
  $dlg.ShowNewFolderButton = $true
  $dlg.SelectedPath = Join-Path $env:LOCALAPPDATA 'KBE'
  $owner = New-Object System.Windows.Forms.Form -Property @{{ TopMost = $true }}
  if ($dlg.ShowDialog($owner) -ne [System.Windows.Forms.DialogResult]::OK) {{ exit 0 }}
  $dest = $dlg.SelectedPath
  if ((Split-Path $dest -Leaf) -ne 'KBE-Bridge') {{ $dest = Join-Path $dest 'KBE-Bridge' }}
  New-Item -ItemType Directory -Force $dest | Out-Null

  # a running copy in that folder (reinstall) holds its files: stop it
  Get-Process kbe-bridge -ErrorAction SilentlyContinue |
    Where-Object {{ $_.Path -and $_.Path.StartsWith($dest, 'OrdinalIgnoreCase') }} |
    Stop-Process -Force -ErrorAction SilentlyContinue

  $tmp = Join-Path $env:TEMP ('kbe-bridge-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory $tmp | Out-Null
  $zip = Join-Path $tmp 'package.zip'
  Write-Host "正在下载 KBE Bridge $Version ..."
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072
  $url = "$Server/api/bridge/bridge-packages/$PkgId/download"
  $wc = New-Object Net.WebClient
  $wc.Headers.Add('Authorization', "Bearer $Token")
  $wc.Proxy = $null  # the platform is on the intranet: go there directly
  try {{ $wc.DownloadFile($url, $zip) }} catch {{
    $wc = New-Object Net.WebClient
    $wc.Headers.Add('Authorization', "Bearer $Token")
    $wc.Proxy = [Net.WebRequest]::GetSystemWebProxy()
    $wc.Proxy.Credentials = [Net.CredentialCache]::DefaultCredentials
    $wc.DownloadFile($url, $zip)
  }}
  if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $Sha) {{ throw '下载的安装包校验不通过，请重新下载安装程序' }}
  Expand-Archive $zip (Join-Path $tmp 'pkg')
  if (Test-Path "$dest\app") {{ Remove-Item -Recurse -Force "$dest\app" }}
  Copy-Item -Recurse (Join-Path $tmp 'pkg\app') "$dest\app"
  Copy-Item -Force (Join-Path $tmp 'pkg\kbe-bridge.cmd') "$dest\kbe-bridge.cmd"
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue

  $conf = Join-Path $dest 'bridge.toml'
  if (Test-Path $conf) {{ Copy-Item -Force $conf "$conf.bak" }}
  $work = (Join-Path $dest 'work') -replace '\\', '/'
  $text = @"
# KBE Bridge 配置（安装程序生成）
server_url = "$Ws"
token = "$Token"
workdir = "$work"        # 生成的程序、测试日志放在这里
consent = "ask"          # ask：每次测试前弹窗确认；auto：自动同意；deny：拒绝所有测试
start_catia = false      # false：只连接已启动的 CATIA
catia_mcp_safety = "macro"
"@
  [IO.File]::WriteAllText($conf, $text, (New-Object Text.UTF8Encoding $false))

  $shell = New-Object -ComObject WScript.Shell
  $desktop = [Environment]::GetFolderPath('Desktop')
  Remove-Item (Join-Path $desktop 'KBE Bridge.cmd') -ErrorAction SilentlyContinue
  foreach ($dir in @($desktop, [Environment]::GetFolderPath('Startup'))) {{
    $lnk = $shell.CreateShortcut((Join-Path $dir 'KBE Bridge.lnk'))
    $lnk.TargetPath = "$dest\kbe-bridge.cmd"
    $lnk.WorkingDirectory = $dest
    $lnk.WindowStyle = 7
    $lnk.IconLocation = "$dest\app\kbe-bridge.exe,0"
    $lnk.Description = 'KBE Bridge：连接 KBE 平台和本机 CATIA'
    $lnk.Save()
  }}
  Start-Process -FilePath "$dest\kbe-bridge.cmd" -WorkingDirectory $dest -WindowStyle Minimized
  Say ("KBE Bridge $Version 已安装到：`n$dest`n`n" +
    "已经启动（任务栏中最小化的窗口），以后开机自动启动；桌面上有「KBE Bridge」快捷方式。`n" +
    "使用前先启动 CATIA。平台「我的电脑」页面显示这台电脑在线即可使用。")
}} catch {{
  Say ("安装失败：" + $_.Exception.Message + "`n`n请把这段信息发给平台管理员。") 'Error'
  exit 1
}}
"""

INSTALLER_CMD = """@echo off
rem KBE Bridge installer generated by the KBE platform for {user} ({when}).
rem It asks for a folder, downloads KBE Bridge {version}, writes its config and starts it. No admin rights needed.
rem The PowerShell part below is base64 (UTF-8) so that this file stays ASCII.
{launch}
if errorlevel 1 pause
exit /b
#PS#
{payload}
"""


# reads this .cmd, takes the base64 after the marker (spelled in two parts so this line is not found), runs it
LAUNCH = (
    'powershell -NoProfile -ExecutionPolicy Bypass -Command "'
    "$t=(Get-Content -LiteralPath '%~f0') -join [char]10; "
    "$b=$t.Substring($t.IndexOf('#'+'PS#')+4) -replace '[^A-Za-z0-9+/=]',''; "
    'iex ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b)))"'
)


def _ps(value: str) -> str:
    return value.replace("'", "''")


def installer(user: str, server: str, ws: str, token: str, pkg: BridgePackage) -> str:
    when = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M")
    script = INSTALLER_PS.format(
        server=_ps(server), ws=_ps(ws), token=_ps(token), pkg_id=pkg.id, sha=_ps(pkg.sha256), version=_ps(pkg.version)
    )
    payload = "\r\n".join(textwrap.wrap(base64.b64encode(script.encode("utf-8")).decode("ascii"), 76))
    safe_user = "".join(c if c.isascii() and c.isprintable() and c not in "%^&|<>" else "_" for c in user)
    text = INSTALLER_CMD.format(user=safe_user, when=when, version=pkg.version, payload=payload, launch=LAUNCH)
    return text.replace("\n", "\r\n")


@router.post("/bridge-installer")
async def my_installer(request: Request, s: AsyncSession = Depends(get_session), user: User = Depends(current_user)):
    """A personal installer: one .cmd file that asks for a folder and does the rest (new token of the user)."""
    pkg = await current_bridge(s)
    if pkg is None or not Path(pkg.path).is_file():
        raise HTTPException(404, "管理员还没有发布 KBE Bridge 安装包")
    token, _ = await _new_token(s, user, "安装程序")
    await s.commit()
    https, host = _origin(request)
    server = f"{'https' if https else 'http'}://{host}"
    ws = f"{'wss' if https else 'ws'}://{host}/ws/bridge"
    text = installer(user.username, server, ws, token, pkg)
    disposition = 'attachment; filename="KBE-Bridge-Setup.cmd"'
    return PlainTextResponse(text, media_type="application/octet-stream", headers={"Content-Disposition": disposition})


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
