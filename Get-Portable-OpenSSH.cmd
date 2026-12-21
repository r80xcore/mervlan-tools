@echo off
setlocal
cd /d "%~dp0"
call Launch-Windows.cmd --portable-ssh
exit /b %errorlevel%
