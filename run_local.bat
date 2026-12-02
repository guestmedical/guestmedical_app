@echo off
REM Arranca la app Flask en local (puerto 5001)
cd /d "%~dp0"
call .venv\Scripts\activate.bat
set FLASK_ENV=development
python app.py
