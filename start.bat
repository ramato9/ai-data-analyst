@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Setting up for the first time. This takes a few minutes.
  py -3 -m venv .venv || python -m venv .venv || goto fail
)
if not exist .venv\ready.txt (
  .venv\Scripts\python -m ensurepip >nul 2>&1
  .venv\Scripts\python -m pip install --disable-pip-version-check -q -r requirements.txt || goto fail
  echo ok> .venv\ready.txt
)
.venv\Scripts\python run.py %*
exit /b
:fail
echo Setup did not finish. Python 3.11 or newer is needed: https://www.python.org/downloads/
pause
