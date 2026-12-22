@echo off
REM Script à appeler depuis le Planificateur de tâches Windows (1x / semaine, dimanche 21h)
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python -m suiviluby.main >> suiviluby\data\cron.log 2>&1
python -m suivipoliti.main >> suivipoliti\data\cron.log 2>&1
