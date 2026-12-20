@echo off
setlocal
cd /d "%~dp0"
python -I Review.py
exit /b %errorlevel%
