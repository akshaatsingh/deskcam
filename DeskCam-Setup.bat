@echo off
setlocal
cd /d "%~dp0"
title DeskCam One-Click Setup

echo ============================================
echo   DeskCam - Wireless Phone Webcam Setup
echo ============================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo Python was not found on PATH. Checking py launcher...
    where py >nul 2>&1
    if errorlevel 1 (
        echo [!] Python 3.10+ is required.
        echo Opening https://www.python.org/downloads/ in your browser...
        start https://www.python.org/downloads/
        echo Please install Python (check "Add Python to PATH"^) and run DeskCam-Setup.bat again.
        pause
        exit /b 1
    )
    set "PY_CMD=py -3"
) else (
    set "PY_CMD=python"
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [!] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Virtual environment already exists.
)

echo [2/3] Installing DeskCam dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [!] Failed to install packages. Check your internet connection and retry.
    pause
    exit /b 1
)

echo [3/3] Creating Desktop shortcut...
powershell -NoProfile -Command "$s=(New-Object -COM WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\DeskCam.lnk'); $s.TargetPath='%~dp0DeskCam-Start.bat'; $s.WorkingDirectory='%~dp0'; $s.Description='DeskCam Wireless Phone Webcam'; $s.Save()" >nul 2>&1

echo.
echo ============================================
echo   Setup complete! Launching DeskCam...
echo ============================================
start "" "%~dp0DeskCam-Start.bat"
exit /b 0
