@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LAN Messenger Pro

set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"

set "PKG=lanmessenger"
if exist "%~dp0lanmessenger\launcher.py" (
  set "PKG=lanmessenger"
) else (
  if exist "%~dp0softrose\launcher.py" set "PKG=softrose"
)

if /i "%~1"=="setup" goto setup_mode

rem --- 1) a local .venv is preferred when it is healthy
if exist "%~dp0.venv" if not exist "%VENV_PY%" (
  echo   [LAN Messenger Pro] .venv has no interpreter - repairing ...
  call "%~dp0setup.bat" --quiet
)

if exist "%VENV_PY%" (
  "%VENV_PY%" -c "import sys, importlib; importlib.import_module('%PKG%.launcher'); raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
  if not errorlevel 1 goto run_venv
  echo   [LAN Messenger Pro] .venv is incomplete - repairing ...
  call "%~dp0setup.bat" --quiet
  "%VENV_PY%" -c "import sys, importlib; importlib.import_module('%PKG%.launcher'); raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
  if not errorlevel 1 goto run_venv
  echo   [LAN Messenger Pro] Repair failed - falling back to the system Python.
)

rem --- 2) packaged build: works without Python
if exist "%~dp0dist\LANMessengerPro.exe" (
  start "" "%~dp0dist\LANMessengerPro.exe" %*
  exit /b 0
)
if exist "%~dp0dist\SoftRose.exe" (
  start "" "%~dp0dist\SoftRose.exe" %*
  exit /b 0
)

rem --- 3) otherwise use a system-wide Python install
set "PY="
where py.exe >nul 2>nul && set "PY=py -3"
if not defined PY where python.exe >nul 2>nul && set "PY=python.exe"
if not defined PY goto missing

%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto missing

%PY% -c "import importlib; importlib.import_module('%PKG%.launcher')" >nul 2>nul
if errorlevel 1 goto broken

set "PYW="
for /f "delims=" %%P in ('%PY% -c "import os,sys;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set "PYW=%%P"
if defined PYW if exist "%PYW%" (
  start "" "%PYW%" -m %PKG%.launcher %*
  exit /b 0
)

start "" /min %PY% -m %PKG%.launcher %*
exit /b 0

:run_venv
if exist "%VENV_PYW%" (
  start "" "%VENV_PYW%" -m %PKG%.launcher %*
) else (
  start "" /min "%VENV_PY%" -m %PKG%.launcher %*
)
exit /b 0

:setup_mode
call "%~dp0setup.bat"
exit /b %errorlevel%

:broken
echo.
echo   LAN Messenger Pro could not start: the application files are incomplete.
echo   Keep LANMessengerPro.bat next to run.py and the %PKG% folder.
echo.
pause
exit /b 1

:missing
echo.
echo   LAN Messenger Pro needs Python 3.9 or newer.
echo.
echo   1. Install Python from https://www.python.org/downloads/windows/
echo   2. During setup tick "Add python.exe to PATH".
echo   3. Run LANMessengerPro.bat again (or run setup.bat to create .venv).
echo.
pause
exit /b 1