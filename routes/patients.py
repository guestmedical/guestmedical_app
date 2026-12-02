"""
Rutas para la gestión de pacientes en GUESTMEDICAL
CRUD completo de pacientes con búsqueda y filtros
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, make_response, current_app
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.patient import Patient
from models.employee import Employee
from datetime import datetime
import io
import csv

patients_bp = Blueprint('patients', __name__, url_prefix='/patients')


def safe_strftime(date_value, format_str='%d/%m/%Y'):
    """
    Formatear fecha de forma segura, manejando strings y datetime objects.
    Compatible con MySQL/MariaDB que puede devolver fechas como strings.
    """
    if date_value is None:
        return None
    
    # Si es string, intentar convertir a datetime/date primero
    if isinstance(date_value, str):
        try:
            # Probar diferentes formatos de fecha
            formats = [
                '%Y-%m-%d %H:%M:%S.%f',  # Con microsegundos
                '%Y-%m-%d %H:%M:%S',     # Sin microsegundos
                '%Y-%m-%dT%H:%M:%S.%f',  # ISO con microsegundos
                '%Y-%m-%dT%H:%M:%S',     # ISO sin microsegundos
                '%Y-%m-%dT%H:%M:%SZ',    # ISO con Z
                '%Y-%m-%d',              # Solo fecha
                '%d/%m/%Y %H:%M:%S',      # Formato español
                '%d/%m/%Y'               # Solo fecha español
            ]
            for fmt in formats:
                try:
                    parsed = datetime.strptime(date_value, fmt)
                    return parsed.strftime(format_str)
                except ValueError:
                    continue
            # Si no se puede parsear como datetime, intentar como date
            try:
                parsed = datetime.strptime(date_value, '%Y-%m-%d').date()
                return parsed.strftime(format_str)
            except ValueError:
                pass
            # Si todo falla, devolver como string (mejor que error)
            return str(date_value)
        except (ValueError, TypeError, AttributeError) as e:
            # Si hay error, devolver como string
            return str(date_value)
    
    # Si ya es un objeto datetime o date
    elif hasattr(date_value, 'strftime'):
        try:
            return date_value.strftime(format_str)
        except (ValueError, TypeError, AttributeError):
            return str(date_value)
    
    # Si es date object (no datetime)
    elif isinstance(date_value, date) and not isinstance(date_value, datetime):
        try:
            return date_value.strftime(format_str)
        except (ValueError, TypeError, AttributeError):
            return str(date_value)
    
    # Fallback: convertir a string
    else:
        return str(date_value) if date_value else None


@patients_bp.route('/')
@login_required
@require_permission('patients', 'view')
def index():
    """Lista de pacientes con búsqueda y filtros"""
    try:
        # Obtener parámetros de búsqueda y paginación
        search = request.args.get('search', '')
        status = request.args.get('status', '')
        gender = request.args.get('gender', '')
        blood_type = request.args.get('blood_type', '')
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 10, type=int)
        
        # Validar per_page para evitar valores muy altos
        if per_page > 100:
            per_page = 100
        elif per_page < 5:
            per_page = 10
        
        # Construir query base - solo mostrar activos por defecto si no hay filtro de estado
        if status:
            # Si hay filtro de estado, no aplicar filtro por defecto
            query = Patient.query
        else:
            # Por defecto, mostrar solo pacientes activos
            query = Patient.query.filter_by(is_active=True)
        
        # Aplicar filtros
        if search:
            search_term = f'%{search}%'
            query = query.filter(
                db.or_(
                    db.func.lower(Patient.first_name).like(db.func.lower(search_term)),
                    db.func.lower(Patient.last_name).like(db.func.lower(search_term)),
                    db.func.lower(Patient.identification).like(db.func.lower(search_term)),
                    db.func.lower(Patient.patient_code).like(db.func.lower(search_term))
                )
            )
        
        if status:
            if status == 'active':
                query = query.filter(Patient.is_active == True)
            elif status == 'inactive':
                query = query.filter(Patient.is_active == False)
        
        if gender:
            query = query.filter(Patient.gender == gender)
        
        if blood_type:
            query = query.filter(Patient.blood_type == blood_type)
        
        # Ordenar por fecha de creación (más recientes primero) y paginar
        patients_pagination = query.order_by(Patient.created_at.desc()).paginate(
            page=page, 
            per_page=per_page, 
            error_out=False
        )
        
        return render_template('patients/index.html', 
                             patients=patients_pagination.items, 
                             pagination=patients_pagination)
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        current_app.logger.error(f"Error en index de pacientes: {str(e)}")
        current_app.logger.error(f"Traceback completo:\n{error_trace}")
        flash(f'Error al cargar pacientes: {str(e)}', 'error')
        # Intentar renderizar sin filtros como fallback
        try:
            patients_pagination = Patient.query.order_by(Patient.id.desc()).paginate(
                page=1, 
                per_page=10, 
                error_out=False
            )
            return render_template('patients/index.html', 
                                 patients=patients_pagination.items, 
                                 pagination=patients_pagination)
        except Exception as e2:
            # Si el fallback también falla, mostrar error genérico
            flash(f'Error crítico: {str(e2)}', 'error')
            return render_template('errors/500.html'), 500

@patients_bp.route('/new', methods=['GET', 'POST'])
@login_required
@require_permission('patients', 'create')
def new():
    """Crear nuevo paciente"""
    # Obtener parámetro de atención médica si viene de ahí
    emergency_attention_id = request.args.get('emergency_attention_id') or request.form.get('emergency_attention_id')
    
    if request.method == 'POST':
        try:
            # Verificar si la identificación ya existe
            identification = request.form.get('identification')
            existing_patient = Patient.query.filter_by(identification=identification).first()
            if existing_patient:
                flash('Ya existe un paciente con esta identificación', 'error')
                return render_template('patients/new.html', emergency_attention_id=emergency_attention_id)
            
            # Validar que el email sea obligatorio
            email = request.form.get('email')
            if not email or email.strip() == '':
                flash('El email es obligatorio', 'error')
                return render_template('patients/new.html', emergency_attention_id=emergency_attention_id)
            
            # Generar código único de paciente
            patient_code = generate_patient_code()
            
            # Crear nuevo paciente
            patient = Patient(
                patient_code=patient_code,
                identification=identification,
                first_name=request.form.get('first_name'),
                last_name=request.form.get('last_name'),
                date_of_birth=request.form.get('date_of_birth'),
                email=request.form.get('email'),
                phone=request.form.get('phone'),
                address=request.form.get('address'),
                city=request.form.get('city'),
                state=request.form.get('state'),
                blood_type=request.form.get('blood_type'),
                allergies=request.form.get('allergies'),
                chronic_conditions=request.form.get('chronic_conditions'),
                current_medications=request.form.get('current_medications'),
                gender=request.form.get('gender'),
                marital_status=request.form.get('marital_status'),
                occupation=request.form.get('occupation'),
                insurance_provider=request.form.get('insurance_provider'),
                insurance_number=request.form.get('insurance_number'),
                emergency_contact_name=request.form.get('emergency_contact_name'),
                emergency_contact_lastname=request.form.get('emergency_contact_lastname'),
                emergency_contact_phone=request.form.get('emergency_contact_phone'),
                emergency_contact_relationship=request.form.get('emergency_contact_relationship'),
                other_relationship=request.form.get('other_relationship'),
                billing_name=request.form.get('billing_name'),
                billing_lastname=request.form.get('billing_lastname'),
                billing_identification=request.form.get('billing_identification'),
                billing_phone=request.form.get('billing_phone'),
                billing_email=request.form.get('billing_email'),
                billing_address=request.form.get('billing_address'),
                created_by=current_user.id
            )
            
            db.session.add(patient)
            db.session.flush()  # Para obtener el ID del paciente
            
            # Si viene de una atención médica, asignar el paciente a esa atención
            if emergency_attention_id:
                try:
                    from models.medical_attention import MedicalAttention
                    attention = MedicalAttention.query.get(emergency_attention_id)
                    if attention:
                        attention.patient_id = patient.id
                        # Si es una atención de emergencia, marcarla como no emergencia
                        if attention.is_emergency:
                            attention.is_emergency = False
                        db.session.flush()
                except Exception as e:
                    print(f"Error al asignar paciente a atención: {str(e)}")
                    # Continuar aunque falle la asignación
            
            db.session.commit()
            
            flash('Paciente creado exitosamente', 'success')
            
            # Si viene de una atención médica, redirigir a esa atención
            if emergency_attention_id:
                return redirect(url_for('medical_attention.show', id=emergency_attention_id))
            
            return redirect(url_for('patients.show', patient_id=patient.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear paciente: {str(e)}', 'error')
            return render_template('patients/new.html', emergency_attention_id=emergency_attention_id)
    
    return render_template('patients/new.html', emergency_attention_id=emergency_attention_id)

@patients_bp.route('/<int:patient_id>')
@login_required
@require_permission('patients', 'view')
def show(patient_id):
    """Ver detalles del paciente"""
    patient = Patient.query.get_or_404(patient_id)
    
    # Obtener las 3 últimas atenciones médicas del paciente
    from models.medical_attention import MedicalAttention
    recent_attentions = MedicalAttention.query.filter_by(
        patient_id=patient_id
    ).order_by(MedicalAttention.created_at.desc()).limit(3).all()
    
    return render_template('patients/show.html', 
                         patient=patient, 
                         recent_attentions=recent_attentions)

@patients_bp.route('/<int:patient_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('patients', 'edit')
def edit(patient_id):
    """Editar paciente existente"""
    patient = Patient.query.get_or_404(patient_id)
    
    if request.method == 'POST':
        try:
            # Verificar si la identificación ya existe en otro paciente
            identification = request.form.get('identification')
            if identification != patient.identification:
                existing_patient = Patient.query.filter_by(identification=identification).first()
                if existing_patient:
                    flash('Ya existe otro paciente con esta identificación', 'error')
                    return render_template('patients/edit.html', patient=patient)
            
            # Validar que el email sea obligatorio
            email = request.form.get('email')
            if not email or email.strip() == '':
                flash('El email es obligatorio', 'error')
                return render_template('patients/edit.html', patient=patient)
            
            # Actualizar datos del paciente
            patient.identification = identification
            patient.first_name = request.form.get('first_name')
            patient.last_name = request.form.get('last_name')
            patient.date_of_birth = request.form.get('date_of_birth')
            patient.email = request.form.get('email')
            patient.phone = request.form.get('phone')
            patient.address = request.form.get('address')
            patient.city = request.form.get('city')
            patient.state = request.form.get('state')
            patient.blood_type = request.form.get('blood_type')
            patient.allergies = request.form.get('allergies')
            patient.chronic_conditions = request.form.get('chronic_conditions')
            patient.current_medications = request.form.get('current_medications')
            patient.gender = request.form.get('gender')
            patient.marital_status = request.form.get('marital_status')
            patient.occupation = request.form.get('occupation')
            patient.insurance_provider = request.form.get('insurance_provider')
            patient.insurance_number = request.form.get('insurance_number')
            patient.emergency_contact_name = request.form.get('emergency_contact_name')
            patient.emergency_contact_lastname = request.form.get('emergency_contact_lastname')
            patient.emergency_contact_phone = request.form.get('emergency_contact_phone')
            patient.emergency_contact_relationship = request.form.get('emergency_contact_relationship')
            patient.other_relationship = request.form.get('other_relationship')
            patient.billing_name = request.form.get('billing_name')
            patient.billing_lastname = request.form.get('billing_lastname')
            patient.billing_identification = request.form.get('billing_identification')
            patient.billing_phone = request.form.get('billing_phone')
            patient.billing_email = request.form.get('billing_email')
            patient.billing_address = request.form.get('billing_address')
            
            db.session.commit()
            flash('Paciente actualizado exitosamente', 'success')
            return redirect(url_for('patients.show', patient_id=patient.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar paciente: {str(e)}', 'error')
            return render_template('patients/edit.html', patient=patient)
    
    return render_template('patients/edit.html', patient=patient)


@patients_bp.route('/<int:patient_id>/delete', methods=['POST'])
@login_required
@require_permission('patients', 'delete')
def delete(patient_id):
    """Inactivar paciente (soft delete)"""
    patient = Patient.query.get_or_404(patient_id)
    
    try:
        # Marcar como inactivo
        patient.is_active = False
        patient.status = 'inactive'
        db.session.commit()
        flash('Paciente inactivado exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al inactivar paciente: {str(e)}', 'error')
    
    return redirect(url_for('patients.index'))

@patients_bp.route('/<int:patient_id>/activate', methods=['POST'])
@login_required
@require_permission('patients', 'edit')
def activate(patient_id):
    """Activar paciente inactivo"""
    patient = Patient.query.get_or_404(patient_id)
    
    try:
        # Marcar como activo
        patient.is_active = True
        patient.status = 'active'
        db.session.commit()
        flash('Paciente activado exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al activar paciente: {str(e)}', 'error')
    
    return redirect(url_for('patients.index'))

@patients_bp.route('/check-exists/<identification>')
@login_required
@require_permission('patients', 'view')
def check_exists(identification):
    """Verificar si existe un paciente con la identificación dada"""
    patient = Patient.query.filter_by(identification=identification).first()
    return {'exists': patient is not None}

def generate_patient_code():
    """Generar código único para paciente"""
    import random
    import string
    
    # Generar código con formato: PAC-YYYY-XXXX
    year = datetime.now().year
    random_part = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
    code = f"PAC-{year}-{random_part}"
    
    # Verificar que no exista
    while Patient.query.filter_by(patient_code=code).first():
        random_part = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
        code = f"PAC-{year}-{random_part}"
    
    return code

@patients_bp.route('/api/search')
@patients_bp.route('/api/patients/search')
@patients_bp.route('/test/search/identification')
@login_required
def api_search_patients():
    """API para buscar pacientes por nombre, documento o teléfono"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query or len(query) < 2:
            return jsonify({'success': False, 'message': 'Búsqueda muy corta', 'patients': []})
        
        # Buscar pacientes que coincidan con el término de búsqueda
        patients = Patient.query.filter(
            db.or_(
                Patient.first_name.contains(query),
                Patient.last_name.contains(query),
                Patient.identification.contains(query),
                Patient.phone.contains(query),
                db.func.concat(Patient.first_name, ' ', Patient.last_name).contains(query)
            )
        ).filter_by(is_active=True).limit(10).all()
        
        # Convertir a formato JSON
        patients_data = []
        for patient in patients:
            patients_data.append({
                'id': patient.id,
                'first_name': patient.first_name,
                'last_name': patient.last_name,
                'document_number': patient.identification,  # Usar identification en lugar de document_number
                'identification': patient.identification,  # Agregar campo identification para compatibilidad
                'phone': patient.phone,
                'email': patient.email,
                'full_name': f"{patient.first_name} {patient.last_name}"
            })
        
        return jsonify({
            'success': True,
            'patients': patients_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': 'Error en la búsqueda',
            'patients': []
        })

@patients_bp.route('/api/get/<int:patient_id>')
@login_required
def api_get_patient(patient_id):
    """API para obtener un paciente por ID"""
    try:
        patient = Patient.query.get_or_404(patient_id)
        return jsonify({
            'success': True,
            'patient': {
                'id': patient.id,
                'first_name': patient.first_name,
                'last_name': patient.last_name,
                'identification': patient.identification,
                'patient_code': patient.patient_code,
                'phone': patient.phone,
                'email': patient.email
            }
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': 'Error al obtener paciente',
            'patient': None
        }), 500

@patients_bp.route('/api/<int:patient_id>/medical-attentions')
@login_required
def api_patient_medical_attentions(patient_id):
    """API para obtener las atenciones médicas de un paciente"""
    try:
        from models.medical_attention import MedicalAttention
        
        # Verificar que el paciente existe
        patient = Patient.query.get_or_404(patient_id)
        
        # Obtener las atenciones médicas del paciente
        attentions = MedicalAttention.query.filter_by(
            patient_id=patient_id
        ).order_by(MedicalAttention.created_at.desc()).limit(20).all()
        
        # Convertir a formato JSON
        attentions_data = []
        for attention in attentions:
            # Calcular el costo total
            total_cost = attention.calculate_total_cost() if hasattr(attention, 'calculate_total_cost') else 0.0
            
            attentions_data.append({
                'id': attention.id,
                'attention_code': f"ATT-{attention.id:06d}",  # Generar código basado en ID
                'created_at': safe_strftime(attention.created_at, '%d/%m/%Y %H:%M'),
                'status': attention.status,
                'total_cost': float(total_cost)
            })
        
        return jsonify({
            'success': True,
            'attentions': attentions_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': 'Error al obtener las atenciones médicas',
            'attentions': []
        })


@patients_bp.route('/<int:patient_id>/medical-history')
@patients_bp.route('/<int:patient_id>/medical-history/<int:attention_index>')
@login_required
@require_permission('patients', 'view')
def medical_history(patient_id, attention_index=0):
    """Mostrar historial médico del paciente como un libro"""
    try:
        from models.medical_attention import MedicalAttention
        
        # Obtener el paciente
        patient = Patient.query.get_or_404(patient_id)
        
        # Obtener todas las atenciones médicas del paciente ordenadas por fecha de creación (más reciente primero)
        medical_attentions = MedicalAttention.query.filter_by(
            patient_id=patient_id
        ).order_by(MedicalAttention.created_at.desc()).all()
        
        # Validar el índice
        total_attentions = len(medical_attentions)
        if total_attentions == 0:
            return render_template('patients/medical_history.html', 
                                 patient=patient, 
                                 medical_attentions=[],
                                 current_attention=None,
                                 attention_index=0,
                                 total_attentions=0,
                                 has_prev=False,
                                 has_next=False)
        
        # Asegurar que el índice esté dentro del rango válido
        attention_index = max(0, min(attention_index, total_attentions - 1))
        
        # Obtener la atención actual
        current_attention = medical_attentions[attention_index]
        
        # Determinar si hay páginas anterior y siguiente
        has_prev = attention_index > 0
        has_next = attention_index < total_attentions - 1
        
        return render_template('patients/medical_history.html', 
                             patient=patient, 
                             medical_attentions=medical_attentions,
                             current_attention=current_attention,
                             attention_index=attention_index,
                             total_attentions=total_attentions,
                             has_prev=has_prev,
                             has_next=has_next)
        
    except Exception as e:
        flash(f'Error al cargar el historial médico: {str(e)}', 'error')
        return redirect(url_for('patients.show', patient_id=patient_id))


# ===== RUTAS API =====

@patients_bp.route('/api/search-by-id/<identification>')
@login_required
def api_search_by_id(identification):
    """API para buscar paciente por número de cédula"""
    try:
        if not identification or len(identification.strip()) < 3:
            return jsonify({
                'success': False,
                'message': 'Número de cédula inválido'
            }), 400
        
        # Buscar paciente por identificación
        patient = Patient.query.filter_by(
            identification=identification.strip(),
            is_active=True
        ).first()
        
        if patient:
            return jsonify({
                'success': True,
                'patient': {
                    'id': patient.id,
                    'first_name': patient.first_name,
                    'last_name': patient.last_name,
                    'identification': patient.identification,
                    'phone': patient.phone,
                    'email': patient.email,
                    'patient_code': patient.patient_code
                }
            })
        else:
            return jsonify({
                'success': False,
                'message': 'Paciente no encontrado'
            })
            
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al buscar paciente: {str(e)}'
        }), 500


@patients_bp.route('/export/excel')
@login_required
@require_permission('patients', 'view')
def export_excel():
    """Exportar lista de pacientes a Excel (CSV)"""
    try:
        # Obtener los mismos filtros que en la vista principal
        search = request.args.get('search', '')
        status = request.args.get('status', '')
        gender = request.args.get('gender', '')
        blood_type = request.args.get('blood_type', '')
        
        # Construir query base - usar la misma lógica que en index
        if status:
            # Si hay filtro de estado, no aplicar filtro por defecto
            query = Patient.query
        else:
            # Por defecto, mostrar solo pacientes activos
            query = Patient.query.filter_by(is_active=True)
        
        # Aplicar filtros (mismo código que en index)
        if search:
            search_term = f'%{search}%'
            query = query.filter(
                db.or_(
                    db.func.lower(Patient.first_name).like(db.func.lower(search_term)),
                    db.func.lower(Patient.last_name).like(db.func.lower(search_term)),
                    db.func.lower(Patient.identification).like(db.func.lower(search_term)),
                    db.func.lower(Patient.patient_code).like(db.func.lower(search_term))
                )
            )
        
        if status:
            if status == 'active':
                query = query.filter(Patient.is_active == True)
            elif status == 'inactive':
                query = query.filter(Patient.is_active == False)
        
        if gender:
            query = query.filter(Patient.gender == gender)
        
        if blood_type:
            query = query.filter(Patient.blood_type == blood_type)
        
        # Obtener todos los pacientes (sin paginación para la exportación)
        patients = query.order_by(Patient.created_at.desc()).all()
        
        # Crear el contenido CSV
        output = io.StringIO()
        writer = csv.writer(output)
        
        # Escribir encabezados
        writer.writerow([
            'Nombre',
            'Apellido', 
            'Identificación',
            'Email',
            'Teléfono',
            'Fecha de Nacimiento',
            'Género',
            'Tipo de Sangre',
            'Estado Civil',
            'Ocupación',
            'Dirección',
            'Ciudad',
            'Estado',
            'Fecha de Registro'
        ])
        
        # Escribir datos de pacientes
        for patient in patients:
            # Traducir género
            gender_text = ''
            if patient.gender == 'M':
                gender_text = 'Masculino'
            elif patient.gender == 'F':
                gender_text = 'Femenino'
            elif patient.gender == 'O':
                gender_text = 'Otro'
            
            # Traducir estado civil
            marital_status_text = ''
            if patient.marital_status:
                if patient.marital_status.lower() == 'single':
                    marital_status_text = 'Soltero/a'
                elif patient.marital_status.lower() == 'married':
                    marital_status_text = 'Casado/a'
                elif patient.marital_status.lower() == 'divorced':
                    marital_status_text = 'Divorciado/a'
                elif patient.marital_status.lower() == 'widowed':
                    marital_status_text = 'Viudo/a'
                else:
                    marital_status_text = patient.marital_status.title()
            
            # Usar propiedades normalizadas si están disponibles, sino usar directamente
            date_of_birth = getattr(patient, 'normalized_date_of_birth', patient.date_of_birth)
            created_at = getattr(patient, 'normalized_created_at', patient.created_at)
            
            writer.writerow([
                patient.first_name or '',
                patient.last_name or '',
                patient.identification or '',
                patient.email or '',
                patient.phone or '',
                safe_strftime(date_of_birth, '%d/%m/%Y') or '',
                gender_text,
                patient.blood_type or '',
                marital_status_text,
                patient.occupation or '',
                patient.address or '',
                patient.city or '',
                patient.state or '',
                safe_strftime(created_at, '%d/%m/%Y %H:%M') or ''
            ])
        
        # Preparar respuesta
        output.seek(0)
        
        # Crear respuesta con headers apropiados para Excel
        response = make_response(output.getvalue())
        response.headers['Content-Type'] = 'text/csv; charset=utf-8'
        response.headers['Content-Disposition'] = f'attachment; filename=pacientes_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
        
        return response
        
    except Exception as e:
        flash(f'Error al exportar pacientes: {str(e)}', 'error')
        return redirect(url_for('patients.index'))


