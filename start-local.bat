@echo off
rem Start the KBE local edition (platform + bridge + browser). Start CATIA first.
rem Everything is in this folder: venv, kbe-local.toml, models.toml, data, work, logs.
rem Extra arguments are passed on, e.g.: start-local.bat --fake-catia
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\kbe-local.exe" (
  echo venv not found: run install-local.bat first
  pause
  exit /b 1
)
"%~dp0venv\Scripts\kbe-local.exe" run --config "%~dp0kbe-local.toml" %*
pause
