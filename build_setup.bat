@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LAN Messenger Pro - build installer

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

rem --- Resolve the application icon (new name first, legacy second)
set "ICON=%~dp0LANMessengerPro.ico"
if not exist "%ICON%" set "ICON=%~dp0lanmessenger.ico"
if not exist "%ICON%" set "ICON=%~dp0softrose.ico"

if not exist "%VENV_PY%" call "%~dp0setup.bat" --quiet
if not exist "%VENV_PY%" goto no_venv

"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 call "%~dp0setup.bat" --quiet
"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 goto no_pyinstaller

if not exist "%~dp0dist\LANMessengerPro.exe" (
  call "%~dp0build.bat"
  if not exist "%~dp0dist\LANMessengerPro.exe" goto failed
)

if not exist "%~dp0deploy.ps1" goto no_deploy

if exist "%~dp0build-setup" rmdir /s /q "%~dp0build-setup"

echo   [LAN Messenger Pro] Building dist\LANMessengerProSetup.exe ...

set "EXTRA="
if exist "%~dp0README.md" set "EXTRA=%EXTRA% --add-data "%~dp0README.md;.""
if exist "%ICON%" set "EXTRA=%EXTRA% --add-data "%ICON%;.""

if exist "%ICON%" (
  "%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name LANMessengerProSetup ^
    --icon "%ICON%" ^
    --add-binary "%~dp0dist\LANMessengerPro.exe;." ^
    --add-data "%~dp0deploy.ps1;." ^
    %EXTRA% ^
    --distpath "%~dp0dist" --workpath "%~dp0build-setup" --specpath "%~dp0build-setup" ^
    "%~dp0installer.py"
) else (
  echo   [LAN Messenger Pro] No .ico found - building the installer without a custom icon.
  "%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name LANMessengerProSetup ^
    --add-binary "%~dp0dist\LANMessengerPro.exe;." ^
    --add-data "%~dp0deploy.ps1;." ^
    %EXTRA% ^
    --distpath "%~dp0dist" --workpath "%~dp0build-setup" --specpath "%~dp0build-setup" ^
    "%~dp0installer.py"
)
if errorlevel 1 goto failed

echo.
echo   Done: %~dp0dist\LANMessengerProSetup.exe
echo.
echo   Copy this single file to each computer and run it once.
echo.
exit /b 0

:no_deploy
echo.
echo   [LAN Messenger Pro] deploy.ps1 was not found next to build_setup.bat.
echo   The installer cannot be built without it.
echo.
exit /b 1

:no_venv
echo.
echo   [LAN Messenger Pro] Python venv is missing. Run setup.bat first.
echo.
exit /b 1

:no_pyinstaller
echo.
echo   [LAN Messenger Pro] PyInstaller is not installed. Run setup.bat with internet access.
echo.
exit /b 1

:failed
echo.
echo   [LAN Messenger Pro] Installer build failed. See the messages above.
echo.
exit /b 1
