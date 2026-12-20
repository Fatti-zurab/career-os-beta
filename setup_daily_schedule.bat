@echo off
cd /d "%~dp0"
echo This sets Windows to run the job scan every day at 07:30.
schtasks /Create /F /SC DAILY /ST 07:30 /TN "JobHuntDailyScan" /TR "cmd /c \"\"%~dp0daily_run_silent.bat\"\""
echo.
echo If you see SUCCESS above, it is set. To remove it later: schtasks /Delete /TN "JobHuntDailyScan" /F
pause
