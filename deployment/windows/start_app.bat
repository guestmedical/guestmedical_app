@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM Arranca GuestMedical con Waitress en 127.0.0.1:5001 (produccion local / Cloudflare Tunnel)

set "PROJECT=C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
set "VENV_PY=%PROJECT%\.venv\Scripts\python.exe"
set "WAITRESS=%PROJECT%\.venv\Scripts\waitress-serve.exe"
set "RUNTIME=%PROJECT%\deployment\windows\runtime"
set "LOGDIR=%PROJECT%\logs"
set "PIDFILE=%RUNTIME%\app.pid"
set "OUTLOG=%LOGDIR%\waitress_stdout.log"
set "ERRLOG=%LOGDIR%\waitress_stderr.log"
set "LISTEN=127.0.0.1:5001"
REM UTF-8: evita corrupcion de tildes/ñ en logs y consola Windows
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%PROJECT%" || exit /b 1

if not exist "%LOGDIR%" mkdir "%LOGDIR%"
if not exist "%RUNTIME%" mkdir "%RUNTIME%"

if exist "%PIDFILE%" (
  set /p OLDPID=<"%PIDFILE%"
  tasklist /FI "PID eq !OLDPID!" /FO CSV /NH 2>nul | findstr /I "!OLDPID!" >nul
  if not errorlevel 1 (
    echo [INFO] Ya hay un proceso registrado PID=!OLDPID!. Use stop_app.bat primero.
    exit /b 0
  )
  del /f /q "%PIDFILE%" >nul 2>&1
)

if not exist "%VENV_PY%" (
  echo [ERROR] No se encontro el venv: %VENV_PY%
  exit /b 1
)
if not exist "%WAITRESS%" (
  echo [ERROR] Waitress no instalado. Ejecute: "%VENV_PY%" -m pip install waitress
  exit /b 1
)

powershell -NoProfile -Command "try { $c=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 5001 -State Listen -EA SilentlyContinue; if ($c) { exit 2 } else { exit 0 } } catch { exit 0 }"
if errorlevel 2 (
  echo [ERROR] El puerto 127.0.0.1:5001 ya esta en uso.
  exit /b 1
)

echo [%DATE% %TIME%] Iniciando Waitress en %LISTEN% >> "%OUTLOG%"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$p = Start-Process -FilePath '%WAITRESS%' -ArgumentList '--listen=%LISTEN%','--threads=8','wsgi_local:application' -WorkingDirectory '%PROJECT%' -WindowStyle Hidden -RedirectStandardOutput '%OUTLOG%' -RedirectStandardError '%ERRLOG%' -PassThru; Set-Content -Path '%PIDFILE%' -Value $p.Id -Encoding ASCII; Write-Output ('[OK] Waitress PID=' + $p.Id)"

endlocal
exit /b 0
