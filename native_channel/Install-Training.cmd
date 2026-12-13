@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\tools\Install-Game.ps1"
(echo Press any key to continue... & pause >nul)
