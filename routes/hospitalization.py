"""
Rutas para gestión de hospitalizaciones
Incluye CRUD de hospitalizaciones, servicios, medicamentos, equipos, etc.
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, current_app, Response, session, send_file
from flask_login import login_required, current_user
from extensions import db
from datetime import datetime
from decimal import Decimal
from models.hospitalization import (
    Hospitalization, HospitalizationStaff, MedicationSupply, InventoryValidation, 
    HospitalizationService, HospitalizationInventory, HospitalizationLaboratory, HospitalizationTransport,
    NursingShift, LaboratoryRecord, FormulaRecord, VitalSigns, HospitalizationPrescription, 
    LaboratoryOrder, HospitalizationDiagnosis, TreatmentPlan, HospitalizationExternalEquipment,
    HospitalizationExternalMedication, HospitalizationMedicalEquipment, HospitalizationWaste, ShiftHistory,
    DoctorShift
)
from models.inventory import EmergencyBagItem, InventoryItem, EmergencyBag
from models.location import Location
from models.medical_attention import MedicalAttention, MedicalAttentionService, get_role_for_employee
# NOTA: Mantenemos algunas clases que aún se usan en funciones específicas
from models.patient import Patient
from models.employee import Employee
from models.formula import Formula
from datetime import datetime, date, timedelta
from sqlalchemy import and_, or_
from sqlalchemy.exc import ProgrammingError
import pytz
import time
import io
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

hospitalization_bp = Blueprint('hospitalization', __name__, url_prefix='/hospitalization')

def generate_hospitalization_code():
    """Generar código único para hospitalización"""
    import random
    timestamp = int(time.time() * 1000)  # Usar milisegundos
    random_suffix = random.randint(100, 999)  # Agregar sufijo aleatorio
    return f"HOSP{timestamp}{random_suffix}"

def get_user_id():
    """Obtener el ID del empleado actual"""
    return current_user.id

def get_current_local_time():
    """Obtener la hora actual en zona horaria de Ecuador"""
    ecuador_tz = pytz.timezone('America/Guayaquil')
    return datetime.now(ecuador_tz)

def _is_operational_mode():
    """True si el usuario eligió modo operador en la sesión (debe ver vistas operador, no admin)."""
    return session.get('user_mode') == 'operational'


@hospitalization_bp.route('/')
@login_required
def index():
    """Lista de hospitalizaciones"""
    query = Hospitalization.query

    # En modo operador siempre vista no-admin; si no, usar permisos del rol activo
    is_admin = False if _is_operational_mode() else (current_user.has_permission('admin') if hasattr(current_user, 'has_permission') else False)

    if not is_admin:
        # Para usuarios no admin (incluyendo médicos/enfermeros): mostrar todas las hospitalizaciones activas
        # Los médicos/enfermeros pueden ver todas las hospitalizaciones activas para iniciar turnos
        query = query.filter(Hospitalization.status.in_(['active', 'ACTIVE']))

    hospitalizations = query.order_by(Hospitalization.created_at.desc()).distinct().all()
    return render_template('hospitalization/index.html', hospitalizations=hospitalizations)

@hospitalization_bp.route('/<int:hospitalization_id>')
@login_required
def show(hospitalization_id):
    """Mostrar detalles de una hospitalización"""
    hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
    
    # Obtener información adicional
    patient = hospitalization.patient
    medical_attention = hospitalization.medical_attention
    staff_members = HospitalizationStaff.query.filter_by(hospitalization_id=hospitalization_id).all()
    
    # En modo operador siempre vista operador (show_inline). Si no, usar permisos del rol activo.
    if _is_operational_mode():
        return render_template('hospitalization/show_inline.html',
                              hospitalization=hospitalization,
                              patient=patient,
                              medical_attention=medical_attention,
                              staff_members=staff_members)
    
    # Usuarios con solo perfil operativo (solo enfermero o solo doctor) siempre ven vista operativa,
    # no la de administrador. Los de perfil doble (ej. dir. enfermería + enfermera) sí pueden ver admin.
    if hasattr(current_user, 'has_only_operational_profile') and current_user.has_only_operational_profile():
        return render_template('hospitalization/show_inline.html',
                              hospitalization=hospitalization,
                              patient=patient,
                              medical_attention=medical_attention,
                              staff_members=staff_members)
    
    # Determinar si el usuario puede ver la vista con filtros (admin o roles con todos los permisos en hospitalización)
    is_admin = current_user.has_permission('admin') if hasattr(current_user, 'has_permission') else False
    can_use_staff_filter = _can_use_hospitalization_staff_filter()
    
    # Si es admin o tiene permisos para usar filtro de funcionarios, usar template con filtros
    if is_admin or can_use_staff_filter:
        use_full = request.args.get('full') in ('1', 'true', 'yes')
        
        if use_full:
            template_name = 'hospitalization/admin_show_working.html'
        else:
            # Usar la versión working que funciona
            template_name = 'hospitalization/admin_show_working.html'
            
        return render_template(template_name, 
                               hospitalization=hospitalization,
                               patient=patient,
                               medical_attention=medical_attention,
                               staff_members=staff_members)
    else:
                return render_template('hospitalization/show_inline.html', 
                                    hospitalization=hospitalization,
                                    patient=patient,
                                    medical_attention=medical_attention,
                                    staff_members=staff_members)

@hospitalization_bp.route('/create', methods=['GET', 'POST'])
@hospitalization_bp.route('/create/<int:patient_id>', methods=['GET', 'POST'])
@hospitalization_bp.route('/create/<int:patient_id>/<int:medical_attention_id>', methods=['GET', 'POST'])
@login_required
def create(patient_id=None, medical_attention_id=None):
    """Crear nueva hospitalización"""
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            patient_id = request.form.get('patient_id')
            medical_attention_id = request.form.get('medical_attention_id')
            medical_kit_id = request.form.get('medical_kit_id')
            admission_date = request.form.get('admission_date')
            address = request.form.get('address')
            observations = request.form.get('observations')
            
            # Validar que se haya seleccionado una maleta
            if not medical_kit_id:
                flash('Debe seleccionar una maleta de insumos', 'error')
                return redirect(url_for('hospitalization.create'))
            
            # Generar código único para la hospitalización
            hospitalization_code = generate_hospitalization_code()
            
            # Crear nueva hospitalización
            hospitalization = Hospitalization(
                hospitalization_code=hospitalization_code,
                patient_id=patient_id,
                medical_attention_id=medical_attention_id if medical_attention_id else None,
                medical_kit_id=medical_kit_id,
                admission_date=datetime.strptime(admission_date, '%Y-%m-%d') if admission_date else None,
                address=address,
                observations=observations,
                created_by=current_user.id
            )
            
            db.session.add(hospitalization)
            
            # Marcar la maleta como ocupada
            from models.inventory import EmergencyBag
            emergency_bag = EmergencyBag.query.get(medical_kit_id)
            if emergency_bag:
                emergency_bag.is_occupied = True
                emergency_bag.current_location = f"Hospitalización {hospitalization.hospitalization_code}"
                
            db.session.commit()
            
            flash('Hospitalización creada exitosamente', 'success')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear hospitalización: {str(e)}', 'error')
    
    # Obtener pacientes para el formulario
    patients = Patient.query.filter_by(is_active=True).all()
    
    # Obtener todas las maletas activas
    from models.inventory import EmergencyBag
    emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
    
    # Si se pasó un patient_id como parámetro, prellenar ese paciente
    prefill_patient = None
    if patient_id:
        prefill_patient = Patient.query.get(patient_id)
    
    # Si se pasó un medical_attention_id, prellenar esa atención
    prefill_medical_attention = None
    if medical_attention_id:
        prefill_medical_attention = MedicalAttention.query.get(medical_attention_id)
    
    return render_template('hospitalization/create.html', 
                         patients=patients,
                         emergency_bags=emergency_bags,
                         prefill_patient=prefill_patient,
                         prefill_medical_attention=prefill_medical_attention)

@hospitalization_bp.route('/<int:hospitalization_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(hospitalization_id):
    """Editar hospitalización"""
    hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
    
    if request.method == 'POST':
        try:
            # Actualizar datos
            hospitalization.admission_date = datetime.strptime(request.form.get('admission_date'), '%Y-%m-%d') if request.form.get('admission_date') else None
            hospitalization.discharge_date = datetime.strptime(request.form.get('discharge_date'), '%Y-%m-%d') if request.form.get('discharge_date') else None
            hospitalization.address = request.form.get('address')
            hospitalization.observations = request.form.get('observations')
            new_status = request.form.get('status')
            old_status = hospitalization.status
            hospitalization.status = new_status
            
            # Si se cambia a status discharged, liberar la maleta
            if new_status == 'discharged' and old_status != 'discharged' and hospitalization.medical_kit_id:
                emergency_bag = EmergencyBag.query.get(hospitalization.medical_kit_id)
                if emergency_bag:
                    emergency_bag.is_occupied = False
                    emergency_bag.current_location = None
            
            db.session.commit()
            flash('Hospitalización actualizada exitosamente', 'success')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar hospitalización: {str(e)}', 'error')
    
    return render_template('hospitalization/edit.html', hospitalization=hospitalization)

@hospitalization_bp.route('/<int:hospitalization_id>/delete', methods=['POST'])
@login_required
def delete(hospitalization_id):
    """Eliminar hospitalización"""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        db.session.delete(hospitalization)
        db.session.commit()
        flash('Hospitalización eliminada exitosamente', 'success')
        return redirect(url_for('hospitalization.index'))
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar hospitalización: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


@hospitalization_bp.route('/api/<int:hospitalization_id>/complete', methods=['POST'])
@login_required
def api_complete_hospitalization(hospitalization_id):
    """Completar una hospitalización liberando recursos asociados."""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)

        current_status = (hospitalization.status or '').lower()
        if current_status in ['discharged', 'completed', 'cancelled']:
            return jsonify({
                'success': False,
                'message': 'La hospitalización ya fue completada previamente.'
            }), 400

        now_dt = get_current_local_time()
        hospitalization.status = 'discharged'
        if not hospitalization.discharge_date:
            hospitalization.discharge_date = now_dt.date()

        released_resources = []

        # Liberar caja de hospitalización (ubicación) si existe
        if hospitalization.assigned_location_id:
            location = Location.query.get(hospitalization.assigned_location_id)
            if location:
                location.assigned_to = None
                location.current_status = 'disponible'
                released_resources.append(f'caja {location.name}')
            hospitalization.assigned_location_id = None

        # Liberar maleta médica asignada
        if hospitalization.medical_kit_id:
            emergency_bag = EmergencyBag.query.get(hospitalization.medical_kit_id)
            if emergency_bag:
                emergency_bag.is_occupied = False
                emergency_bag.current_location = None
                released_resources.append(f'maleta {emergency_bag.name}')

        # Cerrar turnos y marcar personal como inactivo
        staff_members = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id
        ).all()
        for staff_member in staff_members:
            staff_member.is_active = False
            if not staff_member.shift_end:
                staff_member.shift_end = now_dt
            staff_member.shift_status = 'completed'
            staff_member.last_shift_update = now_dt

        # Cerrar turnos de enfermería en NursingShift
        nursing_shifts = NursingShift.query.filter_by(
            hospitalization_id=hospitalization_id
        ).all()
        for nursing_shift in nursing_shifts:
            if not nursing_shift.shift_end:
                nursing_shift.shift_end = now_dt
            nursing_shift.status = 'completed'

        db.session.commit()

        resource_msg = ''
        if released_resources:
            resource_msg = f" Recursos liberados: {', '.join(released_resources)}."

        return jsonify({
            'success': True,
            'message': f'Hospitalización completada correctamente.{resource_msg}',
            'status': hospitalization.status,
            'discharge_date': hospitalization.discharge_date.isoformat() if hospitalization.discharge_date else None
        })
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f"Error al completar hospitalización {hospitalization_id}: {exc}")
        return jsonify({
            'success': False,
            'message': f'Error al completar la hospitalización: {str(exc)}'
        }), 500


@hospitalization_bp.route('/api/<int:hospitalization_id>/annul', methods=['POST'])
@login_required
def api_annul_hospitalization(hospitalization_id):
    """
    Anular una hospitalización en estado activo: no elimina registros.
    Marca la hospitalización como cancelada y la atención médica vinculada como anulada (si aplica).
    """
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        current_status = (hospitalization.status or '').lower()
        if current_status != 'active':
            return jsonify({
                'success': False,
                'message': 'Solo se puede anular una hospitalización mientras está activa.',
            }), 400

        hospitalization.status = 'cancelled'

        attention_status_out = None
        if hospitalization.medical_attention_id:
            attention = MedicalAttention.query.get(hospitalization.medical_attention_id)
            if attention:
                att_st = (attention.status or '').lower()
                # No sobrescribir estados ya cerrados o facturados
                terminal = ('anulado', 'cancelada', 'facturada', 'completada', 'verificado', 'por_facturar')
                if att_st not in terminal:
                    attention.status = 'anulado'
                attention_status_out = attention.status

        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Hospitalización anulada. Todos los registros se conservan; solo se actualizaron los estados.',
            'hospitalization_status': hospitalization.status,
            'medical_attention_status': attention_status_out,
        })
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f"Error al anular hospitalización {hospitalization_id}: {exc}")
        return jsonify({
            'success': False,
            'message': f'Error al anular la hospitalización: {str(exc)}',
        }), 500


@hospitalization_bp.route('/api/<int:hospitalization_id>/reactivate', methods=['POST'])
@login_required
def api_reactivate_hospitalization(hospitalization_id):
    """
    Reactivar una hospitalización anulada (cancelled): vuelve a estado activo.
    Si la atención médica vinculada estaba anulada o cancelada, pasa a en_proceso.
    """
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        current_status = (hospitalization.status or '').lower()
        if current_status != 'cancelled':
            return jsonify({
                'success': False,
                'message': 'Solo se puede reactivar una hospitalización anulada.',
            }), 400

        hospitalization.status = 'active'

        attention_status_out = None
        if hospitalization.medical_attention_id:
            attention = MedicalAttention.query.get(hospitalization.medical_attention_id)
            if attention:
                att_st = (attention.status or '').lower()
                if att_st in ('anulado', 'cancelada'):
                    attention.status = 'en_proceso'
                attention_status_out = attention.status

        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Hospitalización reactivada. Estado: activa.',
            'hospitalization_status': hospitalization.status,
            'medical_attention_status': attention_status_out,
        })
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f"Error al reactivar hospitalización {hospitalization_id}: {exc}")
        return jsonify({
            'success': False,
            'message': f'Error al reactivar la hospitalización: {str(exc)}',
        }), 500


# ===== GESTIÓN DE PERSONAL =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-staff', methods=['POST'])
@login_required
def add_staff(hospitalization_id):
    """Agregar personal a una hospitalización"""
    try:
        employee_id = request.form.get('employee_id')
        shift_type = request.form.get('shift_type')
        
        # Verificar que el empleado existe
        employee = Employee.query.get_or_404(employee_id)
        
        # Crear nuevo registro de personal
        staff = HospitalizationStaff(
            hospitalization_id=hospitalization_id,
            employee_id=employee_id,
            shift_type=shift_type,
            created_by=current_user.id
        )
        
        db.session.add(staff)
        db.session.commit()
        
        flash(f'Personal {employee.first_name} {employee.last_name} agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar personal: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/<int:hospitalization_id>/remove-staff/<int:staff_id>', methods=['POST'])
@login_required
def remove_staff(hospitalization_id, staff_id):
    """Remover personal de una hospitalización"""
    try:
        staff = HospitalizationStaff.query.get_or_404(staff_id)
        db.session.delete(staff)
        db.session.commit()
        
        flash('Personal removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover personal: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

# ===== GESTIÓN DE SERVICIOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-service', methods=['POST'])
@login_required
def add_service(hospitalization_id):
    """Agregar servicio a una hospitalización"""
    try:
        service_name = request.form.get('service_name')
        description = request.form.get('description')
        quantity = int(request.form.get('quantity', 1))
        unit_price = float(request.form.get('unit_price', 0))
        
        # Crear nuevo servicio
        service = HospitalizationService(
            hospitalization_id=hospitalization_id,
            service_name=service_name,
            description=description,
            quantity=quantity,
            unit_price=unit_price,
            total_price=quantity * unit_price,
            created_by=current_user.id
        )
        
        db.session.add(service)
        db.session.commit()
        
        flash('Servicio agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar servicio: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/api/admin/delete-service/<int:service_id>', methods=['DELETE'])
@login_required
def api_admin_delete_service(service_id):
    """API para eliminar un servicio"""
    try:
        # Buscar el servicio
        service = HospitalizationService.query.get_or_404(service_id)
        
        # Eliminar el servicio
        db.session.delete(service)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Servicio eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al eliminar servicio: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al eliminar servicio: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/admin/service-observation/<int:service_id>', methods=['PUT'])
@login_required
def api_admin_update_service_observation(service_id):
    """API para actualizar observaciones de un servicio de hospitalización."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403

        data = request.get_json() or {}
        observations = (data.get('observations') or '').strip()

        service = HospitalizationService.query.get_or_404(service_id)
        service.observations = observations or None
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Observación actualizada exitosamente',
            'observations': service.observations or ''
        })

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al actualizar observación del servicio: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar observación: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/<int:hospitalization_id>/available-medical-kits', methods=['GET'])
@login_required
def api_available_medical_kits(hospitalization_id):
    """Listar maletas activas disponibles para asignar a una hospitalización."""
    try:
        if not current_user.has_active_role_in([1, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403

        Hospitalization.query.get_or_404(hospitalization_id)

        occupied_hospitalization_bag_ids = db.session.query(Hospitalization.medical_kit_id).filter(
            Hospitalization.medical_kit_id.isnot(None),
            Hospitalization.status.in_(['active', 'ACTIVE'])
        )
        occupied_attention_bag_ids = db.session.query(MedicalAttention.emergency_bag_id).filter(
            MedicalAttention.emergency_bag_id.isnot(None),
            MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
        )

        occupied_ids = {row[0] for row in occupied_hospitalization_bag_ids if row[0]}
        occupied_ids.update(row[0] for row in occupied_attention_bag_ids if row[0])

        query = EmergencyBag.query.filter(
            EmergencyBag.is_active == True,
            EmergencyBag.is_occupied == False
        )
        if occupied_ids:
            query = query.filter(~EmergencyBag.id.in_(occupied_ids))

        bags = query.order_by(EmergencyBag.name.asc()).all()

        return jsonify({
            'success': True,
            'bags': [{
                'id': bag.id,
                'bag_code': bag.bag_code,
                'name': bag.name,
                'bag_type': bag.bag_type,
                'responsible_person': bag.responsible_person
            } for bag in bags]
        })

    except Exception as e:
        current_app.logger.error(f'Error al listar maletas disponibles: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al listar maletas disponibles: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/<int:hospitalization_id>/assign-medical-kit', methods=['POST'])
@login_required
def api_assign_medical_kit(hospitalization_id):
    """Asignar una maleta disponible a una hospitalización sin maleta."""
    try:
        if not current_user.has_active_role_in([1, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403

        data = request.get_json() or {}
        bag_id = data.get('bag_id')
        if not bag_id:
            return jsonify({'success': False, 'message': 'Debe seleccionar una maleta'}), 400

        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        if hospitalization.medical_kit_id:
            return jsonify({
                'success': False,
                'message': 'La hospitalización ya tiene una maleta asignada'
            }), 400

        bag = EmergencyBag.query.get_or_404(int(bag_id))
        if not bag.is_active:
            return jsonify({'success': False, 'message': 'La maleta seleccionada no está activa'}), 400

        active_hospitalization = Hospitalization.query.filter(
            Hospitalization.id != hospitalization.id,
            Hospitalization.medical_kit_id == bag.id,
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).first()
        active_attention = MedicalAttention.query.filter(
            MedicalAttention.emergency_bag_id == bag.id,
            MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
        ).first()
        if bag.is_occupied or active_hospitalization or active_attention:
            return jsonify({
                'success': False,
                'message': 'La maleta seleccionada ya está ocupada o asignada'
            }), 400

        hospitalization.medical_kit_id = bag.id
        bag.is_occupied = True
        bag.current_location = f"Hospitalización {hospitalization.hospitalization_code}"
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Maleta "{bag.name}" asignada exitosamente',
            'bag': {
                'id': bag.id,
                'bag_code': bag.bag_code,
                'name': bag.name
            }
        })

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al asignar maleta a hospitalización: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al asignar maleta: {str(e)}'
        }), 500


def _variable_hours_price(service, total_minutes, category_id=None):
    """Obtener primera hora y hora adicional del servicio (ServicePrice por categoría o del Service) y calcular total."""
    from math import ceil
    from models.service import ServicePrice
    first_hour_price = None
    additional_hour_price = None
    if category_id:
        sp = ServicePrice.query.filter_by(
            service_id=service.id,
            service_category_id=category_id,
            is_active=True
        ).first()
        if sp:
            first_hour_price = float(sp.first_hour_price) if sp.first_hour_price is not None else None
            additional_hour_price = float(sp.additional_hour_price) if sp.additional_hour_price is not None else None
    if first_hour_price is None and service.first_hour_price is not None:
        first_hour_price = float(service.first_hour_price)
    if additional_hour_price is None and service.additional_hour_price is not None:
        additional_hour_price = float(service.additional_hour_price)
    if first_hour_price is None:
        first_hour_price = 0.0
    if additional_hour_price is None:
        additional_hour_price = 0.0
    if total_minutes <= 60:
        return first_hour_price
    additional_hours = ceil((total_minutes - 60) / 60.0)
    return first_hour_price + (additional_hours * additional_hour_price)


@hospitalization_bp.route('/<int:hospitalization_id>/create-service-from-shift', methods=['POST'])
@login_required
def create_service_from_shift(hospitalization_id):
    """
    Generar un nuevo servicio para la hospitalización a partir de un turno finalizado.
    El cliente debe enviar service_id (servicio con multiplier_type = variable_hours elegido en el selector).
    Hora inicio/fin del servicio = hora inicio/fin del turno. Precio: primera hora + horas adicionales.
    """
    from models.service import Service, ServicePrice
    from models.service_category import ServiceCategory
    from utils.realtime_updates import json_response_no_cache

    try:
        try:
            data = request.get_json(silent=True) or request.form or {}
        except Exception:
            data = request.form or {}
        staff_id = data.get('staff_id') or data.get('hospitalization_staff_id')
        service_id = data.get('service_id')
        if staff_id is not None:
            staff_id = int(staff_id)
        if service_id is not None:
            service_id = int(service_id)

        if staff_id is None:
            return json_response_no_cache({'success': False, 'message': 'Falta staff_id (id del turno).'}, 400)
        if service_id is None:
            return json_response_no_cache({'success': False, 'message': 'Debe elegir un servicio (variable_hours) en el selector.'}, 400)

        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff = HospitalizationStaff.query.filter_by(
            id=staff_id,
            hospitalization_id=hospitalization_id
        ).first()
        if not staff:
            return json_response_no_cache({'success': False, 'message': 'Turno no encontrado en esta hospitalización.'}, 404)

        if not staff.shift_end or not staff.shift_start:
            return json_response_no_cache({'success': False, 'message': 'El turno debe estar finalizado (con hora de inicio y fin).'}, 400)
        if (staff.shift_status or '').lower() == 'active':
            return json_response_no_cache({'success': False, 'message': 'El turno debe estar finalizado para generar el servicio.'}, 400)

        existing = HospitalizationService.query.filter_by(
            hospitalization_id=hospitalization_id,
            hospitalization_staff_id=staff_id
        ).first()
        if existing:
            return json_response_no_cache({'success': False, 'message': 'Ya existe un servicio generado para este turno.'}, 400)

        service = Service.query.filter_by(id=service_id, is_active=True).first()
        if not service:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado o inactivo.'}, 404)
        multiplier = (service.multiplier_type or '').strip().upper()
        if multiplier != 'VARIABLE_HOURS':
            return json_response_no_cache({
                'success': False,
                'message': 'El servicio debe ser de tipo hora variable (multiplier_type = variable_hours).'
            }, 400)

        delta = staff.shift_end - staff.shift_start
        total_minutes = max(0, int(delta.total_seconds() / 60))
        nationals = ServiceCategory.query.filter(ServiceCategory.name.ilike('NACIONALES')).first()
        category_id = nationals.id if nationals else None
        calculated_price = _variable_hours_price(service, total_minutes, category_id)
        if calculated_price <= 0:
            return json_response_no_cache({
                'success': False,
                'message': f'El servicio "{service.name_es}" no tiene precios de primera hora/hora adicional configurados (servicio o categoría NACIONALES).'
            }, 400)

        # Usuario del servicio = persona del turno (enfermera/médico que hizo el turno)
        new_svc = HospitalizationService(
            hospitalization_id=hospitalization_id,
            service_id=service.id,
            hospitalization_staff_id=staff_id,
            quantity=1,
            unit_price=Decimal(str(calculated_price)),
            total_price=Decimal(str(calculated_price)),
            hora_inicio=staff.shift_start,
            hora_fin=staff.shift_end,
            status='F',
            observations=f'Servicio generado desde turno (duración {total_minutes} min).',
            created_by=staff.employee_id
        )
        db.session.add(new_svc)
        db.session.commit()
        db.session.refresh(new_svc)

        return json_response_no_cache({
            'success': True,
            'message': f'Servicio "{service.name_es}" creado correctamente (duración {total_minutes} min, total ${calculated_price:.2f}).',
            'service_id': new_svc.id,
            'total_price': float(new_svc.total_price)
        })
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(e)
        from utils.realtime_updates import json_response_no_cache
        from sqlalchemy.exc import OperationalError, ProgrammingError
        msg = str(e)
        if 'hospitalization_staff_id' in msg or (isinstance(e, (OperationalError, ProgrammingError)) and 'column' in msg.lower()):
            msg = 'Falta ejecutar la migración: add_hospitalization_staff_id_services.sql (añadir columna hospitalization_staff_id a hospitalization_services).'
        return json_response_no_cache({'success': False, 'message': msg}, 500)


# ===== GESTIÓN DE MEDICAMENTOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-medication', methods=['POST'])
@login_required
def add_medication(hospitalization_id):
    """Agregar medicamento a una hospitalización"""
    try:
        inventory_item_id = request.form.get('inventory_item_id')
        quantity = int(request.form.get('quantity', 1))
        lot_number = request.form.get('lot_number', '')
        observations = request.form.get('observations', '')
        
        # Verificar que el item existe
        inventory_item = InventoryItem.query.get_or_404(inventory_item_id)
        
        # Verificar stock disponible
        if inventory_item.current_stock < quantity:
            flash(f'Stock insuficiente. Disponible: {inventory_item.current_stock}', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
        # Crear nuevo registro de medicamento
        medication = MedicationSupply(
            hospitalization_id=hospitalization_id,
            inventory_item_id=inventory_item_id,
            quantity=quantity,
            lot_number=lot_number,
            observations=observations,
            created_by=current_user.id
        )
        
        # Actualizar stock
        inventory_item.current_stock -= quantity
        
        db.session.add(medication)
        db.session.commit()
        
        flash('Medicamento agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar medicamento: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/<int:hospitalization_id>/remove-medication/<int:medication_id>', methods=['POST'])
@login_required
def remove_medication(hospitalization_id, medication_id):
    """Remover medicamento de una hospitalización"""
    try:
        medication = MedicationSupply.query.get_or_404(medication_id)
        
        # Restaurar stock
        inventory_item = medication.inventory_item
        inventory_item.current_stock += medication.quantity
        
        db.session.delete(medication)
        db.session.commit()
        
        flash('Medicamento removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover medicamento: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

# ===== GESTIÓN DE EQUIPOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-equipment', methods=['POST'])
@login_required
def add_equipment(hospitalization_id):
    """Agregar equipo a una hospitalización"""
    try:
        inventory_item_id = request.form.get('inventory_item_id')
        quantity = int(request.form.get('quantity', 1))
        observations = request.form.get('observations', '')
        
        # Verificar que el item existe
        inventory_item = InventoryItem.query.get_or_404(inventory_item_id)
        
        # Verificar stock disponible
        if inventory_item.current_stock < quantity:
            flash(f'Stock insuficiente. Disponible: {inventory_item.current_stock}', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
        # Crear nuevo registro de equipo
        equipment = HospitalizationInventory(
            hospitalization_id=hospitalization_id,
            inventory_item_id=inventory_item_id,
            quantity=quantity,
            observations=observations,
            created_by=current_user.id
        )
        
        # Actualizar stock
        inventory_item.current_stock -= quantity
        
        db.session.add(equipment)
        db.session.commit()
        
        flash('Equipo agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar equipo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/<int:hospitalization_id>/remove-equipment/<int:equipment_id>', methods=['POST'])
@login_required
def remove_equipment(hospitalization_id, equipment_id):
    """Remover equipo de una hospitalización"""
    try:
        equipment = HospitalizationInventory.query.get_or_404(equipment_id)
        
        # Restaurar stock
        inventory_item = equipment.inventory_item
        inventory_item.current_stock += equipment.quantity
        
        db.session.delete(equipment)
        db.session.commit()
        
        flash('Equipo removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover equipo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

# ===== GESTIÓN DE LABORATORIO =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-laboratory', methods=['POST'])
@login_required
def add_laboratory(hospitalization_id):
    """Agregar examen de laboratorio a una hospitalización"""
    try:
        exam_name = request.form.get('exam_name')
        description = request.form.get('description')
        quantity = int(request.form.get('quantity', 1))
        unit_price = float(request.form.get('unit_price', 0))
        
        # Crear nuevo examen
        laboratory = HospitalizationLaboratory(
            hospitalization_id=hospitalization_id,
            exam_name=exam_name,
            description=description,
            quantity=quantity,
            unit_price=unit_price,
            total_price=quantity * unit_price,
            created_by=current_user.id
        )
        
        db.session.add(laboratory)
        db.session.commit()
        
        flash('Examen de laboratorio agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar examen de laboratorio: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/<int:hospitalization_id>/remove-laboratory/<int:laboratory_id>', methods=['POST'])
@login_required
def remove_laboratory(hospitalization_id, laboratory_id):
    """Remover examen de laboratorio de una hospitalización"""
    try:
        laboratory = HospitalizationLaboratory.query.get_or_404(laboratory_id)
        db.session.delete(laboratory)
        db.session.commit()
        
        flash('Examen de laboratorio removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover examen de laboratorio: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

# ===== GESTIÓN DE TRANSPORTE =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-transport', methods=['POST'])
@login_required
def add_transport(hospitalization_id):
    """Agregar servicio de transporte a una hospitalización"""
    try:
        transport_type = request.form.get('transport_type')
        destination = request.form.get('destination')
        distance = float(request.form.get('distance', 0))
        cost_per_km = float(request.form.get('cost_per_km', 0))
        
        # Crear nuevo transporte
        transport = HospitalizationTransport(
            hospitalization_id=hospitalization_id,
            transport_type=transport_type,
            destination=destination,
            distance=distance,
            cost_per_km=cost_per_km,
            total_cost=distance * cost_per_km,
            created_by=current_user.id
        )
        
        db.session.add(transport)
        db.session.commit()
        
        flash('Servicio de transporte agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar servicio de transporte: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

@hospitalization_bp.route('/<int:hospitalization_id>/remove-transport/<int:transport_id>', methods=['POST'])
@login_required
def remove_transport(hospitalization_id, transport_id):
    """Remover servicio de transporte de una hospitalización"""
    try:
        transport = HospitalizationTransport.query.get_or_404(transport_id)
        db.session.delete(transport)
        db.session.commit()
        
        flash('Servicio de transporte removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover servicio de transporte: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

# ===== API ENDPOINTS =====

@hospitalization_bp.route('/api/search-equipment')
@login_required
def api_search_equipment():
    """API para buscar equipos médicos disponibles en la maleta de emergencia"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        query = request.args.get('q', '').strip()
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        # Obtener la hospitalización y su maleta asignada
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        if not hospitalization.medical_kit_id:
            return jsonify({'success': False, 'message': 'No hay maleta de emergencia asignada'}), 400
        
        # Buscar equipos en la maleta asignada
        from models.inventory import EmergencyBagItem
        from models.catalog_admin import CatalogAdmin
        
        # Obtener categoría de equipos
        equipment_category = CatalogAdmin.query.filter_by(
            catalog_type='category',
            code='EQU',
            is_active=True
        ).first()
        
        if not equipment_category:
            return jsonify({'success': False, 'message': 'Categoría de equipos no encontrada'}), 400
        
        # Construir consulta
        equipment_query = db.session.query(InventoryItem).join(
            EmergencyBagItem, InventoryItem.id == EmergencyBagItem.inventory_item_id
        ).filter(
            EmergencyBagItem.emergency_bag_id == hospitalization.medical_kit_id,
            InventoryItem.category_id == equipment_category.id,
            InventoryItem.is_active == True,
            InventoryItem.current_stock > 0
        )
        
        # Aplicar filtro de búsqueda
        if query:
            equipment_query = equipment_query.filter(
                or_(
                    InventoryItem.name.ilike(f'%{query}%'),
                    InventoryItem.description.ilike(f'%{query}%'),
                    InventoryItem.item_code.ilike(f'%{query}%')
                )
            )
        
        # Obtener resultados
        equipment_items = equipment_query.limit(20).all()
        
        # Formatear resultados
        results = []
        for item in equipment_items:
            # Obtener cantidad disponible en la maleta (suma de todos los registros del item)
            bag_items_for_product = EmergencyBagItem.query.filter_by(
                emergency_bag_id=hospitalization.medical_kit_id,
                inventory_item_id=item.id
            ).all()
            available_quantity = sum(bi.quantity for bi in bag_items_for_product if bi.quantity > 0)
            
            results.append({
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'description': item.description,
                'current_stock': item.current_stock,
                'available_quantity': available_quantity,
                'unit_measure': item.unit_measure,
                'sale_price': float(item.sale_price) if item.sale_price else 0.0
            })
        
        return jsonify({
            'success': True,
            'items': results
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al buscar equipos: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/add-equipment-service', methods=['POST'])
@login_required
def add_equipment_service():
    """API para agregar equipo médico con tiempo de uso"""
    try:
        hospitalization_id = request.json.get('hospitalization_id')
        inventory_item_id = request.json.get('inventory_item_id')
        usage_start = request.json.get('usage_start')
        usage_end = request.json.get('usage_end')
        is_currently_in_use = request.json.get('is_currently_in_use', False)
        observations = request.json.get('observations', '')
        
        if not all([hospitalization_id, inventory_item_id, usage_start]):
            return jsonify({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Verificar que el item existe
        inventory_item = InventoryItem.query.get_or_404(inventory_item_id)
        
        # Convertir fechas
        usage_start_dt = datetime.fromisoformat(usage_start.replace('Z', '+00:00'))
        usage_end_dt = None
        
        if usage_end and not is_currently_in_use:
            usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00'))
        
        # Calcular horas de uso
        actual_usage_hours = 0.0
        if usage_end_dt:
            actual_usage_hours = (usage_end_dt - usage_start_dt).total_seconds() / 3600
        
        # Determinar estado
        status = 'in_use' if is_currently_in_use else 'completed'
        
        # Crear registro de equipo médico
        medical_equipment = HospitalizationMedicalEquipment(
            hospitalization_id=hospitalization_id,
            inventory_item_id=inventory_item_id,
            status=status,
            usage_start=usage_start_dt,
            usage_end=usage_end_dt,
            actual_usage_hours=actual_usage_hours,
            hourly_cost=inventory_item.sale_price or 0.0,
            total_cost=actual_usage_hours * (inventory_item.sale_price or 0.0),
            observations=observations,
            created_by=current_user.id
        )
        
        db.session.add(medical_equipment)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Equipo médico agregado exitosamente',
            'equipment_id': medical_equipment.id
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al agregar equipo médico: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/get-medical-equipment')
@login_required
def get_medical_equipment():
    """API para obtener equipos médicos de una hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        # Obtener equipos médicos
        medical_equipment = HospitalizationMedicalEquipment.query.filter_by(
            hospitalization_id=hospitalization_id
        ).order_by(HospitalizationMedicalEquipment.created_at.desc()).all()
        
        # Formatear datos
        equipment_data = []
        for equipment in medical_equipment:
            equipment_data.append({
                'id': equipment.id,
                'inventory_item_id': equipment.inventory_item_id,
                'item_name': equipment.inventory_item.name,
                'item_code': equipment.inventory_item.item_code,
                'status': equipment.status,
                'usage_start': equipment.usage_start.isoformat() if equipment.usage_start else None,
                'usage_end': equipment.usage_end.isoformat() if equipment.usage_end else None,
                'actual_usage_hours': float(equipment.actual_usage_hours) if equipment.actual_usage_hours else 0.0,
                'hourly_cost': float(equipment.hourly_cost) if equipment.hourly_cost else 0.0,
                'total_cost': float(equipment.total_cost) if equipment.total_cost else 0.0,
                'observations': equipment.observations,
                'created_at': equipment.created_at.isoformat() if equipment.created_at else None,
                'created_by': equipment.created_by,
                'creator_name': f"{equipment.creator.first_name} {equipment.creator.last_name}" if equipment.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener equipos médicos: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/shifts', methods=['GET'])
@login_required
def get_shifts():
    """Obtener turnos de enfermería de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta base
        query = HospitalizationStaff.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            query = query.filter_by(employee_id=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationStaff.assigned_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationStaff.assigned_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener turnos de enfermería desde hospitalization_staff
        shifts = query.options(
            db.joinedload(HospitalizationStaff.employee)
        ).order_by(HospitalizationStaff.assigned_at.desc()).all()
        
        shifts_list = []
        for shift in shifts:
            has_generated_service = HospitalizationService.query.filter_by(
                hospitalization_id=shift.hospitalization_id,
                hospitalization_staff_id=shift.id
            ).first() is not None
            shifts_list.append({
                'id': shift.id,
                'nurse_id': shift.employee_id,
                'nurse_name': f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A',
                'staff_name': f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A',
                'staff_role': shift.employee.get_role_name().upper() if shift.employee else 'PERSONAL ASIGNADO',
                'shift_start': shift.shift_start.isoformat() if shift.shift_start else None,
                'shift_end': shift.shift_end.isoformat() if shift.shift_end else None,
                'status': shift.shift_status,
                'observations': shift.shift_observations,
                'created_at': shift.assigned_at.isoformat() if shift.assigned_at else None,
                'has_generated_service': has_generated_service,
                'is_anulado': bool(shift.is_anulado) if hasattr(shift, 'is_anulado') else False
            })
        
        return jsonify({
            'success': True,
            'shifts': shifts_list
        })
        
    except Exception as e:
        current_app.logger.error(f"Error al obtener turnos: {str(e)}")
        return jsonify({'success': False, 'message': f'Error al obtener turnos: {str(e)}'}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/api/shifts')
@login_required
def get_shifts_for_hospitalization(hospitalization_id):
    """Obtener turnos de enfermería de la hospitalización específica"""
    try:
        current_app.logger.info(f"Obteniendo turnos para hospitalización {hospitalization_id}")
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta base
        query = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        # Aplicar filtros
        if staff_id:
            query = query.filter_by(employee_id=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationStaff.assigned_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationStaff.assigned_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener turnos de enfermería desde hospitalization_staff
        shifts = query.options(
            db.joinedload(HospitalizationStaff.employee)
        ).order_by(HospitalizationStaff.assigned_at.desc()).all()
        
        current_app.logger.info(f"Encontrados {len(shifts)} turnos")
        
        shifts_list = []
        
        # Procesar todos los turnos (incluyendo activos) sin duplicar
        for shift in shifts:
            has_generated_service = HospitalizationService.query.filter_by(
                hospitalization_id=hospitalization_id,
                hospitalization_staff_id=shift.id
            ).first() is not None
            shifts_list.append({
                'id': shift.id,
                'nurse_id': shift.employee_id,
                'nurse_name': f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A',
                'staff_name': f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A',
                'staff_role': shift.employee.get_role_name().upper() if shift.employee else 'PERSONAL ASIGNADO',
                'type': 'active_journey' if shift.shift_status == 'active' else 'nurse' if shift.role == 'nurse' else 'staff',
                'shift_start': shift.shift_start.isoformat() if shift.shift_start else None,
                'shift_end': shift.shift_end.isoformat() if shift.shift_end else None,
                'status': shift.shift_status,
                'observations': shift.shift_observations,
                'created_at': shift.assigned_at.isoformat() if shift.assigned_at else None,
                'has_generated_service': has_generated_service,
                'is_anulado': bool(shift.is_anulado) if hasattr(shift, 'is_anulado') else False
            })
        
        current_app.logger.info(f"Retornando {len(shifts_list)} turnos")
        return jsonify({
            'success': True,
            'shifts': shifts_list
        })
        
    except Exception as e:
        current_app.logger.error(f"Error al obtener turnos: {str(e)}")
        return jsonify({'success': False, 'message': f'Error al obtener turnos: {str(e)}'}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/api/logbook')
@login_required
def get_logbook(hospitalization_id):
    """Obtener bitácora de la hospitalización"""
    try:
        filter_param = request.args.get('filter', 'all')
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Por ahora devolver datos vacíos hasta implementar la lógica completa
        entries = []
        
        return jsonify({
            'success': True,
            'entries': entries
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener bitácora: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/api/inventory-summary')
@login_required
def get_inventory_summary(hospitalization_id):
    """Obtener resumen de inventario de la hospitalización"""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Por ahora devolver datos vacíos hasta implementar la lógica completa
        summary = {
            'medications': [],
            'equipment': [],
            'formulas': []
        }
        
        return jsonify({
            'success': True,
            'summary': summary
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener resumen de inventario: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/check-journey-status')
@login_required
def check_journey_status():
    """Verificar estado del viaje de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        user_id = request.args.get('user_id')  # Obtener user_id si se proporciona
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Usar user_id si se proporciona, sino usar current_user.id
        employee_id_to_check = int(user_id) if user_id else current_user.id
        
        # Buscar jornada activa del usuario
        active_shift = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            employee_id=employee_id_to_check,
            shift_status='active'
        ).first()
        
        # Buscar todas las jornadas activas en la hospitalización
        all_active_shifts = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            shift_status='active'
        ).all()
        
        has_active_journey = active_shift is not None
        
        journey_data = None
        if active_shift:
            journey_data = {
                'id': active_shift.id,
                'start_time': active_shift.shift_start.isoformat(),
                'status': active_shift.shift_status,
                'employee_name': f"{active_shift.employee.first_name} {active_shift.employee.last_name}" if active_shift.employee else None,
                'role': active_shift.role,
                'observations': active_shift.shift_observations
            }
        
        return jsonify({
            'success': True,
            'has_active_journey': has_active_journey,
            'journey': journey_data,
            'hospitalization_status': hospitalization.status,
            'total_active_shifts': len(all_active_shifts),
            'can_start_journey': not has_active_journey and hospitalization.status not in ['discharged', 'transferred']
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al verificar estado: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/hospitalization-info/<int:hospitalization_id>')
@login_required
def get_hospitalization_info(hospitalization_id):
    """Obtener información básica de la hospitalización"""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        return jsonify({
            'success': True,
            'hospitalization': {
                'id': hospitalization.id,
                'hospitalization_code': hospitalization.hospitalization_code,
                'status': hospitalization.status,
                'admission_date': hospitalization.admission_date.isoformat() if hospitalization.admission_date else None,
                'patient_name': f"{hospitalization.patient.first_name} {hospitalization.patient.last_name}" if hospitalization.patient else None
            }
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener información: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/end-medical-equipment-usage', methods=['POST'])
@login_required
def end_medical_equipment_usage():
    """API para finalizar el uso de un equipo médico"""
    try:
        equipment_id = request.json.get('equipment_id')
        usage_end = request.json.get('usage_end')
        
        if not all([equipment_id, usage_end]):
            return jsonify({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Buscar el equipo
        equipment = HospitalizationMedicalEquipment.query.get_or_404(equipment_id)
        
        # Verificar que esté en uso
        if equipment.status != 'in_use':
            return jsonify({
                'success': False,
                'message': 'El equipo no está en uso'
            }), 400
        
        # Convertir fecha de fin
        usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00'))
        
        # Actualizar equipo
        equipment.status = 'completed'
        equipment.usage_end = usage_end_dt
        equipment.actual_usage_hours = (usage_end_dt - equipment.usage_start).total_seconds() / 3600
        equipment.total_cost = equipment.actual_usage_hours * equipment.hourly_cost
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Uso del equipo finalizado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al finalizar uso del equipo: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/remove-medical-equipment', methods=['DELETE'])
@login_required
def remove_medical_equipment():
    """API para eliminar equipo médico"""
    try:
        equipment_id = request.json.get('equipment_id')
        
        if not equipment_id:
            return jsonify({
                'success': False,
                'message': 'ID de equipo requerido'
            }), 400
        
        # Buscar el equipo
        equipment = HospitalizationMedicalEquipment.query.get_or_404(equipment_id)
        
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que no esté en uso
        if equipment.status == 'in_use':
            return jsonify({
                'success': False,
                'message': 'No se puede eliminar un equipo que está en uso'
            }), 400
        
        # Eliminar el equipo
        db.session.delete(equipment)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Equipo médico eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al eliminar equipo médico: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-medications')
@login_required
def get_medications(hospitalization_id):
    """Obtener medicamentos de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta para medicamentos de la maleta (hospitalization_inventory)
        medication_query = HospitalizationInventory.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros a medicamentos de la maleta
        if staff_id:
            medication_query = medication_query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                medication_query = medication_query.filter(HospitalizationInventory.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                medication_query = medication_query.filter(HospitalizationInventory.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener medicamentos de la maleta con relaciones cargadas
        medication_supplies = medication_query.options(
            db.joinedload(HospitalizationInventory.inventory_item),
            db.joinedload(HospitalizationInventory.creator),
            db.joinedload(HospitalizationInventory.approver)
        ).order_by(HospitalizationInventory.created_at.desc()).all()
        
        # Construir consulta para medicamentos externos
        # Manejar caso donde las columnas de descuento no existen en BD
        external_medications = []
        try:
            external_medication_query = HospitalizationExternalMedication.query.filter_by(hospitalization_id=hospitalization_id)
            
            # Aplicar filtros a medicamentos externos
            if staff_id:
                external_medication_query = external_medication_query.filter_by(created_by=staff_id)
            
            if date_from:
                try:
                    date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                    external_medication_query = external_medication_query.filter(HospitalizationExternalMedication.created_at >= date_from_obj)
                except ValueError:
                    pass
            
            if date_to:
                try:
                    date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                    date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                    external_medication_query = external_medication_query.filter(HospitalizationExternalMedication.created_at <= date_to_obj)
                except ValueError:
                    pass
            
            # Obtener medicamentos externos con relaciones cargadas
            external_medications = external_medication_query.options(
                db.joinedload(HospitalizationExternalMedication.creator)
            ).order_by(HospitalizationExternalMedication.created_at.desc()).all()
        except Exception as ext_query_error:
            # Si falla el query (probablemente porque las columnas no existen), continuar sin medicamentos externos
            current_app.logger.warning(f'Error al cargar medicamentos externos (puede ser que las columnas de descuento no existan): {str(ext_query_error)}')
            external_medications = []
        
        # Formatear datos de medicamentos de la maleta
        medication_data = []
        for medication in medication_supplies:
            unit_price = float(medication.unit_price) if medication.unit_price else 0.0
            # Usar total_price directamente si existe (puede ser 0 si hay 100% descuento)
            # Solo usar fallback si total_price es None
            if medication.total_price is not None:
                total_price = float(medication.total_price)
            else:
                total_price = unit_price * float(medication.quantity or 0)
            medication_data.append({
                'id': medication.id,
                'type': 'inventory',
                'source': 'inventory',
                'medication_name': medication.inventory_item.name if medication.inventory_item else 'N/A',
                'item_code': medication.inventory_item.item_code if medication.inventory_item else 'N/A',
                'description': medication.inventory_item.description if medication.inventory_item else 'N/A',
                'quantity': float(medication.quantity or 0),
                'unit_measure': medication.inventory_item.unit_measure if medication.inventory_item else 'N/A',
                'lot_number': medication.batch_number,
                'unit_price': unit_price,
                'total_price': total_price,
                'discount_percentage': float(getattr(medication, 'discount_percentage', None) or 0),
                'discount_amount': float(getattr(medication, 'discount_amount', None) or 0),
                'status': 'completed',
                'observations': medication.notes,
                'created_at': medication.created_at.isoformat() if medication.created_at else None,
                'created_by': medication.created_by,
                'creator_name': f"{medication.creator.first_name} {medication.creator.last_name}" if medication.creator else 'N/A',
                'creator_role': medication.creator.get_role_name().upper() if medication.creator else 'PERSONAL ASIGNADO',
                'is_approved': medication.is_approved,
                'approved_by': medication.approved_by,
                'approved_at': medication.approved_at.isoformat() if medication.approved_at else None,
                'approver_name': f"{medication.approver.first_name} {medication.approver.last_name}" if medication.approver else None
            })
        
        # Formatear datos de medicamentos externos
        for medication in external_medications:
            try:
                unit_price = float(medication.unit_price) if medication.unit_price else 0.0
                quantity = float(medication.quantity or 0)
                # Usar total_price directamente si existe (puede ser 0 si hay 100% descuento)
                # Solo usar fallback si total_price es None
                if medication.total_price is not None:
                    total_price = float(medication.total_price)
                else:
                    total_price = unit_price * quantity
                
                # Manejar campos de descuento de forma segura (pueden no existir en BD)
                discount_percentage = 0.0
                discount_amount = 0.0
                try:
                    discount_percentage = float(getattr(medication, 'discount_percentage', None) or 0)
                except (AttributeError, ValueError, TypeError):
                    discount_percentage = 0.0
                
                try:
                    discount_amount = float(getattr(medication, 'discount_amount', None) or 0)
                except (AttributeError, ValueError, TypeError):
                    discount_amount = 0.0
                
                medication_data.append({
                    'id': medication.id,
                    'type': 'external',
                    'source': 'external',
                    'medication_name': medication.medication_name,
                    'item_code': 'EXT',
                    'description': medication.description,
                    'dosage': medication.dosage,
                    'quantity': quantity,
                    'unit_measure': getattr(medication, 'unit_measure', 'unidad'),
                    'lot_number': None,
                    'unit_price': unit_price,
                    'total_price': total_price,
                    'discount_percentage': discount_percentage,
                    'discount_amount': discount_amount,
                    'status': medication.status,
                    'observations': medication.administration_notes,
                    'created_at': medication.created_at.isoformat() if medication.created_at else None,
                    'created_by': medication.created_by,
                    'creator_name': f"{medication.creator.first_name} {medication.creator.last_name}" if medication.creator else 'N/A',
                    'creator_role': medication.creator.get_role_name().upper() if medication.creator else 'PERSONAL ASIGNADO'
                })
            except Exception as med_error:
                # Log el error pero continuar con los otros medicamentos
                current_app.logger.error(f'Error procesando medicamento externo {medication.id}: {str(med_error)}')
                continue
        
        # Ordenar por fecha de creación
        medication_data.sort(key=lambda x: x['created_at'], reverse=True)
        
        return jsonify({
            'success': True,
            'medications': medication_data
        })
        
    except Exception as e:
        import traceback
        current_app.logger.exception(f'Error al obtener medicamentos para hospitalización {hospitalization_id}: {str(e)}')
        current_app.logger.error(f'Traceback: {traceback.format_exc()}')
        return jsonify({
            'success': False,
            'message': f'Error al obtener medicamentos: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-staff-involved')
@login_required
def get_staff_involved(hospitalization_id):
    """Obtener lista de funcionarios involucrados en una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener IDs únicos de creadores de diferentes registros
        creator_ids = set()
        
        # Creadores de medicamentos de la maleta
        medication_creators = db.session.query(MedicationSupply.created_by).filter(
            MedicationSupply.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in medication_creators])
        
        # Creadores de medicamentos externos
        external_medication_creators = db.session.query(HospitalizationExternalMedication.created_by).filter(
            HospitalizationExternalMedication.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in external_medication_creators])
        
        # Creadores de equipos médicos
        medical_equipment_creators = db.session.query(HospitalizationMedicalEquipment.created_by).filter(
            HospitalizationMedicalEquipment.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in medical_equipment_creators])
        
        # Creadores de equipos externos
        external_equipment_creators = db.session.query(HospitalizationExternalEquipment.created_by).filter(
            HospitalizationExternalEquipment.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in external_equipment_creators])
        
        # Creadores de servicios
        service_creators = db.session.query(HospitalizationService.created_by).filter(
            HospitalizationService.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in service_creators])
        
        # Creadores de laboratorios
        laboratory_creators = db.session.query(HospitalizationLaboratory.created_by).filter(
            HospitalizationLaboratory.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in laboratory_creators])
        
        # Creadores de transportes
        transport_creators = db.session.query(HospitalizationTransport.created_by).filter(
            HospitalizationTransport.hospitalization_id == hospitalization_id
        ).distinct().all()
        creator_ids.update([creator[0] for creator in transport_creators])
        
        # Obtener información de empleados
        staff_data = []
        for creator_id in creator_ids:
            employee = Employee.query.get(creator_id)
            if employee:
                staff_data.append({
                    'id': employee.id,
                    'first_name': employee.first_name,
                    'last_name': employee.last_name,
                    'email': employee.email,
                    'full_name': f"{employee.first_name} {employee.last_name}"
                })
        
        # Ordenar por nombre
        staff_data.sort(key=lambda x: x['full_name'])
        
        return jsonify({
            'success': True,
            'staff': staff_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener funcionarios: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/services')
@login_required
def get_services(hospitalization_id):
    """Obtener servicios de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta base
        query = HospitalizationService.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationService.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationService.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener servicios con relaciones cargadas
        services = query.options(
            db.joinedload(HospitalizationService.creator),
            db.joinedload(HospitalizationService.service)
        ).order_by(HospitalizationService.created_at.desc()).all()
        
        # Formatear datos
        service_data = []
        for service in services:
            service_data.append({
                'id': service.id,
                'service_name': service.service.name_es if service.service else 'N/A',
                'description': service.service.description_es if service.service else 'N/A',
                'quantity': service.quantity,
                'unit_price': float(service.unit_price) if service.unit_price else 0.0,
                'total_price': float(service.total_price) if service.total_price else 0.0,
                'discount_percentage': float(getattr(service, 'discount_percentage', None) or 0),
                'discount_amount': float(getattr(service, 'discount_amount', None) or 0),
                'created_at': service.created_at.isoformat() if service.created_at else None,
                'created_by': service.created_by,
                'creator_name': f"{service.creator.first_name} {service.creator.last_name}" if service.creator else 'N/A',
                'creator_role': service.creator.get_role_name().upper() if service.creator else 'PERSONAL ASIGNADO',
                'observations': service.observations or ''
            })
        
        return jsonify({
            'success': True,
            'services': service_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener servicios: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/transports')
@login_required
def get_transports(hospitalization_id):
    """Obtener servicios de transporte de una hospitalización con filtros"""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        from models.hospitalization import HospitalizationTransport
        
        # Construir consulta base
        transports_query = HospitalizationTransport.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            transports_query = transports_query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                transports_query = transports_query.filter(HospitalizationTransport.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                transports_query = transports_query.filter(HospitalizationTransport.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener transportes con relaciones cargadas
        transports = transports_query.options(
            db.joinedload(HospitalizationTransport.creator)
        ).order_by(HospitalizationTransport.created_at.desc()).all()
        
        # Formatear datos
        transport_data = []
        for transport in transports:
            transport_data.append({
                'id': transport.id,
                'transport_reason': transport.transport_reason,
                'origin': transport.transport_origin,
                'destination': transport.transport_destination,
                'distance_km': float(transport.distance_km) if transport.distance_km else 0.0,
                'estimated_duration': transport.estimated_duration,
                'unit_price': float(transport.unit_price) if transport.unit_price else 0.0,
                'total_price': float(transport.total_price) if transport.total_price else 0.0,
                'status': transport.status,
                'created_at': transport.created_at.isoformat() if transport.created_at else None,
                'created_by': transport.created_by,
                'creator_name': f"{transport.creator.first_name} {transport.creator.last_name}" if transport.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'transports': transport_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener transportes: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-equipment')
@login_required
def get_equipment(hospitalization_id):
    """Obtener equipos de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({
                'success': False,
                'message': 'Hospitalización no encontrada'
            }), 404
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta para equipos externos
        # Manejar caso donde la tabla no existe en la BD
        external_equipment = []
        try:
            external_query = HospitalizationExternalEquipment.query.filter_by(hospitalization_id=hospitalization_id)
            
            # Aplicar filtros a equipos externos
            if staff_id:
                external_query = external_query.filter_by(created_by=staff_id)
            
            if date_from:
                try:
                    date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                    external_query = external_query.filter(HospitalizationExternalEquipment.created_at >= date_from_obj)
                except ValueError:
                    pass
            
            if date_to:
                try:
                    date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                    date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                    external_query = external_query.filter(HospitalizationExternalEquipment.created_at <= date_to_obj)
                except ValueError:
                    pass
            
            # Obtener equipos externos con relaciones cargadas
            external_equipment = external_query.options(
                db.joinedload(HospitalizationExternalEquipment.creator)
            ).order_by(HospitalizationExternalEquipment.created_at.desc()).all()
        except (ProgrammingError, Exception) as e:
            # Si la tabla no existe, continuar con lista vacía
            error_str = str(e)
            if 'doesn\'t exist' in error_str or '1146' in error_str or 'Table' in error_str and 'exist' in error_str:
                current_app.logger.debug(f"Tabla hospitalization_external_equipment no existe, devolviendo lista vacía")
                external_equipment = []
            else:
                # Para otros errores, loguear y continuar
                current_app.logger.warning(f"Error obteniendo equipos externos: {error_str}")
                external_equipment = []
        
        # Construir consulta para equipos médicos
        # Manejar caso donde la tabla no existe en la BD
        medical_equipment = []
        try:
            medical_query = HospitalizationMedicalEquipment.query.filter_by(hospitalization_id=hospitalization_id)
            
            # Aplicar filtros a equipos médicos
            if staff_id:
                medical_query = medical_query.filter_by(created_by=staff_id)
            
            if date_from:
                try:
                    date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                    medical_query = medical_query.filter(HospitalizationMedicalEquipment.created_at >= date_from_obj)
                except ValueError:
                    pass
            
            if date_to:
                try:
                    date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                    date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                    medical_query = medical_query.filter(HospitalizationMedicalEquipment.created_at <= date_to_obj)
                except ValueError:
                    pass
            
            # Obtener equipos médicos con relaciones cargadas
            medical_equipment = medical_query.options(
                db.joinedload(HospitalizationMedicalEquipment.creator),
                db.joinedload(HospitalizationMedicalEquipment.inventory_item)
            ).order_by(HospitalizationMedicalEquipment.created_at.desc()).all()
        except (ProgrammingError, Exception) as e:
            # Si la tabla no existe, continuar con lista vacía
            error_str = str(e)
            if 'doesn\'t exist' in error_str or '1146' in error_str or 'Table' in error_str and 'exist' in error_str:
                current_app.logger.debug(f"Tabla hospitalization_medical_equipment no existe, devolviendo lista vacía")
                medical_equipment = []
            else:
                # Para otros errores, loguear y continuar
                current_app.logger.warning(f"Error obteniendo equipos médicos: {error_str}")
                medical_equipment = []
        
        # Función helper para obtener nombre del rol de forma segura
        def get_creator_role_name(employee):
            if not employee:
                return 'PERSONAL ASIGNADO'
            try:
                if hasattr(employee, 'get_role_name'):
                    role_name = employee.get_role_name()
                    return role_name.upper() if role_name else 'PERSONAL ASIGNADO'
                elif hasattr(employee, 'role') and employee.role:
                    return employee.role.name.upper() if hasattr(employee.role, 'name') else 'PERSONAL ASIGNADO'
            except Exception as e:
                current_app.logger.debug(f"Error obteniendo rol de empleado: {str(e)}")
            return 'PERSONAL ASIGNADO'
        
        # Función helper para obtener nombre del creador de forma segura
        def get_creator_name(employee):
            if not employee:
                return 'N/A'
            try:
                first_name = getattr(employee, 'first_name', '') or ''
                last_name = getattr(employee, 'last_name', '') or ''
                full_name = f"{first_name} {last_name}".strip()
                return full_name if full_name else 'N/A'
            except Exception as e:
                current_app.logger.debug(f"Error obteniendo nombre de empleado: {str(e)}")
                return 'N/A'
        
        # Formatear datos de equipos externos
        equipment_data = []
        for item in external_equipment:
            try:
                equipment_data.append({
                    'id': item.id,
                    'type': 'external',
                    'equipment_name': getattr(item, 'equipment_name', 'N/A') or 'N/A',
                    'item_name': getattr(item, 'equipment_name', 'N/A') or 'N/A',
                    'status': getattr(item, 'status', 'N/A') or 'N/A',
                    'usage_start': item.usage_start.isoformat() if item.usage_start else None,
                    'usage_end': item.usage_end.isoformat() if item.usage_end else None,
                    'actual_usage_hours': float(item.actual_usage_hours) if item.actual_usage_hours is not None else 0.0,
                    'hourly_cost': float(item.hourly_cost) if item.hourly_cost else 0.0,
                    'total_cost': float(item.total_cost) if item.total_cost else 0.0,
                    'created_at': item.created_at.isoformat() if item.created_at else None,
                    'created_by': item.created_by,
                    'creator_name': get_creator_name(item.creator),
                    'creator_role': get_creator_role_name(item.creator)
                })
            except Exception as e:
                current_app.logger.error(f"Error formateando equipo externo {item.id}: {str(e)}")
                continue
        
        # Formatear datos de equipos médicos
        for item in medical_equipment:
            try:
                equipment_data.append({
                    'id': item.id,
                    'type': 'medical',
                    'equipment_name': item.inventory_item.name if item.inventory_item else 'N/A',
                    'item_name': item.inventory_item.name if item.inventory_item else 'N/A',
                    'status': getattr(item, 'status', 'N/A') or 'N/A',
                    'usage_start': item.usage_start.isoformat() if item.usage_start else None,
                    'usage_end': item.usage_end.isoformat() if item.usage_end else None,
                    'actual_usage_hours': float(item.actual_usage_hours) if item.actual_usage_hours is not None else 0.0,
                    'hourly_cost': float(item.hourly_cost) if item.hourly_cost else 0.0,
                    'total_cost': float(item.total_cost) if item.total_cost else 0.0,
                    'created_at': item.created_at.isoformat() if item.created_at else None,
                    'created_by': item.created_by,
                    'creator_name': get_creator_name(item.creator),
                    'creator_role': get_creator_role_name(item.creator)
                })
            except Exception as e:
                current_app.logger.error(f"Error formateando equipo médico {item.id}: {str(e)}")
                continue
        
        # Ordenar por fecha de creación (manejar None)
        equipment_data.sort(key=lambda x: x['created_at'] or '', reverse=True)
        
        return jsonify({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        current_app.logger.error(f"Error en get_equipment para hospitalización {hospitalization_id}: {str(e)}")
        import traceback
        current_app.logger.error(traceback.format_exc())
        return jsonify({
            'success': False,
            'message': f'Error al obtener equipo: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-laboratories')
@login_required
def get_laboratories(hospitalization_id):
    """Obtener exámenes de laboratorio de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta base
        query = HospitalizationLaboratory.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationLaboratory.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationLaboratory.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener exámenes de laboratorio con relaciones cargadas
        laboratories = query.options(
            db.joinedload(HospitalizationLaboratory.creator),
            db.joinedload(HospitalizationLaboratory.laboratory_exam)
        ).order_by(HospitalizationLaboratory.created_at.desc()).all()
        
        # Formatear datos
        laboratory_data = []
        for laboratory in laboratories:
            laboratory_data.append({
                'id': laboratory.id,
                'exam_name': laboratory.laboratory_exam.name_es if laboratory.laboratory_exam else 'N/A',
                'description': laboratory.laboratory_exam.description_es if laboratory.laboratory_exam else 'N/A',
                'quantity': laboratory.quantity,
                'unit_price': float(laboratory.unit_price) if laboratory.unit_price else 0.0,
                'total_price': float(laboratory.total_price) if laboratory.total_price else 0.0,
                'created_at': laboratory.created_at.isoformat() if laboratory.created_at else None,
                'created_by': laboratory.created_by,
                'creator_name': f"{laboratory.creator.first_name} {laboratory.creator.last_name}" if laboratory.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'laboratories': laboratory_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener exámenes de laboratorio: {str(e)}'
        }), 500


# ===== GESTIÓN DE LABORATORIO PARA DOCTORES/ENFERMEROS =====

@hospitalization_bp.route('/api/search-laboratory')
@login_required
def api_search_laboratory():
    """API para buscar exámenes de laboratorio"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query:
            return jsonify({
                'success': True,
                'items': []
            })
        
        from models.laboratory import LaboratoryExam
        
        # Buscar exámenes
        exams = LaboratoryExam.query.filter(
            or_(
                LaboratoryExam.name_es.ilike(f'%{query}%'),
                LaboratoryExam.name_en.ilike(f'%{query}%'),
                LaboratoryExam.exam_code.ilike(f'%{query}%'),
                LaboratoryExam.description_es.ilike(f'%{query}%'),
                LaboratoryExam.description_en.ilike(f'%{query}%')
            )
        ).limit(20).all()
        
        # Formatear resultados
        results = []
        for exam in exams:
            results.append({
                'id': exam.id,
                'name_es': exam.name_es,
                'name_en': exam.name_en,
                'code': exam.exam_code,
                'description_es': exam.description_es,
                'description_en': exam.description_en,
                'base_price': float(exam.base_price) if exam.base_price else 0.0,
                'urgent_price': float(exam.urgent_price) if exam.urgent_price else 0.0,
                'insurance_price': float(exam.insurance_price) if exam.insurance_price else 0.0,
                'category': exam.category,
                'subcategory': exam.subcategory
            })
        
        return jsonify({
            'success': True,
            'items': results
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al buscar exámenes: {str(e)}'
        }), 500


# ===== RUTAS DEL PANEL DE ADMINISTRADOR =====

@hospitalization_bp.route('/api/admin/shifts')
@login_required
def api_admin_shifts():
    """API para obtener turnos por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Construir query base
        query = db.session.query(HospitalizationStaff).join(
            Hospitalization, HospitalizationStaff.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationStaff.employee_id == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            query = query.filter(HospitalizationStaff.assigned_at >= date_from)
        if date_to:
            query = query.filter(HospitalizationStaff.assigned_at <= date_to + ' 23:59:59')
        
        shifts = query.order_by(HospitalizationStaff.assigned_at.desc()).all()
        
        shifts_data = []
        for shift in shifts:
            shifts_data.append({
                'id': shift.id,
                'staff_name': f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A',
                'staff_role': shift.employee.get_role_name().upper() if shift.employee else 'N/A',
                'shift_start': shift.shift_start.isoformat() if shift.shift_start else None,
                'shift_end': shift.shift_end.isoformat() if shift.shift_end else None,
                'status': shift.shift_status,
                'observations': shift.shift_observations or '',
                'created_at': shift.assigned_at.strftime('%Y-%m-%d %H:%M') if shift.assigned_at else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'shifts': shifts_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener turnos: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/edit-shift/<int:shift_id>', methods=['PUT'])
@login_required
def api_admin_edit_shift(shift_id):
    """API para editar un turno"""
    try:
        # Buscar el turno
        shift = HospitalizationStaff.query.get_or_404(shift_id)
        if getattr(shift, 'is_anulado', False):
            return jsonify({'success': False, 'message': 'No se puede editar un turno anulado'}), 400
        
        # Obtener datos del request
        data = request.get_json()
        shift_start = data.get('shift_start')
        shift_end = data.get('shift_end')
        shift_observations = data.get('shift_observations')
        
        # Validar fecha de inicio
        if not shift_start:
            return jsonify({
                'success': False,
                'message': 'La fecha y hora de inicio es obligatoria'
            }), 400
        
        # Convertir fechas - manejar huso horario correctamente
        # El frontend envía datetime-local en zona horaria de Ecuador
        try:
            from pytz import timezone
            ecuador_tz = timezone('America/Guayaquil')
            
            # Parsear fecha sin timezone (viene del datetime-local)
            shift_start_naive = datetime.strptime(shift_start, '%Y-%m-%dT%H:%M')
            # Asignar zona horaria de Ecuador
            shift.shift_start = ecuador_tz.localize(shift_start_naive)
            
            if shift_end:
                shift_end_naive = datetime.strptime(shift_end, '%Y-%m-%dT%H:%M')
                # Asignar zona horaria de Ecuador
                shift.shift_end = ecuador_tz.localize(shift_end_naive)
            else:
                shift.shift_end = None
        except ValueError:
            return jsonify({
                'success': False,
                'message': 'Formato de fecha inválido'
            }), 400
        
        # Actualizar observaciones
        shift.shift_observations = shift_observations
        
        # Actualizar estado del turno
        if shift.shift_end:
            shift.shift_status = 'completed'
        else:
            shift.shift_status = 'active'
        
        # Actualizar timestamp
        shift.last_shift_update = get_current_local_time()
        
        # Guardar cambios
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Turno actualizado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al editar turno: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al editar turno: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/shifts/<int:shift_id>/anular', methods=['POST'])
@login_required
def api_shift_anular(shift_id):
    """Anular un turno (no eliminar). No se puede anular si tiene servicio generado."""
    try:
        shift = HospitalizationStaff.query.get_or_404(shift_id)
        has_service = HospitalizationService.query.filter_by(
            hospitalization_id=shift.hospitalization_id,
            hospitalization_staff_id=shift.id
        ).first() is not None
        if has_service:
            return jsonify({
                'success': False,
                'message': 'No se puede anular un turno que tiene un servicio generado'
            }), 400
        shift.is_anulado = True
        db.session.commit()
        return jsonify({'success': True, 'message': 'Turno anulado correctamente'})
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al anular turno: {str(e)}')
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/shifts/<int:shift_id>/reactivar', methods=['POST'])
@login_required
def api_shift_reactivar(shift_id):
    """Reactivar un turno anulado."""
    try:
        shift = HospitalizationStaff.query.get_or_404(shift_id)
        shift.is_anulado = False
        db.session.commit()
        return jsonify({'success': True, 'message': 'Turno reactivado correctamente'})
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al reactivar turno: {str(e)}')
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/admin/users')
@login_required
def api_admin_users():
    """API para obtener lista de usuarios para el panel de administrador"""
    try:
        from models.employee import Employee
        
        # Obtener todos los empleados activos
        users = Employee.query.filter_by(is_active=True).all()
        
        users_data = []
        for user in users:
            users_data.append({
                'id': user.id,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'role': user.role.name if user.role else None,
                'email': user.email
            })
        
        return jsonify({
            'success': True,
            'users': users_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener usuarios: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/medications')
@login_required
def api_admin_medications():
    """API para obtener medicamentos por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Construir query base
        query = db.session.query(HospitalizationInventory).join(
            Hospitalization, HospitalizationInventory.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationInventory.created_by == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            query = query.filter(HospitalizationInventory.created_at >= date_from)
        if date_to:
            query = query.filter(HospitalizationInventory.created_at <= date_to + ' 23:59:59')
        
        medications = query.order_by(HospitalizationInventory.created_at.desc()).all()
        
        medications_data = []
        for med in medications:
            medications_data.append({
                'id': med.id,
                'medication_name': med.medication_name,
                'quantity': med.quantity,
                'created_at': med.created_at.strftime('%Y-%m-%d %H:%M') if med.created_at else 'N/A',
                'creator_name': f"{med.creator.first_name} {med.creator.last_name}" if med.creator else 'N/A',
                'notes': med.notes or ''
            })
        
        return jsonify({
            'success': True,
            'medications': medications_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener medicamentos: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/services')
@login_required
def api_admin_services():
    """API para obtener servicios por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Construir query base
        query = db.session.query(HospitalizationService).join(
            Hospitalization, HospitalizationService.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationService.created_by == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            query = query.filter(HospitalizationService.created_at >= date_from)
        if date_to:
            query = query.filter(HospitalizationService.created_at <= date_to + ' 23:59:59')
        
        services = query.order_by(HospitalizationService.created_at.desc()).all()
        
        services_data = []
        for service in services:
            services_data.append({
                'id': service.id,
                'service_name': service.service_name,
                'description': service.description or '',
                'created_at': service.created_at.strftime('%Y-%m-%d %H:%M') if service.created_at else 'N/A',
                'creator_name': f"{service.creator.first_name} {service.creator.last_name}" if service.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener servicios: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/equipment')
@login_required
def api_admin_equipment():
    """API para obtener equipos por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Obtener equipos médicos y externos
        medical_query = db.session.query(HospitalizationMedicalEquipment).join(
            Hospitalization, HospitalizationMedicalEquipment.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationMedicalEquipment.created_by == user_id)
        
        external_query = db.session.query(HospitalizationExternalEquipment).join(
            Hospitalization, HospitalizationExternalEquipment.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationExternalEquipment.created_by == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            medical_query = medical_query.filter(HospitalizationMedicalEquipment.created_at >= date_from)
            external_query = external_query.filter(HospitalizationExternalEquipment.created_at >= date_from)
        if date_to:
            medical_query = medical_query.filter(HospitalizationMedicalEquipment.created_at <= date_to + ' 23:59:59')
            external_query = external_query.filter(HospitalizationExternalEquipment.created_at <= date_to + ' 23:59:59')
        
        medical_equipment = medical_query.options(
            db.joinedload(HospitalizationMedicalEquipment.creator),
            db.joinedload(HospitalizationMedicalEquipment.inventory_item)
        ).order_by(HospitalizationMedicalEquipment.created_at.desc()).all()
        
        external_equipment = external_query.options(
            db.joinedload(HospitalizationExternalEquipment.creator)
        ).order_by(HospitalizationExternalEquipment.created_at.desc()).all()
        
        equipment_data = []
        
        # Procesar equipos médicos
        for eq in medical_equipment:
            equipment_data.append({
                'id': eq.id,
                'type': 'medical',
                'equipment_name': eq.inventory_item.name if eq.inventory_item else 'N/A',
                'item_name': eq.inventory_item.name if eq.inventory_item else 'N/A',
                'status': eq.status,
                'usage_start': eq.usage_start.isoformat() if eq.usage_start else None,
                'usage_end': eq.usage_end.isoformat() if eq.usage_end else None,
                'actual_usage_hours': eq.actual_usage_hours,
                'created_at': eq.created_at.isoformat() if eq.created_at else None,
                'created_by': eq.created_by,
                'creator_name': f"{eq.creator.first_name} {eq.creator.last_name}" if eq.creator else 'N/A',
                'creator_role': eq.creator.get_role_name().upper() if eq.creator else 'PERSONAL ASIGNADO'
            })
        
        # Procesar equipos externos
        for eq in external_equipment:
            equipment_data.append({
                'id': eq.id,
                'type': 'external',
                'equipment_name': eq.equipment_name,
                'item_name': eq.equipment_name,
                'status': eq.status,
                'usage_start': eq.usage_start.isoformat() if eq.usage_start else None,
                'usage_end': eq.usage_end.isoformat() if eq.usage_end else None,
                'actual_usage_hours': eq.actual_usage_hours,
                'created_at': eq.created_at.isoformat() if eq.created_at else None,
                'created_by': eq.created_by,
                'creator_name': f"{eq.creator.first_name} {eq.creator.last_name}" if eq.creator else 'N/A',
                'creator_role': eq.creator.get_role_name().upper() if eq.creator else 'PERSONAL ASIGNADO'
            })
        
        # Ordenar por fecha
        equipment_data.sort(key=lambda x: x['created_at'], reverse=True)
        
        return jsonify({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener equipos: {str(e)}'
        }), 500

@hospitalization_bp.route('/<int:hospitalization_id>/get-laboratory')
@login_required
def get_laboratory(hospitalization_id):
    """Obtener exámenes de laboratorio de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta para exámenes de laboratorio
        laboratory_query = HospitalizationLaboratory.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            laboratory_query = laboratory_query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                laboratory_query = laboratory_query.filter(HospitalizationLaboratory.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                laboratory_query = laboratory_query.filter(HospitalizationLaboratory.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener exámenes con relaciones cargadas
        laboratory_exams = laboratory_query.options(
            db.joinedload(HospitalizationLaboratory.creator),
            db.joinedload(HospitalizationLaboratory.laboratory_exam)
        ).order_by(HospitalizationLaboratory.created_at.desc()).all()
        
        # Formatear datos de exámenes
        laboratory_data = []
        for exam in laboratory_exams:
            # Calcular precio: usar unit_price si existe, sino usar base_price del examen
            if exam.unit_price:
                unit_price = float(exam.unit_price)
            elif exam.laboratory_exam and exam.laboratory_exam.base_price:
                unit_price = float(exam.laboratory_exam.base_price)
            else:
                unit_price = 0.0
            
            # Usar total_price si existe (ya tiene descuento aplicado), sino calcular
            if exam.total_price is not None:
                total_price = float(exam.total_price)
            else:
                quantity = exam.quantity or 1
                total_price = unit_price * quantity
            
            laboratory_data.append({
                'id': exam.id,
                'exam_name': exam.laboratory_exam.name_es if exam.laboratory_exam else 'N/A',
                'price': unit_price,
                'total_price': total_price,
                'unit_price': unit_price,
                'quantity': exam.quantity or 1,
                'discount_percentage': float(getattr(exam, 'discount_percentage', None) or 0),
                'discount_amount': float(getattr(exam, 'discount_amount', None) or 0),
                'observations': getattr(exam, 'observations', None) or '',
                'created_at': exam.created_at.isoformat() if exam.created_at else None,
                'created_by': exam.created_by,
                'creator_name': f"{exam.creator.first_name} {exam.creator.last_name}" if exam.creator else 'N/A',
                'creator_role': exam.creator.get_role_name().upper() if exam.creator else 'PERSONAL ASIGNADO'
            })
        
        return jsonify({
            'success': True,
            'laboratory': laboratory_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener exámenes de laboratorio: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/delete-laboratory/<int:exam_id>', methods=['DELETE'])
@login_required
def api_delete_laboratory(exam_id):
    """Eliminar examen de laboratorio"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        exam = HospitalizationLaboratory.query.get_or_404(exam_id)
        db.session.delete(exam)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio eliminado correctamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al eliminar examen: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-transports')
@login_required
def get_hospitalization_transports(hospitalization_id):
    """Obtener transportes de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        # Construir consulta para transportes
        transports_query = HospitalizationTransport.query.filter_by(hospitalization_id=hospitalization_id)
        
        # Aplicar filtros
        if staff_id:
            transports_query = transports_query.filter_by(created_by=staff_id)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                transports_query = transports_query.filter(HospitalizationTransport.created_at >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                transports_query = transports_query.filter(HospitalizationTransport.created_at <= date_to_obj)
            except ValueError:
                pass
        
        # Obtener transportes con relaciones cargadas
        transports = transports_query.options(
            db.joinedload(HospitalizationTransport.creator)
        ).order_by(HospitalizationTransport.created_at.desc()).all()
        
        # Formatear datos de transportes
        transports_data = []
        for transport in transports:
            transports_data.append({
                'id': transport.id,
                'transport_origin': transport.transport_origin,
                'transport_destination': transport.transport_destination,
                'transport_reason': transport.transport_reason,
                'distance_km': float(transport.distance_km) if transport.distance_km else 0.0,
                'unit_price': float(transport.unit_price) if transport.unit_price else 0.0,
                'total_price': float(transport.total_price) if transport.total_price else 0.0,
                'created_at': transport.created_at.isoformat() if transport.created_at else None,
                'created_by': transport.created_by,
                'creator_name': f"{transport.creator.first_name} {transport.creator.last_name}" if transport.creator else 'N/A',
                'creator_role': transport.creator.get_role_name().upper() if transport.creator else 'PERSONAL ASIGNADO'
            })
        
        return jsonify({
            'success': True,
            'transports': transports_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener transportes: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/update-transport-distance/<int:transport_id>', methods=['POST'])
@login_required
def api_update_transport_distance(transport_id):
    """Actualizar distancia de transporte"""
    try:
        data = request.get_json()
        new_distance = data.get('distance_km')
        
        if new_distance is None:
            return jsonify({
                'success': False,
                'message': 'Distancia requerida'
            }), 400
        
        transport = HospitalizationTransport.query.get_or_404(transport_id)
        transport.distance_km = new_distance
        
        # Recalcular precio total basado en distancia y precio unitario
        if transport.unit_price:
            transport.total_price = float(transport.unit_price) * float(new_distance)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Distancia actualizada correctamente',
            'total_price': float(transport.total_price) if transport.total_price else 0.0
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error actualizando distancia de transporte: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar distancia: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/update-transport-unit-price/<int:transport_id>', methods=['POST'])
@login_required
def api_update_transport_unit_price(transport_id):
    """Actualizar precio unitario de transporte"""
    try:
        data = request.get_json()
        new_price = data.get('unit_price')
        
        if new_price is None:
            return jsonify({
                'success': False,
                'message': 'Precio unitario requerido'
            }), 400
        
        transport = HospitalizationTransport.query.get_or_404(transport_id)
        transport.unit_price = new_price
        
        # Recalcular precio total basado en distancia y precio unitario
        if transport.distance_km:
            transport.total_price = float(new_price) * float(transport.distance_km)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Precio unitario actualizado correctamente',
            'total_price': float(transport.total_price) if transport.total_price else 0.0
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error actualizando precio unitario de transporte: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar precio: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/update-external-equipment-price/<int:equipment_id>', methods=['POST'])
@login_required
def api_update_external_equipment_price(equipment_id):
    """Actualizar precio por hora de equipo externo"""
    try:
        data = request.get_json()
        new_hourly_cost = data.get('hourly_cost')
        
        if new_hourly_cost is None:
            return jsonify({
                'success': False,
                'message': 'Precio por hora requerido'
            }), 400
        
        equipment = HospitalizationExternalEquipment.query.get_or_404(equipment_id)
        equipment.hourly_cost = new_hourly_cost
        
        # Recalcular costo total basado en horas de uso
        if equipment.actual_usage_hours:
            equipment.total_cost = float(new_hourly_cost) * float(equipment.actual_usage_hours)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Precio actualizado correctamente',
            'total_cost': float(equipment.total_cost) if equipment.total_cost else 0.0
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error actualizando precio de equipo externo: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar precio: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/admin/laboratory')
@login_required
def api_admin_laboratory():
    """API para obtener laboratorios por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Construir query base
        query = db.session.query(HospitalizationLaboratory).join(
            Hospitalization, HospitalizationLaboratory.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationLaboratory.created_by == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            query = query.filter(HospitalizationLaboratory.created_at >= date_from)
        if date_to:
            query = query.filter(HospitalizationLaboratory.created_at <= date_to + ' 23:59:59')
        
        laboratory = query.order_by(HospitalizationLaboratory.created_at.desc()).all()
        
        laboratory_data = []
        for lab in laboratory:
            laboratory_data.append({
                'id': lab.id,
                'exam_name': lab.exam_name,
                'price': float(lab.total_price) if lab.total_price else 0.0,
                'created_at': lab.created_at.strftime('%Y-%m-%d %H:%M') if lab.created_at else 'N/A',
                'creator_name': f"{lab.creator.first_name} {lab.creator.last_name}" if lab.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'laboratory': laboratory_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener laboratorios: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/transports')
@login_required
def api_admin_transports():
    """API para obtener transportes por usuario y fecha"""
    try:
        user_id = request.args.get('user_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        
        if not user_id:
            return jsonify({
                'success': False,
                'message': 'ID de usuario requerido'
            }), 400
        
        # Construir query base
        query = db.session.query(HospitalizationTransport).join(
            Hospitalization, HospitalizationTransport.hospitalization_id == Hospitalization.id
        ).filter(HospitalizationTransport.created_by == user_id)
        
        # Aplicar filtros de fecha si se proporcionan
        if date_from:
            query = query.filter(HospitalizationTransport.created_at >= date_from)
        if date_to:
            query = query.filter(HospitalizationTransport.created_at <= date_to + ' 23:59:59')
        
        transports = query.order_by(HospitalizationTransport.created_at.desc()).all()
        
        transports_data = []
        for transport in transports:
            transports_data.append({
                'id': transport.id,
                'transport_origin': transport.transport_origin,
                'transport_destination': transport.transport_destination,
                'transport_reason': transport.transport_reason,
                'created_at': transport.created_at.strftime('%Y-%m-%d %H:%M') if transport.created_at else 'N/A',
                'creator_name': f"{transport.creator.first_name} {transport.creator.last_name}" if transport.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'transports': transports_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener transportes: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/delete-transport/<int:transport_id>', methods=['DELETE'])
@login_required
def api_delete_transport(transport_id):
    """API para eliminar un transporte de una hospitalización"""
    try:
        # Buscar el transporte
        transport = HospitalizationTransport.query.get_or_404(transport_id)
        
        # Eliminar el transporte
        db.session.delete(transport)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Transporte eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al eliminar transporte: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/update-external-medication-price/<int:medication_id>', methods=['POST'])
@login_required
def api_update_external_medication_price(medication_id):
    """Actualizar precio de medicamento externo"""
    try:
        data = request.get_json()
        new_price = data.get('unit_price')
        
        if new_price is None:
            return jsonify({
                'success': False,
                'message': 'Precio unitario requerido'
            }), 400
        
        # Buscar el medicamento externo
        medication = HospitalizationExternalMedication.query.get_or_404(medication_id)
        
        # Actualizar precio unitario
        medication.unit_price = new_price
        medication.total_price = float(new_price) * float(medication.quantity)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Precio actualizado correctamente',
            'medication': {
                'id': medication.id,
                'unit_price': float(medication.unit_price),
                'quantity': float(medication.quantity or 0),
                'total_price': float(medication.total_price or 0)
            }
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error actualizando precio de medicamento externo: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar precio: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/add-transport', methods=['POST'])
@login_required
def api_add_transport():
    """API para agregar transporte a una hospitalización"""
    try:
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        origin = data.get('transport_origin') or data.get('origin')
        destination = data.get('transport_destination') or data.get('destination')
        reason = data.get('transport_reason') or data.get('reason')
        distance_km = data.get('distance_km', 0)
        unit_price = data.get('unit_price', 0)
        
        if not all([hospitalization_id, origin, destination, reason]):
            return jsonify({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Calcular precio total
        total_price = float(distance_km) * float(unit_price) if distance_km and unit_price else 0
        
        # Crear nuevo transporte
        transport = HospitalizationTransport(
            hospitalization_id=hospitalization_id,
            transport_origin=origin,
            transport_destination=destination,
            transport_reason=reason,
            distance_km=float(distance_km) if distance_km else None,
            unit_price=float(unit_price) if unit_price else None,
            total_price=total_price,
            status='pending',
            created_by=current_user.id
        )
        
        db.session.add(transport)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Transporte agregado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al agregar transporte: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/add-laboratory', methods=['POST'])
@login_required
def api_add_laboratory():
    """API para agregar examen de laboratorio a una hospitalización"""
    try:
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        laboratory_exam_id = data.get('laboratory_exam_id')
        observations = data.get('observations', '')
        
        if not all([hospitalization_id, laboratory_exam_id]):
            return jsonify({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener información del examen de laboratorio
        from models.laboratory import LaboratoryExam
        exam = LaboratoryExam.query.get_or_404(laboratory_exam_id)
        
        # Crear nuevo examen de laboratorio
        laboratory = HospitalizationLaboratory(
            hospitalization_id=hospitalization_id,
            laboratory_exam_id=laboratory_exam_id,
            price_type='base',
            unit_price=float(exam.base_price),
            quantity=1,
            total_price=float(exam.base_price),
            created_by=current_user.id,
            observations=(observations or '').strip() or None
        )
        
        db.session.add(laboratory)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio agregado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al agregar examen: {str(e)}'
        }), 500

@hospitalization_bp.route('/add-laboratory-exam', methods=['POST'])
@login_required
def add_laboratory_exam():
    """Agregar examen de laboratorio a una hospitalización"""
    try:
        hospitalization_id = request.json.get('hospitalization_id')
        laboratory_exam_id = request.json.get('laboratory_exam_id')
        exam_name = request.json.get('exam_name')
        price_type = request.json.get('price_type')
        price = request.json.get('price')
        
        if not all([hospitalization_id, laboratory_exam_id, exam_name, price_type, price]):
            return jsonify({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Crear nuevo examen de laboratorio
        laboratory = HospitalizationLaboratory(
            hospitalization_id=hospitalization_id,
            laboratory_exam_id=laboratory_exam_id,
            exam_name=exam_name,
            price_type=price_type,
            price=float(price),
            quantity=1,
            unit_price=float(price),
            total_price=float(price),
            created_by=current_user.id
        )
        
        db.session.add(laboratory)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio agregado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al agregar examen: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/laboratory-exams')
@login_required
def get_laboratory_exams(hospitalization_id):
    """Obtener exámenes de laboratorio de una hospitalización"""
    try:
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener exámenes de laboratorio
        laboratories = HospitalizationLaboratory.query.filter_by(
            hospitalization_id=hospitalization_id
        ).order_by(HospitalizationLaboratory.created_at.desc()).all()
        
        # Formatear datos
        laboratory_data = []
        for laboratory in laboratories:
            laboratory_data.append({
                'id': laboratory.id,
                'name': laboratory.laboratory_exam.name_es if laboratory.laboratory_exam else 'N/A',
                'code': laboratory.laboratory_exam_id,
                'description': laboratory.laboratory_exam.description_es if laboratory.laboratory_exam else 'N/A',
                'price': float(laboratory.unit_price) if laboratory.unit_price else 0.0,
                'quantity': laboratory.quantity,
                'total_price': float(laboratory.total_price) if laboratory.total_price else 0.0,
                'price_type': laboratory.price_type,
                'created_at': laboratory.created_at.isoformat() if laboratory.created_at else None
            })
        
        return jsonify({
            'success': True,
            'exams': laboratory_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener exámenes: {str(e)}'
        }), 500


@hospitalization_bp.route('/remove-laboratory-exam/<int:exam_id>', methods=['DELETE'])
@login_required
def remove_laboratory_exam(exam_id):
    """Eliminar examen de laboratorio de una hospitalización"""
    try:
        from models.hospitalization import HospitalizationLaboratory
        
        # Buscar el examen
        laboratory = HospitalizationLaboratory.query.get_or_404(exam_id)
        
        # Eliminar el examen
        db.session.delete(laboratory)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al eliminar examen: {str(e)}'
        }), 500


# ===== GESTIÓN DE MEDICAMENTOS EXTERNOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-external-medication', methods=['POST'])
@login_required
def add_external_medication(hospitalization_id):
    """Agregar medicamento externo a una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener datos del formulario
        medication_name = request.form.get('medication_name')
        description = request.form.get('description')
        dosage = request.form.get('dosage')
        quantity = int(request.form.get('quantity', 1))
        unit_price = float(request.form.get('unit_price', 0))
        
        # Crear nuevo medicamento externo
        external_medication = HospitalizationExternalMedication(
            hospitalization_id=hospitalization_id,
            medication_name=medication_name,
            description=description,
            dosage=dosage,
            quantity=quantity,
            unit_price=unit_price,
            total_price=quantity * unit_price,
            created_by=current_user.id
        )
        
        db.session.add(external_medication)
        db.session.commit()
        
        flash('Medicamento externo agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar medicamento externo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


@hospitalization_bp.route('/<int:hospitalization_id>/remove-external-medication/<int:medication_id>', methods=['POST'])
@login_required
def remove_external_medication(hospitalization_id, medication_id):
    """Remover medicamento externo de una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Buscar el medicamento externo
        external_medication = HospitalizationExternalMedication.query.get_or_404(medication_id)
        
        # Eliminar el medicamento
        db.session.delete(external_medication)
        db.session.commit()
        
        flash('Medicamento externo removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover medicamento externo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


# ===== GESTIÓN DE EQUIPOS EXTERNOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-external-equipment', methods=['POST'])
@login_required
def add_external_equipment(hospitalization_id):
    """Agregar equipo externo a una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener datos del formulario
        equipment_name = request.form.get('equipment_name')
        description = request.form.get('description')
        usage_hours = float(request.form.get('usage_hours', 0))
        hourly_cost = float(request.form.get('hourly_cost', 0))
        usage_start = request.form.get('usage_start')
        usage_end = request.form.get('usage_end')
        is_currently_in_use = request.form.get('is_currently_in_use') == 'on'
        
        # Convertir fechas
        usage_start_dt = None
        usage_end_dt = None
        
        if usage_start:
            usage_start_dt = datetime.fromisoformat(usage_start.replace('Z', '+00:00'))
        
        if usage_end and not is_currently_in_use:
            usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00'))
        
        # Calcular horas de uso
        actual_usage_hours = 0.0
        if usage_end_dt and usage_start_dt:
            actual_usage_hours = (usage_end_dt - usage_start_dt).total_seconds() / 3600
        elif usage_hours:
            actual_usage_hours = usage_hours
        
        # Determinar estado
        status = 'in_use' if is_currently_in_use else 'completed'
        
        # Crear nuevo equipo externo
        external_equipment = HospitalizationExternalEquipment(
            hospitalization_id=hospitalization_id,
            equipment_name=equipment_name,
            description=description,
            usage_hours=usage_hours,
            hourly_cost=hourly_cost,
            total_cost=actual_usage_hours * hourly_cost,
            status=status,
            usage_start=usage_start_dt,
            usage_end=usage_end_dt,
            actual_usage_hours=actual_usage_hours,
            created_by=current_user.id
        )
        
        db.session.add(external_equipment)
        db.session.commit()
        
        flash('Equipo externo agregado exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al agregar equipo externo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


@hospitalization_bp.route('/<int:hospitalization_id>/remove-external-equipment/<int:equipment_id>', methods=['POST'])
@login_required
def remove_external_equipment(hospitalization_id, equipment_id):
    """Remover equipo externo de una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Buscar el equipo externo
        external_equipment = HospitalizationExternalEquipment.query.get_or_404(equipment_id)
        
        # Eliminar el equipo
        db.session.delete(external_equipment)
        db.session.commit()
        
        flash('Equipo externo removido exitosamente', 'success')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al remover equipo externo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


# ===== GESTIÓN DE DESECHOS =====

@hospitalization_bp.route('/<int:hospitalization_id>/add-waste', methods=['POST'])
@login_required
def add_waste_record(hospitalization_id):
    """Agregar registro de desechos para una hospitalización"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener datos del formulario
        infectious_weight = request.form.get('infectious_weight', type=float) or 0.0
        sharps_weight = request.form.get('sharps_weight', type=float) or 0.0
        glass_weight = request.form.get('glass_weight', type=float) or 0.0
        management_cost = request.form.get('management_cost', type=float) or 0.0
        observations = request.form.get('observations', '')
        
        # Validar que al menos un peso sea mayor a 0
        if infectious_weight <= 0 and sharps_weight <= 0 and glass_weight <= 0:
            return jsonify({
                'success': False,
                'message': 'Debe ingresar al menos un peso mayor a 0'
            }), 400
        
        # Crear nuevo registro de desechos
        # Manejar caso donde la tabla no existe en la BD
        try:
            waste_record = HospitalizationWaste(
                hospitalization_id=hospitalization_id,
                infectious_weight=infectious_weight,
                sharps_weight=sharps_weight,
                glass_weight=glass_weight,
                management_cost=management_cost,
                observations=observations,
                created_by=current_user.id
            )
            
            db.session.add(waste_record)
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': 'Registro de desechos agregado exitosamente',
                'waste_id': waste_record.id
            })
        except ProgrammingError as pe:
            db.session.rollback()
            # Verificar si el error es porque la tabla no existe (código 1146 en MySQL)
            error_code = pe.orig.args[0] if hasattr(pe, 'orig') and hasattr(pe.orig, 'args') else None
            if error_code == 1146:
                current_app.logger.debug(f"Tabla hospitalization_waste no existe, no se puede crear registro")
                return jsonify({
                    'success': False,
                    'message': 'La funcionalidad de gestión de desechos no está disponible. La tabla no existe en la base de datos.'
                }), 503
            else:
                raise  # Re-lanzar si es otro tipo de ProgrammingError
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al agregar registro de desechos: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al agregar registro de desechos: {str(e)}'
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/get-waste')
@login_required
def get_waste_records(hospitalization_id):
    """Obtener registros de desechos de una hospitalización con filtros"""
    try:
        # Verificar permisos (admin, general, doctores, enfermeros y directores)
        # ID 1 = GENERAL, ID 3 = DOCTOR, ID 4 = FINANZ, ID 5 = DIR. MEDICO, ID 6 = DIR. ENFERMERÍA
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({
                'success': False,
                'message': 'Hospitalización no encontrada'
            }), 404
        
        # Obtener parámetros de filtro
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        filter_user_op = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        is_admin_w = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        
        # Construir consulta base
        # Manejar caso donde la tabla no existe en la BD
        waste_records = []
        try:
            query = HospitalizationWaste.query.filter_by(hospitalization_id=hospitalization_id)
            
            # Aplicar filtros
            if staff_id:
                query = query.filter_by(created_by=staff_id)
            if filter_user_op and not is_admin_w:
                query = query.filter(HospitalizationWaste.created_by == current_user.id)

            sf_status, ts, te = resolve_operator_shift_time_status(
                hospitalization_id, current_user.id, is_admin_w, filter_user_op, shift_id, shift_scope_all
            )
            if sf_status == 'forbidden':
                return jsonify({'success': False, 'message': 'Turno no encontrado o no pertenece a su usuario.'}), 403
            query = apply_operator_shift_time_to_query(query, HospitalizationWaste, sf_status, ts, te)
            
            if date_from:
                try:
                    date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                    query = query.filter(HospitalizationWaste.created_at >= date_from_obj)
                except ValueError:
                    pass
            
            if date_to:
                try:
                    date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                    date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                    query = query.filter(HospitalizationWaste.created_at <= date_to_obj)
                except ValueError:
                    pass
            
            # Obtener registros de desechos con relaciones cargadas
            waste_records = query.options(
                db.joinedload(HospitalizationWaste.creator)
            ).order_by(HospitalizationWaste.created_at.desc()).all()
        except (ProgrammingError, Exception) as e:
            # Si la tabla no existe, continuar con lista vacía
            error_str = str(e)
            if 'doesn\'t exist' in error_str or '1146' in error_str or 'Table' in error_str and 'exist' in error_str:
                current_app.logger.debug(f"Tabla hospitalization_waste no existe, devolviendo lista vacía")
                waste_records = []
            else:
                # Para otros errores, loguear y continuar
                current_app.logger.warning(f"Error obteniendo registros de desechos: {error_str}")
                waste_records = []
        
        # Función helper para obtener nombre del rol de forma segura
        def get_creator_role_name(employee):
            if not employee:
                return 'PERSONAL ASIGNADO'
            try:
                if hasattr(employee, 'get_role_name'):
                    role_name = employee.get_role_name()
                    return role_name.upper() if role_name else 'PERSONAL ASIGNADO'
                elif hasattr(employee, 'role') and employee.role:
                    return employee.role.name.upper() if hasattr(employee.role, 'name') else 'PERSONAL ASIGNADO'
            except Exception as e:
                current_app.logger.debug(f"Error obteniendo rol de empleado: {str(e)}")
            return 'PERSONAL ASIGNADO'
        
        # Función helper para obtener nombre del creador de forma segura
        def get_creator_name(employee):
            if not employee:
                return 'N/A'
            try:
                first_name = getattr(employee, 'first_name', '') or ''
                last_name = getattr(employee, 'last_name', '') or ''
                full_name = f"{first_name} {last_name}".strip()
                return full_name if full_name else 'N/A'
            except Exception as e:
                current_app.logger.debug(f"Error obteniendo nombre de empleado: {str(e)}")
                return 'N/A'
        
        # Formatear datos de desechos
        waste_data = []
        for record in waste_records:
            try:
                waste_data.append({
                    'id': record.id,
                    'infectious_weight': float(record.infectious_weight) if record.infectious_weight else 0.0,
                    'sharps_weight': float(record.sharps_weight) if record.sharps_weight else 0.0,
                    'glass_weight': float(record.glass_weight) if record.glass_weight else 0.0,
                    'observations': getattr(record, 'observations', '') or '',
                    'created_at': record.created_at.isoformat() if record.created_at else None,
                    'created_by': record.created_by,
                    'creator_name': get_creator_name(record.creator),
                    'creator_role': get_creator_role_name(record.creator)
                })
            except Exception as e:
                current_app.logger.error(f"Error formateando registro de desechos {record.id}: {str(e)}")
                continue
        
        return jsonify({
            'success': True,
            'waste_records': waste_data
        })
        
    except Exception as e:
        current_app.logger.error(f"Error en get_waste_records para hospitalización {hospitalization_id}: {str(e)}")
        import traceback
        current_app.logger.error(traceback.format_exc())
        return jsonify({
            'success': False,
            'message': f'Error al obtener registros de desechos: {str(e)}'
        }), 500


def _excel_header_style(ws, headers):
    """Aplica estilo a la fila de encabezados del Excel."""
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for col_num in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col_num)].width = 16


@hospitalization_bp.route('/<int:hospitalization_id>/export/shifts')
@login_required
def export_shifts_excel(hospitalization_id):
    """Exportar turnos de la hospitalización a Excel (respeta filtros staff_id, date_from, date_to)."""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        query = HospitalizationStaff.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            query = query.filter_by(employee_id=staff_id)
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationStaff.assigned_at >= date_from_obj)
            except ValueError:
                pass
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationStaff.assigned_at <= date_to_obj)
            except ValueError:
                pass
        shifts = query.options(db.joinedload(HospitalizationStaff.employee)).order_by(HospitalizationStaff.assigned_at.desc()).all()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Turnos"
        headers = ['Usuario', 'Rol', 'Inicio', 'Fin', 'Tiempo (h)', 'Estado', 'Anulado']
        _excel_header_style(ws, headers)
        for row_num, shift in enumerate(shifts, 2):
            start_str = shift.shift_start.strftime('%d/%m/%Y %H:%M') if shift.shift_start else ''
            end_str = shift.shift_end.strftime('%d/%m/%Y %H:%M') if shift.shift_end else 'En curso'
            duration = ''
            if shift.shift_start and shift.shift_end:
                diff = (shift.shift_end - shift.shift_start).total_seconds() / 3600
                duration = f"{diff:.2f}"
            elif shift.shift_start:
                duration = '(en curso)'
            status = 'Activo' if (not shift.shift_end or getattr(shift, 'shift_status', None) == 'active') else 'Finalizado'
            if getattr(shift, 'is_anulado', False):
                status = 'Anulado'
            staff_name = f"{shift.employee.first_name} {shift.employee.last_name}" if shift.employee else 'N/A'
            staff_role = shift.employee.get_role_name().upper() if shift.employee else 'N/A'
            ws.cell(row=row_num, column=1, value=staff_name)
            ws.cell(row=row_num, column=2, value=staff_role)
            ws.cell(row=row_num, column=3, value=start_str)
            ws.cell(row=row_num, column=4, value=end_str)
            ws.cell(row=row_num, column=5, value=duration)
            ws.cell(row=row_num, column=6, value=status)
            ws.cell(row=row_num, column=7, value='Sí' if getattr(shift, 'is_anulado', False) else 'No')
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"turnos_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/services')
@login_required
def export_services_excel(hospitalization_id):
    """Exportar servicios de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        query = HospitalizationService.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(HospitalizationService.created_at >= date_from_obj)
            except ValueError:
                pass
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(HospitalizationService.created_at <= date_to_obj)
            except ValueError:
                pass
        services = query.options(db.joinedload(HospitalizationService.creator), db.joinedload(HospitalizationService.service)).order_by(HospitalizationService.created_at.desc()).all()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Servicios"
        headers = ['Usuario', 'Servicio', 'Precio', 'Fecha', 'Observaciones', 'Descuento %']
        _excel_header_style(ws, headers)
        for row_num, s in enumerate(services, 2):
            creator_name = f"{s.creator.first_name} {s.creator.last_name}" if s.creator else 'N/A'
            service_name = s.service.name_es if s.service else 'N/A'
            price = float(s.unit_price) if s.unit_price else 0.0
            date_str = s.created_at.strftime('%d/%m/%Y %H:%M') if s.created_at else ''
            disc = float(getattr(s, 'discount_percentage', None) or 0)
            ws.cell(row=row_num, column=1, value=creator_name)
            ws.cell(row=row_num, column=2, value=service_name)
            ws.cell(row=row_num, column=3, value=round(price, 2))
            ws.cell(row=row_num, column=4, value=date_str)
            ws.cell(row=row_num, column=5, value=(s.observations or '')[:500])
            ws.cell(row=row_num, column=6, value=round(disc, 2))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"servicios_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/medications')
@login_required
def export_medications_excel(hospitalization_id):
    """Exportar medicamentos de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        medication_query = HospitalizationInventory.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            medication_query = medication_query.filter_by(created_by=staff_id)
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                medication_query = medication_query.filter(HospitalizationInventory.created_at >= date_from_obj)
            except ValueError:
                pass
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                medication_query = medication_query.filter(HospitalizationInventory.created_at <= date_to_obj)
            except ValueError:
                pass
        medication_supplies = medication_query.options(
            db.joinedload(HospitalizationInventory.inventory_item),
            db.joinedload(HospitalizationInventory.creator)
        ).order_by(HospitalizationInventory.created_at.desc()).all()
        external_medication_query = HospitalizationExternalMedication.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            external_medication_query = external_medication_query.filter_by(created_by=staff_id)
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                external_medication_query = external_medication_query.filter(HospitalizationExternalMedication.created_at >= date_from_obj)
            except ValueError:
                pass
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                external_medication_query = external_medication_query.filter(HospitalizationExternalMedication.created_at <= date_to_obj)
            except ValueError:
                pass
        try:
            external_medications = external_medication_query.options(db.joinedload(HospitalizationExternalMedication.creator)).order_by(HospitalizationExternalMedication.created_at.desc()).all()
        except Exception:
            external_medications = []
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Medicamentos"
        headers = ['Usuario', 'Lote', 'Medicamento', 'Origen', 'Fecha', 'Cantidad', 'Precio Unit.', 'Precio Total', 'Descuento %']
        _excel_header_style(ws, headers)
        row_num = 2
        for m in medication_supplies:
            creator_name = f"{m.creator.first_name} {m.creator.last_name}" if m.creator else 'N/A'
            name = m.inventory_item.name if m.inventory_item else 'N/A'
            unit_price = float(m.unit_price) if m.unit_price else 0.0
            total_price = float(m.total_price) if m.total_price is not None else unit_price * float(m.quantity or 0)
            date_str = m.created_at.strftime('%d/%m/%Y %H:%M') if m.created_at else ''
            disc = float(getattr(m, 'discount_percentage', None) or 0)
            ws.cell(row=row_num, column=1, value=creator_name)
            ws.cell(row=row_num, column=2, value=m.batch_number or '')
            ws.cell(row=row_num, column=3, value=name)
            ws.cell(row=row_num, column=4, value='Maleta')
            ws.cell(row=row_num, column=5, value=date_str)
            ws.cell(row=row_num, column=6, value=float(m.quantity or 0))
            ws.cell(row=row_num, column=7, value=round(unit_price, 2))
            ws.cell(row=row_num, column=8, value=round(total_price, 2))
            ws.cell(row=row_num, column=9, value=round(disc, 2))
            row_num += 1
        for m in external_medications:
            try:
                creator_name = f"{m.creator.first_name} {m.creator.last_name}" if m.creator else 'N/A'
                name = getattr(m, 'medication_name', 'N/A') or 'N/A'
                unit_price = float(m.unit_price) if m.unit_price else 0.0
                qty = float(m.quantity or 0)
                total_price = float(m.total_price) if m.total_price is not None else unit_price * qty
                date_str = m.created_at.strftime('%d/%m/%Y %H:%M') if m.created_at else ''
                disc = float(getattr(m, 'discount_percentage', None) or 0)
                ws.cell(row=row_num, column=1, value=creator_name)
                ws.cell(row=row_num, column=2, value='')
                ws.cell(row=row_num, column=3, value=name)
                ws.cell(row=row_num, column=4, value='Externo')
                ws.cell(row=row_num, column=5, value=date_str)
                ws.cell(row=row_num, column=6, value=qty)
                ws.cell(row=row_num, column=7, value=round(unit_price, 2))
                ws.cell(row=row_num, column=8, value=round(total_price, 2))
                ws.cell(row=row_num, column=9, value=round(disc, 2))
                row_num += 1
            except Exception:
                continue
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"medicamentos_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/equipment')
@login_required
def export_equipment_excel(hospitalization_id):
    """Exportar equipos de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        def get_creator_name(emp):
            if not emp:
                return 'N/A'
            return f"{getattr(emp, 'first_name', '')} {getattr(emp, 'last_name', '')}".strip() or 'N/A'
        def get_creator_role(emp):
            if not emp or not hasattr(emp, 'get_role_name'):
                return 'N/A'
            return (emp.get_role_name() or 'N/A').upper()
        equipment_data = []
        try:
            ext_q = HospitalizationExternalEquipment.query.filter_by(hospitalization_id=hospitalization_id)
            if staff_id:
                ext_q = ext_q.filter_by(created_by=staff_id)
            if date_from:
                try:
                    ext_q = ext_q.filter(HospitalizationExternalEquipment.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
                except ValueError:
                    pass
            if date_to:
                try:
                    d = datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
                    ext_q = ext_q.filter(HospitalizationExternalEquipment.created_at <= d)
                except ValueError:
                    pass
            for item in ext_q.options(db.joinedload(HospitalizationExternalEquipment.creator)).order_by(HospitalizationExternalEquipment.created_at.desc()).all():
                equipment_data.append({
                    'creator_name': get_creator_name(item.creator),
                    'creator_role': get_creator_role(item.creator),
                    'equipment_name': getattr(item, 'equipment_name', 'N/A') or 'N/A',
                    'origin': 'Externo',
                    'usage_start': item.usage_start.strftime('%d/%m/%Y %H:%M') if item.usage_start else '',
                    'usage_end': item.usage_end.strftime('%d/%m/%Y %H:%M') if item.usage_end else '',
                    'duration': f"{float(item.actual_usage_hours or 0):.2f}",
                    'unit_price': float(item.hourly_cost or 0),
                    'total_price': float(item.total_cost or 0),
                    'discount': 0
                })
        except Exception:
            pass
        try:
            med_q = HospitalizationMedicalEquipment.query.filter_by(hospitalization_id=hospitalization_id)
            if staff_id:
                med_q = med_q.filter_by(created_by=staff_id)
            if date_from:
                try:
                    med_q = med_q.filter(HospitalizationMedicalEquipment.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
                except ValueError:
                    pass
            if date_to:
                try:
                    d = datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
                    med_q = med_q.filter(HospitalizationMedicalEquipment.created_at <= d)
                except ValueError:
                    pass
            for item in med_q.options(db.joinedload(HospitalizationMedicalEquipment.creator), db.joinedload(HospitalizationMedicalEquipment.inventory_item)).order_by(HospitalizationMedicalEquipment.created_at.desc()).all():
                equipment_data.append({
                    'creator_name': get_creator_name(item.creator),
                    'creator_role': get_creator_role(item.creator),
                    'equipment_name': item.inventory_item.name if item.inventory_item else 'N/A',
                    'origin': 'Maleta',
                    'usage_start': item.usage_start.strftime('%d/%m/%Y %H:%M') if item.usage_start else '',
                    'usage_end': item.usage_end.strftime('%d/%m/%Y %H:%M') if item.usage_end else '',
                    'duration': f"{float(item.actual_usage_hours or 0):.2f}",
                    'unit_price': float(item.hourly_cost or 0),
                    'total_price': float(item.total_cost or 0),
                    'discount': float(getattr(item, 'discount_percentage', None) or 0)
                })
        except Exception:
            pass
        equipment_data.sort(key=lambda x: (x['usage_start'] or ''), reverse=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Equipos"
        headers = ['Usuario', 'Rol', 'Equipo', 'Origen', 'Inicio', 'Fin', 'Tiempo (h)', 'Precio Unit.', 'Precio Total', 'Descuento %']
        _excel_header_style(ws, headers)
        for row_num, r in enumerate(equipment_data, 2):
            ws.cell(row=row_num, column=1, value=r['creator_name'])
            ws.cell(row=row_num, column=2, value=r['creator_role'])
            ws.cell(row=row_num, column=3, value=r['equipment_name'])
            ws.cell(row=row_num, column=4, value=r['origin'])
            ws.cell(row=row_num, column=5, value=r['usage_start'])
            ws.cell(row=row_num, column=6, value=r['usage_end'])
            ws.cell(row=row_num, column=7, value=r['duration'])
            ws.cell(row=row_num, column=8, value=round(r['unit_price'], 2))
            ws.cell(row=row_num, column=9, value=round(r['total_price'], 2))
            ws.cell(row=row_num, column=10, value=round(r['discount'], 2))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"equipos_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/laboratory')
@login_required
def export_laboratory_excel(hospitalization_id):
    """Exportar laboratorio de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        query = HospitalizationLaboratory.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        if date_from:
            try:
                query = query.filter(HospitalizationLaboratory.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
            except ValueError:
                pass
        if date_to:
            try:
                query = query.filter(HospitalizationLaboratory.created_at <= datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59))
            except ValueError:
                pass
        exams = query.options(db.joinedload(HospitalizationLaboratory.creator), db.joinedload(HospitalizationLaboratory.laboratory_exam)).order_by(HospitalizationLaboratory.created_at.desc()).all()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Laboratorio"
        headers = ['Usuario', 'Rol', 'Examen', 'Fecha', 'Precio', 'Descuento %']
        _excel_header_style(ws, headers)
        for row_num, exam in enumerate(exams, 2):
            creator_name = f"{exam.creator.first_name} {exam.creator.last_name}" if exam.creator else 'N/A'
            creator_role = exam.creator.get_role_name().upper() if exam.creator else 'N/A'
            exam_name = exam.laboratory_exam.name_es if exam.laboratory_exam else 'N/A'
            date_str = exam.created_at.strftime('%d/%m/%Y %H:%M') if exam.created_at else ''
            price = float(exam.unit_price or exam.laboratory_exam.base_price or 0) if exam.laboratory_exam else float(exam.unit_price or 0)
            total = float(exam.total_price) if exam.total_price is not None else price * (exam.quantity or 1)
            disc = float(getattr(exam, 'discount_percentage', None) or 0)
            ws.cell(row=row_num, column=1, value=creator_name)
            ws.cell(row=row_num, column=2, value=creator_role)
            ws.cell(row=row_num, column=3, value=exam_name)
            ws.cell(row=row_num, column=4, value=date_str)
            ws.cell(row=row_num, column=5, value=round(total, 2))
            ws.cell(row=row_num, column=6, value=round(disc, 2))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"laboratorio_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/transports')
@login_required
def export_transports_excel(hospitalization_id):
    """Exportar transportes de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        query = HospitalizationTransport.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        if date_from:
            try:
                query = query.filter(HospitalizationTransport.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
            except ValueError:
                pass
        if date_to:
            try:
                query = query.filter(HospitalizationTransport.created_at <= datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59))
            except ValueError:
                pass
        transports = query.options(db.joinedload(HospitalizationTransport.creator)).order_by(HospitalizationTransport.created_at.desc()).all()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Transportes"
        headers = ['Usuario', 'Rol', 'Origen', 'Destino', 'Motivo', 'Distancia (km)', 'Precio Unit.', 'Precio Total', 'Fecha', 'Descuento %']
        _excel_header_style(ws, headers)
        for row_num, t in enumerate(transports, 2):
            creator_name = f"{t.creator.first_name} {t.creator.last_name}" if t.creator else 'N/A'
            creator_role = t.creator.get_role_name().upper() if t.creator else 'N/A'
            date_str = t.created_at.strftime('%d/%m/%Y %H:%M') if t.created_at else ''
            disc = float(getattr(t, 'discount_percentage', None) or 0)
            ws.cell(row=row_num, column=1, value=creator_name)
            ws.cell(row=row_num, column=2, value=creator_role)
            ws.cell(row=row_num, column=3, value=t.transport_origin or '')
            ws.cell(row=row_num, column=4, value=t.transport_destination or '')
            ws.cell(row=row_num, column=5, value=t.transport_reason or '')
            ws.cell(row=row_num, column=6, value=round(float(t.distance_km or 0), 2))
            ws.cell(row=row_num, column=7, value=round(float(t.unit_price or 0), 2))
            ws.cell(row=row_num, column=8, value=round(float(t.total_price or 0), 2))
            ws.cell(row=row_num, column=9, value=date_str)
            ws.cell(row=row_num, column=10, value=round(disc, 2))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"transportes_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/waste')
@login_required
def export_waste_excel(hospitalization_id):
    """Exportar gestión de desechos de la hospitalización a Excel (respeta filtros)."""
    try:
        if not current_user.has_active_role_in([1, 3, 4, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        staff_id = request.args.get('staff_id')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        query = HospitalizationWaste.query.filter_by(hospitalization_id=hospitalization_id)
        if staff_id:
            query = query.filter_by(created_by=staff_id)
        if date_from:
            try:
                query = query.filter(HospitalizationWaste.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
            except ValueError:
                pass
        if date_to:
            try:
                query = query.filter(HospitalizationWaste.created_at <= datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59))
            except ValueError:
                pass
        waste_records = query.options(db.joinedload(HospitalizationWaste.creator)).order_by(HospitalizationWaste.created_at.desc()).all()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Desechos"
        headers = ['Usuario', 'Rol', 'Infecciosos (kg)', 'Cortopunzantes (kg)', 'Frascos Vidrio (kg)', 'Total (kg)', 'Precio Total', 'Fecha', 'Descuento %']
        _excel_header_style(ws, headers)
        for row_num, r in enumerate(waste_records, 2):
            inf = float(r.infectious_weight or 0)
            sharps = float(r.sharps_weight or 0)
            glass = float(r.glass_weight or 0)
            total_kg = inf + sharps + glass
            creator_name = f"{r.creator.first_name} {r.creator.last_name}" if r.creator else 'N/A'
            creator_role = r.creator.get_role_name().upper() if r.creator else 'N/A'
            date_str = r.created_at.strftime('%d/%m/%Y %H:%M') if r.created_at else ''
            total_price = float(getattr(r, 'total_price', None) or 0)
            disc = float(getattr(r, 'discount_percentage', None) or 0)
            ws.cell(row=row_num, column=1, value=creator_name)
            ws.cell(row=row_num, column=2, value=creator_role)
            ws.cell(row=row_num, column=3, value=round(inf, 2))
            ws.cell(row=row_num, column=4, value=round(sharps, 2))
            ws.cell(row=row_num, column=5, value=round(glass, 2))
            ws.cell(row=row_num, column=6, value=round(total_kg, 2))
            ws.cell(row=row_num, column=7, value=round(total_price, 2))
            ws.cell(row=row_num, column=8, value=date_str)
            ws.cell(row=row_num, column=9, value=round(disc, 2))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"desechos_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


def _can_use_hospitalization_staff_filter():
    """Permite usar el filtro de funcionarios si es admin, tiene todos los permisos en hospitalización, o su rol está permitido."""
    if hasattr(current_user, 'has_permission') and current_user.has_permission('admin'):
        return True
    if hasattr(current_user, 'has_permission'):
        # Quien tenga al menos view y update en hospitalización puede usar el filtro (DIR. ENFERMERÍA, DIR. MEDICO, etc.)
        if current_user.has_permission('hospitalization', 'view') and current_user.has_permission('hospitalization', 'update'):
            return True
    allowed_roles = ['COMERCIAL', 'DOCTOR', 'ENFERMERO', 'GENERAL', 'DIR. ENFERMERÍA', 'DIR. ENFERMERIA', 'DIR. MEDICO']
    if hasattr(current_user, 'get_role_name') and current_user.get_role_name() in allowed_roles:
        return True
    return False


@hospitalization_bp.route('/api/staff-list')
@login_required
def api_staff_list():
    """Obtener lista de funcionarios desde hospitalization_staff"""
    try:
        if not _can_use_hospitalization_staff_filter():
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        hospitalization_id = request.args.get('hospitalization_id')
        
        # Obtener funcionarios únicos desde hospitalization_staff
        staff_records = HospitalizationStaff.query.filter_by(hospitalization_id=hospitalization_id).all()
        
        # Crear lista de funcionarios únicos
        staff_data = []
        seen_employees = set()
        
        for record in staff_records:
            if record.employee_id and record.employee_id not in seen_employees:
                seen_employees.add(record.employee_id)
                employee = Employee.query.get(record.employee_id)
                if employee:
                    staff_data.append({
                        'id': employee.id,
                        'name': f"{employee.first_name} {employee.last_name}",
                        'role': employee.get_role_name()
                    })
        
        return jsonify({
            'success': True,
            'staff': staff_data
        })
        
    except Exception as e:
        current_app.logger.error(f'Error al obtener lista de funcionarios: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al obtener funcionarios: {str(e)}'
        }), 500


@hospitalization_bp.route('/api/add-waste', methods=['POST'])
@login_required
def api_add_waste():
    """Agregar registro de desechos"""
    try:
        # Verificar permisos usando nombre del rol (más portable)
        allowed_roles = ['COMERCIAL', 'DOCTOR', 'ENFERMERO', 'GENERAL']
        if current_user.get_role_name() not in allowed_roles:
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        data = request.get_json()
        
        # Obtener ID de hospitalización desde los parámetros
        hospitalization_id = data.get('hospitalization_id')
        if not hospitalization_id:
            return jsonify({
                'success': False,
                'message': 'ID de hospitalización requerido'
            }), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener datos del formulario
        infectious_weight = float(data.get('infectious_weight', 0))
        sharps_weight = float(data.get('sharps_weight', 0))
        glass_weight = float(data.get('glass_weight', 0))
        observations = data.get('observations', '')
        
        # Validar que al menos un peso sea mayor a 0
        if infectious_weight == 0 and sharps_weight == 0 and glass_weight == 0:
            return jsonify({
                'success': False,
                'message': 'Debe ingresar al menos un peso mayor a 0'
            }), 400
        
        # Calcular total de peso
        total_weight = infectious_weight + sharps_weight + glass_weight
        
        # Crear registro de desechos
        # Manejar caso donde la tabla no existe en la BD
        try:
            waste_record = HospitalizationWaste(
                hospitalization_id=hospitalization_id,
                infectious_weight=infectious_weight,
                sharps_weight=sharps_weight,
                glass_weight=glass_weight,
                observations=observations,
                created_by=current_user.id
            )
            
            db.session.add(waste_record)
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': 'Registro de desechos creado correctamente'
            })
        except ProgrammingError as pe:
            db.session.rollback()
            # Verificar si el error es porque la tabla no existe (código 1146 en MySQL)
            error_code = pe.orig.args[0] if hasattr(pe, 'orig') and hasattr(pe.orig, 'args') else None
            if error_code == 1146:
                current_app.logger.debug(f"Tabla hospitalization_waste no existe, no se puede crear registro")
                return jsonify({
                    'success': False,
                    'message': 'La funcionalidad de gestión de desechos no está disponible. La tabla no existe en la base de datos.'
                }), 503
            else:
                raise  # Re-lanzar si es otro tipo de ProgrammingError
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al crear registro de desechos: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al crear registro: {str(e)}'
        }), 500


@hospitalization_bp.route('/remove-waste/<int:waste_id>', methods=['DELETE'])
@login_required
def remove_waste_record(waste_id):
    """Eliminar registro de desechos"""
    try:
        # Verificar permisos usando nombre del rol (más portable)
        allowed_roles = ['COMERCIAL', 'DOCTOR', 'ENFERMERO', 'GENERAL']
        if current_user.get_role_name() not in allowed_roles:
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Buscar el registro de desechos
        # Manejar caso donde la tabla no existe en la BD
        try:
            waste_record = HospitalizationWaste.query.get_or_404(waste_id)
            
            # Eliminar el registro
            db.session.delete(waste_record)
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': 'Registro de desechos eliminado exitosamente'
            })
        except ProgrammingError as pe:
            db.session.rollback()
            # Verificar si el error es porque la tabla no existe (código 1146 en MySQL)
            error_code = pe.orig.args[0] if hasattr(pe, 'orig') and hasattr(pe.orig, 'args') else None
            if error_code == 1146:
                current_app.logger.debug(f"Tabla hospitalization_waste no existe, no se puede eliminar registro")
                return jsonify({
                    'success': False,
                    'message': 'La funcionalidad de gestión de desechos no está disponible. La tabla no existe en la base de datos.'
                }), 503
            else:
                raise  # Re-lanzar si es otro tipo de ProgrammingError
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al eliminar registro de desechos: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al eliminar registro de desechos: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/edit-waste/<int:waste_id>', methods=['PUT'])
@login_required
def api_edit_waste(waste_id):
    """Editar registro de desechos"""
    try:
        # Verificar permisos usando nombre del rol (más portable)
        allowed_roles = ['COMERCIAL', 'DOCTOR', 'ENFERMERO', 'GENERAL']
        if current_user.get_role_name() not in allowed_roles:
            return jsonify({
                'success': False,
                'message': 'No tiene permisos para realizar esta acción'
            }), 403
        
        # Buscar el registro de desechos
        # Manejar caso donde la tabla no existe en la BD
        try:
            waste_record = HospitalizationWaste.query.get_or_404(waste_id)
            
            # Obtener datos del request
            data = request.get_json()
            infectious_weight = float(data.get('infectious_weight', 0))
            sharps_weight = float(data.get('sharps_weight', 0))
            glass_weight = float(data.get('glass_weight', 0))
            observations = data.get('observations', '')
            
            # Validar que al menos un peso sea mayor a 0
            if infectious_weight == 0 and sharps_weight == 0 and glass_weight == 0:
                return jsonify({
                    'success': False,
                    'message': 'Debe ingresar al menos un peso mayor a 0'
                }), 400
            
            # Actualizar el registro
            waste_record.infectious_weight = infectious_weight
            waste_record.sharps_weight = sharps_weight
            waste_record.glass_weight = glass_weight
            waste_record.observations = observations
            
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': 'Registro de desechos actualizado exitosamente'
            })
        except ProgrammingError as pe:
            db.session.rollback()
            # Verificar si el error es porque la tabla no existe (código 1146 en MySQL)
            error_code = pe.orig.args[0] if hasattr(pe, 'orig') and hasattr(pe.orig, 'args') else None
            if error_code == 1146:
                current_app.logger.debug(f"Tabla hospitalization_waste no existe, no se puede editar registro")
                return jsonify({
                    'success': False,
                    'message': 'La funcionalidad de gestión de desechos no está disponible. La tabla no existe en la base de datos.'
                }), 503
            else:
                raise  # Re-lanzar si es otro tipo de ProgrammingError
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al actualizar registro de desechos: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar registro de desechos: {str(e)}'
        }), 500

# Endpoint de prueba para verificar datos
@hospitalization_bp.route('/<int:hospitalization_id>/test-data')
@login_required
def test_data(hospitalization_id):
    """Endpoint de prueba para verificar que los datos existen"""
    try:
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        
        # Obtener datos de prueba
        services = HospitalizationService.query.filter_by(hospitalization_id=hospitalization_id).limit(5).all()
        medications = MedicationSupply.query.filter_by(hospitalization_id=hospitalization_id).limit(5).all()
        equipment = HospitalizationMedicalEquipment.query.filter_by(hospitalization_id=hospitalization_id).limit(5).all()
        laboratories = HospitalizationLaboratory.query.filter_by(hospitalization_id=hospitalization_id).limit(5).all()
        
        return jsonify({
            'success': True,
            'hospitalization_id': hospitalization_id,
            'hospitalization_code': hospitalization.hospitalization_code,
            'patient_name': f"{hospitalization.patient.first_name} {hospitalization.patient.last_name}",
            'data_counts': {
                'services': len(services),
                'medications': len(medications),
                'equipment': len(equipment),
                'laboratories': len(laboratories)
            },
            'message': 'Datos encontrados correctamente'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error: {str(e)}'
        }), 500


# Ruta de prueba para JavaScript
@hospitalization_bp.route('/test-js')
@login_required
def test_js():
    """Página de prueba para verificar errores de JavaScript"""
    return render_template('test_js.html')

# Ruta de prueba simple
@hospitalization_bp.route('/test-simple')
@login_required
def test_simple():
    """Página de prueba simple con JavaScript inline"""
    hospitalization = Hospitalization.query.get_or_404(10)
    patient = hospitalization.patient
    medical_attention = hospitalization.medical_attention
    staff_members = HospitalizationStaff.query.filter_by(hospitalization_id=10).all()
    
    return render_template('hospitalization/test_simple.html', 
                        hospitalization=hospitalization,
                        patient=patient,
                        medical_attention=medical_attention,
                        staff_members=staff_members)




# Endpoints API simples para el frontend
@hospitalization_bp.route('/api/variable-hours-services', methods=['GET'])
@login_required
def api_get_variable_hours_services():
    """Lista de servicios con multiplier_type = variable_hours para el selector 'Generar servicio desde turno'."""
    from models.service import Service
    from utils.realtime_updates import json_response_no_cache
    try:
        services = Service.query.filter(
            Service.is_active == True,
            db.func.lower(Service.multiplier_type) == 'variable_hours'
        ).order_by(Service.name_es).all()
        list_ = [
            {'id': s.id, 'name_es': s.name_es or '', 'code': s.code or ''}
            for s in services
        ]
        return json_response_no_cache({'success': True, 'services': list_})
    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        return json_response_no_cache({'success': False, 'message': str(e)}, 500)


@hospitalization_bp.route('/api/services', methods=['GET'])
@login_required
def api_get_services():
    """API endpoint para obtener servicios de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        # current_user puede ser Employee (tiene has_active_role_in) o User (no lo tiene)
        is_admin = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        
        # Obtener servicios - Filtrar por usuario solo si no es admin y se solicita filtro
        query = HospitalizationService.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        # Si no es admin y se solicita filtro, filtrar por usuario
        if not is_admin and filter_user:
            query = query.filter(
                HospitalizationService.created_by == current_user.id,
                HospitalizationService.created_by.isnot(None)
            )

        sf_status, ts, te = resolve_operator_shift_time_status(
            hospitalization_id, current_user.id, is_admin, filter_user, shift_id, shift_scope_all
        )
        if sf_status == 'forbidden':
            return jsonify({'success': False, 'message': 'Turno no encontrado o no pertenece a su usuario.'}), 403
        query = apply_operator_shift_time_to_query(query, HospitalizationService, sf_status, ts, te)
        
        services = query.options(
            db.joinedload(HospitalizationService.service),
            db.joinedload(HospitalizationService.creator)
        ).order_by(HospitalizationService.created_at.desc()).all()
        
        services_data = []
        # Importaciones locales para evitar ciclos
        from models.service import Service, ServicePrice
        from models.service_category import ServiceCategory
        
        # Buscar categoría "NACIONALES" una sola vez
        nationals_category = ServiceCategory.query.filter(
            ServiceCategory.name.ilike('NACIONALES')
        ).first()
        nationals_category_id = nationals_category.id if nationals_category else None
        
        for service in services:
            # Nombre del servicio (por nombre estable)
            service_name = service.service.name_es if service.service else 'N/A'
            
            # Determinar precio por defecto por categoría "NACIONALES", usando nombre del servicio
            default_price = 0
            try:
                # Resolver Service por nombre si no está la relación cargada
                service_obj = service.service
                if not service_obj and service_name and service_name != 'N/A':
                    service_obj = Service.query.filter(Service.name_es == service_name).first()
                
                if service_obj and nationals_category_id:
                    sp = ServicePrice.get_price(service_obj.id, nationals_category_id)
                    if sp and sp.price is not None:
                        default_price = float(sp.price)
                    elif service_obj.base_price is not None:
                        default_price = float(service_obj.base_price)
                elif service_obj and service_obj.base_price is not None:
                    default_price = float(service_obj.base_price)
            except Exception:
                # En caso de error, mantener default_price = 0
                pass
            
            # Precio efectivo a devolver (permitiendo modificación posterior)
            effective_price = float(service.total_price or service.unit_price or default_price or 0)
            
            services_data.append({
                'id': service.id,
                'service_name': service_name,
                'description': service.service.description_es if service.service else '',
                'price': effective_price,
                'unit_price': float(service.unit_price) if service.unit_price else float(default_price or 0),
                'category_used': 'NACIONALES' if nationals_category_id else None,
                'created_at': service.created_at.strftime('%Y-%m-%d %H:%M') if service.created_at else 'N/A',
                'creator_name': f"{service.creator.first_name} {service.creator.last_name}" if service.creator else 'N/A'
            })
        
        # Importar utilidad para respuestas sin caché
        from utils.realtime_updates import json_response_no_cache
        
        return json_response_no_cache({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        return json_response_no_cache({
            'success': False,
            'message': f'Error: {str(e)}'
        }, 500)

def _hospitalization_staff_supply_window(staff_row, now_dt):
    """Ventana temporal [inicio, fin] para atribuir suministros a un turno (HospitalizationStaff)."""
    if not staff_row:
        return None, None
    start = staff_row.shift_start or staff_row.assigned_at
    if not start:
        return None, None
    end = staff_row.shift_end if staff_row.shift_end else now_dt
    return start, end


def resolve_operator_shift_time_status(hospitalization_id, user_id, is_admin, filter_user, shift_id, shift_scope_all):
    """
    Para operadores con filter_user: define filtro temporal por turno (HospitalizationStaff).
    Retorna (status, time_start, time_end):
      skip — no aplicar (admin o sin filter_user)
      all_user — todo lo del usuario, sin ventana
      window — acotar created_at entre time_start y time_end
      empty — sin filas (turno inválido)
      forbidden — turno no pertenece al usuario
    """
    if is_admin or not filter_user:
        return 'skip', None, None
    if shift_scope_all:
        return 'all_user', None, None
    now_dt = get_current_local_time()
    staff_for_window = None
    if shift_id:
        staff_for_window = HospitalizationStaff.query.filter_by(
            id=shift_id,
            hospitalization_id=int(hospitalization_id),
            employee_id=user_id,
        ).first()
        if not staff_for_window:
            return 'forbidden', None, None
    else:
        staff_for_window = HospitalizationStaff.query.filter(
            HospitalizationStaff.hospitalization_id == int(hospitalization_id),
            HospitalizationStaff.employee_id == user_id,
            db.func.lower(HospitalizationStaff.shift_status) == 'active',
        ).order_by(HospitalizationStaff.shift_start.desc()).first()
    if staff_for_window:
        ts, te = _hospitalization_staff_supply_window(staff_for_window, now_dt)
        if ts and te:
            return 'window', ts, te
    if shift_id:
        return 'empty', None, None
    return 'all_user', None, None


def apply_operator_shift_time_to_query(query, model_cls, status, time_start, time_end):
    """Aplica filtro por created_at según resolve_operator_shift_time_status."""
    if status in ('skip', 'all_user'):
        return query
    if status == 'forbidden':
        return query
    if status == 'empty':
        return query.filter(model_cls.id == -1)
    return query.filter(
        model_cls.created_at >= time_start,
        model_cls.created_at <= time_end,
    )


@hospitalization_bp.route('/api/medications', methods=['GET'])
@login_required
def api_get_medications():
    """API endpoint para obtener medicamentos de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        is_admin = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        
        # Obtener medicamentos (suministros desde HospitalizationInventory)
        from models.hospitalization import HospitalizationInventory
        from models.inventory import InventoryItem
        
        query = HospitalizationInventory.query.filter_by(
            hospitalization_id=hospitalization_id,
            item_type='medication'
        )
        
        # Si no es admin y se solicita filtro, filtrar por usuario
        if not is_admin and filter_user:
            query = query.filter(HospitalizationInventory.created_by == current_user.id)

        sf_status, time_start, time_end = resolve_operator_shift_time_status(
            hospitalization_id, current_user.id, is_admin, filter_user, shift_id, shift_scope_all
        )
        if sf_status == 'forbidden':
            from utils.realtime_updates import json_response_no_cache
            return json_response_no_cache({
                'success': False,
                'message': 'Turno no encontrado o no pertenece a su usuario.',
            }, 403)
        query = apply_operator_shift_time_to_query(
            query, HospitalizationInventory, sf_status, time_start, time_end
        )

        medication_supplies = query.options(
            db.joinedload(HospitalizationInventory.inventory_item),
            db.joinedload(HospitalizationInventory.creator),
            db.joinedload(HospitalizationInventory.approver)
        ).order_by(HospitalizationInventory.created_at.desc()).all()
        
        external_query = HospitalizationExternalMedication.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        if not is_admin and filter_user:
            external_query = external_query.filter(HospitalizationExternalMedication.created_by == current_user.id)

        external_query = apply_operator_shift_time_to_query(
            external_query, HospitalizationExternalMedication, sf_status, time_start, time_end
        )

        # Cargar medicamentos externos, manejando el caso donde las columnas de descuento no existen
        external_medications = []
        try:
            from sqlalchemy.orm import defer
            # Intentar cargar excluyendo las columnas problemáticas
            external_medications = external_query.options(
                defer(HospitalizationExternalMedication.discount_percentage),
                defer(HospitalizationExternalMedication.discount_amount),
                db.joinedload(HospitalizationExternalMedication.creator)
            ).order_by(HospitalizationExternalMedication.created_at.desc()).all()
        except Exception as query_error:
            # Si falla, las columnas no existen en la BD, cargar sin ellas
            current_app.logger.debug(f"Columnas de descuento no encontradas, cargando sin ellas: {str(query_error)}")
            try:
                # Usar una consulta SQL directa que solo seleccione las columnas que existen
                sql_query = """
                    SELECT id, hospitalization_id, medication_name, description, dosage, 
                           quantity, unit_price, total_price, status, administration_date, 
                           administration_notes, created_at, created_by, updated_at
                    FROM hospitalization_external_medications
                    WHERE hospitalization_id = :hosp_id
                """
                if not is_admin and filter_user:
                    sql_query += " AND created_by = :user_id"
                if not is_admin and filter_user and not shift_scope_all:
                    if time_start and time_end:
                        sql_query += " AND created_at >= :ts_start AND created_at <= :ts_end"
                    elif shift_id:
                        sql_query += " AND 1=0"
                sql_query += " ORDER BY created_at DESC"
                
                params = {'hosp_id': hospitalization_id}
                if not is_admin and filter_user:
                    params['user_id'] = current_user.id
                if not is_admin and filter_user and not shift_scope_all and time_start and time_end:
                    params['ts_start'] = time_start
                    params['ts_end'] = time_end
                
                from sqlalchemy import text
                result = db.session.execute(text(sql_query), params)
                rows = result.fetchall()
                
                # Convertir filas a objetos similares al modelo
                for row in rows:
                    med_obj = type('ExternalMedication', (), {
                        'id': row[0],
                        'hospitalization_id': row[1],
                        'medication_name': row[2],
                        'description': row[3],
                        'dosage': row[4],
                        'quantity': row[5],
                        'unit_price': row[6],
                        'total_price': row[7],
                        'status': row[8],
                        'administration_date': row[9],
                        'administration_notes': row[10],
                        'created_at': row[11],
                        'created_by': row[12],
                        'updated_at': row[13],
                        'creator': Employee.query.get(row[12]) if row[12] else None
                    })()
                    external_medications.append(med_obj)
            except Exception as fallback_error:
                current_app.logger.error(f"Error en fallback de carga de medicamentos externos: {str(fallback_error)}")
                external_medications = []
        
        def resolve_creator_name(employee):
            if not employee:
                return 'N/A'
            first = getattr(employee, 'first_name', '') or ''
            last = getattr(employee, 'last_name', '') or ''
            full_name = f"{first} {last}".strip()
            return full_name if full_name else 'N/A'

        def resolve_creator_role(employee):
            if not employee:
                return 'PERSONAL ASIGNADO'
            role_name = None
            try:
                if hasattr(employee, 'get_role_name'):
                    role_name = employee.get_role_name()
                elif getattr(employee, 'role', None):
                    role_name = getattr(employee.role, 'name', None)
            except Exception as role_error:
                current_app.logger.debug(f"No fue posible obtener rol de empleado {getattr(employee, 'id', 'sin_id')}: {role_error}")
                role_name = None
            role_name = (role_name or 'Personal Asignado').upper()
            return role_name

        medications_data = []
        for supply in medication_supplies:
            try:
                unit_price = float(supply.unit_price) if supply.unit_price else 0.0
                # Usar total_price directamente si existe (puede ser 0 si hay 100% descuento)
                # Solo usar fallback si total_price es None
                if supply.total_price is not None:
                    total_price = float(supply.total_price)
                else:
                    total_price = unit_price * float(supply.quantity or 0)
                
                # Obtener información del aprobador de forma segura
                approver_name = None
                if supply.approver:
                    try:
                        first_name = getattr(supply.approver, 'first_name', '') or ''
                        last_name = getattr(supply.approver, 'last_name', '') or ''
                        approver_name = f"{first_name} {last_name}".strip()
                        if not approver_name:
                            approver_name = None
                    except Exception as approver_error:
                        current_app.logger.debug(f"Error obteniendo nombre del aprobador: {approver_error}")
                        approver_name = None
                
                medications_data.append({
                    'id': supply.id,
                    'type': 'inventory',
                    'source': 'inventory',
                    'medication_name': supply.inventory_item.name if supply.inventory_item else 'N/A',
                    'item_code': supply.inventory_item.item_code if supply.inventory_item else 'N/A',
                    'description': supply.inventory_item.description if supply.inventory_item else 'N/A',
                    'quantity': float(supply.quantity or 0),
                    'unit_measure': supply.inventory_item.unit_measure if supply.inventory_item else 'N/A',
                    'lot_number': supply.batch_number,
                    'unit_price': unit_price,
                    'total_price': total_price,
                    'status': 'completed',
                    'observations': supply.notes,
                    'created_at': supply.created_at.isoformat() if supply.created_at else None,
                    'created_by': supply.created_by,
                    'creator_name': resolve_creator_name(supply.creator),
                    'creator_role': resolve_creator_role(supply.creator),
                    'is_approved': supply.is_approved if hasattr(supply, 'is_approved') else False,
                    'approved_by': supply.approved_by if hasattr(supply, 'approved_by') else None,
                    'approved_at': supply.approved_at.isoformat() if hasattr(supply, 'approved_at') and supply.approved_at else None,
                    'approver_name': approver_name
                })
            except Exception as supply_error:
                current_app.logger.error(f"Error procesando medicamento de inventario {getattr(supply, 'id', 'sin_id')}: {str(supply_error)}")
                # Continuar con el siguiente medicamento en lugar de fallar todo
                continue
        
        for medication in external_medications:
            try:
                unit_price = float(medication.unit_price) if medication.unit_price else 0.0
                quantity = float(medication.quantity or 0)
                # Usar total_price directamente si existe (puede ser 0 si hay 100% descuento)
                # Solo usar fallback si total_price es None
                if medication.total_price is not None:
                    total_price = float(medication.total_price)
                else:
                    total_price = unit_price * quantity
                medications_data.append({
                    'id': medication.id,
                    'type': 'external',
                    'source': 'external',
                    'medication_name': getattr(medication, 'medication_name', 'N/A'),
                    'item_code': 'EXT',
                    'description': getattr(medication, 'description', ''),
                    'dosage': getattr(medication, 'dosage', ''),
                    'quantity': quantity,
                    'unit_measure': getattr(medication, 'unit_measure', 'unidad'),
                    'lot_number': None,
                    'unit_price': unit_price,
                    'total_price': total_price,
                    'status': getattr(medication, 'status', 'pending'),
                    'observations': getattr(medication, 'administration_notes', ''),
                    'created_at': medication.created_at.isoformat() if medication.created_at else None,
                    'created_by': medication.created_by,
                    'creator_name': resolve_creator_name(medication.creator),
                    'creator_role': resolve_creator_role(medication.creator)
                })
            except Exception as med_error:
                current_app.logger.error(f"Error procesando medicamento externo {getattr(medication, 'id', 'sin_id')}: {str(med_error)}")
                # Continuar con el siguiente medicamento en lugar de fallar todo
                continue
        
        # Importar utilidad para respuestas sin caché
        from utils.realtime_updates import json_response_no_cache
        
        return json_response_no_cache({
            'success': True,
            'medications': medications_data
        })
        
    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        current_app.logger.exception(f"Error en api_get_medications para hospitalización {request.args.get('hospitalization_id')}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error: {str(e)}'
        }, 500)

@hospitalization_bp.route('/api/admin/approve-medication/<int:medication_id>', methods=['POST'])
@login_required
def api_admin_approve_medication(medication_id):
    """API para aprobar medicamento y crear movimiento de egreso"""
    try:
        from models.hospitalization import HospitalizationInventory
        from models.inventory import EmergencyBagItem, InventoryMovement
        from utils.movement_code import get_next_movement_codes
        
        # Buscar el registro en HospitalizationInventory
        # Alejandro Duque - 01/12/2026
        medication_record = HospitalizationInventory.query.filter_by(
            id=medication_id
        ).populate_existing().with_for_update().first()

        if not medication_record:
            return jsonify({
                'success': False,
                'message': 'Medicamento no encontrado'
            }), 404

        if medication_record.is_approved:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': 'Este medicamento ya fue aprobado.'
            }), 409
        
        # Verificar que sea un medicamento del inventario
        if medication_record.item_type != 'medication':
            return jsonify({'success': False, 'message': 'Solo se pueden aprobar medicamentos'}), 400
        
        # Obtener la hospitalización para saber qué maleta está asignada
        from models.hospitalization import Hospitalization
        hospitalization = Hospitalization.query.get(medication_record.hospitalization_id)
        
        # Alejandro Duque - 01/12/2026
        # Recuperar exclusivamente el registro original del consumo
        bag_item = None

        if medication_record.emergency_bag_item_id:
            bag_item = EmergencyBagItem.query.filter_by(
                id=medication_record.emergency_bag_item_id,
                inventory_item_id=medication_record.inventory_item_id
            ).first()

        if not bag_item:
            current_app.logger.warning(
                f'Medicamento {medication_id} sin registro '
                f'original del maletín.'
            )
        print(f"=== APROBANDO MEDICAMENTO ===")
        print(f"ID del registro: {medication_record.id}")
        print(f"Emergency bag item ID: {medication_record.emergency_bag_item_id}")
        print(f"Inventory item ID: {medication_record.inventory_item_id}")
        print(f"Cantidad: {medication_record.quantity}")
        print(f"Lote: {medication_record.batch_number}")
        
        # Obtener inventory_item_id (del bag_item si existe, sino del registro)
        # Alejandro Duque - 01/12/2026
        inventory_item_id = medication_record.inventory_item_id
        
        # Egreso desde maleta (aprobación medicamento) → from_emergency_bag_id = maleta
        # Alejandro Duque - 01/12/2026
        bag_id = bag_item.emergency_bag_id if bag_item else None
        codes = get_next_movement_codes(1)
        if not codes:
            return jsonify({'success': False, 'message': 'No se pudo reservar código de movimiento. Intente de nuevo.'}), 503
        movement = InventoryMovement(
            movement_code=codes[0],
            inventory_item_id=inventory_item_id,
            movement_type='egreso',
            quantity=medication_record.quantity,
            batch_number=medication_record.batch_number,
            manufacturer=bag_item.manufacturer if bag_item else None,
            notes=f'Aprobación de medicamento para hospitalización {medication_record.hospitalization_id}',
            created_by=current_user.id,
            hospitalization_id=medication_record.hospitalization_id,
            from_location_id=None,
            to_location_id=None,
            from_emergency_bag_id=bag_id,
            to_emergency_bag_id=None
        )
        
        db.session.add(movement)
        
        # Si se encontró el bag_item, agregar nota de aprobación (NO restar stock, ya fue descontado al registrarse)
        if bag_item:
            original_notes = bag_item.notes or ""
            approval_note = f"Aprobado {medication_record.quantity} para hospitalización {medication_record.hospitalization_id}"
            bag_item.notes = f"{original_notes}\n{approval_note}".strip()
            db.session.add(bag_item)
        
        # Marcar el medicamento como aprobado
        medication_record.is_approved = True
        medication_record.approved_by = current_user.id
        medication_record.approved_at = get_current_local_time()
        
        db.session.add(medication_record)
        db.session.commit()
        
        # NO llamar recalculate_location_stocks(): este egreso es desde maleta (from_emergency_bag_id),
        # no desde bodega. Recalcular tocaba todo el historial del ítem y generaba filas extra en
        # location_stock y afectaba otros lotes, inflando el inventario.
        
        print(f"Medicamento aprobado exitosamente")
        print(f"Movimiento de egreso creado: {movement.id}")
        print(f"Solo se agregó nota de aprobación (no se descontó de la maleta)")
        
        return jsonify({
            'success': True,
            'message': 'Medicamento aprobado exitosamente. Consumo confirmado sin modificar existencias.'
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al aprobar medicamento: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al aprobar medicamento: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/delete-medication/<int:medication_id>', methods=['DELETE'])
@login_required
def api_delete_medication(medication_id):
    """API endpoint para eliminar medicamento y regresarlo a la maleta"""
    try:
        # Buscar el registro en HospitalizationInventory
        from models.hospitalization import HospitalizationInventory
        from models.inventory import EmergencyBagItem
        
        # Alejandro Duque - 01/12/2026
        medication_record = HospitalizationInventory.query.filter_by(
            id=medication_id
        ).populate_existing().with_for_update().first()

        if not medication_record:
            return jsonify({
                'success': False,
                'message': 'Medicamento no encontrado'
            }), 404

        if medication_record.is_approved:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': 'No se puede eliminar un medicamento aprobado.'
            }), 400
        
        # Verificar que sea un medicamento
        if medication_record.item_type != 'medication':
            return jsonify({'success': False, 'message': 'Solo se pueden eliminar medicamentos'}), 400
        
        print(f"=== ELIMINANDO MEDICAMENTO ===")
        print(f"ID del registro: {medication_record.id}")
        print(f"Emergency bag item ID: {medication_record.emergency_bag_item_id}")
        print(f"Cantidad: {medication_record.quantity}")
        print(f"Lote: {medication_record.batch_number}")
        print(f"Inventory item ID: {medication_record.inventory_item_id}")
        
        # Obtener la hospitalización para saber qué maleta está asignada
        from models.hospitalization import Hospitalization
        hospitalization = Hospitalization.query.get(medication_record.hospitalization_id)
        
        # Alejandro Duque - 01/12/2026
        # Recuperar el registro original del maletín
        bag_item = None

        if medication_record.emergency_bag_item_id:
            bag_item = EmergencyBagItem.query.filter_by(
                id=medication_record.emergency_bag_item_id,
                inventory_item_id=medication_record.inventory_item_id
            ).populate_existing().with_for_update().first()

        if not bag_item:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': (
                    'No se encontró el registro original del maletín. '
                    'No se puede realizar la devolución automática.'
                )
            }), 400

        if medication_record.quantity <= 0:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': 'La cantidad a devolver no es válida.'
            }), 400

        # Alejandro Duque - 01/12/2026
        from models.inventory import EmergencyBag
        from routes.inventory import normalize_batch_for_save

        bag = EmergencyBag.query.get(bag_item.emergency_bag_id)

        if not bag or not bag.is_active:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': 'El maletín original no está activo.'
            }), 400

        original_batch = normalize_batch_for_save(
            medication_record.batch_number
        )

        current_batch = normalize_batch_for_save(
            bag_item.batch_number
        )

        if original_batch != current_batch:
            db.session.rollback()
            return jsonify({
                'success': False,
                'message': 'El lote original no coincide con el lote actual del maletín.'
            }), 400
        
        # Si se encontró el item, regresar la cantidad
        if bag_item:
            print(f"Regresando {medication_record.quantity} unidades al lote {bag_item.batch_number or 'N/A'}")
            print(f"Cantidad actual en maleta: {bag_item.quantity}")
            
            # Agregar nota de devolución al item de la maleta
            original_notes = bag_item.notes or ""
            return_note = f"Devolución de {medication_record.quantity} desde hospitalización {medication_record.hospitalization_id} (lote: {medication_record.batch_number or 'N/A'})"
            bag_item.notes = f"{original_notes}\n{return_note}".strip()
            
            # Regresar la cantidad
            bag_item.quantity += medication_record.quantity
            print(f"Nueva cantidad en maleta: {bag_item.quantity}")
            print(f"Nota agregada: {return_note}")
            
            db.session.add(bag_item)
        else:
            print(f"⚠️ No se encontró el emergency_bag_item para regresar el stock")
            print(f"   Se eliminará el registro pero no se regresará stock a la maleta")
            print(f"   Esto puede ocurrir si el item fue eliminado de la maleta o la maleta fue reemplazada")
        
                # Alejandro Duque - 01/12/2026
        # Registrar devolución al maletín original
        from models.inventory import InventoryMovement
        from routes.inventory import get_batch_metadata

        manufacturer = bag_item.manufacturer

        batch_metadata = get_batch_metadata(
            medication_record.inventory_item_id,
            original_batch,
            location_id=None,
            manufacturer=manufacturer or ''
        )

        return_movement = InventoryMovement(
            inventory_item_id=medication_record.inventory_item_id,
            hospitalization_id=medication_record.hospitalization_id,
            movement_type='transferencia',
            quantity=medication_record.quantity,
            batch_number=original_batch,
            manufacturer=manufacturer,
            expiry_date=batch_metadata.get('expiry_date'),
            provider=batch_metadata.get('provider'),
            provider_contact=batch_metadata.get('provider_contact'),
            unit_price=batch_metadata.get('unit_price') or medication_record.unit_price,
            notes=(
                f"[DEVOLUCIÓN HOSPITALIZACIÓN->MALETA] "
                f"Corrección del consumo ID {medication_record.id} "
                f"de hospitalización {medication_record.hospitalization_id}"
            ),
            movement_date=get_current_local_time().replace(tzinfo=None),
            created_by=current_user.id,
            from_location_id=None,
            to_location_id=None,
            from_emergency_bag_id=None,
            to_emergency_bag_id=bag_item.emergency_bag_id
        )

        bag_item.updated_at = get_current_local_time()

        db.session.add(return_movement)
        
        # Alejandro Duque - 01/12/2026
        # Actualizar existencias después de corregir el consumo
        inventory_item_id = medication_record.inventory_item_id

        db.session.delete(medication_record)
        db.session.flush()

        InventoryMovement.update_item_stock(inventory_item_id)

        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Medicamento eliminado y regresado a la maleta'
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_delete_medication: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Error: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/equipment', methods=['GET'])
@login_required
def api_get_equipment():
    """API endpoint para obtener equipos médicos de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        is_admin = current_user.has_active_role_in([1, 5, 6])
        
        # Obtener equipos médicos - Filtrar por usuario solo si no es admin
        query = HospitalizationMedicalEquipment.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        # Si no es admin y se solicita filtro, filtrar por usuario
        if not is_admin and filter_user:
            query = query.filter(HospitalizationMedicalEquipment.created_by == current_user.id)
        
        equipment = query.options(
            db.joinedload(HospitalizationMedicalEquipment.inventory_item)
        ).order_by(HospitalizationMedicalEquipment.created_at.desc()).all()
        
        equipment_data = []
        for item in equipment:
            equipment_data.append({
                'id': item.id,
                'equipment_name': item.inventory_item.name if item.inventory_item else 'N/A',
                'description': item.inventory_item.description if item.inventory_item else '',
                'price': item.hourly_cost or 0,
                'created_at': item.created_at.strftime('%Y-%m-%d %H:%M') if item.created_at else 'N/A',
                'creator_name': item.creator.first_name + ' ' + item.creator.last_name if item.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/laboratory', methods=['GET'])
@login_required
def api_get_laboratory():
    """API endpoint para obtener exámenes de laboratorio de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        is_admin = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        
        # Obtener exámenes de laboratorio - Filtrar por usuario solo si no es admin
        query = HospitalizationLaboratory.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        # Si no es admin y se solicita filtro, filtrar por usuario
        if not is_admin and filter_user:
            query = query.filter(HospitalizationLaboratory.created_by == current_user.id)

        sf_status, ts, te = resolve_operator_shift_time_status(
            hospitalization_id, current_user.id, is_admin, filter_user, shift_id, shift_scope_all
        )
        if sf_status == 'forbidden':
            return jsonify({'success': False, 'message': 'Turno no encontrado o no pertenece a su usuario.'}), 403
        query = apply_operator_shift_time_to_query(query, HospitalizationLaboratory, sf_status, ts, te)
        
        laboratory = query.options(
            db.joinedload(HospitalizationLaboratory.laboratory_exam)
        ).order_by(HospitalizationLaboratory.created_at.desc()).all()
        
        laboratory_data = []
        for exam in laboratory:
            laboratory_data.append({
                'id': exam.id,
                'exam_name': exam.laboratory_exam.name_es if exam.laboratory_exam else 'N/A',
                'description': exam.laboratory_exam.description_es if exam.laboratory_exam else '',
                'price': exam.total_price or exam.unit_price or 0,
                'created_at': exam.created_at.strftime('%Y-%m-%d %H:%M') if exam.created_at else 'N/A',
                'creator_name': exam.creator.first_name + ' ' + exam.creator.last_name if exam.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'laboratory': laboratory_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error: {str(e)}'
        }), 500

def _normalize_summary_medication_key(name):
    """Clave estable para comparar nombres de medicamento (inventario vs externos)."""
    return (name or '').strip().upper()


def _external_medication_use_date(rec):
    if getattr(rec, 'administration_date', None):
        return rec.administration_date.date()
    if rec.created_at:
        return rec.created_at.date()
    return date.today()


def _finalize_summary_general_dates(all_dates_set):
    dates_sorted = sorted(all_dates_set)
    today = date.today()
    if dates_sorted and dates_sorted[-1] < today:
        dates_sorted.append(today)
    elif not dates_sorted:
        dates_sorted = [today]
    return dates_sorted


def _build_summary_general_rows(hospitalization_id, source):
    """
    Agrega filas del resumen general.
    source: 'all' | 'inventory' | 'external'
    - inventory: solo HospitalizationInventory (medicación).
    - external: solo hospitalization_external_medications (agrupado por nombre normalizado).
    - all: ambos; si upper(medication_name externo) == upper(nombre ítem inventario), suma en esa fila de inventario.
    Retorna (dates_sorted list[date], medications list[dict] con by_date usando date como clave).
    """
    source = (source or 'all').lower()
    if source not in ('all', 'inventory', 'external'):
        source = 'all'

    records = []
    if source in ('all', 'inventory'):
        records = HospitalizationInventory.query.options(
            db.joinedload(HospitalizationInventory.inventory_item)
        ).filter_by(
            hospitalization_id=hospitalization_id,
            item_type='medication'
        ).all()

    ext_records = []
    if source in ('all', 'external'):
        ext_records = HospitalizationExternalMedication.query.filter_by(
            hospitalization_id=hospitalization_id
        ).all()

    all_dates_set = set()
    by_item = {}

    for r in records:
        item_id = r.inventory_item_id
        name = (r.inventory_item.name if r.inventory_item else 'N/A').strip()
        qty = int(r.quantity) if r.quantity else 0
        use_date = r.created_at.date() if r.created_at else date.today()
        all_dates_set.add(use_date)
        if item_id not in by_item:
            by_item[item_id] = {'name': name, 'total': 0, 'by_date': {}}
        by_item[item_id]['total'] += qty
        by_item[item_id]['by_date'][use_date] = by_item[item_id]['by_date'].get(use_date, 0) + qty

    ext_by_norm = {}

    def _add_external_only(norm_key, display_name, qty, use_date):
        all_dates_set.add(use_date)
        if norm_key not in ext_by_norm:
            ext_by_norm[norm_key] = {'name': display_name, 'total': 0, 'by_date': {}}
        ext_by_norm[norm_key]['total'] += qty
        ext_by_norm[norm_key]['by_date'][use_date] = ext_by_norm[norm_key]['by_date'].get(use_date, 0) + qty

    for er in ext_records:
        raw_name = (er.medication_name or '').strip() or 'N/A'
        norm = _normalize_summary_medication_key(raw_name)
        qty = int(er.quantity) if er.quantity else 0
        use_date = _external_medication_use_date(er)

        if source == 'external':
            _add_external_only(norm, raw_name, qty, use_date)
            continue

        # source == 'all'
        matching_ids = [
            iid for iid, data in by_item.items()
            if _normalize_summary_medication_key(data['name']) == norm
        ]
        if matching_ids:
            target_id = min(matching_ids)
            all_dates_set.add(use_date)
            by_item[target_id]['total'] += qty
            by_item[target_id]['by_date'][use_date] = by_item[target_id]['by_date'].get(use_date, 0) + qty
        else:
            _add_external_only(norm, raw_name, qty, use_date)

    dates_sorted = _finalize_summary_general_dates(all_dates_set)

    medications = []
    if source in ('all', 'inventory'):
        for item_id, data in by_item.items():
            medications.append({
                'inventory_item_id': item_id,
                'name': data['name'],
                'total': data['total'],
                'by_date': dict(data['by_date']),
            })
    if source == 'external':
        for _norm, data in ext_by_norm.items():
            medications.append({
                'inventory_item_id': None,
                'name': data['name'],
                'total': data['total'],
                'by_date': dict(data['by_date']),
            })
    if source == 'all':
        for _norm, data in ext_by_norm.items():
            medications.append({
                'inventory_item_id': None,
                'name': data['name'],
                'total': data['total'],
                'by_date': dict(data['by_date']),
            })

    medications.sort(key=lambda x: (
        (x['name'] or '').upper(),
        x['inventory_item_id'] if x['inventory_item_id'] is not None else 10 ** 9,
    ))

    return dates_sorted, medications


@hospitalization_bp.route('/api/summary-general', methods=['GET'])
@login_required
def api_summary_general():
    """
    Resumen general de medicamentos usados en la hospitalización (solo administradores).
    Retorna matriz: medicamento, total usado, cantidad por cada fecha desde la primera hasta hoy.
    Query: source=all|inventory|external (default all).
    """
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Solo administradores (GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        if not current_user.has_active_role_in([1, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos para ver el resumen general'}), 403

        source = request.args.get('source', 'all')
        dates_sorted, medications = _build_summary_general_rows(hospitalization_id, source)

        medications_out = []
        for row in medications:
            by_date_str = {k.isoformat(): v for k, v in row['by_date'].items()}
            medications_out.append({
                'inventory_item_id': row['inventory_item_id'],
                'name': row['name'],
                'total': row['total'],
                'by_date': by_date_str,
            })

        dates_str = [d.isoformat() for d in dates_sorted]

        return jsonify({
            'success': True,
            'dates': dates_str,
            'medications': medications_out,
            'source': (source or 'all').lower(),
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500


@hospitalization_bp.route('/<int:hospitalization_id>/export/summary-general')
@login_required
def export_summary_general_excel(hospitalization_id):
    """Exportar resumen general de medicamentos (matriz por fecha) a Excel. Solo administradores."""
    try:
        if not current_user.has_active_role_in([1, 5, 6]):
            return jsonify({'success': False, 'message': 'Sin permisos'}), 403
        hospitalization = Hospitalization.query.get_or_404(hospitalization_id)
        source = request.args.get('source', 'all')
        dates_sorted, medications = _build_summary_general_rows(hospitalization_id, source)
        headers = ['Medicamento', 'Total usado'] + [d.strftime('%d/%m/%Y') for d in dates_sorted]
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Resumen General"
        _excel_header_style(ws, headers)
        for row_num, med in enumerate(medications, 2):
            ws.cell(row=row_num, column=1, value=med['name'])
            ws.cell(row=row_num, column=2, value=med['total'])
            for col_num, d in enumerate(dates_sorted, 3):
                qty = med['by_date'].get(d, 0)
                ws.cell(row=row_num, column=col_num, value=qty)
        ws.column_dimensions['A'].width = 40
        ws.column_dimensions['B'].width = 14
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = f"resumen_general_{hospitalization.hospitalization_code}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        current_app.logger.exception(str(e))
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/transports', methods=['GET'])
@login_required
def api_get_transports():
    """API endpoint para obtener transportes de la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404

        is_admin = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        tquery = HospitalizationTransport.query.filter_by(hospitalization_id=hospitalization_id)
        if not is_admin and filter_user:
            tquery = tquery.filter(HospitalizationTransport.created_by == current_user.id)
        sf_status, ts, te = resolve_operator_shift_time_status(
            hospitalization_id, current_user.id, is_admin, filter_user, shift_id, shift_scope_all
        )
        if sf_status == 'forbidden':
            return jsonify({'success': False, 'message': 'Turno no encontrado o no pertenece a su usuario.'}), 403
        tquery = apply_operator_shift_time_to_query(tquery, HospitalizationTransport, sf_status, ts, te)
        transports = tquery.order_by(HospitalizationTransport.created_at.desc()).all()
        
        transports_data = []
        for transport in transports:
            transports_data.append({
                'id': transport.id,
                'transport_origin': transport.transport_origin or 'N/A',
                'transport_destination': transport.transport_destination or 'N/A',
                'transport_reason': transport.transport_reason or '',
                'transport_type': f"{transport.transport_origin} - {transport.transport_destination}" if transport.transport_origin and transport.transport_destination else 'N/A',
                'description': transport.transport_reason or '',
                'price': transport.total_price or transport.unit_price or 0,
                'created_at': transport.created_at.strftime('%Y-%m-%d %H:%M') if transport.created_at else 'N/A',
                'creator_name': transport.creator.first_name + ' ' + transport.creator.last_name if transport.creator else 'N/A'
            })
        
        return jsonify({
            'success': True,
            'transports': transports_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/active-shift', methods=['GET'])
@login_required
def api_get_active_shift():
    """API endpoint para obtener el turno activo del usuario"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        user_id = request.args.get('user_id')
        
        if not hospitalization_id or not user_id:
            return jsonify({'success': False, 'message': 'hospitalization_id y user_id son requeridos'}), 400
        
        # Buscar turno activo
        active_shift = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            employee_id=user_id,
            shift_status='active'
        ).first()
        
        if active_shift:
            return jsonify({
                'success': True,
                'active_shift': {
                    'id': active_shift.id,
                    'shift_start': active_shift.shift_start.isoformat() if active_shift.shift_start else None,
                    'shift_end': active_shift.shift_end.isoformat() if active_shift.shift_end else None,
                    'shift_status': active_shift.shift_status,
                    'observations': active_shift.shift_observations
                }
            })
        else:
            return jsonify({
                'success': True,
                'active_shift': None
            })
        
    except Exception as e:
        print(f"Error en api_get_active_shift: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@hospitalization_bp.route('/api/start-shift', methods=['POST'])
@login_required
def api_start_shift():
    """API endpoint para iniciar un turno"""
    try:
        # Debug: verificar autenticación
        print(f"=== DEBUG api_start_shift ===")
        print(f"current_user: {current_user}")
        print(f"current_user.is_authenticated: {current_user.is_authenticated}")
        print(f"current_user.id: {current_user.id}")
        
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        user_id = data.get('user_id')
        
        print(f"hospitalization_id: {hospitalization_id}")
        print(f"user_id: {user_id}")
        
        if not hospitalization_id or not user_id:
            return jsonify({'success': False, 'message': 'hospitalization_id y user_id son requeridos'}), 400
        
        # Verificar que el empleado existe
        employee = Employee.query.get(user_id)
        if not employee:
            return jsonify({'success': False, 'message': 'Empleado no encontrado'}), 400
        
        # VALIDACIÓN 1: Verificar si el empleado está marcado como ocupado
        medical_status = (employee.medical_status or '').upper()
        if medical_status == 'OCUPADO':
            return jsonify({
                'success': False,
                'message': 'El personal médico está actualmente ocupado. No puede iniciar un nuevo turno.',
                'reason': 'medical_status_ocupado'
            }), 400
        
        # VALIDACIÓN 2: Verificar si tiene servicios activos ejecutándose
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == user_id,
            MedicalAttentionService.status == 'E'  # Ejecutando
        ).all()
        
        if active_services:
            service_names = [s.service.name_es if s.service else f'Servicio {s.id}' for s in active_services]
            return jsonify({
                'success': False,
                'message': f'El personal tiene servicios activos ejecutándose: {", ".join(service_names)}. Debe finalizar los servicios antes de iniciar un nuevo turno.',
                'reason': 'active_services',
                'active_services': [{'id': s.id, 'name': s.service.name_es if s.service else f'Servicio {s.id}'} for s in active_services]
            }), 400
        
        # VALIDACIÓN 3: Verificar si ya hay un turno activo en ESTA hospitalización
        active_shift_same = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            employee_id=user_id,
            shift_status='active'
        ).first()
        
        if active_shift_same:
            return jsonify({
                'success': False, 
                'message': 'Ya tienes un turno activo en esta hospitalización',
                'reason': 'active_shift_same_hosp',
                'active_shift': {
                    'id': active_shift_same.id,
                    'shift_start': active_shift_same.shift_start.isoformat() if active_shift_same.shift_start else None,
                    'hospitalization_id': active_shift_same.hospitalization_id
                }
            }), 400
        
        # VALIDACIÓN 4: Verificar si tiene turnos activos en OTRAS hospitalizaciones
        active_shift_other = HospitalizationStaff.query.join(
            Hospitalization,
            Hospitalization.id == HospitalizationStaff.hospitalization_id
        ).filter(
            HospitalizationStaff.employee_id == user_id,
            HospitalizationStaff.shift_status == 'active',
            HospitalizationStaff.hospitalization_id != hospitalization_id,
            HospitalizationStaff.is_active == True,
            Hospitalization.discharge_date.is_(None),
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).first()
        
        if active_shift_other:
            # Obtener el código de hospitalización de forma segura
            hosp_code = 'N/A'
            try:
                hosp = Hospitalization.query.get(active_shift_other.hospitalization_id)
                if hosp:
                    hosp_code = hosp.hospitalization_code
            except:
                pass
            
            return jsonify({
                'success': False,
                'message': f'El personal tiene un turno activo en otra hospitalización (Código: {hosp_code}). Debe finalizar el turno actual antes de iniciar uno nuevo.',
                'reason': 'active_shift_other_hosp',
                'active_shift': {
                    'id': active_shift_other.id,
                    'shift_start': active_shift_other.shift_start.isoformat() if active_shift_other.shift_start else None,
                    'hospitalization_id': active_shift_other.hospitalization_id,
                    'hospitalization_code': hosp_code
                }
            }), 400
        
        # VALIDACIÓN 5: Detectar el rol del empleado y verificar si hay otro turno activo del mismo rol en esta hospitalización
        employee_role = get_role_for_employee(employee)
        if not employee_role:
            return jsonify({
                'success': False,
                'message': 'Solo doctores y enfermeras pueden iniciar turnos en hospitalizaciones.',
                'reason': 'invalid_role'
            }), 400
        
        # Verificar si hay otro turno activo del mismo rol en esta hospitalización
        # IMPORTANTE: Solo buscar por shift_status='active', que es el campo principal de control
        active_shift_same_role = HospitalizationStaff.query.filter(
            HospitalizationStaff.hospitalization_id == hospitalization_id,
            HospitalizationStaff.role == employee_role,
            HospitalizationStaff.shift_status == 'active',  # Campo principal de control
            HospitalizationStaff.employee_id != user_id  # Excluir al empleado actual
        ).first()
        
        if active_shift_same_role:
            # Obtener información del empleado con turno activo
            other_employee = Employee.query.get(active_shift_same_role.employee_id)
            other_employee_name = 'Personal médico'
            if other_employee:
                other_employee_name = f"{other_employee.first_name} {other_employee.last_name}".strip()
            
            role_name_es = 'enfermera' if employee_role == 'nurse' else 'doctor'
            
            return jsonify({
                'success': False,
                'message': f'Ya se encuentra una {role_name_es} con turno abierto en esta hospitalización ({other_employee_name}). Debe finalizarse el turno de la otra {role_name_es} para iniciar su turno.',
                'reason': 'active_shift_same_role',
                'active_shift': {
                    'id': active_shift_same_role.id,
                    'shift_start': active_shift_same_role.shift_start.isoformat() if active_shift_same_role.shift_start else None,
                    'employee_id': active_shift_same_role.employee_id,
                    'employee_name': other_employee_name,
                    'role': active_shift_same_role.role
                }
            }), 400
        
        # Crear nuevo turno - USAR ZONA HORARIA DE ECUADOR
        new_shift = HospitalizationStaff(
            hospitalization_id=hospitalization_id,
            employee_id=user_id,
            role=employee_role,  # Usar el rol detectado
            assigned_by=current_user.id,
            shift_start=get_current_local_time(),  # CORREGIDO: Usar zona horaria de Ecuador
            shift_status='active',
            is_active=True
        )
        
        db.session.add(new_shift)
        
        # Actualizar estado del empleado a "ocupado" (opcional)
        try:
            employee.medical_status = 'ocupado'
        except Exception as e:
            print(f"Advertencia: No se pudo actualizar medical_status: {e}")
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Turno iniciado exitosamente',
            'shift_start': new_shift.shift_start.isoformat()
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_start_shift: {e}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        return jsonify({'success': False, 'message': f'Error al iniciar turno: {str(e)}'}), 500

@hospitalization_bp.route('/api/end-shift', methods=['POST'])
@login_required
def api_end_shift():
    """API endpoint para finalizar un turno"""
    try:
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        user_id = data.get('user_id')
        observations = data.get('observations', '')  # Observaciones opcionales
        
        if not hospitalization_id or not user_id:
            return jsonify({'success': False, 'message': 'hospitalization_id y user_id son requeridos'}), 400
        
        # Buscar turno activo
        active_shift = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            employee_id=user_id,
            shift_status='active'
        ).first()
        
        if not active_shift:
            return jsonify({'success': False, 'message': 'No hay turno activo para finalizar'}), 400
        
        # Finalizar turno - USAR ZONA HORARIA DE ECUADOR
        active_shift.shift_end = get_current_local_time()  # CORREGIDO: Usar zona horaria de Ecuador
        active_shift.shift_status = 'completed'
        active_shift.is_active = False  # IMPORTANTE: Marcar como inactivo
        active_shift.shift_observations = observations  # Guardar observaciones
        active_shift.last_shift_update = get_current_local_time()  # CORREGIDO: Usar zona horaria de Ecuador
        
        # Actualizar estado del empleado a "disponible"
        employee = Employee.query.get(user_id)
        if employee:
            employee.medical_status = 'disponible'
        
        db.session.commit()
        
        closed_shift_id = active_shift.id
        
        return jsonify({
            'success': True,
            'message': 'Turno finalizado exitosamente',
            'shift_end': active_shift.shift_end.isoformat(),
            'shift_id': closed_shift_id,
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_end_shift: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@hospitalization_bp.route('/api/my-shifts', methods=['GET'])
@login_required
def api_get_my_shifts():
    """API endpoint para obtener solo los turnos del usuario actual"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        user_id = request.args.get('user_id')
        
        if not hospitalization_id or not user_id:
            return jsonify({'success': False, 'message': 'hospitalization_id y user_id son requeridos'}), 400
        
        # Buscar turnos del usuario específico en esta hospitalización
        shifts = HospitalizationStaff.query.filter_by(
            hospitalization_id=hospitalization_id,
            employee_id=user_id
        ).order_by(HospitalizationStaff.shift_start.desc()).all()
        
        shifts_data = []
        for shift in shifts:
            shifts_data.append({
                'id': shift.id,
                'shift_start': shift.shift_start.isoformat() if shift.shift_start else None,
                'shift_end': shift.shift_end.isoformat() if shift.shift_end else None,
                'shift_status': shift.shift_status,
                'observations': shift.shift_observations,
                'created_at': shift.assigned_at.isoformat() if shift.assigned_at else None,
                'is_anulado': getattr(shift, 'is_anulado', False)
            })
        
        return jsonify({
            'success': True,
            'shifts': shifts_data
        })
        
    except Exception as e:
        print(f"Error en api_get_my_shifts: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@hospitalization_bp.route('/api/search-services', methods=['GET'])
@login_required
def api_search_services():
    """API endpoint para buscar servicios disponibles"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query or len(query) < 2:
            return jsonify({
                'success': True,
                'services': []
            })
        
        # Buscar servicios que coincidan con la consulta
        from models.service import Service
        from models.employee import Employee
        
        # Asegurar que el rol esté cargado y obtener el objeto employee completo
        employee = current_user
        if not current_user.role_obj:
            employee = Employee.query.options(db.joinedload(Employee.role_obj)).get(current_user.id)
            if not employee:
                employee = current_user
        
        # Verificar si es enfermero por nombre del rol
        # Primero, ver todos los servicios para debug
        all_services = Service.query.filter(
            db.or_(
                Service.name_es.ilike(f'%{query}%'),
                Service.name_en.ilike(f'%{query}%'),
                Service.code.ilike(f'%{query}%'),
                Service.description_es.ilike(f'%{query}%')
            ),
            Service.is_active == True
        ).all()
        
        print(f"DEBUG - Total servicios encontrados (sin filtrar por nurse_exclusive): {len(all_services)}")
        for s in all_services:
            print(f"  - {s.name_es}: is_nurse_exclusive = {s.is_nurse_exclusive} (type: {type(s.is_nurse_exclusive)})")
        
        # Verificar si es enfermero por nombre del rol
        is_nurse = False
        if employee.role_obj and employee.role_obj.name:
            role_name_lower = employee.role_obj.name.lower()
            is_nurse = 'enfermero' in role_name_lower or 'nurse' in role_name_lower
        
        print(f"DEBUG - Usuario: {employee.id}, Role: {employee.role_obj.name if employee.role_obj else 'None'}, is_nurse: {is_nurse}")
        
        # Construir el filtro base
        base_filter = db.or_(
            Service.name_es.ilike(f'%{query}%'),
            Service.name_en.ilike(f'%{query}%'),
            Service.code.ilike(f'%{query}%'),
            Service.description_es.ilike(f'%{query}%')
        )
        
        # Filtro según rol:
        # - Enfermeras (rol con nombre que contenga "enfermero" o "nurse"): solo servicios marcados como exclusivos (True)
        # - Doctores y otros roles: solo servicios NO exclusivos de enfermeras (False o NULL)
        if is_nurse:
            # Solo mostrar servicios exclusivos para enfermeras
            services = Service.query.filter(
                base_filter,
                Service.is_active == True,
                Service.is_nurse_exclusive == True
            ).limit(10).all()
        else:
            # Mostrar solo servicios que NO son exclusivos de enfermeras
            # Esto incluye False o NULL (servicios existentes sin marcar)
            services = Service.query.filter(
                base_filter,
                Service.is_active == True,
                db.or_(
                    Service.is_nurse_exclusive == False,
                    Service.is_nurse_exclusive.is_(None)
                )
            ).limit(10).all()
            print(f"DEBUG - Doctores verán: {len(services)} servicios (filtrando is_nurse_exclusive == False o NULL)")
        
        services_data = []
        # Preparar categoría NACIONALES para determinar precio sugerido
        from models.service import ServicePrice
        from models.service_category import ServiceCategory
        nationals_category = ServiceCategory.query.filter(ServiceCategory.name.ilike('NACIONALES')).first()
        nationals_category_id = nationals_category.id if nationals_category else None
        for service in services:
            # Calcular precio sugerido por NACIONALES si existe; si no, usar base_price
            suggested_price = 0.0
            if nationals_category_id:
                sp = ServicePrice.get_price(service.id, nationals_category_id)
                if sp and sp.price is not None:
                    suggested_price = float(sp.price)
            if suggested_price <= 0 and service.base_price is not None:
                suggested_price = float(service.base_price)
            
            services_data.append({
                'id': service.id,
                'name_es': service.name_es,
                'name_en': service.name_en,
                'code': service.code,
                'description': service.description_es,
                'price': suggested_price
            })
        
        return jsonify({
            'success': True,
            'services': services_data,
            'query': query
        })
        
    except Exception as e:
        print(f"Error en api_search_services: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@hospitalization_bp.route('/api/add-service', methods=['POST'])
@login_required
def api_add_service():
    """API endpoint para agregar un servicio a la hospitalización"""
    try:
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        service_name = data.get('service_name')
        quantity = int(data.get('quantity') or 1)
        unit_price_input = data.get('unit_price')
        observations = data.get('observations', '')
        # Seguridad: ignorar created_by del cliente y usar el usuario autenticado
        created_by = current_user.id
        
        if not all([hospitalization_id, service_name, created_by]):
            return jsonify({'success': False, 'message': 'Faltan datos requeridos'}), 400
        
        # Buscar el servicio por nombre
        from models.service import Service
        service = Service.query.filter(
            Service.name_es.ilike(f'%{service_name}%'),
            Service.is_active == True
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Calcular precio unitario a usar:
        # 1) Si viene unit_price > 0 desde el cliente, usarlo
        # 2) Si no, buscar precio por categoría "NACIONALES"; si no existe, usar base_price
        from models.service import ServicePrice
        from models.service_category import ServiceCategory
        unit_price = 0.0
        if unit_price_input is not None:
            try:
                unit_price = float(unit_price_input) or 0.0
            except Exception:
                unit_price = 0.0
        if unit_price <= 0:
            nationals_category = ServiceCategory.query.filter(ServiceCategory.name.ilike('NACIONALES')).first()
            if nationals_category:
                sp = ServicePrice.get_price(service.id, nationals_category.id)
                if sp and sp.price is not None:
                    unit_price = float(sp.price)
        if unit_price <= 0 and service.base_price is not None:
            unit_price = float(service.base_price)
        total_price = float(unit_price) * int(quantity or 1)
        
        # Crear el registro de servicio en la hospitalización
        from models.hospitalization import HospitalizationService
        
        new_service = HospitalizationService(
            hospitalization_id=hospitalization_id,
            service_id=service.id,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price,
            observations=observations,
            created_by=created_by,
            created_at=get_current_local_time()  # CORREGIDO: Usar zona horaria de Ecuador
        )
        
        db.session.add(new_service)
        db.session.commit()
        
        # Refrescar objeto para obtener datos actualizados
        db.session.refresh(new_service)
        
        # Importar utilidad para respuestas sin caché
        from utils.realtime_updates import json_response_no_cache
        
        # Obtener datos completos del servicio agregado
        service_data = {
            'id': new_service.id,
            'service_id': new_service.service_id,
            'service_name': service.name_es if service else service_name,
            'quantity': new_service.quantity,
            'unit_price': float(new_service.unit_price) if new_service.unit_price else 0.0,
            'total_price': float(new_service.total_price) if new_service.total_price else 0.0,
            'observations': new_service.observations or '',
            'created_at': new_service.created_at.isoformat() if new_service.created_at else None,
            'created_by': new_service.created_by,
            'creator_name': f"{current_user.first_name} {current_user.last_name}" if current_user else 'N/A',
            'hora_inicio': None  # Los servicios de hospitalización no tienen hora_inicio por defecto
        }
        
        return json_response_no_cache({
            'success': True,
            'message': 'Servicio agregado exitosamente',
            'service': service_data
        })
        
    except Exception as e:
        db.session.rollback()
        from utils.realtime_updates import json_response_no_cache
        print(f"Error en api_add_service: {e}")
        return json_response_no_cache({'success': False, 'message': str(e)}, 500)

@hospitalization_bp.route('/<int:hospitalization_id>/proforma', methods=['GET'])
@login_required
def hospitalization_proforma(hospitalization_id):
    """Generar Proforma/Prefactura en PDF para una hospitalización (descarga/inline)."""
    try:
        from sqlalchemy.orm import joinedload
        from models.hospitalization import Hospitalization, HospitalizationService, HospitalizationInventory
        from utils.pdf_reports import pdf_generator
        hospitalization = Hospitalization.query.options(
            joinedload(Hospitalization.patient)
        ).get_or_404(hospitalization_id)
        
        # Validar estado
        status_lower = (hospitalization.status or '').lower()
        if status_lower not in ['completed', 'discharged']:
            flash('La proforma solo está disponible para hospitalizaciones completadas.', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))
        
        # Cargar items
        services = HospitalizationService.query.options(
            joinedload(HospitalizationService.service)
        ).filter_by(hospitalization_id=hospitalization_id).all()
        inventory_items = HospitalizationInventory.query.options(
            joinedload(HospitalizationInventory.inventory_item)
        ).filter_by(hospitalization_id=hospitalization_id).all()
        # Cargar equipos médicos (externos/uso)
        from models.hospitalization import HospitalizationMedicalEquipment, HospitalizationTransport, HospitalizationLaboratory, HospitalizationWaste, HospitalizationExternalEquipment, HospitalizationExternalMedication
        from sqlalchemy.exc import ProgrammingError
        
        # Intentar cargar equipos médicos del inventario (puede que la tabla no exista)
        try:
            equipment_items = HospitalizationMedicalEquipment.query.options(
                joinedload(HospitalizationMedicalEquipment.inventory_item)
            ).filter_by(hospitalization_id=hospitalization_id).all()
        except (ProgrammingError, Exception) as e:
            # Si la tabla no existe, usar lista vacía
            current_app.logger.warning(f"Tabla hospitalization_medical_equipment no existe o error al acceder: {str(e)}")
            equipment_items = []
        
        # Equipos externos
        try:
            external_equipment_items = HospitalizationExternalEquipment.query.filter_by(hospitalization_id=hospitalization_id).all()
        except (ProgrammingError, Exception) as e:
            current_app.logger.warning(f"Error al cargar equipos externos: {str(e)}")
            external_equipment_items = []
        
        all_equipment = list(equipment_items) + list(external_equipment_items)
        # Cargar transportes
        transport_items = HospitalizationTransport.query.filter_by(hospitalization_id=hospitalization_id).all()
        # Cargar laboratorio
        laboratory_items = HospitalizationLaboratory.query.options(
            joinedload(HospitalizationLaboratory.laboratory_exam)
        ).filter_by(hospitalization_id=hospitalization_id).all()
        # Cargar gestión de desechos
        waste_items = HospitalizationWaste.query.filter_by(hospitalization_id=hospitalization_id).all()
        # Cargar medicamentos externos (manejando caso donde columnas de descuento no existen)
        external_medication_items = []
        try:
            # Intentar cargar normalmente primero
            external_medication_items = HospitalizationExternalMedication.query.filter_by(hospitalization_id=hospitalization_id).all()
        except Exception as e:
            # Si falla porque las columnas no existen, usar consulta SQL directa
            current_app.logger.warning(f"Error al cargar medicamentos externos (columnas de descuento no existen), usando consulta SQL directa: {str(e)}")
            try:
                from sqlalchemy import text
                # Consulta SQL que solo selecciona las columnas que existen
                sql = """
                    SELECT id, hospitalization_id, medication_name, description, dosage, 
                           quantity, unit_price, total_price, status, administration_date, 
                           administration_notes, created_at, created_by, updated_at
                    FROM hospitalization_external_medications
                    WHERE hospitalization_id = :hospitalization_id
                """
                result = db.session.execute(text(sql), {'hospitalization_id': hospitalization_id})
                
                # Crear objetos proxy con los atributos necesarios
                class ExternalMedicationProxy:
                    def __init__(self, row):
                        self.id = row.id
                        self.hospitalization_id = row.hospitalization_id
                        self.medication_name = row.medication_name
                        self.description = row.description
                        self.dosage = row.dosage
                        self.quantity = row.quantity
                        self.unit_price = row.unit_price
                        self.total_price = row.total_price
                        self.status = row.status
                        self.administration_date = row.administration_date
                        self.administration_notes = row.administration_notes
                        self.created_at = row.created_at
                        self.created_by = row.created_by
                        self.updated_at = row.updated_at
                        # Atributos de descuento como None para compatibilidad
                        self.discount_percentage = None
                        self.discount_amount = None
                
                external_medication_items = [ExternalMedicationProxy(row) for row in result]
            except Exception as e2:
                current_app.logger.error(f"Error al cargar medicamentos externos con consulta SQL alternativa: {str(e2)}")
                external_medication_items = []
        
        # Construir PDF con el mismo estilo que atenciones
        buffer = pdf_generator.generate_hospitalization_proforma_pdf(
            hospitalization=hospitalization,
            services=services,
            inventory_items=inventory_items,
            equipment_items=all_equipment,
            transport_items=transport_items,
            laboratory_items=laboratory_items,
            waste_items=waste_items,
            external_medication_items=external_medication_items
        )
        
        filename = f"proforma_hosp_{hospitalization.hospitalization_code}_{get_current_local_time().strftime('%Y%m%d_%H%M%S')}.pdf"
        return Response(
            buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="{filename}"',
                'Content-Type': 'application/pdf'
            }
        )
    except Exception as e:
        current_app.logger.error(f"Error generando proforma de hospitalización: {str(e)}")
        flash(f'Error al generar proforma: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


@hospitalization_bp.route('/<int:hospitalization_id>/shift-backup-pdf', methods=['GET'])
@login_required
def hospitalization_shift_backup_pdf(hospitalization_id):
    """PDF de respaldo de un turno cerrado (actividad del usuario en la ventana del turno)."""
    try:
        from sqlalchemy.orm import joinedload
        from utils.pdf_reports import pdf_generator

        shift_id = request.args.get('shift_id', type=int)
        if not shift_id:
            flash('Falta el identificador del turno.', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

        shift = HospitalizationStaff.query.options(
            joinedload(HospitalizationStaff.employee)
        ).filter_by(id=shift_id, hospitalization_id=hospitalization_id).first()

        if not shift:
            flash('Turno no encontrado.', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

        is_privileged = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])
        if shift.employee_id != current_user.id and not is_privileged:
            flash('No tiene permiso para descargar este respaldo.', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

        if (shift.shift_status or '').lower() != 'completed' or not shift.shift_start or not shift.shift_end:
            flash('El respaldo solo está disponible para turnos finalizados.', 'error')
            return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))

        hospitalization = Hospitalization.query.options(
            joinedload(Hospitalization.patient)
        ).get_or_404(hospitalization_id)

        t0, t1 = shift.shift_start, shift.shift_end
        uid = shift.employee_id

        win = and_(
            HospitalizationService.created_at >= t0,
            HospitalizationService.created_at <= t1,
            HospitalizationService.created_by == uid,
        )
        services = HospitalizationService.query.options(
            joinedload(HospitalizationService.service)
        ).filter_by(hospitalization_id=hospitalization_id).filter(win).all()

        win_inv = and_(
            HospitalizationInventory.created_at >= t0,
            HospitalizationInventory.created_at <= t1,
            HospitalizationInventory.created_by == uid,
        )
        inventory_items = HospitalizationInventory.query.options(
            joinedload(HospitalizationInventory.inventory_item)
        ).filter_by(hospitalization_id=hospitalization_id).filter(win_inv).all()

        equipment_items = []
        external_equipment_items = []
        try:
            win_eq = and_(
                HospitalizationMedicalEquipment.created_at >= t0,
                HospitalizationMedicalEquipment.created_at <= t1,
                HospitalizationMedicalEquipment.created_by == uid,
            )
            equipment_items = HospitalizationMedicalEquipment.query.options(
                joinedload(HospitalizationMedicalEquipment.inventory_item)
            ).filter_by(hospitalization_id=hospitalization_id).filter(win_eq).all()
        except (ProgrammingError, Exception) as e:
            current_app.logger.warning(f"shift-backup equipos inventario: {e}")
            equipment_items = []

        try:
            win_ee = and_(
                HospitalizationExternalEquipment.created_at >= t0,
                HospitalizationExternalEquipment.created_at <= t1,
                HospitalizationExternalEquipment.created_by == uid,
            )
            external_equipment_items = HospitalizationExternalEquipment.query.filter_by(
                hospitalization_id=hospitalization_id
            ).filter(win_ee).all()
        except (ProgrammingError, Exception) as e:
            current_app.logger.warning(f"shift-backup equipos externos: {e}")
            external_equipment_items = []

        all_equipment = list(equipment_items) + list(external_equipment_items)

        win_tr = and_(
            HospitalizationTransport.created_at >= t0,
            HospitalizationTransport.created_at <= t1,
            HospitalizationTransport.created_by == uid,
        )
        transport_items = HospitalizationTransport.query.filter_by(
            hospitalization_id=hospitalization_id
        ).filter(win_tr).all()

        win_lab = and_(
            HospitalizationLaboratory.created_at >= t0,
            HospitalizationLaboratory.created_at <= t1,
            HospitalizationLaboratory.created_by == uid,
        )
        laboratory_items = HospitalizationLaboratory.query.options(
            joinedload(HospitalizationLaboratory.laboratory_exam)
        ).filter_by(hospitalization_id=hospitalization_id).filter(win_lab).all()

        waste_items = []
        try:
            win_w = and_(
                HospitalizationWaste.created_at >= t0,
                HospitalizationWaste.created_at <= t1,
                HospitalizationWaste.created_by == uid,
            )
            waste_items = HospitalizationWaste.query.filter_by(
                hospitalization_id=hospitalization_id
            ).filter(win_w).all()
        except (ProgrammingError, Exception) as e:
            current_app.logger.warning(f"shift-backup desechos: {e}")
            waste_items = []

        external_medication_items = []
        try:
            win_em = and_(
                HospitalizationExternalMedication.created_at >= t0,
                HospitalizationExternalMedication.created_at <= t1,
                HospitalizationExternalMedication.created_by == uid,
            )
            external_medication_items = HospitalizationExternalMedication.query.filter_by(
                hospitalization_id=hospitalization_id
            ).filter(win_em).all()
        except Exception as e:
            current_app.logger.warning(f"shift-backup medicamentos externos: {e}")
            try:
                from sqlalchemy import text
                sql = """
                    SELECT id, hospitalization_id, medication_name, description, dosage,
                           quantity, unit_price, total_price, status, administration_date,
                           administration_notes, created_at, created_by, updated_at
                    FROM hospitalization_external_medications
                    WHERE hospitalization_id = :hid AND created_by = :uid
                      AND created_at >= :t0 AND created_at <= :t1
                """
                result = db.session.execute(
                    text(sql),
                    {'hid': hospitalization_id, 'uid': uid, 't0': t0, 't1': t1},
                )

                class ExternalMedicationProxy:
                    def __init__(self, row):
                        self.id = row.id
                        self.hospitalization_id = row.hospitalization_id
                        self.medication_name = row.medication_name
                        self.description = row.description
                        self.dosage = row.dosage
                        self.quantity = row.quantity
                        self.unit_price = row.unit_price
                        self.total_price = row.total_price
                        self.status = row.status
                        self.administration_date = row.administration_date
                        self.administration_notes = row.administration_notes
                        self.created_at = row.created_at
                        self.created_by = row.created_by
                        self.updated_at = row.updated_at
                        self.discount_percentage = None
                        self.discount_amount = None

                external_medication_items = [ExternalMedicationProxy(row) for row in result]
            except Exception as e2:
                current_app.logger.error(f"shift-backup medicamentos externos SQL: {e2}")
                external_medication_items = []

        buffer = pdf_generator.generate_hospitalization_shift_backup_pdf(
            hospitalization=hospitalization,
            shift_record=shift,
            services=services,
            inventory_items=inventory_items,
            equipment_items=all_equipment,
            transport_items=transport_items,
            laboratory_items=laboratory_items,
            waste_items=waste_items,
            external_medication_items=external_medication_items,
        )

        code = hospitalization.hospitalization_code or str(hospitalization_id)
        filename = f"respaldo_turno_{code}_{shift_id}_{get_current_local_time().strftime('%Y%m%d_%H%M%S')}.pdf"
        return Response(
            buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/pdf',
            },
        )
    except Exception as e:
        current_app.logger.error(f"Error generando respaldo de turno: {str(e)}")
        flash(f'Error al generar respaldo: {str(e)}', 'error')
        return redirect(url_for('hospitalization.show', hospitalization_id=hospitalization_id))


@hospitalization_bp.route('/api/search-medications', methods=['GET'])
@login_required
def api_search_medications():
    """API endpoint para buscar medicamentos del inventario asignado a la hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        query = request.args.get('q', '').strip()
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'hospitalization_id es requerido'}), 400
            
        if not query or len(query) < 2:
            return jsonify({
                'success': True,
                'medications': []
            })
        
        # Obtener la hospitalización para acceder a la maleta asignada
        from models.hospitalization import Hospitalization
        hospitalization = Hospitalization.query.get(hospitalization_id)
        
        if not hospitalization or not hospitalization.medical_kit_id:
            return jsonify({
                'success': False,
                'message': 'No hay maleta médica asignada a esta hospitalización',
                'medications': []
            })
        
        # Obtener los medicamentos disponibles en la maleta asignada
        from models.inventory import EmergencyBagItem, InventoryItem
        
        # Obtener SOLO los items de la maleta con cantidad > 0
        bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == hospitalization.medical_kit_id,
            EmergencyBagItem.quantity > 0  # Solo items con stock disponible
        ).all()
        
        # Crear lista de IDs de items en la maleta con stock disponible
        bag_item_ids = [item.inventory_item_id for item in bag_items]
        
        if not bag_item_ids:
            return jsonify({
                'success': True,
                'message': 'La maleta no tiene medicamentos con stock disponible',
                'medications': []
            })
        
        # Buscar items de inventario que están en la maleta y coinciden con la búsqueda
        inventory_items = InventoryItem.query.filter(
            InventoryItem.id.in_(bag_item_ids),
            InventoryItem.is_active == True,
            db.or_(
                InventoryItem.name.ilike(f'%{query}%'),
                InventoryItem.description.ilike(f'%{query}%'),
                InventoryItem.subcategory.ilike(f'%{query}%')
            )
        ).limit(10).all()
        
        medications_data = []
        for inventory_item in inventory_items:
            # Obtener SOLO los lotes con cantidad > 0 en la maleta para este item
            product_bag_items = [bi for bi in bag_items if bi.inventory_item_id == inventory_item.id and bi.quantity > 0]
            
            # Solo mostrar el item si tiene stock disponible (cantidad total > 0)
            if product_bag_items:
                # Alejandro Duque - 01/12/2026
                # Obtener existencias individuales del maletín
                batches_list = []

                for bag_item in product_bag_items:
                    if bag_item.quantity <= 0:
                        continue

                    batches_list.append({
                        'emergency_bag_item_id': bag_item.id,
                        'inventory_item_id': bag_item.inventory_item_id,
                        'batch_number': bag_item.batch_number or 'Sin lote',
                        'manufacturer': bag_item.manufacturer or '',
                        'quantity': bag_item.quantity,
                        'notes': bag_item.notes or ''
                    })
                
                # Calcular cantidad total
                total_quantity = sum(batch['quantity'] for batch in batches_list)
                
                # Solo agregar el medicamento si tiene stock disponible (cantidad total > 0)
                if total_quantity > 0 and batches_list:
                    medications_data.append({
                        'id': inventory_item.id,  # Usar ID del item de inventario
                        'inventory_id': inventory_item.id,
                        'name': inventory_item.name,
                        'generic_name': inventory_item.description or '',
                        'presentation': inventory_item.subcategory or '',
                        'total_quantity': total_quantity,
                        'unit': inventory_item.unit_measure or 'unidad',
                        'source': 'bag',
                        'item_code': inventory_item.item_code or '',
                        'batches': batches_list
                    })
        
        return jsonify({
            'success': True,
            'medications': medications_data,
            'query': query
        })
        
    except Exception as e:
        print(f"Error en api_search_medications: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@hospitalization_bp.route('/api/add-medication', methods=['POST'])
@login_required
def api_add_medication():
    """API endpoint para registrar un suministro de medicamento con lotes específicos"""
    try:
        data = request.get_json()
        hospitalization_id = data.get('hospitalization_id')
        medication_name = data.get('medication_name')
        try:
            total_quantity = float(data.get('total_quantity') or 0)
        except (TypeError, ValueError):
            total_quantity = 0
        batches = data.get('batches', []) or []
        observations = data.get('observations', '')
        
        print(f"=== ADD-MEDICATION RECIBIDO ===")
        print(f"hospitalization_id: {hospitalization_id}, total_quantity: {total_quantity}")
        print(f"batches recibidos: {batches}")
        
        if not all([hospitalization_id, medication_name]):
            return jsonify({'success': False, 'message': 'Faltan datos requeridos'}), 400
        
        # Obtener la hospitalización para acceder a la maleta asignada
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization or not hospitalization.medical_kit_id:
            return jsonify({'success': False, 'message': 'No hay maleta médica asignada'}), 400
        
                # Alejandro Duque - 01/12/2026
        from models.inventory import EmergencyBagItem, InventoryItem

        # Validar los identificadores enviados
        try:
            if not isinstance(batches, list) or not batches:
                raise ValueError()

            inventory_ids = {
                int(batch['inventory_item_id'])
                for batch in batches
            }

            if len(inventory_ids) != 1:
                raise ValueError()

            inventory_item_id = inventory_ids.pop()

        except (ValueError, TypeError, KeyError):
            return jsonify({
                'success': False,
                'message': 'Identificadores de inventario incorrectos.'
            }), 400

        inventory_item = InventoryItem.query.filter_by(
            id=inventory_item_id,
            is_active=True
        ).first()

        if not inventory_item:
            return jsonify({
                'success': False,
                'message': 'El producto no existe o está inactivo.'
            }), 404

        bag_items = EmergencyBagItem.query.filter_by(
            emergency_bag_id=hospitalization.medical_kit_id,
            inventory_item_id=inventory_item.id
        ).all()

        if not bag_items:
            return jsonify({
                'success': False,
                'message': 'El producto no pertenece a la maleta asignada.'
            }), 400
        
        # Función auxiliar: normalizar batch_number para comparación (case-insensitive, "Sin lote" = None)
        def _normalize_batch(batch_val):
            if batch_val is None:
                return None
            s = (str(batch_val).strip() if batch_val else '').strip()
            if not s or s.lower() == 'sin lote' or s.lower() == 'null' or s.lower() == 'undefined':
                return None
            return s.upper()

        # Alejandro Duque - 01/12/2026
        # Validar cantidades enteras y positivas
        if not isinstance(batches, list) or not batches:
            return jsonify({
                'success': False,
                'message': 'Debe seleccionar al menos un lote.'
            }), 400

        total_batches = 0

        for batch_data in batches:
            batch_data['batch_number'] = _normalize_batch(
                batch_data.get('batch_number') or
                batch_data.get('batchNumber')
            )

            try:
                quantity = Decimal(str(batch_data.get('quantity', 0)))

                if (
                    not quantity.is_finite()
                    or quantity <= 0
                    or quantity != quantity.to_integral_value()
                ):
                    raise ValueError()

                batch_data['quantity'] = int(quantity)

            except (ValueError, TypeError, ArithmeticError):
                return jsonify({
                    'success': False,
                    'message': 'Las cantidades deben ser enteras y mayores a cero.'
                }), 400

            total_batches += batch_data['quantity']

        if total_batches != total_quantity:
            return jsonify({
                'success': False,
                'message': 'La cantidad total no coincide con las cantidades por lote.'
            }), 400

        total_quantity = total_batches

                # Alejandro Duque - 01/12/2026
        # Bloquear existencias durante la transacción
        locked_bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == hospitalization.medical_kit_id,
            EmergencyBagItem.inventory_item_id == inventory_item.id
        ).order_by(
            EmergencyBagItem.id.asc()
        ).populate_existing().with_for_update().all()

        bag_items = locked_bag_items

        bag_items_by_id = {
            item.id: item for item in locked_bag_items
        }

        processed_ids = set()

        for batch_data in batches:
            try:
                bag_item_id = int(batch_data['emergency_bag_item_id'])
            except (ValueError, TypeError, KeyError):
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'Identificador del maletín incorrecto.'
                }), 400

            bag_item = bag_items_by_id.get(bag_item_id)

            if not bag_item:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'El registro no pertenece al maletín asignado.'
                }), 400

            if bag_item_id in processed_ids:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'Existen registros duplicados en la solicitud.'
                }), 400

            if bag_item.quantity < batch_data['quantity']:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': (
                        f'Stock insuficiente para el lote '
                        f'{bag_item.batch_number or "Sin lote"}. '
                        f'Disponible: {bag_item.quantity}'
                    )
                }), 400

            # Utilizar los datos reales de la base de datos
            batch_data['emergency_bag_item_id'] = bag_item.id
            batch_data['batch_number'] = _normalize_batch(
                bag_item.batch_number
            )
            batch_data['manufacturer'] = bag_item.manufacturer

            processed_ids.add(bag_item_id)
        
        # Evitar duplicados: si en los últimos 30 segundos ya se registró un descargo idéntico
        # (misma hospitalización, maleta, item, lote, cantidad y usuario), no crear otro.
        from models.inventory import InventoryMovement
        ecuador_tz = pytz.timezone('America/Guayaquil')
        now_dt = datetime.now(ecuador_tz).replace(tzinfo=None)
        threshold = now_dt - timedelta(seconds=30)
        for batch in batches:
            batch_quantity = float(batch.get('quantity', 0))
            if batch_quantity <= 0:
                continue
            normalized_batch_number = _normalize_batch(batch.get('batch_number'))

            # Alejandro Duque - 01/12/2026
            matching_bag_item_id = batch['emergency_bag_item_id']

            duplicate_inventory = HospitalizationInventory.query.filter(
                HospitalizationInventory.hospitalization_id == hospitalization_id,
                HospitalizationInventory.inventory_item_id == inventory_item.id,
                HospitalizationInventory.item_type == 'medication',
                HospitalizationInventory.quantity == int(batch_quantity),
                HospitalizationInventory.created_by == current_user.id,
                HospitalizationInventory.created_at >= threshold
            )
            if matching_bag_item_id:
                duplicate_inventory = duplicate_inventory.filter(
                    HospitalizationInventory.emergency_bag_item_id == matching_bag_item_id
                )
            elif normalized_batch_number:
                duplicate_inventory = duplicate_inventory.filter(
                    HospitalizationInventory.batch_number == normalized_batch_number
                )
            else:
                duplicate_inventory = duplicate_inventory.filter(
                    or_(HospitalizationInventory.batch_number.is_(None),
                        HospitalizationInventory.batch_number == '',
                        HospitalizationInventory.batch_number.ilike('sin lote'))
                )

            duplicate_movement = InventoryMovement.query.filter(
                InventoryMovement.hospitalization_id == hospitalization_id,
                InventoryMovement.inventory_item_id == inventory_item.id,
                InventoryMovement.movement_type == 'transferencia',
                InventoryMovement.quantity == int(batch_quantity),
                InventoryMovement.created_by == current_user.id,
                InventoryMovement.from_emergency_bag_id == hospitalization.medical_kit_id,
                InventoryMovement.to_emergency_bag_id.is_(None),
                InventoryMovement.created_at >= threshold
            )
            if normalized_batch_number:
                duplicate_movement = duplicate_movement.filter(InventoryMovement.batch_number == normalized_batch_number)
            else:
                duplicate_movement = duplicate_movement.filter(
                    or_(InventoryMovement.batch_number.is_(None),
                        InventoryMovement.batch_number == '',
                        InventoryMovement.batch_number.ilike('sin lote'))
                )

            # Alejandro Duque - 01/12/2026
            if duplicate_inventory.first():
                return jsonify({
                    'success': False,
                    'message': 'Ya se registró un descargo idéntico en los últimos 30 segundos. No se creó duplicado.'
                }), 409
        
        # Crear registros separados en HospitalizationInventory (uno por cada lote)
        from models.hospitalization import get_current_local_time
        
        created_records = []
        
        for batch in batches:
            batch_number = batch.get('batch_number')
            batch_quantity = float(batch.get('quantity', 0))
            quantity_decimal = Decimal(str(batch_quantity))
            unit_price_decimal = Decimal(str(inventory_item.sale_price or 0))
            normalized_batch_number = _normalize_batch(batch_number)
            
            # Alejandro Duque - 01/12/2026
            # Identificar el registro exacto seleccionado
            emergency_bag_item_id = batch['emergency_bag_item_id']
            bag_item = bag_items_by_id[emergency_bag_item_id]

            batch_number = _normalize_batch(bag_item.batch_number)
            normalized_batch_number = batch_number
            
            # Crear registro individual para cada lote
            notes_text = f"Descontado {batch_quantity} para hospitalización {hospitalization_id}" + (f" | {observations}" if observations else "")
            print(f"=== CREANDO REGISTRO ===")
            print(f"Lote: {batch_number}")
            print(f"Cantidad: {batch_quantity}")
            print(f"Emergency bag item ID: {emergency_bag_item_id}")
            print(f"Hospitalization ID: {hospitalization_id}")
            print(f"Observaciones del usuario: {observations}")
            print(f"Notas finales: {notes_text}")
            
            hospitalization_inventory = HospitalizationInventory(
                hospitalization_id=hospitalization_id,
                inventory_item_id=inventory_item.id,
                quantity=batch_quantity,
                unit_price=unit_price_decimal,
                total_price=unit_price_decimal * quantity_decimal,
                item_type='medication',
                batch_number=batch_number,
                emergency_bag_item_id=emergency_bag_item_id,
                notes=notes_text,
                created_by=current_user.id
            )
            
            db.session.add(hospitalization_inventory)
            created_records.append(hospitalization_inventory)
            
            print(f"✅ REGISTRO AGREGADO A LA SESIÓN:")
            print(f"   - ID: {hospitalization_inventory.id}")
            print(f"   - Notas: {hospitalization_inventory.notes}")
            print(f"   - Lote: {hospitalization_inventory.batch_number}")
            print(f"   - Cantidad: {hospitalization_inventory.quantity}")
        
        # Alejandro Duque - 01/12/2026
        # Descontar del registro físico exacto del maletín
        for batch_data in batches:
            bag_item_id = batch_data['emergency_bag_item_id']
            quantity = batch_data['quantity']

            bag_item = bag_items_by_id[bag_item_id]

            if bag_item.quantity < quantity:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'Stock insuficiente en el maletín.'
                }), 400

            bag_item.quantity -= quantity
            bag_item.updated_at = get_current_local_time()

            discount_note = (
                f"Descontado {quantity} para hospitalización "
                f"{hospitalization_id}"
            )

            if observations:
                discount_note += f" | {observations}"

            bag_item.notes = (
                f"{bag_item.notes or ''}\n{discount_note}"
            ).strip()

        db.session.flush()
        
        # Crear movimientos de transferencia de maleta a hospitalización para cada lote
        from models.location import Location
        from models.inventory import InventoryMovement, InventoryItem
        
        # Transferencia maleta → hospitalización: from_emergency_bag_id = maleta (emergency_bags.id)
        hospitalization = Hospitalization.query.get(hospitalization_id)
        bag_id = hospitalization.medical_kit_id if hospitalization else None
        try:
            from routes.inventory import get_batch_metadata
        except ImportError:
            get_batch_metadata = None
        if bag_id:
            for record in created_records:
                record_inventory_item = InventoryItem.query.get(record.inventory_item_id)
                # Alejandro Duque - 01/12/2026
                # Obtener información del registro físico consumido
                bag_item = bag_items_by_id[record.emergency_bag_item_id]

                manufacturer = bag_item.manufacturer

                batch_metadata = get_batch_metadata(
                    record.inventory_item_id,
                    record.batch_number,
                    location_id=None,
                    manufacturer=manufacturer or ''
                )
                transfer_movement = InventoryMovement(
                    inventory_item_id=record.inventory_item_id,
                    hospitalization_id=hospitalization_id,
                    movement_type='transferencia',
                    quantity=record.quantity,
                    batch_number=record.batch_number,
                    manufacturer=manufacturer,
                    expiry_date=batch_metadata.get('expiry_date'),
                    provider=batch_metadata.get('provider'),
                    provider_contact=batch_metadata.get('provider_contact'),
                    unit_price=batch_metadata.get('unit_price') or (record_inventory_item.sale_price if record_inventory_item and record_inventory_item.sale_price else None),
                    notes=f"[TRANSFERENCIA MALETA->HOSPITALIZACIÓN] Asignado a hospitalización {hospitalization_id}",
                    movement_date=get_current_local_time().replace(tzinfo=None),
                    created_by=current_user.id,
                    from_location_id=None,
                    to_location_id=None,
                    from_emergency_bag_id=bag_id,
                    to_emergency_bag_id=None
                )
                db.session.add(transfer_movement)

        # Alejandro Duque - 01/12/2026
        # Actualizar stock general después del consumo
        db.session.flush()

        InventoryMovement.update_item_stock(inventory_item.id)

        db.session.commit()
        
        # Refrescar objetos para obtener datos actualizados
        for record in created_records:
            db.session.refresh(record)
        
        print(f"=== COMMIT EXITOSO ===")
        print(f"Registros creados: {len(created_records)}")
        for record in created_records:
            print(f"   - ID: {record.id}, Notas: {record.notes}")
        
        # Importar utilidad para respuestas sin caché
        from utils.realtime_updates import json_response_no_cache
        
        # Preparar datos de los registros creados para el frontend
        medications_data = []
        for record in created_records:
            medications_data.append({
                'id': record.id,
                'inventory_item_id': record.inventory_item_id,
                'name': inventory_item.name if inventory_item else medication_name,
                'quantity': float(record.quantity) if record.quantity else 0.0,
                'lot_number': record.batch_number or '',  # Usar batch_number en lugar de lot_number
                'batch_number': record.batch_number or '',  # También incluir batch_number para compatibilidad
                'observations': record.notes or '',  # Usar notes en lugar de observations
                'status': getattr(record, 'status', 'pending') or 'pending',
                'created_at': record.created_at.isoformat() if record.created_at else None,
                'created_by': record.created_by,
                'creator_name': f"{current_user.first_name} {current_user.last_name}" if current_user else 'N/A',
                'unit': inventory_item.unit_measure if inventory_item else 'unidad',
                'source': 'bag'
            })
        
        return json_response_no_cache({
            'success': True,
            'message': 'Suministro de medicamento registrado exitosamente',
            'records_created': len(created_records),
            'medications': medications_data,
            'medication_name': medication_name,
            'total_quantity': total_quantity,
            'batches_used': len(batches)
        })
        
    except Exception as e:
        db.session.rollback()
        from utils.realtime_updates import json_response_no_cache
        print(f"Error en api_add_medication: {e}")
        return json_response_no_cache({'success': False, 'message': str(e)}, 500)


# ==================== ENDPOINTS PARA MEDICAMENTOS EXTERNOS ====================

@hospitalization_bp.route('/api/add-external-medication', methods=['POST'])
@login_required
def api_add_external_medication():
    """Agregar medicamento externo a una hospitalización"""
    try:
        data = request.get_json()
        
        hospitalization_id = data.get('hospitalization_id')
        medication_name = data.get('medication_name', '').strip()
        description = data.get('description', '').strip()
        quantity = int(data.get('quantity', 1))
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        if not medication_name:
            return jsonify({'success': False, 'message': 'Nombre del medicamento requerido'}), 400
        
        if quantity <= 0:
            return jsonify({'success': False, 'message': 'La cantidad debe ser mayor a 0'}), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Crear el medicamento externo
        external_medication = HospitalizationExternalMedication(
            hospitalization_id=hospitalization_id,
            medication_name=medication_name,
            description=description,
            quantity=quantity,
            unit_price=0.0,  # El administrador asignará el precio después
            total_price=0.0,
            status='pending',
            created_by=current_user.id
        )
        
        db.session.add(external_medication)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Medicamento externo agregado exitosamente',
            'medication_id': external_medication.id,
            'medication_name': medication_name
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_add_external_medication: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/external-medications', methods=['GET'])
@login_required
def api_get_external_medications():
    """Obtener medicamentos externos de una hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        is_admin = current_user.has_active_role_in([1, 5, 6])
        
        # Obtener medicamentos externos
        query = HospitalizationExternalMedication.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        
        # Si no es admin y se solicita filtro, filtrar por usuario
        if not is_admin and filter_user:
            query = query.filter(HospitalizationExternalMedication.created_by == current_user.id)
        
        external_medications = query.order_by(HospitalizationExternalMedication.created_at.desc()).all()
        
        medications_data = []
        for med in external_medications:
            medications_data.append({
                'id': med.id,
                'medication_name': med.medication_name,
                'description': med.description or '',
                'quantity': med.quantity,
                'unit_price': float(med.unit_price) if med.unit_price else 0.0,
                'total_price': float(med.total_price) if med.total_price else 0.0,
                'status': med.status,
                'created_at': med.created_at.strftime('%Y-%m-%d %H:%M') if med.created_at else '',
                'creator_name': f"{med.creator.first_name} {med.creator.last_name}" if med.creator else 'Sistema'
            })
        
        return jsonify({
            'success': True,
            'medications': medications_data
        })
        
    except Exception as e:
        print(f"Error en api_get_external_medications: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/delete-external-medication', methods=['POST'])
@login_required
def api_delete_external_medication():
    """Eliminar medicamento externo de una hospitalización"""
    try:
        data = request.get_json()
        medication_id = data.get('medication_id')
        
        if not medication_id:
            return jsonify({'success': False, 'message': 'ID del medicamento requerido'}), 400
        
        # Buscar el medicamento externo
        external_medication = HospitalizationExternalMedication.query.get(medication_id)
        if not external_medication:
            return jsonify({'success': False, 'message': 'Medicamento externo no encontrado'}), 404
        
        medication_name = external_medication.medication_name
        
        # Eliminar el medicamento
        db.session.delete(external_medication)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Medicamento externo "{medication_name}" eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_delete_external_medication: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


# ==================== ENDPOINTS PARA EQUIPOS MÉDICOS ====================

@hospitalization_bp.route('/api/search-medical-equipment', methods=['GET'])
@login_required
def api_search_medical_equipment():
    """Buscar equipos médicos en la maleta asignada por categoría"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        search_query = request.args.get('q', '').strip()
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        # Obtener la hospitalización
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Obtener la maleta asignada
        emergency_bag = EmergencyBag.query.get(hospitalization.medical_kit_id)
        if not emergency_bag:
            return jsonify({'success': False, 'message': 'No hay maleta asignada a esta hospitalización'}), 404
        
        # Buscar equipos en la maleta (filtrar por categoría de equipos)
        query = db.session.query(EmergencyBagItem, InventoryItem).join(
            InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
        ).filter(
            EmergencyBagItem.emergency_bag_id == emergency_bag.id,
            or_(
                InventoryItem.subcategory.ilike('%equipo%'),
                InventoryItem.subcategory.ilike('%bomba%'),
                InventoryItem.subcategory.ilike('%infusion%'),
                InventoryItem.subcategory.ilike('%monitor%'),
                InventoryItem.subcategory.ilike('%ventilador%'),
                InventoryItem.subcategory.ilike('%oxigeno%'),
                InventoryItem.subcategory.ilike('%electrocardiografo%'),
                InventoryItem.subcategory.ilike('%desfibrilador%')
            )
        )
        
        if search_query:
            query = query.filter(InventoryItem.name.ilike(f'%{search_query}%'))
        
        results = query.all()
        
        # Agrupar por item de inventario
        equipment_data = {}
        for bag_item, inventory_item in results:
            item_id = inventory_item.id
            
            if item_id not in equipment_data:
                equipment_data[item_id] = {
                    'id': inventory_item.id,
                    'name': inventory_item.name,
                    'description': inventory_item.description,
                    'item_code': inventory_item.item_code,
                    'unit_measure': inventory_item.unit_measure,
                    'batches': []
                }
            
            # Agregar información del lote
            equipment_data[item_id]['batches'].append({
                'batch_number': bag_item.batch_number,
                'quantity': bag_item.quantity,
                'notes': bag_item.notes
            })
        
        return jsonify({
            'success': True,
            'equipment': list(equipment_data.values())
        })
        
    except Exception as e:
        print(f"Error en api_search_medical_equipment: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/add-medical-equipment', methods=['POST'])
@login_required
def api_add_medical_equipment():
    """Agregar equipo médico del inventario a una hospitalización"""
    try:
        data = request.get_json()
        
        hospitalization_id = data.get('hospitalization_id')
        inventory_item_id = data.get('inventory_item_id')
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        observations = data.get('observations', '').strip()
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        if not inventory_item_id:
            return jsonify({'success': False, 'message': 'ID del equipo requerido'}), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Verificar que el equipo existe
        inventory_item = InventoryItem.query.get(inventory_item_id)
        if not inventory_item:
            return jsonify({'success': False, 'message': 'Equipo no encontrado'}), 404
        
        # Determinar el estado basado en si hay fecha de finalización
        if usage_end:
            status = 'completed'
        else:
            status = 'in_use'
        
        # Crear el equipo médico
        medical_equipment = HospitalizationMedicalEquipment(
            hospitalization_id=hospitalization_id,
            inventory_item_id=inventory_item_id,
            status=status,
            usage_start=datetime.fromisoformat(usage_start) if usage_start else None,
            usage_end=datetime.fromisoformat(usage_end) if usage_end else None,
            observations=observations,
            created_by=current_user.id
        )
        
        # Calcular horas de uso si hay fecha de finalización
        if usage_start and usage_end:
            start_time = datetime.fromisoformat(usage_start)
            end_time = datetime.fromisoformat(usage_end)
            usage_hours = (end_time - start_time).total_seconds() / 3600
            medical_equipment.actual_usage_hours = usage_hours
            medical_equipment.calculate_total_cost()
        
        db.session.add(medical_equipment)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Equipo médico agregado exitosamente',
            'equipment_id': medical_equipment.id,
            'equipment_name': inventory_item.name
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_add_medical_equipment: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/add-external-equipment', methods=['POST'])
@login_required
def api_add_external_equipment():
    """Agregar equipo médico externo a una hospitalización"""
    try:
        data = request.get_json()
        
        hospitalization_id = data.get('hospitalization_id')
        equipment_name = data.get('equipment_name', '').strip()
        description = data.get('description', '').strip()
        usage_hours = float(data.get('usage_hours', 0))
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        observations = data.get('observations', '').strip()
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        if not equipment_name:
            return jsonify({'success': False, 'message': 'Nombre del equipo requerido'}), 400
        
        # Verificar que la hospitalización existe
        hospitalization = Hospitalization.query.get(hospitalization_id)
        if not hospitalization:
            return jsonify({'success': False, 'message': 'Hospitalización no encontrada'}), 404
        
        # Determinar el estado basado en si hay fecha de finalización
        if usage_end:
            status = 'completed'
        else:
            status = 'in_use'
        
        # Crear el equipo externo
        external_equipment = HospitalizationExternalEquipment(
            hospitalization_id=hospitalization_id,
            equipment_name=equipment_name,
            description=description,
            usage_hours=usage_hours,
            status=status,
            usage_start=datetime.fromisoformat(usage_start) if usage_start else None,
            usage_end=datetime.fromisoformat(usage_end) if usage_end else None,
            created_by=current_user.id
        )
        
        # Calcular horas de uso si hay fecha de finalización
        if usage_start and usage_end:
            start_time = datetime.fromisoformat(usage_start)
            end_time = datetime.fromisoformat(usage_end)
            actual_usage_hours = (end_time - start_time).total_seconds() / 3600
            external_equipment.actual_usage_hours = actual_usage_hours
            external_equipment.calculate_total_cost()
        
        db.session.add(external_equipment)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Equipo externo agregado exitosamente',
            'equipment_id': external_equipment.id,
            'equipment_name': equipment_name
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_add_external_equipment: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/medical-equipment', methods=['GET'])
@login_required
def api_get_medical_equipment():
    """Obtener equipos médicos de una hospitalización"""
    try:
        hospitalization_id = request.args.get('hospitalization_id')
        filter_user = request.args.get('filter_user', 'false').lower() == 'true'
        shift_id = request.args.get('shift_id', type=int)
        shift_scope_all = request.args.get('shift_scope', '').strip().lower() == 'all'
        
        if not hospitalization_id:
            return jsonify({'success': False, 'message': 'ID de hospitalización requerido'}), 400
        
        # Verificar si el usuario es admin (role_id 1, 5 o 6 - GENERAL, DIR. MEDICO, DIR. ENFERMERÍA)
        is_admin = getattr(current_user, 'has_active_role_in', lambda _: False)([1, 5, 6])

        sf_status, ts, te = resolve_operator_shift_time_status(
            hospitalization_id, current_user.id, is_admin, filter_user, shift_id, shift_scope_all
        )
        if sf_status == 'forbidden':
            return jsonify({'success': False, 'message': 'Turno no encontrado o no pertenece a su usuario.'}), 403
        
        # Obtener equipos del inventario
        medical_query = HospitalizationMedicalEquipment.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        if not is_admin and filter_user:
            medical_query = medical_query.filter_by(created_by=current_user.id)
        medical_query = apply_operator_shift_time_to_query(
            medical_query, HospitalizationMedicalEquipment, sf_status, ts, te
        )
        medical_equipment = medical_query.order_by(HospitalizationMedicalEquipment.created_at.desc()).all()
        
        # Obtener equipos externos
        external_query = HospitalizationExternalEquipment.query.filter_by(
            hospitalization_id=hospitalization_id
        )
        if not is_admin and filter_user:
            external_query = external_query.filter_by(created_by=current_user.id)
        external_query = apply_operator_shift_time_to_query(
            external_query, HospitalizationExternalEquipment, sf_status, ts, te
        )
        external_equipment = external_query.order_by(HospitalizationExternalEquipment.created_at.desc()).all()
        
        equipment_data = []
        
        # Procesar equipos del inventario
        for eq in medical_equipment:
            equipment_data.append({
                'id': eq.id,
                'type': 'inventory',
                'equipment_name': eq.inventory_item.name if eq.inventory_item else 'N/A',
                'description': eq.inventory_item.description if eq.inventory_item else '',
                'status': eq.status,
                'usage_start': eq.usage_start.strftime('%Y-%m-%d %H:%M') if eq.usage_start else None,
                'usage_end': eq.usage_end.strftime('%Y-%m-%d %H:%M') if eq.usage_end else None,
                'actual_usage_hours': eq.actual_usage_hours,
                'observations': eq.observations or '',
                'created_at': eq.created_at.strftime('%Y-%m-%d %H:%M') if eq.created_at else '',
                'creator_name': f"{eq.creator.first_name} {eq.creator.last_name}" if eq.creator else 'Sistema'
            })
        
        # Procesar equipos externos
        for eq in external_equipment:
            equipment_data.append({
                'id': eq.id,
                'type': 'external',
                'equipment_name': eq.equipment_name,
                'description': eq.description or '',
                'status': eq.status,
                'usage_start': eq.usage_start.strftime('%Y-%m-%d %H:%M') if eq.usage_start else None,
                'usage_end': eq.usage_end.strftime('%Y-%m-%d %H:%M') if eq.usage_end else None,
                'actual_usage_hours': eq.actual_usage_hours,
                'observations': '',  # Los equipos externos no tienen campo observations
                'created_at': eq.created_at.strftime('%Y-%m-%d %H:%M') if eq.created_at else '',
                'creator_name': f"{eq.creator.first_name} {eq.creator.last_name}" if eq.creator else 'Sistema'
            })
        
        return jsonify({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        print(f"Error en api_get_medical_equipment: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/finish-equipment', methods=['POST'])
@login_required
def api_finish_equipment():
    """Finalizar el uso de un equipo médico"""
    try:
        data = request.get_json()
        equipment_id = data.get('equipment_id')
        equipment_type = data.get('equipment_type')  # 'inventory' o 'external'
        usage_end = data.get('usage_end')
        
        if not equipment_id or not equipment_type:
            return jsonify({'success': False, 'message': 'ID y tipo del equipo requeridos'}), 400
        
        if equipment_type == 'inventory':
            equipment = HospitalizationMedicalEquipment.query.get(equipment_id)
        else:
            equipment = HospitalizationExternalEquipment.query.get(equipment_id)
        
        if not equipment:
            return jsonify({'success': False, 'message': 'Equipo no encontrado'}), 404
        
        if equipment.status != 'in_use':
            return jsonify({'success': False, 'message': 'El equipo no está en uso'}), 400
        
        # Calcular horas de uso
        if equipment.usage_start and usage_end:
            start_time = equipment.usage_start
            end_time = datetime.fromisoformat(usage_end)
            usage_hours = (end_time - start_time).total_seconds() / 3600
            
            equipment.usage_end = end_time
            equipment.actual_usage_hours = usage_hours
            equipment.status = 'completed'
            
            # Calcular costo total
            equipment.calculate_total_cost()
            
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': f'Uso del equipo finalizado. Tiempo de uso: {usage_hours:.2f} horas',
                'usage_hours': usage_hours
            })
        else:
            return jsonify({'success': False, 'message': 'Fechas de inicio y fin requeridas'}), 400
        
    except Exception as e:
        db.session.rollback()
        print(f"Error en api_finish_equipment: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


@hospitalization_bp.route('/api/admin/delete-equipment/<int:equipment_id>', methods=['DELETE'])
@login_required
def api_admin_delete_equipment(equipment_id):
    """API para eliminar un equipo"""
    try:
        from models.hospitalization import HospitalizationMedicalEquipment, HospitalizationExternalEquipment
        
        # Buscar en equipos médicos (inventario)
        medical_equipment = HospitalizationMedicalEquipment.query.get(equipment_id)
        if medical_equipment:
            db.session.delete(medical_equipment)
            db.session.commit()
            return jsonify({
                'success': True,
                'message': 'Equipo médico eliminado exitosamente'
            })
        
        # Buscar en equipos externos
        external_equipment = HospitalizationExternalEquipment.query.get(equipment_id)
        if external_equipment:
            db.session.delete(external_equipment)
            db.session.commit()
            return jsonify({
                'success': True,
                'message': 'Equipo externo eliminado exitosamente'
            })
        
        return jsonify({'success': False, 'message': 'Equipo no encontrado'}), 404
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al eliminar equipo: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al eliminar equipo: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/admin/edit-equipment/<int:equipment_id>', methods=['PUT'])
@login_required
def api_admin_edit_equipment(equipment_id):
    """API para editar un equipo"""
    try:
        from models.hospitalization import HospitalizationMedicalEquipment, HospitalizationExternalEquipment
        
        # Obtener datos del request
        data = request.get_json()
        start_date = data.get('start_date')
        end_date = data.get('end_date')
        hourly_cost = data.get('hourly_cost')
        
        # Debug logging
        current_app.logger.info(f'Editando equipo {equipment_id}: start_date={start_date}, end_date={end_date}, hourly_cost={hourly_cost}')
        
        # Buscar en equipos médicos (inventario)
        medical_equipment = HospitalizationMedicalEquipment.query.get(equipment_id)
        if medical_equipment:
            current_app.logger.info(f'Equipo médico encontrado: {medical_equipment.id}')
            # Actualizar fechas - manejar huso horario correctamente
            if start_date:
                # Convertir datetime-local a datetime sin cambiar huso horario
                start_dt = datetime.strptime(start_date, '%Y-%m-%dT%H:%M')
                current_app.logger.info(f'Actualizando usage_start de {medical_equipment.usage_start} a {start_dt}')
                medical_equipment.usage_start = start_dt
            if end_date:
                end_dt = datetime.strptime(end_date, '%Y-%m-%dT%H:%M')
                current_app.logger.info(f'Actualizando usage_end de {medical_equipment.usage_end} a {end_dt}')
                medical_equipment.usage_end = end_dt
            
            # Actualizar costo por hora si es externo
            if hourly_cost is not None:
                current_app.logger.info(f'Actualizando hourly_cost de {medical_equipment.hourly_cost} a {hourly_cost}')
                medical_equipment.hourly_cost = float(hourly_cost)
            
            # Recalcular horas de uso y costo total si hay fechas de inicio y fin
            if medical_equipment.usage_start and medical_equipment.usage_end:
                time_diff = medical_equipment.usage_end - medical_equipment.usage_start
                medical_equipment.actual_usage_hours = time_diff.total_seconds() / 3600
                medical_equipment.total_cost = medical_equipment.actual_usage_hours * float(medical_equipment.hourly_cost)
                current_app.logger.info(f'Recalculado: {medical_equipment.actual_usage_hours} horas, costo total: {medical_equipment.total_cost}')
            
            db.session.add(medical_equipment)
            db.session.commit()
            current_app.logger.info('Equipo médico actualizado exitosamente en BD')
            
            return jsonify({
                'success': True,
                'message': 'Equipo médico actualizado exitosamente'
            })
        
        # Buscar en equipos externos
        external_equipment = HospitalizationExternalEquipment.query.get(equipment_id)
        if external_equipment:
            current_app.logger.info(f'Equipo externo encontrado: {external_equipment.id}')
            # Actualizar fechas - manejar huso horario correctamente
            if start_date:
                start_dt = datetime.strptime(start_date, '%Y-%m-%dT%H:%M')
                current_app.logger.info(f'Actualizando usage_start de {external_equipment.usage_start} a {start_dt}')
                external_equipment.usage_start = start_dt
            if end_date:
                end_dt = datetime.strptime(end_date, '%Y-%m-%dT%H:%M')
                current_app.logger.info(f'Actualizando usage_end de {external_equipment.usage_end} a {end_dt}')
                external_equipment.usage_end = end_dt
            
            # Actualizar costo por hora
            if hourly_cost is not None:
                current_app.logger.info(f'Actualizando hourly_cost de {external_equipment.hourly_cost} a {hourly_cost}')
                external_equipment.hourly_cost = float(hourly_cost)
            
            # Recalcular horas de uso y costo total si hay fechas de inicio y fin
            if external_equipment.usage_start and external_equipment.usage_end:
                time_diff = external_equipment.usage_end - external_equipment.usage_start
                external_equipment.actual_usage_hours = time_diff.total_seconds() / 3600
                external_equipment.total_cost = external_equipment.actual_usage_hours * float(external_equipment.hourly_cost)
                current_app.logger.info(f'Recalculado: {external_equipment.actual_usage_hours} horas, costo total: {external_equipment.total_cost}')
            
            db.session.add(external_equipment)
            db.session.commit()
            current_app.logger.info('Equipo externo actualizado exitosamente en BD')
            
            return jsonify({
                'success': True,
                'message': 'Equipo externo actualizado exitosamente'
            })
        
        current_app.logger.warning(f'Equipo {equipment_id} no encontrado')
        return jsonify({'success': False, 'message': 'Equipo no encontrado'}), 404
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al editar equipo: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al editar equipo: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/update-discount/<item_type>/<int:item_id>', methods=['PUT'])
@login_required
def api_update_discount(item_type, item_id):
    """API para actualizar descuento de items de hospitalización"""
    try:
        from decimal import Decimal
        from models.hospitalization import (
            HospitalizationService, HospitalizationInventory, HospitalizationLaboratory,
            HospitalizationTransport, HospitalizationMedicalEquipment, HospitalizationWaste,
            HospitalizationExternalMedication
        )
        
        data = request.get_json()
        discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
        
        item = None
        subtotal = Decimal('0')
        
        # Buscar el item según el tipo
        if item_type == 'service':
            item = HospitalizationService.query.get(item_id)
            if item:
                subtotal = (item.unit_price or Decimal('0')) * (item.quantity or 1)
        elif item_type == 'medication' or item_type == 'inventory':
            item = HospitalizationInventory.query.get(item_id)
            if item:
                subtotal = (item.unit_price or Decimal('0')) * (item.quantity or 1)
        elif item_type == 'external-medication':
            item = HospitalizationExternalMedication.query.get(item_id)
            if item:
                subtotal = (item.unit_price or Decimal('0')) * (item.quantity or 1)
        elif item_type == 'laboratory':
            item = HospitalizationLaboratory.query.get(item_id)
            if item:
                # Usar unit_price si existe, sino usar base_price del examen
                if item.unit_price:
                    subtotal = (item.unit_price or Decimal('0')) * (item.quantity or 1)
                elif item.laboratory_exam and item.laboratory_exam.base_price:
                    subtotal = (Decimal(str(item.laboratory_exam.base_price)) or Decimal('0')) * (item.quantity or 1)
                else:
                    subtotal = Decimal('0')
        elif item_type == 'transport':
            item = HospitalizationTransport.query.get(item_id)
            if item:
                # Para transport, el subtotal es unit_price * distance_km
                unit_price = item.unit_price or Decimal('0')
                distance_km = Decimal(str(item.distance_km or 0))
                subtotal = unit_price * distance_km
        elif item_type == 'equipment':
            item = HospitalizationMedicalEquipment.query.get(item_id)
            if item:
                subtotal = item.total_cost or Decimal('0')
        elif item_type == 'waste':
            item = HospitalizationWaste.query.get(item_id)
            if item:
                # Para waste, calcular subtotal desde pesos
                infectious_weight = item.infectious_weight or Decimal('0')
                sharps_weight = item.sharps_weight or Decimal('0')
                glass_weight = item.glass_weight or Decimal('0')
                total_weight = infectious_weight + sharps_weight + glass_weight
                subtotal = total_weight * Decimal('1.20')  # Precio fijo $1.20/kg
        
        if not item:
            return jsonify({'success': False, 'message': f'{item_type} no encontrado'}), 404
        
        # Verificar si las columnas de descuento existen en la base de datos
        # Si no existen, usar setattr de forma segura o devolver error
        try:
            # Intentar acceder a los atributos para verificar si existen
            _ = getattr(item, 'discount_percentage', None)
            _ = getattr(item, 'discount_amount', None)
        except AttributeError:
            return jsonify({
                'success': False,
                'message': 'Las columnas de descuento no existen en la base de datos. Por favor ejecute el script add_discount_columns.sql primero.'
            }), 400
        
        # Actualizar descuento usando setattr de forma segura
        if hasattr(item, 'discount_percentage'):
            setattr(item, 'discount_percentage', discount_percentage)
        else:
            return jsonify({
                'success': False,
                'message': 'Las columnas de descuento no existen en la base de datos. Por favor ejecute el script add_discount_columns.sql primero.'
            }), 400
        
        discount_amount = subtotal * (discount_percentage / Decimal('100'))
        if hasattr(item, 'discount_amount'):
            setattr(item, 'discount_amount', discount_amount)
        
        # Recalcular total según el tipo
        if item_type in ['service', 'medication', 'inventory', 'external-medication', 'laboratory', 'transport']:
            item.total_price = subtotal - discount_amount
        elif item_type == 'equipment':
            item.total_cost = subtotal - discount_amount
        elif item_type == 'waste':
            # Para waste, actualizar management_cost con el descuento aplicado
            item.management_cost = subtotal - discount_amount
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Descuento de {item_type} actualizado correctamente',
            'item': {
                'id': item.id,
                'discount_percentage': float(getattr(item, 'discount_percentage', None) or 0),
                'discount_amount': float(getattr(item, 'discount_amount', None) or 0),
                'total': float(item.total_price if hasattr(item, 'total_price') and item.total_price else (item.total_cost if hasattr(item, 'total_cost') else subtotal)) - float(discount_amount)
            }
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error al actualizar descuento: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al actualizar descuento: {str(e)}'
        }), 500

@hospitalization_bp.route('/api/patient-medical-attentions/<int:patient_id>')
@login_required
def api_patient_medical_attentions(patient_id):
    """Obtener atenciones médicas de un paciente"""
    try:
        # Verificar que el paciente existe
        patient = Patient.query.get(patient_id)
        if not patient:
            return jsonify({
                'success': False,
                'message': 'Paciente no encontrado'
            }), 404
        
        # Obtener atenciones médicas del paciente
        attentions = MedicalAttention.query.filter_by(
            patient_id=patient_id
        ).order_by(MedicalAttention.created_at.desc()).limit(10).all()
        
        # Serializar datos
        attentions_data = []
        for attention in attentions:
            attentions_data.append({
                'id': attention.id,
                'attention_code': attention.attention_code,
                'created_at': attention.created_at.strftime('%Y-%m-%d %H:%M') if attention.created_at else 'N/A',
                'status': attention.status
            })
        
        return jsonify({
            'success': True,
            'attentions': attentions_data
        })
        
    except Exception as e:
        current_app.logger.error(f'Error al obtener atenciones médicas: {str(e)}')
        return jsonify({
            'success': False,
            'message': f'Error al obtener atenciones médicas: {str(e)}'
        }), 500
