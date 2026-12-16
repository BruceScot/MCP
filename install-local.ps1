# KBE 本地版安装（单台 Windows 电脑演示，普通用户权限）。一切都在项目文件夹（本文件所在的目录）里：
#   venv\            Python 环境          kbe-local.toml  配置（首次安装时生成）   models.toml  多模型配置（可选）
#   data\            数据库、发布的工具    work\           宏、程序、测试模型       logs\        日志
#   start-local.bat  启动                 check-local.bat 检查大模型接口
# 前提：Python 3.11+（64 位，安装时勾选 Add to PATH）；Node.js 20+（只在构建前端时需要，也可以从别处拷贝 web\dist）
# 运行：双击 install-local.bat，或 powershell -ExecutionPolicy Bypass -File install-local.ps1
param(
  [string]$Repo = $PSScriptRoot   # 项目文件夹（含 kbe-platform、stacks）
)
$ErrorActionPreference = "Stop"
Set-Location $Repo

if (-not (Test-Path "$Repo\venv\Scripts\python.exe")) { python -m venv "$Repo\venv" }
& "$Repo\venv\Scripts\python" -m pip install --upgrade pip
& "$Repo\venv\Scripts\pip" install "$Repo\stacks\catia\mcp" "$Repo\kbe-platform\server[postgres]" "$Repo\stacks\catia\stack" "$Repo\stacks\teamcenter\stack" "$Repo\kbe-platform\bridge"

if (Get-Command npm -ErrorAction SilentlyContinue) {
  Push-Location "$Repo\kbe-platform\web"
  npm ci
  npm run build
  Pop-Location
} elseif (-not (Test-Path "$Repo\kbe-platform\web\dist\index.html")) {
  Write-Host "没有 Node.js，也没有 web\dist：请在其他电脑构建前端后拷贝 kbe-platform\web\dist 过来" -ForegroundColor Yellow
}

if (-not (Test-Path "$Repo\kbe-local.toml")) {
  # 由 kbe-local 自己写配置（UTF-8 无 BOM）；路径都相对于项目文件夹
  & "$Repo\venv\Scripts\kbe-local" init --config "$Repo\kbe-local.toml" --web-dist "kbe-platform/web/dist"
}
# catia-mcp 已移到 stacks\catia\mcp：旧配置里写死的 catia_mcp_src = "catia-mcp" 改成新位置
$toml = "$Repo\kbe-local.toml"
$text = [IO.File]::ReadAllText($toml)
if ($text -match '(?m)^\s*catia_mcp_src\s*=\s*"catia-mcp"') {
  $text = $text -replace '(?m)^(\s*catia_mcp_src\s*=\s*)"catia-mcp"', '$1"stacks/catia/mcp"'
  [IO.File]::WriteAllText($toml, $text, (New-Object Text.UTF8Encoding $false))
  Write-Host "kbe-local.toml: catia_mcp_src 已改为 stacks/catia/mcp"
}
New-Item -ItemType Directory -Force "$Repo\logs" | Out-Null
Write-Host ""
Write-Host "安装完成。下一步（都在 $Repo 中）：" -ForegroundColor Green
Write-Host "  1. 编辑 kbe-local.toml 的 [llm]（接口地址、密钥、模型名），或复制 models.example.toml 为 models.toml"
Write-Host "  2. 双击 check-local.bat 检查大模型接口"
Write-Host "  3. 启动 CATIA，然后双击 start-local.bat（日志在 logs 文件夹）"
