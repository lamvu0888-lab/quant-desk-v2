@echo off
setlocal
cd /d "%~dp0"
python -I Run.py practice-gate
exit /b %errorlevel%
