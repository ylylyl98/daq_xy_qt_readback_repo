@echo off
setlocal EnableDelayedExpansion

REM --------- DAQ XY UI one-click launcher (Windows) ----------
REM Refreshes the Desktop/Start-menu shortcuts, fast-forwards main from GitHub,
REM installs dependencies when they changed, then starts the app.
REM Usage (optional):
REM   Start_DAQ_XY_UI.bat Dev1 ao0 ao1
REM Defaults: Dev1 ao0 ao1

cd /d "%~dp0"

REM Keep the call and the exit on one line: the update may rewrite this file
REM while it runs, and cmd reads batch files line by line.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\start_source.ps1" %* & exit /b !errorlevel!
