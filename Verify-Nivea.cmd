@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -B tools\verify.py %*
set "STATUS=%ERRORLEVEL%"
pause
exit /b %STATUS%
