@echo off
rem KBE Bridge launcher. Starts app\kbe-bridge.exe; when the bridge exits with code 3 it has downloaded
rem a new version into staged\ (staged.ok present): swap it in, keep app.old, and start again.
rem If a freshly installed version fails at once, the previous one is restored.
rem bridge.toml next to this file (written by the web installer) is used when present.
setlocal
rem UTF-8 everywhere: the window shows Chinese the same on every PC, whatever its code page; logs go to logs\
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "KBE_BRIDGE_HOME=%~dp0"
if "%KBE_BRIDGE_HOME:~-1%"=="\" set "KBE_BRIDGE_HOME=%KBE_BRIDGE_HOME:~0,-1%"
set "H=%KBE_BRIDGE_HOME%"
set UPDATED=0

:start
if exist "%H%\staged.ok" call :install
set "CONF="
if exist "%H%\bridge.toml" set "CONF=--config "%H%\bridge.toml""
"%H%\app\kbe-bridge.exe" run %CONF%
set CODE=%ERRORLEVEL%
if "%CODE%"=="3" goto start
if "%CODE%"=="2" goto end
if "%CODE%"=="0" goto end
if "%UPDATED%"=="1" if exist "%H%\app.old" (
  echo The new KBE Bridge failed to start, going back to the previous version.
  rmdir /s /q "%H%\app"
  move "%H%\app.old" "%H%\app" >nul
  set UPDATED=0
  goto start
)

:end
rem One block: cmd reads it as a whole before this file is replaced by the new launcher.
(
  if exist "%H%\kbe-bridge.cmd.new" move /y "%H%\kbe-bridge.cmd.new" "%H%\kbe-bridge.cmd" >nul
  echo KBE Bridge stopped, exit code %CODE%.
  pause
  exit /b
)

rem Swap staged\ in for app\. A virus scanner can hold a file for a while, then "move" is refused: wait and retry.
rem When it does not work the installed version stays and is started again.
:install
del "%H%\staged.ok"
if exist "%H%\app.old" rmdir /s /q "%H%\app.old"
call :swap app app.old
if exist "%H%\app" goto swapfailed
call :swap staged app
if not exist "%H%\app" goto swapback
set UPDATED=1
echo KBE Bridge updated.
exit /b
:swapback
call :swap app.old app
:swapfailed
echo KBE Bridge could not be updated (files in use), starting the installed version.
exit /b

:swap
set TRIES=0
:swapagain
if exist "%H%\%2" exit /b
move "%H%\%1" "%H%\%2" >nul 2>nul
if not exist "%H%\%1" exit /b
set /a TRIES+=1
if %TRIES% geq 30 exit /b
ping -n 2 127.0.0.1 >nul
goto swapagain
