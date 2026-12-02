"""
WSGI entrypoint for Windows local production (Waitress + Cloudflare Tunnel).

Does NOT replace passenger_wsgi.py (hosting). Do not use for cPanel/Passenger.
"""

import os

# Forzar UTF-8 en stdout/stderr de Windows (evita 'charmap' con tildes/emoji en logs)
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

from werkzeug.middleware.proxy_fix import ProxyFix

from app import create_app

# Production config reads DB_* and secrets from .env (MariaDB 127.0.0.1:3307 locally).
os.environ.setdefault("FLASK_ENV", "production")

application = create_app("production")

# Trust a single reverse-proxy hop (Cloudflare Tunnel / cloudflared).
# Enables correct https scheme, Host and client IP behind the tunnel.
application.wsgi_app = ProxyFix(
    application.wsgi_app,
    x_for=1,
    x_proto=1,
    x_host=1,
    x_prefix=1,
)
