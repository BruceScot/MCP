# KBE 平台服务端安装（Windows Server，管理员 PowerShell）
# 前提：Python 3.11+（64 位）、PostgreSQL 16 + pgvector、Node.js 20+（仅构建前端时需要）
param(
  [string]$Repo = "D:\KBE\src\MCP",
  [string]$Root = "D:\KBE"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force "$Root\server", "$Root\data", "$Root\web", "$Root\logs" | Out-Null

python -m venv "$Root\venv"
& "$Root\venv\Scripts\pip" install --upgrade pip
& "$Root\venv\Scripts\pip" install "$Repo\shared\server[postgres]" "$Repo\platform\server" "$Repo\pipeline\server" "$Repo\stacks\catia\stack" "$Repo\stacks\teamcenter\stack"

# 前端
Push-Location "$Repo\platform\web"
npm ci
npm run build
Pop-Location
Copy-Item -Recurse -Force "$Repo\platform\web\dist" "$Root\web\"

if (-not (Test-Path "$Root\server\.env")) {
  Copy-Item "$Repo\platform\deploy\windows\env.example" "$Root\server\.env"
  Write-Host "请编辑 $Root\server\.env 后再继续" -ForegroundColor Yellow
}

# 建表 + 初始化知识库
Push-Location "$Root\server"
& "$Root\venv\Scripts\kbe-admin" init-db
Pop-Location

# 注册 Windows 服务（WinSW：把 WinSW-x64.exe 放到 $Root\server\kbe-server.exe）
Copy-Item -Force "$Repo\platform\deploy\windows\kbe-server.xml" "$Root\server\kbe-server.xml"
if (Test-Path "$Root\server\kbe-server.exe") {
  & "$Root\server\kbe-server.exe" install
  & "$Root\server\kbe-server.exe" start
} else {
  Write-Host "未找到 $Root\server\kbe-server.exe（WinSW），请下载后重新执行 install" -ForegroundColor Yellow
}
