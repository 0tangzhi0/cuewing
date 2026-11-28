@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 py -V:Astral/CPython3.12 -m venv .venv
    if errorlevel 1 goto failed
)
fc /b requirements.txt ".venv\replay-highlights-requirements.txt" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip --timeout 90 --retries 5 install -r requirements.txt
    if errorlevel 1 goto failed
    copy /y requirements.txt ".venv\replay-highlights-requirements.txt" >nul
    if errorlevel 1 goto failed
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py" "%~1"
exit /b 0

:failed
echo Setup could not finish. Python 3.12 x64 and an internet connection are required for initial setup.
pause
exit /b 1
