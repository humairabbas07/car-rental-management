@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)
echo Starting AU Car Rent WhatsApp Reminders...
.venv\Scripts\python.exe run.py
pause
