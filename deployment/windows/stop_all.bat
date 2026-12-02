@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM Detiene Dev Tunnel + aplicativo GuestMedical (solo esos procesos).

set "PROJECT=C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
set "DEPLOY=%PROJECT%\deployment\windows"
set "RUNTIME=%DEPLOY%\runtime"
set "TUNNEL_PIDFILE=%RUNTIME%\devtunnel.pid"
set "LOGDIR=%PROJECT%\logs"

echo [1/2] Deteniendo Dev Tunnel...
if exist "%TUNNEL_PIDFILE%" (
  set /p TPID=<"%TUNNEL_PIDFILE%"
  tasklist /FI "PID eq !TPID!" /FO CSV /NH 2>nul | findstr /I "!TPID!" >nul
  if not errorlevel 1 (
    taskkill /PID !TPID! /T /F >nul 2>&1
    echo [OK] Dev Tunnel detenido PID=!TPID!
  ) else (
    echo [INFO] PID de tunel !TPID! ya no existe.
  )
  del /f /q "%TUNNEL_PIDFILE%" >nul 2>&1
) else (
  echo [INFO] No hay PID de tunel. Buscando proceso devtunnel host...
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$procs = Get-CimInstance Win32_Process -Filter \"Name='devtunnel.exe'\" | Where-Object { $_.CommandLine -match 'host\s+guestmedical-windows' }; if (-not $procs) { Write-Host '[INFO] No hay proceso guestmedical-windows'; exit 0 }; foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force; Write-Host ('[OK] Detenido PID=' + $p.ProcessId) }"
)

echo.
echo [2/2] Deteniendo aplicativo...
call "%DEPLOY%\stop_app.bat"

echo.
echo [OK] Todo detenido.
if /I "%~1"=="/nopause" goto :eof
pause
endlocal
exit /b 0
