@echo off
setlocal
cd /d "%~dp0"

set "QUIET=0"
if /i "%~1"=="--quiet" set "QUIET=1"

where py >nul 2>nul
if errorlevel 1 (
    echo Python 3.11 or newer is required.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    if "%QUIET%"=="0" pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python environment...
    py -m venv .venv
    if errorlevel 1 (
        echo Could not create the Python environment.
        if "%QUIET%"=="0" pause
        exit /b 1
    )
)

echo Installing dependencies ^(first run may take a minute^)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    if "%QUIET%"=="0" pause
    exit /b 1
)

echo ready> ".venv\.yt2mp3-ready"
echo.
echo Setup complete. Double-click run.bat to start YT to MP3.
if "%QUIET%"=="0" pause
exit /b 0
