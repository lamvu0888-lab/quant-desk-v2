@echo off
setlocal
cd /d "%~dp0"
python -I Run.py simulation
exit /b %errorlevel%
