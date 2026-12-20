@echo off
setlocal
chcp 65001 >nul
py -3 -B "%~dp0bridge\bridge.py" --chat --preview
if errorlevel 1 pause
endlocal
