@echo off
setlocal DisableDelayedExpansion
powershell.exe -NoLogo -NoProfile -File "%~dp0INSTALL_MORNING_CHARTS.ps1"
if errorlevel 1 (
    echo Morning charts setup failed. Check the setup instructions.
    pause
    exit /b 1
)
pause
