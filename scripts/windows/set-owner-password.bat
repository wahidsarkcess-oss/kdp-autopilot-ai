@echo off
rem KDP AUTOPILOT AI - set or reset the owner password from this computer. Ends every signed-in session.
setlocal
cd /d "%~dp0..\.."
call .venv\Scripts\activate.bat || (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
python -m kdp_autopilot.owner_cli
pause
