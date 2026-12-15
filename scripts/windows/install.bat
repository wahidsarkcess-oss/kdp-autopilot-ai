@echo off
rem KDP AUTOPILOT AI - one-time install on Windows.
rem Needs Python 3.11 or later from python.org (tick "Add python.exe to PATH" when installing).
setlocal
cd /d "%~dp0..\.."
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" || (
  echo Python 3.11 or later is needed. Install it from https://www.python.org/downloads/ and run this again.
  pause & exit /b 1
)
if not exist .venv (
  echo Creating the app's own Python environment in .venv ...
  %PY% -m venv .venv || (echo Could not create .venv & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt || (echo Installing the packages failed. & pause & exit /b 1)
if not exist .env copy .env.example .env >nul
echo.
echo Installed. Double-click scripts\windows\start.bat to open the app.
pause
