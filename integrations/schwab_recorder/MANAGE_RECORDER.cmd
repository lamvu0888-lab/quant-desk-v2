@echo off
setlocal
cd /d "%~dp0"
:menu
echo.
echo 1 Status dashboard    2 Start           3 Stop safely     4 Restart
echo 5 Install at boot     6 Disable at boot 7 Edit settings   8 Open data
echo 9 Storage tools       0 Exit
set "choice="
set /p "choice=Select: "
if "%choice%"=="0" exit /b
if "%choice%"=="1" start "" "http://127.0.0.1:8766/recorder"
if "%choice%"=="2" powershell -NoProfile -ExecutionPolicy Bypass -File RECORDER_TASK.ps1 Start
if "%choice%"=="3" powershell -NoProfile -ExecutionPolicy Bypass -File RECORDER_TASK.ps1 Stop
if "%choice%"=="4" powershell -NoProfile -ExecutionPolicy Bypass -File RECORDER_TASK.ps1 Restart
if "%choice%"=="5" powershell -NoProfile -ExecutionPolicy Bypass -File RECORDER_TASK.ps1 Install
if "%choice%"=="6" powershell -NoProfile -ExecutionPolicy Bypass -File RECORDER_TASK.ps1 Disable
if "%choice%"=="7" start "" notepad.exe ".env"
if "%choice%"=="8" start "" explorer.exe "monitor_data\runtime"
if "%choice%"=="9" ".recorder-venv\Scripts\python.exe" recorder_archive.py --help
goto menu
