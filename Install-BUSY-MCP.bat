@echo off
setlocal EnableExtensions DisableDelayedExpansion
title BUSY for Claude and ChatGPT
rem  One file, no administrator rights. Everything goes into %LOCALAPPDATA%\busy-ledger-mcp
rem  Run it again to update or change settings. Run it with the word  remove  to uninstall.

set "ROOT=%LOCALAPPDATA%\busy-ledger-mcp"
set "SYS=%SystemRoot%\System32"
set "PYEXE=%ROOT%\venv\Scripts\python.exe"
set "UV=%ROOT%\uv.exe"
set "UV_URL=https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl"
set "UV_SHA=bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3"
set "SOURCE=busy-ledger-mcp[pinned] @ https://github.com/tusharjain95/Busy-ledger-mcp/archive/refs/heads/main.zip"
set "UV_PYTHON_INSTALL_DIR=%ROOT%\python"
set "UV_CACHE_DIR=%ROOT%\cache"
set "UV_NO_CONFIG=1"
set "PYTHONUTF8=1"
rem  Use the files beside this installer when the whole project was downloaded.
if exist "%~dp0pyproject.toml" set "SOURCE=%~dp0.[pinned]"

echo.
echo  BUSY for Claude and ChatGPT  (read only: it can never change your BUSY data)
echo.

if /i "%~1"=="remove" goto :remove

if not exist "%ROOT%" mkdir "%ROOT%"
if exist "%UV%" goto :python
echo  [1/3] Getting the installer tool ...
"%SYS%\curl.exe" -fsSL --retry 3 -o "%ROOT%\uv.zip" "%UV_URL%" || goto :nonet
"%SYS%\certutil.exe" -hashfile "%ROOT%\uv.zip" SHA256 | "%SYS%\findstr.exe" /i /c:"%UV_SHA%" >nul || goto :badfile
"%SYS%\tar.exe" -xf "%ROOT%\uv.zip" -C "%ROOT%" --strip-components=2 "uv-0.14.0.data/scripts/uv.exe" || goto :failed
del "%ROOT%\uv.zip"

:python
echo  [2/3] Installing the program (the first time takes a few minutes) ...
rem  32-bit on purpose: BUSY and the Access driver built into Windows are both 32-bit.
"%UV%" venv --quiet --clear --python cpython-3.13-windows-x86-none "%ROOT%\venv" || goto :inuse
"%UV%" pip install --python "%PYEXE%" --quiet --reinstall-package busy-ledger-mcp --refresh-package busy-ledger-mcp "%SOURCE%" || goto :failed

:setup
echo  [3/3] Connecting to BUSY ...
"%PYEXE%" -m busy_ledger_mcp setup %*
set "RC=%ERRORLEVEL%"
goto :end

:remove
if exist "%PYEXE%" "%PYEXE%" -m busy_ledger_mcp remove
rd /s /q "%ROOT%" 2>nul
if exist "%ROOT%" (echo  Close Claude and ChatGPT, then run this again to delete the remaining files.) else echo  Uninstalled.
set "RC=0"
goto :end

:nonet
echo.
echo  Could not download. Check the internet connection, or whether your antivirus or firewall blocked it.
set "RC=1"
goto :end
:badfile
del "%ROOT%\uv.zip" 2>nul
echo.
echo  The download did not match its checksum, so it was deleted. Please try again.
set "RC=1"
goto :end
:inuse
echo.
echo  If Claude or ChatGPT is open, quit it fully (right-click its icon near the clock) and run this again.
set "RC=1"
goto :end
:failed
echo.
echo  Installation did not finish. The message above says why.
set "RC=1"

:end
echo.
if not defined BUSY_NO_PAUSE pause
exit /b %RC%
