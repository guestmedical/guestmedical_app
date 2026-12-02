"""
Rutas de Laboratorio para GUESTMEDICAL
Gestiona exámenes de laboratorio y cotizaciones
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, send_file, Response
from flask_login import login_required, current_user
from datetime import datetime
import pytz
import openpyxl
import io
import csv
from openpyxl.styles import Font, Border, Side
from openpyxl.utils import get_column_letter
from extensions import db, require_permission
from models.laboratory import LaboratoryExam
from models.medical_attention import MedicalAttention, MedicalAttentionLaboratory, LaboratoryQuote, LaboratoryQuoteItem
from models.laboratory import LaboratoryProvider, LaboratoryProviderPrice
from models.patient import Patient
from utils.laboratory_pdf_reports import generate_laboratory_quote_pdf

laboratory_bp = Blueprint('laboratory', __name__, url_prefix='/laboratory')


def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

@laboratory_bp.route('/')
@login_required
def index():
    """Dashboard de laboratorio"""
    exams = LaboratoryExam.query.filter_by(is_active=True).order_by(LaboratoryExam.name_es).all()
    providers = LaboratoryProvider.query.filter_by(is_active=True).order_by(LaboratoryProvider.name_es).all()
    
    # Contar cotizaciones aprobadas
    approved_quotes_count = LaboratoryQuote.query.filter_by(status='aprobada').count()
    
    return render_template('laboratory/index.html', 
                         exams=exams, 
                         providers=providers,
                         approved_quotes_count=approved_quotes_count)

# Gestión de Exámenes

@laboratory_bp.route('/exams')
@login_required
def exams_index():
    """Lista de exámenes de laboratorio con paginación y filtros"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    # Obtener parámetros de búsqueda y paginación
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    search = request.args.get('search', '')
    category = request.args.get('category', '')
    
    # Validar parámetros
    if per_page > 100:
        per_page = 100
    if per_page < 5:
        per_page = 5
    
    # Query base
    query = LaboratoryExam.query.filter_by(is_active=True)
    
    # Aplicar filtros
    if search:
        query = query.filter(
            db.or_(
                LaboratoryExam.name_es.ilike(f'%{search}%'),
                LaboratoryExam.name_en.ilike(f'%{search}%'),
                LaboratoryExam.exam_code.ilike(f'%{search}%'),
                LaboratoryExam.description_es.ilike(f'%{search}%')
            )
        )
    
    if category:
        query = query.filter(LaboratoryExam.category == category)
    
    # Ordenar y paginar
    query = query.order_by(LaboratoryExam.name_es)
    pagination = query.paginate(
        page=page,
        per_page=per_page,
        error_out=False
    )
    
    exams = pagination.items
    
    # Obtener categorías disponibles para el filtro
    categories = db.session.query(LaboratoryExam.category).distinct().filter(
        LaboratoryExam.category.isnot(None),
        LaboratoryExam.category != '',
        LaboratoryExam.is_active == True
    ).order_by(LaboratoryExam.category).all()
    categories = [cat[0] for cat in categories]
    
    return render_template('laboratory/exams/index.html', 
                         exams=exams, 
                         pagination=pagination,
                         current_page=page,
                         per_page=per_page,
                         search=search,
                         category=category,
                         categories=categories)

@laboratory_bp.route('/exams/new', methods=['GET', 'POST'])
@login_required
def new_exam():
    """Crear nuevo examen de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name_es = request.form.get('name_es')
            name_en = request.form.get('name_en')
            metropolylab_code = request.form.get('metropolylab_code')
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            category = request.form.get('category')
            subcategory = request.form.get('subcategory')
            base_price = request.form.get('base_price')
            urgent_price = request.form.get('urgent_price')
            insurance_price = request.form.get('insurance_price')
            delivery_time_hours = request.form.get('delivery_time_hours')
            urgent_delivery_hours = request.form.get('urgent_delivery_hours')
            fasting_required = request.form.get('fasting_required') == 'on'
            special_instructions = request.form.get('special_instructions')
            preparation_notes = request.form.get('preparation_notes')
            
            # Validar campos obligatorios
            if not all([name_es, name_en, base_price]):
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('laboratory.new_exam'))
            
            # Crear el examen
            exam = LaboratoryExam(
                name_es=name_es,
                name_en=name_en,
                metropolylab_code=metropolylab_code if metropolylab_code else None,
                description_es=description_es,
                description_en=description_en,
                category=category,
                subcategory=subcategory,
                base_price=base_price,
                urgent_price=urgent_price if urgent_price else None,
                insurance_price=insurance_price if insurance_price else None,
                delivery_time_hours=delivery_time_hours if delivery_time_hours else 24,
                urgent_delivery_hours=urgent_delivery_hours if urgent_delivery_hours else 4,
                fasting_required=fasting_required,
                special_instructions=special_instructions,
                preparation_notes=preparation_notes,
                created_by=current_user.id
            )
            
            db.session.add(exam)
            db.session.commit()
            
            flash('Examen de laboratorio creado exitosamente', 'success')
            return redirect(url_for('laboratory.exams_index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear el examen: {str(e)}', 'error')
            return redirect(url_for('laboratory.new_exam'))
    
    return render_template('laboratory/exams/new.html')

@laboratory_bp.route('/exams/<int:id>')
@login_required
def show_exam(id):
    """Ver examen de laboratorio específico"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    exam = LaboratoryExam.query.get_or_404(id)
    return render_template('laboratory/exams/show.html', exam=exam)

@laboratory_bp.route('/exams/<int:id>/edit', methods=['GET', 'POST'])
@login_required
def edit_exam(id):
    """Editar examen de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    exam = LaboratoryExam.query.get_or_404(id)
    
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name_es = request.form.get('name_es')
            name_en = request.form.get('name_en')
            metropolylab_code = request.form.get('metropolylab_code')
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            category = request.form.get('category')
            subcategory = request.form.get('subcategory')
            base_price = request.form.get('base_price')
            urgent_price = request.form.get('urgent_price')
            insurance_price = request.form.get('insurance_price')
            delivery_time_hours = request.form.get('delivery_time_hours')
            urgent_delivery_hours = request.form.get('urgent_delivery_hours')
            fasting_required = request.form.get('fasting_required') == 'on'
            special_instructions = request.form.get('special_instructions')
            preparation_notes = request.form.get('preparation_notes')
            
            # Validar campos obligatorios
            if not all([name_es, name_en, base_price]):
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('laboratory.edit_exam', id=id))
            
            # Actualizar el examen
            exam.name_es = name_es
            exam.name_en = name_en
            exam.metropolylab_code = metropolylab_code if metropolylab_code else None
            exam.description_es = description_es
            exam.description_en = description_en
            exam.category = category
            exam.subcategory = subcategory
            exam.base_price = base_price
            exam.urgent_price = urgent_price if urgent_price else None
            exam.insurance_price = insurance_price if insurance_price else None
            exam.delivery_time_hours = delivery_time_hours if delivery_time_hours else 24
            exam.urgent_delivery_hours = urgent_delivery_hours if urgent_delivery_hours else 4
            exam.fasting_required = fasting_required
            exam.special_instructions = special_instructions
            exam.preparation_notes = preparation_notes
            
            db.session.commit()
            
            flash('Examen de laboratorio actualizado exitosamente', 'success')
            return redirect(url_for('laboratory.show_exam', id=id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar el examen: {str(e)}', 'error')
            return redirect(url_for('laboratory.edit_exam', id=id))
    
    return render_template('laboratory/exams/edit.html', exam=exam)


# Gestión de Cotizaciones

@laboratory_bp.route('/quotes')
@login_required
def quotes_index():
    """Lista de cotizaciones de laboratorio con filtros y paginación"""
    # Obtener parámetros de filtro
    search = request.args.get('search', '')
    status = request.args.get('status', '')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 10, type=int)
    
    # Limitar per_page
    if per_page > 100:
        per_page = 100
    elif per_page < 5:
        per_page = 10
    
    # Construir query base
    query = LaboratoryQuote.query
    
    # Aplicar filtros
    if search:
        query = query.join(Patient).filter(
            db.or_(
                LaboratoryQuote.quote_code.contains(search),
                Patient.first_name.contains(search),
                Patient.last_name.contains(search),
                Patient.identification.contains(search),
                db.func.concat(Patient.first_name, ' ', Patient.last_name).contains(search)
            )
        )
    
    if status:
        query = query.filter(LaboratoryQuote.status == status)
    
    # Aplicar paginación
    quotes = query.order_by(LaboratoryQuote.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
    
    # Obtener estados únicos para el filtro
    statuses = db.session.query(LaboratoryQuote.status).distinct().all()
    statuses = [status[0] for status in statuses if status[0]]
    
    return render_template('laboratory/quotes/index.html', 
                         quotes=quotes, 
                         statuses=statuses,
                         search=search,
                         status=status,
                         per_page=per_page)

@laboratory_bp.route('/quotes/<int:id>/delete', methods=['POST'])
@login_required
def delete_quote(id):
    """Eliminar cotización de laboratorio"""
    try:
        quote = LaboratoryQuote.query.get_or_404(id)
        
        # Eliminar items de la cotización primero
        for item in quote.quote_items:
            db.session.delete(item)
        
        # Eliminar la cotización
        db.session.delete(quote)
        db.session.commit()
        
        flash('Cotización eliminada exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash('Error al eliminar la cotización', 'error')
        print(f"Error al eliminar cotización: {e}")
    
    return redirect(url_for('laboratory.quotes_index'))

@laboratory_bp.route('/quotes/new', methods=['GET', 'POST'])
@login_required
def new_quote():
    """Crear nueva cotización de laboratorio"""
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            patient_id = request.form.get('patient_id')
            medical_attention_id = request.form.get('medical_attention_id')
            exam_ids = request.form.getlist('exam_ids[]')
            urgent_delivery = request.form.get('urgent_delivery') == 'on'
            insurance_coverage = request.form.get('insurance_coverage') == 'on'
            
            if not patient_id:
                flash('Debe seleccionar un paciente', 'error')
                return redirect(url_for('laboratory.new_quote'))
            
            if not exam_ids:
                flash('Debe seleccionar al menos un examen', 'error')
                return redirect(url_for('laboratory.new_quote'))
            
            # Calcular total primero
            total_amount = 0
            exam_items = []
            
            # Procesar exámenes y calcular total
            for exam_id in exam_ids:
                exam = LaboratoryExam.query.get(exam_id)
                if exam:
                    price = exam.get_price('urgent' if urgent_delivery else 'base')
                    if insurance_coverage and exam.insurance_price:
                        price = exam.get_price('insurance')
                    
                    exam_items.append({
                        'exam': exam,
                        'price': price
                    })
                    total_amount += price
            
            # Crear la cotización con el total calculado
            quote = LaboratoryQuote(
                patient_id=patient_id,
                medical_attention_id=medical_attention_id if medical_attention_id else None,
                total_amount=total_amount,
                created_by=current_user.id
            )
            
            # Generar código de cotización
            quote.quote_code = quote.generate_quote_code()
            
            db.session.add(quote)
            db.session.flush()
            
            # Agregar items de la cotización
            for item_data in exam_items:
                exam = item_data['exam']
                price = item_data['price']
                
                quote_item = LaboratoryQuoteItem(
                    laboratory_quote_id=quote.id,
                    laboratory_exam_id=exam.id,
                    exam_name=exam.name_es,
                    exam_description=exam.description_es,
                    item_name=exam.name_es,
                    item_description=exam.description_es,
                    unit_price=price,
                    quantity=1,
                    total_price=price
                )
                db.session.add(quote_item)
            db.session.commit()
            
            flash('Cotización de laboratorio creada exitosamente', 'success')
            return redirect(url_for('laboratory.show_quote', id=quote.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear la cotización: {str(e)}', 'error')
            return redirect(url_for('laboratory.new_quote'))
    
    exams = LaboratoryExam.query.filter_by(is_active=True).order_by(LaboratoryExam.name_es).all()
    
    return render_template('laboratory/quotes/new.html', 
                         exams=exams)

@laboratory_bp.route('/quotes/<int:id>')
@login_required
def show_quote(id):
    """Ver cotización de laboratorio específica"""
    quote = LaboratoryQuote.query.get_or_404(id)
    return render_template('laboratory/quotes/show.html', quote=quote)


@laboratory_bp.route('/quotes/<int:id>/pdf')
@login_required
def download_quote_pdf(id):
    """Descargar PDF de cotización de laboratorio"""
    try:
        quote = LaboratoryQuote.query.get_or_404(id)
        
        # Generar PDF (ReportLab: sin dependencias Pango/Cairo; evita error en producción)
        pdf_content = generate_laboratory_quote_pdf(id)
        
        # Crear respuesta
        quote_code = quote.quote_code if quote.quote_code else f"COT-{id:06d}"
        filename = f"cotizacion_laboratorio_{quote_code}.pdf"
        
        response = Response(
            pdf_content,
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        flash(f'Error al generar PDF: {str(e)}', 'error')
        return redirect(url_for('laboratory.show_quote', id=id))

@laboratory_bp.route('/quotes/<int:id>/change-status', methods=['POST'])
@login_required
def change_quote_status(id):
    """Cambiar estado de una cotización"""
    quote = LaboratoryQuote.query.get_or_404(id)
    new_status = request.form.get('status')
    
    if new_status in ['pendiente', 'aprobada', 'rechazada']:
        quote.status = new_status
        db.session.commit()
        flash(f'Estado de la cotización cambiado a {new_status}', 'success')
    else:
        flash('Estado inválido', 'error')
    
    return redirect(url_for('laboratory.show_quote', id=id))

# API Routes para AJAX

@laboratory_bp.route('/api/exams/categories')
@login_required
def get_exam_categories():
    """Obtener categorías de exámenes"""
    try:
        categories = db.session.query(LaboratoryExam.category).distinct().filter(
            LaboratoryExam.category.isnot(None),
            LaboratoryExam.is_active == True
        ).all()
        
        categories_list = [cat[0] for cat in categories if cat[0]]
        
        return jsonify({
            'success': True,
            'categories': categories_list
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e),
            'categories': []
        })

@laboratory_bp.route('/api/exams/<int:exam_id>')
@login_required
def get_exam_details(exam_id):
    """Obtener detalles de un examen específico"""
    try:
        exam = LaboratoryExam.query.get_or_404(exam_id)
        
        return jsonify({
            'success': True,
            'exam': exam.to_dict()
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e)
        })

# Gestión de Proveedores

@laboratory_bp.route('/providers')
@login_required
def providers_index():
    """Lista de proveedores de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    providers = LaboratoryProvider.query.filter_by(is_active=True).order_by(LaboratoryProvider.name_es).all()
    return render_template('laboratory/providers/index.html', providers=providers)

@laboratory_bp.route('/providers/new', methods=['GET', 'POST'])
@login_required
def new_provider():
    """Crear nuevo proveedor de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name_es = request.form.get('name_es')
            name_en = request.form.get('name_en')
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            contact_person = request.form.get('contact_person')
            phone = request.form.get('phone')
            email = request.form.get('email')
            address = request.form.get('address')
            tax_id = request.form.get('tax_id')
            payment_terms = request.form.get('payment_terms')
            delivery_time_hours = request.form.get('delivery_time_hours')
            
            # Validar campos obligatorios
            if not all([name_es, name_en]):
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('laboratory.new_provider'))
            
            # Crear el proveedor
            provider = LaboratoryProvider(
                name_es=name_es,
                name_en=name_en,
                description_es=description_es,
                description_en=description_en,
                contact_person=contact_person,
                phone=phone,
                email=email,
                address=address,
                tax_id=tax_id,
                payment_terms=payment_terms,
                delivery_time_hours=delivery_time_hours if delivery_time_hours else 24,
                created_by=current_user.id
            )
            
            # Generar código automático
            provider.provider_code = provider.generate_provider_code()
            
            db.session.add(provider)
            db.session.commit()
            
            flash('Proveedor de laboratorio creado exitosamente', 'success')
            return redirect(url_for('laboratory.providers_index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear el proveedor: {str(e)}', 'error')
            return redirect(url_for('laboratory.new_provider'))
    
    return render_template('laboratory/providers/new.html')

@laboratory_bp.route('/providers/<int:id>')
@login_required
def show_provider(id):
    """Ver proveedor de laboratorio específico"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    provider = LaboratoryProvider.query.get_or_404(id)
    return render_template('laboratory/providers/show.html', provider=provider)

@laboratory_bp.route('/providers/<int:id>/delete', methods=['POST'])
@login_required
@require_permission('laboratory')
def delete_provider(id):
    """Eliminar proveedor de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    provider = LaboratoryProvider.query.get_or_404(id)
    
    try:
        # Verificar si tiene precios asociados
        if len(provider.provider_prices) > 0:
            flash('No se puede eliminar el proveedor porque tiene precios asociados. Elimine primero los precios.', 'error')
            return redirect(url_for('laboratory.show_provider', id=id))
        
        db.session.delete(provider)
        db.session.commit()
        flash('Proveedor eliminado exitosamente.', 'success')
        return redirect(url_for('laboratory.providers_index'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar el proveedor: {str(e)}', 'error')
        return redirect(url_for('laboratory.show_provider', id=id))

@laboratory_bp.route('/providers/<int:id>/edit', methods=['GET', 'POST'])
@login_required
def edit_provider(id):
    """Editar proveedor de laboratorio"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    provider = LaboratoryProvider.query.get_or_404(id)
    
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name_es = request.form.get('name_es')
            name_en = request.form.get('name_en')
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            contact_person = request.form.get('contact_person')
            phone = request.form.get('phone')
            email = request.form.get('email')
            address = request.form.get('address')
            tax_id = request.form.get('tax_id')
            payment_terms = request.form.get('payment_terms')
            delivery_time_hours = request.form.get('delivery_time_hours')
            
            # Validar campos obligatorios
            if not all([name_es, name_en]):
                flash('Por favor complete todos los campos obligatorios', 'error')
                return redirect(url_for('laboratory.edit_provider', id=id))
            
            # Actualizar el proveedor
            provider.name_es = name_es
            provider.name_en = name_en
            provider.description_es = description_es
            provider.description_en = description_en
            provider.contact_person = contact_person
            provider.phone = phone
            provider.email = email
            provider.address = address
            provider.tax_id = tax_id
            provider.payment_terms = payment_terms
            provider.delivery_time_hours = delivery_time_hours if delivery_time_hours else 24
            
            db.session.commit()
            
            flash('Proveedor de laboratorio actualizado exitosamente', 'success')
            return redirect(url_for('laboratory.show_provider', id=id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar el proveedor: {str(e)}', 'error')
            return redirect(url_for('laboratory.edit_provider', id=id))
    
    return render_template('laboratory/providers/edit.html', provider=provider)


# API Routes adicionales

@laboratory_bp.route('/api/providers/search')
@login_required
def search_providers():
    """Buscar proveedores de laboratorio"""
    try:
        query = request.args.get('q', '')
        
        if len(query) < 2:
            return jsonify({'success': False, 'message': 'Búsqueda muy corta', 'providers': []})
        
        providers = LaboratoryProvider.query.filter(
            db.or_(
                LaboratoryProvider.name_es.ilike(f'%{query}%'),
                LaboratoryProvider.name_en.ilike(f'%{query}%')
            )
        ).filter_by(is_active=True).limit(20).all()
        
        providers_data = [provider.to_dict() for provider in providers]
        
        return jsonify({
            'success': True,
            'providers': providers_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e),
            'providers': []
        })

@laboratory_bp.route('/exams/<int:exam_id>/provider-prices')
@login_required
@require_permission('laboratory')
def exam_provider_prices(exam_id):
    """Página para gestionar precios de proveedores para un examen específico"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    exam = LaboratoryExam.query.get_or_404(exam_id)
    providers = LaboratoryProvider.query.filter_by(is_active=True).order_by(LaboratoryProvider.name_es).all()
    
    # Obtener precios existentes
    existing_prices = {}
    for price in exam.provider_prices:
        if price.is_active:
            existing_prices[price.laboratory_provider_id] = {
                'cost_price': float(price.cost_price) if price.cost_price else None,
                'urgent_cost_price': float(price.urgent_cost_price) if price.urgent_cost_price else None,
                'delivery_time_hours': int(price.delivery_time_hours) if price.delivery_time_hours else None,
                'urgent_delivery_hours': int(price.urgent_delivery_hours) if price.urgent_delivery_hours else None
            }

    return render_template('laboratory/exams/provider_prices.html', 
                         exam=exam, 
                         providers=providers, 
                         existing_prices=existing_prices)

@laboratory_bp.route('/api/exams/<int:exam_id>/providers')
@login_required
def get_exam_providers(exam_id):
    """Obtener proveedores y precios para un examen específico"""
    try:
        exam = LaboratoryExam.query.get_or_404(exam_id)
        # Corregir: usar list comprehension en lugar de filter_by en InstrumentedList
        provider_prices = [price for price in exam.provider_prices if price.is_active]
        
        providers_data = []
        for price in provider_prices:
            provider_data = price.laboratory_provider.to_dict()
            provider_data['cost_price'] = float(price.cost_price) if price.cost_price else 0.0
            provider_data['urgent_cost_price'] = float(price.urgent_cost_price) if price.urgent_cost_price else None
            provider_data['delivery_time_hours'] = price.delivery_time_hours
            provider_data['urgent_delivery_hours'] = price.urgent_delivery_hours
            providers_data.append(provider_data)
        
        return jsonify({
            'success': True,
            'exam': exam.to_dict(),
            'providers': providers_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e),
            'providers': []
        })

@laboratory_bp.route('/api/exams/<int:exam_id>/provider-prices', methods=['POST'])
@login_required
@require_permission('laboratory')
def save_exam_provider_prices(exam_id):
    """Guardar precios de proveedores para un examen específico"""
    try:
        exam = LaboratoryExam.query.get_or_404(exam_id)
        data = request.get_json()
        if not data or 'prices' not in data:
            return jsonify({
                'success': False,
                'message': 'Datos de precios no proporcionados'
            }), 400
        
        # Procesar cada precio de proveedor
        for price_data in data['prices']:
            provider_id = price_data.get('provider_id')
            cost_price = price_data.get('cost_price')
            urgent_cost_price = price_data.get('urgent_cost_price')
            delivery_time_hours = price_data.get('delivery_time_hours')
            urgent_delivery_hours = price_data.get('urgent_delivery_hours')
            print(f"  - cost_price: {cost_price}")
            print(f"  - urgent_cost_price: {urgent_cost_price}")
            print(f"  - delivery_time_hours: {delivery_time_hours}")
            print(f"  - urgent_delivery_hours: {urgent_delivery_hours}")
            
            # Validar datos requeridos
            if not provider_id or not cost_price or cost_price <= 0:
                continue
            
            # Validar que el proveedor existe
            provider = LaboratoryProvider.query.get(provider_id)
            if not provider:
                continue
            
            # Buscar precio existente
            existing_price = LaboratoryProviderPrice.query.filter_by(
                laboratory_exam_id=exam_id,
                laboratory_provider_id=provider_id
            ).first()
            
            if existing_price:
                # Actualizar precio existente
                existing_price.cost_price = cost_price
                existing_price.urgent_cost_price = urgent_cost_price
                existing_price.delivery_time_hours = delivery_time_hours
                existing_price.urgent_delivery_hours = urgent_delivery_hours
                existing_price.updated_at = get_current_local_time()
            else:
                # Crear nuevo precio
                new_price = LaboratoryProviderPrice(
                    laboratory_exam_id=exam_id,
                    laboratory_provider_id=provider_id,
                    cost_price=cost_price,
                    urgent_cost_price=urgent_cost_price,
                    delivery_time_hours=delivery_time_hours,
                    urgent_delivery_hours=urgent_delivery_hours,
                    is_active=True,
                    created_by=current_user.id
                )
                db.session.add(new_price)
        
        db.session.commit()
        
        # Verificar que los datos se guardaron correctamente
        saved_prices = LaboratoryProviderPrice.query.filter_by(
            laboratory_exam_id=exam_id,
            is_active=True
        ).all()
        
        for price in saved_prices:
            print(f"  - Cost: {price.cost_price}")
            print(f"  - Urgent Cost: {price.urgent_cost_price}")
            print(f"  - Delivery Time: {price.delivery_time_hours}")
            print(f"  - Urgent Delivery Time: {price.urgent_delivery_hours}")
        
        return jsonify({
            'success': True,
            'message': 'Precios de proveedores guardados exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al guardar precios: {str(e)}'
        }), 500

@laboratory_bp.route('/api/exams/<int:exam_id>/provider-prices/<int:provider_id>', methods=['DELETE'])
@login_required
@require_permission('laboratory')
def delete_exam_provider_price(exam_id, provider_id):
    """Eliminar precio de proveedor para un examen específico"""
    try:
        price = LaboratoryProviderPrice.query.filter_by(
            laboratory_exam_id=exam_id,
            laboratory_provider_id=provider_id
        ).first()
        
        if not price:
            return jsonify({
                'success': False,
                'message': 'Precio no encontrado'
            }), 404
        
        db.session.delete(price)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Precio eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al eliminar precio: {str(e)}'
        }), 500

# API Routes para Atención Médica

@laboratory_bp.route('/api/exams/search')
@login_required
def api_search_exams():
    """API para buscar exámenes de laboratorio con búsqueda mejorada"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query or len(query) < 2:
            return jsonify({'success': False, 'message': 'Búsqueda muy corta', 'exams': []})
        
        # Búsqueda más inteligente: priorizar coincidencias exactas y al inicio
        query_lower = query.lower()
        
        # Buscar exámenes activos con múltiples criterios de relevancia
        exams = LaboratoryExam.query.filter(
            LaboratoryExam.is_active == True,
            db.or_(
                # Coincidencia exacta en nombre
                LaboratoryExam.name_es.ilike(f'{query}%'),
                # Coincidencia en código
                LaboratoryExam.exam_code.ilike(f'%{query}%'),
                # Coincidencia parcial en nombre
                LaboratoryExam.name_es.ilike(f'%{query}%'),
                # Coincidencia en descripción (menor prioridad)
                LaboratoryExam.description_es.ilike(f'%{query}%')
            )
        ).order_by(
            # Priorizar: código exacto, nombre que empiece con query, luego otros
            db.case(
                (LaboratoryExam.exam_code.ilike(f'{query}%'), 1),
                (LaboratoryExam.name_es.ilike(f'{query}%'), 2),
                else_=3
            ),
            LaboratoryExam.name_es
        ).limit(15).all()
        
        results = []
        for exam in exams:
            results.append({
                'id': exam.id,
                'name_es': exam.name_es or '',
                'description_es': exam.description_es or '',
                'exam_code': exam.exam_code or '',
                'base_price': float(exam.base_price or 0),
                'urgent_price': float(exam.urgent_price or 0),
                'insurance_price': float(exam.insurance_price or 0),
                'category': exam.category or ''
            })
        
        return jsonify({'success': True, 'exams': results})
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error en búsqueda: {str(e)}'
        }), 500

@laboratory_bp.route('/api/quotes/create', methods=['POST'])
@login_required
def api_create_quote():
    """API para crear cotización desde atención médica"""
    try:
        data = request.get_json()
        
        medical_attention_id = data.get('medical_attention_id')
        patient_id = data.get('patient_id')
        exam_items = data.get('exam_items', [])
        urgent_delivery = data.get('urgent_delivery', False)
        insurance_coverage = data.get('insurance_coverage', False)
        
        if not exam_items:
            return jsonify({
                'success': False,
                'message': 'Debe seleccionar al menos un examen'
            }), 400
        
        # Calcular total
        total_amount = 0
        quote_items = []
        
        for item in exam_items:
            exam_id = item.get('exam_id')
            quantity = item.get('quantity', 1)
            
            exam = LaboratoryExam.query.get(exam_id)
            if not exam:
                continue
            
            # Determinar precio
            if insurance_coverage and exam.insurance_price:
                price = float(exam.insurance_price)
            elif urgent_delivery and exam.urgent_price:
                price = float(exam.urgent_price)
            else:
                price = float(exam.base_price or 0)
            
            item_total = price * quantity
            total_amount += item_total
            
            quote_items.append({
                'exam': exam,
                'price': price,
                'quantity': quantity,
                'total': item_total
            })
        
        # Crear cotización
        quote = LaboratoryQuote(
            patient_id=patient_id,
            medical_attention_id=medical_attention_id,
            total_amount=total_amount,
            created_by=current_user.id
        )
        
        # Generar código de cotización
        quote.quote_code = quote.generate_quote_code()
        
        db.session.add(quote)
        db.session.flush()
        
        # Crear items
        for item_data in quote_items:
            exam = item_data['exam']
            price = item_data['price']
            quantity = item_data['quantity']
            total = item_data['total']
            
            quote_item = LaboratoryQuoteItem(
                laboratory_quote_id=quote.id,
                laboratory_exam_id=exam.id,
                exam_name=exam.name_es,
                exam_description=exam.description_es,
                item_name=exam.name_es,
                item_description=exam.description_es,
                unit_price=price,
                quantity=quantity,
                total_price=total
            )
            db.session.add(quote_item)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Cotización creada exitosamente',
            'quote': {
                'id': quote.id,
                'quote_code': quote.quote_code,
                'total_amount': float(quote.total_amount),
                'currency': quote.currency
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al crear cotización: {str(e)}'
        }), 500

@laboratory_bp.route('/api/quotes/<int:medical_attention_id>')
@login_required
def api_get_quotes_for_attention(medical_attention_id):
    """API para obtener cotizaciones de una atención médica"""
    try:
        quotes = LaboratoryQuote.query.filter_by(
            medical_attention_id=medical_attention_id
        ).all()
        
        results = []
        for quote in quotes:
            results.append({
                'id': quote.id,
                'quote_code': quote.quote_code,
                'total_amount': float(quote.total_amount),
                'currency': quote.currency,
                'status': quote.status,
                'created_at': quote.created_at.isoformat(),
                'items': [
                    {
                        'id': item.id,
                        'exam_name': item.exam_name,
                        'description': item.item_description,
                        'unit_price': float(item.unit_price),
                        'quantity': item.quantity,
                        'total_price': float(item.total_price)
                    }
                    for item in quote.quote_items
                ]
            })
        
        return jsonify({'quotes': results})
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener cotizaciones: {str(e)}'
        }), 500

# ============================================================================
# EXPORTACIÓN A EXCEL Y CSV
# ============================================================================

@laboratory_bp.route('/exams/export/excel')
@login_required
@require_permission('laboratory')
def export_exams_excel():
    """Exportar exámenes de laboratorio a Excel con todas las tarifas por proveedor"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    try:
        print("Iniciando exportación de exámenes de laboratorio a Excel...")
        
        # Obtener todos los exámenes con sus precios de proveedores
        exams = LaboratoryExam.query.filter_by(is_active=True).order_by(LaboratoryExam.name_es).all()
        providers = LaboratoryProvider.query.filter_by(is_active=True).order_by(LaboratoryProvider.name_es).all()
        
        print(f"Encontrados {len(exams)} exámenes y {len(providers)} proveedores")
        
        # Crear libro de Excel
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Exámenes de Laboratorio"
        
        # Configurar columnas básicas
        columns = [
            ("ID", 8),
            ("Código", 15),
            ("Nombre Español", 30),
            ("Nombre Inglés", 30),
            ("Categoría", 20),
            ("Subcategoría", 20),
            ("Precio Base", 15),
            ("Precio Urgente", 15),
            ("Precio Seguro", 15),
            ("Tiempo Entrega (h)", 15),
            ("Tiempo Urgente (h)", 15),
            ("Requiere Ayuno", 15),
            ("Código Metro", 15),
            ("Estado", 10)
        ]
        
        # Agregar columnas de proveedores
        for provider in providers:
            columns.append((f"Costo {provider.name_es}", 15))
            columns.append((f"Costo Urgente {provider.name_es}", 15))
        
        # Escribir encabezados
        for col_num, (column_title, width) in enumerate(columns, 1):
            cell = ws.cell(row=1, column=col_num, value=column_title)
            cell.font = Font(bold=True)
            ws.column_dimensions[get_column_letter(col_num)].width = width
        
        print("Encabezados Excel escritos")
        
        # Escribir datos de exámenes
        for row_num, exam in enumerate(exams, 2):
            # Datos básicos del examen
            basic_data = [
                exam.id,
                exam.exam_code,
                exam.name_es,
                exam.name_en,
                exam.category or "",
                exam.subcategory or "",
                exam.base_price or 0,
                exam.urgent_price or 0,
                exam.insurance_price or 0,
                exam.delivery_time_hours or 0,
                exam.urgent_delivery_hours or 0,
                "Sí" if exam.fasting_required else "No",
                exam.metropolylab_code or "",
                "Activo" if exam.is_active else "Inactivo"
            ]
            
            # Escribir datos básicos
            for col_num, value in enumerate(basic_data, 1):
                cell = ws.cell(row=row_num, column=col_num, value=value)
                if col_num in [7, 8, 9]:  # Columnas de precios
                    cell.number_format = '#,##0.00'
                cell.border = Border(
                    left=Side(style='thin'),
                    right=Side(style='thin'),
                    top=Side(style='thin'),
                    bottom=Side(style='thin')
                )
            
            # Obtener precios para cada proveedor
            provider_prices = {price.laboratory_provider_id: price for price in exam.provider_prices if price.is_active}
            
            # Escribir precios por proveedor
            for col_num, provider in enumerate(providers, len(basic_data) + 1):
                price_obj = provider_prices.get(provider.id)
                if price_obj:
                    cost_price = price_obj.cost_price or 0
                    urgent_cost_price = price_obj.urgent_cost_price or 0
                    
                    # Precio normal
                    cell = ws.cell(row=row_num, column=col_num, value=cost_price)
                    cell.number_format = '#,##0.00'
                    cell.border = Border(
                        left=Side(style='thin'),
                        right=Side(style='thin'),
                        top=Side(style='thin'),
                        bottom=Side(style='thin')
                    )
                    
                    # Precio urgente
                    cell = ws.cell(row=row_num, column=col_num + 1, value=urgent_cost_price)
                    cell.number_format = '#,##0.00'
                    cell.border = Border(
                        left=Side(style='thin'),
                        right=Side(style='thin'),
                        top=Side(style='thin'),
                        bottom=Side(style='thin')
                    )
                else:
                    # Sin precio
                    cell = ws.cell(row=row_num, column=col_num, value="")
                    cell.border = Border(
                        left=Side(style='thin'),
                        right=Side(style='thin'),
                        top=Side(style='thin'),
                        bottom=Side(style='thin')
                    )
                    cell = ws.cell(row=row_num, column=col_num + 1, value="")
                    cell.border = Border(
                        left=Side(style='thin'),
                        right=Side(style='thin'),
                        top=Side(style='thin'),
                        bottom=Side(style='thin')
                    )
        
        print(f"Datos Excel escritos para {len(exams)} exámenes")
        
        # Crear archivo en memoria
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        print(f"Archivo Excel creado, tamaño: {output.getbuffer().nbytes} bytes")
        
        # Preparar respuesta
        filename = f"examenes_laboratorio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        
        return Response(
            output.getvalue(),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            }
        )
        
    except Exception as e:
        print(f"Error al exportar exámenes a Excel: {str(e)}")
        import traceback
        traceback.print_exc()
        
        return jsonify({
            'error': True,
            'message': f'Error al exportar exámenes a Excel: {str(e)}',
            'details': str(e)
        }), 500

@laboratory_bp.route('/exams/export/csv')
@login_required
@require_permission('laboratory')
def export_exams_csv():
    """Exportar exámenes de laboratorio a CSV con todas las tarifas por proveedor"""
    # Verificar que el usuario no sea personal médico
    if current_user.is_medical_staff():
        flash('No tiene permisos para acceder a esta sección', 'error')
        return redirect(url_for('laboratory.index'))
    try:
        print("Iniciando exportación de exámenes de laboratorio a CSV...")
        
        # Obtener todos los exámenes con sus precios de proveedores
        exams = LaboratoryExam.query.filter_by(is_active=True).order_by(LaboratoryExam.name_es).all()
        providers = LaboratoryProvider.query.filter_by(is_active=True).order_by(LaboratoryProvider.name_es).all()
        
        print(f"Encontrados {len(exams)} exámenes y {len(providers)} proveedores")
        
        # Crear contenido CSV
        output = io.StringIO()
        writer = csv.writer(output)
        
        # Escribir encabezados
        headers = [
            "ID", "Código", "Nombre Español", "Nombre Inglés", 
            "Categoría", "Subcategoría", "Precio Base", "Precio Urgente", 
            "Precio Seguro", "Tiempo Entrega (h)", "Tiempo Urgente (h)",
            "Requiere Ayuno", "Código Metro", "Estado"
        ]
        
        # Agregar columnas de proveedores
        for provider in providers:
            headers.append(f"Costo {provider.name_es}")
            headers.append(f"Costo Urgente {provider.name_es}")
        
        writer.writerow(headers)
        print("Encabezados CSV escritos")
        
        # Escribir datos de exámenes
        for exam in exams:
            # Datos básicos del examen
            row_data = [
                exam.id,
                exam.exam_code,
                exam.name_es,
                exam.name_en,
                exam.category or "",
                exam.subcategory or "",
                exam.base_price or 0,
                exam.urgent_price or 0,
                exam.insurance_price or 0,
                exam.delivery_time_hours or 0,
                exam.urgent_delivery_hours or 0,
                "Sí" if exam.fasting_required else "No",
                exam.metropolylab_code or "",
                "Activo" if exam.is_active else "Inactivo"
            ]
            
            # Obtener precios para cada proveedor
            provider_prices = {price.laboratory_provider_id: price for price in exam.provider_prices if price.is_active}
            
            # Agregar precios por proveedor
            for provider in providers:
                price_obj = provider_prices.get(provider.id)
                if price_obj:
                    cost_price = price_obj.cost_price or 0
                    urgent_cost_price = price_obj.urgent_cost_price or 0
                    row_data.append(str(cost_price))
                    row_data.append(str(urgent_cost_price))
                else:
                    row_data.append("")
                    row_data.append("")
            
            writer.writerow(row_data)
        
        print(f"Datos CSV escritos para {len(exams)} exámenes")
        
        # Preparar respuesta
        filename = f"examenes_laboratorio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'text/csv; charset=utf-8'
            }
        )
        
    except Exception as e:
        print(f"Error al exportar exámenes a CSV: {str(e)}")
        import traceback
        traceback.print_exc()
        
        return jsonify({
            'error': True,
            'message': f'Error al exportar exámenes a CSV: {str(e)}',
            'details': str(e)
        }), 500
