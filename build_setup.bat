@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SoftRose - build installer

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if not exist "%VENV_PY%" call "%~dp0setup.bat" --quiet
if not exist "%VENV_PY%" goto no_venv

"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 call "%~dp0setup.bat" --quiet
"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 goto no_pyinstaller

if not exist "%~dp0dist\SoftRose.exe" (
  call "%~dp0build.bat"
  if not exist "%~dp0dist\SoftRose.exe" goto failed
)

if exist "%~dp0build-setup" rmdir /s /q "%~dp0build-setup"

echo   [SoftRose] Building dist\SoftRoseSetup.exe ...
"%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name SoftRoseSetup --icon "%~dp0softrose.ico" --add-binary "%~dp0dist\SoftRose.exe;." --add-data "%~dp0deploy.ps1;." --add-data "%~dp0README.md;." --add-data "%~dp0softrose.ico;." --distpath "%~dp0dist" --workpath "%~dp0build-setup" --specpath "%~dp0build-setup" "%~dp0installer.py"
if errorlevel 1 goto failed

echo.
echo   Done: %~dp0dist\SoftRoseSetup.exe
echo.
exit /b 0

:no_venv
echo.
echo   [SoftRose] Python venv is missing. Run setup.bat first.
echo.
exit /b 1

:no_pyinstaller
echo.
echo   [SoftRose] PyInstaller is not installed. Run setup.bat with internet access.
echo.
exit /b 1

:failed
echo.
echo   [SoftRose] Installer build failed. See the messages above.
echo.
exit /b 1
