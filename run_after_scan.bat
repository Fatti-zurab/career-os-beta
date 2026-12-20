@echo off
cd /d "%~dp0"
title Job hunt - waiting for the scan to finish
echo Waiting for the scan to finish. Leave this window open.
powershell -NoProfile -Command "while (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'run\.py\W+scan' }) { Start-Sleep -Seconds 20 }"
echo Scan has finished. Starting the next steps.
echo.
python run.py screen --max 30
python run.py report --telegram
python run.py outreach --max 3
echo.
echo Opening the Telegram button listener in a new window.
start "Job hunt - Telegram button listener" cmd /k python run.py listen
echo.
echo All done. Check Telegram. You can close this window.
pause
