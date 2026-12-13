@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Run.ps1" -Mode skill
set "result=%ERRORLEVEL%"
(echo Press any key to continue... & pause >nul)
exit /b %result%
