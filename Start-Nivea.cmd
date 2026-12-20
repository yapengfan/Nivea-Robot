@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist "build\robot-desktop.dll" goto setup
if not exist "build\robot-speech.exe" goto setup
start "" ".venv\Scripts\pythonw.exe" -B bridge\studio.py %*
exit /b
:setup
echo Run Setup-Nivea.cmd in this folder first.
pause
exit /b 1
