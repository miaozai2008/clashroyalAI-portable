@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Launch.ps1" -Mode device
set "result=%ERRORLEVEL%"
(echo Press any key to continue... & pause >nul)
exit /b %result%
