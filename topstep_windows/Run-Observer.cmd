@echo off
setlocal
cd /d "%~dp0"
python -I Run.py observer
exit /b %errorlevel%
