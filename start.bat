@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting Mc-Saves-Library local server at http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
".venv\Scripts\python.exe" scripts\server.py
pause
