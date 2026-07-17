@echo off
REM ---------------------------------------------------------------------------
REM  Build the single-file Windows executable (dist\TUI-CLOCK.exe).
REM  Requires the local .venv (run.bat creates it) with PyInstaller installed:
REM      .venv\Scripts\python -m pip install pyinstaller
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pyinstaller.exe" (
    echo Installing PyInstaller...
    ".venv\Scripts\python.exe" -m pip install pyinstaller
)
".venv\Scripts\pyinstaller.exe" --noconfirm --onefile --windowed --name "TUI-CLOCK" ^
  --add-data "assets/fonts;assets/fonts" ^
  --add-data "tick.mp3;." ^
  --add-data "siren.mp3;." ^
  --hidden-import PyQt6.QtMultimedia ^
  tui_clock.py
echo.
echo Done. The single-file app is at:  dist\TUI-CLOCK.exe
pause
endlocal
