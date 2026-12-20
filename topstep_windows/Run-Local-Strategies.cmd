@echo off
setlocal
cd /d "%~dp0"
python -I Run.py local-strategies
exit /b %errorlevel%
