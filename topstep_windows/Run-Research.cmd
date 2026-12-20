@echo off
setlocal
cd /d "%~dp0"
python -I Run.py research
exit /b %errorlevel%
