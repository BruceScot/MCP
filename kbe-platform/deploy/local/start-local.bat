@echo off
rem Start the KBE local edition (platform + bridge + browser). Start CATIA first.
cd /d "%~dp0"
"%~dp0venv\Scripts\kbe-local.exe" run --config "%~dp0kbe-local.toml"
pause
