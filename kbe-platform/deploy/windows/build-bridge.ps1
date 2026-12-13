# 打包 KBE Bridge 安装包（在一台 Windows 构建机上运行，需要 Python 3.10 以上）
# 产物：dist\kbe-bridge-<版本>.zip，内含 app\（PyInstaller 打包的 Bridge，用户电脑不用装 Python）、
#       kbe-bridge.cmd（启动器，负责自动更新）、install.cmd（安装）、manifest.json。
# 发布：把 zip 拷到平台服务器上，运行  kbe-admin release bridge <zip>
# -WithPython：再带一个嵌入式 Python + pywin32（app\python），用于运行 Python 语言的 KBE 工具。
param(
  [string]$Repo = (Resolve-Path "$PSScriptRoot\..\..\..").Path,
  [string]$Out = "$PSScriptRoot\dist",
  [switch]$WithPython,
  [string]$PythonVersion = "3.12.8"
)
$ErrorActionPreference = "Stop"
$bridge = "$Repo\kbe-platform\bridge"
$work = "$Out\work"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $work | Out-Null

python -m venv "$work\venv"
& "$work\venv\Scripts\pip" install --quiet pyinstaller "$Repo\catia-mcp" $bridge
$version = (& "$work\venv\Scripts\python" -c "import kbe_bridge; print(kbe_bridge.__version__)").Trim()

Push-Location $bridge
& "$work\venv\Scripts\pyinstaller" --noconfirm --onedir --name kbe-bridge --distpath "$work\pyi" --workpath "$work\build" `
  --exclude-module catia_mcp --collect-submodules mcp --collect-submodules pydantic pyinstaller_entry.py
Pop-Location

$pkg = "$work\pkg"
New-Item -ItemType Directory -Force $pkg | Out-Null
Move-Item "$work\pyi\kbe-bridge" "$pkg\app"
Copy-Item "$PSScriptRoot\bridge\kbe-bridge.cmd", "$PSScriptRoot\bridge\install.cmd" $pkg

$py = $null
if ($WithPython) {
  # 嵌入式 Python：解压到 app\python，打开 site（读取 site-packages 和 pywin32 的 .pth），再装 pywin32
  $zip = "$work\python-embed.zip"
  Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -OutFile $zip
  Expand-Archive $zip "$pkg\app\python"
  $pth = Get-ChildItem "$pkg\app\python\python*._pth" | Select-Object -First 1
  Add-Content $pth.FullName "Lib\site-packages`r`nimport site"
  & "$work\venv\Scripts\pip" install --quiet --target "$pkg\app\python\Lib\site-packages" pywin32
  $py = $PythonVersion
}

@{ kind = "kbe-bridge"; version = $version; built_at = (Get-Date).ToString("s"); python = $py } |
  ConvertTo-Json | Set-Content -Encoding UTF8 "$pkg\manifest.json"
Set-Content -Encoding ASCII "$pkg\README.txt" @"
KBE Bridge $version
1. Download "my config file" (bridge.toml) from the platform page and put it next to install.cmd.
2. Double-click install.cmd.
3. Start CATIA, then double-click "KBE Bridge" on the desktop.
"@

$zipOut = "$Out\kbe-bridge-$version.zip"
Remove-Item $zipOut -ErrorAction SilentlyContinue
Compress-Archive -Path "$pkg\*" -DestinationPath $zipOut
Write-Host "安装包：$zipOut"
Write-Host "在平台服务器上发布：kbe-admin release bridge `"$zipOut`""
