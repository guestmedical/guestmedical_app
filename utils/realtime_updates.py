"""
Utilidades para actualizaciones en tiempo real
Agrega headers de no-cache a todas las respuestas JSON y a redirects
"""

import time
from flask import jsonify, make_response, redirect

def json_response_no_cache(data, status_code=200):
    """
    Crear respuesta JSON con headers para evitar caché
    Usar en lugar de jsonify() para respuestas que deben actualizarse en tiempo real
    """
    response = jsonify(data)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    response.status_code = status_code
    return response

def html_response_no_cache(html_content, status_code=200):
    """
    Crear respuesta HTML con headers para evitar caché
    """
    response = make_response(html_content)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    response.status_code = status_code
    return response


def redirect_no_cache(url, code=302):
    """
    Redirigir con headers no-cache para que el navegador no use una respuesta
    en caché y siempre solicite la página de destino de nuevo (render en tiempo real).
    """
    response = redirect(url, code=code)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


def url_with_cache_bust(url):
    """Añade parámetro _t a la URL para forzar una petición GET nueva (evitar caché)."""
    sep = '&' if '?' in url else '?'
    return f"{url}{sep}_t={int(time.time() * 1000)}"
