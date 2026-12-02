"""
Rutas para la gestión de funcionarios en GUESTMEDICAL
Administra empleados de planta y prestadores de servicio
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash
from extensions import db
from models.employee import Employee
from models.role import Role

admin_employees_bp = Blueprint('admin_employees', __name__, url_prefix='/admin/employees')

def get_available_roles():
    """Obtener roles disponibles para asignar a funcionarios"""
    return Role.query.filter_by(is_active=True).order_by(Role.name).all()

def get_operational_roles():
    """Obtener solo roles operativos (DOCTOR y ENFERMERO) para doble rol"""
    return Role.query.filter(
        Role.id.in_([2, 3]),  # ID 2 = ENFERMERO, ID 3 = DOCTOR
        Role.is_active == True
    ).order_by(Role.name).all()

@admin_employees_bp.route('/')
@login_required
def index():
    """Lista de funcionarios"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Obtener parámetros de filtro
    search = request.args.get('search', '')
    employee_type = request.args.get('employee_type', '')
    status = request.args.get('status', '')
    role = request.args.get('role', '')
    
    # Construir query base con join a roles (especificar explícitamente role_id para evitar ambigüedad)
    from models.role import Role
    query = db.session.query(Employee, Role).join(
        Role, 
        Employee.role_id == Role.id  # Usar explícitamente role_id, no operational_role_id
    )
    
    # Aplicar filtros
    if search:
        query = query.filter(
            db.or_(
                Employee.first_name.ilike(f'%{search}%'),
                Employee.last_name.ilike(f'%{search}%'),
                Employee.identification.ilike(f'%{search}%'),
                Employee.email.ilike(f'%{search}%')
            )
        )
    
    if employee_type:
        query = query.filter(Employee.employee_type == employee_type)
    
    if status == 'active':
        query = query.filter(Employee.is_active == True)
    elif status == 'inactive':
        query = query.filter(Employee.is_active == False)
    
    if role:
        query = query.filter(Employee.role_id == role)
    
    # Obtener funcionarios con información del rol
    results = query.all()
    
    # Formatear datos para el template
    employees = []
    for employee, role_obj in results:
        # Asignar el objeto Role real al empleado usando role_obj
        employee.role_obj = role_obj
        employees.append(employee)
    
    # También obtener empleados sin rol (si los hay)
    employees_without_role = Employee.query.filter_by(role_id=None).all()
    for employee in employees_without_role:
        if employee not in [e for e in employees]:
            employee.role_obj = None
            employees.append(employee)
    
    return render_template('admin/employees/index.html', 
                         employees=employees, 
                         roles=get_available_roles())

@admin_employees_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Crear nuevo funcionario"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    if request.method == 'POST':
        try:
            # Verificar si la cédula ya existe
            identification = request.form.get('identification')
            existing_employee = Employee.query.filter_by(identification=identification).first()
            if existing_employee:
                flash('Ya existe un funcionario con esta cédula', 'error')
                return render_template('admin/employees/new.html', 
                                     roles=get_available_roles(),
                                     operational_roles=get_operational_roles())
            
            # Verificar si el email ya existe
            email = request.form.get('email')
            existing_email = Employee.query.filter_by(email=email).first()
            if existing_email:
                flash('Ya existe un funcionario con este email', 'error')
                return render_template('admin/employees/new.html', 
                                     roles=get_available_roles(),
                                     operational_roles=get_operational_roles())
            
            # Verificar si el username ya existe
            username = request.form.get('username')
            existing_username = Employee.query.filter_by(username=username).first()
            if existing_username:
                flash('Ya existe un funcionario con este nombre de usuario', 'error')
                return render_template('admin/employees/new.html', 
                                     roles=get_available_roles(),
                                     operational_roles=get_operational_roles())
            
            
            # Crear nuevo funcionario
            employee = Employee(
                identification=identification,
                first_name=request.form.get('first_name'),
                last_name=request.form.get('last_name'),
                address=request.form.get('address'),
                email=email,
                username=username,
                password_hash='',  # Se establecerá con set_password
                status=request.form.get('status', 'active'),
                employee_type=request.form.get('employee_type'),
                bank_name=request.form.get('bank_name'),
                account_type=request.form.get('account_type'),
                account_number=request.form.get('account_number'),
                phone=request.form.get('phone'),
                role_id=request.form.get('role_id'),
                created_by=current_user.id
            )
            
            # Manejar doble rol si está activado
            if request.form.get('has_double_role') == 'on':
                operational_role_id = request.form.get('operational_role_id')
                if operational_role_id:
                    employee.operational_role_id = operational_role_id
            else:
                employee.operational_role_id = None
            
            # Establecer contraseña usando el método del modelo
            employee.set_password(request.form.get('password'))
            
            # Agregar empleado a la sesión
            db.session.add(employee)
            db.session.commit()
            
            flash('Funcionario creado exitosamente. Ahora puede iniciar sesión con su usuario y contraseña.', 'success')
            return redirect(url_for('admin_employees.show', employee_id=employee.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear funcionario: {str(e)}', 'error')
            return render_template('admin/employees/new.html', 
                                 roles=get_available_roles(),
                                 operational_roles=get_operational_roles())
    
    return render_template('admin/employees/new.html', 
                         roles=get_available_roles(),
                         operational_roles=get_operational_roles())

@admin_employees_bp.route('/<int:employee_id>')
@login_required
def show(employee_id):
    """Ver detalles del funcionario"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    employee = Employee.query.get_or_404(employee_id)
    return render_template('admin/employees/show.html', employee=employee)

@admin_employees_bp.route('/<int:employee_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(employee_id):
    """Editar funcionario existente"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    employee = Employee.query.get_or_404(employee_id)
    
    if request.method == 'POST':
        try:
            # Verificar si la cédula ya existe en otro funcionario
            identification = request.form.get('identification')
            if identification != employee.identification:
                existing_employee = Employee.query.filter_by(identification=identification).first()
                if existing_employee:
                    flash('Ya existe otro funcionario con esta cédula', 'error')
                    return render_template('admin/employees/edit.html', 
                                         employee=employee, 
                                         roles=get_available_roles(),
                                         operational_roles=get_operational_roles())
            
            # Verificar si el email ya existe en otro funcionario
            email = request.form.get('email')
            if email != employee.email:
                existing_email = Employee.query.filter_by(email=email).first()
                if existing_email:
                    flash('Ya existe otro funcionario con este email', 'error')
                    return render_template('admin/employees/edit.html', 
                                         employee=employee, 
                                         roles=get_available_roles(),
                                         operational_roles=get_operational_roles())
            
            # Verificar si el username ya existe en otro funcionario
            username = request.form.get('username')
            if username != employee.username:
                existing_username = Employee.query.filter_by(username=username).first()
                if existing_username:
                    flash('Ya existe otro funcionario con este nombre de usuario', 'error')
                    return render_template('admin/employees/edit.html', 
                                         employee=employee, 
                                         roles=get_available_roles(),
                                         operational_roles=get_operational_roles())
            
            
            # Actualizar datos del funcionario
            employee.identification = identification
            employee.first_name = request.form.get('first_name')
            employee.last_name = request.form.get('last_name')
            employee.address = request.form.get('address')
            employee.email = email
            employee.username = username
            employee.status = 'active' if request.form.get('status') else 'inactive'
            employee.employee_type = request.form.get('employee_type')
            employee.bank_name = request.form.get('bank_name')
            employee.account_type = request.form.get('account_type')
            employee.account_number = request.form.get('account_number')
            employee.phone = request.form.get('phone')
            employee.role_id = request.form.get('role_id')
            
            # Manejar doble rol
            if request.form.get('has_double_role') == 'on':
                operational_role_id = request.form.get('operational_role_id')
                if operational_role_id:
                    employee.operational_role_id = operational_role_id
                else:
                    # Si el checkbox está activado pero no se seleccionó rol, no hacer nada
                    pass
            else:
                # Si el checkbox no está activado, eliminar el rol operativo
                employee.operational_role_id = None
            
            # Actualizar contraseña si se proporcionó una nueva
            new_password = request.form.get('password')
            if new_password:
                employee.set_password(new_password)
            
            db.session.commit()
            flash('Funcionario actualizado exitosamente', 'success')
            return redirect(url_for('admin_employees.show', employee_id=employee.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar funcionario: {str(e)}', 'error')
            return render_template('admin/employees/edit.html', 
                                 employee=employee, 
                                 roles=get_available_roles(),
                                 operational_roles=get_operational_roles())
    
    return render_template('admin/employees/edit.html', 
                         employee=employee, 
                         roles=get_available_roles(),
                         operational_roles=get_operational_roles())

@admin_employees_bp.route('/<int:employee_id>/toggle-status', methods=['POST'])
@login_required
def toggle_status(employee_id):
    """Activar/Desactivar funcionario"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    employee = Employee.query.get_or_404(employee_id)
    
    try:
        # Cambiar el estado
        employee.is_active = not employee.is_active
        status = 'activado' if employee.is_active else 'desactivado'
        
        db.session.commit()
        flash(f'Funcionario "{employee.first_name} {employee.last_name}" {status} exitosamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado del funcionario: {str(e)}', 'error')
    
    return redirect(url_for('admin_employees.index'))

@admin_employees_bp.route('/<int:employee_id>/delete', methods=['POST'])
@login_required
def delete(employee_id):
    """Eliminar funcionario (soft delete)"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    
    employee = Employee.query.get_or_404(employee_id)
    
    try:
        # Marcar como inactivo
        employee.is_active = False
        employee.status = 'inactive'
        
        
        db.session.commit()
        flash('Funcionario eliminado exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar funcionario: {str(e)}', 'error')
    
    return redirect(url_for('admin_employees.index'))

# API endpoints para validaciones en tiempo real
@admin_employees_bp.route('/api/check-identification')
def api_check_identification():
    """API para verificar si una cédula ya existe"""
    identification = request.args.get('identification')
    if not identification:
        return {'exists': False}
    
    exists = Employee.query.filter_by(identification=identification).first() is not None
    return {'exists': exists}

@admin_employees_bp.route('/api/check-email')
def api_check_email():
    """API para verificar si un email ya existe"""
    email = request.args.get('email')
    if not email:
        return {'exists': False}
    
    exists = Employee.query.filter_by(email=email).first() is not None
    return {'exists': exists}

@admin_employees_bp.route('/api/check-username')
def api_check_username():
    """API para verificar si un username ya existe"""
    username = request.args.get('username')
    if not username:
        return {'exists': False}
    
    exists = Employee.query.filter_by(username=username).first() is not None
    return {'exists': exists}
