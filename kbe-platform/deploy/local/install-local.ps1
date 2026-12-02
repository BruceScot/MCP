# KBE 本地版安装（设计师电脑 / 个人电脑，普通用户权限）
# 前提：Python 3.11+（64 位）；Node.js 20+（只在构建前端时需要，也可以从别处拷贝 web\dist）
param(
  [string]$Repo = (Resolve-Path "$PSScriptRoot\..\..\..").Path,   # 仓库根目录（含 catia-mcp、kbe-platform）
  [string]$Root = "$env:USERPROFILE\KBE"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Root | Out-Null

python -m venv "$Root\venv"
& "$Root\venv\Scripts\python" -m pip install --upgrade pip
& "$Root\venv\Scripts\pip" install "$Repo\catia-mcp" "$Repo\kbe-platform\server" "$Repo\kbe-platform\bridge"

if (Get-Command npm -ErrorAction SilentlyContinue) {
  Push-Location "$Repo\kbe-platform\web"
  npm ci
  npm run build
  Pop-Location
} elseif (-not (Test-Path "$Repo\kbe-platform\web\dist\index.html")) {
  Write-Host "没有 Node.js，也没有 web\dist：请在其他电脑构建前端后拷贝 web\dist 过来" -ForegroundColor Yellow
}

Push-Location $Root
if (-not (Test-Path "$Root\kbe-local.toml")) {
  & "$Root\venv\Scripts\kbe-local" init --config "$Root\kbe-local.toml"
  # 告诉本地版前端在哪里（安装包外运行时 kbe-local 找不到仓库里的 web\dist）
  (Get-Content "$Root\kbe-local.toml") -replace '^\[platform\]', "[platform]`nweb_dist = `"$($Repo -replace '\\','/')/kbe-platform/web/dist`"" |
    Set-Content -Encoding UTF8 "$Root\kbe-local.toml"
}
Pop-Location
Copy-Item -Force "$PSScriptRoot\start-local.bat" "$Root\start-local.bat"
Write-Host ""
Write-Host "安装完成。下一步：" -ForegroundColor Green
Write-Host "  1. 编辑 $Root\kbe-local.toml 的 [llm]（接口地址、密钥、模型名）"
Write-Host "  2. 检查大模型：$Root\venv\Scripts\kbe-local check --config $Root\kbe-local.toml"
Write-Host "  3. 启动 CATIA，然后双击 $Root\start-local.bat"
