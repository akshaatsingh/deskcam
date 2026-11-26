@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo DeskCam is not set up yet. Running DeskCam-Setup.bat...
    call "%~dp0DeskCam-Setup.bat"
    exit /b 0
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
) else (
    ".venv\Scripts\python.exe" "%~dp0main.py"
)
