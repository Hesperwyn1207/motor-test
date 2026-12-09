@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -File "%~dp0install_shortcut.ps1"
pause
