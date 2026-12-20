@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>&1 || (echo Existing Python not available. Stop. & exit /b 1)
python -I Check.py
exit /b %errorlevel%
