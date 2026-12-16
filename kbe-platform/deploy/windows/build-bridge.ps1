# 打包 KBE Bridge 安装包（在一台 Windows 构建机上运行，需要 Python 3.10 以上）
# 产物：dist\kbe-bridge-<版本>.zip，内含 app\（PyInstaller 打包的 Bridge，用户电脑不用装 Python）、
#       kbe-bridge.cmd（启动器，负责自动更新）、install.cmd（安装）、manifest.json。
# 发布：把 zip 拷到平台服务器上，运行  kbe-admin release bridge <zip>
# -WithPython：再带一个嵌入式 Python + pywin32（app\python），用于运行 Python 语言的 KBE 工具。
# -Version：安装包版本号（不填用源码中的 __version__）；-Python：用哪个 Python 打包（平台网页打包时传平台自己的 Python，
#   这样 Bridge 和 catia-mcp 包的 Python 版本一致）。
param(
  [string]$Repo = (Resolve-Path "$PSScriptRoot\..\..\..").Path,
  [string]$Out = "$PSScriptRoot\dist",
  [switch]$WithPython,
  [string]$PythonVersion = "3.12.8",
  [string]$Version = "",
  [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$bridge = "$Repo\kbe-platform\bridge"
$work = "$Out\work"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
if (Test-Path $work) { throw "cannot remove the old build folder $work (files in use?)" }
New-Item -ItemType Directory -Force $work | Out-Null

if ($Version) {
  # the bridge reports kbe_bridge.__version__ to the platform: build from a copy that carries the new version
  $copy = "$work\bridge-src"
  Copy-Item -Recurse $bridge $copy
  Remove-Item -Recurse -Force "$copy\build", "$copy\dist" -ErrorAction SilentlyContinue
  $init = "$copy\src\kbe_bridge\__init__.py"
  (Get-Content $init -Raw) -replace '__version__\s*=\s*"[^"]*"', "__version__ = `"$Version`"" | Set-Content -Encoding UTF8 $init
  $bridge = $copy
}
& $Python -m venv "$work\venv"
if ($LASTEXITCODE -ne 0) { throw "python -m venv failed" }
& "$work\venv\Scripts\pip" install --quiet pyinstaller "$Repo\stacks\catia\mcp" $bridge
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
$version = (& "$work\venv\Scripts\python" -c "import kbe_bridge; print(kbe_bridge.__version__)").Trim()

# mcp.cli is left out: it needs the optional typer and exits on import, which stops PyInstaller
Push-Location $bridge
& "$work\venv\Scripts\pyinstaller" --noconfirm --onedir --name kbe-bridge --distpath "$work\pyi" --workpath "$work\build" `
  --exclude-module catia_mcp --exclude-module mcp.cli --collect-submodules mcp.server --collect-submodules mcp.client `
  --collect-submodules mcp.shared --collect-submodules mcp.os --hidden-import mcp.types --collect-submodules pydantic `
  pyinstaller_entry.py
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { throw "PyInstaller failed" }

$pkg = "$work\pkg"
New-Item -ItemType Directory -Force $pkg | Out-Null
# PyInstaller has just written the exe: an indexer/scanner can hold it briefly (same as npm in install-local.ps1),
# so the rename may fail with "access denied" for a moment; retry a few times.
function Move-WithRetry([string]$Src, [string]$Dst, [int]$Tries = 6) {
  for ($i = 1; ; $i++) {
    try { Move-Item -LiteralPath $Src -Destination $Dst -ErrorAction Stop; return }
    catch { if ($i -ge $Tries) { throw }; Start-Sleep -Milliseconds 500 }
  }
}
Move-WithRetry "$work\pyi\kbe-bridge" "$pkg\app"
Copy-Item "$PSScriptRoot\bridge\kbe-bridge.cmd", "$PSScriptRoot\bridge\install.cmd" $pkg

$py = $null
if ($WithPython) {
  # 嵌入式 Python：解压到 app\python，打开 site（读取 site-packages 和 pywin32 的 .pth），再装 pywin32
  $zip = "$work\python-embed.zip"
  # python.org 在部分内网/现场网络里连不上（SSL 被断开），按顺序试官方源和国内镜像，每个试两次
  $urls = @(
    "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip",
    "https://mirrors.huaweicloud.com/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip",
    "https://mirrors.tuna.tsinghua.edu.cn/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
  )
  $downloaded = $false
  foreach ($url in $urls) {
    for ($try = 1; $try -le 2 -and -not $downloaded; $try++) {
      try {
        Invoke-WebRequest $url -OutFile $zip -UseBasicParsing -TimeoutSec 180 -ErrorAction Stop
        $downloaded = (Test-Path $zip) -and (Get-Item $zip).Length -gt 1MB
        if (-not $downloaded) { Write-Host "下载不完整：$url" -ForegroundColor Yellow }
      } catch {
        Write-Host "下载失败（第 $try 次）：$url — $($_.Exception.Message)" -ForegroundColor Yellow
      }
      if (-not $downloaded) { Remove-Item $zip -ErrorAction SilentlyContinue; Start-Sleep -Seconds 1 }
    }
    if ($downloaded) { break }
  }
  if (-not $downloaded) { throw "python $PythonVersion embed zip download failed" }
  Expand-Archive $zip "$pkg\app\python"
  $pth = Get-ChildItem "$pkg\app\python\python*._pth" | Select-Object -First 1
  Add-Content $pth.FullName "Lib\site-packages`r`nimport site"
  & "$work\venv\Scripts\pip" install --quiet --target "$pkg\app\python\Lib\site-packages" pywin32
  if ($LASTEXITCODE -ne 0) { throw "pip install pywin32 failed" }
  # Pythonwin is the pywin32 editor (scintilla.dll etc.); KBE tools only need win32com
  Remove-Item -Recurse -Force "$pkg\app\python\Lib\site-packages\pythonwin" -ErrorAction SilentlyContinue
  $py = $PythonVersion
}

@{ kind = "kbe-bridge"; version = $version; built_at = (Get-Date).ToString("s"); python = $py } |
  ConvertTo-Json | Set-Content -Encoding UTF8 "$pkg\manifest.json"
Set-Content -Encoding ASCII "$pkg\README.txt" @"
KBE Bridge $version
On the platform page (My computer), download the package: it already holds your bridge.toml.
Unzip it into the folder to install to and double-click install.cmd; then start CATIA.
(With this zip from the server instead: put bridge.toml from the platform page next to install.cmd first.)
"@

$zipOut = "$Out\kbe-bridge-$version.zip"
Remove-Item $zipOut -ErrorAction SilentlyContinue
# not Compress-Archive: it fails on a file a scanner holds for a moment (zip_dir.py waits and retries)
& "$work\venv\Scripts\python" "$PSScriptRoot\zip_dir.py" $pkg $zipOut
if ($LASTEXITCODE -ne 0) { throw "zip failed" }
Write-Host "安装包：$zipOut"
Write-Host "网页上的「打包并发布」会自动发布；在命令行打包时，在平台电脑上运行：kbe-admin release bridge `"$zipOut`""
