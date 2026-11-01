@echo off
rem Starts the George's Scribbler companion. Keep this window open while you play.
cd /d "%~dp0"
uv run scribbler serve
pause
