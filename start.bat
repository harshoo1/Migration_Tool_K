@echo off
rem Opens the migration window. Sets itself up the first time.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3 -m venv .venv || goto failed
if not exist .venv\ready (
  .venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto failed
  echo ok> .venv\ready
)
.venv\Scripts\python.exe -m migrator
exit /b
:failed
echo Setup failed. Python 3.11 or newer is needed: https://www.python.org/downloads/
pause
