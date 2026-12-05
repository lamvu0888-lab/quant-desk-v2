@echo off
setlocal
cd /d "%~dp0"
title Quant Desk Schwab DOM
py -3 start_schwab_heatmap.py %*
if errorlevel 1 pause
