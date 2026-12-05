@echo off
setlocal
cd /d "%~dp0"
py -3 start_schwab_heatmap.py --setup-this-pc
pause
