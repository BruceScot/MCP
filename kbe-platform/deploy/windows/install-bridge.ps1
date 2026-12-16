# KBE Bridge 安装（设计师电脑，普通用户权限即可）
# 方式 A（推荐，IT 统一分发）：用 PyInstaller 打包好的 kbe-bridge.exe，见 docs/DEPLOY_WINDOWS.md
# 方式 B（开发/试点）：Python 环境安装
param([string]$Repo = "$env:USERPROFILE\src\MCP", [string]$Root = "$env:LOCALAPPDATA\KBE")
$ErrorActionPreference = "Stop"
python -m venv "$Root\venv"
& "$Root\venv\Scripts\pip" install "$Repo\stacks\catia\mcp" "$Repo\kbe-platform\bridge"
& "$Root\venv\Scripts\kbe-bridge" init-config
Write-Host "编辑 $env:APPDATA\KBE\bridge.toml（server_url、token、workdir），启动 CATIA 后运行："
Write-Host "  $Root\venv\Scripts\kbe-bridge run"
