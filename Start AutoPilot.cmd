@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B scripts\launch_windows.py %*
) else (
    where py >nul 2>nul
    if errorlevel 1 (
        python -B scripts\launch_windows.py %*
    ) else (
        py -3 -B scripts\launch_windows.py %*
    )
)
if errorlevel 1 (
    echo Check Python 3.10 or newer, Node.js and the messages above. Your history was not removed.
    pause
    exit /b 1
)
