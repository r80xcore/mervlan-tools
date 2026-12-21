@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".build-venv\Scripts\python.exe" (
  echo No prepared source environment. Run Prepare-Windows.cmd first.
  echo For a portable executable, use its --diagnostics option instead.
  pause
  exit /b 1
)
".build-venv\Scripts\python.exe" -E -B windows_launcher.py --diagnostics
if not errorlevel 1 exit /b 0
echo Review the checks above. If Python could not start, move .build-venv aside and run Prepare-Windows.cmd.
pause
exit /b 1
