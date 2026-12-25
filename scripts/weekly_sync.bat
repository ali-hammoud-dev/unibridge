@echo off
rem Runs the same sync as the manual script. Windows Task Scheduler starts this file.
cd /d "%~dp0.."
if not exist logs mkdir logs
".venv\Scripts\python.exe" manage.py sync_campuses --trigger weekly >> "logs\weekly_sync.log" 2>&1
exit /b %errorlevel%
