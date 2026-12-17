@echo off
title Offline Translator
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run install.bat first.
  pause
  exit /b 1
)
set PYTHONUTF8=1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\ensure_ollama.ps1"
echo Offline Translator is running at http://127.0.0.1:8765 - keep this window open. Close it to stop.
".venv\Scripts\python.exe" -m otranslate.desktop %*
pause
