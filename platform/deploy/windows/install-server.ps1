# KBE 平台服务端安装和更新（Windows Server，管理员 PowerShell）；完整步骤见 docs/DEPLOY_SERVERS.md
# 前提：Python 3.11+（64 位）、PostgreSQL 16 + pgvector、Node.js 20+（仅构建前端时需要）
param(
  [string]$Repo = "D:\KBE\src\MCP",
  [string]$Root = "D:\KBE"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force "$Root\server", "$Root\data", "$Root\web", "$Root\logs" | Out-Null

# 更新时先停服务，否则正在使用的文件换不掉
$service = Get-Service kbe-server -ErrorAction SilentlyContinue
if ($service -and $service.Status -ne "Stopped") { Stop-Service kbe-server }

python -m venv "$Root\venv"
& "$Root\venv\Scripts\pip" install --upgrade pip
& "$Root\venv\Scripts\pip" install "$Repo\shared\server[postgres]" "$Repo\platform\server" "$Repo\pipeline\server" "$Repo\stacks\catia\stack" "$Repo\stacks\teamcenter\stack"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# 前端
Push-Location "$Repo\platform\web"
npm ci
npm run build
if ($LASTEXITCODE -ne 0) { throw "web build failed" }
Pop-Location
Copy-Item -Recurse -Force "$Repo\platform\web\dist" "$Root\web\"

if (-not (Test-Path "$Root\server\.env")) {
  Copy-Item "$Repo\platform\deploy\windows\env.example" "$Root\server\.env"
  Copy-Item "$Repo\platform\deploy\windows\kbe-server.xml" "$Root\server\kbe-server.xml"
  Write-Host "第一次安装：请编辑 $Root\server 中的 .env（数据库密码、模型接口）和 kbe-server.xml（PostgreSQL 服务名），然后再运行一次本脚本" -ForegroundColor Yellow
  return
}

# 建表 + 初始化知识库
Push-Location "$Root\server"
& "$Root\venv\Scripts\kbe-admin" init-db
if ($LASTEXITCODE -ne 0) { throw "init-db failed: check KBE_DATABASE_URL in .env" }
Pop-Location

# 注册 Windows 服务（WinSW：把 WinSW-x64.exe 放到 $Root\server\kbe-server.exe）
if (-not (Test-Path "$Root\server\kbe-server.xml")) {  # 保留已改过的端口和 PostgreSQL 服务名
  Copy-Item "$Repo\platform\deploy\windows\kbe-server.xml" "$Root\server\kbe-server.xml"
}
if (Test-Path "$Root\server\kbe-server.exe") {
  if (-not $service) { & "$Root\server\kbe-server.exe" install }
  & "$Root\server\kbe-server.exe" start
} else {
  Write-Host "未找到 $Root\server\kbe-server.exe（WinSW），请下载后重新执行 install" -ForegroundColor Yellow
}
