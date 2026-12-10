@echo off
REM One-click on Windows: creates a virtual environment, installs, runs everything, opens the dashboard.
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate.bat
pip install -r requirements.txt
python run_all.py %*
