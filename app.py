"""
Aplicación Médica GMA - Archivo Principal
Sistema de gestión médica desarrollado con Flask y MariaDB
"""

import os
import logging
from datetime import datetime

from gunicorn import app
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, current_user, login_required
from flask_migrate import Migrate
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# Importar configuración
from config import config
from extensions import init_extensions, db

def create_app(config_name='default'):
    """
    Factory function para crear la aplicación Flask
    Permite diferentes configuraciones para desarrollo, producción y testing
    """
    
    app = Flask(__name__)
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.jinja_env.auto_reload = True
    # Cargar configuración
    app.config.from_object(config[config_name])
    
    # Configurar logging
    setup_logging(app)
    
    # Inicializar extensiones
    init_extensions(app)
    
    # Registrar blueprints
    from routes.auth import auth_bp
    from routes.main import main_bp
    from routes.admin import admin_bp
    from routes.patients import patients_bp
    from routes.medical_attention import medical_attention_bp
    from routes.laboratory import laboratory_bp
    from routes.inventory import inventory_bp
    # from routes.categories import categories_bp  # NO USADO - Comentado 2025-10-12
    from routes.prescriptions import prescriptions_bp
    from routes.hospitalization import hospitalization_bp
    from routes.formulas import formulas_bp
    from routes.admin_roles import admin_roles_bp
    from routes.admin_employees import admin_employees_bp
    from routes.admin_service_categories import admin_service_categories_bp
    from routes.admin_services import admin_services_bp
    # from routes.admin_medical_status import admin_medical_status_bp  # ELIMINADO - No usado
    # from routes.catalog_admin import catalog_admin_bp  # NO USADO - Comentado 2025-10-12
    from routes.api import api_bp
    from routes.inventory_movements import inventory_movements_bp
    from routes.inventory_reservations import inventory_reservations_bp
    from routes.medical_laboratory import medical_laboratory_bp
    from routes.staff_requests import staff_requests_bp
    from routes.reports import reports_bp
    from routes.company_config import company_config_bp
    # FIX HOSTING (2026-07-10): módulo /maletas desactivado.
    # No existen templates/maletas/*.html y generaba TemplateNotFound en passenger_app.
    # La gestión de maletas activa está en inventario: /inventory/emergency-bags
    # from routes.maletas import maletas_bp
    from routes.payments import payments_bp
    from routes.physical_checks import physical_checks_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(patients_bp)
    app.register_blueprint(medical_attention_bp)
    app.register_blueprint(laboratory_bp)
    app.register_blueprint(inventory_bp)
    # app.register_blueprint(categories_bp)  # NO USADO - Comentado 2025-10-12
    app.register_blueprint(prescriptions_bp)
    app.register_blueprint(hospitalization_bp)
    app.register_blueprint(formulas_bp)
    app.register_blueprint(admin_roles_bp)
    app.register_blueprint(admin_employees_bp)
    app.register_blueprint(admin_service_categories_bp)
    app.register_blueprint(admin_services_bp)
    # app.register_blueprint(admin_medical_status_bp)  # ELIMINADO - No usado
    # app.register_blueprint(catalog_admin_bp)  # NO USADO - Comentado 2025-10-12
    app.register_blueprint(api_bp)
    app.register_blueprint(inventory_movements_bp)
    app.register_blueprint(inventory_reservations_bp)
    app.register_blueprint(medical_laboratory_bp)
    app.register_blueprint(staff_requests_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(company_config_bp)
    # app.register_blueprint(maletas_bp)  # DESACTIVADO 2026-07-10 - sin templates; usar inventory.emergency_bags
    app.register_blueprint(payments_bp)
    app.register_blueprint(physical_checks_bp)

    # Redirección de compatibilidad: /maletas -> maletas de inventario (evita 500 en logs)
    @app.route('/maletas')
    @app.route('/maletas/')
    @app.route('/maletas/<path:path>')
    @login_required
    def maletas_redirect(path=None):
        return redirect(url_for('inventory.emergency_bags'))
    
    # Crear directorios necesarios
    create_directories(app)
    
    # Configurar manejo de errores
    register_error_handlers(app)
    
    # Configurar filtros de Jinja2
    register_jinja_filters(app)
    
    return app

def setup_logging(app):
    """Configurar sistema de logging para la aplicación"""
    
    # Crear directorio de logs si no existe
    log_dir = os.path.dirname(app.config['LOG_FILE'])
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    
    # Configurar logging
    logging.basicConfig(
        level=getattr(logging, app.config['LOG_LEVEL']),
        format='%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]',
        handlers=[
            logging.FileHandler(app.config['LOG_FILE']),
            logging.StreamHandler()
        ]
    )
    
    app.logger.info('Aplicación Médica GMA iniciada')

def create_directories(app):
    """Crear directorios necesarios para la aplicación"""
    
    directories = [
        app.config['UPLOAD_FOLDER'],
        'logs',
        'static/uploads',
        'static/temp'
    ]
    
    for directory in directories:
        if not os.path.exists(directory):
            os.makedirs(directory)
            app.logger.info(f'Directorio creado: {directory}')

def register_error_handlers(app):
    """Registrar manejadores de errores personalizados"""
    
    @app.errorhandler(404)
    def not_found_error(error):
        return render_template('errors/404.html'), 404
    
    @app.errorhandler(500)
    def internal_error(error):
        try:
            db.session.rollback()
        except Exception:
            # Si hay error al hacer rollback, continuar de todas formas
            pass
        return render_template('errors/500.html'), 500
    
    @app.errorhandler(403)
    def forbidden_error(error):
        return render_template('errors/403.html'), 403

def register_jinja_filters(app):
    """Registrar filtros personalizados para Jinja2"""
    import pytz
    
    @app.template_filter('datetime')
    def format_datetime(value, format='%d/%m/%Y %H:%M'):
        if value is None:
            return ""
        # Manejar strings y datetime objects
        if isinstance(value, str):
            try:
                # Intentar convertir string a datetime
                from datetime import datetime
                formats = [
                    '%Y-%m-%d %H:%M:%S',
                    '%Y-%m-%d %H:%M:%S.%f',
                    '%Y-%m-%d',
                    '%d/%m/%Y %H:%M:%S',
                    '%d/%m/%Y'
                ]
                for fmt in formats:
                    try:
                        value = datetime.strptime(value, fmt)
                        return value.strftime(format)
                    except ValueError:
                        continue
                return str(value)  # Si no se puede convertir, devolver como string
            except (ValueError, TypeError):
                return str(value)
        elif hasattr(value, 'strftime'):
            return value.strftime(format)
        else:
            return str(value)
    
    @app.template_filter('date')
    def format_date(value, format='%d/%m/%Y'):
        if value is None:
            return ""
        # Manejar strings y datetime objects
        if isinstance(value, str):
            try:
                # Intentar convertir string a datetime
                from datetime import datetime
                formats = [
                    '%Y-%m-%d %H:%M:%S',
                    '%Y-%m-%d %H:%M:%S.%f',
                    '%Y-%m-%d',
                    '%d/%m/%Y %H:%M:%S',
                    '%d/%m/%Y'
                ]
                for fmt in formats:
                    try:
                        value = datetime.strptime(value, fmt)
                        return value.strftime(format)
                    except ValueError:
                        continue
                return str(value)  # Si no se puede convertir, devolver como string
            except (ValueError, TypeError):
                return str(value)
        elif hasattr(value, 'strftime'):
            return value.strftime(format)
        else:
            return str(value)
    
    @app.template_filter('to_ecuador_time')
    def to_ecuador_time(value, format='%H:%M'):
        """
        Convertir datetime a zona horaria de Ecuador (America/Guayaquil, UTC-5)
        y formatear según el formato especificado.
        
        IMPORTANTE: Las fechas se guardan en la BD con timezone de Ecuador.
        Cuando SQLAlchemy las lee, vienen sin timezone (naive).
        Asumimos que las fechas sin timezone ya están en la zona horaria del servidor (Ecuador).
        """
        if value is None:
            return ""
        
        try:
            # Obtener zona horaria de Ecuador
            ecuador_tz = pytz.timezone('America/Guayaquil')
            
            # Si el datetime no tiene timezone, asumir que ya está en Ecuador
            # (porque se guardó con get_current_local_time() que usa timezone de Ecuador)
            if value.tzinfo is None:
                # Asumir que la fecha ya está en la zona horaria de Ecuador
                value = ecuador_tz.localize(value)
            
            # Si tiene timezone, convertir a Ecuador
            ecuador_time = value.astimezone(ecuador_tz)
            
            # Formatear según el formato especificado
            return ecuador_time.strftime(format)
        except Exception as e:
            # Si hay error, devolver el valor original formateado
            return value.strftime(format) if hasattr(value, 'strftime') else str(value)
    
    @app.template_filter('to_ecuador_datetime_local')
    def to_ecuador_datetime_local(value):
        """
        Convertir datetime a formato datetime-local para input HTML en zona horaria de Ecuador
        Retorna formato: YYYY-MM-DDTHH:mm
        
        IMPORTANTE: Las fechas se guardan en la BD con timezone de Ecuador.
        Cuando SQLAlchemy las lee, vienen sin timezone (naive).
        Asumimos que las fechas sin timezone ya están en la zona horaria del servidor (Ecuador).
        """
        if value is None:
            return ""
        
        try:
            # Obtener zona horaria de Ecuador
            ecuador_tz = pytz.timezone('America/Guayaquil')
            
            # Si el datetime no tiene timezone, asumir que ya está en Ecuador
            # (porque se guardó con get_current_local_time() que usa timezone de Ecuador)
            if value.tzinfo is None:
                # Asumir que la fecha ya está en la zona horaria de Ecuador
                value = ecuador_tz.localize(value)
            
            # Si tiene timezone, convertir a Ecuador
            ecuador_time = value.astimezone(ecuador_tz)
            
            # Formatear para input datetime-local (YYYY-MM-DDTHH:mm)
            return ecuador_time.strftime('%Y-%m-%dT%H:%M')
        except Exception as e:
            # Si hay error, devolver el valor original formateado
            return value.strftime('%Y-%m-%dT%H:%M') if hasattr(value, 'strftime') else ""
    
    # Función para formatear fechas en español
    @app.template_global('momentjs')
    def momentjs():
        from datetime import datetime
        import locale
        
        try:
            locale.setlocale(locale.LC_TIME, 'es_ES.UTF-8')
        except:
            try:
                locale.setlocale(locale.LC_TIME, 'Spanish_Spain.1252')
            except:
                pass
        
        class MomentJS:
            def __init__(self):
                self.date = datetime.now()
            
            def format(self, format_str):
                # Mapeo de formatos moment.js a strftime
                format_map = {
                    'dddd': '%A',      # Nombre completo del día
                    'D': '%d',         # Día del mes
                    'MMMM': '%B',      # Nombre completo del mes
                    'YYYY': '%Y'       # Año completo
                }
                
                for moment_format, strftime_format in format_map.items():
                    format_str = format_str.replace(moment_format, strftime_format)
                
                return self.date.strftime(format_str)
        
        return MomentJS()

# FIX HOSTING (2026-07-10):
# NO crear la app al importar este módulo.
# passenger_wsgi.py ya hace create_app('hosting'). Si también creamos
# la app aquí, cada worker arranca DOS veces (más lento, más inestable,
# y encaja con los reinicios constantes del log passenger_app).
if __name__ == '__main__':
    app = create_app(os.environ.get('FLASK_ENV', 'development'))
    app.run(
        host='0.0.0.0',
        port=int(os.environ.get('PORT', 5001)),
        debug=app.config['DEBUG']
    )
