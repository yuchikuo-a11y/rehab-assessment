@echo off
rem Reset the teacher password (data is kept). Double-click to run.
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 scripts\launcher.py --reset-password
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo.
    echo [ERROR] Python not found. Please install Python 3.10+ from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
  )
  python scripts\launcher.py --reset-password
)
echo.
pause
