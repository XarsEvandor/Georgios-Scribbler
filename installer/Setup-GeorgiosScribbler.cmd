@echo off
rem Double-click to install or update Georgios Scribbler.
rem Uses install.ps1 next to this file when there is one, otherwise the latest release's.
title Georgios Scribbler setup
setlocal
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%~dp0install.ps1" (
  "%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
) else (
  "%PS%" -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $f=Join-Path $env:TEMP 'georgios-scribbler-install.ps1'; Invoke-WebRequest 'https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download/install.ps1' -OutFile $f -UseBasicParsing; & $f %*; Remove-Item $f -ErrorAction SilentlyContinue"
)
echo.
pause
