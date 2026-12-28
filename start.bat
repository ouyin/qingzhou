@echo off
cd /d "%~dp0"
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8765 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>nul
)
taskkill /F /IM mihomo.exe >nul 2>nul
timeout /t 1 /nobreak >nul
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw app.py
) else (
    python app.py
)
