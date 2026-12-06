@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LAN Messenger Pro - environment setup

set "QUIET="
if /i "%~1"=="--quiet" set "QUIET=1"

set "VENV=%~dp0.venv"
set "VENV_PY=%VENV%\Scripts\python.exe"

set "PY="
where py.exe >nul 2>nul && set "PY=py -3"
if not defined PY where python.exe >nul 2>nul && set "PY=python.exe"
if not defined PY goto no_python

%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto no_python

if exist "%VENV_PY%" (
  "%VENV_PY%" -c "import sys" >nul 2>nul
  if not errorlevel 1 goto deps
  if not defined QUIET echo   [LAN Messenger Pro] Removing the broken .venv ...
  rmdir /s /q "%VENV%"
)

if not defined QUIET echo   [LAN Messenger Pro] Creating .venv ...
%PY% -m venv "%VENV%"
if errorlevel 1 goto venv_failed
if not exist "%VENV_PY%" goto venv_failed

:deps
"%VENV_PY%" -m pip --version >nul 2>nul
if errorlevel 1 (
  if not defined QUIET echo   [LAN Messenger Pro] Bootstrapping pip ...
  "%VENV_PY%" -m ensurepip --upgrade >nul 2>nul
)

if not exist "requirements.txt" goto done
if not defined QUIET echo   [LAN Messenger Pro] Installing packages from requirements.txt ...
"%VENV_PY%" -m pip install --disable-pip-version-check --retries 1 --timeout 15 -r requirements.txt
if errorlevel 1 goto deps_failed

:done
if not defined QUIET (
  echo.
  echo   .venv is ready: %VENV_PY%
  echo   Build the executable with build.bat
  echo.
)
exit /b 0

:deps_failed
echo.
echo   [LAN Messenger Pro] Could not install the build packages.
echo   The cryptography package is required for TLS and device identity.
echo   Connect to the internet and run setup.bat again.
echo.
exit /b 1

:venv_failed
echo.
echo   [LAN Messenger Pro] Could not create .venv.
echo   Check that Python 3.9+ is installed and this folder is writable.
echo.
exit /b 1

:no_python
echo.
echo   [LAN Messenger Pro] Python 3.9 or newer was not found.
echo   Install Python, then run setup.bat again.
echo.
exit /b 1
