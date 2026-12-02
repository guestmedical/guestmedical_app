@echo off
setlocal EnableExtensions
REM Detiene solo el proceso Waitress de GuestMedical (por PID registrado).

set "PROJECT=C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
set "RUNTIME=%PROJECT%\deployment\windows\runtime"
set "PIDFILE=%RUNTIME%\app.pid"
set "LOGDIR=%PROJECT%\logs"

if not exist "%PIDFILE%" (
  echo [WARN] No hay PID registrado. Intentando localizar waitress en 127.0.0.1:5001...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_app_by_port.ps1"
  exit /b %ERRORLEVEL%
)

set /p APPPID=<"%PIDFILE%"
if "%APPPID%"=="" (
  echo [ERROR] PID vacio en %PIDFILE%
  exit /b 1
)

tasklist /FI "PID eq %APPPID%" /FO CSV /NH 2>nul | findstr /I "%APPPID%" >nul
if errorlevel 1 (
  echo [INFO] Proceso %APPPID% ya no existe. Limpiando PID.
  del /f /q "%PIDFILE%" >nul 2>&1
  exit /b 0
)

echo [INFO] Deteniendo PID %APPPID%...
taskkill /PID %APPPID% /T /F >nul 2>&1
if errorlevel 1 (
  echo [ERROR] No se pudo detener PID %APPPID%
  exit /b 1
)

del /f /q "%PIDFILE%" >nul 2>&1
echo [%DATE% %TIME%] Detenido PID %APPPID% >> "%LOGDIR%\waitress_stdout.log"
echo [OK] Aplicativo detenido.
endlocal
exit /b 0
