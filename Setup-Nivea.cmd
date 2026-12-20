@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "tools\setup.ps1" %*
if errorlevel 1 (
  echo Setup failed. See output above.
  pause
  exit /b 1
)
echo Ready. Open Start-Nivea.cmd to launch.
pause
