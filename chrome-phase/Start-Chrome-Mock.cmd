@echo off
setlocal
cd /d "%~dp0"
set "FX=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319"
"%FX%\csc.exe" /nologo /platform:x64 /target:exe /out:QDChromeMock.exe /r:"%FX%\WPF\UIAutomationClient.dll" /r:"%FX%\WPF\UIAutomationTypes.dll" /r:"%FX%\WPF\WindowsBase.dll" /r:System.Core.dll ChromeMock.cs
if errorlevel 1 goto done
QDChromeMock.exe
:done
pause
