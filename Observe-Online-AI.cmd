@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Launch.ps1" -Mode observe
set "result=%ERRORLEVEL%"
if not "%result%"=="0" (echo Press any key to continue... & pause >nul)
exit /b %result%
