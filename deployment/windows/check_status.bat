@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM Valida MariaDB, app local, puerto, cloudflared y URL publica.

set "PROJECT=C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
set "PUBLIC_URL=https://app1.guestmedical.com.ec"
set "LOCAL_URL=http://127.0.0.1:5001/acceso"
set "MDB_SVC=MariaDB_app"
set "MDB_PORT=3307"

echo ============================================
echo GuestMedical status check
echo Fecha: %DATE% %TIME%
echo ============================================
echo.

REM MariaDB
sc query "%MDB_SVC%" | findstr /I "RUNNING" >nul
if errorlevel 1 (
  echo [ERROR] MariaDB ^(%MDB_SVC%^) no esta en ejecucion.
) else (
  echo [OK] MariaDB esta en ejecucion. ^(%MDB_SVC%^)
)

powershell -NoProfile -Command "try { $c=Get-NetTCPConnection -LocalPort %MDB_PORT% -State Listen -EA Stop | Select -First 1; if ($c) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [ERROR] Puerto MariaDB %MDB_PORT% no escucha.
) else (
  echo [OK] Puerto MariaDB %MDB_PORT% en escucha.
)

REM Aplicativo / puerto
powershell -NoProfile -Command "try { $c=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 5001 -State Listen -EA SilentlyContinue | Select -First 1; if ($c) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [ERROR] Aplicativo no escucha en 127.0.0.1:5001.
) else (
  echo [OK] Puerto 127.0.0.1:5001 en escucha.
)

if exist "%PROJECT%\deployment\windows\runtime\app.pid" (
  set /p APPPID=<"%PROJECT%\deployment\windows\runtime\app.pid"
  tasklist /FI "PID eq !APPPID!" 2>nul | findstr /I "!APPPID!" >nul
  if errorlevel 1 (
    echo [WARN] PID !APPPID! en archivo no esta activo.
  ) else (
    echo [OK] Proceso aplicativo activo PID=!APPPID!.
  )
) else (
  echo [WARN] No existe archivo PID ^(app puede estar corriendo sin registro^).
)

powershell -NoProfile -Command "try { $r=Invoke-WebRequest -Uri '%LOCAL_URL%' -UseBasicParsing -TimeoutSec 10; if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 400) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [ERROR] Aplicativo no responde localmente.
) else (
  echo [OK] Aplicativo responde localmente.
)

REM Dev Tunnel
set "TUNNEL_PIDFILE=%PROJECT%\deployment\windows\runtime\devtunnel.pid"
set "DEVTUNNEL_URL=https://sgmzws1s-5001.use2.devtunnels.ms"
if exist "%TUNNEL_PIDFILE%" (
  set /p TPID=<"%TUNNEL_PIDFILE%"
  tasklist /FI "PID eq !TPID!" 2>nul | findstr /I "!TPID!" >nul
  if errorlevel 1 (
    echo [ERROR] Dev Tunnel PID registrado pero no activo.
  ) else (
    echo [OK] Dev Tunnel activo PID=!TPID!.
  )
) else (
  powershell -NoProfile -Command "try { $p=Get-CimInstance Win32_Process -Filter \"Name='devtunnel.exe'\" | Where-Object { $_.CommandLine -match 'guestmedical-windows' }; if ($p) { exit 0 } else { exit 1 } } catch { exit 1 }"
  if errorlevel 1 (
    echo [ERROR] Dev Tunnel no esta en ejecucion. Use start_all.bat
  ) else (
    echo [OK] Dev Tunnel ^(guestmedical-windows^) detectado.
  )
)

REM URL publica Dev Tunnel
powershell -NoProfile -Command "try { $r=Invoke-WebRequest -Uri '%DEVTUNNEL_URL%' -UseBasicParsing -TimeoutSec 20; if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [ERROR] El tunel publico no responde: %DEVTUNNEL_URL%
) else (
  echo [OK] Tunel publico responde: %DEVTUNNEL_URL%
)

REM Subdominio propio (opcional / futuro)
powershell -NoProfile -Command "try { $r=Invoke-WebRequest -Uri '%PUBLIC_URL%' -UseBasicParsing -TimeoutSec 10; if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [WARN] Subdominio app1 aun no apunta al tunel: %PUBLIC_URL%
) else (
  echo [OK] Subdominio publico responde: %PUBLIC_URL%
)

echo.
echo Fin de la validacion.
endlocal
exit /b 0
