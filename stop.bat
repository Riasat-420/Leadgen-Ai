@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-services.ps1"
echo.
echo Start the refreshed version with start.bat.
pause
