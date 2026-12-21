@echo off
setlocal
set "PYTHONOPTIMIZE="
set "PYTHONHOME="
set "PYTHONPATH="
cd /d "%~dp0" || exit /b 1
if not exist ".build-venv\Scripts\python.exe" goto prepare
".build-venv\Scripts\python.exe" -c "import sys,struct; assert sys.version_info >= (3,10) and struct.calcsize('P')==8; from PySide6 import QtWidgets" >nul 2>nul
if not errorlevel 1 goto launch
:prepare
call Prepare-Windows.cmd --no-pause
if errorlevel 1 exit /b 1
:launch
if /I "%~1"=="--portable-ssh" goto ssh_only
".build-venv\Scripts\python.exe" windows_launcher.py
goto finish
:ssh_only
".build-venv\Scripts\python.exe" windows_launcher.py --portable-ssh
:finish
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
