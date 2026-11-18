@echo off
setlocal
cd /d "%~dp0"
set PYGAME_HIDE_SUPPORT_PROMPT=1
if not exist ".venv\Scripts\python.exe" (
    call setup.cmd
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -c "import pygame, shapely" >nul 2>&1
if errorlevel 1 (
    call setup.cmd
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" "run_game.py" %*
if errorlevel 1 (
    echo.
    echo The game could not start. Please keep this message for troubleshooting.
    pause
)
