@echo off
cd /d "%~dp0"
echo Making the job hunt more automatic.
echo.
echo 1. Daily 07:30 scan: run it as soon as the laptop is on if 07:30 was missed, and also on battery.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 6); try { Set-ScheduledTask -TaskName JobHuntDailyScan -Settings $s -ErrorAction Stop | Out-Null; Write-Output '   done' } catch { Write-Output '   FAILED: run setup_daily_schedule.bat first, then this file again' }"
echo.
echo 2. Telegram listener: start it automatically every time you log in.
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%STARTUP%\JobHuntTelegramListener.bat" echo @start "Job hunt listener" /min "%~dp0listen_forever.bat"
if exist "%STARTUP%\JobHuntTelegramListener.bat" (echo    done) else (echo    FAILED: could not write to the Startup folder)
echo.
echo 3. Starting the listener now, minimised. You will see it in the taskbar.
start "Job hunt listener" /min "%~dp0listen_forever.bat"
echo.
echo All set. To undo: press Win+R, type shell:startup, press Enter, delete JobHuntTelegramListener.bat,
echo and run setup_daily_schedule.bat again.
pause
