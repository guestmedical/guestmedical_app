"""
Rutas de Atención Médica para GUESTMEDICAL
Gestiona consultas médicas, exámenes y tratamientos
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, current_app, Response
from flask_login import login_required, current_user
from datetime import datetime
from decimal import Decimal
import pytz
from extensions import db, require_permission
from utils.realtime_updates import json_response_no_cache, html_response_no_cache
from models.medical_attention import (
    MedicalAttention, MedicalAttentionService, MedicalAttentionFormula, 
    MedicalAttentionInventory, MedicalAttentionLaboratory, MedicalAttentionAdditionalStaff, 
    MedicalAttentionDiagnosis, MedicalAttentionEquipment, MedicalAttentionExternalEquipment,
    is_doctor_role, is_nurse_role, get_role_for_employee
)
from models.patient import Patient
from models.user import User  # Mantener para compatibilidad temporal
from models.employee import Employee
from models.service_category import ServiceCategory, Hotel
from models.service import Service
from models.formula import Formula, FormulaItem
from models.inventory import InventoryItem, EmergencyBagItem
from models.laboratory import LaboratoryExam
from sqlalchemy.orm import aliased
from utils.medical_attention_filters import get_filtered_medical_attentions_query
# Alejandro Duque - 30/11/2026
from utils.provider_tariffs import save_provider_tariff_snapshot

medical_attention_bp = Blueprint('medical_attention', __name__, url_prefix='/medical')

# ===== FUNCIONES HELPER PARA FECHAS =====

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

def normalize_datetime(dt):
    """Normalizar datetime para asegurar que tenga zona horaria (aware)"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        # Si no tiene zona horaria, asumir que es de la zona horaria del servidor
        server_tz = get_server_timezone()
        return server_tz.localize(dt)
    return dt

def mobile_medical_index():
    """Vista móvil para doctores y enfermeras - solo atenciones en progreso asignadas"""
    # Buscar empleado correspondiente al usuario actual
    # Por ahora usaremos el username para hacer match con employee
    employee = Employee.query.filter_by(username=current_user.username).first()
    
    if not employee:
        flash('No se encontró información de empleado asociada a tu usuario', 'warning')
        template = render_template('medical_attention/mobile_index.html', attentions=[])
        return html_response_no_cache(template)
    
    # Obtener atenciones en progreso asignadas a este empleado
    user_role = current_user.get_role_name().lower()
    
    # Obtener filtro de estado desde la URL (por defecto mostrar en progreso)
    status_filter = request.args.get('status', 'en_proceso')
    
    # Buscar atenciones donde este empleado está involucrado de cualquier manera
    from sqlalchemy import func
    
    # 1. Como doctor principal
    doctor_attentions = MedicalAttention.query.filter(
        MedicalAttention.doctor_id == employee.id
    )
    
    # 2. Como enfermera principal
    nurse_attentions = MedicalAttention.query.filter(
        MedicalAttention.nurse_id == employee.id
    )
    
    # 3. Como colaborador adicional
    additional_staff_attentions = MedicalAttention.query.join(
        MedicalAttentionAdditionalStaff,
        MedicalAttention.id == MedicalAttentionAdditionalStaff.medical_attention_id
    ).filter(
        MedicalAttentionAdditionalStaff.staff_member_id == employee.id
    )
    
    # Aplicar filtro de estado si se especifica
    if status_filter:
        doctor_attentions = doctor_attentions.filter(
            func.lower(MedicalAttention.status) == status_filter.lower()
        )
        nurse_attentions = nurse_attentions.filter(
            func.lower(MedicalAttention.status) == status_filter.lower()
        )
        additional_staff_attentions = additional_staff_attentions.filter(
            func.lower(MedicalAttention.status) == status_filter.lower()
        )
    
    # Combinar todas las consultas usando una lista y eliminar duplicados
    all_attentions = []
    
    # Agregar atenciones como doctor principal
    all_attentions.extend(doctor_attentions.all())
    
    # Agregar atenciones como enfermera
    all_attentions.extend(nurse_attentions.all())
    
    # Agregar atenciones como personal adicional
    all_attentions.extend(additional_staff_attentions.all())
    
    # Eliminar duplicados basado en el ID de la atención
    seen_ids = set()
    attentions = []
    for attention in all_attentions:
        if attention.id not in seen_ids:
            seen_ids.add(attention.id)
            attentions.append(attention)
    
    # Ordenar por fecha de inicio (más recientes primero)
    attentions.sort(key=lambda x: x.start_datetime, reverse=True)
    
    # Agregar información del rol del usuario en cada atención
    for attention in attentions:
        attention.user_role_in_attention = get_user_role_in_attention(attention, employee)
    
    # Obtener maletas de emergencia disponibles
    from models.inventory import EmergencyBag
    emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
    
    template = render_template('medical_attention/mobile_index.html', 
                         attentions=attentions,
                         employee=employee,
                         user_role=user_role,
                         emergency_bags=emergency_bags)
    return html_response_no_cache(template)

def get_user_role_in_attention(attention, employee):
    """Determina el rol del usuario en una atención específica"""
    # Verificar si es doctor principal
    if attention.doctor_id == employee.id:
        return 'doctor_principal'
    
    # Verificar si es enfermera principal
    if attention.nurse_id == employee.id:
        return 'enfermera_principal'
    
    # Verificar si es colaborador adicional
    additional_staff = MedicalAttentionAdditionalStaff.query.filter_by(
        medical_attention_id=attention.id,
        staff_member_id=employee.id
    ).first()
    
    if additional_staff:
        return additional_staff.role or 'colaborador_adicional'
    
    return 'desconocido'

def mobile_medical_show(attention):
    """Vista móvil para mostrar detalles de atención médica"""
    # Cargar la relación additional_staff con staff_member
    from sqlalchemy.orm import joinedload
    from models.service_category import ServiceCategory, Hotel
    
    attention = MedicalAttention.query.options(
        joinedload(MedicalAttention.additional_staff).joinedload(MedicalAttentionAdditionalStaff.staff_member),
        joinedload(MedicalAttention.assigned_location),
        joinedload(MedicalAttention.emergency_bag),
    ).get(attention.id)
    
    # Cargar categorías de servicios activas con sus hoteles
    service_categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    # Cargar todos los hoteles activos de una vez (más eficiente)
    all_hotels = Hotel.query.filter_by(is_active=True).order_by(Hotel.name).all()
    
    # Agrupar hoteles por categoría sin tocar la relación backref
    hotels_by_category = {}
    for hotel in all_hotels:
        cat_id = hotel.service_category_id
        if cat_id not in hotels_by_category:
            hotels_by_category[cat_id] = []
        hotels_by_category[cat_id].append(hotel)
    
    # Asignar hoteles a cada categoría sin tocar la relación
    # Usar no_autoflush para evitar flush automático
    with db.session.no_autoflush:
        for category in service_categories:
            category_hotels = hotels_by_category.get(category.id, [])
            # Asignar usando object.__setattr__ para evitar el descriptor de SQLAlchemy
            object.__setattr__(category, 'hotels', category_hotels)
    
    # Hacer rollback para limpiar cualquier cambio detectado por SQLAlchemy
    # Esto es seguro porque solo estamos leyendo datos, no modificándolos
    db.session.rollback()
    
    # Obtener maletas de emergencia disponibles
    from models.inventory import EmergencyBag
    emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
    
    template = render_template('medical_attention/mobile_show.html', 
                         attention=attention,
                         service_categories=service_categories,
                         emergency_bags=emergency_bags)
    return html_response_no_cache(template)

@medical_attention_bp.route('/')
@login_required
def index():
    """Lista de atenciones médicas con filtros y paginación"""
    # Detectar si el usuario es doctor o enfermera para mostrar vista móvil
    user_role = current_user.get_role_name().lower()
    is_medical_staff = user_role in ['doctor', 'enfermero', 'enfermera']
    
    if is_medical_staff:
        return mobile_medical_index()
    
    # Vista normal para administradores y otros roles
    # Obtener parámetros de filtro
    status = request.args.get('status')
    location_category = request.args.get('location_category')
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')
    per_page = request.args.get('per_page', 10, type=int)
    page = request.args.get('page', 1, type=int)
    
    # Validar per_page
    if per_page not in [5, 10, 25, 50, 100]:
        per_page = 10
    
    # Obtener query filtrada según el rol del usuario
    query = get_filtered_medical_attentions_query()
    
    # Aplicar filtros adicionales
    if status:
        # Si hay filtro de estado, aplicar ese filtro
        query = query.filter(MedicalAttention.status == status)
    else:
        # Por defecto, excluir las atenciones anuladas
        query = query.filter(MedicalAttention.status != 'anulado')
    
    if location_category:
        try:
            category_id = int(location_category)
            # Buscar la categoría por ID y usar su nombre para filtrar
            category = ServiceCategory.query.get(category_id)
            if category:
                query = query.filter(MedicalAttention.location_category == category.name)
        except ValueError:
            pass
    
    if date_from:
        try:
            date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
            query = query.filter(MedicalAttention.start_datetime >= date_from_obj)
        except ValueError:
            pass
    
    if date_to:
        try:
            date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
            query = query.filter(MedicalAttention.start_datetime <= date_to_obj)
        except ValueError:
            pass
    
    # Filtro por nombre del cliente (paciente)
    patient_name = request.args.get('patient_name', '').strip()
    if patient_name:
        query = query.join(Patient).filter(
            db.or_(
                Patient.first_name.ilike(f'%{patient_name}%'),
                Patient.last_name.ilike(f'%{patient_name}%')
            )
        )
    
    # Filtro por médico principal (doctor asignado a la atención)
    doctor_name = request.args.get('doctor_name', '').strip()
    if doctor_name:
        DoctorFilter = aliased(Employee)
        query = query.join(DoctorFilter, MedicalAttention.doctor_id == DoctorFilter.id).filter(
            db.or_(
                DoctorFilter.first_name.ilike(f'%{doctor_name}%'),
                DoctorFilter.last_name.ilike(f'%{doctor_name}%'),
            )
        )
    
    # Ordenar por fecha de creación descendente
    query = query.order_by(MedicalAttention.created_at.desc())
    
    # Aplicar paginación
    pagination = query.paginate(
        page=page,
        per_page=per_page,
        error_out=False
    )
    
    # Obtener categorías de lugares para el filtro
    location_categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    template = render_template('medical_attention/index.html', 
                         attentions=pagination.items,
                         pagination=pagination,
                         per_page=per_page,
                         location_categories=location_categories)
    return html_response_no_cache(template)

def check_user_active_attention(user_id):
    """
    Verificar si un usuario está disponible según la columna medical_status de employees.
    Retorna: (has_active_attention, message)
    """
    from models.employee import Employee
    from models.hospitalization import Hospitalization, HospitalizationStaff

    active_message = None

    employee = Employee.query.get(user_id)
    if not employee:
        return False, None

    if employee.medical_status == 'OCUPADO':
        # Intentar identificar la actividad específica
        active_attention = MedicalAttention.query.filter(
            (MedicalAttention.doctor_id == user_id) | (MedicalAttention.nurse_id == user_id),
            MedicalAttention.end_datetime.is_(None),
            MedicalAttention.status.in_(['iniciada', 'en_proceso'])
        ).first()

        if active_attention:
            active_message = (
                f'Tienes una atención activa ({active_attention.attention_code}). '
                'Por favor finaliza esa atención antes de iniciar una nueva.'
            )
        else:
            active_hospitalization = Hospitalization.query.join(
                HospitalizationStaff,
                Hospitalization.id == HospitalizationStaff.hospitalization_id
            ).filter(
                HospitalizationStaff.employee_id == user_id,
                HospitalizationStaff.is_active.is_(True),
                Hospitalization.discharge_date.is_(None),
                Hospitalization.status.in_(['active', 'ACTIVE'])
            ).first()

            if active_hospitalization:
                active_message = (
                    f'Tienes una hospitalización activa ({active_hospitalization.hospitalization_code}). '
                    'Por favor finaliza tu turno en esa hospitalización antes de continuar.'
                )

        if not active_message:
            active_message = (
                'Tienes una actividad activa registrada. '
                'Por favor finaliza tu jornada anterior antes de crear una nueva atención.'
            )

        return True, active_message

    return False, None

def update_employee_medical_status(user_id, status='OCUPADO'):
    """
    Actualizar el estado médico de un empleado
    status: 'DISPONIBLE' | 'OCUPADO'
    """
    from models.employee import Employee
    from extensions import db
    
    employee = Employee.query.get(user_id)
    if employee:
        employee.medical_status = status
        db.session.commit()
        return True
    return False

@medical_attention_bp.route('/new', methods=['GET', 'POST'])
@medical_attention_bp.route('/new/<int:patient_id>', methods=['GET', 'POST'])
@login_required
def new(patient_id=None):
    """Nueva atención médica"""
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            patient_id = request.form.get('patient_id')
            hotel_id = request.form.get('hotel_id')
            doctor_id = request.form.get('doctor_id')
            service_category_id = request.form.get('service_category_id')
            location_name = request.form.get('location_name')
            additional_staff_ids = request.form.get('additional_staff_ids', '')
            emergency_bag_id = request.form.get('emergency_bag_id')
            no_bag_new = request.form.get('no_bag_new') == 'on'  # Checkbox "sin maleta"
            
            # Si está marcado "sin maleta", establecer emergency_bag_id como None
            if no_bag_new:
                emergency_bag_id = None
            
            # Obtener servicios, fórmulas e inventario seleccionados
            selected_services = request.form.getlist('services[]')
            selected_formulas = request.form.getlist('formulas[]')
            include_laboratory = request.form.get('include_laboratory') == 'on'
            
            # Obtener datos del inventario
            selected_inventory_data = request.form.get('selected_inventory_data', '')
            selected_inventory = []
            if selected_inventory_data:
                try:
                    import json
                    selected_inventory = json.loads(selected_inventory_data)
                except json.JSONDecodeError:
                    selected_inventory = []
            
            # Validar campos obligatorios (emergency_bag_id solo es obligatorio si no está marcado "sin maleta")
            if not patient_id or not hotel_id or not doctor_id:
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('medical_attention.new'))
            
            if not no_bag_new and not emergency_bag_id:
                flash('Por favor seleccione una maleta de insumos o marque "Atención sin maleta"', 'error')
                return redirect(url_for('medical_attention.new'))
            
            # VALIDACIÓN: Verificar si el doctor ya tiene una atención activa
            doctor = Employee.query.get(doctor_id)
            if doctor:
                has_active, message = check_user_active_attention(doctor_id)
                if has_active:
                    flash(f'El doctor {doctor.get_full_name()}: {message}', 'error')
                    return redirect(url_for('medical_attention.new'))
            
            # Obtener información del hotel seleccionado
            hotel = Hotel.query.get(hotel_id)
            if not hotel:
                flash('Hotel no encontrado', 'error')
                return redirect(url_for('medical_attention.new'))
            
            # Obtener información de la categoría de servicio desde el hotel
            service_category = hotel.service_category
            if not service_category:
                flash('Categoría de servicio no encontrada para el hotel seleccionado', 'error')
                return redirect(url_for('medical_attention.new'))
            
            # Crear la atención médica
            attention = MedicalAttention(
                patient_id=patient_id,
                doctor_id=doctor_id,
                location_name=location_name or hotel.name,
                location_category=service_category.name,
                attention_type='hotel',
                start_datetime=get_current_local_time(),
                status='en_proceso',
                emergency_bag_id=emergency_bag_id if emergency_bag_id else None,
                created_by=current_user.id
            )
            
            # Guardar en la base de datos
            db.session.add(attention)
            db.session.flush()  # Para obtener el ID de la atención
            
            # Marcar la maleta como ocupada y actualizar ubicación solo si se asignó una maleta
            if emergency_bag_id:
                from models.inventory import EmergencyBag
                emergency_bag = EmergencyBag.query.get(emergency_bag_id)
                if emergency_bag:
                    emergency_bag.is_occupied = True
                    emergency_bag.current_location = f"Atención {attention.attention_code}"
            
            # Agregar servicios seleccionados
            for service_id in selected_services:
                if service_id:
                    service = Service.query.get(service_id)
                    if service:
                        from models.medical_attention import MedicalAttentionService
                        
                        # Obtener precio según la categoría del hotel
                        service_price = service.get_price_for_category(hotel.service_category_id) or service.base_price or 0
                        
                        attention_service = MedicalAttentionService(
                            medical_attention_id=attention.id,
                            service_id=service_id,
                            unit_price=service_price,
                            total_price=service_price,
                            created_by=current_user.id
                        )
                        db.session.add(attention_service)
            
            # Agregar fórmulas seleccionadas
            for formula_id in selected_formulas:
                if formula_id:
                    formula = Formula.query.get(formula_id)
                    if formula:
                        from models.medical_attention import MedicalAttentionFormula
                        
                        # Calcular precio total de la fórmula
                        formula_price = 0.0
                        if formula.items:
                            for item in formula.items:
                                if item.inventory_item and item.inventory_item.sale_price:
                                    price_dec = Decimal(str(item.inventory_item.sale_price))
                                    qty_dec = Decimal(str(item.quantity))
                                    formula_price += price_dec * qty_dec
                        
                        attention_formula = MedicalAttentionFormula(
                            medical_attention_id=attention.id,
                            formula_id=formula_id,
                            unit_price=formula_price,
                            total_price=formula_price,
                            created_by=current_user.id
                        )
                        db.session.add(attention_formula)
            
            # Agregar colaboradores adicionales
            if additional_staff_ids:
                staff_ids = [id.strip() for id in additional_staff_ids.split(',') if id.strip()]
                for staff_id in staff_ids:
                    if staff_id and staff_id != doctor_id:  # No duplicar el doctor principal
                        from models.medical_attention import MedicalAttentionAdditionalStaff
                        additional_staff = MedicalAttentionAdditionalStaff(
                            medical_attention_id=attention.id,
                            staff_member_id=int(staff_id),
                            role='Colaborador Adicional'
                        )
                        db.session.add(additional_staff)
            
            # Agregar items de inventario
            for item in selected_inventory:
                if item.get('id') and item.get('quantity'):
                    from models.medical_attention import MedicalAttentionInventory
                    
                    inventory_item = InventoryItem.query.get(item['id'])
                    if inventory_item:
                        # Descontar stock de la maleta antes de agregar a la atención
                        # Manejar múltiples lotes si están disponibles
                        batches = item.get('batches', [])
                        if batches:
                            # Si hay lotes específicos, procesar cada uno
                            total_deducted = 0
                            for batch in batches:
                                batch_quantity = batch.get('quantity', 0)
                                batch_number = batch.get('batch_number')
                                if batch_quantity > 0:
                                    # Alejandro Duque - 01/12/2026
                                    deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                        medical_attention_id=attention.id,
                                        inventory_item_id=item['id'],
                                        quantity_requested=batch_quantity,
                                        batch_number=batch_number,
                                        manufacturer=batch.get('manufacturer')
                                    )
                                    # Alejandro Duque - 01/12/2026
                                    if not deduct_result['success']:
                                        raise ValueError(
                                            f'Error con {inventory_item.name} '
                                            f'(lote {batch_number}): {deduct_result["message"]}'
                                        )
                                    total_deducted += batch_quantity
                            
                            # Verificar que se descontó la cantidad total
                            # Alejandro Duque - 01/12/2026
                            if total_deducted != item['quantity']:
                                raise ValueError(
                                    f'No se pudo descontar la cantidad completa para {inventory_item.name}'
                                )
                        else:
                            # Si no hay lotes específicos, usar el método original
                            batch_number = item.get('batch_number')
                            # Alejandro Duque - 01/12/2026
                            deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                medical_attention_id=attention.id,
                                inventory_item_id=item['id'],
                                quantity_requested=item['quantity'],
                                batch_number=batch_number,
                                manufacturer=item.get('manufacturer')
                            )
                            
                            # Alejandro Duque - 01/12/2026
                            if not deduct_result['success']:
                                raise ValueError(
                                    f'Error con {inventory_item.name}: {deduct_result["message"]}'
                                )
                        
                        # Obtener precio de venta del item
                        unit_price = inventory_item.sale_price or 0
                        # Convertir a Decimal para evitar errores de tipos
                        unit_price_decimal = Decimal(str(unit_price))
                        quantity_decimal = Decimal(str(item['quantity']))
                        total_price = unit_price_decimal * quantity_decimal
                        
                        # Crear un registro por cada lote específico
                        if batches:
                            for batch in batches:
                                batch_quantity = batch.get('quantity', 0)
                                batch_number = batch.get('batch_number')
                                if batch_quantity > 0:
                                    batch_unit_price = unit_price
                                    # Convertir a Decimal
                                    batch_unit_decimal = Decimal(str(batch_unit_price))
                                    batch_qty_decimal = Decimal(str(batch_quantity))
                                    batch_total_price = batch_unit_decimal * batch_qty_decimal
                                    
                                    attention_inventory = MedicalAttentionInventory(
                                        medical_attention_id=attention.id,
                                        inventory_item_id=item['id'],
                                        quantity=batch_quantity,
                                        unit_price=batch_unit_price,
                                        total_price=batch_total_price,
                                        notes=f"Lote: {batch_number}",
                                        created_by=current_user.id
                                    )
                                    db.session.add(attention_inventory)
                        else:
                            # Sin lotes específicos, crear un solo registro
                            notes = f"Lote: {batch_number}" if batch_number else None
                            
                            attention_inventory = MedicalAttentionInventory(
                                medical_attention_id=attention.id,
                                inventory_item_id=item['id'],
                                quantity=item['quantity'],
                                unit_price=unit_price,
                                total_price=total_price,
                                notes=notes,
                                created_by=current_user.id
                            )
                            db.session.add(attention_inventory)
            
            # Agregar exámenes de laboratorio seleccionados
            selected_laboratory_data = request.form.get('selected_laboratory_data', '')
            if selected_laboratory_data:
                try:
                    import json
                    selected_laboratory = json.loads(selected_laboratory_data)
                    for lab_exam in selected_laboratory:
                        if lab_exam.get('exam_id') and lab_exam.get('price'):
                            from models.medical_attention import MedicalAttentionLaboratory
                            
                            medical_lab = MedicalAttentionLaboratory(
                                medical_attention_id=attention.id,
                                laboratory_exam_id=lab_exam['exam_id'],
                                price_type=lab_exam['price_type'],
                                unit_price=lab_exam['price'],
                                quantity=lab_exam.get('quantity', 1),
                                total_price=Decimal(str(lab_exam['price'])) * Decimal(str(lab_exam.get('quantity', 1))),
                                created_by=current_user.id
                            )
                            db.session.add(medical_lab)
                except json.JSONDecodeError:
                    print("Error al decodificar datos de laboratorio")
            
            # Guardar cambios finales
            db.session.commit()
            
            flash('Atención médica creada exitosamente', 'success')
            return redirect(url_for('medical_attention.show', id=attention.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear la atención médica: {str(e)}', 'error')
            return redirect(url_for('medical_attention.new'))
    
    # GET: Mostrar formulario
    patients = Patient.query.filter_by(is_active=True).order_by(Patient.first_name).all()
    
    # Obtener solo empleados de la tabla employees (no usuarios duplicados)
    medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).all()
    
    # Obtener categorías con hoteles activos
    # Usar joinedload para cargar hoteles de una vez y evitar problemas de relación
    from sqlalchemy.orm import joinedload
    service_categories = ServiceCategory.query.options(
        joinedload(ServiceCategory.hotels)
    ).filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    # Filtrar hoteles activos para cada categoría usando la relación backref
    # No modificar la relación, solo crear una propiedad dinámica con hoteles filtrados
    for category in service_categories:
        # Usar la relación backref pero filtrar solo activos
        active_hotels = [h for h in category.hotels if h.is_active]
        # Ordenar por nombre
        active_hotels.sort(key=lambda x: x.name)
        # Asignar como atributo dinámico sin tocar la relación
        object.__setattr__(category, '_active_hotels', active_hotels)
        # También mantener 'hotels' para compatibilidad con templates
        object.__setattr__(category, 'hotels', active_hotels)
    
    # Hacer rollback para limpiar cualquier cambio detectado por SQLAlchemy
    # Esto es seguro porque solo estamos leyendo datos, no modificándolos
    db.session.rollback()
    
    # Obtener servicios con precios por categoría
    services = Service.query.filter_by(is_active=True).order_by(Service.name_es).all()
    
    # Para cada servicio, agregar precios por categoría
    for service in services:
        service.prices_by_category = {}
        for category in service_categories:
            price_obj = service.get_price_for_category(category.id)
            if price_obj:
                service.prices_by_category[category.id] = price_obj
            else:
                service.prices_by_category[category.id] = 0.0
    
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).all()
    
    # Para cada fórmula, calcular el precio total basado en sus items
    for formula in formulas:
        formula.total_price = 0.0
        if formula.items:
            for item in formula.items:
                if item.inventory_item and item.inventory_item.sale_price:
                    formula.total_price += float(item.inventory_item.sale_price) * item.quantity
    
    # Obtener maletas de emergencia disponibles
    from models.inventory import EmergencyBag
    emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
    
    template = render_template('medical_attention/new.html', 
                         patients=patients,
                         medical_staff=medical_staff,
                         service_categories=service_categories,
                         services=services,
                         formulas=formulas,
                         emergency_bags=emergency_bags,
                         selected_patient_id=patient_id)
    return html_response_no_cache(template)

@medical_attention_bp.route('/new-clean')
def new_clean():
    """Versión limpia del formulario de nueva atención médica"""
    template = render_template('medical_attention/new_clean.html')
    return html_response_no_cache(template)

@medical_attention_bp.route('/test-new', methods=['GET', 'POST'])
def test_new():
    """RUTA DE PRUEBA - Sin autenticación para debug del formulario"""
    if request.method == 'POST':
        # Procesar el formulario
        try:
            # Obtener datos del formulario
            patient_id = request.form.get('patient_id')
            hotel_id = request.form.get('hotel_id')
            doctor_id = request.form.get('doctor_id')
            service_category_id = request.form.get('service_category_id')
            location_name = request.form.get('location_name')
            
            # Validar campos obligatorios
            if not patient_id or not hotel_id or not doctor_id:
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('medical_attention.test_new'))
            
            # Obtener información del hotel seleccionado
            hotel = Hotel.query.get(hotel_id)
            if not hotel:
                flash('Hotel no encontrado', 'error')
                return redirect(url_for('medical_attention.test_new'))
            
            # Obtener información de la categoría de servicio
            service_category = ServiceCategory.query.get(service_category_id)
            if not service_category:
                flash('Categoría de servicio no encontrada', 'error')
                return redirect(url_for('medical_attention.test_new'))
            
            # Crear la atención médica (solo para test)
            attention = MedicalAttention(
                patient_id=patient_id,
                doctor_id=doctor_id,
                location_name=location_name or hotel.name,
                location_category=service_category.name,
                attention_type='hotel',
                start_datetime=get_current_local_time(),
                status='en_proceso',
                created_by=1  # Usuario de test
            )
            
            db.session.add(attention)
            db.session.commit()
            
            flash('Atención médica de prueba creada exitosamente!', 'success')
            return redirect(url_for('medical_attention.test_new'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear la atención médica: {str(e)}', 'error')
            return redirect(url_for('medical_attention.test_new'))
    
    # GET - Mostrar el formulario
    patients = Patient.query.filter_by(is_active=True).order_by(Patient.first_name).limit(5).all()
    
    # Obtener solo empleados de la tabla employees (no usuarios duplicados)
    medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).limit(5).all()
    
    # Obtener categorías con hoteles activos
    service_categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    # Para cada categoría, cargar sus hoteles activos
    # Usar no_autoflush para evitar que SQLAlchemy intente hacer flush automático
    with db.session.no_autoflush:
        for category in service_categories:
            hotels_list = Hotel.query.filter_by(
                service_category_id=category.id, 
                is_active=True
            ).order_by(Hotel.name).all()
            # Usar object.__setattr__ para evitar completamente el descriptor de SQLAlchemy
            object.__setattr__(category, 'hotels', hotels_list)
    
    # Hacer rollback para limpiar cualquier cambio detectado por SQLAlchemy
    # Esto es seguro porque solo estamos leyendo datos, no modificándolos
    db.session.rollback()
    
    services = Service.query.filter_by(is_active=True).order_by(Service.name_es).limit(5).all()
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).limit(3).all()
    
    template = render_template('medical_attention/new.html', 
                         patients=patients,
                         medical_staff=medical_staff,
                         service_categories=service_categories,
                         services=services,
                         formulas=formulas)
    return html_response_no_cache(template)



@medical_attention_bp.route('/<int:id>')
@login_required
def show(id):
    """Ver atención médica específica"""
    # Cargar la relación additional_staff con staff_member y su rol
    from sqlalchemy.orm import joinedload
    from models.employee import Employee
    attention = MedicalAttention.query.options(
        joinedload(MedicalAttention.additional_staff).joinedload(MedicalAttentionAdditionalStaff.staff_member).joinedload(Employee.role_obj),
        joinedload(MedicalAttention.assigned_location),
        joinedload(MedicalAttention.emergency_bag),
    ).get_or_404(id)
    
    # Cargar equipos manualmente (porque están con lazy='dynamic')
    from models.medical_attention import MedicalAttentionEquipment, MedicalAttentionExternalEquipment
    from models.inventory import InventoryItem
    equipment_list = MedicalAttentionEquipment.query.options(
        joinedload(MedicalAttentionEquipment.inventory_item)
    ).filter_by(medical_attention_id=id).all()
    external_equipment_list = MedicalAttentionExternalEquipment.query.filter_by(medical_attention_id=id).all()
    
    # Asignar a la atención para que esté disponible en el template
    attention._equipment_list = equipment_list
    attention._external_equipment_list = external_equipment_list
    
    # Detectar si el usuario es doctor o enfermera para mostrar vista móvil
    user_role = current_user.get_role_name().lower()
    is_medical_staff = user_role in ['doctor', 'enfermero', 'enfermera']
    
    if is_medical_staff:
        return mobile_medical_show(attention)
    
    # Vista normal para administradores y otros roles
    medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).all()
    
    # Cargar diagnósticos múltiples para cada servicio
    for service_relation in attention.attention_services:
        service_relation.diagnoses = MedicalAttentionDiagnosis.query.filter_by(
            medical_attention_service_id=service_relation.id
        ).order_by(
            MedicalAttentionDiagnosis.diagnosis_type, 
            MedicalAttentionDiagnosis.created_at
        ).all()
    
    # Actualizar automáticamente precios en 0 según la categoría actual
    if attention.location_category:
        from routes.api import get_service_category_from_location
        category_id = get_service_category_from_location(attention.location_category)
        
        # Buscar servicios con precio 0 o nulo
        services_with_zero_price = MedicalAttentionService.query.filter_by(
            medical_attention_id=id
        ).filter(
            (MedicalAttentionService.unit_price == 0) | 
            (MedicalAttentionService.unit_price.is_(None))
        ).all()
        
        if services_with_zero_price:
            for service_attention in services_with_zero_price:
                if service_attention.service:
                    new_price = service_attention.service.get_price_for_category(category_id) or service_attention.service.base_price or 0
                    if new_price > 0:  # Solo actualizar si hay un precio válido
                        # Convertir a Decimal para evitar errores de tipos
                        new_price_decimal = Decimal(str(new_price))
                        quantity_decimal = Decimal(str(service_attention.quantity))
                        service_attention.unit_price = new_price_decimal
                        service_attention.total_price = new_price_decimal * quantity_decimal
            
            if services_with_zero_price:  # Si se actualizó algo
                db.session.commit()
                # Recargar la atención para obtener los precios actualizados
                attention = MedicalAttention.query.options(
                    joinedload(MedicalAttention.additional_staff).joinedload(MedicalAttentionAdditionalStaff.staff_member),
                    joinedload(MedicalAttention.assigned_location),
                    joinedload(MedicalAttention.emergency_bag),
                ).get_or_404(id)
    
    # Calcular precios para servicios y validar servicios con horas variables
    if attention.attention_services:
        for service_relation in attention.attention_services:
            # Verificar si es servicio con horas variables
            is_variable_hours = service_relation.service and service_relation.service.multiplier_type and service_relation.service.multiplier_type.upper() == 'VARIABLE_HOURS'
            
            # Si es servicio con horas variables y tiene hora_inicio y hora_fin, recalcular precio si es necesario
            if is_variable_hours and service_relation.hora_inicio and service_relation.hora_fin:
                from models.service import ServicePrice
                from math import ceil
                
                # Obtener la categoría de servicio de la atención
                category_id = None
                if attention.assigned_location and attention.assigned_location.service_category_id:
                    category_id = attention.assigned_location.service_category_id
                elif attention.location_category:
                    category = ServiceCategory.query.filter_by(name=attention.location_category).first()
                    if category:
                        category_id = category.id
                
                if category_id:
                    service_price = ServicePrice.query.filter_by(
                        service_id=service_relation.service_id,
                        service_category_id=category_id,
                        is_active=True
                    ).first()
                    
                    if service_price and service_price.first_hour_price and service_price.additional_hour_price:
                        # Calcular tiempo transcurrido en minutos
                        time_difference = service_relation.hora_fin - service_relation.hora_inicio
                        total_minutes = int(time_difference.total_seconds() / 60)
                        
                        # Aplicar fórmula de hora variable
                        first_hour_price = float(service_price.first_hour_price)
                        additional_hour_price = float(service_price.additional_hour_price)
                        
                        if total_minutes <= 60:
                            calculated_price = first_hour_price
                        else:
                            remaining_minutes = total_minutes - 60
                            additional_hours = ceil(remaining_minutes / 60.0)
                            calculated_price = first_hour_price + (additional_hours * additional_hour_price)
                        
                        # Verificar si el precio guardado es diferente al calculado
                        current_unit_price = float(service_relation.unit_price or 0)
                        if abs(current_unit_price - calculated_price) > 0.01:  # Tolerancia de 1 centavo
                            # Actualizar precio si es diferente
                            service_relation.unit_price = Decimal(str(calculated_price))
                            service_relation.quantity = Decimal(str(total_minutes / 60.0))
                            
                            # Recalcular total con descuento
                            subtotal = Decimal(str(calculated_price))
                            discount_percentage = service_relation.discount_percentage or Decimal('0')
                            discount_amount = subtotal * (discount_percentage / Decimal('100'))
                            service_relation.discount_amount = discount_amount
                            service_relation.total_price = subtotal - discount_amount
                            
                            # Guardar cambios
                            db.session.commit()
            
            # Usar el precio guardado en la relación
            service_relation.display_price = service_relation.unit_price or 0
            # Convertir a Decimal para cálculos seguros
            if service_relation.total_price:
                service_relation.display_total = service_relation.total_price
            else:
                if is_variable_hours:
                    # Para hora variable, el unit_price ya es el total
                    service_relation.display_total = Decimal(str(service_relation.display_price))
                else:
                    price_decimal = Decimal(str(service_relation.display_price))
                    quantity_decimal = Decimal(str(service_relation.quantity))
                    service_relation.display_total = price_decimal * quantity_decimal
            

    
    # Calcular precios para fórmulas
    if attention.attention_formulas:
        for formula_relation in attention.attention_formulas:
            # Usar el precio guardado en la relación
            formula_relation.display_price = formula_relation.unit_price or 0
            # Convertir a Decimal para cálculos seguros
            if formula_relation.total_price:
                formula_relation.display_total = formula_relation.total_price
            else:
                price_decimal = Decimal(str(formula_relation.display_price))
                quantity_decimal = Decimal(str(formula_relation.quantity))
                formula_relation.display_total = price_decimal * quantity_decimal
            
            # Si no hay precio guardado, calcularlo desde los items
            if not formula_relation.display_price and formula_relation.formula:
                formula_price = Decimal('0.0')
                if formula_relation.formula.items:
                    for item in formula_relation.formula.items:
                        if item.inventory_item and item.inventory_item.sale_price:
                            item_price = Decimal(str(item.inventory_item.sale_price))
                            item_quantity = Decimal(str(item.quantity))
                            formula_price += item_price * item_quantity
                formula_relation.display_price = formula_price
                quantity_decimal = Decimal(str(formula_relation.quantity))
                formula_relation.display_total = formula_price * quantity_decimal
    
    # Calcular precios para inventario
    if attention.attention_inventory:
        for inventory_relation in attention.attention_inventory:
            # Usar el precio guardado en la relación
            inventory_relation.display_price = inventory_relation.unit_price or 0
            # Convertir a Decimal para cálculos seguros
            if inventory_relation.total_price:
                inventory_relation.display_total = inventory_relation.total_price
            else:
                price_decimal = Decimal(str(inventory_relation.display_price))
                quantity_decimal = Decimal(str(inventory_relation.quantity))
                inventory_relation.display_total = price_decimal * quantity_decimal
            
            # Si no hay precio guardado, usar el sale_price del item
            if not inventory_relation.display_price and inventory_relation.inventory_item:
                inventory_relation.display_price = inventory_relation.inventory_item.sale_price or 0
                price_decimal = Decimal(str(inventory_relation.display_price))
                quantity_decimal = Decimal(str(inventory_relation.quantity))
                inventory_relation.display_total = price_decimal * quantity_decimal
            

    
    template = render_template(    'medical_attention/show.html', 
                         attention=attention,
                         medical_staff=medical_staff)
    return html_response_no_cache(template)

@medical_attention_bp.route('/attention/<int:attention_id>/service/<int:service_relation_id>/update-quantity', methods=['POST'])
@login_required
def update_service_quantity(attention_id, service_relation_id):
    """Actualizar cantidad/horas de un servicio en una atención médica"""
    try:
        from models.medical_attention import MedicalAttentionService
        from datetime import datetime
        import json
        
        # Verificar que el usuario tenga permisos (admin, doctor, enfermera, etc.)
        # Permitir a cualquier usuario autenticado por ahora
        # if not current_user.role:
        #     return json_response_no_cache({'success': False, 'message': 'Acceso denegado'}), 403
        
        # Obtener la relación de servicio
        service_relation = MedicalAttentionService.query.filter_by(
            id=service_relation_id,
            medical_attention_id=attention_id
        ).first()
        
        if not service_relation:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Obtener datos del request
        data = request.get_json()
        quantity = data.get('quantity')
        hora_inicio_str = data.get('hora_inicio')
        hora_fin_str = data.get('hora_fin')
        
        if not quantity or float(quantity) <= 0:
            return json_response_no_cache({'success': False, 'message': 'Cantidad inválida'}), 400
        
        # NUEVA LÓGICA: Mantener cantidad=1 para servicios individuales
        # Cada servicio debe ser un registro individual para permitir múltiples ejecutores
        service_relation.quantity = 1
        
        # Actualizar horas si se proporcionaron
        if hora_inicio_str:
            try:
                service_relation.hora_inicio = datetime.fromisoformat(hora_inicio_str)
            except (ValueError, TypeError):
                pass
        
        if hora_fin_str:
            try:
                service_relation.hora_fin = datetime.fromisoformat(hora_fin_str)
            except (ValueError, TypeError):
                pass
        
        # Recalcular precio total: unit_price × 1 (cantidad fija)
        service_relation.total_price = float(service_relation.unit_price or 0) * 1
        
        # Guardar cambios
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Cantidad actualizada correctamente',
            'quantity': float(quantity),
            'total_price': float(service_relation.total_price)
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': str(e)}), 500

@medical_attention_bp.route('/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('medical_attention', 'edit')
def edit(id):
    """Editar atención médica"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        try:
            # Refrescar el objeto para obtener la versión más reciente y evitar conflictos de concurrencia
            db.session.refresh(attention)
            # Obtener datos del formulario
            patient_id = request.form.get('patient_id')
            hotel_id = request.form.get('hotel_id')
            doctor_id = request.form.get('doctor_id')
            emergency_bag_id = request.form.get('emergency_bag_id')
            no_bag_edit = request.form.get('no_bag_edit') == 'on'  # Checkbox "sin maleta"
            service_category_id = request.form.get('service_category_id')
            location_name = request.form.get('location_name')
            status = request.form.get('status')
            
            # Si está marcado "sin maleta", establecer emergency_bag_id como None
            if no_bag_edit:
                emergency_bag_id = None
            
            
            
            # Obtener servicios, fórmulas e inventario seleccionados
            selected_services = request.form.getlist('services[]')
            selected_formulas = request.form.getlist('formulas[]')
            include_laboratory = request.form.get('include_laboratory') == 'on'
            
            # Obtener reemplazos de servicios con bitácora
            service_replacements = {}
            for key, value in request.form.items():
                if key.startswith('replace_service_') and value:
                    # Formato: replace_service_123 = 456 (reemplazar servicio 123 por 456)
                    old_service_id = key.replace('replace_service_', '')
                    new_service_id = value
                    service_replacements[old_service_id] = new_service_id
            
            # Obtener precios actualizados de servicios existentes
            service_price_updates = {}
            for key, value in request.form.items():
                if key.startswith('service_price_') and value:
                    # Formato: service_price_123 = 150.00 (actualizar precio del servicio 123)
                    service_id = key.replace('service_price_', '')
                    try:
                        new_price = float(value)
                        service_price_updates[service_id] = new_price
                    except ValueError:
                        continue
            for key, value in request.form.items():
                if key.startswith('replace_service_'):
                    print(f"  {key} = {value}")
            # Debug adicional: mostrar TODOS los datos del formulario
            for key, value in request.form.items():
                print(f"  {key} = {value}")
            
            # Obtener datos del inventario
            selected_inventory_data = request.form.get('selected_inventory_data', '')
            selected_inventory = []
            if selected_inventory_data:
                try:
                    import json
                    selected_inventory = json.loads(selected_inventory_data)
                except json.JSONDecodeError:
                    selected_inventory = []
            
            # Validar campos obligatorios (emergency_bag_id solo es obligatorio si no está marcado "sin maleta")
            if not patient_id or not hotel_id or not doctor_id:
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('medical_attention.edit', id=id))
            
            if not no_bag_edit and not emergency_bag_id:
                flash('Por favor seleccione una maleta de insumos o marque "Atención sin maleta"', 'error')
                return redirect(url_for('medical_attention.edit', id=id))
            
            # Obtener información del hotel seleccionado
            hotel = Hotel.query.get(hotel_id)
            if not hotel:
                flash('Hotel no encontrado', 'error')
                return redirect(url_for('medical_attention.edit', id=id))
            
            # Obtener información de la categoría de servicio desde el hotel
            service_category = hotel.service_category
            if not service_category:
                flash('Categoría de servicio no encontrada para el hotel seleccionado', 'error')
                return redirect(url_for('medical_attention.edit', id=id))
            
            # Guardar la maleta anterior antes de actualizar
            old_emergency_bag_id = attention.emergency_bag_id
            
            # Usar no_autoflush para evitar flushes prematuros que causan conflictos de concurrencia
            with db.session.no_autoflush:
                # Actualizar la atención médica
                attention.patient_id = patient_id
                attention.doctor_id = doctor_id
                attention.emergency_bag_id = emergency_bag_id if emergency_bag_id else None
                # Siempre usar el nombre del hotel seleccionado, no el location_name del formulario
                attention.location_name = hotel.name
                attention.location_category = service_category.name
                attention.attention_type = 'hotel'
                attention.status = status or attention.status
                # Actualizar updated_at con la hora del servidor
                attention.updated_at = get_current_local_time()
            
            # Manejar liberación/asignación de maleta
            from models.inventory import EmergencyBag
            
            # Si se cambió de maleta o se quitó la maleta, liberar la anterior
            if old_emergency_bag_id and old_emergency_bag_id != attention.emergency_bag_id:
                old_bag = EmergencyBag.query.get(old_emergency_bag_id)
                if old_bag:
                    old_bag.is_occupied = False
                    old_bag.current_location = None
            
            # Si se quitó la maleta (emergency_bag_id es None), liberar la anterior
            if old_emergency_bag_id and not attention.emergency_bag_id:
                old_bag = EmergencyBag.query.get(old_emergency_bag_id)
                if old_bag:
                    old_bag.is_occupied = False
                    old_bag.current_location = None
            
            # Si se asignó una nueva maleta, marcarla como ocupada y actualizar ubicación
            if attention.emergency_bag_id and attention.emergency_bag_id != old_emergency_bag_id:
                new_bag = EmergencyBag.query.get(attention.emergency_bag_id)
                if new_bag:
                    new_bag.is_occupied = True
                    new_bag.current_location = f"Atención {attention.attention_code}"
            
            
            
            # Limpiar relaciones existentes - SOLO SERVICIOS SIN BITÁCORA
            # Preservar servicios que ya tienen bitácora (hora_inicio, hora_fin, diagnósticos)
            for service in attention.attention_services:
                # Solo eliminar servicios que NO tienen bitácora médica
                if not service.hora_inicio and not service.hora_fin:
                    db.session.delete(service)
                else:
                    # Servicio con bitácora - mantenerlo pero verificar si está en la nueva lista
                    if str(service.service_id) not in selected_services:
                        # Si el servicio ya no está seleccionado pero tiene bitácora, mantenerlo
                        # pero marcarlo como "no seleccionado" para futuras referencias
                        pass  # No hacer nada, mantener el servicio con su bitácora
            
            # Procesar reemplazos de servicios con bitácora
            replaced_service_ids = set()  # Servicios que ya fueron reemplazados
            for old_service_id, new_service_id in service_replacements.items():
                try:
                    old_service_id = int(old_service_id)
                    new_service_id = int(new_service_id)
                    # Buscar el servicio con bitácora que se va a reemplazar
                    service_to_replace = attention.attention_services.filter_by(service_id=old_service_id).first()
                    if service_to_replace and (service_to_replace.hora_inicio or service_to_replace.hora_fin):
                        # Verificar que el nuevo servicio existe
                        new_service = Service.query.get(new_service_id)
                        if new_service:
                            # Actualizar el ID del servicio manteniendo toda la bitácora
                            old_service_name = service_to_replace.service.name_es if service_to_replace.service else "Desconocido"
                            service_to_replace.service_id = new_service_id
                            
                            # Actualizar precio si es necesario
                            service_price = new_service.get_price_for_category(hotel.service_category_id) or new_service.base_price or 0
                            service_to_replace.unit_price = service_price
                            service_to_replace.total_price = service_price * service_to_replace.quantity
                            
                            # Marcar este servicio como ya procesado
                            replaced_service_ids.add(str(new_service_id))
                            flash(f'Servicio "{old_service_name}" reemplazado por "{new_service.name_es}" manteniendo la bitácora.', 'info')
                        else:
                            flash(f'Servicio de reemplazo no encontrado: {new_service_id}', 'error')
                    else:
                        flash(f'Servicio a reemplazar no encontrado o sin bitácora: {old_service_id}', 'error')
                        
                except ValueError as e:
                    flash(f'IDs de servicio inválidos: {old_service_id} -> {new_service_id}', 'error')
            # Aplicar actualizaciones de precios a servicios existentes
            for service_id, new_price in service_price_updates.items():
                try:
                    service_id_int = int(service_id)
                    # Buscar el servicio existente en la atención
                    existing_service = attention.attention_services.filter_by(service_id=service_id_int).first()
                    if existing_service:
                        old_price = existing_service.unit_price
                        existing_service.unit_price = new_price
                        # Convertir a Decimal para evitar TypeError
                        new_price_dec = Decimal(str(new_price))
                        quantity_dec = Decimal(str(existing_service.quantity))
                        existing_service.total_price = new_price_dec * quantity_dec
                except ValueError:
                    pass
            
            # Agregar servicios seleccionados que no existen o no tienen bitácora
            existing_service_ids = {str(s.service_id) for s in attention.attention_services}


            for service_id in selected_services:
                if service_id and service_id not in existing_service_ids and service_id not in replaced_service_ids:
                    service = Service.query.get(service_id)
                    if service:
                        from models.medical_attention import MedicalAttentionService
                        
                        # Obtener precio según la categoría del hotel
                        service_price = service.get_price_for_category(hotel.service_category_id) or service.base_price or 0
                        
                        attention_service = MedicalAttentionService(
                            medical_attention_id=attention.id,
                            service_id=service_id,
                            unit_price=service_price,
                            total_price=service_price,
                            created_by=current_user.id
                        )
                        db.session.add(attention_service)
            
            # Agregar fórmulas seleccionadas - LÓGICA INTELIGENTE
            # Preservar fórmulas que ya tienen bitácora
            existing_formula_ids = {str(f.formula_id) for f in attention.attention_formulas}
            for formula_id in selected_formulas:
                if formula_id and formula_id not in existing_formula_ids:
                    formula = Formula.query.get(formula_id)
                    if formula:
                        from models.medical_attention import MedicalAttentionFormula
                        
                        # Calcular precio total de la fórmula
                        formula_price = 0.0
                        if formula.items:
                            for item in formula.items:
                                if item.inventory_item and item.inventory_item.sale_price:
                                    price_dec = Decimal(str(item.inventory_item.sale_price))
                                    qty_dec = Decimal(str(item.quantity))
                                    formula_price += price_dec * qty_dec
                        
                        attention_formula = MedicalAttentionFormula(
                            medical_attention_id=attention.id,
                            formula_id=formula_id,
                            unit_price=formula_price,
                            total_price=formula_price,
                            created_by=current_user.id
                        )
                        db.session.add(attention_formula)
            
            # Actualizar colaboradores adicionales (LÓGICA INTELIGENTE - NO ELIMINAR SI NO SE ENVÍA NADA)
            additional_staff_ids = request.form.get('additional_staff_ids', '')
            
            # Actualizar colaboradores adicionales (LÓGICA INTELIGENTE)
            staff_ids = [id.strip() for id in additional_staff_ids.split(',') if id.strip()]
            
            # ELIMINAR TODOS los colaboradores existentes
            for staff in attention.additional_staff:
                db.session.delete(staff)
            
            # CREAR NUEVOS REGISTROS solo si hay staff_ids
            if staff_ids:
                for staff_id in staff_ids:
                    if staff_id:  # Solo verificar que no esté vacío
                        from models.medical_attention import MedicalAttentionAdditionalStaff
                        additional_staff = MedicalAttentionAdditionalStaff(
                            medical_attention_id=attention.id,
                            staff_member_id=int(staff_id),
                            role='Colaborador Adicional',
                            start_time=get_current_local_time(),  # Hora de inicio de la sesión
                            session_status='en_proceso'    # Estado inicial de la sesión
                        )
                        db.session.add(additional_staff)
                
            # Actualizar inventario (LÓGICA INTELIGENTE - NO DUPLICAR)
            selected_inventory_data = request.form.get('selected_inventory_data', '')
            
            if selected_inventory_data:
                try:
                    import json
                    selected_inventory = json.loads(selected_inventory_data)
                    
                    # LÓGICA INTELIGENTE: Solo eliminar items que ya no están en la nueva lista
                    existing_inventory_ids = {item.inventory_item_id for item in attention.attention_inventory}
                    new_inventory_ids = {item['id'] for item in selected_inventory}
                    
                    # Items a eliminar: los que están en existing pero no en new
                    items_to_remove = existing_inventory_ids - new_inventory_ids
                    
                    # Items a mantener/actualizar: los que están en ambos
                    items_to_update = existing_inventory_ids & new_inventory_ids
                    
                    # Items nuevos: los que están en new pero no en existing
                    items_to_add = new_inventory_ids - existing_inventory_ids
                    
                    # 1. ELIMINAR solo los items que ya no están en la nueva lista
                    for inventory_item in attention.attention_inventory:
                        if inventory_item.inventory_item_id in items_to_remove:
                            # Devolver stock a la maleta antes de eliminar - MANEJANDO MÚLTIPLES LOTES
                            try:
                                if inventory_item.notes:
                                    import re
                                    
                                    # Verificar si hay múltiples lotes (formato: "Lote LOTE_A: 1 unidades; Lote LOTE_B: 1 unidades")
                                    if ';' in inventory_item.notes:
                                        # Múltiples lotes - parsear cada uno
                                        batch_patterns = inventory_item.notes.split(';')
                                        
                                        for pattern in batch_patterns:
                                            # Buscar patrón "Lote X: Y unidades" en cada parte
                                            batch_match = re.search(r'Lote\s+([^:]+):\s*(\d+)\s*unidades', pattern.strip())
                                            if batch_match:
                                                batch_number = batch_match.group(1).strip()
                                                batch_quantity = int(batch_match.group(2))
                                                # Buscar el item en la maleta para este lote específico
                                                bag_item = EmergencyBagItem.query.filter_by(
                                                    emergency_bag_id=attention.emergency_bag_id,
                                                    inventory_item_id=inventory_item.inventory_item_id,
                                                    batch_number=batch_number
                                                ).first()
                                                
                                                if bag_item:
                                                    # Devolver la cantidad específica a este lote
                                                    bag_item.quantity += batch_quantity
                                                    bag_item.notes = f"Stock devuelto desde atención médica {attention.id} - {bag_item.notes or ''}"
                                                else:
                                                    # Si no existe el item en la maleta para este lote, crear uno nuevo
                                                    new_bag_item = EmergencyBagItem(
                                                        emergency_bag_id=attention.emergency_bag_id,
                                                        inventory_item_id=inventory_item.inventory_item_id,
                                                        quantity=batch_quantity,
                                                        batch_number=batch_number,
                                                        notes=f"Stock devuelto desde atención médica {attention.id}"
                                                    )
                                                    db.session.add(new_bag_item)
                                    else:
                                        # Un solo lote - formato tradicional
                                        # Buscar patrón "Lote X: Y unidades" o "Lote: X"
                                        batch_match = re.search(r'Lote\s+([^:]+):\s*\d+\s*unidades', inventory_item.notes)
                                        if batch_match:
                                            batch_number = batch_match.group(1).strip()
                                        else:
                                            # Si no encuentra, buscar patrón simple "Lote: X"
                                            batch_match = re.search(r'Lote:\s*([^;]+)', inventory_item.notes)
                                            if batch_match:
                                                batch_number = batch_match.group(1).strip()
                                            else:
                                                batch_number = None
                                        # Buscar el item en la maleta con el lote específico
                                        if batch_number:
                                            bag_item = EmergencyBagItem.query.filter_by(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=inventory_item.inventory_item_id,
                                                batch_number=batch_number
                                            ).first()
                                        else:
                                            # Si no hay lote específico, buscar el primero disponible
                                            bag_item = EmergencyBagItem.query.filter_by(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=inventory_item.inventory_item_id
                                            ).first()
                                        
                                        if bag_item:
                                            # Devolver la cantidad a la maleta
                                            bag_item.quantity += inventory_item.quantity
                                            bag_item.notes = f"Stock devuelto desde atención médica {attention.id} - {bag_item.notes or ''}"
                                        else:
                                            # Si no existe el item en la maleta, crear uno nuevo
                                            new_bag_item = EmergencyBagItem(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=inventory_item.inventory_item_id,
                                                quantity=inventory_item.quantity,
                                                batch_number=batch_number or 'DEVUELTO',
                                                notes=f"Stock devuelto desde atención médica {attention.id}"
                                            )
                                            db.session.add(new_bag_item)
                                else:
                                    # Si no hay notas, buscar el primer lote disponible y devolver todo allí
                                    bag_item = EmergencyBagItem.query.filter_by(
                                        emergency_bag_id=attention.emergency_bag_id,
                                        inventory_item_id=inventory_item.inventory_item_id
                                    ).first()
                                    
                                    if bag_item:
                                        bag_item.quantity += inventory_item.quantity
                                        bag_item.notes = f"Stock devuelto desde atención médica {attention.id} - {bag_item.notes or ''}"
                                    else:
                                        new_bag_item = EmergencyBagItem(
                                            emergency_bag_id=attention.emergency_bag_id,
                                            inventory_item_id=inventory_item.inventory_item_id,
                                            quantity=inventory_item.quantity,
                                            batch_number='DEVUELTO',
                                            notes=f"Stock devuelto desde atención médica {attention.id}"
                                        )
                                        db.session.add(new_bag_item)
                            except Exception as e:
                                pass
                            db.session.delete(inventory_item)
                    
                    # 2. ACTUALIZAR items existentes (cambiar cantidad si es necesario)
                    for item in selected_inventory:
                        if item['id'] in items_to_update:
                            existing_item = next(
                                (inv for inv in attention.attention_inventory if inv.inventory_item_id == item['id']), 
                                None
                            )
                            if existing_item and existing_item.quantity != item['quantity']:
                                # Calcular la diferencia de cantidad
                                quantity_difference = item['quantity'] - existing_item.quantity
                                
                                # Inicializar batches al inicio para evitar errores de referencia
                                batches = item.get('batches', [])
                                
                                if quantity_difference > 0:
                                    # Se está agregando más cantidad - descontar de la maleta
                                    if batches:
                                        # Procesar lotes específicos
                                        total_deducted = 0
                                        for batch in batches:
                                            batch_quantity = batch.get('quantity', 0)
                                            batch_number = batch.get('batch_number')
                                            if batch_quantity > 0:
                                                deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                                    medical_attention_id=attention.id,
                                                    inventory_item_id=item['id'],
                                                    quantity_requested=batch_quantity,
                                                    batch_number=batch_number
                                                )
                                                if not deduct_result['success']:
                                                    flash(f'Error con {existing_item.inventory_item.name} (lote {batch_number}): {deduct_result["message"]}', 'error')
                                                    continue
                                                total_deducted += batch_quantity
                                        
                                        # Verificar que se descontó la cantidad total
                                        if total_deducted != quantity_difference:
                                            flash(f'Error: No se pudo descontar la cantidad completa para {existing_item.inventory_item.name}', 'error')
                                            continue
                                    else:
                                        # Sin lotes específicos
                                        batch_number = item.get('batch_number')
                                        deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                            medical_attention_id=attention.id,
                                            inventory_item_id=item['id'],
                                            quantity_requested=quantity_difference,
                                            batch_number=batch_number
                                        )
                                        
                                        if not deduct_result['success']:
                                            flash(f'Error con {existing_item.inventory_item.name}: {deduct_result["message"]}', 'error')
                                            continue
                                
                                elif quantity_difference < 0:
                                    # Se está reduciendo cantidad - devolver stock a la maleta
                                    return_quantity = abs(quantity_difference)
                                    try:
                                        # Extraer información del lote desde las notas del item existente
                                        batch_number = None
                                        if existing_item.notes:
                                            # Buscar patrón "Lote X: Y unidades" o "Lote: X"
                                            import re
                                            # Primero intentar con el patrón completo "Lote X: Y unidades"
                                            batch_match = re.search(r'Lote\s+([^:]+):\s*\d+\s*unidades', existing_item.notes)
                                            if batch_match:
                                                batch_number = batch_match.group(1).strip()
                                            else:
                                                # Si no encuentra, buscar patrón simple "Lote: X"
                                                batch_match = re.search(r'Lote:\s*([^;]+)', existing_item.notes)
                                                if batch_match:
                                                    batch_number = batch_match.group(1).strip()
                                        # Buscar el item en la maleta con el lote específico
                                        if batch_number:
                                            bag_item = EmergencyBagItem.query.filter_by(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=item['id'],
                                                batch_number=batch_number
                                            ).first()
                                        else:
                                            # Si no hay lote específico, buscar el primero disponible
                                            bag_item = EmergencyBagItem.query.filter_by(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=item['id']
                                            ).first()
                                        
                                        if bag_item:
                                            bag_item.quantity += return_quantity
                                            bag_item.notes = f"Stock devuelto desde actualización atención médica {attention.id} - {bag_item.notes or ''}"
                                        else:
                                            # Si no existe el item en la maleta, crear uno nuevo
                                            new_bag_item = EmergencyBagItem(
                                                emergency_bag_id=attention.emergency_bag_id,
                                                inventory_item_id=item['id'],
                                                quantity=return_quantity,
                                                batch_number=batch_number or 'DEVUELTO',
                                                notes=f"Stock devuelto desde actualización atención médica {attention.id}"
                                            )
                                            db.session.add(new_bag_item)
                                    except Exception as e:
                                        pass
                                
                                # Actualizar la cantidad y precio
                                existing_item.quantity = item['quantity']
                                price_dec = Decimal(str(existing_item.unit_price or 0))
                                qty_dec = Decimal(str(item['quantity']))
                                existing_item.total_price = price_dec * qty_dec
                                
                                # Actualizar notas con información de lotes si está disponible
                                if batches:
                                    # Cuando hay múltiples lotes, crear un registro por cada lote
                                    # Primero, eliminar el registro existente y crear uno por cada lote
                                    batch_notes_list = []
                                    for batch in batches:
                                        if batch.get('quantity', 0) > 0:
                                            batch_notes_list.append(f"Lote: {batch.get('batch_number')}")
                                    # Para mantener compatibilidad, guardar todos los lotes en el campo notes
                                    # pero usar el formato consistente
                                    existing_item.notes = "; ".join(batch_notes_list) if batch_notes_list else None
                                else:
                                    batch_number = item.get('batch_number')
                                    existing_item.notes = f"Lote: {batch_number}" if batch_number else None
                    
                    # 3. AGREGAR items nuevos
                    for item in selected_inventory:
                        if item['id'] in items_to_add:
                            if item.get('id') and item.get('quantity'):
                                from models.medical_attention import MedicalAttentionInventory
                                
                                inventory_item = InventoryItem.query.get(item['id'])
                                if inventory_item:
                                    # Descontar stock de la maleta antes de agregar a la atención
                                    # Manejar múltiples lotes si están disponibles
                                    batches = item.get('batches', [])
                                    if batches:
                                        # Si hay lotes específicos, procesar cada uno
                                        total_deducted = 0
                                        for batch in batches:
                                            batch_quantity = batch.get('quantity', 0)
                                            batch_number = batch.get('batch_number')
                                            if batch_quantity > 0:
                                                deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                                    medical_attention_id=attention.id,
                                                    inventory_item_id=item['id'],
                                                    quantity_requested=batch_quantity,
                                                    batch_number=batch_number
                                                )
                                                if not deduct_result['success']:
                                                    flash(f'Error con {inventory_item.name} (lote {batch_number}): {deduct_result["message"]}', 'error')
                                                    continue
                                                total_deducted += batch_quantity
                                        
                                        # Verificar que se descontó la cantidad total
                                        if total_deducted != item['quantity']:
                                            flash(f'Error: No se pudo descontar la cantidad completa para {inventory_item.name}', 'error')
                                            continue
                                    else:
                                        # Si no hay lotes específicos, usar el método original
                                        batch_number = item.get('batch_number')
                                        deduct_result = EmergencyBagItem.deduct_stock_for_medical_attention(
                                            medical_attention_id=attention.id,
                                            inventory_item_id=item['id'],
                                            quantity_requested=item['quantity'],
                                            batch_number=batch_number
                                        )
                                        
                                        if not deduct_result['success']:
                                            flash(f'Error con {inventory_item.name}: {deduct_result["message"]}', 'error')
                                            continue
                                    
                                    # Crear un registro por cada lote específico
                                    if batches:
                                        for batch in batches:
                                            batch_quantity = batch.get('quantity', 0)
                                            batch_number = batch.get('batch_number')
                                            if batch_quantity > 0:
                                                batch_unit_price = inventory_item.sale_price or 0
                                                batch_unit_dec = Decimal(str(batch_unit_price))
                                                batch_qty_dec = Decimal(str(batch_quantity))
                                                batch_total_price = batch_unit_dec * batch_qty_dec
                                                
                                                attention_inventory = MedicalAttentionInventory(
                                                    medical_attention_id=attention.id,
                                                    inventory_item_id=item['id'],
                                                    quantity=batch_quantity,
                                                    unit_price=batch_unit_price,
                                                    total_price=batch_total_price,
                                                    notes=f"Lote: {batch_number}",
                                                    created_by=current_user.id
                                                )
                                                db.session.add(attention_inventory)
                                    else:
                                        # Sin lotes específicos, crear un solo registro
                                        notes = f"Lote: {batch_number}" if batch_number else None
                                        
                                        attention_inventory = MedicalAttentionInventory(
                                            medical_attention_id=attention.id,
                                            inventory_item_id=item['id'],
                                            quantity=item['quantity'],
                                            unit_price=inventory_item.sale_price or 0,
                                            total_price=Decimal(str(inventory_item.sale_price or 0)) * Decimal(str(item['quantity'])),
                                            notes=notes,
                                            created_by=current_user.id
                                        )
                                        db.session.add(attention_inventory)
                                else:
                                    flash(f'Item de inventario no encontrado: {item["id"]}', 'error')
                            else:
                                flash(f'Item de inventario inválido: {item}', 'error')
                except json.JSONDecodeError as e:
                    flash('Error al procesar datos del inventario', 'error')
            
            # Guardar cambios
            db.session.commit()
            
            # Contar servicios con bitácora preservados
            services_with_log = sum(1 for s in attention.attention_services if s.hora_inicio or s.hora_fin)
            if services_with_log > 0:
                flash(f'Atención médica actualizada exitosamente. Se preservó la bitácora de {services_with_log} servicio(s) ya atendido(s).', 'success')
            else:
                flash('Atención médica actualizada exitosamente', 'success')
            return redirect(url_for('medical_attention.show', id=id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar la atención médica: {str(e)}', 'error')
            return redirect(url_for('medical_attention.edit', id=id))
    
    # GET: Mostrar formulario de edición
    patients = Patient.query.filter_by(is_active=True).order_by(Patient.first_name).all()
    medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).all()
    
    # Obtener categorías con hoteles activos
    # Usar joinedload para cargar hoteles de una vez y evitar problemas de relación
    from sqlalchemy.orm import joinedload
    service_categories = ServiceCategory.query.options(
        joinedload(ServiceCategory.hotels)
    ).filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    # Filtrar hoteles activos para cada categoría usando la relación backref
    # No modificar la relación, solo crear una propiedad dinámica con hoteles filtrados
    for category in service_categories:
        # Usar la relación backref pero filtrar solo activos
        active_hotels = [h for h in category.hotels if h.is_active]
        # Ordenar por nombre
        active_hotels.sort(key=lambda x: x.name)
        # Asignar como atributo dinámico sin tocar la relación
        object.__setattr__(category, '_active_hotels', active_hotels)
        # También mantener 'hotels' para compatibilidad con templates
        object.__setattr__(category, 'hotels', active_hotels)
    
    # Hacer rollback para limpiar cualquier cambio detectado por SQLAlchemy
    # Esto es seguro porque solo estamos leyendo datos, no modificándolos
    db.session.rollback()
    
    # Obtener servicios con precios por categoría
    services = Service.query.filter_by(is_active=True).order_by(Service.name_es).all()
    
    # Para cada servicio, agregar precios por categoría
    for service in services:
        service.prices_by_category = {}
        for category in service_categories:
            price_obj = service.get_price_for_category(category.id)
            if price_obj:
                service.prices_by_category[category.id] = price_obj
            else:
                service.prices_by_category[category.id] = 0.0
    
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).all()
    
    # Para cada fórmula, calcular el precio total basado en sus items
    for formula in formulas:
        formula.total_price = 0.0
        if formula.items:
            for item in formula.items:
                if item.inventory_item and item.inventory_item.sale_price:
                    formula.total_price += float(item.inventory_item.sale_price) * item.quantity
    
    # Preparar datos de la atención para el formulario
    # Marcar servicios ya seleccionados
    selected_service_ids = {service.service_id for service in attention.attention_services}
    for service in services:
        service.is_selected = service.id in selected_service_ids
    
    # Marcar fórmulas ya seleccionadas
    selected_formula_ids = {formula.formula_id for formula in attention.attention_formulas}
    for formula in formulas:
        formula.is_selected = formula.id in selected_formula_ids
    
    # Preparar datos del inventario ya seleccionado
    selected_inventory = []
    for inventory_relation in attention.attention_inventory:
        if inventory_relation.inventory_item:
            selected_inventory.append({
                'id': inventory_relation.inventory_item_id,
                'name': inventory_relation.inventory_item.name,
                'description': inventory_relation.inventory_item.description,
                'quantity': inventory_relation.quantity,
                'sale_price': inventory_relation.unit_price or inventory_relation.inventory_item.sale_price or 0,
                'current_stock': inventory_relation.inventory_item.current_stock
            })
    
    # Preparar datos del personal médico para JavaScript (serializable)
    medical_staff_data = []
    for staff in medical_staff:
        medical_staff_data.append({
            'id': staff.id,
            'first_name': staff.first_name,
            'last_name': staff.last_name,
            'specialty': staff.specialty if hasattr(staff, 'specialty') else None,
            'email': staff.email if hasattr(staff, 'email') else None
        })
    
    # Obtener maletas disponibles
    from models.inventory import EmergencyBag
    emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
    
    template = render_template('medical_attention/edit.html', 
                         attention=attention,
                         patients=patients,
                         medical_staff=medical_staff,
                         medical_staff_data=medical_staff_data,
                         service_categories=service_categories,
                         services=services,
                         formulas=formulas,
                         selected_inventory=selected_inventory,
                         emergency_bags=emergency_bags)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/complete', methods=['POST'])
@login_required
def complete(id):
    """Verificar una atención médica (antes: completar)"""
    attention = MedicalAttention.query.get_or_404(id)
    
    # Verificar permisos - solo admin, general y doctor pueden verificar
    can_verify = False
    if current_user.role and ('admin' in current_user.role.name.lower() or 'general' in current_user.role.name.lower() or 'doctor' in current_user.role.name.lower()):
        can_verify = True
    
    if not can_verify:
        flash('No tienes permisos para verificar atenciones médicas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    # Solo se pueden verificar atenciones en proceso
    if attention.status.upper() != 'EN_PROCESO':
        flash('Solo se pueden verificar atenciones en proceso', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    try:
        # Actualizar estado de la atención médica a "verificado"
        attention.status = 'verificado'
        attention.end_datetime = get_current_local_time()
        attention.calculate_duration()
        
        # Liberar la maleta si estaba asignada
        if attention.emergency_bag_id:
            from models.inventory import EmergencyBag
            emergency_bag = EmergencyBag.query.get(attention.emergency_bag_id)
            if emergency_bag:
                emergency_bag.is_occupied = False
                emergency_bag.current_location = None
        
        db.session.commit()
        flash('Atención médica marcada como verificada exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al verificar la atención médica: {str(e)}', 'error')
    
    return redirect(url_for('medical_attention.show', id=id))

@medical_attention_bp.route('/<int:id>/mark-for-billing', methods=['POST'])
@login_required
def mark_for_billing(id):
    """Marcar atención médica como por facturar (después del descargo de inventario)"""
    attention = MedicalAttention.query.get_or_404(id)
    
    # Verificar permisos - solo admin y personal de bodega pueden marcar por facturar
    can_mark_billing = False
    if current_user.role and ('admin' in current_user.role.name.lower() or 'bodega' in current_user.role.name.lower()):
        can_mark_billing = True
    
    if not can_mark_billing:
        flash('No tienes permisos para marcar atenciones como por facturar', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    # Solo se pueden marcar atenciones verificadas
    if attention.status.lower() != 'verificado':
        flash('Solo se pueden marcar por facturar atenciones verificadas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    try:
        # Actualizar estado de la atención médica a "por_facturar"
        attention.status = 'por_facturar'
        db.session.commit()
        flash('Atención médica marcada como por facturar exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al marcar la atención como por facturar: {str(e)}', 'error')
    
    return redirect(url_for('medical_attention.show', id=id))

@medical_attention_bp.route('/<int:id>/mark-billed', methods=['POST'])
@login_required
def mark_billed(id):
    """Marcar atención médica como facturada"""
    attention = MedicalAttention.query.get_or_404(id)
    
    # Verificar permisos - solo admin y contabilidad pueden marcar como facturada
    can_mark_billed = False
    if current_user.role and ('admin' in current_user.role.name.lower() or 'contabilidad' in current_user.role.name.lower()):
        can_mark_billed = True
    
    if not can_mark_billed:
        flash('No tienes permisos para marcar atenciones como facturadas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    # Solo se pueden marcar atenciones por facturar
    if attention.status.lower() != 'por_facturar':
        flash('Solo se pueden marcar como facturadas atenciones por facturar', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    try:
        # Actualizar estado de la atención médica a "facturada"
        attention.status = 'facturada'
        db.session.commit()
        flash('Atención médica marcada como facturada exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al marcar la atención como facturada: {str(e)}', 'error')
    
    return redirect(url_for('medical_attention.show', id=id))

@medical_attention_bp.route('/<int:id>/cancel', methods=['POST'])
@login_required
def cancel(id):
    """Anular una atención médica (solo admin, solo si está en_proceso)"""
    attention = MedicalAttention.query.get_or_404(id)
    
    # Verificar permisos - solo admin y general pueden anular
    can_cancel = False
    if current_user.role and ('admin' in current_user.role.name.lower() or 'general' in current_user.role.name.lower()):
        can_cancel = True
    
    if not can_cancel:
        flash('No tienes permisos para anular atenciones médicas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    # Solo se pueden anular atenciones en proceso
    if attention.status.upper() != 'EN_PROCESO':
        flash('Solo se pueden anular atenciones en proceso', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    try:
        # Cambiar estado a 'anulado' (NO se devuelven insumos, NO se borran datos)
        attention.status = 'anulado'
        db.session.commit()
        flash('Atención médica anulada exitosamente. Los datos se mantienen intactos para referencia.', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al anular la atención médica: {str(e)}', 'error')
    
    return redirect(url_for('medical_attention.show', id=id))

@medical_attention_bp.route('/<int:id>/activate', methods=['POST'])
@login_required
def activate(id):
    """Activar una atención médica anulada (solo admin/general, solo si está anulado)"""
    attention = MedicalAttention.query.get_or_404(id)
    
    # Verificar permisos - solo admin y general pueden activar
    can_activate = False
    if current_user.role and ('admin' in current_user.role.name.lower() or 'general' in current_user.role.name.lower()):
        can_activate = True
    
    if not can_activate:
        flash('No tienes permisos para activar atenciones médicas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    # Solo se pueden activar atenciones anuladas
    if attention.status.upper() != 'ANULADO':
        flash('Solo se pueden activar atenciones anuladas', 'error')
        return redirect(url_for('medical_attention.show', id=id))
    
    try:
        # Cambiar estado a 'en_proceso' (NO se devuelven insumos, NO se borran datos)
        attention.status = 'en_proceso'
        db.session.commit()
        flash('Atención médica activada exitosamente. Puede continuar trabajando con la atención.', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al activar la atención médica: {str(e)}', 'error')
    
    return redirect(url_for('medical_attention.show', id=id))

# API Routes para AJAX

# NOTA: Las siguientes funciones están comentadas porque la clase BitacoraEntry no está definida
# Si se necesita esta funcionalidad, hay que crear el modelo BitacoraEntry primero

# @medical_attention_bp.route('/api/<int:id>/bitacora', methods=['POST'])
# @login_required
# def add_bitacora_entry(id):
#     """Agregar entrada a la bitácora"""
#     try:
#         medical_staff_id = request.form.get('medical_staff_id')
#         role_in_attention = request.form.get('role_in_attention')
#         activities_performed = request.form.get('activities_performed')
#         observations = request.form.get('observations')
#         
#         if not all([medical_staff_id, role_in_attention]):
#             return json_response_no_cache({'success': False, 'message': 'Campos obligatorios incompletos'})
#         
#         # Crear entrada de bitácora
#         bitacora_entry = BitacoraEntry(
#             medical_attention_id=id,
#             medical_staff_id=medical_staff_id,
#             role_in_attention=role_in_attention,
#             start_time=get_current_local_time(),
#             activities_performed=activities_performed,
#             observations=observations
#         )
#         
#         db.session.add(bitacora_entry)
#         db.session.commit()
#         
#         return json_response_no_cache({'success': True, 'message': 'Actividad registrada exitosamente'})
#         
#     except Exception as e:
#         db.session.rollback()
#         return json_response_no_cache({'success': False, 'message': str(e)})

# @medical_attention_bp.route('/api/bitacora/<int:entry_id>/end', methods=['POST'])
# @login_required
# def end_bitacora_entry(entry_id):
#     """Finalizar una entrada de bitácora"""
#     try:
#         entry = BitacoraEntry.query.get_or_404(entry_id)
#         entry.end_time = get_current_local_time()
#         
#         db.session.commit()
#         return json_response_no_cache({'success': True, 'message': 'Actividad finalizada exitosamente'})
#         
#     except Exception as e:
#         db.session.rollback()
#         return json_response_no_cache({'success': False, 'message': str(e)})

@medical_attention_bp.route('/api/service_categories/<int:category_id>/hotels')
@login_required
def get_hotels_by_category(category_id):
    """Obtener hoteles por categoría de servicio"""
    try:
        hotels = Hotel.query.filter_by(service_category_id=category_id, is_active=True).all()
        hotels_data = [hotel.to_dict() for hotel in hotels]
        
        return json_response_no_cache({
            'success': True,
            'hotels': hotels_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'hotels': []
        })

@medical_attention_bp.route('/test-api-search')
@login_required
def test_api_search():
    """Ruta de prueba para la API de búsqueda"""
    try:
        query = request.args.get('q', 'molar')
        attention_id = request.args.get('attention_id', 74, type=int)
        # Obtener la atención médica y su maleta asignada
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.emergency_bag_id:
            return json_response_no_cache({'success': False, 'message': 'No hay maleta asignada', 'items': []})
        
        # Obtener los medicamentos disponibles en la maleta
        from models.inventory import EmergencyBagItem
        
        bag_items = EmergencyBagItem.query.filter_by(
            emergency_bag_id=attention.emergency_bag_id
        ).all()
        
        # Crear lista de IDs de medicamentos en la maleta
        bag_item_ids = [item.inventory_item_id for item in bag_items]
        
        if not bag_item_ids:
            return json_response_no_cache({'success': True, 'message': 'La maleta no tiene insumos médicos', 'items': []})
        
        # Buscar solo medicamentos que están en la maleta
        items = InventoryItem.query.filter(
            InventoryItem.id.in_(bag_item_ids),
            db.or_(
                InventoryItem.name.ilike(f'%{query}%'),
                InventoryItem.item_code.ilike(f'%{query}%')
            )
        ).all()
        
        # Preparar datos de respuesta
        items_data = []
        for item in items:
            # Obtener cantidad disponible en la maleta
            bag_item = next((bag_item for bag_item in bag_items if bag_item.inventory_item_id == item.id), None)
            available_quantity = bag_item.quantity if bag_item else 0
            
            items_data.append({
                'id': item.id,
                'name': item.name,
                'item_code': item.item_code,
                'current_stock': available_quantity,  # Cantidad en la maleta
                'sale_price': float(item.sale_price) if item.sale_price else 0.0,
                'unit_measure': item.unit_measure,
                'bag_quantity': available_quantity
            })
        return json_response_no_cache({
            'success': True,
            'items': items_data,
            'bag_info': {
                'bag_id': attention.emergency_bag_id,
                'bag_name': attention.emergency_bag.name if attention.emergency_bag else 'Maleta de insumos desconocida'
            }
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'error': str(e)
        })

@medical_attention_bp.route('/api/inventory/search')
@login_required
def search_inventory():
    """Buscar en inventario - FILTRADO POR MALETA DE INSUMOS"""
    try:
        query = request.args.get('q', '')
        attention_id = request.args.get('attention_id', type=int)
        
        if len(query) < 2:  # Cambiado de 3 a 2 caracteres
            return json_response_no_cache({'success': False, 'message': 'Búsqueda muy corta', 'items': []})
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido', 'items': []})
        
        # Obtener la atención médica y su maleta asignada
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.emergency_bag_id:
            return json_response_no_cache({'success': False, 'message': 'No hay maleta de insumos asignada a esta atención', 'items': []})
        
        # Obtener los medicamentos disponibles en la maleta
        # IMPORTANTE: Filtrar solo items con cantidad > 0
        from models.inventory import EmergencyBagItem
        
        bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == attention.emergency_bag_id,
            EmergencyBagItem.quantity > 0  # Solo items con stock disponible
        ).all()
        
        # Crear lista de IDs de medicamentos en la maleta con stock disponible
        bag_item_ids = [item.inventory_item_id for item in bag_items]
        
        if not bag_item_ids:
            return json_response_no_cache({'success': True, 'message': 'La maleta no tiene insumos médicos con stock disponible', 'items': []})
        
        # Obtener categoría de equipos para excluirla
        from models.catalog_admin import CatalogAdmin
        equipment_category = CatalogAdmin.query.filter_by(
            catalog_type='category',
            code='EQU',
            is_active=True
        ).first()
        
        # Buscar solo medicamentos/consumibles que están en la maleta (excluir equipos)
        items_query = InventoryItem.query.filter(
            InventoryItem.id.in_(bag_item_ids),
            db.or_(
                InventoryItem.name.ilike(f'%{query}%'),
                InventoryItem.item_code.ilike(f'%{query}%')
            )
        ).filter_by(is_active=True)
        
        # Excluir equipos si existe la categoría
        if equipment_category:
            items_query = items_query.filter(InventoryItem.category_id != equipment_category.id)
        
        items = items_query.limit(10).all()
        
        items_data = []
        for item in items:
            # Obtener TODAS las cantidades disponibles en la maleta para este producto
            # (puede haber múltiples registros con diferentes lotes)
            product_bag_items = [bi for bi in bag_items if bi.inventory_item_id == item.id]
            available_quantity = sum(bi.quantity for bi in product_bag_items)
            
            # Solo mostrar el producto si tiene stock disponible (ya debería estar filtrado, pero por seguridad)
            if available_quantity > 0:
                items_data.append({
                    'id': item.id,
                    'name': item.name,
                    'description': item.description,
                    'current_stock': available_quantity,  # Stock total disponible en la maleta
                    'sale_price': float(item.sale_price) if item.sale_price else 0.0,
                    'unit_cost': float(item.sale_price) if item.sale_price else 0.0,  # Usar sale_price como unit_cost
                    'unit_measure': item.unit_measure,
                    'bag_quantity': available_quantity,  # Cantidad específica en la maleta
                    'bag_info': f'Disponible en maleta: {available_quantity} unidades'
                })
        
        return json_response_no_cache({
            'success': True,
            'items': items_data,
            'bag_info': {
                'bag_id': attention.emergency_bag_id,
                'bag_name': attention.emergency_bag.name if attention.emergency_bag else 'Maleta de insumos desconocida'
            }
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'items': []
        })

@medical_attention_bp.route('/api/inventory/batches/<int:product_id>')
@login_required
def get_inventory_batches(product_id):
    """Obtener lotes disponibles de un producto - FILTRADO POR MALETA DE INSUMOS"""
    try:
        attention_id = request.args.get('attention_id', type=int)
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido', 'batches': []})
        
        # Obtener la atención médica y su maleta asignada
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.emergency_bag_id:
            return json_response_no_cache({'success': False, 'message': 'No hay maleta de insumos asignada a esta atención', 'batches': []})
        
        # Verificar que el producto esté en la maleta
        from models.inventory import EmergencyBagItem
        
        bag_item = EmergencyBagItem.query.filter_by(
            emergency_bag_id=attention.emergency_bag_id,
            inventory_item_id=product_id
        ).first()
        
        if not bag_item:
            return json_response_no_cache({'success': False, 'message': 'El producto no está disponible en la maleta asignada', 'batches': []})
        
        # Obtener el producto
        product = InventoryItem.query.get_or_404(product_id)
        
        # Obtener los lotes reales guardados en la maleta
        from models.inventory import EmergencyBagItem
        
        # Buscar todos los EmergencyBagItem de este producto en la maleta
        # IMPORTANTE: Filtrar solo items con cantidad > 0
        bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == attention.emergency_bag_id,
            EmergencyBagItem.inventory_item_id == product_id,
            EmergencyBagItem.quantity > 0  # Solo items con stock disponible
        ).all()
        
        if not bag_items:
            return json_response_no_cache({'success': False, 'message': 'El producto no está disponible en la maleta asignada o no tiene stock disponible', 'batches': []})
        
        # Agrupar por lote
        batch_groups = {}
        for bag_item in bag_items:
            batch_number = bag_item.batch_number or 'SIN_LOTE'
            if batch_number not in batch_groups:
                batch_groups[batch_number] = {
                    'batch_number': batch_number,
                    'quantity': 0,
                    'bag_items': []
                }
            batch_groups[batch_number]['quantity'] += bag_item.quantity
            batch_groups[batch_number]['bag_items'].append(bag_item)
        
        # Obtener información adicional de los lotes desde los movimientos de ingreso
        from models.inventory import InventoryMovement
        
        available_batches = []
        for batch_number, batch_data in batch_groups.items():
            # Buscar información del lote en los movimientos de ingreso
            movement = InventoryMovement.query.filter(
                InventoryMovement.inventory_item_id == product_id,
                InventoryMovement.movement_type == 'ingreso',
                InventoryMovement.batch_number == batch_number
            ).order_by(InventoryMovement.movement_date.desc()).first()
            
            available_batches.append({
                'id': f'batch_{product_id}_{batch_number}',
                'batch_number': batch_number,
                'quantity': batch_data['quantity'],  # Cantidad real en la maleta
                'expiration_date': movement.expiry_date.strftime('%Y-%m-%d') if movement and movement.expiry_date else 'Sin fecha',
                'supplier': movement.provider if movement else 'Sin proveedor',
                'manufacturer': movement.manufacturer if movement else 'Sin fabricante'
            })
        
        # Ordenar por fecha de vencimiento (FIFO)
        available_batches.sort(key=lambda x: x['expiration_date'] if x['expiration_date'] != 'Sin fecha' else '9999-12-31')
        
        return json_response_no_cache({
            'success': True,
            'batches': available_batches,
            'product': {
                'id': product.id,
                'name': product.name,
                'item_code': product.item_code,
                'current_stock': sum(batch_data['quantity'] for batch_data in batch_groups.values())  # Stock total en la maleta
            },
            'bag_info': {
                'bag_id': attention.emergency_bag_id,
                'bag_name': attention.emergency_bag.name if attention.emergency_bag else 'Maleta de insumos desconocida'
            }
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'error': str(e),
            'batches': []
        })

@medical_attention_bp.route('/test-inventory-search')
def test_inventory_search():
    """RUTA DE PRUEBA SIMPLE - Buscar en inventario sin autenticación"""
    try:
        query = request.args.get('q', '')
        if len(query) < 2:
            return json_response_no_cache({'success': False, 'message': 'Búsqueda muy corta', 'items': []})
        
        # Buscar por nombre o descripción
        items = InventoryItem.query.filter(
            db.or_(
                InventoryItem.name.ilike(f'%{query}%'),
                InventoryItem.description.ilike(f'%{query}%')
            )
        ).filter_by(is_active=True).limit(10).all()
        
        items_data = []
        for item in items:
            items_data.append({
                'id': item.id,
                'name': item.name,
                'description': item.description,
                'current_stock': item.current_stock,
                'sale_price': float(item.sale_price) if item.sale_price else 0.0
            })
        
        return json_response_no_cache({
            'success': True,
            'items': items_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'items': []
        })

@medical_attention_bp.route('/test-inventory-batches/<int:item_id>')
def test_inventory_batches(item_id):
    """RUTA DE PRUEBA SIMPLE - Obtener lotes de inventario sin autenticación"""
    try:
        from models.inventory import InventoryMovement
        
        # Verificar que el producto existe
        item = InventoryItem.query.get_or_404(item_id)
        
        # Obtener movimientos de ingreso
        ingress_movements = InventoryMovement.query.filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type == 'ingreso'
        ).order_by(InventoryMovement.movement_date.desc()).all()
        
        # Calcular stock disponible por lote
        batch_stock = {}
        for movement in ingress_movements:
            batch_number = movement.batch_number or 'SIN_LOTE'
            if batch_number not in batch_stock:
                batch_stock[batch_number] = {
                    'batch_number': batch_number,
                    'manufacturer': movement.manufacturer or 'No especificado',
                    'expiry_date': movement.expiry_date.strftime('%d/%m/%Y') if movement.expiry_date else 'No especificado',
                    'unit_cost': float(movement.unit_price) if movement.unit_price else 0.0,
                    'available_quantity': 0
                }
            
            # Sumar cantidad de ingreso
            batch_stock[batch_number]['available_quantity'] += movement.quantity
        
        # Restar egresos por lote
        egress_movements = InventoryMovement.query.filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type == 'egreso'
        ).all()
        
        for movement in egress_movements:
            batch_number = movement.batch_number or 'SIN_LOTE'
            if batch_number in batch_stock:
                batch_stock[batch_number]['available_quantity'] -= movement.quantity
        
        # Filtrar solo lotes con stock disponible
        available_batches = []
        for batch_data in batch_stock.values():
            if batch_data['available_quantity'] > 0:
                available_batches.append(batch_data)
        
        # Ordenar por fecha de vencimiento (FIFO)
        available_batches.sort(key=lambda x: x['expiry_date'] if x['expiry_date'] != 'No especificado' else '9999-12-31')
        
        return json_response_no_cache({
            'success': True,
            'item': {
                'id': item.id,
                'name': item.name,
                'item_code': item.item_code,
                'unit_measure': item.unit_measure
            },
            'batches': available_batches
        })
        
    except Exception as e:
        return json_response_no_cache({'success': False, 'error': str(e)})

# Rutas adicionales para gestión de servicios y fórmulas

@medical_attention_bp.route('/<int:id>/services', methods=['GET', 'POST'])
@login_required
def manage_services(id):
    """Gestionar servicios de una atención médica"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        # Lógica para agregar/quitar servicios
        pass
    
    services = Service.query.filter_by(is_active=True).order_by(Service.name_es).all()
    template = render_template(    'medical_attention/services.html', attention=attention, services=services)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/formulas', methods=['GET', 'POST'])
@login_required
def manage_formulas(id):
    """Gestionar fórmulas de una atención médica"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        # Lógica para agregar/quitar fórmulas
        pass
    
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).all()
    template = render_template(    'medical_attention/formulas.html', attention=attention, formulas=formulas)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/inventory', methods=['GET', 'POST'])
@login_required
def manage_inventory(id):
    """Gestionar inventario de una atención médica"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        # Lógica para agregar/quitar items de inventario
        pass
    
    template = render_template(    'medical_attention/inventory.html', attention=attention)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/laboratory', methods=['GET', 'POST'])
@login_required
def manage_laboratory(id):
    """Gestionar servicios de laboratorio de una atención médica"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        # Lógica para crear cotizaciones de laboratorio
        pass
    
    template = render_template(    'medical_attention/laboratory.html', attention=attention)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/additional-staff', methods=['GET'])
@login_required
@require_permission('medical_attention', 'edit')
def get_additional_staff(id):
    """Obtener personal adicional de una atención médica"""
    try:
        attention = MedicalAttention.query.get_or_404(id)
        
        # Obtener personal adicional
        additional_staff = MedicalAttentionAdditionalStaff.query.filter_by(
            medical_attention_id=attention.id
        ).all()
        
        staff_data = []
        for staff in additional_staff:
            staff_data.append({
                'id': staff.id,
                'staff_member_id': staff.staff_member_id,
                'role': staff.role,
                'notes': staff.notes
            })
        
        return json_response_no_cache({
            'success': True,
            'additional_staff': staff_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'additional_staff': []
        })

@medical_attention_bp.route('/<int:id>/staff-sessions', methods=['GET', 'POST'])
@login_required
@require_permission('medical_attention', 'edit')
def manage_staff_sessions(id):
    """Gestionar sesiones de trabajo del personal médico"""
    attention = MedicalAttention.query.get_or_404(id)
    
    if request.method == 'POST':
        try:
            action = request.form.get('action')
            session_id = request.form.get('session_id')
            
            if action == 'start_session':
                # Iniciar nueva sesión
                staff_member_id = request.form.get('staff_member_id')
                role = request.form.get('role', 'Colaborador Adicional')
                
                from models.medical_attention import MedicalAttentionAdditionalStaff
                new_session = MedicalAttentionAdditionalStaff(
                    medical_attention_id=attention.id,
                    staff_member_id=int(staff_member_id),
                    role=role,
                    start_time=get_current_local_time(),
                    session_status='en_proceso'
                )
                db.session.add(new_session)
                
            elif action == 'end_session':
                # Finalizar sesión existente
                session = MedicalAttentionAdditionalStaff.query.get_or_404(session_id)
                if session.medical_attention_id == attention.id:
                    session.end_time = get_current_local_time()
                    session.session_status = 'completada'
                    
            elif action == 'cancel_session':
                # Cancelar sesión
                session = MedicalAttentionAdditionalStaff.query.get_or_404(session_id)
                if session.medical_attention_id == attention.id:
                    session.session_status = 'cancelada'
                    if not session.end_time:
                        session.end_time = get_current_local_time()
            
            db.session.commit()
            flash('Sesión de trabajo actualizada exitosamente', 'success')
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar la sesión: {str(e)}', 'error')
    
    # GET: Mostrar sesiones de trabajo
    medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).all()
    
    template = render_template(    'medical_attention/staff_sessions.html', 
                         attention=attention,
                         medical_staff=medical_staff)
    return html_response_no_cache(template)

@medical_attention_bp.route('/<int:id>/api/staff-sessions', methods=['GET'])
@login_required
@require_permission('medical_attention', 'view')
def get_staff_sessions(id):
    """API para obtener sesiones de trabajo del personal"""
    try:
        attention = MedicalAttention.query.get_or_404(id)
        
        # Obtener todas las sesiones de trabajo
        sessions = MedicalAttentionAdditionalStaff.query.filter_by(
            medical_attention_id=attention.id
        ).order_by(MedicalAttentionAdditionalStaff.created_at.desc()).all()
        
        sessions_data = []
        for session in sessions:
            sessions_data.append({
                'id': session.id,
                'staff_member_id': session.staff_member_id,
                'staff_name': session.staff_member.get_full_name() if session.staff_member else 'N/A',
                'role': session.role,
                'start_time': session.start_time.isoformat() if session.start_time else None,
                'end_time': session.end_time.isoformat() if session.end_time else None,
                'session_status': session.session_status,
                'duration_minutes': session.calculate_session_duration(),
                'is_active': session.is_session_active(),
                'created_at': session.created_at.isoformat() if session.created_at else None
            })
        
        return json_response_no_cache({
            'success': True,
            'sessions': sessions_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'sessions': []
        })

@medical_attention_bp.route('/api/medical-staff', methods=['GET'])
@login_required
@require_permission('medical_attention', 'view')
def get_medical_staff():
    """API para obtener lista de personal médico activo"""
    try:
        # Obtener empleados activos que son personal médico
        medical_staff = Employee.query.filter_by(is_active=True).order_by(Employee.first_name).all()
        
        staff_data = []
        for employee in medical_staff:
            staff_data.append({
                'id': employee.id,
                'name': employee.get_full_name(),
                'role': employee.get_role_name(),
                'email': employee.email,
                'is_active': employee.is_active
            })
        
        return json_response_no_cache({
            'success': True,
            'staff': staff_data,
            'count': len(staff_data)
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': str(e),
            'staff': [],
            'count': 0
        })

@medical_attention_bp.route('/api/services/available', methods=['GET'])
@login_required
def get_available_services():
    """API para obtener servicios disponibles para iniciar (sin hora_inicio)"""
    try:
        attention_id = request.args.get('attention_id')
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        # Obtener servicios de la atención que no tienen hora_inicio
        services = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.created_by == current_user.id,
            MedicalAttentionService.hora_inicio.is_(None)
        ).all()
        services_data = []
        for service in services:
            services_data.append({
                'id': service.id,
                'service_name': service.service.name_es if service.service else 'Servicio no disponible',
                'quantity': service.quantity,
                'unit_price': float(service.unit_price) if service.unit_price else 0.0,
                'status': service.status
            })
        return json_response_no_cache({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al cargar servicios: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/services/active', methods=['GET'])
@login_required
def get_active_services():
    """API para obtener servicios activos (con hora_inicio pero sin hora_fin) del usuario actual"""
    try:
        attention_id = request.args.get('attention_id')
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        # Obtener servicios de la atención que tienen hora_inicio pero no hora_fin
        # FILTRAR por el usuario actual para que cada usuario solo vea sus propios servicios
        services = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.session_user_id == current_user.id,  # Solo servicios del usuario actual
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None)
        ).all()
        
        services_data = []
        for service in services:
            # Obtener nombre del usuario que inició el servicio
            session_user_name = None
            if service.session_user_id:
                from models.employee import Employee
                session_user = Employee.query.get(service.session_user_id)
                if session_user:
                    session_user_name = f"{session_user.first_name} {session_user.last_name}"
            
            services_data.append({
                'id': service.id,
                'service_name': service.service.name_es if service.service else 'Servicio no disponible',
                'quantity': service.quantity,
                'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None,
                'status': service.status,
                'session_user_name': session_user_name
            })
        
        return json_response_no_cache({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al cargar servicios activos: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/services/start', methods=['POST'])
@login_required
def start_service():
    """API para iniciar un servicio"""
    try:

        data = request.get_json()
        service_id = data.get('service_id')
        
        if not service_id:
            return json_response_no_cache({'success': False, 'message': 'ID de servicio requerido'}), 400

        # Obtener el servicio
        service = MedicalAttentionService.query.get(service_id)
        if not service:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado'}), 404

        
        # Validar propietario del servicio
        if service.created_by != current_user.id:
            return json_response_no_cache({
                'success': False,
                'message': 'Solo puedes iniciar servicios creados por ti'
            }), 403

        # Verificar que no esté ya iniciado
        if service.hora_inicio:
            return json_response_no_cache({'success': False, 'message': 'El servicio ya fue iniciado'}), 400
        
        # Obtener la atención médica para validar turnos activos
        attention = MedicalAttention.query.get(service.medical_attention_id)
        
        # VALIDACIÓN: Verificar si ya hay otro profesional del mismo perfil activo ANTES de iniciar
        if attention and current_user.is_medical_staff():
            from models.employee import Employee
            employee = Employee.query.get(current_user.id)
            if employee:
                role = get_role_for_employee(employee)
                
                # Verificar si hay otro profesional del mismo perfil activo
                if role == 'doctor':
                    if attention.active_doctor_id is not None and attention.active_doctor_id != current_user.id:
                        other_doctor = Employee.query.get(attention.active_doctor_id)
                        other_doctor_name = f"{other_doctor.first_name} {other_doctor.last_name}" if other_doctor else "Otro doctor"
                        return json_response_no_cache({
                            'success': False,
                            'message': f'Ya hay un doctor con turno activo en esta atención ({other_doctor_name}). Debe finalizar su turno antes de que puedas iniciar uno nuevo.',
                            'reason': 'active_shift_other_same_role',
                            'active_doctor_id': attention.active_doctor_id,
                            'active_doctor_name': other_doctor_name
                        }), 400
                elif role == 'nurse':
                    # Validar si hay otra enfermera activa (incluso si es el mismo usuario, pero ya tiene turno)
                    if attention.active_nurse_id is not None:
                        if attention.active_nurse_id != current_user.id:
                            # Hay otra enfermera diferente activa
                            other_nurse = Employee.query.get(attention.active_nurse_id)
                            other_nurse_name = f"{other_nurse.first_name} {other_nurse.last_name}" if other_nurse else "Otra enfermera"
                            return json_response_no_cache({
                                'success': False,
                                'message': f'Ya hay una enfermera con turno activo en esta atención ({other_nurse_name}). Debe finalizar su turno antes de que puedas iniciar uno nuevo.',
                                'reason': 'active_shift_other_same_role',
                                'active_nurse_id': attention.active_nurse_id,
                                'active_nurse_name': other_nurse_name
                            }), 400
                        # Si es el mismo usuario, permitir continuar (ya tiene turno activo)
        
        # Verificar disponibilidad del personal médico (validación robusta)
        if current_user.is_medical_staff():
            try:

                # Verificar servicios activos independientemente del estado
                active_services_count = MedicalAttentionService.query.filter(
                    MedicalAttentionService.session_user_id == current_user.id,
                    MedicalAttentionService.status == 'E'  # Ejecutando
                ).count()
                
                # Verificar hospitalizaciones activas (solo con turnos activos)
                from models.hospitalization import Hospitalization, HospitalizationStaff
                active_hospitalizations_count = Hospitalization.query.join(
                    HospitalizationStaff,
                    Hospitalization.id == HospitalizationStaff.hospitalization_id
                ).filter(
                    HospitalizationStaff.employee_id == current_user.id,
                    HospitalizationStaff.shift_status == 'active',  # Solo turnos activos
                    HospitalizationStaff.is_active == True,  # Solo registros activos
                    Hospitalization.discharge_date.is_(None),
                    Hospitalization.status.in_(['active', 'ACTIVE'])
                ).count()
                
                # Validar tanto por estado como por servicios activos o hospitalizaciones activas
                if current_user.medical_status == 'OCUPADO' or active_services_count > 0 or active_hospitalizations_count > 0:
                    # Obtener información de los servicios activos para el mensaje
                    active_services = MedicalAttentionService.query.filter(
                        MedicalAttentionService.session_user_id == current_user.id,
                        MedicalAttentionService.status == 'E'
                    ).all()
                    
                    service_names = [s.service.name_es if s.service else f'Servicio {s.id}' for s in active_services[:3]]
                    service_info = ', '.join(service_names)
                    if len(active_services) > 3:
                        service_info += f' y {len(active_services) - 3} más'
                    
                    # Obtener información de hospitalizaciones activas (solo con turnos activos)
                    active_hospitalizations = Hospitalization.query.join(
                        HospitalizationStaff,
                        Hospitalization.id == HospitalizationStaff.hospitalization_id
                    ).filter(
                        HospitalizationStaff.employee_id == current_user.id,
                        HospitalizationStaff.shift_status == 'active',  # Solo turnos activos
                        HospitalizationStaff.is_active == True,  # Solo registros activos
                        Hospitalization.discharge_date.is_(None),
                        Hospitalization.status.in_(['active', 'ACTIVE'])
                    ).all()
                    
                    hosp_names = [h.hospitalization_code for h in active_hospitalizations[:3]]
                    hosp_info = ', '.join(hosp_names)
                    if len(active_hospitalizations) > 3:
                        hosp_info += f' y {len(active_hospitalizations) - 3} más'
                    
                    # Construir mensaje según el tipo de actividad
                    if active_hospitalizations_count > 0 and active_services_count > 0:
                        message = f'Ya tienes {active_services_count} servicio(s) activo(s) y una jornada abierta en hospitalización. Finaliza primero tus actividades actuales.'
                    elif active_hospitalizations_count > 0:
                        message = f'Tienes una jornada abierta en hospitalización {hosp_info}. Finaliza primero tu trabajo en la hospitalización.'
                    else:
                        message = f'Ya tienes {active_services_count} servicio(s) activo(s): {service_info}. Finaliza primero tu jornada actual.'
                    
                    return json_response_no_cache({
                        'success': False, 
                        'message': message,
                        'active_services_count': active_services_count,
                        'active_hospitalizations_count': active_hospitalizations_count,
                        'user_status': current_user.medical_status
                    }), 400
            except Exception as e:
                # En caso de error, permitir continuar pero logear el problema
                return json_response_no_cache({
                    'success': False, 
                    'message': f'Error verificando disponibilidad del personal médico: {str(e)}'
                }), 500
        
        # Actualizar el servicio
        # Usar get_current_local_time() para asegurar zona horaria correcta
        # Alejandro Duque - 30/11/2026
        current_time = get_current_local_time()
        service.hora_inicio = current_time
        service.session_user_id = current_user.id
        service.status = 'E'  # Ejecutando

        # Guardar tarifa histórica del prestador
        if attention and current_user.is_medical_staff():
            save_provider_tariff_snapshot(
                attention,
                service,
                current_user
            )
        
        # Actualizar turno activo en la atención médica según el rol del usuario
        if attention and current_user.is_medical_staff():
            from models.employee import Employee
            employee = Employee.query.get(current_user.id)
            if employee:
                role = get_role_for_employee(employee)
                if role == 'doctor':
                    # Solo actualizar si no hay otro doctor activo
                    if attention.active_doctor_id is None:
                        attention.active_doctor_id = current_user.id
                elif role == 'nurse':
                    # Solo actualizar si no hay otra enfermera activa
                    if attention.active_nurse_id is None:
                        attention.active_nurse_id = current_user.id
        
        # Marcar usuario como ocupado si es personal médico
        if current_user.is_medical_staff():
            try:
                if current_user.medical_status != 'OCUPADO':
                    current_user.medical_status = 'OCUPADO'
            except Exception as e:
                # No fallar la operación por esto, solo logear el error
                pass
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Servicio iniciado correctamente',
            'hora_inicio': service.hora_inicio.isoformat()
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al iniciar servicio: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/services/finish', methods=['POST'])
@login_required
def finish_service():
    """API para finalizar un servicio con múltiples diagnósticos"""
    try:
        data = request.get_json()
        service_id = data.get('service_id')
        diagnoses = data.get('diagnoses', [])
        
        # Mantener compatibilidad con el formato anterior
        if not diagnoses and 'diagnosis' in data:
            diagnoses = [{'code': 'Legacy', 'description': data.get('diagnosis', ''), 'type': 'principal'}]
        
        if not service_id:
            return json_response_no_cache({'success': False, 'message': 'ID de servicio requerido'}), 400
        
        if not diagnoses:
            return json_response_no_cache({'success': False, 'message': 'Al menos un diagnóstico es requerido'}), 400
        
        # Obtener el servicio
        service = MedicalAttentionService.query.get(service_id)
        if not service:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Verificar que esté iniciado pero no finalizado
        if not service.hora_inicio:
            return json_response_no_cache({'success': False, 'message': 'El servicio no ha sido iniciado'}), 400
        
        if service.hora_fin:
            return json_response_no_cache({'success': False, 'message': 'El servicio ya fue finalizado'}), 400
        
        # Actualizar el servicio
        from models.medical_attention import MedicalAttentionDiagnosis
        
        # Usar get_current_local_time() para asegurar zona horaria correcta
        # La hora siempre se toma del servidor, no del dispositivo del usuario
        current_time = get_current_local_time()
        
        # Normalizar hora_inicio para asegurar que tenga zona horaria
        hora_inicio_normalized = normalize_datetime(service.hora_inicio)
        
        # VALIDACIÓN SILENCIOSA: Si hay problema de zona horaria, ajustar automáticamente
        if hora_inicio_normalized and current_time < hora_inicio_normalized:
            # Log para debugging pero no mostrar error al usuario
            current_app.logger.warning(
                f"⚠️ Ajuste automático de hora: hora_fin ({current_time}) era anterior a hora_inicio "
                f"({hora_inicio_normalized}) para servicio {service_id}. Se ajustará automáticamente."
            )
            # Ajustar: usar hora_inicio + 1 minuto como mínimo para evitar tiempo cero
            from datetime import timedelta
            current_time = hora_inicio_normalized + timedelta(minutes=1)
        
        service.hora_fin = current_time
        # Mantener el diagnóstico principal en el campo legacy para compatibilidad
        service.diagnosis = diagnoses[0].get('description', '') if diagnoses else ''
        service.status = 'F'  # Finalizado
        
        # Crear registros de diagnósticos múltiples
        for diagnosis_data in diagnoses:
            diagnosis = MedicalAttentionDiagnosis(
                medical_attention_id=service.medical_attention_id,
                medical_attention_service_id=service_id,
                diagnosis_code=diagnosis_data.get('code', ''),
                diagnosis_description=diagnosis_data.get('description', ''),
                diagnosis_type=diagnosis_data.get('type', 'principal'),
                severity=diagnosis_data.get('severity', ''),
                notes=diagnosis_data.get('notes', ''),
                status='activo',
                created_by=current_user.id
            )
            db.session.add(diagnosis)
        
        # Obtener la atención médica
        attention = MedicalAttention.query.get(service.medical_attention_id)
        
        # Verificar si tiene otros servicios activos en ESTA atención
        has_other_active_services_same_attention = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == service.medical_attention_id,
            MedicalAttentionService.session_user_id == current_user.id,
            MedicalAttentionService.id != service_id,
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None),
            MedicalAttentionService.status == 'E'
        ).first()
        
        # Si no tiene otros servicios activos en esta atención, liberar el turno
        if not has_other_active_services_same_attention and attention and current_user.is_medical_staff():
            from models.employee import Employee
            employee = Employee.query.get(current_user.id)
            if employee:
                role = get_role_for_employee(employee)
                if role == 'doctor' and attention.active_doctor_id == current_user.id:
                    attention.active_doctor_id = None
                elif role == 'nurse' and attention.active_nurse_id == current_user.id:
                    attention.active_nurse_id = None
        
        # Verificar si el usuario que finaliza el servicio debe ser liberado
        if current_user.is_medical_staff() and service.session_user_id == current_user.id:
            try:
                # Verificar si tiene otros servicios activos
                active_services = MedicalAttentionService.query.filter(
                    MedicalAttentionService.session_user_id == current_user.id,
                    MedicalAttentionService.status == 'E',  # Ejecutando
                    MedicalAttentionService.id != service_id  # Excluir el servicio actual
                ).count()
                if active_services == 0:
                    # No tiene otros servicios activos, puede ser liberado
                    current_user.set_available()
            except Exception as e:
                # No fallar la operación por esto, solo logear el error
                pass
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': f'Servicio finalizado correctamente con {len(diagnoses)} diagnóstico(s)',
            'hora_fin': service.hora_fin.isoformat(),
            'diagnoses_count': len(diagnoses)
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al finalizar servicio: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/staff/availability', methods=['GET'])
@login_required
def check_staff_availability():
    """API para verificar disponibilidad del personal médico"""
    try:
        # Obtener información del usuario actual
        user_info = {
            'user_id': current_user.id,
            'username': current_user.username,
            'full_name': current_user.get_full_name(),
            'is_medical_staff': current_user.is_medical_staff(),
            'medical_status': current_user.medical_status if hasattr(current_user, 'medical_status') else 'disponible',
            'is_available': current_user.is_available() if current_user.is_medical_staff() else True
        }
        
        # Si es personal médico, obtener información adicional
        if current_user.is_medical_staff():
            # Contar servicios activos
            active_services = MedicalAttentionService.query.filter(
                MedicalAttentionService.session_user_id == current_user.id,
                MedicalAttentionService.status == 'E'  # Ejecutando
            ).all()
            
            user_info.update({
                'active_services_count': len(active_services),
                'active_services': [
                    {
                        'id': service.id,
                        'service_name': service.service.name_es if service.service else 'Servicio desconocido',
                        'attention_id': service.medical_attention_id,
                        'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None
                    }
                    for service in active_services
                ],
                'can_start_new_service': current_user.medical_status != 'ocupado'
            })
        
        return json_response_no_cache({
            'success': True,
            'data': user_info
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error verificando disponibilidad: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/staff/force-release', methods=['POST'])
@login_required
def force_release_staff():
    """API para liberar forzadamente al personal médico (función de emergencia)"""
    try:
        # Solo permitir a personal médico liberar su propio estado o a administradores
        if not current_user.is_medical_staff() and not current_user.has_role('admin'):
            return json_response_no_cache({
                'success': False,
                'message': 'No tienes permisos para realizar esta acción'
            }), 403
        
        data = request.get_json()
        user_id = data.get('user_id', current_user.id)  # Por defecto, liberar al usuario actual
        
        # Si no es admin, solo puede liberarse a sí mismo
        if not current_user.has_role('admin') and user_id != current_user.id:
            return json_response_no_cache({
                'success': False,
                'message': 'Solo puedes liberar tu propio estado'
            }), 403
        
        # Obtener el usuario a liberar
        from models.employee import Employee
        user_to_release = Employee.query.get(user_id)
        if not user_to_release:
            return json_response_no_cache({
                'success': False,
                'message': 'Usuario no encontrado'
            }), 404
        
        # Obtener servicios activos del usuario
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == user_id,
            MedicalAttentionService.status == 'E'  # Ejecutando
        ).all()
        
        # Obtener hora actual en zona horaria de Ecuador
        current_time = get_current_local_time()
        
        # Finalizar automáticamente todos los servicios activos
        services_finalized = []
        for service in active_services:
            try:
                # Si no tiene hora de inicio, establecerla con la hora actual
                if not service.hora_inicio:
                    service.hora_inicio = current_time
                
                # Normalizar hora_inicio para asegurar que tenga zona horaria
                hora_inicio_normalized = normalize_datetime(service.hora_inicio)
                
                # Establecer hora de fin (siempre desde el servidor con zona horaria de Ecuador)
                service_hora_fin = current_time
                
                # Validar que hora_fin no sea anterior a hora_inicio
                if hora_inicio_normalized and service_hora_fin < hora_inicio_normalized:
                    # Ajustar: usar hora_inicio + 1 minuto como mínimo
                    from datetime import timedelta
                    service_hora_fin = hora_inicio_normalized + timedelta(minutes=1)
                
                # Finalizar el servicio
                service.hora_fin = service_hora_fin
                service.status = 'F'  # Finalizado
                service.diagnosis = 'Finalizado automáticamente al desvincular personal'  # Sin diagnóstico
                service.session_user_id = user_id  # Mantener el usuario que tenía asignado
                
                services_finalized.append({
                    'id': service.id,
                    'service_name': service.service.name_es if service.service else f'Servicio {service.id}',
                    'attention_id': service.medical_attention_id,
                    'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None,
                    'hora_fin': service.hora_fin.isoformat() if service.hora_fin else None
                })
            except Exception as service_error:
                current_app.logger.error(f"Error finalizando servicio {service.id} durante force release: {str(service_error)}")
                # Continuar con los demás servicios
        
        # Guardar cambios de los servicios
        if services_finalized:
            db.session.commit()
        
        # Liberar al usuario
        user_to_release.set_available()
        db.session.commit()
        
        # Log de la acción
        print(f"🚨 FORCE RELEASE - Usuario {current_user.username} liberó forzadamente a {user_to_release.username}")
        print(f"🚨 FORCE RELEASE - Servicios activos encontrados: {len(active_services)}")
        print(f"🚨 FORCE RELEASE - Servicios finalizados automáticamente: {len(services_finalized)}")
        
        return json_response_no_cache({
            'success': True,
            'message': f'Usuario {user_to_release.get_full_name()} liberado exitosamente. {len(services_finalized)} servicio(s) finalizado(s) automáticamente.',
            'released_user': {
                'id': user_to_release.id,
                'name': user_to_release.get_full_name(),
                'username': user_to_release.username,
                'new_status': user_to_release.medical_status
            },
            'active_services_found': len(active_services),
            'services_finalized': len(services_finalized),
            'services_info': services_finalized
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error liberando personal médico: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/medical-attention/diagnosis/add', methods=['POST'])
@login_required
def add_diagnosis():
    """API para agregar un diagnóstico a un servicio"""
    try:
        data = request.get_json()
        service_id = data.get('medical_attention_service_id')
        
        if not service_id:
            return json_response_no_cache({'success': False, 'message': 'ID de servicio requerido'}), 400
        
        # Verificar que el servicio existe
        service = MedicalAttentionService.query.get(service_id)
        if not service:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Crear el diagnóstico
        diagnosis = MedicalAttentionDiagnosis(
            medical_attention_id=service.medical_attention_id,
            medical_attention_service_id=service_id,
            diagnosis_code=data.get('diagnosis_code', ''),
            diagnosis_description=data.get('diagnosis_description', ''),
            diagnosis_type=data.get('diagnosis_type', 'principal'),
            severity=data.get('severity', ''),
            status=data.get('status', 'activo'),
            notes=data.get('notes', ''),
            created_by=current_user.id
        )
        
        db.session.add(diagnosis)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Diagnóstico agregado exitosamente',
            'diagnosis': diagnosis.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al agregar diagnóstico: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/medical-attention/<int:attention_id>/service/<int:service_id>', methods=['GET'])
@login_required
def get_service_info(attention_id, service_id):
    """API para obtener información completa de un servicio incluyendo diagnósticos"""
    try:
        # Verificar que la atención existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        # Obtener el servicio
        service = MedicalAttentionService.query.filter_by(
            id=service_id, 
            medical_attention_id=attention_id
        ).first()
        if not service:
            return json_response_no_cache({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Cargar diagnósticos múltiples
        diagnoses = MedicalAttentionDiagnosis.query.filter_by(
            medical_attention_service_id=service_id
        ).order_by(
            MedicalAttentionDiagnosis.diagnosis_type, 
            MedicalAttentionDiagnosis.created_at
        ).all()
        # Convertir diagnósticos a diccionario de forma simple y segura
        diagnoses_data = []
        for diagnosis in diagnoses:
            try:
                # Crear diccionario básico sin métodos complejos
                diagnosis_dict = {
                    'id': diagnosis.id,
                    'medical_attention_id': diagnosis.medical_attention_id,
                    'medical_attention_service_id': diagnosis.medical_attention_service_id,
                    'diagnosis_code': diagnosis.diagnosis_code or '',
                    'diagnosis_description': diagnosis.diagnosis_description or '',
                    'diagnosis_type': diagnosis.diagnosis_type or 'principal',
                    'severity': diagnosis.severity or '',
                    'status': diagnosis.status or 'activo',
                    'notes': diagnosis.notes or '',
                    'treatment_plan': diagnosis.treatment_plan or '',
                    'created_at': diagnosis.created_at.isoformat() if diagnosis.created_at else None,
                    'updated_at': diagnosis.updated_at.isoformat() if diagnosis.updated_at else None,
                    'created_by': diagnosis.created_by,
                    'creator_name': f'Usuario {diagnosis.created_by}'
                }
                
                # Agregar campos de display de forma segura
                diagnosis_dict['diagnosis_type_display'] = {
                    'principal': 'Principal',
                    'secundario': 'Secundario', 
                    'diferencial': 'Diferencial',
                    'comorbilidad': 'Comorbilidad'
                }.get(diagnosis.diagnosis_type, diagnosis.diagnosis_type.title() if diagnosis.diagnosis_type else 'Principal')
                
                diagnosis_dict['severity_display'] = {
                    'leve': 'Leve',
                    'moderado': 'Moderado',
                    'severo': 'Severo',
                    'critico': 'Crítico'
                }.get(diagnosis.severity, diagnosis.severity.title() if diagnosis.severity else '')
                
                diagnosis_dict['status_display'] = {
                    'activo': 'Activo',
                    'resuelto': 'Resuelto',
                    'cronico': 'Crónico',
                    'mejorando': 'Mejorando'
                }.get(diagnosis.status, diagnosis.status.title() if diagnosis.status else 'Activo')
                    
                diagnoses_data.append(diagnosis_dict)
                
            except Exception as e:
                # Crear diccionario mínimo en caso de error
                diagnoses_data.append({
                    'id': diagnosis.id,
                    'medical_attention_service_id': diagnosis.medical_attention_service_id,
                    'diagnosis_code': getattr(diagnosis, 'diagnosis_code', '') or '',
                    'diagnosis_description': getattr(diagnosis, 'diagnosis_description', '') or '',
                    'diagnosis_type': getattr(diagnosis, 'diagnosis_type', 'principal') or 'principal',
                    'creator_name': f'Usuario {getattr(diagnosis, "created_by", 0)}'
                })
        
        return json_response_no_cache({
            'success': True,
            'service': {
                'id': service.id,
                'service_name': service.service.name_es if service.service else 'N/A',
                'status': service.status,
                'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None,
                'hora_fin': service.hora_fin.isoformat() if service.hora_fin else None,
                'diagnosis': service.diagnosis,
                'observations': service.observations,
                'diagnoses': diagnoses_data
            }
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al obtener información del servicio: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/medical-attention/diagnosis/<int:diagnosis_id>/delete', methods=['DELETE'])
@login_required
def delete_diagnosis(diagnosis_id):
    """API para eliminar un diagnóstico"""
    try:
        diagnosis = MedicalAttentionDiagnosis.query.get_or_404(diagnosis_id)
        
        # Verificar que la atención no esté completada
        medical_attention = diagnosis.medical_attention_service.medical_attention if diagnosis.medical_attention_service else None
        if medical_attention and medical_attention.status.upper() == 'COMPLETADA':
            return json_response_no_cache({'success': False, 'message': 'No se pueden eliminar elementos de una atención completada'}), 403
        
        # Verificar permisos (solo el creador, admin o GENERAL pueden eliminar)
        if (diagnosis.created_by != current_user.id and 
            not current_user.has_role('admin') and 
            not current_user.has_role('GENERAL')):
            return json_response_no_cache({'success': False, 'message': 'No tienes permisos para eliminar este diagnóstico'}), 403
        
        db.session.delete(diagnosis)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Diagnóstico eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al eliminar diagnóstico: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/search-diagnosis', methods=['GET'])
@login_required
def search_diagnosis():
    """API para buscar diagnósticos CIE-10"""
    try:
        query = request.args.get('q', '').strip()
        if not query:
            return json_response_no_cache({
                'success': False,
                'message': 'Término de búsqueda requerido',
                'diagnoses': []
            }), 400
        
        # Base de datos expandida de diagnósticos CIE-10
        # Basada en códigos CIE-10 reales para uso médico
        sample_diagnoses = [
            # Diarrea y problemas digestivos
            {'code': 'A09', 'description': 'Diarrea y gastroenteritis de presunto origen infeccioso'},
            {'code': 'K58.0', 'description': 'Síndrome de intestino irritable con diarrea'},
            {'code': 'K59.1', 'description': 'Diarrea funcional'},
            {'code': 'P78.3', 'description': 'Diarrea neonatal no infecciosa'},
            {'code': 'R19.7', 'description': 'Diarrea, no especificada'},
            {'code': 'K58.9', 'description': 'Síndrome de intestino irritable sin diarrea'},
            {'code': 'K59.0', 'description': 'Estreñimiento'},
            {'code': 'K59.3', 'description': 'Megacolon, no clasificado bajo otro concepto'},
            {'code': 'K59.4', 'description': 'Espasmo del esfínter anal'},
            
            # Fiebre y síntomas generales
            {'code': 'R50', 'description': 'Fiebre de origen desconocido'},
            {'code': 'R50.9', 'description': 'Fiebre no especificada'},
            {'code': 'R06.0', 'description': 'Disnea'},
            {'code': 'R06.1', 'description': 'Estridor'},
            {'code': 'R06.2', 'description': 'Sibilancia'},
            {'code': 'R10.4', 'description': 'Otros dolores abdominales y los no especificados'},
            {'code': 'R10.1', 'description': 'Dolor localizado en la parte superior del abdomen'},
            {'code': 'R10.2', 'description': 'Dolor pélvico y perineal'},
            {'code': 'R10.3', 'description': 'Dolor localizado en otras partes del abdomen inferior'},
            
            # Problemas cardiovasculares
            {'code': 'I10', 'description': 'Hipertensión esencial (primaria)'},
            {'code': 'I11.9', 'description': 'Enfermedad cardíaca hipertensiva sin insuficiencia cardíaca'},
            {'code': 'I25.9', 'description': 'Enfermedad cardíaca isquémica crónica, no especificada'},
            {'code': 'I50.9', 'description': 'Insuficiencia cardíaca, no especificada'},
            
            # Diabetes y endocrinología
            {'code': 'E11.9', 'description': 'Diabetes mellitus tipo 2 sin complicaciones'},
            {'code': 'E10.9', 'description': 'Diabetes mellitus tipo 1 sin complicaciones'},
            {'code': 'E11.0', 'description': 'Diabetes mellitus tipo 2 con coma'},
            {'code': 'E11.1', 'description': 'Diabetes mellitus tipo 2 con cetoacidosis'},
            
            # Problemas respiratorios
            {'code': 'J06.9', 'description': 'Infección aguda de las vías respiratorias superiores, no especificada'},
            {'code': 'J44.1', 'description': 'Enfermedad pulmonar obstructiva crónica con exacerbación aguda'},
            {'code': 'J45.9', 'description': 'Asma, no especificada'},
            {'code': 'J18.9', 'description': 'Neumonía, organismo no especificado'},
            
            # Problemas musculoesqueléticos
            {'code': 'M25.5', 'description': 'Dolor en articulación'},
            {'code': 'M79.3', 'description': 'Paniculitis, no especificada'},
            {'code': 'M54.5', 'description': 'Dolor lumbar bajo'},
            {'code': 'M54.9', 'description': 'Dorsalgia, no especificada'},
            {'code': 'M79.1', 'description': 'Mialgia'},
            {'code': 'M79.9', 'description': 'Enfermedad de los tejidos blandos, no especificada'},
            
            # Problemas neurológicos
            {'code': 'G43.9', 'description': 'Migraña, no especificada'},
            {'code': 'G44.2', 'description': 'Cefalea tensional'},
            {'code': 'R51', 'description': 'Cefalea'},
            {'code': 'G93.1', 'description': 'Encefalopatía anóxica, no clasificada bajo otro concepto'},
            
            # Problemas dermatológicos
            {'code': 'L30.9', 'description': 'Dermatitis, no especificada'},
            {'code': 'L50.9', 'description': 'Urticaria, no especificada'},
            {'code': 'L70.9', 'description': 'Acné, no especificado'},
            {'code': 'L98.9', 'description': 'Trastorno de la piel y del tejido subcutáneo, no especificado'},
            
            # Problemas genitourinarios
            {'code': 'N39.0', 'description': 'Infección del tracto urinario, sitio no especificado'},
            {'code': 'N18.6', 'description': 'Insuficiencia renal terminal, no especificada'},
            {'code': 'N30.9', 'description': 'Cistitis, no especificada'},
            
            # Problemas psiquiátricos
            {'code': 'F32.9', 'description': 'Episodio depresivo, no especificado'},
            {'code': 'F41.9', 'description': 'Trastorno de ansiedad, no especificado'},
            {'code': 'F43.9', 'description': 'Reacción al estrés grave y trastornos de adaptación, no especificados'},
            
            # Problemas oftalmológicos
            {'code': 'H52.9', 'description': 'Trastorno de la refracción y de la acomodación, no especificado'},
            {'code': 'H57.9', 'description': 'Trastorno del ojo y de los anexos, no especificado'},
            
            # Problemas otorrinolaringológicos
            {'code': 'H66.9', 'description': 'Otitis media, no especificada'},
            {'code': 'J32.9', 'description': 'Sinusitis crónica, no especificada'},
            {'code': 'J02.9', 'description': 'Faringitis aguda, no especificada'},
            
            # Problemas hematológicos
            {'code': 'D64.9', 'description': 'Anemia, no especificada'},
            {'code': 'D50.9', 'description': 'Anemia ferropénica, no especificada'},
            
            # Problemas infecciosos
            {'code': 'B34.9', 'description': 'Infección viral, no especificada'},
            {'code': 'A41.9', 'description': 'Septicemia, no especificada'},
            {'code': 'B99', 'description': 'Otras enfermedades infecciosas y parasitarias no especificadas'},
            
            # Diagnósticos de depleción
            {'code': 'E86.9', 'description': 'Depleción de volumen, no especificada'},
            {'code': 'E86', 'description': 'Depleción de volumen'},
            {'code': 'T67.4', 'description': 'Agotamiento por calor debido a depleción salina'},
            {'code': 'T67.4X', 'description': 'Agotamiento por calor debido a depleción salina'},
            {'code': 'T67.4XX', 'description': 'Agotamiento por calor debido a depleción salina'},
            {'code': 'T67.4XXA', 'description': 'Agotamiento por calor debido a depleción salina, contacto inicial'},
            {'code': 'T67.4XXD', 'description': 'Agotamiento por calor debido a depleción salina, contacto sucesivo'},
            {'code': 'T67.4XXS', 'description': 'Agotamiento por calor debido a depleción salina, secuela'},
            {'code': 'C81.3', 'description': 'Linfoma de Hodgkin con depleción linfocítica'},
            {'code': 'C81.30', 'description': 'Linfoma de Hodgkin con depleción linfocítica, localización no especificada'},
            {'code': 'C81.31', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos de cabeza, cara y cuello'},
            {'code': 'C81.32', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos intratorácicos'},
            {'code': 'C81.33', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos intraabdominales'},
            {'code': 'C81.34', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos de axila y extremidad superior'},
            {'code': 'C81.35', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos de región inguinal y extremidad inferior'},
            {'code': 'C81.36', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos intrapélvicos'},
            {'code': 'C81.37', 'description': 'Linfoma de Hodgkin con depleción linfocítica, bazo'},
            {'code': 'C81.38', 'description': 'Linfoma de Hodgkin con depleción linfocítica, ganglios linfáticos de localizaciones múltiples'},
            {'code': 'C81.39', 'description': 'Linfoma de Hodgkin con depleción linfocítica, localizaciones extraganglionares y de órganos sólidos'},
        ]
        
        # Filtrar diagnósticos que contengan el término de búsqueda
        filtered_diagnoses = []
        query_lower = query.lower()
        
        for diagnosis in sample_diagnoses:
            if (query_lower in diagnosis['code'].lower() or 
                query_lower in diagnosis['description'].lower()):
                filtered_diagnoses.append(diagnosis)
        
        return json_response_no_cache({
            'success': True,
            'diagnoses': filtered_diagnoses[:20],  # Mostrar hasta 20 resultados
            'query': query,
            'total_found': len(filtered_diagnoses)
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al buscar diagnósticos: {str(e)}',
            'diagnoses': []
        }), 500

# ===== RUTAS DE EMERGENCIA =====

@medical_attention_bp.route('/emergency/search-services', methods=['GET'])
@login_required
def search_emergency_services():
    """Buscar servicios para atención de emergencia"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query or len(query) < 2:
            return json_response_no_cache({
                'success': True,
                'services': []
            })
        
        # Buscar servicios activos
        services = Service.query.filter(
            Service.is_active == True,
            db.or_(
                Service.name_es.ilike(f'%{query}%'),
                Service.name_en.ilike(f'%{query}%'),
                Service.code.ilike(f'%{query}%')
            )
        ).limit(10).all()
        
        result = [{
            'id': service.id,
            'name_es': service.name_es,
            'name_en': service.name_en,
            'code': service.code,
            'base_price': float(service.base_price) if service.base_price else 0.0,
            'service_type': service.service_type
        } for service in services]
        
        return json_response_no_cache({
            'success': True,
            'services': result
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al buscar servicios: {str(e)}'
        }), 500

@medical_attention_bp.route('/emergency/create', methods=['POST'])
@login_required
def create_emergency_attention():
    """Crear atención médica de emergencia temporal"""
    try:
        data = request.get_json()
        service_id = data.get('service_id')
        service_name = data.get('service_name', '').strip()
        emergency_bag_id = data.get('emergency_bag_id')
        
        if not service_id or not service_name:
            return json_response_no_cache({
                'success': False,
                'message': 'Servicio es requerido'
            }), 400
        
        # La maleta ya no es obligatoria - puede ser None si es atención sin maleta
        
        # Verificar que el servicio existe
        service = Service.query.get(service_id)
        if not service or not service.is_active:
            return json_response_no_cache({
                'success': False,
                'message': 'Servicio no válido'
            }), 400
        
        # Obtener empleado actual
        employee = Employee.query.filter_by(username=current_user.username).first()
        if not employee:
            return json_response_no_cache({
                'success': False,
                'message': 'No se encontró información de empleado'
            }), 400
        
        # VALIDACIÓN: Verificar si el usuario ya tiene una atención activa
        has_active, message = check_user_active_attention(employee.id)
        if has_active:
            return json_response_no_cache({
                'success': False,
                'message': message
            }), 400
        
        # Crear código de atención temporal
        current_time = get_current_local_time()
        attention_code = f"EMG-{current_time.strftime('%Y%m%d%H%M%S')}"
        
        # Crear atención de emergencia temporal
        emergency_attention = MedicalAttention(
            attention_code=attention_code,
            patient_id=None,  # Se completará después
            doctor_id=employee.id,  # El médico actual como doctor principal
            nurse_id=None,  # Se puede asignar después
            start_datetime=current_time,
            end_datetime=None,
            location_name='Ubicación por definir',
            location_category='emergencia',
            attention_type='emergencia',
            status='en_proceso',
            is_emergency=True,  # Marcar como emergencia
            emergency_service=service.code or service.name_es,
            emergency_service_name=service_name,
            emergency_bag_id=emergency_bag_id if emergency_bag_id else None,  # Asignar maleta si existe
            created_by=employee.id
        )
        
        db.session.add(emergency_attention)
        
        # Marcar la maleta como ocupada y actualizar ubicación solo si se asignó una maleta
        if emergency_bag_id:
            from models.inventory import EmergencyBag
            emergency_bag = EmergencyBag.query.get(emergency_bag_id)
            if emergency_bag:
                emergency_bag.is_occupied = True
                emergency_bag.current_location = f"Atención {attention_code}"
            
        db.session.commit()
        
        # Crear servicio de emergencia automáticamente
        emergency_service = MedicalAttentionService(
            medical_attention_id=emergency_attention.id,
            service_id=service_id,  # Usar el ID del servicio real
            quantity=1,
            unit_price=float(service.base_price) if service.base_price else 0.0,
            total_price=float(service.base_price) if service.base_price else 0.0,
            observations=f'Servicio de emergencia: {service_name}',
            hora_inicio=current_time,  # Marcar como iniciado automáticamente
            status='E',  # Estado 'E' = Ejecutando
            session_user_id=employee.id,  # Usuario que inició el servicio
            created_by=employee.id
        )
        
        db.session.add(emergency_service)
        db.session.commit()
        
        # Actualizar estado médico del empleado a OCUPADO
        update_employee_medical_status(employee.id, 'OCUPADO')
        
        return json_response_no_cache({
            'success': True,
            'message': 'Atención de emergencia creada exitosamente',
            'attention_id': emergency_attention.id,
            'attention_code': attention_code
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al crear atención de emergencia: {str(e)}'
        }), 500

@medical_attention_bp.route('/emergency/assign-patient/<int:attention_id>', methods=['POST'])
@login_required
def assign_patient_to_emergency(attention_id):
    """Asignar paciente existente a atención de emergencia"""
    try:
        data = request.get_json()
        patient_id = data.get('patient_id')
        
        if not patient_id:
            return json_response_no_cache({
                'success': False,
                'message': 'ID de paciente es requerido'
            }), 400
        
        # Obtener la atención de emergencia
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.is_emergency:
            return json_response_no_cache({
                'success': False,
                'message': 'Esta no es una atención de emergencia'
            }), 400
        
        # Verificar que el paciente existe
        from models.patient import Patient
        patient = Patient.query.get(patient_id)
        if not patient or not patient.is_active:
            return json_response_no_cache({
                'success': False,
                'message': 'Paciente no encontrado o inactivo'
            }), 400
        
        # Asignar paciente a la atención
        attention.patient_id = patient_id
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Paciente asignado exitosamente a la atención de emergencia'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al asignar paciente: {str(e)}'
        }), 500

@medical_attention_bp.route('/emergency/update-category/<int:attention_id>', methods=['POST'])
@login_required
def update_emergency_category(attention_id):
    """Actualizar categoría de atención de emergencia"""
    try:
        data = request.get_json()
        category_name = data.get('attention_type')
        hotel_id = data.get('hotel_id')
        location_name = data.get('location_name')
        
        if not category_name:
            return json_response_no_cache({
                'success': False,
                'message': 'Categoría de atención es requerida'
            }), 400
        
        # Obtener la atención de emergencia
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.is_emergency:
            return json_response_no_cache({
                'success': False,
                'message': 'Esta no es una atención de emergencia'
            }), 400
        
        # Actualizar categoría de atención y ubicación
        attention.attention_type = category_name
        if location_name:
            attention.location_name = location_name
            attention.location_category = category_name
        
        # Actualizar precios de servicios existentes según la nueva categoría
        if hotel_id:
            from models.service_category import Hotel
            hotel = Hotel.query.get(hotel_id)
            if hotel and hotel.service_category:
                # Obtener todos los servicios de esta atención
                existing_services = MedicalAttentionService.query.filter_by(
                    medical_attention_id=attention_id
                ).all()
                # Actualizar precios de cada servicio
                for service_attention in existing_services:
                    if service_attention.service:

                        # Calcular nuevo precio según la categoría
                        new_price = service_attention.service.get_price_for_category(hotel.service_category_id) or service_attention.service.base_price or 0
                        if new_price > 0:
                            service_attention.unit_price = new_price
                            price_dec = Decimal(str(new_price))
                            qty_dec = Decimal(str(service_attention.quantity))
                            service_attention.total_price = price_dec * qty_dec
        
        # También actualizar servicios existentes que tengan precio 0
        existing_services_with_zero_price = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id
        ).filter(
            (MedicalAttentionService.unit_price == 0) | 
            (MedicalAttentionService.unit_price.is_(None))
        ).all()
        
        if existing_services_with_zero_price:
            # Obtener la categoría actual de la atención
            if attention.location_category:
                from routes.api import get_service_category_from_location
                category_id = get_service_category_from_location(attention.location_category)
                for service_attention in existing_services_with_zero_price:
                    if service_attention.service:
                        new_price = service_attention.service.get_price_for_category(category_id) or service_attention.service.base_price or 0
                        if new_price > 0:
                            service_attention.unit_price = new_price
                            price_dec = Decimal(str(new_price))
                            qty_dec = Decimal(str(service_attention.quantity))
                            service_attention.total_price = price_dec * qty_dec
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Categoría de atención, ubicación y precios de servicios actualizados exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al actualizar categoría: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/server-time', methods=['GET'])
@login_required
def get_server_time():
    """Obtener la fecha y hora actual del servidor en zona horaria de Ecuador"""
    try:
        current_time = get_current_local_time()
        # Formatear para inputs de fecha y hora (sin timezone)
        date_str = current_time.strftime('%Y-%m-%d')
        time_str = current_time.strftime('%H:%M')
        
        return json_response_no_cache({
            'success': True,
            'date': date_str,
            'time': time_str,
            'datetime': current_time.isoformat(),
            'timestamp': int(current_time.timestamp() * 1000)
        })
    except Exception as e:
        current_app.logger.error(f"Error al obtener hora del servidor: {str(e)}")
        return json_response_no_cache({
            'success': False,
            'message': 'Error al obtener hora del servidor'
        }, 500)

@medical_attention_bp.route('/api/timer/<int:attention_id>', methods=['GET'])
@login_required
def get_attention_timer(attention_id):
    """Obtener tiempo transcurrido desde inicio de jornada"""
    return get_attention_timer_internal(attention_id)



def get_attention_timer_internal(attention_id, user_id=None):
    """Obtener tiempo transcurrido desde inicio de jornada"""
    try:
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Si no se proporciona user_id, usar el usuario actual
        if user_id is None:
            user_id = current_user.id if current_user.is_authenticated else None
        
        # Buscar servicios activos del usuario actual (status='E' - Ejecutando)
        # Filtrar por usuario para que cada uno vea su propio tiempo
        active_services_query = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.status == 'E',  # Solo servicios en ejecución
            MedicalAttentionService.hora_inicio.isnot(None)
        )
        
        # Si hay un usuario específico, filtrar por ese usuario
        if user_id:
            active_services_query = active_services_query.filter(
                MedicalAttentionService.session_user_id == user_id
            )
        
        # Ordenar por hora_inicio ASC para obtener el servicio más antiguo (primero iniciado)
        active_services = active_services_query.order_by(MedicalAttentionService.hora_inicio.asc()).all()
        
        if not active_services:
            # No hay servicios activos del usuario actual, verificar si hay servicios finalizados
            finished_services_query = MedicalAttentionService.query.filter(
                MedicalAttentionService.medical_attention_id == attention_id,
                MedicalAttentionService.status == 'F',  # Finalizados
                MedicalAttentionService.hora_inicio.isnot(None)
            )
            
            if user_id:
                finished_services_query = finished_services_query.filter(
                    MedicalAttentionService.session_user_id == user_id
                )
            
            finished_services = finished_services_query.order_by(MedicalAttentionService.hora_inicio.desc()).all()
            
            if not finished_services:
                return json_response_no_cache({
                    'success': True,
                    'started': False,
                    'message': 'No hay servicios iniciados'
                })
            else:
                # Hay servicios finalizados pero no activos - cronómetro debe detenerse
                return json_response_no_cache({
                    'success': True,
                    'started': False,
                    'message': 'No hay servicios activos - jornada finalizada'
                })
        
        # Usar el servicio activo más antiguo del usuario (el primero que inició)
        current_service = active_services[0]
        start_time = current_service.hora_inicio
        # La hora siempre se toma del servidor, no del dispositivo del usuario
        current_time = get_current_local_time()
        
        # Normalizar start_time para asegurar que tenga zona horaria
        start_time_normalized = normalize_datetime(start_time)
        
        # VALIDACIÓN SILENCIOSA: Si hay problema de zona horaria, ajustar automáticamente
        if start_time_normalized and current_time < start_time_normalized:
            current_app.logger.warning(
                f"⚠️ Ajuste automático en timer: hora actual ({current_time}) era anterior a hora de inicio "
                f"({start_time_normalized}) para servicio {current_service.id} en atención {attention_id}. "
                f"Se ajustará automáticamente."
            )
            # Ajustar current_time para evitar tiempo negativo
            current_time = start_time_normalized
        
        # Usar la versión normalizada para el cálculo
        elapsed_time = current_time - start_time_normalized
        
        # Convertir a horas y minutos
        total_minutes = int(elapsed_time.total_seconds() / 60)
        hours = total_minutes // 60
        minutes = total_minutes % 60
        
        # IMPORTANTE: Usar start_time_normalized para el timestamp, no start_time
        # Si start_time no tiene timezone, timestamp() asume timezone local del servidor
        # Necesitamos usar el normalized que tiene la zona horaria correcta (America/Guayaquil)
        start_timestamp_ms = int(start_time_normalized.timestamp() * 1000)  # Timestamp en milisegundos para JavaScript
        
        # También enviar el tiempo actual del servidor para que el cliente pueda calcular correctamente
        # si hay diferencias de timezone
        current_timestamp_ms = int(current_time.timestamp() * 1000)
        
        return json_response_no_cache({
            'success': True,
            'started': True,
            'start_time': start_time_normalized.isoformat(),
            'start_timestamp': start_timestamp_ms,  # Timestamp normalizado en milisegundos para JavaScript
            'current_timestamp': current_timestamp_ms,  # Tiempo actual del servidor en milisegundos
            'service_id': current_service.id,
            'service_name': current_service.service.name_es if current_service.service else 'Servicio'
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al obtener tiempo: {str(e)}'
        }), 500

@medical_attention_bp.route('/emergency/complete-patient/<int:attention_id>', methods=['POST'])
@login_required
def complete_emergency_patient(attention_id):
    """Completar datos del paciente en atención de emergencia"""
    try:
        data = request.get_json()
        
        # Obtener la atención de emergencia
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if not attention.is_emergency:
            return json_response_no_cache({
                'success': False,
                'message': 'Esta no es una atención de emergencia'
            }), 400
        
        # Crear o buscar paciente existente
        identification = data.get('identification', '').strip()
        if not identification:
            return json_response_no_cache({
                'success': False,
                'message': 'La cédula es requerida'
            }), 400
        
        # Buscar paciente existente por cédula
        patient = Patient.query.filter_by(identification=identification).first()
        
        if not patient:
            # Crear nuevo paciente
            patient = Patient(
                first_name=data.get('first_name', '').strip(),
                last_name=data.get('last_name', '').strip(),
                identification=identification,
                phone=data.get('phone', '').strip() or None,
                email=data.get('email', '').strip() or None,
                birth_date=data.get('birth_date') or None,
                gender=data.get('gender', '').strip() or None,
                emergency_contact=data.get('emergency_contact', '').strip() or None,
                address=data.get('address', '').strip() or None,
                is_active=True,
                created_by=current_user.id
            )
            db.session.add(patient)
            db.session.flush()  # Para obtener el ID del paciente
        
        # Asignar paciente a la atención
        attention.patient_id = patient.id
        attention.is_emergency = False  # Ya no es emergencia, es atención normal
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Datos del paciente completados exitosamente',
            'patient_id': patient.id
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al completar datos del paciente: {str(e)}'
        }), 500

# Ruta de prueba para verificar que el blueprint funcione
@medical_attention_bp.route('/api/test', methods=['GET'])
def test_api():
    """Ruta de prueba para verificar que el blueprint funcione"""
    return json_response_no_cache({
        'success': True,
        'message': 'API funcionando correctamente',
        'timestamp': get_current_local_time().isoformat()
    })

@medical_attention_bp.route('/api/check-active-services', methods=['GET'])
@login_required
def check_active_services():
    """Verificar si el usuario tiene servicios activos sin finalizar"""
    try:
        # Buscar empleado correspondiente al usuario actual
        employee = Employee.query.filter_by(username=current_user.username).first()
        
        if not employee:
            return json_response_no_cache({'success': False, 'message': 'No se encontró información de empleado'}), 400
        
        # Buscar servicios activos del empleado (con hora_inicio pero sin hora_fin)
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == employee.id,
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None)
        ).all()
        
        has_active_services = len(active_services) > 0
        
        return json_response_no_cache({
            'success': True,
            'has_active_services': has_active_services,
            'active_services_count': len(active_services),
            'active_services': [
                {
                    'id': service.id,
                    'service_name': service.service.name if service.service else 'Servicio no encontrado',
                    'attention_id': service.medical_attention_id,
                    'started_at': service.hora_inicio.isoformat() if service.hora_inicio else None
                }
                for service in active_services
            ]
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'message': f'Error al verificar servicios activos: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/check-user-status', methods=['GET'])
@login_required
def check_user_status():
    """Verificar el estado médico del usuario actual"""
    try:
        # Usar el método to_dict() que ya está implementado
        user_dict = current_user.to_dict()
        
        # Crear el user_status con los campos necesarios (simplificado)
        user_status = {
            'id': user_dict.get('id'),
            'username': user_dict.get('username'),
            'full_name': user_dict.get('full_name', ''),
            'role': user_dict.get('role_name', ''),
            'medical_status': user_dict.get('medical_status', 'disponible'),
            'is_medical_staff': user_dict.get('is_medical_staff', False),
            'is_available': user_dict.get('is_available', True)
        }
        return json_response_no_cache({
            'success': True,
            'user_status': user_status
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return json_response_no_cache({
            'success': False,
            'message': f'Error verificando estado del usuario: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/finish-journey', methods=['POST'])
@login_required
def finish_journey():
    """Finalizar jornada con múltiples servicios y diagnóstico"""
    try:
        data = request.get_json()
        attention_id = data.get('attention_id')
        services = data.get('services', [])
        diagnoses = data.get('diagnoses', [])
        observations = data.get('observations', '')
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        if not services:
            return json_response_no_cache({'success': False, 'message': 'Debe seleccionar al menos un servicio'}), 400
        
        if not diagnoses or len(diagnoses) == 0:
            return json_response_no_cache({'success': False, 'message': 'Debe seleccionar al menos un diagnóstico'}), 400
        
        # Obtener la atención médica
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar permisos - permitir a:
        # 1. Administradores
        # 2. Creador de la atención
        # 3. Personal médico asignado (doctor o enfermero)
        # 4. Personal médico que ha iniciado servicios en esta atención
        
        has_permission = False
        permission_reason = ""


        # Verificar si es admin o creador
        if current_user.has_role('admin'):
            has_permission = True
            permission_reason = "Es administrador"
        elif attention.created_by == current_user.id:
            has_permission = True
            permission_reason = "Es creador de la atención"
        # Verificar si es personal médico asignado
        elif attention.doctor_id == current_user.id:
            has_permission = True
            permission_reason = "Es doctor asignado"
        elif attention.nurse_id == current_user.id:
            has_permission = True
            permission_reason = "Es enfermero asignado"
        # Verificar si es personal médico que ha iniciado servicios en esta atención
        elif current_user.is_medical_staff():
            active_services = MedicalAttentionService.query.filter(
                MedicalAttentionService.medical_attention_id == attention_id,
                MedicalAttentionService.session_user_id == current_user.id
            ).first()
            if active_services:
                has_permission = True
                permission_reason = "Ha iniciado servicios en esta atención"
        if not has_permission:
            return json_response_no_cache({
                'success': False, 
                'message': 'No tienes permisos para finalizar esta atención. Solo el personal médico asignado o que haya iniciado servicios puede finalizar la jornada.'
            }), 403
        
        # Validación adicional: verificar que el usuario no tenga servicios activos en otras atenciones
        other_active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == current_user.id,
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None),
            MedicalAttentionService.medical_attention_id != attention_id
        ).all()
        
        if other_active_services:
            other_attention_ids = set([s.medical_attention_id for s in other_active_services])
            return json_response_no_cache({
                'success': False, 
                'message': f'No puedes finalizar esta atención porque tienes servicios activos en otras atenciones (IDs: {", ".join(map(str, other_attention_ids))}). Finaliza primero esos servicios.'
            }), 400
        
        current_time = get_current_local_time()
        
        # Obtener servicios que deben ser finalizados:
        # 1. Servicios que ya tienen hora_inicio (jornada iniciada) DEL USUARIO ACTUAL
        # 2. Servicios seleccionados en el modal (que se agregaron a la jornada) DEL USUARIO ACTUAL
        services_to_finalize = []
        
        # Agregar servicios con hora_inicio (jornada ya iniciada) DEL USUARIO ACTUAL
        # IMPORTANTE: Solo finalizar servicios del usuario actual para evitar que finalice servicios de otros
        started_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.session_user_id == current_user.id,  # Solo servicios del usuario actual
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.status != 'F'  # No finalizados
        ).all()
        services_to_finalize.extend(started_services)
        
        # Agregar servicios seleccionados en el modal (si no están ya incluidos)
        for service_data in services:
            service_id = service_data.get('id')
            if service_id:
                # Buscar el servicio por ID y validar que pertenezca a la atención actual Y al usuario actual
                service = MedicalAttentionService.query.filter_by(
                    id=service_id,
                    medical_attention_id=attention_id
                ).first()
                if service and service not in services_to_finalize:
                    # Validación adicional: asegurar que el servicio pertenece a la atención actual
                    if service.medical_attention_id != attention_id:
                        return json_response_no_cache({
                            'success': False, 
                            'message': f'Servicio {service_id} no pertenece a esta atención. No se pueden finalizar servicios de otras atenciones.'
                        }), 400
                    
                    # Validación crítica: asegurar que el servicio pertenece al usuario actual
                    if service.session_user_id != current_user.id:
                        return json_response_no_cache({
                            'success': False, 
                            'message': f'No puedes finalizar el servicio {service_id} porque pertenece a otro usuario. Solo puedes finalizar tus propios servicios.'
                        }), 403
                    
                    services_to_finalize.append(service)
        
        # Procesar solo los servicios que deben ser finalizados
        finalized_services_count = 0
        total_diagnoses_created = 0
        
        for service in services_to_finalize:
            # Si no tiene hora de inicio, usar la hora actual como inicio
            if not service.hora_inicio:
                service.hora_inicio = current_time
            
            # Normalizar hora_inicio para asegurar que tenga zona horaria
            hora_inicio_normalized = normalize_datetime(service.hora_inicio)
            
            # VALIDACIÓN SILENCIOSA: Si hay problema de zona horaria, ajustar automáticamente
            # La hora siempre se toma del servidor, no del dispositivo del usuario
            service_hora_fin = current_time
            if hora_inicio_normalized and service_hora_fin < hora_inicio_normalized:
                # Log para debugging pero no mostrar error al usuario
                current_app.logger.warning(
                    f"⚠️ Ajuste automático de hora: hora_fin ({service_hora_fin}) era anterior a hora_inicio "
                    f"({hora_inicio_normalized}) para servicio {service.id} en atención {attention_id}. "
                    f"Se ajustará automáticamente."
                )
                # Ajustar: usar hora_inicio + 1 minuto como mínimo para evitar tiempo cero
                from datetime import timedelta
                service_hora_fin = hora_inicio_normalized + timedelta(minutes=1)
            
            # Establecer hora de fin (siempre desde el servidor)
            service.hora_fin = service_hora_fin
            service.session_user_id = current_user.id
            service.status = 'F'  # Finalizado
            
            # Agregar diagnóstico al servicio (usar el primer diagnóstico como principal para compatibilidad)
            if diagnoses:
                primary_diagnosis = diagnoses[0]
                service.diagnosis = primary_diagnosis.get('description', '')
                service.diagnosis_type = primary_diagnosis.get('type', 'definitivo')
            
            # Agregar observaciones de la jornada al servicio
            if observations:
                # Si el servicio ya tiene observaciones, agregar las nuevas al final
                if service.observations:
                    service.observations = f"{service.observations}\n\nObservaciones de Jornada: {observations}"
                else:
                    service.observations = f"Observaciones de Jornada: {observations}"
            
            finalized_services_count += 1
            
            # IMPORTANTE: Crear un registro de diagnóstico POR CADA SERVICIO FINALIZADO
            for diagnosis_data in diagnoses:
                diagnosis_record = MedicalAttentionDiagnosis(
                    medical_attention_id=attention_id,
                    medical_attention_service_id=service.id,  # ¡ESTO ES LO QUE FALTABA!
                    diagnosis_code=diagnosis_data.get('code'),
                    diagnosis_description=diagnosis_data.get('description'),
                    diagnosis_type=diagnosis_data.get('type', 'definitivo'),
                    status='activo',
                    created_by=current_user.id,
                    created_at=current_time,
                    updated_at=current_time
                )
                db.session.add(diagnosis_record)
                total_diagnoses_created += 1



        # NO cambiar el estado de la atención - eso solo lo hace el administrador
        # Solo actualizar la hora de fin de la jornada actual
        # attention.status se mantiene igual
        # attention.end_datetime se mantiene igual
        
        # Liberar turnos activos (active_doctor_id y active_nurse_id) cuando se finaliza la jornada
        if attention and current_user.is_medical_staff():
            from models.employee import Employee
            employee = Employee.query.get(current_user.id)
            if employee:
                role = get_role_for_employee(employee)
                
                # Verificar si tiene otros servicios activos en ESTA atención
                has_other_active_services_same_attention = MedicalAttentionService.query.filter(
                    MedicalAttentionService.medical_attention_id == attention_id,
                    MedicalAttentionService.session_user_id == current_user.id,
                    MedicalAttentionService.hora_inicio.isnot(None),
                    MedicalAttentionService.hora_fin.is_(None),
                    MedicalAttentionService.status == 'E'
                ).first()
                
                # Si no tiene otros servicios activos en esta atención, liberar el turno
                if not has_other_active_services_same_attention:
                    if role == 'doctor' and attention.active_doctor_id == current_user.id:
                        attention.active_doctor_id = None
                    elif role == 'nurse' and attention.active_nurse_id == current_user.id:
                        attention.active_nurse_id = None
        
        # Liberar usuario si es personal médico
        if current_user.is_medical_staff():
            try:
                # Verificar si tiene otras actividades activas antes de liberar
                other_active_services = MedicalAttentionService.query.filter(
                    MedicalAttentionService.session_user_id == current_user.id,
                    MedicalAttentionService.hora_inicio.isnot(None),
                    MedicalAttentionService.hora_fin.is_(None),
                    MedicalAttentionService.status == 'E'
                ).first()
                
                # Verificar hospitalizaciones activas
                from models.hospitalization import Hospitalization, HospitalizationStaff
                has_active_hospitalization = HospitalizationStaff.query.join(
                    Hospitalization,
                    Hospitalization.id == HospitalizationStaff.hospitalization_id
                ).filter(
                    HospitalizationStaff.employee_id == current_user.id,
                    HospitalizationStaff.shift_status == 'active',
                    Hospitalization.discharge_date.is_(None),
                    Hospitalization.status.in_(['active', 'ACTIVE'])
                ).first()
                
                # Solo liberar si no tiene otras actividades activas
                if not other_active_services and not has_active_hospitalization:
                    current_user.set_available()
            except Exception as e:
                # No fallar la operación por esto, solo logear el error
                pass
        
        db.session.commit()
        
        # Preparar mensaje de respuesta
        message = f'Jornada finalizada exitosamente. {finalized_services_count} servicio(s) procesado(s) con {len(diagnoses)} diagnóstico(s) cada uno. Total: {total_diagnoses_created} registros de diagnósticos creados.'
        if observations:
            message += f' Observaciones agregadas a todos los servicios finalizados.'
        
        return json_response_no_cache({
            'success': True,
            'message': message,
            'details': {
                'services_finalized': finalized_services_count,
                'diagnoses_per_service': len(diagnoses),
                'total_diagnosis_records': total_diagnoses_created,
                'expected_records': finalized_services_count * len(diagnoses),
                'observations_added': bool(observations)
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al finalizar jornada: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/<int:attention_id>/assign-emergency-bag', methods=['POST'])
@login_required
def assign_emergency_bag(attention_id):
    """Asignar maleta de emergencia a una atención médica"""
    try:
        from models.inventory import EmergencyBag
        
        # Obtener la atención médica
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Obtener datos del request
        data = request.get_json()
        emergency_bag_id = data.get('emergency_bag_id')
        
        if not emergency_bag_id:
            return json_response_no_cache({
                'success': False,
                'message': 'ID de maleta requerido'
            }), 400
        
        # Verificar que la maleta existe
        emergency_bag = EmergencyBag.query.get(emergency_bag_id)
        if not emergency_bag:
            return json_response_no_cache({
                'success': False,
                'message': 'Maleta no encontrada'
            }), 404
        
        # Verificar si la maleta ya está ocupada
        if emergency_bag.is_occupied:
            # Verificar si está ocupada por otra atención
            other_attention = MedicalAttention.query.filter(
                MedicalAttention.emergency_bag_id == emergency_bag_id,
                MedicalAttention.id != attention_id,
                MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
            ).first()
            
            if other_attention:
                return json_response_no_cache({
                    'success': False,
                    'message': f'La maleta está ocupada por la atención {other_attention.attention_code}'
                }), 400
        
        # Si había una maleta anterior asignada, liberarla
        if attention.emergency_bag_id and attention.emergency_bag_id != emergency_bag_id:
            old_bag = EmergencyBag.query.get(attention.emergency_bag_id)
            if old_bag:
                old_bag.is_occupied = False
                old_bag.current_location = None
        
        # Asignar la maleta a la atención
        attention.emergency_bag_id = emergency_bag_id
        
        # Marcar la maleta como ocupada y actualizar su ubicación
        emergency_bag.is_occupied = True
        emergency_bag.current_location = f"Atención {attention.attention_code}"
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': f'Maleta "{emergency_bag.name}" asignada exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({
            'success': False,
            'message': f'Error al asignar maleta: {str(e)}'
        }), 500

@medical_attention_bp.route('/api/<int:attention_id>/validate-kit/<int:kit_id>', methods=['GET'])
@login_required
def validate_kit_availability(attention_id, kit_id):
    """Validar disponibilidad de elementos del kit en la maleta asignada"""
    try:
        attention = MedicalAttention.query.get_or_404(attention_id)
        if not attention.emergency_bag_id:
            return json_response_no_cache({
                'success': False,
                'message': 'No hay maleta asignada a esta atención médica'
            }), 400
        
        # Obtener el kit (fórmula)
        from models.formula import Formula
        kit = Formula.query.get_or_404(kit_id)
        validation_result = []
        
        # Validar cada elemento del kit
        from models.inventory import EmergencyBagItem

        for item in kit.items:
            # Buscar todos los registros del elemento en la maleta asignada (puede haber múltiples lotes)
            bag_items = EmergencyBagItem.query.filter_by(
                emergency_bag_id=attention.emergency_bag_id,
                inventory_item_id=item.item_id
            ).all()

            total_quantity = sum(b.quantity or 0 for b in bag_items)

            if total_quantity > 0:
                available_batches = get_available_batches_for_items(bag_items)
                is_partially_available = total_quantity < item.quantity

                validation_result.append({
                    'item_id': item.item_id,
                    'name': item.inventory_item.name if item.inventory_item else 'Elemento no encontrado',
                    'required_quantity': item.quantity,
                    'available_quantity': total_quantity,
                    'is_available': True,
                    'is_partially_available': is_partially_available,
                    'shortage': max(0, item.quantity - total_quantity),
                    'available_batches': available_batches
                })
            else:
                # Elemento completamente no disponible
                validation_result.append({
                    'item_id': item.item_id,
                    'name': item.inventory_item.name if item.inventory_item else 'Elemento no encontrado',
                    'required_quantity': item.quantity,
                    'available_quantity': 0,
                    'is_available': False,
                    'is_partially_available': False,
                    'shortage': item.quantity,
                    'available_batches': []
                })
        return json_response_no_cache({
            'success': True,
            'validation': validation_result
        })
        
    except Exception as e:
        current_app.logger.error(f"Error al validar kit {kit_id} para atención {attention_id}: {str(e)}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al validar disponibilidad del kit: {str(e)}'
        }), 500


def get_available_batches_for_items(bag_items):
    """Obtener lotes disponibles para un conjunto de registros de un mismo item en la maleta."""
    try:
        batches = []
        for item in bag_items:
            quantity = item.quantity or 0
            if quantity <= 0:
                continue

            expiry = ''
            try:
                expiry = getattr(item.inventory_item, 'expiry_date', None)
                if expiry:
                    expiry = expiry.isoformat() if hasattr(expiry, 'isoformat') else str(expiry)
            except Exception:
                expiry = ''

            batches.append({
                'batch_number': item.batch_number or f'LOT{item.id}',
                'available_quantity': quantity,
                'expiry_date': expiry
            })

        return batches

    except Exception as e:
        current_app.logger.error(f"Error al obtener lotes para items {[item.id for item in bag_items]}: {str(e)}")
        return []

@medical_attention_bp.route('/api/<int:attention_id>/use-kit', methods=['POST'])
@login_required
def use_kit(attention_id):
    """Procesar el uso de un kit con lotes específicos"""
    try:
        attention = MedicalAttention.query.get_or_404(attention_id)
        data = request.get_json()
        
        formula_id = data.get('formula_id')
        selected_batches = data.get('selected_batches', {})
        observations = data.get('observations', {})
        general_observations = data.get('general_observations', '')
        
        if not formula_id:
            return json_response_no_cache({
                'success': False,
                'message': 'ID del kit es requerido'
            }), 400
        
        # Obtener el kit
        from models.formula import Formula
        kit = Formula.query.get_or_404(formula_id)
        
        # Verificar si el kit ya fue usado en esta atención
        from models.medical_attention import MedicalAttentionFormula
        existing_kit_usage = MedicalAttentionFormula.query.filter_by(
            medical_attention_id=attention_id,
            formula_id=formula_id
        ).first()
        
        if not existing_kit_usage:
            # Crear registro general del kit usado solo si no existe
            kit_usage = MedicalAttentionFormula(
                medical_attention_id=attention_id,
                formula_id=formula_id,
                quantity=1,
                unit_price=0,  # Los kits no tienen precio individual
                total_price=0,
                created_by=current_user.id
            )
            
            # Agregar observaciones si las hay
            if general_observations:
                kit_usage.notes = general_observations
            
            db.session.add(kit_usage)
            current_app.logger.info(f"Kit {kit.name} agregado a la atención {attention_id}")
        else:
            current_app.logger.info(f"Kit {kit.name} ya existe en la atención {attention_id}, procesando elementos únicamente")
        
        # Procesar cada elemento del kit y crear registros individuales solo para los que se usaron del inventario
        from models.medical_attention import MedicalAttentionInventory, MedicalAttentionOutOfInventory
        
        for item in kit.items:
            item_id = str(item.item_id)
            
            if item_id in selected_batches:
                # Elemento usado con lote específico - verificar si ya fue agregado como "fuera del inventario"
                batch_number = selected_batches[item_id]
                
                # Verificar si este elemento ya fue agregado como "fuera del inventario" para este kit
                existing_out_of_inventory = MedicalAttentionOutOfInventory.query.filter_by(
                    medical_attention_id=attention_id
                ).filter(
                    MedicalAttentionOutOfInventory.notes.like(f'Kit - Fuera del inventario:%(ID: {item.item_id})%')
                ).first()
                
                if existing_out_of_inventory:
                    # Este elemento ya fue agregado como "fuera del inventario"
                    # Necesitamos dividir: parte del inventario + parte fuera del inventario
                    current_app.logger.info(f"Kit usado: {kit.name}, Elemento {item.inventory_item.name} ya fue agregado como fuera del inventario, dividiendo...")
                    
                    # Obtener cantidad disponible en el inventario
                    from models.inventory import EmergencyBagItem
                    bag_item = EmergencyBagItem.query.filter_by(
                        emergency_bag_id=attention.emergency_bag_id,
                        inventory_item_id=item.item_id
                    ).first()
                    
                    if bag_item and bag_item.quantity > 0:
                        # Calcular cuánto podemos usar del inventario
                        available_from_inventory = min(bag_item.quantity, item.quantity)
                        remaining_needed = item.quantity - available_from_inventory
                        
                        # Descontar stock del inventario
                        bag_item.quantity = max(0, bag_item.quantity - available_from_inventory)
                        
                        # Crear registro del inventario usado
                        if available_from_inventory > 0:
                            inventory_usage = MedicalAttentionInventory(
                                medical_attention_id=attention_id,
                                inventory_item_id=item.item_id,
                                quantity=available_from_inventory,
                                unit_price=item.inventory_item.sale_price or 0,
                                total_price=(item.inventory_item.sale_price or 0) * available_from_inventory,
                                notes=f"Kit: {kit.name} - Lote: {batch_number}",
                                created_by=current_user.id
                            )
                            db.session.add(inventory_usage)
                            current_app.logger.info(f"Kit usado: {kit.name}, Elemento del inventario: {item.inventory_item.name}, Cantidad: {available_from_inventory}")
                        
                        # Actualizar el registro fuera del inventario con la cantidad faltante
                        if remaining_needed > 0:
                            existing_out_of_inventory.quantity = remaining_needed
                            existing_out_of_inventory.notes = f"Kit - Fuera del inventario: Cantidad faltante de {item.inventory_item.name} (ID: {item.item_id})"
                            current_app.logger.info(f"Kit usado: {kit.name}, Elemento fuera del inventario: {item.inventory_item.name}, Cantidad faltante: {remaining_needed}")
                        else:
                            # Si no hay cantidad faltante, eliminar el registro fuera del inventario
                            db.session.delete(existing_out_of_inventory)
                            current_app.logger.info(f"Kit usado: {kit.name}, Elemento {item.inventory_item.name} completamente disponible en inventario")
                    else:
                        # No hay stock en inventario, mantener el registro fuera del inventario
                        current_app.logger.info(f"Kit usado: {kit.name}, Elemento {item.inventory_item.name} sin stock en inventario, manteniendo fuera del inventario")
                else:
                    # Elemento no estaba fuera del inventario, procesar normalmente
                    from models.inventory import EmergencyBagItem
                    bag_item = EmergencyBagItem.query.filter_by(
                        emergency_bag_id=attention.emergency_bag_id,
                        inventory_item_id=item.item_id
                    ).first()
                    
                    if bag_item:
                        # Descontar stock
                        bag_item.quantity = max(0, bag_item.quantity - item.quantity)
                        
                        # Crear registro individual del elemento usado del inventario
                        inventory_usage = MedicalAttentionInventory(
                            medical_attention_id=attention_id,
                            inventory_item_id=item.item_id,
                            quantity=item.quantity,
                            unit_price=item.inventory_item.sale_price or 0,
                            total_price=(item.inventory_item.sale_price or 0) * item.quantity,
                            notes=f"Kit: {kit.name} - Lote: {batch_number}",
                            created_by=current_user.id
                        )
                        db.session.add(inventory_usage)
                        
                        # Registrar el uso en el historial
                        current_app.logger.info(f"Kit usado: {kit.name}, Elemento: {item.inventory_item.name}, Lote: {batch_number}, Cantidad: {item.quantity}")
            
            elif item_id in observations:
                # Elemento no disponible - solo observación (no crear registro de inventario)
                current_app.logger.info(f"Kit usado: {kit.name}, Elemento no disponible: {item.inventory_item.name}, Observación: {observations[item_id]}")
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': f'Kit "{kit.name}" utilizado correctamente'
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error al usar kit para atención {attention_id}: {str(e)}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al procesar el uso del kit: {str(e)}'
        }), 500


@medical_attention_bp.route('/attention/<int:attention_id>/proforma')
@login_required
def generate_proforma(attention_id):
    """Generar Proforma/Prefactura en PDF"""
    try:
        # Buscar la atención médica con todas las relaciones pre-cargadas
        # USAR EXACTAMENTE LA MISMA ESTRATEGIA QUE LA VISTA show()
        from sqlalchemy.orm import joinedload
        medical_attention = MedicalAttention.query.options(
            joinedload(MedicalAttention.patient),
            joinedload(MedicalAttention.doctor),
            joinedload(MedicalAttention.assigned_location)
        ).get_or_404(attention_id)
        
        # Cargar equipos manualmente (porque están con lazy='dynamic')
        from models.medical_attention import MedicalAttentionEquipment, MedicalAttentionExternalEquipment
        from models.inventory import InventoryItem
        equipment_list = MedicalAttentionEquipment.query.options(
            joinedload(MedicalAttentionEquipment.inventory_item)
        ).filter_by(medical_attention_id=attention_id).all()
        external_equipment_list = MedicalAttentionExternalEquipment.query.filter_by(medical_attention_id=attention_id).all()
        
        # Asignar a la atención para que esté disponible en el PDF
        medical_attention._equipment_list = equipment_list
        medical_attention._external_equipment_list = external_equipment_list
        
        # Forzar la carga de TODAS las relaciones lazy (igual que en show)
        # Esto asegura que todas las relaciones estén disponibles cuando se generen en el PDF
        try:
            # Cargar servicios y sus relaciones
            services_list = list(medical_attention.attention_services.all()) if hasattr(medical_attention.attention_services, 'all') else list(medical_attention.attention_services)
            for service_item in services_list:
                if service_item:
                    _ = service_item.service  # Pre-cargar servicio
        except Exception as e:
            current_app.logger.warning(f"Error pre-cargando servicios: {str(e)}")
            
        try:
            # Cargar inventario y sus relaciones
            inventory_list = list(medical_attention.attention_inventory.all()) if hasattr(medical_attention.attention_inventory, 'all') else list(medical_attention.attention_inventory)
            for inv_item in inventory_list:
                if inv_item:
                    _ = inv_item.inventory_item  # Pre-cargar item de inventario
        except Exception as e:
            current_app.logger.warning(f"Error pre-cargando inventario: {str(e)}")
            
        try:
            # Cargar fórmulas y sus relaciones
            formulas_list = list(medical_attention.attention_formulas.all()) if hasattr(medical_attention.attention_formulas, 'all') else list(medical_attention.attention_formulas)
            for formula_item in formulas_list:
                if formula_item and formula_item.formula:
                    items = list(formula_item.formula.items)  # Pre-cargar items de fórmula
                    for item in items:
                        _ = item.item  # Pre-cargar item de la fórmula
        except Exception as e:
            current_app.logger.warning(f"Error pre-cargando fórmulas: {str(e)}")
                
        try:
            # Cargar laboratorios y sus relaciones
            labs_list = list(medical_attention.attention_laboratories.all()) if hasattr(medical_attention.attention_laboratories, 'all') else list(medical_attention.attention_laboratories)
            for lab_item in labs_list:
                if lab_item:
                    _ = lab_item.laboratory_exam  # Pre-cargar examen de laboratorio
        except Exception as e:
            current_app.logger.warning(f"Error pre-cargando laboratorios: {str(e)}")
        
        try:
            # Cargar medicamentos fuera de inventario (backref)
            out_items_list = list(medical_attention.out_of_inventory_items) if hasattr(medical_attention.out_of_inventory_items, '__iter__') else []
            current_app.logger.info(f"Pre-cargados {len(out_items_list)} medicamentos fuera de inventario")
        except Exception as e:
            current_app.logger.warning(f"Error pre-cargando medicamentos fuera de inventario: {str(e)}")
        
        # Verificar que la atención esté verificada
        if medical_attention.status.upper() not in ['VERIFICADO', 'POR_FACTURAR', 'FACTURADA']:
            flash('Solo se puede generar proforma de atenciones verificadas', 'error')
            return redirect(url_for('medical_attention.show', id=attention_id))
        
        # Generar PDF
        from utils.pdf_reports import pdf_generator
        pdf_buffer = pdf_generator.generate_proforma_pdf(medical_attention)
        
        # Crear respuesta
        filename = f"proforma_{medical_attention.attention_code}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        
        response = Response(
            pdf_buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="{filename}"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        current_app.logger.error(f"Error generando proforma: {str(e)}")
        current_app.logger.error(f"Traceback completo:\n{error_trace}")
        
        # Mostrar el error específico al usuario
        error_message = str(e)
        
        # Si es IndexError, dar mensaje más específico
        if 'list index out of range' in error_message.lower():
            flash('Error al generar proforma: Error de formato en los datos del PDF. Por favor, revise que todos los items tengan datos completos o contacte al administrador.', 'error')
        else:
            flash(f'Error al generar proforma: {error_message}', 'error')
        
        return redirect(url_for('medical_attention.show', id=attention_id))

# ===== ENDPOINTS API PARA CONTROL DE TURNOS (SIMPLIFICADOS) =====

@medical_attention_bp.route('/api/<int:attention_id>/shift/start', methods=['POST'])
@login_required
def api_start_shift(attention_id):
    """API endpoint para iniciar un turno en una atención médica (versión simplificada)"""
    try:
        # Verificar que la atención existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Obtener el empleado actual
        employee = Employee.query.get(current_user.id)
        if not employee:
            return json_response_no_cache({'success': False, 'message': 'Empleado no encontrado'}), 400
        
        # Determinar el rol del empleado (doctor o nurse)
        role = get_role_for_employee(employee)
        if not role:
            return json_response_no_cache({
                'success': False,
                'message': 'Solo doctores y enfermeras pueden iniciar turnos'
            }), 400
        
        # VALIDACIÓN 1: Verificar si el empleado está marcado como ocupado
        medical_status = (employee.medical_status or '').upper()
        if medical_status == 'OCUPADO':
            return json_response_no_cache({
                'success': False,
                'message': 'Estás actualmente ocupado. Debes finalizar tus actividades actuales antes de iniciar un nuevo turno.',
                'reason': 'medical_status_ocupado'
            }), 400
        
        # VALIDACIÓN 2: Verificar si tiene servicios activos ejecutándose
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.session_user_id == current_user.id,
            MedicalAttentionService.status == 'E'  # Ejecutando
        ).all()
        
        if active_services:
            service_names = [s.service.name_es if s.service else f'Servicio {s.id}' for s in active_services]
            return json_response_no_cache({
                'success': False,
                'message': f'Tienes servicios activos ejecutándose: {", ".join(service_names)}. Debes finalizar los servicios antes de iniciar un nuevo turno.',
                'reason': 'active_services',
                'active_services': [{'id': s.id, 'name': s.service.name_es if s.service else f'Servicio {s.id}'} for s in active_services]
            }), 400
        
        # VALIDACIÓN 3: Verificar si ya tiene turno activo en ESTA atención
        if role == 'doctor' and attention.active_doctor_id == current_user.id:
            return json_response_no_cache({
                'success': False,
                'message': 'Ya tienes un turno activo como doctor en esta atención',
                'reason': 'active_shift_same_attention'
            }), 400
        
        if role == 'nurse' and attention.active_nurse_id == current_user.id:
            return json_response_no_cache({
                'success': False,
                'message': 'Ya tienes un turno activo como enfermera en esta atención',
                'reason': 'active_shift_same_attention'
            }), 400
        
        # VALIDACIÓN 4: Verificar si hay otro turno activo del mismo perfil en esta atención
        # (No puede haber dos doctores o dos enfermeras al mismo tiempo)
        if role == 'doctor' and attention.active_doctor_id is not None:
            other_doctor = Employee.query.get(attention.active_doctor_id)
            other_doctor_name = f"{other_doctor.first_name} {other_doctor.last_name}" if other_doctor else "Otro doctor"
            return json_response_no_cache({
                'success': False,
                'message': f'Ya hay un doctor con turno activo en esta atención ({other_doctor_name}). Debe finalizar su turno antes de que puedas iniciar uno nuevo.',
                'reason': 'active_shift_other_same_role',
                'active_doctor_id': attention.active_doctor_id,
                'active_doctor_name': other_doctor_name
            }), 400
        
        if role == 'nurse' and attention.active_nurse_id is not None:
            other_nurse = Employee.query.get(attention.active_nurse_id)
            other_nurse_name = f"{other_nurse.first_name} {other_nurse.last_name}" if other_nurse else "Otra enfermera"
            return json_response_no_cache({
                'success': False,
                'message': f'Ya hay una enfermera con turno activo en esta atención ({other_nurse_name}). Debe finalizar su turno antes de que puedas iniciar uno nuevo.',
                'reason': 'active_shift_other_same_role',
                'active_nurse_id': attention.active_nurse_id,
                'active_nurse_name': other_nurse_name
            }), 400
        
        # VALIDACIÓN 5: Verificar si tiene turnos activos en OTRAS atenciones
        if role == 'doctor':
            other_active_attention = MedicalAttention.query.filter(
                MedicalAttention.id != attention_id,
                MedicalAttention.end_datetime.is_(None),
                MedicalAttention.status.in_(['iniciada', 'en_proceso']),
                MedicalAttention.active_doctor_id == current_user.id
            ).first()
        else:  # nurse
            other_active_attention = MedicalAttention.query.filter(
                MedicalAttention.id != attention_id,
                MedicalAttention.end_datetime.is_(None),
                MedicalAttention.status.in_(['iniciada', 'en_proceso']),
                MedicalAttention.active_nurse_id == current_user.id
            ).first()
        
        if other_active_attention:
            return json_response_no_cache({
                'success': False,
                'message': f'Tienes un turno activo en otra atención (Código: {other_active_attention.attention_code}). Debes finalizar el turno actual antes de iniciar uno nuevo.',
                'reason': 'active_shift_other_attention',
                'attention_id': other_active_attention.id,
                'attention_code': other_active_attention.attention_code
            }), 400
        
        # Asignar turno activo
        if role == 'doctor':
            attention.active_doctor_id = current_user.id
        else:  # nurse
            attention.active_nurse_id = current_user.id
        
        # Crear registro en MedicalAttentionShiftHistory para guardar el historial del turno
        from models.medical_attention import MedicalAttentionShiftHistory
        shift_start_time = get_current_local_time()
        shift_history = MedicalAttentionShiftHistory(
            medical_attention_id=attention_id,
            employee_id=current_user.id,
            role=role,
            shift_start=shift_start_time,
            shift_status='active',
            shift_observations=None
        )
        db.session.add(shift_history)
        
        # Actualizar estado del empleado a "ocupado"
        try:
            employee.medical_status = 'OCUPADO'
        except Exception as e:
            current_app.logger.warning(f"No se pudo actualizar medical_status: {e}")
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Turno iniciado exitosamente',
            'active_doctor_id': attention.active_doctor_id,
            'active_nurse_id': attention.active_nurse_id
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_start_shift: {e}")
        import traceback
        current_app.logger.error(traceback.format_exc())
        return json_response_no_cache({'success': False, 'message': f'Error al iniciar turno: {str(e)}'}), 500

@medical_attention_bp.route('/api/<int:attention_id>/shift/end', methods=['POST'])
@login_required
def api_end_shift(attention_id):
    """API endpoint para finalizar un turno en una atención médica (versión simplificada)"""
    try:
        # Verificar que la atención existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar si el usuario tiene un turno activo
        has_active_shift = False
        role = None
        
        if attention.active_doctor_id == current_user.id:
            has_active_shift = True
            role = 'doctor'
            attention.active_doctor_id = None
        elif attention.active_nurse_id == current_user.id:
            has_active_shift = True
            role = 'nurse'
            attention.active_nurse_id = None
        
        if not has_active_shift:
            return json_response_no_cache({
                'success': False,
                'message': 'No tienes un turno activo en esta atención para finalizar'
            }), 400
        
        # Actualizar el registro en MedicalAttentionShiftHistory para marcar el turno como completado
        from models.medical_attention import MedicalAttentionShiftHistory
        
        # Buscar el registro de turno activo primero
        active_shift_history = MedicalAttentionShiftHistory.query.filter(
            MedicalAttentionShiftHistory.medical_attention_id == attention_id,
            MedicalAttentionShiftHistory.employee_id == current_user.id,
            MedicalAttentionShiftHistory.role == role,
            MedicalAttentionShiftHistory.shift_status == 'active'
        ).order_by(MedicalAttentionShiftHistory.shift_start.desc()).first()
        
        # Obtener hora de fin (siempre desde el servidor, no del dispositivo del usuario)
        shift_end_time = get_current_local_time()
        
        # VALIDACIÓN SILENCIOSA: Si hay problema de zona horaria, ajustar automáticamente
        if active_shift_history and active_shift_history.shift_start:
            # Normalizar shift_start para asegurar que tenga zona horaria
            shift_start_normalized = normalize_datetime(active_shift_history.shift_start)
            if shift_start_normalized and shift_end_time < shift_start_normalized:
                current_app.logger.warning(
                    f"⚠️ Ajuste automático de turno: hora de fin ({shift_end_time}) era anterior a hora de inicio "
                    f"({shift_start_normalized}) para atención {attention_id}. "
                    f"Se ajustará automáticamente."
                )
                # Ajustar: usar hora_inicio + 1 minuto como mínimo para evitar tiempo cero
                from datetime import timedelta
                shift_end_time = shift_start_normalized + timedelta(minutes=1)
        
        if active_shift_history:
            active_shift_history.shift_end = shift_end_time
            active_shift_history.shift_status = 'completed'
        else:
            # Si no se encuentra el registro activo, crear uno nuevo (caso de migración)
            current_app.logger.warning(f"No se encontró registro activo en MedicalAttentionShiftHistory para user_id={current_user.id}, role={role}, attention_id={attention_id}")
            shift_history = MedicalAttentionShiftHistory(
                medical_attention_id=attention_id,
                employee_id=current_user.id,
                role=role,
                shift_start=shift_end_time,  # Usar shift_end_time como aproximación
                shift_end=shift_end_time,
                shift_status='completed',
                shift_observations=None
            )
            db.session.add(shift_history)
        
        # Actualizar estado del empleado a "disponible" si no tiene otras actividades activas
        employee = Employee.query.get(current_user.id)
        if employee:
            # Verificar si tiene otras actividades activas
            if role == 'doctor':
                other_active_attention = MedicalAttention.query.filter(
                    MedicalAttention.id != attention_id,
                    MedicalAttention.end_datetime.is_(None),
                    MedicalAttention.status.in_(['iniciada', 'en_proceso']),
                    MedicalAttention.active_doctor_id == current_user.id
                ).first()
            else:  # nurse
                other_active_attention = MedicalAttention.query.filter(
                    MedicalAttention.id != attention_id,
                    MedicalAttention.end_datetime.is_(None),
                    MedicalAttention.status.in_(['iniciada', 'en_proceso']),
                    MedicalAttention.active_nurse_id == current_user.id
                ).first()
            
            has_active_services = MedicalAttentionService.query.filter(
                MedicalAttentionService.session_user_id == current_user.id,
                MedicalAttentionService.hora_inicio.isnot(None),
                MedicalAttentionService.hora_fin.is_(None),
                MedicalAttentionService.status == 'E'
            ).first()
            
            # Verificar hospitalizaciones activas
            from models.hospitalization import HospitalizationStaff, Hospitalization
            has_active_hospitalization = HospitalizationStaff.query.join(
                Hospitalization,
                Hospitalization.id == HospitalizationStaff.hospitalization_id
            ).filter(
                HospitalizationStaff.employee_id == current_user.id,
                HospitalizationStaff.shift_status == 'active',
                Hospitalization.discharge_date.is_(None),
                Hospitalization.status.in_(['active', 'ACTIVE'])
            ).first()
            
            # Si no tiene otras actividades activas, marcar como disponible
            if not other_active_attention and not has_active_services and not has_active_hospitalization:
                employee.medical_status = 'DISPONIBLE'
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Turno finalizado exitosamente',
            'active_doctor_id': attention.active_doctor_id,
            'active_nurse_id': attention.active_nurse_id
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_end_shift: {e}")
        import traceback
        current_app.logger.error(traceback.format_exc())
        return json_response_no_cache({'success': False, 'message': str(e)}), 500

@medical_attention_bp.route('/api/<int:attention_id>/shift/active', methods=['GET'])
@login_required
def api_get_active_shift(attention_id):
    """API endpoint para obtener el turno activo en una atención médica (versión simplificada)"""
    try:
        # Verificar que la atención existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Obtener información de los profesionales activos
        active_doctor = None
        active_nurse = None
        
        if attention.active_doctor_id:
            doctor = Employee.query.get(attention.active_doctor_id)
            if doctor:
                active_doctor = {
                    'id': doctor.id,
                    'name': f"{doctor.first_name} {doctor.last_name}",
                    'employee_id': doctor.id
                }
        
        if attention.active_nurse_id:
            nurse = Employee.query.get(attention.active_nurse_id)
            if nurse:
                active_nurse = {
                    'id': nurse.id,
                    'name': f"{nurse.first_name} {nurse.last_name}",
                    'employee_id': nurse.id
                }
        
        return json_response_no_cache({
            'success': True,
            'active_doctor': active_doctor,
            'active_nurse': active_nurse
        })
        
    except Exception as e:
        current_app.logger.error(f"Error en api_get_active_shift: {e}")
        return json_response_no_cache({'success': False, 'message': str(e)}), 500

# ===== RUTAS PARA EQUIPOS MÉDICOS =====

@medical_attention_bp.route('/api/search-equipment', methods=['GET'])
@login_required
def api_search_equipment():
    """Buscar equipos médicos disponibles (solo categoría EQUIPOS) - Busca en TODAS las ubicaciones"""
    try:
        attention_id = request.args.get('attention_id')
        search_query = request.args.get('q', '').strip()
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        # Obtener la atención médica
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return json_response_no_cache({'success': False, 'message': 'Atención médica no encontrada'}), 404
        
        # Obtener categoría de equipos
        from models.catalog_admin import CatalogAdmin
        equipment_category = CatalogAdmin.query.filter_by(
            catalog_type='category',
            code='EQU',
            is_active=True
        ).first()
        
        if not equipment_category:
            return json_response_no_cache({'success': False, 'message': 'Categoría de equipos no encontrada'}), 400
        
        # Obtener equipos que ya están en uso en esta atención
        equipment_in_use = MedicalAttentionEquipment.query.filter(
            MedicalAttentionEquipment.medical_attention_id == attention_id,
            MedicalAttentionEquipment.status == 'in_use'
        ).all()
        
        # Crear conjunto de equipos en uso: (inventory_item_id, serial_number)
        # Usar serial_number de emergency_bag_item.batch_number si existe, sino usar None
        equipment_in_use_keys = set()
        for eq in equipment_in_use:
            serial_number = None
            if eq.emergency_bag_item and eq.emergency_bag_item.batch_number:
                serial_number = eq.emergency_bag_item.batch_number
            # TODO: También considerar LocationStock.batch_number si emergency_bag_item_id es None
            equipment_in_use_keys.add((eq.inventory_item_id, serial_number))
        
        # Buscar equipos en TODAS las maletas activas (sin filtrar por maleta asignada)
        from models.inventory import EmergencyBagItem, EmergencyBag
        bag_query = db.session.query(EmergencyBagItem, InventoryItem, EmergencyBag).join(
            InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
        ).join(
            EmergencyBag, EmergencyBagItem.emergency_bag_id == EmergencyBag.id
        ).filter(
            InventoryItem.category_id == equipment_category.id,
            InventoryItem.is_active == True,
            EmergencyBag.is_active == True,
            EmergencyBagItem.quantity > 0  # Solo equipos con stock disponible
        )
        
        if search_query:
            bag_query = bag_query.filter(
                db.or_(
                    InventoryItem.name.ilike(f'%{search_query}%'),
                    InventoryItem.item_code.ilike(f'%{search_query}%')
                )
            )
        
        bag_results = bag_query.all()
        
        # Buscar equipos en bodegas (LocationStock)
        from models.location import LocationStock, Location
        location_query = db.session.query(LocationStock, InventoryItem, Location).join(
            InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            InventoryItem.category_id == equipment_category.id,
            InventoryItem.is_active == True,
            Location.location_type == 'BODEGA',
            Location.is_active == True,
            LocationStock.current_stock > 0  # Solo equipos con stock disponible
        )
        
        if search_query:
            location_query = location_query.filter(
                db.or_(
                    InventoryItem.name.ilike(f'%{search_query}%'),
                    InventoryItem.item_code.ilike(f'%{search_query}%')
                )
            )
        
        location_results = location_query.all()
        
        # Agrupar por item de inventario y número de serie (batch_number)
        equipment_data = {}
        
        # Procesar equipos de maletas
        for bag_item, inventory_item, bag in bag_results:
            item_id = inventory_item.id
            serial_number = bag_item.batch_number or 'SIN SERIE'
            
            # Crear clave única por item y número de serie
            key = f"{item_id}_{serial_number}"
            
            # Verificar si este equipo ya está en uso
            serial_for_check = serial_number if serial_number != 'SIN SERIE' else None
            if (item_id, serial_for_check) in equipment_in_use_keys:
                continue  # Saltar equipos ya en uso
            
            if key not in equipment_data:
                equipment_data[key] = {
                    'id': inventory_item.id,
                    'name': inventory_item.name,
                    'description': inventory_item.description,
                    'item_code': inventory_item.item_code,
                    'unit_measure': inventory_item.unit_measure,
                    'serial_number': serial_number,
                    'bag_item_id': bag_item.id,  # Puede ser usado si se quiere asociar
                    'location_stock_id': None,  # No aplica para maletas
                    'location_name': bag.name,  # Nombre de la maleta
                    'quantity': bag_item.quantity
                }
        
        # Procesar equipos de bodega
        for location_stock, inventory_item, location in location_results:
            item_id = inventory_item.id
            serial_number = location_stock.batch_number or 'SIN SERIE'
            
            # Crear clave única por item y número de serie
            key = f"{item_id}_{serial_number}"
            
            # Verificar si este equipo ya está en uso
            serial_for_check = serial_number if serial_number != 'SIN SERIE' else None
            if (item_id, serial_for_check) in equipment_in_use_keys:
                continue  # Saltar equipos ya en uso
            
            if key not in equipment_data:
                equipment_data[key] = {
                    'id': inventory_item.id,
                    'name': inventory_item.name,
                    'description': inventory_item.description,
                    'item_code': inventory_item.item_code,
                    'unit_measure': inventory_item.unit_measure,
                    'serial_number': serial_number,
                    'bag_item_id': None,  # No aplica para bodega
                    'location_stock_id': location_stock.id,  # ID del LocationStock
                    'location_name': location.name,  # Nombre de la ubicación/bodega
                    'quantity': location_stock.current_stock
                }
            else:
                # Si ya existe (por ejemplo, mismo equipo en maleta y bodega), sumar cantidad
                equipment_data[key]['quantity'] += location_stock.current_stock
        
        return json_response_no_cache({
            'success': True,
            'equipment': list(equipment_data.values())
        })
        
    except Exception as e:
        current_app.logger.error(f"Error en api_search_equipment: {e}")
        import traceback
        current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        return json_response_no_cache({'success': False, 'message': str(e)}), 500


@medical_attention_bp.route('/api/add-equipment', methods=['POST'])
@login_required
def api_add_equipment():
    """Agregar equipo médico del inventario a una atención médica"""
    try:
        data = request.get_json()
        
        # Obtener attention_id de la URL o del body
        attention_id = data.get('attention_id') or request.args.get('attention_id')
        if not attention_id:
            # Intentar obtener de la sesión o contexto
            attention_id = getattr(request, 'attention_id', None)
        
        inventory_item_id = data.get('inventory_item_id')
        emergency_bag_item_id = data.get('emergency_bag_item_id')  # Item específico en la maleta (opcional)
        location_stock_id = data.get('location_stock_id')  # Item en bodega (opcional)
        serial_number = data.get('serial_number')  # Número de serie (puede venir del frontend)
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        is_currently_in_use = data.get('is_currently_in_use', False)
        observations = data.get('observations', '').strip()
        
        if not all([inventory_item_id, usage_start]):
            return json_response_no_cache({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Verificar que la atención existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar que el item existe
        inventory_item = InventoryItem.query.get_or_404(inventory_item_id)
        
        # Si viene location_stock_id pero no emergency_bag_item_id, buscar o usar None
        # (emergency_bag_item_id puede ser NULL para equipos de bodega)
        if location_stock_id and not emergency_bag_item_id:
            from models.location import LocationStock
            location_stock = LocationStock.query.get(location_stock_id)
            if location_stock and location_stock.inventory_item_id == inventory_item_id:
                # Obtener el número de serie desde LocationStock
                if location_stock.batch_number:
                    serial_number = location_stock.batch_number
                # emergency_bag_item_id quedará como None (permitido porque es NULLABLE)
        
        # Si viene emergency_bag_item_id, obtener el número de serie desde EmergencyBagItem
        if emergency_bag_item_id:
            from models.inventory import EmergencyBagItem
            bag_item = EmergencyBagItem.query.get(emergency_bag_item_id)
            if bag_item and bag_item.inventory_item_id == inventory_item_id:
                if bag_item.batch_number:
                    serial_number = bag_item.batch_number
        
        # VALIDACIÓN: Verificar que el mismo equipo (mismo inventory_item_id + mismo serial_number) no esté ya en uso
        # Buscar equipos en uso con el mismo inventory_item_id
        equipment_in_use = MedicalAttentionEquipment.query.filter(
            MedicalAttentionEquipment.medical_attention_id == attention_id,
            MedicalAttentionEquipment.inventory_item_id == inventory_item_id,
            MedicalAttentionEquipment.status == 'in_use'
        ).all()
        
        # Verificar si hay un equipo con el mismo número de serie en uso
        for eq_in_use in equipment_in_use:
            eq_serial = None
            if eq_in_use.emergency_bag_item and eq_in_use.emergency_bag_item.batch_number:
                eq_serial = eq_in_use.emergency_bag_item.batch_number
            # TODO: También verificar LocationStock si emergency_bag_item_id es None
            
            # Comparar números de serie
            if serial_number and eq_serial and serial_number == eq_serial:
                return json_response_no_cache({
                    'success': False,
                    'message': f'El equipo con número de serie {serial_number} ya está en uso en esta atención. Debe finalizar su uso antes de agregarlo nuevamente.'
                }), 400
            # Si ambos tienen "SIN SERIE" o ambos son None, también considerar duplicado
            if (not serial_number or serial_number == 'SIN SERIE') and (not eq_serial or eq_serial == 'SIN SERIE'):
                return json_response_no_cache({
                    'success': False,
                    'message': 'Un equipo de este tipo ya está en uso en esta atención. Debe finalizar su uso antes de agregarlo nuevamente.'
                }), 400
        
        # Convertir fechas - tratar como hora local de Ecuador
        # El formato viene como "YYYY-MM-DDTHH:MM:SS" (sin timezone)
        # IMPORTANTE: Guardamos como naive datetime en hora local de Ecuador
        # para evitar conversiones automáticas de SQLAlchemy a UTC
        try:
            # Parsear el datetime naive (sin timezone)
            if 'T' in usage_start:
                usage_start_dt = datetime.fromisoformat(usage_start)
            else:
                usage_start_dt = datetime.fromisoformat(usage_start.replace('Z', '+00:00'))
            
            # Asignar zona horaria de Ecuador y luego convertir a naive
            # Esto asegura que guardamos la hora local de Ecuador sin timezone
            server_tz = get_server_timezone()
            usage_start_dt = server_tz.localize(usage_start_dt).replace(tzinfo=None)
        except ValueError:
            return json_response_no_cache({
                'success': False,
                'message': 'Formato de fecha/hora de inicio inválido'
            }), 400
        
        usage_end_dt = None
        if usage_end and not is_currently_in_use:
            try:
                if 'T' in usage_end:
                    usage_end_dt = datetime.fromisoformat(usage_end)
                else:
                    usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00'))
                # Asignar zona horaria de Ecuador y luego convertir a naive
                server_tz = get_server_timezone()
                usage_end_dt = server_tz.localize(usage_end_dt).replace(tzinfo=None)
            except ValueError:
                return json_response_no_cache({
                    'success': False,
                    'message': 'Formato de fecha/hora de fin inválido'
                }), 400
        
        # Calcular horas de uso
        # Ambos datetimes están en hora local de Ecuador (naive)
        # La diferencia será correcta porque ambos representan la misma zona horaria
        actual_usage_hours = 0.0
        if usage_end_dt:
            actual_usage_hours = (usage_end_dt - usage_start_dt).total_seconds() / 3600
        
        # Determinar estado
        status = 'in_use' if is_currently_in_use else 'completed'
        
        # Crear registro de equipo médico
        medical_equipment = MedicalAttentionEquipment(
            medical_attention_id=attention_id,
            inventory_item_id=inventory_item_id,
            emergency_bag_item_id=emergency_bag_item_id,
            status=status,
            usage_start=usage_start_dt,
            usage_end=usage_end_dt,
            actual_usage_hours=actual_usage_hours,
            hourly_cost=inventory_item.sale_price or 0.0,
            observations=observations,
            created_by=current_user.id
        )
        
        # Calcular costo total
        medical_equipment.calculate_total_cost()
        
        db.session.add(medical_equipment)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo médico agregado exitosamente',
            'equipment_id': medical_equipment.id
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_add_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al agregar equipo médico: {str(e)}'
        }), 500


@medical_attention_bp.route('/api/get-equipment', methods=['GET'])
@login_required
def api_get_equipment():
    """Obtener equipos médicos de una atención médica"""
    try:
        attention_id = request.args.get('attention_id')
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        # Obtener equipos del inventario
        medical_equipment = MedicalAttentionEquipment.query.filter_by(
            medical_attention_id=attention_id
        ).order_by(MedicalAttentionEquipment.created_at.desc()).all()
        
        # Obtener equipos externos
        external_equipment = MedicalAttentionExternalEquipment.query.filter_by(
            medical_attention_id=attention_id
        ).order_by(MedicalAttentionExternalEquipment.created_at.desc()).all()
        
        equipment_data = []
        
        # Formatear equipos del inventario
        for equipment in medical_equipment:
            equipment_data.append({
                'id': equipment.id,
                'type': 'inventory',
                'inventory_item_id': equipment.inventory_item_id,
                'emergency_bag_item_id': equipment.emergency_bag_item_id,
                'equipment_name': equipment.inventory_item.name if equipment.inventory_item else 'N/A',
                'item_name': equipment.inventory_item.name if equipment.inventory_item else 'N/A',
                'item_code': equipment.inventory_item.item_code if equipment.inventory_item else 'N/A',
                'serial_number': equipment.emergency_bag_item.batch_number if equipment.emergency_bag_item else None,
                'description': equipment.inventory_item.description if equipment.inventory_item else None,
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
        
        # Formatear equipos externos
        for equipment in external_equipment:
            equipment_data.append({
                'id': equipment.id,
                'type': 'external',
                'equipment_name': equipment.equipment_name,
                'description': equipment.description,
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
        
        return json_response_no_cache({
            'success': True,
            'equipment': equipment_data
        })
        
    except Exception as e:
        current_app.logger.error(f"Error en api_get_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al obtener equipos médicos: {str(e)}'
        }), 500


@medical_attention_bp.route('/api/add-external-equipment', methods=['POST'])
@login_required
def api_add_external_equipment():
    """Agregar equipo médico externo a una atención médica"""
    try:
        data = request.get_json()
        
        attention_id = data.get('attention_id')
        equipment_name = data.get('equipment_name', '').strip()
        description = data.get('description', '').strip()
        usage_hours = float(data.get('usage_hours', 0))
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        is_currently_in_use = data.get('is_currently_in_use', False)
        observations = data.get('observations', '').strip()
        
        if not attention_id:
            return json_response_no_cache({'success': False, 'message': 'ID de atención requerido'}), 400
        
        if not equipment_name:
            return json_response_no_cache({'success': False, 'message': 'Nombre del equipo requerido'}), 400
        
        # Verificar que la atención existe
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return json_response_no_cache({'success': False, 'message': 'Atención médica no encontrada'}), 404
        
        # Determinar el estado basado en si está en uso o tiene fecha de finalización
        if is_currently_in_use:
            status = 'in_use'
        elif usage_end:
            status = 'completed'
        else:
            status = 'in_use'  # Por defecto en uso si no se especifica
        
        # Crear el equipo externo
        external_equipment = MedicalAttentionExternalEquipment(
            medical_attention_id=attention_id,
            equipment_name=equipment_name,
            description=description,
            usage_hours=usage_hours,
            status=status,
            usage_start=(get_server_timezone().localize(datetime.fromisoformat(usage_start)).replace(tzinfo=None)) if usage_start else None,
            usage_end=(get_server_timezone().localize(datetime.fromisoformat(usage_end)).replace(tzinfo=None)) if usage_end and not is_currently_in_use else None,
            observations=observations,
            created_by=current_user.id
        )
        
        # Asignar costo por hora si se proporciona (solo admin puede hacerlo)
        hourly_cost = data.get('hourly_cost')
        if hourly_cost is not None and current_user.has_role('admin'):
            external_equipment.hourly_cost = float(hourly_cost)
        
        # Calcular horas de uso si hay fecha de finalización
        if usage_start and usage_end:
            external_equipment.calculate_usage_hours()
        
        # Calcular total automáticamente: costo por hora × horas de uso
        if external_equipment.hourly_cost:
            if external_equipment.actual_usage_hours:
                external_equipment.total_cost = float(external_equipment.hourly_cost) * float(external_equipment.actual_usage_hours)
            elif usage_hours > 0:
                external_equipment.total_cost = float(external_equipment.hourly_cost) * float(usage_hours)
        else:
            external_equipment.calculate_total_cost()
        
        db.session.add(external_equipment)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo externo agregado exitosamente',
            'equipment_id': external_equipment.id,
            'equipment_name': equipment_name
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_add_external_equipment: {e}")
        return json_response_no_cache({'success': False, 'message': str(e)}), 500


@medical_attention_bp.route('/api/edit-equipment/<int:equipment_id>', methods=['PUT'])
@login_required
def api_edit_equipment(equipment_id):
    """Editar equipo médico de una atención médica"""
    try:
        data = request.get_json()
        
        # Buscar el equipo
        equipment = MedicalAttentionEquipment.query.get_or_404(equipment_id)
        
        # Verificar permisos (solo el creador o admin puede editar)
        if equipment.created_by != current_user.id and current_user.role_id not in [1, 5]:
            return json_response_no_cache({
                'success': False,
                'message': 'No tiene permisos para editar este equipo'
            }), 403
        
        # Actualizar campos
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        is_currently_in_use = data.get('is_currently_in_use', False)
        observations = data.get('observations', '').strip()
        
        if usage_start:
            try:
                usage_start_dt = datetime.fromisoformat(usage_start.replace('Z', '+00:00') if 'Z' in usage_start else usage_start)
                # Asignar zona horaria de Ecuador y luego convertir a naive para guardar
                server_tz = get_server_timezone()
                equipment.usage_start = server_tz.localize(usage_start_dt).replace(tzinfo=None)
            except ValueError:
                return json_response_no_cache({
                    'success': False,
                    'message': 'Formato de fecha/hora de inicio inválido'
                }), 400
        
        if usage_end and not is_currently_in_use:
            try:
                usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00') if 'Z' in usage_end else usage_end)
                # Asignar zona horaria de Ecuador y luego convertir a naive para guardar
                server_tz = get_server_timezone()
                equipment.usage_end = server_tz.localize(usage_end_dt).replace(tzinfo=None)
                equipment.status = 'completed'
            except ValueError:
                return json_response_no_cache({
                    'success': False,
                    'message': 'Formato de fecha/hora de fin inválido'
                }), 400
        else:
            equipment.usage_end = None
            equipment.status = 'in_use'
        
        if observations is not None:
            equipment.observations = observations
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            from decimal import Decimal
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            equipment.discount_percentage = discount_percentage
        
        # Recalcular horas de uso
        equipment.calculate_usage_hours()
        equipment.calculate_total_cost()  # Esto ahora incluye el cálculo de descuento
        
        equipment.updated_at = get_current_local_time()
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo actualizado exitosamente',
            'equipment': equipment.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_edit_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al actualizar equipo: {str(e)}'
        }), 500


@medical_attention_bp.route('/api/edit-external-equipment/<int:equipment_id>', methods=['PUT'])
@login_required
def api_edit_external_equipment(equipment_id):
    """Editar equipo externo de una atención médica"""
    try:
        data = request.get_json()
        
        # Buscar el equipo
        equipment = MedicalAttentionExternalEquipment.query.get_or_404(equipment_id)
        
        # Verificar permisos (solo el creador o admin puede editar)
        if equipment.created_by != current_user.id and current_user.role_id not in [1, 5]:
            return json_response_no_cache({
                'success': False,
                'message': 'No tiene permisos para editar este equipo'
            }), 403
        
        # Actualizar campos
        equipment_name = data.get('equipment_name', '').strip()
        description = data.get('description', '').strip()
        usage_start = data.get('usage_start')
        usage_end = data.get('usage_end')
        is_currently_in_use = data.get('is_currently_in_use', False)
        usage_hours = float(data.get('usage_hours', 0))
        hourly_cost = data.get('hourly_cost')
        total_cost = data.get('total_cost')
        observations = data.get('observations', '').strip()
        
        if equipment_name:
            equipment.equipment_name = equipment_name
        
        if description is not None:
            equipment.description = description
        
        if usage_start:
            try:
                usage_start_dt = datetime.fromisoformat(usage_start.replace('Z', '+00:00') if 'Z' in usage_start else usage_start)
                # Asignar zona horaria de Ecuador y luego convertir a naive para guardar
                server_tz = get_server_timezone()
                equipment.usage_start = server_tz.localize(usage_start_dt).replace(tzinfo=None)
            except ValueError:
                return json_response_no_cache({
                    'success': False,
                    'message': 'Formato de fecha/hora de inicio inválido'
                }), 400
        
        if usage_end and not is_currently_in_use:
            try:
                usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00') if 'Z' in usage_end else usage_end)
                # Asignar zona horaria de Ecuador y luego convertir a naive para guardar
                server_tz = get_server_timezone()
                equipment.usage_end = server_tz.localize(usage_end_dt).replace(tzinfo=None)
                equipment.status = 'completed'
            except ValueError:
                return json_response_no_cache({
                    'success': False,
                    'message': 'Formato de fecha/hora de fin inválido'
                }), 400
        else:
            equipment.usage_end = None
            equipment.status = 'in_use'
        
        if usage_hours > 0:
            equipment.usage_hours = usage_hours
        
        # Actualizar costos si se proporcionan
        if hourly_cost is not None:
            equipment.hourly_cost = float(hourly_cost)
        
        if observations is not None:
            equipment.observations = observations
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            from decimal import Decimal
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            equipment.discount_percentage = discount_percentage
        
        # Recalcular horas de uso
        equipment.calculate_usage_hours()
        
        # Calcular total automáticamente: costo por hora × horas de uso (con descuento si existe)
        equipment.calculate_total_cost()  # Esto ahora incluye el cálculo de descuento
        
        # Si se proporciona total_cost explícitamente y no hay hourly_cost, usarlo
        if total_cost is not None and not equipment.hourly_cost:
            equipment.total_cost = float(total_cost)
        
        equipment.updated_at = get_current_local_time()
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo externo actualizado exitosamente',
            'equipment': equipment.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_edit_external_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al actualizar equipo externo: {str(e)}'
        }), 500


@medical_attention_bp.route('/api/delete-equipment/<int:equipment_id>', methods=['DELETE'])
@login_required
def api_delete_equipment(equipment_id):
    """Eliminar equipo médico de una atención médica"""
    try:
        # Buscar el equipo (puede ser del inventario o externo)
        equipment = MedicalAttentionEquipment.query.get(equipment_id)
        equipment_type = 'inventory'
        
        if not equipment:
            equipment = MedicalAttentionExternalEquipment.query.get(equipment_id)
            equipment_type = 'external'
        
        if not equipment:
            return json_response_no_cache({
                'success': False,
                'message': 'Equipo no encontrado'
            }), 404
        
        # Verificar permisos (solo el creador o admin puede eliminar)
        if equipment.created_by != current_user.id and current_user.role_id not in [1, 5]:
            return json_response_no_cache({
                'success': False,
                'message': 'No tiene permisos para eliminar este equipo'
            }), 403
        
        # Verificar que no esté en uso
        if equipment.status == 'in_use':
            return json_response_no_cache({
                'success': False,
                'message': 'No se puede eliminar un equipo que está en uso. Debe finalizar su uso primero.'
            }), 400
        
        # Eliminar el equipo
        db.session.delete(equipment)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_delete_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al eliminar equipo: {str(e)}'
        }), 500


@medical_attention_bp.route('/api/finish-equipment', methods=['POST'])
@login_required
def api_finish_equipment():
    """Finalizar uso de equipo médico (inventario o externo)"""
    try:
        data = request.get_json()
        
        equipment_id = data.get('equipment_id')
        equipment_type = data.get('equipment_type')  # 'inventory' o 'external'
        usage_end = data.get('usage_end')
        
        if not all([equipment_id, equipment_type, usage_end]):
            return json_response_no_cache({
                'success': False,
                'message': 'Datos requeridos faltantes'
            }), 400
        
        # Convertir fecha de finalización
        from datetime import datetime
        usage_end_dt = datetime.fromisoformat(usage_end.replace('Z', '+00:00'))
        
        if equipment_type == 'inventory':
            equipment = MedicalAttentionEquipment.query.get(equipment_id)
            if not equipment:
                return json_response_no_cache({'success': False, 'message': 'Equipo no encontrado'}), 404
            
            if equipment.status != 'in_use':
                return json_response_no_cache({
                    'success': False,
                    'message': 'El equipo no está en uso'
                }), 400
            
            equipment.usage_end = usage_end_dt
            equipment.status = 'completed'
            equipment.calculate_usage_hours()
            
            # Recalcular costo total si hay costo por hora
            if equipment.hourly_cost and equipment.actual_usage_hours:
                equipment.total_cost = float(equipment.hourly_cost) * float(equipment.actual_usage_hours)
            
            equipment.updated_at = get_current_local_time()
            
        elif equipment_type == 'external':
            equipment = MedicalAttentionExternalEquipment.query.get(equipment_id)
            if not equipment:
                return json_response_no_cache({'success': False, 'message': 'Equipo no encontrado'}), 404
            
            if equipment.status != 'in_use':
                return json_response_no_cache({
                    'success': False,
                    'message': 'El equipo no está en uso'
                }), 400
            
            equipment.usage_end = usage_end_dt
            equipment.status = 'completed'
            equipment.calculate_usage_hours()
            
            # Recalcular costo total si hay costo por hora
            if equipment.hourly_cost and equipment.actual_usage_hours:
                equipment.total_cost = float(equipment.hourly_cost) * float(equipment.actual_usage_hours)
            
            equipment.updated_at = get_current_local_time()
        else:
            return json_response_no_cache({
                'success': False,
                'message': 'Tipo de equipo inválido'
            }), 400
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Equipo finalizado exitosamente',
            'equipment': equipment.to_dict() if hasattr(equipment, 'to_dict') else None
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error en api_finish_equipment: {e}")
        return json_response_no_cache({
            'success': False,
            'message': f'Error al finalizar equipo: {str(e)}'
        }), 500

