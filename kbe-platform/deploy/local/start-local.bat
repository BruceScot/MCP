@echo off
rem 启动 KBE 本地版（平台 + Bridge + 浏览器）。请先启动 CATIA。
cd /d "%~dp0"
"%~dp0venv\Scripts\kbe-local.exe" run --config "%~dp0kbe-local.toml"
pause
