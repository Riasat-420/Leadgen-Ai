@echo off
setlocal
cd /d "%~dp0"
py -3.13 -m venv .venv313
if errorlevel 1 goto failed
".venv313\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv313\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto failed
if not exist .env copy .env.example .env
echo Installation complete. Run start.bat and open http://localhost:8005
pause
exit /b 0
:failed
echo Installation failed. Install Python 3.13 and check the error above.
pause
exit /b 1
