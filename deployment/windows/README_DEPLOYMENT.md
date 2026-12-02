# GuestMedical — despliegue Windows + Cloudflare Tunnel

## 1. Arquitectura (actual: Microsoft Dev Tunnel)

```
Usuario → https://sgmzws1s-5001.use2.devtunnels.ms
       → Microsoft Dev Tunnel (guestmedical-windows)
       → http://127.0.0.1:5001 (Waitress / wsgi_local:application)
       → MariaDB local 127.0.0.1:3307 (servicio MariaDB_app)
```

Arranque recomendado: `start_all.bat` (app + túnel).

El hosting actual (`passenger_wsgi.py` / cPanel) **no se modifica**.

## 2. Requisitos previos

- Windows 10/11 x64
- Python 3.11 + venv en `.venv`
- MariaDB servicio `MariaDB_app` en puerto **3307**
- Cuenta Cloudflare (túnel) — pendiente de coordinación DNS
- Dominio: `guestmedical.com.ec` (NS actuales: DriveHost, no Cloudflare)

## 3. Iniciar todo (app + Dev Tunnel)

```bat
deployment\windows\start_all.bat
```

Solo la app (sin túnel): `start_app.bat` → `127.0.0.1:5001`.

## 4. Detener todo

```bat
deployment\windows\stop_all.bat
```

## 5. Reiniciar todo

```bat
deployment\windows\restart_all.bat
```

## 5b. Arranque al iniciar sesión Windows

Como Administrador:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "...\deployment\windows\install_startup_all_task.ps1"
```

Crea la tarea `GuestMedical-Startup-All` (AtLogOn + 45s). Dev Tunnel requiere sesión de usuario (login Microsoft).

## 5c. Watchdog del túnel (recomendado)

Evita el caso “proceso vivo pero link muerto” (token Unauthorized / caída de red).

Como Administrador (una vez):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "...\deployment\windows\install_tunnel_watchdog_task.ps1"
```

- Tarea: `GuestMedical-Tunnel-Watchdog`
- Cada **5 minutos** prueba `https://sgmzws1s-5001.use2.devtunnels.ms/acceso`
- Si no responde, el proceso murió o el log dice `Unauthorized`, reinicia el túnel
- Log: `logs\tunnel_watchdog.log`

Prueba manual:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "...\deployment\windows\watchdog_tunnel.ps1"
```

## 6. Revisar estado

```bat
deployment\windows\check_status.bat
```

## 7. Logs

| Archivo | Contenido |
|---------|-----------|
| `logs\devtunnel_stdout.log` | Salida Dev Tunnel |
| `logs\devtunnel_stderr.log` | Errores Dev Tunnel |
| `logs\tunnel_watchdog.log` | Watchdog (reinicios automáticos) |
| `logs\gma_medical.log` | Log de la app Flask |

## 8. Comprobar MariaDB

```powershell
Get-Service MariaDB_app
# Puerto 3307
Get-NetTCPConnection -LocalPort 3307 -State Listen
```

Usuario app: `guestmedical_app` · BD: `guestmedical_app` · Host: `127.0.0.1:3307`

## 9. Comprobar Cloudflare Tunnel

```powershell
Get-Service cloudflared
sc.exe query cloudflared
C:\Cloudflared\cloudflared.exe --version
```

**Pendiente:** instalar servicio con token solo tras confirmar administración DNS.

## 10. Actualizar el aplicativo desde Git

Si el proyecto está en Git:

```bat
deployment\windows\stop_app.bat
git pull
.venv\Scripts\pip install -r requirements.txt
deployment\windows\start_app.bat
```

Hoy el despliegue local parte de un ZIP; adapte según el control de versiones real.

## 11. Restaurar tras reinicio de Windows

1. MariaDB_app (Automatic)
2. Tarea `GuestMedical-Startup` (Waitress, delay ~45s)
3. Servicio `cloudflared` (cuando esté instalado, Automatic)

Validar con `check_status.bat`.

## 12. Desinstalar el túnel

Como Administrador:

```powershell
Stop-Service cloudflared -ErrorAction SilentlyContinue
C:\Cloudflared\cloudflared.exe service uninstall
```

No elimina el Public Hostname en el panel de Cloudflare; quítelo allí si corresponde.

## 13. Volver temporalmente al hosting anterior

1. Detenga Waitress local (`stop_app.bat`).
2. No toque `passenger_wsgi.py` ni el hosting.
3. Apunte `app1` (o el hostname de producción) de nuevo al hosting si lo había cambiado.
4. La app de producción existente sigue en el servidor cPanel.

## 14. Variables a completar

Editar `deployment\windows\config.ps1` si cambian rutas/puertos.

| Variable | Valor actual |
|----------|--------------|
| Dominio | guestmedical.com.ec |
| Subdominio | app1 |
| URL pública | https://app1.guestmedical.com.ec |
| Puerto | 5001 |
| Túnel | guestmedical-windows |
| Token Cloudflare | **Nunca en archivos** — solo prompt en `install_tunnel_service.ps1` |

## 15. Respaldo y restauración MariaDB

Respaldo (ejemplo):

```bat
"C:\Program Files\MariaDB 12.3\bin\mysqldump.exe" -u root -P 3307 -p guestmedical_app > D:\Backups\guestmedical_app_%DATE%.sql
```

Restauración:

```bat
"C:\Program Files\MariaDB 12.3\bin\mysql.exe" -u root -P 3307 -p guestmedical_app < D:\Backups\archivo.sql
```

Guarde respaldos fuera del disco del sistema / OneDrive del proyecto.

---

## Scripts incluidos

| Script | Función |
|--------|---------|
| `start_all.bat` | App + Dev Tunnel (usa watchdog) |
| `stop_all.bat` / `restart_all.bat` | Detener / reiniciar todo |
| `start_app.bat` | Waitress 127.0.0.1:5001 |
| `stop_app.bat` | Detiene por PID |
| `restart_app.bat` | stop + start |
| `check_status.bat` | Diagnóstico |
| `watchdog_tunnel.ps1` | Detecta caída del túnel y lo reinicia |
| `install_tunnel_watchdog_task.ps1` | Tarea cada 5 min (watchdog) |
| `install_startup_all_task.ps1` | Arranque al iniciar sesión |
| `install_scheduled_task.ps1` | Tarea al inicio (Admin) |
| `install_cloudflared.ps1` | Descarga binario (Admin) |
| `install_tunnel_service.ps1` | Servicio túnel con token (Admin, **aún no usar**) |

## Entrypoint WSGI

```text
waitress-serve --listen=127.0.0.1:5001 --threads=8 wsgi_local:application
```

Archivo: `wsgi_local.py` (ProxyFix + `create_app('production')`).
