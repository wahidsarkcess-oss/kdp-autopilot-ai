@echo off
rem KDP AUTOPILOT AI - start on this computer only (http://localhost:8501, or the next free port).
rem Keep this window open while you use the app. The first time, the owner setup code is shown here.
setlocal
cd /d "%~dp0..\.."
if not exist .venv\Scripts\activate.bat (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
set KDP_ENVIRONMENT=production
set PORT=
for /f %%P in ('python scripts\free_port.py') do set PORT=%%P
if not defined PORT (echo. & echo The app could not find a free port. & pause & exit /b 1)
echo Opening http://localhost:%PORT% in your browser. Keep this window open while you use the app.
python -m streamlit run app.py --server.address localhost --server.port %PORT%
pause
