@echo off
rem KDP AUTOPILOT AI - start on this computer only (http://localhost:8501).
rem Keep this window open while you use the app. The first time, the owner setup code is shown here.
setlocal
cd /d "%~dp0..\.."
if not exist .venv\Scripts\activate.bat (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
set KDP_ENVIRONMENT=production
python -m streamlit run app.py --server.address localhost --server.port 8501
pause
