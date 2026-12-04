@echo off
rem Test the LLM endpoint configured in kbe-local.toml / models.toml (chat, JSON, tool calls).
cd /d "%~dp0"
"%~dp0venv\Scripts\kbe-local.exe" check --config "%~dp0kbe-local.toml"
pause
