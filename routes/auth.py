"""
Rutas de Autenticación para GUESTMEDICAL
Gestiona login, logout y autenticación de usuarios
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, session, jsonify
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash
from extensions import db, safe_next_path, redirect_without_encoding, login_redirect, LOGIN_PATH
from models.employee import Employee
from datetime import datetime
import pytz

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

def _redirect_after_login():
    """
    FIX HOSTING (2026-07-10):
    Tras login exitoso, volver a ?next= si es seguro; si no, al dashboard.
    No pasar None a safe_next_path con fallback a la URL actual (eso
    redirigía otra vez a /auth/login y parecía que "no entraba").
    """
    raw_next = request.args.get('next') or request.form.get('next')
    next_path = safe_next_path(raw_next)  # sin from_current_request
    if next_path:
        return redirect_without_encoding(next_path)
    return redirect_without_encoding('/dashboard')

def _do_login():
    """
    Lógica de login.
    FIX HOSTING (2026-07-10): next con "/" literal (sin %2F) para este hosting.
    """
    if current_user.is_authenticated:
        return _redirect_after_login()
    
    # Preservar next en el formulario (ruta con "/" literal, sin %2F)
    next_path = safe_next_path(request.args.get('next') or request.form.get('next'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        if not username or not password:
            flash('Por favor complete todos los campos', 'error')
            return render_template('auth/login.html', next_path=next_path)
        
        user = Employee.query.filter_by(username=username).first()
        
        if user and user.check_password(password):
            if user.is_active:
                login_user(user, remember=True)
                # Usuarios con solo perfil operativo (solo enfermero/doctor) inician en modo operativo.
                # Los de perfil doble inician en modo administrativo y pueden cambiar.
                if hasattr(user, 'has_only_operational_profile') and user.has_only_operational_profile():
                    session['user_mode'] = 'operational'
                else:
                    session['user_mode'] = 'administrative'
                # Actualizar último login
                user.last_login = get_current_local_time()
                db.session.commit()
                flash(f'¡Bienvenido, {user.get_full_name()}!', 'success')
                return _redirect_after_login()
            else:
                flash('Su cuenta está desactivada. Contacte al administrador.', 'error')
        else:
            flash('Usuario o contraseña incorrectos', 'error')
    
    return render_template('auth/login.html', next_path=next_path)


@auth_bp.record_once
def _register_acceso_login(state):
    """
    FIX HOSTING (2026-07-10):
    Registra /acceso fuera del prefijo /auth porque /auth/login
    a menudo lo bloquea Apache (404 ErrorDocument).
    """
    app = state.app

    @app.route('/acceso', methods=['GET', 'POST'], endpoint='auth.acceso')
    def acceso():
        return _do_login()


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """
    Alias histórico /auth/login.
    Si Apache lo bloquea, usar /acceso.
    """
    return _do_login()

@auth_bp.route('/logout')
@login_required
def logout():
    """Cerrar sesión"""
    # Limpiar el modo de usuario de la sesión
    session.pop('user_mode', None)
    logout_user()
    flash('Ha cerrado sesión exitosamente', 'info')
    # FIX HOSTING (2026-07-10): ir a /acceso (no /auth/login, que Apache 404)
    return login_redirect()

@auth_bp.route('/profile')
@login_required
def profile():
    """Perfil del usuario"""
    from models.medical_attention import MedicalAttention, MedicalAttentionService
    from models.hospitalization import Hospitalization, HospitalizationStaff
    from datetime import datetime, date
    
    # Obtener parámetros de filtro de fecha
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    # Convertir fechas si se proporcionan
    start_datetime = None
    end_datetime = None
    
    if start_date:
        try:
            start_datetime = datetime.strptime(start_date, '%Y-%m-%d')
        except ValueError:
            start_date = None
    
    if end_date:
        try:
            end_datetime = datetime.strptime(end_date, '%Y-%m-%d')
            # Agregar 23:59:59 al final del día
            end_datetime = end_datetime.replace(hour=23, minute=59, second=59)
        except ValueError:
            end_date = None
    
    # Obtener jornadas iniciadas por el usuario (como en gestión de pagos)
    user_attentions = []
    if current_user.is_medical_staff():
        # Construir la consulta base
        query = db.session.query(MedicalAttention).join(
            MedicalAttentionService,
            MedicalAttention.id == MedicalAttentionService.medical_attention_id
        ).filter(
            MedicalAttentionService.session_user_id == current_user.id,
            MedicalAttentionService.hora_inicio.isnot(None)  # Solo servicios que han sido iniciados
        )
        
        # Aplicar filtros de fecha si se proporcionan
        if start_datetime:
            query = query.filter(MedicalAttentionService.hora_inicio >= start_datetime)
        
        if end_datetime:
            query = query.filter(MedicalAttentionService.hora_inicio <= end_datetime)
        
        # Ejecutar consulta con límite
        user_attentions = query.distinct().order_by(MedicalAttention.start_datetime.desc()).limit(50).all()
    
    # Obtener hospitalizaciones del usuario
    user_hospitalizations = []
    if current_user.is_medical_staff():
        # Para personal médico: hospitalizaciones activas donde está asignado
        user_hospitalizations = Hospitalization.query.join(
            HospitalizationStaff,
            Hospitalization.id == HospitalizationStaff.hospitalization_id
        ).filter(
            HospitalizationStaff.employee_id == current_user.id,
            HospitalizationStaff.is_active.is_(True),
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).order_by(Hospitalization.admission_date.desc()).distinct().all()
    
    return render_template('auth/profile.html', 
                         user_attentions=user_attentions,
                         user_hospitalizations=user_hospitalizations,
                         start_date=start_date,
                         end_date=end_date)

@auth_bp.route('/change-password', methods=['GET', 'POST'])
@login_required
def change_password():
    """Cambiar contraseña"""
    if request.method == 'POST':
        current_password = request.form.get('current_password')
        new_password = request.form.get('new_password')
        confirm_password = request.form.get('confirm_password')
        
        if not current_user.check_password(current_password):
            flash('Contraseña actual incorrecta', 'error')
        elif new_password != confirm_password:
            flash('Las contraseñas nuevas no coinciden', 'error')
        elif len(new_password) < 8:
            flash('La nueva contraseña debe tener al menos 8 caracteres', 'error')
        else:
            current_user.set_password(new_password)
            db.session.commit()
            flash('Contraseña cambiada exitosamente', 'success')
            return redirect(url_for('auth.profile'))
    
    return render_template('auth/change_password.html')

@auth_bp.route('/profile/edit', methods=['GET', 'POST'])
@login_required
def edit_profile():
    """Editar perfil del usuario (solo campos básicos)"""
    if request.method == 'POST':
        try:
            # Solo permitir editar campos básicos del usuario
            current_user.first_name = request.form.get('first_name', '').strip()
            current_user.last_name = request.form.get('last_name', '').strip()
            current_user.email = request.form.get('email', '').strip()
            current_user.phone = request.form.get('phone', '').strip()
            current_user.address = request.form.get('address', '').strip()
            
            # Información bancaria
            current_user.bank_name = request.form.get('bank_name', '').strip()
            current_user.account_type = request.form.get('account_type', '').strip()
            current_user.account_number = request.form.get('account_number', '').strip()
            
            # Validaciones básicas
            if not current_user.first_name or not current_user.last_name:
                flash('El nombre y apellido son obligatorios', 'error')
                return render_template('auth/edit_profile.html')
            
            if not current_user.email:
                flash('El correo electrónico es obligatorio', 'error')
                return render_template('auth/edit_profile.html')
            
            # Verificar si el email ya existe en otro usuario
            existing_user = Employee.query.filter(
                Employee.email == current_user.email,
                Employee.id != current_user.id
            ).first()
            
            if existing_user:
                flash('Este correo electrónico ya está en uso por otro usuario', 'error')
                return render_template('auth/edit_profile.html')
            
            # Actualizar timestamp
            from datetime import datetime
            current_user.updated_at = datetime.utcnow()
            
            db.session.commit()
            flash('Perfil actualizado exitosamente', 'success')
            return redirect(url_for('auth.profile'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar el perfil: {str(e)}', 'error')
            return render_template('auth/edit_profile.html')
    
    return render_template('auth/edit_profile.html')

@auth_bp.route('/switch-mode', methods=['POST'])
@login_required
def switch_mode():
    """Cambiar entre modo administrativo y operativo"""
    if request.method == 'POST':
        # Aceptar mode desde form (incl. hidden), JSON o query
        mode = (
            request.form.get('mode') or
            (request.json.get('mode') if request.is_json else None) or
            request.args.get('mode')
        )
        if not mode or (isinstance(mode, str) and mode.strip() == ''):
            mode = None
        
        if mode not in ['administrative', 'operational']:
            if request.is_json:
                return jsonify({'success': False, 'message': 'Modo inválido'}), 400
            flash('Modo inválido', 'error')
            return redirect(url_for('main.dashboard'))
        
        # Verificar que el usuario puede cambiar a modo operativo
        if mode == 'operational':
            if not current_user.can_switch_to_operational():
                if request.is_json:
                    return jsonify({
                        'success': False, 
                        'message': 'No tienes un rol operativo configurado'
                    }), 403
                flash('No tienes un rol operativo configurado', 'error')
                return redirect(url_for('main.dashboard'))
        
        # Cambiar el modo en la sesión (forzar persistencia para que se guarde en la cookie)
        session['user_mode'] = mode
        session.modified = True
        session.permanent = True  # Usar cookie persistente según PERMANENT_SESSION_LIFETIME
        
        # Mensaje según el modo
        mode_name = 'operativo' if mode == 'operational' else 'administrativo'
        
        if request.is_json:
            return jsonify({
                'success': True,
                'message': f'Modo cambiado a {mode_name}',
                'mode': mode
            })
        
        flash(f'Modo cambiado a {mode_name}', 'success')
        return redirect(request.referrer or url_for('main.dashboard'))
    
    return redirect(url_for('main.dashboard'))

