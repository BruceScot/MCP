@echo off
rem Install the KBE local edition into this folder (venv, kbe-local.toml, web build).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-local.ps1"
pause
