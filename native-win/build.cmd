@echo off
setlocal
cd /d "%~dp0"
set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" exit /b 2
"%CSC%" /nologo /target:winexe /platform:x64 /optimize+ /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Core.dll /out:QDNativeMock.exe Executor.cs || exit /b 3
start "" /wait QDNativeMock.exe --self-test
if errorlevel 1 exit /b 4
type selftest.txt
