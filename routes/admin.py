"""
Rutas de Administración para GUESTMEDICAL
Gestión de usuarios, roles y configuración del sistema
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from extensions import db
from models.user import User
from utils.realtime_updates import html_response_no_cache, redirect_no_cache, url_with_cache_bust

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

@admin_bp.before_request
def require_admin():
    """Verificar que el usuario sea administrador"""
    if not current_user.is_authenticated or not current_user.has_permission('admin'):
        flash('Acceso denegado. Se requieren permisos de administrador.', 'error')
        return redirect(url_for('main.dashboard'))

@admin_bp.route('/')
@login_required
def admin_dashboard():
    """Dashboard de administración"""
    from models.role import Role
    from models.employee import Employee
    
    # Estadísticas del sistema
    total_roles = Role.query.filter_by(is_active=True).count()
    total_employees = Employee.query.filter_by(is_active=True).count()
    # total_users = User.query.filter_by(is_active=True).count()  # Comentado: sistema unificado con Employee
    total_users = total_employees  # Usar el mismo valor que employees
    
    return render_template('admin/dashboard.html', 
                         total_roles=total_roles,
                         total_employees=total_employees,
                         total_users=total_users)

@admin_bp.route('/staff-control')
@login_required
def staff_control():
    """Dashboard de control del personal médico"""
    from models.employee import Employee
    from models.medical_attention import MedicalAttention, MedicalAttentionService
    from models.hospitalization import Hospitalization, HospitalizationStaff
    from models.role import Role
    
    # Obtener todos los empleados médicos:
    # 1. Empleados con rol principal DOCTOR, ENFERMERO, DIR. MÉDICO, DIR. ENFERMERÍA
    # 2. Empleados con rol operativo secundario DOCTOR o ENFERMERO
    from sqlalchemy import or_
    
    # Obtener IDs de roles médicos principales (incluyendo directores)
    main_role_ids = [r.id for r in Role.query.filter(
        or_(
            Role.name.in_(['DOCTOR', 'ENFERMERO']),
            Role.name.ilike('DIR.%MÉDICO%'),
            Role.name.ilike('DIR.%MEDICO%'),
            Role.name.ilike('DIR.%ENFERMERÍA%'),
            Role.name.ilike('DIR.%ENFERMERIA%')
        )
    ).all()]
    
    # Obtener IDs de roles operativos secundarios
    operational_role_ids = [r.id for r in Role.query.filter(
        Role.name.in_(['DOCTOR', 'ENFERMERO'])
    ).all()]
    
    # Consulta principal: empleados con rol principal médico O con rol operativo secundario
    medical_staff = Employee.query.filter(
        or_(
            Employee.role_id.in_(main_role_ids),
            Employee.operational_role_id.in_(operational_role_ids)
        )
    ).all()
    
    # Preparar datos para cada empleado
    staff_data = []
    for employee in medical_staff:
        # Estado médico registrado y estado general de la tarjeta
        medical_status = (employee.medical_status or 'DISPONIBLE').upper()
        if medical_status == 'OCUPADO':
            status = 'OCUPADO'
            status_color = 'warning'
        else:
            status = 'DISPONIBLE'
            status_color = 'success'
        
        # Para información adicional, se listan actividades activas reales
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == employee.id,
            MedicalAttentionService.status == 'E'
        ).all()
        
        active_hospitalizations = Hospitalization.query.join(
            HospitalizationStaff,
            Hospitalization.id == HospitalizationStaff.hospitalization_id
        ).filter(
            HospitalizationStaff.employee_id == employee.id,
            HospitalizationStaff.is_active == True,
            HospitalizationStaff.shift_status == 'active',
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).all()
        
        # Preparar información de actividades activas
        active_activities = []
        
        # Agregar servicios activos
        for service in active_services:
            active_activities.append({
                'type': 'servicio',
                'name': service.service.name_es if service.service else f'Servicio {service.id}',
                'start_time': service.hora_inicio.strftime('%H:%M') if service.hora_inicio else 'N/A',
                'attention_code': service.medical_attention.attention_code if service.medical_attention else 'N/A'
            })
        
        # Agregar hospitalizaciones activas (solo con turnos activos)
        for hosp in active_hospitalizations:
            # Obtener información del turno activo
            staff_assignment = HospitalizationStaff.query.filter_by(
                hospitalization_id=hosp.id,
                employee_id=employee.id,
                shift_status='active',
                is_active=True
            ).first()
            
            shift_start_time = staff_assignment.shift_start.strftime('%H:%M') if staff_assignment and staff_assignment.shift_start else 'N/A'
            
            active_activities.append({
                'type': 'hospitalización',
                'name': hosp.hospitalization_code,
                'start_time': shift_start_time,  # Hora de inicio del turno, no de la hospitalización
                'attention_code': hosp.hospitalization_code
            })
        
        # Determinar el nombre del rol a mostrar (priorizar rol operativo si existe)
        role_name = 'Sin rol'
        if employee.operational_role_obj:
            role_name = employee.operational_role_obj.name
        elif employee.role:
            role_name = employee.role.name
        
        # Detectar inconsistencias: estado DISPONIBLE pero con actividades activas
        has_inconsistency = (status == 'DISPONIBLE' and len(active_activities) > 0)
        
        # Mostrar botón de liberar si está OCUPADO o si hay inconsistencias
        show_release_button = (status == 'OCUPADO' or has_inconsistency)
        
        staff_data.append({
            'employee': employee,
            'status': status,
            'status_color': status_color,
            'medical_status': medical_status,
            'active_activities': active_activities,
            'role_name': role_name,
            'has_inconsistency': has_inconsistency,
            'show_release_button': show_release_button
        })
    
    # Obtener roles únicos para filtros (incluyendo directores)
    roles = Role.query.filter(
        or_(
            Role.name.in_(['DOCTOR', 'ENFERMERO']),
            Role.name.ilike('DIR.%MÉDICO%'),
            Role.name.ilike('DIR.%MEDICO%'),
            Role.name.ilike('DIR.%ENFERMERÍA%'),
            Role.name.ilike('DIR.%ENFERMERIA%')
        )
    ).all()
    
    return render_template('admin/staff_control.html',
                         staff_data=staff_data,
                         roles=roles)

@admin_bp.route('/staff/force-release-complete', methods=['POST'])
@login_required
def force_release_complete():
    """API para liberar completamente a un empleado (función de emergencia para administradores)"""
    from flask import jsonify, current_app
    from models.employee import Employee
    from models.medical_attention import MedicalAttentionService
    from models.hospitalization import HospitalizationStaff
    from datetime import datetime, timedelta
    import pytz
    
    try:
        data = request.get_json()
        employee_id = data.get('employee_id')
        
        if not employee_id:
            return jsonify({'success': False, 'message': 'ID de empleado requerido'}), 400
        
        # Obtener el empleado
        employee = Employee.query.get(employee_id)
        if not employee:
            return jsonify({'success': False, 'message': 'Empleado no encontrado'}), 404
        
        # Obtener hora actual en zona horaria de Ecuador
        ecuador_tz = pytz.timezone('America/Guayaquil')
        current_time = datetime.now(ecuador_tz)
        
        # Guardar estado original para no cambiarlo si ya está disponible
        original_status = (employee.medical_status or 'disponible').upper()
        
        # 1. Finalizar todos los servicios activos
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == employee_id,
            MedicalAttentionService.status == 'E'  # Ejecutando
        ).all()
        
        services_finalized = 0
        services_info = []
        for service in active_services:
            try:
                # Si no tiene hora de inicio, establecerla con la hora actual
                if not service.hora_inicio:
                    service.hora_inicio = current_time
                
                # Normalizar hora_inicio para comparación
                hora_inicio_normalized = service.hora_inicio
                if hora_inicio_normalized.tzinfo is None:
                    hora_inicio_normalized = ecuador_tz.localize(hora_inicio_normalized)
                elif hora_inicio_normalized.tzinfo != ecuador_tz:
                    hora_inicio_normalized = hora_inicio_normalized.astimezone(ecuador_tz)
                
                # Establecer hora de fin con la hora actual
                service_hora_fin = current_time
                
                # Validar que hora_fin no sea anterior a hora_inicio
                if hora_inicio_normalized and service_hora_fin < hora_inicio_normalized:
                    # Ajustar: usar hora_inicio + 1 minuto como mínimo
                    service_hora_fin = hora_inicio_normalized + timedelta(minutes=1)
                
                # Finalizar el servicio
                service.hora_fin = service_hora_fin
                service.status = 'F'  # Finalizado
                service.diagnosis = 'Finalizado automáticamente por administrador'
                
                services_finalized += 1
                services_info.append({
                    'id': service.id,
                    'service_name': service.service.name_es if service.service else f'Servicio {service.id}',
                    'attention_id': service.medical_attention_id,
                    'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None,
                    'hora_fin': service.hora_fin.isoformat() if service.hora_fin else None
                })
                
                current_app.logger.info(f"Servicio {service.id} finalizado automáticamente por administrador")
            except Exception as e:
                current_app.logger.error(f"Error finalizando servicio {service.id}: {e}")
        
        # Guardar cambios de servicios antes de continuar
        if services_finalized > 0:
            db.session.commit()
        
        # 2. Finalizar todos los turnos activos en hospitalizaciones
        active_shifts = HospitalizationStaff.query.filter(
            HospitalizationStaff.employee_id == employee_id,
            HospitalizationStaff.shift_status == 'active'
        ).all()
        
        shifts_finalized = 0
        shifts_info = []
        for shift in active_shifts:
            try:
                # Si no tiene hora de inicio, establecerla con la hora actual
                if not shift.shift_start:
                    shift.shift_start = current_time
                
                # Finalizar el turno
                shift.shift_end = current_time
                shift.shift_status = 'completed'
                shift.is_active = False
                if shift.shift_observations:
                    shift.shift_observations += ' [Finalizado automáticamente por administrador]'
                else:
                    shift.shift_observations = '[Finalizado automáticamente por administrador]'
                shift.last_shift_update = current_time
                
                shifts_finalized += 1
                shifts_info.append({
                    'id': shift.id,
                    'hospitalization_id': shift.hospitalization_id,
                    'shift_start': shift.shift_start.isoformat() if shift.shift_start else None,
                    'shift_end': shift.shift_end.isoformat() if shift.shift_end else None
                })
                
                current_app.logger.info(f"Turno {shift.id} finalizado automáticamente por administrador")
            except Exception as e:
                current_app.logger.error(f"Error finalizando turno {shift.id}: {e}")
        
        # Guardar cambios de turnos
        if shifts_finalized > 0:
            db.session.commit()
        
        # 3. Solo cambiar el estado del empleado si NO está disponible
        # Si ya está disponible, no lo cambiamos
        status_changed = False
        if original_status != 'DISPONIBLE':
            employee.set_available()
            status_changed = True
            db.session.commit()
        
        # Mensaje final
        message_parts = []
        if services_finalized > 0:
            message_parts.append(f"{services_finalized} servicio(s) finalizado(s)")
        if shifts_finalized > 0:
            message_parts.append(f"{shifts_finalized} turno(s) finalizado(s)")
        if status_changed:
            message_parts.append("estado actualizado a disponible")
        
        if message_parts:
            message = f"Empleado {employee.get_full_name()}: {', '.join(message_parts)}"
        else:
            message = f"Empleado {employee.get_full_name()}: No se encontraron actividades activas para finalizar"
        
        return jsonify({
            'success': True,
            'message': message,
            'services_finalized': services_finalized,
            'shifts_finalized': shifts_finalized,
            'status_changed': status_changed,
            'services_info': services_info,
            'shifts_info': shifts_info,
            'employee': {
                'id': employee.id,
                'name': employee.get_full_name(),
                'current_status': employee.medical_status,
                'original_status': original_status.lower()
            }
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en force_release_complete: {str(e)}")
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500

@admin_bp.route('/users')
@login_required
def users():
    """Gestión de usuarios"""
    users_list = Employee.query.all()  # Sistema unificado: usar Employee en lugar de User
    return render_template('admin/users.html', users=users_list)

@admin_bp.route('/users/new', methods=['GET', 'POST'])
@login_required
def new_user():
    """Crear nuevo usuario"""
    if request.method == 'POST':
        # Lógica para crear usuario
        flash('Usuario creado exitosamente', 'success')
        return redirect(url_for('admin.users'))
    
    return render_template('admin/new_user.html')

@admin_bp.route('/users/<int:user_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_user(user_id):
    """Editar usuario existente"""
    user = Employee.query.get_or_404(user_id)  # Sistema unificado: usar Employee en lugar de User
    
    if request.method == 'POST':
        # Lógica para editar usuario
        flash('Usuario actualizado exitosamente', 'success')
        return redirect(url_for('admin.users'))
    
    return render_template('admin/edit_user.html', user=user)

@admin_bp.route('/system')
@login_required
def system_config():
    """Configuración del sistema"""
    return render_template('admin/system_config.html')


@admin_bp.route('/simulations/medical-attention')
@login_required
def medical_attention_simulation():
    """Simulación de atención médica sin datos de paciente"""
    from models.service_category import Hotel, ServiceCategory

    hotels = Hotel.query.filter_by(is_active=True).order_by(Hotel.name.asc()).all()
    hotels_payload = []
    for hotel in hotels:
        category = hotel.service_category
        multiplier = 1.0
        category_id = None
        category_name = 'Sin categoría'

        if category:
            category_id = category.id
            category_name = category.name
            multiplier = float(category.price_multiplier) if category.price_multiplier else 1.0

        hotels_payload.append({
            'id': hotel.id,
            'name': hotel.name,
            'category_id': category_id,
            'category_name': category_name,
            'multiplier': multiplier
        })

    service_categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name.asc()).all()

    return render_template(
        'admin/simulations/medical_attention.html',
        hotels=hotels,
        hotels_payload=hotels_payload,
        service_categories=service_categories
    )


@admin_bp.route('/inventory-inconsistencies')
@login_required
def inventory_inconsistencies():
    """Lista de ítems con cantidades en bodega descuadradas respecto a movimientos. Permite aplicar recálculo a seleccionados o todos."""
    from routes.inventory import get_items_with_bodega_inconsistencies
    items = get_items_with_bodega_inconsistencies()
    template = render_template('admin/inventory_inconsistencies.html', items=items)
    return html_response_no_cache(template)


@admin_bp.route('/inventory-inconsistencies/apply', methods=['POST'])
@login_required
def inventory_inconsistencies_apply():
    """Sincroniza location_stock desde movimientos para ítems seleccionados (o todos). Sin ingresos/egresos nuevos."""
    from routes.inventory import get_items_with_bodega_inconsistencies, sync_location_stock_from_movements_for_item
    item_ids = request.form.getlist('item_ids[]', type=int)
    apply_all = request.form.get('apply_all', '').lower() in ('1', 'true', 'yes', 'on')
    if apply_all:
        item_ids = [x['item_id'] for x in get_items_with_bodega_inconsistencies()]
    if not item_ids:
        flash('No hay ítems seleccionados ni ítems con inconsistencia.', 'info')
        return redirect(url_for('admin.inventory_inconsistencies'))
    ok_count = 0
    errors = []
    for iid in item_ids:
        sync_ok, err = sync_location_stock_from_movements_for_item(iid)
        if err or not sync_ok:
            errors.append(f"Ítem {iid}: {err or 'error desconocido'}")
        else:
            ok_count += 1
    if errors:
        for msg in errors[:5]:
            flash(msg, 'error')
        if len(errors) > 5:
            flash(f"... y {len(errors) - 5} error(es) más.", 'error')
    if ok_count:
        flash(
            f'Sincronización aplicada a {ok_count} ítem(s). Stock en ubicaciones físicas alineado con movimientos; '
            f'no se crearon ingresos ni egresos nuevos.',
            'success',
        )
    url = url_with_cache_bust(url_for('admin.inventory_inconsistencies'))
    return redirect_no_cache(url)


