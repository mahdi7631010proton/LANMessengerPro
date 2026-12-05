@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SoftRose - build executable

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
  call "%~dp0setup.bat"
  if not exist "%VENV_PY%" goto failed
)

"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 call "%~dp0setup.bat"
"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 goto no_pyinstaller

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo   [SoftRose] Building dist\SoftRose.exe ...
"%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name SoftRose --icon "%~dp0softrose.ico" --add-data "%~dp0softrose\web;softrose\web" --add-data "%~dp0softrose.ico;." --distpath "%~dp0dist" --workpath "%~dp0build" --specpath "%~dp0build" "%~dp0run.py"
if errorlevel 1 goto failed

echo.
echo   Done: %~dp0dist\SoftRose.exe
echo.
exit /b 0

:no_pyinstaller
echo.
echo   [SoftRose] PyInstaller is not installed in .venv.
echo   Run setup.bat with internet access, then build.bat again.
echo.
exit /b 1

:failed
echo.
echo   [SoftRose] Build failed. See the messages above.
echo.
exit /b 1
