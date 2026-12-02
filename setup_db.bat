@echo off
REM Importa guestmedical_app.sql en MariaDB local (puerto 3307 = MariaDB_app)
REM Uso: setup_db.bat TU_PASSWORD_ROOT
REM Ejemplo: setup_db.bat MiPasswordRoot

setlocal
set PORT=3307
set MYSQL="C:\Program Files\MariaDB 12.3\bin\mysql.exe"
set SQLFILE=%~dp0..\guestmedical_app.sql

if "%~1"=="" (
  echo Uso: setup_db.bat PASSWORD_ROOT_MARIADB
  echo.
  echo Instancia recomendada: MariaDB 12.3 en puerto 3307 ^(servicio MariaDB_app^)
  exit /b 1
)

if not exist %MYSQL% (
  echo No se encontro mysql.exe en MariaDB 12.3
  exit /b 1
)

if not exist "%SQLFILE%" (
  echo No se encontro el dump: %SQLFILE%
  exit /b 1
)

echo Creando base y usuario...
%MYSQL% -u root -P %PORT% -p%~1 -e "CREATE DATABASE IF NOT EXISTS guestmedical_app CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; CREATE USER IF NOT EXISTS 'guestmedical_app'@'localhost' IDENTIFIED BY 'Guestmedical2025'; CREATE USER IF NOT EXISTS 'guestmedical_app'@'127.0.0.1' IDENTIFIED BY 'Guestmedical2025'; GRANT ALL PRIVILEGES ON guestmedical_app.* TO 'guestmedical_app'@'localhost'; GRANT ALL PRIVILEGES ON guestmedical_app.* TO 'guestmedical_app'@'127.0.0.1'; FLUSH PRIVILEGES;"
if errorlevel 1 (
  echo Fallo al crear BD/usuario. Revisa la contrasena de root y el puerto.
  exit /b 1
)

echo Importando dump ^(puede tardar unos minutos^)...
%MYSQL% -u root -P %PORT% -p%~1 guestmedical_app < "%SQLFILE%"
if errorlevel 1 (
  echo Fallo al importar el dump.
  exit /b 1
)

echo Listo. BD guestmedical_app lista en 127.0.0.1:%PORT%
endlocal
