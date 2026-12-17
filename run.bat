@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\.yt2mp3-ready" (
    call setup.bat --quiet
    if errorlevel 1 (
        echo.
        echo Setup did not finish, so the app could not start.
        pause
        exit /b 1
    )
)

if not "%~1"=="" (
    rem Run with arguments in this console, e.g. run.bat --cli URL
    ".venv\Scripts\python.exe" "yt2mp3.py" %*
    exit /b %errorlevel%
)

start "" ".venv\Scripts\pythonw.exe" "yt2mp3.py"
exit /b 0
