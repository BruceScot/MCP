@echo off
rem Install KBE Bridge for the current Windows user (no administrator rights needed).
rem Put bridge.toml (downloaded from the platform, "my config file") next to this file before running it.
setlocal
set "SRC=%~dp0"
set "DEST=%LOCALAPPDATA%\KBE\bridge"
set "CONF=%APPDATA%\KBE"
if not exist "%SRC%app\kbe-bridge.exe" (
  echo app\kbe-bridge.exe not found. Unzip the whole package first.
  pause
  exit /b 1
)
if not exist "%DEST%" mkdir "%DEST%"
if exist "%DEST%\app" rmdir /s /q "%DEST%\app"
xcopy "%SRC%app" "%DEST%\app\" /e /i /q /y >nul
copy /y "%SRC%kbe-bridge.cmd" "%DEST%\kbe-bridge.cmd" >nul
if not exist "%CONF%" mkdir "%CONF%"
if exist "%SRC%bridge.toml" (
  if exist "%CONF%\bridge.toml" copy /y "%CONF%\bridge.toml" "%CONF%\bridge.toml.bak" >nul
  copy /y "%SRC%bridge.toml" "%CONF%\bridge.toml" >nul
  echo Config installed: %CONF%\bridge.toml
) else (
  if not exist "%CONF%\bridge.toml" echo No bridge.toml next to install.cmd: download it from the platform page and run install.cmd again.
)
> "%USERPROFILE%\Desktop\KBE Bridge.cmd" echo @start "KBE Bridge" "%DEST%\kbe-bridge.cmd"
echo.
echo KBE Bridge installed in %DEST%
echo Start CATIA, then double-click "KBE Bridge" on the desktop.
pause
endlocal
