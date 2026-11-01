@echo off
rem Starts the George's Scribbler companion from this checkout, for development.
rem Installed copies run behind the feather icon instead; see the README.
cd /d "%~dp0"
uv run --extra cuda scribbler serve
pause
