@echo off
rem Starts the website. The first time, it also installs the Python packages.
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto start

echo First start: installing the Python packages...
python -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

:start
echo Open http://127.0.0.1:8000 in your browser. Press Ctrl+C here to stop.
".venv\Scripts\python.exe" manage.py runserver
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Something went wrong. Read the message above.
pause
exit /b 1
