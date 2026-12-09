@echo off
rem Double-click to install the Monsters & Memories hand-drawn atlas.
rem Pass options through, e.g.:  install.cmd -NoPdf    install.cmd -Uninstall
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
