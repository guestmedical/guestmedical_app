"""
Rutas de Administración de Roles para GUESTMEDICAL
Gestión de roles con permisos a módulos específicos
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db
from models.role import Role, RolePermission
from werkzeug.security import generate_password_hash

admin_roles_bp = Blueprint('admin_roles', __name__, url_prefix='/admin/roles')

# Lista de módulos disponibles en el sistema
SYSTEM_MODULES = [
    'patients', 'medical_attention', 'inventory', 'formulas', 
    'prescriptions', 'hospitalization', 'laboratory', 'admin'
]

@admin_roles_bp.route('/')
@login_required
def index():
    """Lista de roles del sistema"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Obtener parámetros de filtro
    search = request.args.get('search', '').strip()
    status = request.args.get('status', '').strip()
    
    # Query base
    query = Role.query
    
    # Aplicar filtros
    if status == 'active':
        query = query.filter_by(is_active=True)
    elif status == 'inactive':
        query = query.filter_by(is_active=False)
    # Si no hay filtro de status, mostrar todos
    
    # Filtro de búsqueda por nombre o descripción
    if search:
        query = query.filter(
            db.or_(
                Role.name.ilike(f'%{search}%'),
                Role.description.ilike(f'%{search}%')
            )
        )
    
    # Ordenar
    roles = query.order_by(Role.created_at.desc()).all()
    
    # Calcular estadísticas para cada rol
    from models.employee import Employee
    for role in roles:
        role.permissions_count = role.permissions.filter_by(is_active=True).count()
        role.users_count = Employee.query.filter_by(role_id=role.id, is_active=True).count()
    
    return render_template('admin/roles/index.html', roles=roles, modules=SYSTEM_MODULES)

@admin_roles_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Crear nuevo rol"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    if request.method == 'POST':
        try:
            # Crear nuevo rol
            role = Role(
                name=request.form.get('name'),
                description=request.form.get('description'),
                created_by=current_user.id
            )
            
            db.session.add(role)
            db.session.flush()  # Para obtener el ID del rol
            
            # Procesar permisos del rol
            for module in SYSTEM_MODULES:
                can_view = request.form.get(f'{module}_view') == 'on'
                can_create = request.form.get(f'{module}_create') == 'on'
                can_update = request.form.get(f'{module}_edit') == 'on'
                can_delete = request.form.get(f'{module}_delete') == 'on'
                
                permission = RolePermission(
                    role_id=role.id,
                    module_name=module,
                    can_view=can_view,
                    can_create=can_create,
                    can_update=can_update,
                    can_delete=can_delete
                )
                db.session.add(permission)
            
            db.session.commit()
            flash('Rol creado exitosamente', 'success')
            return redirect(url_for('admin_roles.show', role_id=role.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear rol: {str(e)}', 'error')
            return render_template('admin/roles/new.html', modules=SYSTEM_MODULES)
    
    return render_template('admin/roles/new.html', modules=SYSTEM_MODULES)

@admin_roles_bp.route('/<int:role_id>')
@login_required
def show(role_id):
    """Ver detalles del rol"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    from models.employee import Employee
    
    role = Role.query.get_or_404(role_id)
    
    # Calcular estadísticas
    permissions_count = role.permissions.filter_by(is_active=True).count()
    users_count = Employee.query.filter_by(role_id=role_id, is_active=True).count()
    
    # Obtener usuarios con este rol
    users_with_role = Employee.query.filter_by(role_id=role_id, is_active=True).all()
    
    # Agregar las estadísticas y usuarios al objeto role para que estén disponibles en el template
    role.permissions_count = permissions_count
    role.users_count = users_count
    role.users = users_with_role
    
    return render_template('admin/roles/show.html', role=role, modules=SYSTEM_MODULES)

@admin_roles_bp.route('/<int:role_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(role_id):
    """Editar rol existente"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    role = Role.query.get_or_404(role_id)
    
    if request.method == 'POST':
        try:
            # Actualizar datos básicos
            role.name = request.form.get('name')
            role.description = request.form.get('description')
            
            # Actualizar permisos
            for module in SYSTEM_MODULES:
                # Buscar permiso existente o crear uno nuevo
                permission = RolePermission.query.filter_by(
                    role_id=role.id, 
                    module_name=module
                ).first()
                
                if not permission:
                    permission = RolePermission(role_id=role.id, module_name=module)
                    db.session.add(permission)
                
                # Actualizar permisos
                permission.can_view = request.form.get(f'{module}_view') == 'on'
                permission.can_create = request.form.get(f'{module}_create') == 'on'
                permission.can_update = request.form.get(f'{module}_edit') == 'on'
                permission.can_delete = request.form.get(f'{module}_delete') == 'on'
            
            db.session.commit()
            flash('Rol actualizado exitosamente', 'success')
            return redirect(url_for('admin_roles.show', role_id=role.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar rol: {str(e)}', 'error')
    
    return render_template('admin/roles/edit.html', role=role, modules=SYSTEM_MODULES)

@admin_roles_bp.route('/<int:role_id>/toggle-status', methods=['POST'])
@login_required
def toggle_status(role_id):
    """Activar/Desactivar rol"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    role = Role.query.get_or_404(role_id)
    
    try:
        # Cambiar el estado
        role.is_active = not role.is_active
        status = 'activado' if role.is_active else 'desactivado'
        
        db.session.commit()
        flash(f'Rol "{role.name}" {status} exitosamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado del rol: {str(e)}', 'error')
    
    return redirect(url_for('admin_roles.index'))

@admin_roles_bp.route('/<int:role_id>/delete', methods=['POST'])
@login_required
def delete(role_id):
    """Eliminar rol (soft delete)"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    role = Role.query.get_or_404(role_id)
    
    try:
        role.is_active = False
        db.session.commit()
        flash('Rol eliminado exitosamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar rol: {str(e)}', 'error')
    
    return redirect(url_for('admin_roles.index'))

@admin_roles_bp.route('/api/check-name')
@login_required
def api_check_name():
    """API para verificar si un nombre de rol ya existe"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        return jsonify({'error': 'No autorizado'}), 403
    
    name = request.args.get('name', '')
    if not name:
        return jsonify({'error': 'Nombre requerido'}), 400
    
    existing_role = Role.query.filter_by(name=name, is_active=True).first()
    return jsonify({'exists': existing_role is not None})









