@echo off
setlocal
set "PYTHONOPTIMIZE="
set "PYTHONHOME="
set "PYTHONPATH="
cd /d "%~dp0" || exit /b 1
if not exist ".build-venv\Scripts\python.exe" (
  echo Run Prepare-Windows.cmd first.
  pause
  exit /b 1
)
set PYTHONFAULTHANDLER=1
".build-venv\Scripts\python.exe" tests\windows_qualification.py
set "result=%errorlevel%"
echo Exit: %result%
pause
exit /b %result%
