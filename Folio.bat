@echo off
rem Double-click to open Folio. pythonw runs Python without a console window.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Folio is not set up yet. See README.md, section "First-time setup".
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" app.py
