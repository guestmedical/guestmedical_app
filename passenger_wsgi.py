"""
Passenger WSGI para cPanel/Hosting Compartido
GUESTMEDICAL - Sistema de Gestión Médica Integral

FIX HOSTING (2026-07-10):
- No usar os.execl para cambiar de intérprete: Passenger ya usa el Python
  definido en .htaccess (PassengerPython). El execl puede reiniciar el
  proceso y contribuir a 404/502 intermitentes.
- Solo crear la app una vez aquí (create_app('hosting')).

FIX LOGGING (2026-07-13):
- Antes, si create_app('hosting') fallaba, el traceback solo se mostraba
  en el navegador de quien tuviera la mala suerte de golpear ese worker
  en el momento exacto de la falla, y se perdía para siempre. Eso hacía
  imposible diagnosticar por qué un worker de Passenger arrancaba "roto"
  (sirviendo solo la ruta '/' de emergencia) mientras otros workers
  respondían bien -> exactamente el patrón intermitente de 404/502 que
  se venia reportando.
- Ahora el traceback completo se persiste en
  /home/guestmedical/logs/passenger_wsgi_boot_errors.log (con timestamp
  y PID) cada vez que falla el arranque de un worker, ademas de seguir
  devolviendose en la respuesta JSON de la app de emergencia.
- Ver DIAGNOSTICO_404_502_2026-07-13.md en esta misma carpeta para el
  detalle completo de la investigacion y proximos pasos.
"""

import os
import sys
import traceback
from datetime import datetime

# Directorio base de la aplicación
APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

# site-packages del virtualenv (por si Passenger no lo inyecta completo)
venv_site_packages = os.path.join(
    os.environ.get('HOME', '/home/guestmedical'),
    'virtualenv', 'app.guestmedical.com.ec', '3.9',
    'lib', 'python3.9', 'site-packages'
)
if os.path.exists(venv_site_packages):
    sys.path.insert(0, venv_site_packages)

BOOT_ERROR_LOG = os.path.join(
    os.environ.get('HOME', '/home/guestmedical'), 'logs', 'passenger_wsgi_boot_errors.log'
)


def _log_boot_failure(error_trace):
    """Persiste el traceback real de un fallo de create_app() a disco.

    Sin esto, el error solo vivia en la respuesta HTTP de la app de
    emergencia y se perdia si nadie golpeaba ese worker especifico en el
    instante exacto de la falla, dejando el 404/502 intermitente sin
    forma de diagnosticarse.
    """
    try:
        with open(BOOT_ERROR_LOG, 'a') as f:
            f.write('\n' + '=' * 80 + '\n')
            f.write('%s | PID %s | fallo al arrancar create_app(\'hosting\')\n' % (
                datetime.now().isoformat(), os.getpid()
            ))
            f.write('=' * 80 + '\n')
            f.write(error_trace)
            f.write('\n')
    except Exception:
        # Si ni siquiera se puede escribir el log, no debe tumbar el arranque.
        pass


try:
    from app import create_app

    # Única creación de la app en producción/Passenger
    application = create_app('hosting')

except Exception as exc:
    # App de emergencia para ver el error real en el navegador
    error_msg = str(exc)
    error_trace = traceback.format_exc()

    _log_boot_failure(error_trace)
    print(error_trace, file=sys.stderr)

    from flask import Flask, jsonify
    application = Flask(__name__)

    @application.route('/')
    def error():
        return jsonify({
            'error': 'Error al iniciar la aplicación',
            'mensaje': error_msg,
            'traceback': error_trace,
            'directorio': APP_DIR,
            'python_path': sys.path
        }), 500
