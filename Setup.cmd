@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Setup.ps1"
set "result=%ERRORLEVEL%"
if not "%result%"=="0" (echo Press any key to continue... & pause >nul)
exit /b %result%
