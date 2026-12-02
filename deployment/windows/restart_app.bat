@echo off
setlocal
call "%~dp0stop_app.bat"
timeout /t 2 /nobreak >nul
call "%~dp0start_app.bat"
endlocal
