@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 or newer from python.org, then run this again.
  pause & exit /b 1
)
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))"
if errorlevel 1 (
  echo Python 3.11 or newer is needed. Install it from python.org, then run this again.
  pause & exit /b 1
)
py -3 -m venv .venv || (pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install . || (pause & exit /b 1)
echo.
echo Testing with made-up data ...
".venv\Scripts\python.exe" -m busy_ledger_mcp verify --demo || (pause & exit /b 1)
echo.
echo Installed. Paste this into Claude Desktop: Settings, Developer, Edit Config. Then fill in your details.
echo.
".venv\Scripts\python.exe" -m busy_ledger_mcp config
pause
