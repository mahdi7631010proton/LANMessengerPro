@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LAN Messenger Pro - build executable

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

rem --- Resolve package folder (new name first, legacy second)
set "PKG=lanmessenger"
if exist "%~dp0lanmessenger\web" (
  set "PKG=lanmessenger"
) else (
  if exist "%~dp0softrose\web" set "PKG=softrose"
)

rem --- Resolve the application icon (new name first, legacy second)
set "ICON=%~dp0LANMessengerPro.ico"
if not exist "%ICON%" set "ICON=%~dp0lanmessenger.ico"
if not exist "%ICON%" set "ICON=%~dp0softrose.ico"

if not exist "%VENV_PY%" (
  call "%~dp0setup.bat"
  if not exist "%VENV_PY%" goto failed
)

"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 call "%~dp0setup.bat"
"%VENV_PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 goto no_pyinstaller

if not exist "%~dp0%PKG%\web" goto no_package

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo   [LAN Messenger Pro] Building dist\LANMessengerPro.exe from package "%PKG%" ...

if exist "%ICON%" (
  "%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name LANMessengerPro ^
    --icon "%ICON%" ^
    --add-data "%~dp0%PKG%\web;%PKG%\web" ^
    --add-data "%ICON%;." ^
    --distpath "%~dp0dist" --workpath "%~dp0build" --specpath "%~dp0build" ^
    "%~dp0run.py"
) else (
  echo   [LAN Messenger Pro] No .ico found - building without a custom icon.
  "%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name LANMessengerPro ^
    --add-data "%~dp0%PKG%\web;%PKG%\web" ^
    --distpath "%~dp0dist" --workpath "%~dp0build" --specpath "%~dp0build" ^
    "%~dp0run.py"
)
if errorlevel 1 goto failed

echo.
echo   Done: %~dp0dist\LANMessengerPro.exe
echo.
exit /b 0

:no_package
echo.
echo   [LAN Messenger Pro] Could not find the "%PKG%\web" folder next to build.bat.
echo   Make sure the package folder (lanmessenger or softrose) is present.
echo.
exit /b 1

:no_pyinstaller
echo.
echo   [LAN Messenger Pro] PyInstaller is not installed in .venv.
echo   Run setup.bat with internet access, then build.bat again.
echo.
exit /b 1

:failed
echo.
echo   [LAN Messenger Pro] Build failed. See the messages above.
echo.
exit /b 1
