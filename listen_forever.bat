@echo off
title Job hunt - Telegram listener (leave open; minimise it)
cd /d "%~dp0"
:loop
python run.py listen
echo The listener stopped. Restarting in 30 seconds. Close this window to stop it for good.
timeout /t 30 /nobreak >nul
goto loop
