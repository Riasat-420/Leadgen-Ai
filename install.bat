@echo off
setlocal
cd /d "%~dp0"

set "PYTHON="
py -3.13 --version >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3.13"
if defined PYTHON goto setup

where winget >nul 2>&1
if errorlevel 1 goto missing_python
echo Python 3.13 was not found. Installing it for the current Windows user...
winget install --id Python.Python.3.13 --exact --scope user --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto failed
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%PYTHON%" goto setup
set "PYTHON=py -3.13"
%PYTHON% --version >nul 2>&1
if errorlevel 1 goto missing_python

:setup
echo Creating the Leadgen virtual environment...
%PYTHON% -m venv .venv313
if errorlevel 1 goto failed
".venv313\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv313\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv313\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto failed
if not exist .env copy .env.example .env >nul
if not exist outputs mkdir outputs
echo.
echo Installation complete. No paid API keys are required for the local workflow.
echo Run start.bat and open http://localhost:8005
exit /b 0

:missing_python
echo Python 3.13 could not be installed automatically.
echo Install Python 3.13 from python.org or install winget, then run install.bat again.
exit /b 1

:failed
echo Installation failed. Review the error above and run install.bat again.
exit /b 1
