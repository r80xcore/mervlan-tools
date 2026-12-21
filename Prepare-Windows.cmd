@echo off
setlocal
set "PYTHONOPTIMIZE="
set "PYTHONHOME="
set "PYTHONPATH="
cd /d "%~dp0" || exit /b 1
if exist ".build-venv\Scripts\python.exe" goto validate
call :find_python
if not errorlevel 1 goto create
echo 64-bit Python 3.10+ is needed for source/build use only. Python 3.13 recommended.
echo Official manual download: https://www.python.org/downloads/windows/
where winget.exe >nul 2>nul
if errorlevel 1 goto manual
call :ask "Python 3.13 (64-bit) is recommended for this source build. Install it for the current Windows user using winget? The finished portable EXE will not require a separate Python installation."
if "%errorlevel%"=="1" goto manual
if not "%errorlevel%"=="0" goto prompt_failed
winget install --id Python.Python.3.13 -e --scope user
if errorlevel 1 goto failed
call :find_python
if errorlevel 1 goto refresh
:create
%PYTHON_CMD% -m venv .build-venv
if errorlevel 1 goto failed
:validate
".build-venv\Scripts\python.exe" -c "import sys,struct; assert sys.version_info >= (3,10) and struct.calcsize('P')==8, 'Use 64-bit Python 3.10 or newer'"
if errorlevel 1 goto failed
".build-venv\Scripts\python.exe" -c "from PySide6 import QtWidgets" >nul 2>nul
if not errorlevel 1 goto ready
echo Qt is missing from the folder-local build environment.
call :ask "The graphical Qt components are missing. Download PySide6 into this folder-local Python environment? No MerVLAN Tools installation is performed."
if "%errorlevel%"=="1" goto cancelled
if not "%errorlevel%"=="0" goto prompt_failed
".build-venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-gui.txt
if errorlevel 1 goto failed
".build-venv\Scripts\python.exe" -c "from PySide6 import QtWidgets"
if errorlevel 1 goto failed
:ready
echo Local build environment ready. No MerVLAN Tools installation performed.
if /I not "%~1"=="--no-pause" pause
exit /b 0
:find_python
set "PYTHON_CMD=py -3"
%PYTHON_CMD% -c "import sys,struct; assert sys.version_info >= (3,10) and struct.calcsize('P')==8" >nul 2>nul
if not errorlevel 1 exit /b 0
set "PYTHON_CMD=python"
%PYTHON_CMD% -c "import sys,struct; assert sys.version_info >= (3,10) and struct.calcsize('P')==8" >nul 2>nul
if not errorlevel 1 exit /b 0
rem Standard per-user Python 3.13 location also works before PATH refresh.
set PYTHON_CMD="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist %PYTHON_CMD% exit /b 1
%PYTHON_CMD% -c "import sys,struct; assert sys.version_info >= (3,10) and struct.calcsize('P')==8" >nul 2>nul
exit /b %errorlevel%
:refresh
echo Python was installed but is not visible in this terminal. Reopen Launch-Windows.cmd to continue.
pause
exit /b 1
:manual
echo Install Python manually, enable Add Python to PATH if offered, then reopen Launch-Windows.cmd.
pause
exit /b 1
:cancelled
echo Setup cancelled. Relaunch whenever ready.
pause
exit /b 1
:failed
echo Preparation failed. Review the error above and run Check-Windows.cmd.
echo If this folder was moved or Python changed, move .build-venv aside and retry Prepare-Windows.cmd.
pause
exit /b 1

:prompt_failed
echo Could not display the graphical consent prompt. No dependency installation was started for that prompt.
pause
exit /b 1

:ask
rem Windows-native graphical consent before Python or Qt is available.
rem Only fixed messages from this script are passed; default answer is No.
rem 0 = Yes, 1 = No, 2 (or other failure) = refuse setup.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -STA -Command "$ErrorActionPreference='Stop'; try { Add-Type -AssemblyName System.Windows.Forms; $answer=[System.Windows.Forms.MessageBox]::Show('%~1','MerVLAN Tools - Setup',[System.Windows.Forms.MessageBoxButtons]::YesNo,[System.Windows.Forms.MessageBoxIcon]::Question,[System.Windows.Forms.MessageBoxDefaultButton]::Button2); if ($answer -eq [System.Windows.Forms.DialogResult]::Yes) { exit 0 }; exit 1 } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 2 }"
exit /b %errorlevel%
