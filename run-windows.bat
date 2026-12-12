@echo off
REM openride launcher for Windows: creates a virtualenv on first run, then starts the app.
REM Arguments are passed through, e.g.  run-windows.bat --sim
cd /d "%~dp0"
if not exist .venv\Scripts\openride.exe (
  (py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" || python -c "import sys; sys.exit(sys.version_info < (3, 10))") || (echo openride needs Python 3.10 or newer: https://www.python.org/downloads/windows/ & pause & exit /b 1)
  echo First run: setting up a Python environment in .venv ...
  py -3 -m venv .venv || python -m venv .venv || (echo Python 3.10+ is required: https://www.python.org/downloads/windows/ & pause & exit /b 1)
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\pip install -e . || (pause & exit /b 1)
)
.venv\Scripts\openride serve %*
if errorlevel 1 pause
