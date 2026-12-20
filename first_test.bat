@echo off
cd /d "%~dp0"
echo First test: screen 30 roles, send the report, draft 3 outreach emails.
python run.py screen --max 30
python run.py report --telegram
python run.py outreach --max 3
echo.
echo Finished. You can close this window.
pause
