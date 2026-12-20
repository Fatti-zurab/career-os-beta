@echo off
cd /d "%~dp0"
echo Daily run: scan, screen, report, outreach.
python run.py lookup
python run.py all
python run.py outreach
echo.
echo Finished. You can close this window.
pause
