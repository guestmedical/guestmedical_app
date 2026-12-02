@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM ============================================================
REM GuestMedical - Arranque completo (App Waitress + Dev Tunnel)
REM Uso: doble clic o Programador de tareas al iniciar sesion
REM ============================================================

set "PROJECT=C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
set "DEPLOY=%PROJECT%\deployment\windows"
set "RUNTIME=%DEPLOY%\runtime"
set "LOGDIR=%PROJECT%\logs"
set "DEVTUNNEL=C:\Users\WINDOWS 11 PRO\AppData\Local\Microsoft\WinGet\Packages\Microsoft.devtunnel_Microsoft.Winget.Source_8wekyb3d8bbwe\devtunnel.exe"
set "TUNNEL_NAME=guestmedical-windows"
set "TUNNEL_PIDFILE=%RUNTIME%\devtunnel.pid"
set "TUNNEL_OUT=%LOGDIR%\devtunnel_stdout.log"
set "TUNNEL_ERR=%LOGDIR%\devtunnel_stderr.log"
set "MDB_SVC=MariaDB_app"

cd /d "%PROJECT%" || (
  echo [ERROR] No se encuentra el proyecto.
  pause
  exit /b 1
)

if not exist "%LOGDIR%" mkdir "%LOGDIR%"
if not exist "%RUNTIME%" mkdir "%RUNTIME%"

echo ============================================
echo GuestMedical - inicio completo
echo %DATE% %TIME%
echo ============================================
echo.

REM --- 1) Esperar MariaDB (hasta ~60s) ---
echo [1/3] Comprobando MariaDB (%MDB_SVC%)...
set "MDB_OK=0"
for /L %%i in (1,1,12) do (
  sc query "%MDB_SVC%" | findstr /I "RUNNING" >nul
  if not errorlevel 1 (
    set "MDB_OK=1"
    goto :mdb_done
  )
  echo       Esperando MariaDB... intento %%i/12
  timeout /t 5 /nobreak >nul
)
:mdb_done
if "%MDB_OK%"=="1" (
  echo [OK] MariaDB en ejecucion.
) else (
  echo [WARN] MariaDB_app no responde aun. Se intenta arrancar la app de todos modos.
)
echo.

REM --- 2) Aplicativo Waitress 127.0.0.1:5001 ---
echo [2/3] Aplicativo local...
powershell -NoProfile -Command "try { $c=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 5001 -State Listen -EA SilentlyContinue; if ($c) { exit 0 } else { exit 1 } } catch { exit 1 }"
if not errorlevel 1 (
  echo [OK] Ya escucha en 127.0.0.1:5001. No se reinicia.
) else (
  call "%DEPLOY%\start_app.bat"
  if errorlevel 1 (
    echo [ERROR] No se pudo iniciar Waitress.
    pause
    exit /b 1
  )
  timeout /t 3 /nobreak >nul
)
powershell -NoProfile -Command "try { $r=Invoke-WebRequest -Uri 'http://127.0.0.1:5001/acceso' -UseBasicParsing -TimeoutSec 10; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo [WARN] El puerto esta activo pero /acceso no respondio 200 aun.
) else (
  echo [OK] Aplicativo responde en http://127.0.0.1:5001/acceso
)
echo.

REM --- 3) Microsoft Dev Tunnel ---
echo [3/3] Dev Tunnel (%TUNNEL_NAME%)...
if not exist "%DEVTUNNEL%" (
  echo [ERROR] No se encontro devtunnel.exe
  echo         Ruta esperada:
  echo         %DEVTUNNEL%
  echo         Instale con: winget install Microsoft.devtunnel
  pause
  exit /b 1
)

REM Watchdog: si el PID existe pero el tunel esta caido/Unauthorized, lo reinicia.
REM Si esta sano, no hace nada. Si no hay proceso, lo arranca.
echo       Validando salud del tunel (watchdog)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%DEPLOY%\watchdog_tunnel.ps1"
if errorlevel 1 (
  echo [WARN] Watchdog reporto error al asegurar el tunel. Revise logs\tunnel_watchdog.log
) else (
  echo [OK] Tunel verificado / recuperado por watchdog.
)
echo.
echo URLs tipicas del tunel ^(revise logs\devtunnel_stdout.log^):
echo   https://sgmzws1s-5001.use2.devtunnels.ms
echo   https://sgmzws1s.use2.devtunnels.ms:5001
echo.

:done
echo ============================================
echo Listo. App + tunel en segundo plano.
echo Watchdog (cada 5 min): install_tunnel_watchdog_task.ps1
echo Para detener: stop_all.bat
echo ============================================
echo.
REM Si se ejecuta a mano, pausa; si es tarea programada, no bloquear
if /I "%~1"=="/nopause" goto :eof
pause
endlocal
exit /b 0
