@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv313\Scripts\python.exe" (
  echo Run install.bat first to create the project environment.
  pause
  exit /b 1
)
echo LeadGen AI: http://localhost:8005
echo Keep this window open. Codex is not required.
".venv313\Scripts\python.exe" run.py
if errorlevel 1 pause
