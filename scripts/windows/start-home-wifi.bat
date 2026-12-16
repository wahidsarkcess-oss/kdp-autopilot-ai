@echo off
rem KDP AUTOPILOT AI - start so an iPhone on the SAME home Wi-Fi can open it.
rem Use only on your own trusted home network, never on public Wi-Fi: the connection is not encrypted.
rem It refuses to start until the owner password is set and sign-in is on (see docs\DEPLOYMENT.md).
setlocal
cd /d "%~dp0..\.."
if not exist .venv\Scripts\activate.bat (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
set KDP_ENVIRONMENT=production
python -m kdp_autopilot.deploy_check --network || (
  echo.
  echo Not started on the network. Start the app with start.bat, set the owner password, then try again.
  pause & exit /b 1
)
set PORT=
for /f %%P in ('python scripts\free_port.py --host 0.0.0.0') do set PORT=%%P
if not defined PORT (echo. & echo The app could not find a free port. & pause & exit /b 1)
echo.
python scripts\lan_address.py %PORT%
echo If Windows asks whether to allow Python through the firewall, allow PRIVATE networks only.
echo Close this window to stop the app.
echo.
python -m streamlit run app.py --server.address 0.0.0.0 --server.port %PORT%
pause
