@echo off
REM ---------------------------------------------------------------------------
REM  TUI-CLOCK launcher
REM  Creates a local virtual environment on first run, installs dependencies,
REM  then starts the overlay.  Double-click this file to run.
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"

REM -- pick a Python launcher (py preferred, else python) ----------------------
where py >nul 2>&1 && (set "PY=py") || (set "PY=python")

if not exist ".venv\Scripts\python.exe" (
    echo [TUI-CLOCK] Creating virtual environment...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [TUI-CLOCK] ERROR: Could not create venv. Is Python installed?
        echo             Get it from https://www.python.org/downloads/ ^(check "Add to PATH"^).
        pause
        exit /b 1
    )
    echo [TUI-CLOCK] Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo [TUI-CLOCK] Starting overlay...
".venv\Scripts\python.exe" tui_clock.py
REM Keep the console open if the app exited with an error, so the traceback
REM stays readable instead of the window vanishing.
if errorlevel 1 (
    echo.
    echo [TUI-CLOCK] The app exited with an error ^(code %errorlevel%^). See the message above.
    pause
)
endlocal
