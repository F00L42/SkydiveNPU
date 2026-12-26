@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run setup.ps1 first.
  pause
  exit /b 1
)
powershell.exe -NoProfile -File ".\deploy\open.ps1"
if errorlevel 1 pause
