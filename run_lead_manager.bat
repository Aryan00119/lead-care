@echo off
title TIDA Lead Manager (Standalone Copy - D Drive)
echo ========================================================
echo   Starting Standalone TIDA Lead Manager (D: Drive)
echo   * Standalone Offline Mode (Zero External DB connection)
echo   * Clean Local SQLite Database with 10 Dummy Leads
echo ========================================================
echo.

cd /d "%~dp0"

echo [1/2] Checking dependencies...
python -c "import flask, openpyxl, requests" 2>nul
if errorlevel 1 (
    echo Installing required packages...
    python -m pip install flask flask-cors openpyxl requests
)

set PORT=5001
echo [2/2] Launching Standalone Server on http://localhost:%PORT% ...
start "" http://localhost:%PORT%

python backend\app.py

pause
