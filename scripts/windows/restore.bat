@echo off
rem KDP AUTOPILOT AI - restore a full backup. Close the app window first and wait two minutes.
rem Your current data is backed up and moved aside first; nothing is deleted.
setlocal
cd /d "%~dp0..\.."
call .venv\Scripts\activate.bat || (echo Run scripts\windows\install.bat first. & pause & exit /b 1)
python -m kdp_autopilot.backup_cli list
echo.
set /p "BACKUP=Drag the backup .zip file into this window (or type its path), then press Enter: "
set "BACKUP=%BACKUP:"=%"
python -m kdp_autopilot.backup_cli verify "%BACKUP%" || (pause & exit /b 1)
python -m kdp_autopilot.backup_cli restore "%BACKUP%"
pause
