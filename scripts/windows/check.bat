@echo off
rem KDP AUTOPILOT AI - run the readiness checks and the automated tests.
setlocal
cd /d "%~dp0..\.."
call .venv\Scripts\activate.bat || (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
python -m kdp_autopilot.deploy_check
python -m pip install -q -r requirements-dev.txt
python -m pytest
pause
