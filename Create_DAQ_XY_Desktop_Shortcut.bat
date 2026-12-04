@echo off
setlocal

REM Create the "DAQ XY Control (Source)" shortcuts (Desktop and Start menu) without
REM starting the app. Start_DAQ_XY_UI.bat does the same on every launch.
cd /d "%~dp0"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\create_source_shortcut.ps1"
set SHORTCUT_EXIT=%errorlevel%

echo.
echo Press any key to exit.
pause >nul
exit /b %SHORTCUT_EXIT%
