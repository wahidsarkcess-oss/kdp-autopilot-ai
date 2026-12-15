@echo off
rem KDP AUTOPILOT AI - make a full backup now (safe while the app is running).
setlocal
cd /d "%~dp0..\.."
call .venv\Scripts\activate.bat || (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
python -m kdp_autopilot.backup_cli create
python -m kdp_autopilot.backup_cli list
pause
