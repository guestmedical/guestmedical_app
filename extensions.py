"""
Extensiones de Flask para la aplicación médica GMA
Configuración centralizada de extensiones como SQLAlchemy, LoginManager, etc.
"""

from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, current_user
from flask_migrate import Migrate
from functools import wraps
from flask import abort, request, flash, Response

# Inicializar extensiones
db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()


# Ruta canónica de login en este hosting.
# FIX HOSTING (2026-07-10):
# /auth/login a menudo lo responde Apache con 404 (ErrorDocument), aunque
# otras rutas Flask sí funcionan. /acceso sí llega a Passenger de forma estable.
LOGIN_PATH = '/acceso'


def safe_next_path(candidate=None, *, from_current_request=False):
    """
    FIX HOSTING (2026-07-10):
    Devuelve una ruta relativa segura para el parámetro ?next=.

    Evita next=%2F... (Apache 404 en este hosting) y bucles hacia el login.
    """
    if candidate is None and from_current_request:
        # full_path incluye query string; quitar '?' sobrante si no hay params
        candidate = request.full_path
        if candidate.endswith('?'):
            candidate = candidate[:-1]

    if not candidate:
        return None

    # Evitar bucle: nunca redirigir "next" hacia pantallas de login
    login_paths = (LOGIN_PATH, '/auth/login')
    for lp in login_paths:
        if candidate == lp or candidate.startswith(lp + '?'):
            return None

    # Solo rutas internas: /dashboard, /hospitalization/46, etc.
    if candidate.startswith('/') and not candidate.startswith('//'):
        return candidate
    return None


def redirect_without_encoding(location, code=302):
    """
    FIX HOSTING (2026-07-10):
    Armamos Location a mano para no convertir "/" en %2F.
    """
    body = (
        f'<!doctype html><title>Redirecting...</title>'
        f'<h1>Redirecting...</h1><p><a href="{location}">{location}</a></p>'
    )
    resp = Response(body, status=code, mimetype='text/html')
    resp.headers['Location'] = location
    return resp


def login_redirect(next_path=None):
    """Redirige al login canónico (/acceso) sin codificar / como %2F."""
    if next_path:
        return redirect_without_encoding(f'{LOGIN_PATH}?next={next_path}')
    return redirect_without_encoding(LOGIN_PATH)


def init_extensions(app):
    """
    Inicializar todas las extensiones de Flask con la aplicación
    """
    
    # Configurar SQLAlchemy
    db.init_app(app)
    
    # Configurar Flask-Login
    login_manager.init_app(app)
    # FIX HOSTING (2026-07-10): login canónico en /acceso (no /auth/login)
    login_manager.login_view = 'auth.acceso'
    login_manager.login_message = 'Por favor, inicia sesión para acceder a esta página.'
    login_manager.login_message_category = 'info'

    # FIX HOSTING (2026-07-10):
    # Redirigir a /acceso?next=/dashboard (slash literal, sin %2F).
    # Los usuarios NO necesitan borrar caché.
    @login_manager.unauthorized_handler
    def unauthorized_callback():
        flash(login_manager.login_message, login_manager.login_message_category)
        return login_redirect(safe_next_path(from_current_request=True))
    
    # Configurar Flask-Migrate
    migrate.init_app(app, db)
    
    # Configurar el user_loader para Flask-Login
    @login_manager.user_loader
    def load_user(user_id):
        # Importar aquí para evitar importaciones circulares
        from models.user import User
        from models.employee import Employee
        
        # Intentar cargar desde employees primero (tabla principal)
        user = Employee.query.get(int(user_id))
        if user:
            return user
        
        # Si no se encuentra en employees, intentar en users
        user = User.query.get(int(user_id))
        return user

def require_permission(module, action='view'):
    """
    Decorador para requerir permisos específicos
    Puede usarse como @require_permission('module', 'action') o @require_permission('module')
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                return abort(401)
            
            # Verificar si el usuario tiene el permiso requerido
            if hasattr(current_user, 'has_permission'):
                # El método has_permission de Employee espera dos parámetros: (module_name, permission_type)
                if not current_user.has_permission(module, action):
                    return abort(403)
            else:
                # Si no tiene el método has_permission, permitir acceso
                pass
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def require_role(role_name):
    """
    Decorador para requerir un rol específico
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                return abort(401)
            
            # Verificar si el usuario tiene el rol requerido
            if hasattr(current_user, 'has_role'):
                if not current_user.has_role(role_name):
                    return abort(403)
            else:
                # Si no tiene el método has_role, permitir acceso
                pass
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def require_any_role(*role_names):
    """
    Decorador para requerir cualquiera de los roles especificados
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                return abort(401)
            
            # Verificar si el usuario tiene cualquiera de los roles requeridos
            if hasattr(current_user, 'has_role'):
                if not any(current_user.has_role(role) for role in role_names):
                    return abort(403)
            else:
                # Si no tiene el método has_role, permitir acceso
                pass
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator