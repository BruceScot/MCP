@echo off
rem Install KBE Bridge in this folder (where the package was unzipped). No administrator rights needed.
rem The package from the platform page ("download package") already holds bridge.toml with your connection token.
rem Creates "KBE Bridge" on the desktop (and, if you want, in the Startup folder) and starts it.
setlocal
set "H=%~dp0"
set "H=%H:~0,-1%"
if not exist "%H%\app\kbe-bridge.exe" goto noapp
if not exist "%H%\bridge.toml" goto noconf

set "DESK=%USERPROFILE%\Desktop"
for /f "tokens=2,*" %%a in ('reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders" /v Desktop 2^>nul ^| find "REG_"') do set "DESK=%%b"
> "%DESK%\KBE Bridge.cmd" echo @start "KBE Bridge" /min "%H%\kbe-bridge.cmd"
echo Desktop: "KBE Bridge" created.

choice /c YN /m "Start KBE Bridge automatically when you log on to Windows"
if errorlevel 2 goto start
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
for /f "tokens=2,*" %%a in ('reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders" /v Startup 2^>nul ^| find "REG_"') do set "STARTUP=%%b"
> "%STARTUP%\KBE Bridge.cmd" echo @start "KBE Bridge" /min "%H%\kbe-bridge.cmd"
echo Startup: "KBE Bridge" created.

:start
start "KBE Bridge" /min "%H%\kbe-bridge.cmd"
echo.
echo KBE Bridge is installed in %H% and running (minimized window in the taskbar).
echo Start CATIA; your computer then shows as online on the platform page.
pause
exit /b 0

:noapp
echo app\kbe-bridge.exe not found: unzip the whole package first, then run install.cmd in the unzipped folder.
pause
exit /b 1

:noconf
echo bridge.toml not found: download the package from the platform page (it includes your bridge.toml),
echo or download bridge.toml there and put it next to install.cmd.
pause
exit /b 1
