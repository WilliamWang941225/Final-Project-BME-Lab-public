@echo off
setlocal
cd /d "%~dp0"
if not exist ".tmp" mkdir ".tmp"
set "TEMP=%~dp0.tmp"
set "TMP=%~dp0.tmp"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 (
        echo Python 3.12 is required. Install it and run setup.cmd again.
        pause
        exit /b 1
    )
)
".venv\Scripts\python.exe" -m ensurepip --upgrade
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install --cache-dir .cache\pip -r requirements.txt
if errorlevel 1 (
    echo Could not install game dependencies. Check the connection and retry setup.cmd.
    pause
    exit /b 1
)
echo Ready. Double-click play.cmd to play.
