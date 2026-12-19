@echo off
setlocal
cd /d "%~dp0"
call build.cmd
if errorlevel 1 (
 echo Build or self-test failed. Stop and check compiler output and failure.txt.
 pause
 exit /b 1
)
start "" "%~dp0QDNativeMock.exe"
