@echo off
REM Script à appeler depuis le Planificateur de tâches Windows (1x / semaine, dimanche 21h)
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python main.py >> data\cron.log 2>&1
