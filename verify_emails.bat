@echo off
cd /d "%~dp0"
echo Checking every found founder address with Hunters verifier (half a credit each).
python run.py verify
echo.
echo Results: output\verify_results.csv
pause
