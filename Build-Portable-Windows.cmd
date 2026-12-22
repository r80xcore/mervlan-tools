@echo off
setlocal
cd /d "%~dp0"
if exist "dist\MerVLAN-Tools-v0.026.exe" (
  echo Output already exists. Move or rename it before rebuilding.
  goto failed
)
call Prepare-Windows.cmd --no-pause
if errorlevel 1 goto failed
".build-venv\Scripts\python.exe" -m pip install --disable-pip-version-check "PyInstaller>=6.12,<7"
if errorlevel 1 goto failed
".build-venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm --onefile --windowed --name MerVLAN-Tools-v0.026 --icon "mervlan_tools\assets\service-link.ico" --add-data "mervlan_tools\assets\service-link.ico:mervlan_tools/assets" windows_launcher.py
if errorlevel 1 goto failed
if not exist "dist\MerVLAN-Tools-v0.026.exe" goto failed
echo.
echo Portable executable ready: dist\MerVLAN-Tools-v0.026.exe
echo Test it before sharing. No installer or registry registration performed.
pause
exit /b 0
:failed
echo Build failed or output already exists. See messages above.
pause
exit /b 1
