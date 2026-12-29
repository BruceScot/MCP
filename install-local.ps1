# KBE 本地版安装（单台 Windows 电脑演示，普通用户权限）。一切都在项目文件夹（本文件所在的目录）里：
#   venv\            Python 环境          kbe-local.toml  配置（首次安装时生成）   models.toml  多模型配置（可选）
#   data\            数据库、发布的工具    work\           宏、程序、测试模型       logs\        日志
#   start-local.bat  启动                 check-local.bat 检查大模型接口
# 前提：Python 3.11+（64 位，安装时勾选 Add to PATH）；Node.js 20+（只在构建前端时需要，也可以从别处拷贝 web\dist）
# 运行：双击 install-local.bat，或 powershell -ExecutionPolicy Bypass -File install-local.ps1
param(
  [string]$Repo = $PSScriptRoot   # 项目文件夹（含 platform、pipeline、shared、stacks）
)
$ErrorActionPreference = "Stop"
Set-Location $Repo

if (-not (Test-Path "$Repo\venv\Scripts\python.exe")) { python -m venv "$Repo\venv" }
& "$Repo\venv\Scripts\python" -m pip install --upgrade pip
& "$Repo\venv\Scripts\pip" install "$Repo\stacks\catia\mcp" "$Repo\shared\server[postgres]" "$Repo\platform\server" "$Repo\pipeline\server" "$Repo\stacks\catia\stack" "$Repo\stacks\teamcenter\stack" "$Repo\platform\bridge"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
# 向量服务以前从 kbe-platform\embed 安装（pip install -e），文件夹移走后要重新登记位置；不动 PyTorch 和模型
if (Test-Path "$Repo\venv\Scripts\kbe-embed.exe") {
  & "$Repo\venv\Scripts\pip" install --no-deps -e "$Repo\pipeline\embed"
  if ($LASTEXITCODE -ne 0) { throw "pip install kbe-embed failed" }
}

if (Get-Command npm -ErrorAction SilentlyContinue) {
  Push-Location "$Repo\platform\web"
  npm ci
  npm run build
  Pop-Location
} elseif (-not (Test-Path "$Repo\platform\web\dist\index.html")) {
  Write-Host "没有 Node.js，也没有 web\dist：请在其他电脑构建前端后拷贝 platform\web\dist 过来" -ForegroundColor Yellow
}

if (-not (Test-Path "$Repo\kbe-local.toml")) {
  # 由 kbe-local 自己写配置（UTF-8 无 BOM）；路径都相对于项目文件夹
  & "$Repo\venv\Scripts\kbe-local" init --config "$Repo\kbe-local.toml" --web-dist "platform/web/dist"
}
# catia-mcp 已移到 stacks\catia\mcp：旧配置里写死的 catia_mcp_src = "catia-mcp" 改成新位置
$toml = "$Repo\kbe-local.toml"
$text = [IO.File]::ReadAllText($toml)
if ($text -match '(?m)^\s*catia_mcp_src\s*=\s*"catia-mcp"') {
  $text = $text -replace '(?m)^(\s*catia_mcp_src\s*=\s*)"catia-mcp"', '$1"stacks/catia/mcp"'
  [IO.File]::WriteAllText($toml, $text, (New-Object Text.UTF8Encoding $false))
  Write-Host "kbe-local.toml: catia_mcp_src 已改为 stacks/catia/mcp"
}
# 前端已移到 platform\web：旧配置里的 web_dist 仍指向 kbe-platform，会一直打开旧网页
if ($text -match '(?m)^\s*web_dist\s*=.*kbe-platform[/\\]+web') {
  $text = $text -replace '(?m)^(\s*web_dist\s*=.*?)kbe-platform([/\\]+web)', '$1platform$2'
  [IO.File]::WriteAllText($toml, $text, (New-Object Text.UTF8Encoding $false))
  Write-Host "kbe-local.toml: web_dist 已改为 platform/web/dist"
}
New-Item -ItemType Directory -Force "$Repo\logs" | Out-Null
Write-Host ""
Write-Host "安装完成。下一步（都在 $Repo 中）：" -ForegroundColor Green
Write-Host "  1. 编辑 kbe-local.toml 的 [llm]（接口地址、密钥、模型名），或复制 models.example.toml 为 models.toml"
Write-Host "  2. 双击 check-local.bat 检查大模型接口"
Write-Host "  3. 启动 CATIA，然后双击 start-local.bat（日志在 logs 文件夹）"
