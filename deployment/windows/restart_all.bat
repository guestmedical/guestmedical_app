@echo off
call "%~dp0stop_all.bat" /nopause
timeout /t 2 /nobreak >nul
call "%~dp0start_all.bat" /nopause
