"""
API Routes para GUESTMEDICAL
Endpoints para servicios, fórmulas, inventario y laboratorio
"""

from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from extensions import db
from models.service import Service
from models.formula import Formula
from models.inventory import InventoryItem
from models.laboratory import LaboratoryExam
from models.service_category import ServiceCategory, Hotel
from datetime import datetime, timezone
import pytz
import requests
from deep_translator import GoogleTranslator
from sqlalchemy import or_
from models.cie10_diagnosis import CIE10Diagnosis
translation_cache = {}


def translate_texts_to_es(texts):
    """Traducir lista de textos inglés -> español con caché simple."""
    if not texts:
        return []

    texts = [text or '' for text in texts]
    missing = [text for text in texts if text not in translation_cache]

    if missing:
        try:
            translator = GoogleTranslator(source='en', target='es')
            translations = translator.translate_batch(missing)
            for original, translated in zip(missing, translations):
                translation_cache[original] = translated.strip() if translated else original
        except Exception as exc:  # pylint: disable=broad-except
            current_app.logger.warning(f"Fallo al traducir textos CIE10: {exc}")
            for original in missing:
                translation_cache.setdefault(original, original)

    return [translation_cache.get(text, text) for text in texts]

api_bp = Blueprint('api', __name__, url_prefix='/api')

# ===== FUNCIONES HELPER =====

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

def parse_datetime_from_frontend(datetime_str):
    """
    Convertir datetime del frontend (datetime-local) a datetime para guardar en BD
    El frontend envía datetime en formato local sin timezone info.
    Asumimos que la hora enviada está en la zona horaria del servidor (Ecuador).
    Guardamos como naive datetime en hora local de Ecuador para evitar conversiones automáticas.
    """
    if not datetime_str:
        return None
    
    try:
        # Parsear la fecha/hora del frontend (formato: YYYY-MM-DDTHH:MM sin timezone)
        if 'T' in datetime_str:
            dt = datetime.fromisoformat(datetime_str)
        else:
            # Si viene con formato diferente, intentar parsear
            dt = datetime.fromisoformat(datetime_str.replace('Z', '+00:00'))
        
        # Asignar zona horaria de Ecuador y luego convertir a naive
        # Esto asegura que guardamos la hora local de Ecuador sin timezone
        # IMPORTANTE: Guardamos como naive datetime en hora local de Ecuador
        # para evitar conversiones automáticas de SQLAlchemy a UTC
        server_tz = get_server_timezone()
        dt_localized = server_tz.localize(dt)
        
        # Retornar como naive datetime (sin timezone) en hora local de Ecuador
        # Esto es consistente con cómo se guardan otras fechas en el sistema
        return dt_localized.replace(tzinfo=None)
    except (ValueError, AttributeError) as e:
        # Si hay error al parsear, intentar con formato alternativo
        try:
            # Intentar parsear como datetime estándar
            dt = datetime.strptime(datetime_str, '%Y-%m-%dT%H:%M')
            server_tz = get_server_timezone()
            dt_localized = server_tz.localize(dt)
            return dt_localized.replace(tzinfo=None)
        except:
            raise ValueError(f'Formato de fecha/hora inválido: {datetime_str}')

def format_datetime_for_frontend(dt):
    """
    Formatear datetime para el frontend (datetime-local)
    Las fechas se guardan como naive datetime en hora local de Ecuador.
    Asumimos que las fechas sin timezone ya están en la zona horaria del servidor (Ecuador).
    Formatea para input datetime-local (YYYY-MM-DDTHH:MM)
    """
    if not dt:
        return None
    
    # Si no tiene timezone, asumir que ya está en la zona horaria de Ecuador
    # (porque se guardó con parse_datetime_from_frontend que usa timezone de Ecuador)
    if dt.tzinfo is None:
        # Asumir que la fecha ya está en la zona horaria de Ecuador
        server_tz = get_server_timezone()
        dt = server_tz.localize(dt)
    
    # Si tiene timezone, convertir a Ecuador
    server_tz = get_server_timezone()
    dt_local = dt.astimezone(server_tz)
    
    # Formatear para input datetime-local (sin timezone info)
    return dt_local.strftime('%Y-%m-%dT%H:%M')

def get_service_category_from_location(location_category):
    """
    Mapea la location_category de la atención médica a un service_category_id
    """
    if not location_category:
        return 2  # Categoría estándar por defecto
    
    # Mapeo de location_category a service_category_id basado en los nombres reales
    category_mapping = {
        'CATEGORÍA 1 - HOTELES PREMIUM': 1,
        'CATEGORÍA 2 - HOTELES ESTÁNDAR': 2, 
        'CATEGORÍA 3 - HOTELES ECONÓMICOS': 3,
        'NACIONALES': 5,
        'HOSPITAL': 4,
        'EMERGENCIA': 5,
        'CLÍNICA': 6,
        'DOMICILIO': 7
    }
    
    # Buscar coincidencia exacta primero
    category_id = category_mapping.get(location_category)
    
    # Si no hay coincidencia exacta, buscar por palabras clave
    if not category_id:
        location_lower = location_category.lower()
        if 'premium' in location_lower or 'categoría 1' in location_lower:
            category_id = 1
        elif 'estándar' in location_lower or 'categoría 2' in location_lower:
            category_id = 2
        elif 'económicos' in location_lower or 'categoría 3' in location_lower:
            category_id = 3
        elif 'nacionales' in location_lower:
            category_id = 5
        elif 'hospital' in location_lower:
            category_id = 4
        elif 'emergencia' in location_lower:
            category_id = 5
        elif 'clínica' in location_lower:
            category_id = 6
        elif 'domicilio' in location_lower:
            category_id = 7
        else:
            category_id = 2  # Categoría estándar por defecto
    
    # Verificar que la categoría existe en la base de datos
    category = ServiceCategory.query.get(category_id)
    if not category or not category.is_active:
        # Si no existe o no está activa, usar la primera categoría activa disponible
        default_category = ServiceCategory.query.filter_by(is_active=True).first()
        if default_category:
            category_id = default_category.id
        else:
            category_id = 1  # Fallback
    
    return category_id

# ===== RUTAS DE BÚSQUEDA =====

@api_bp.route('/services')
@login_required
def get_services():
    """Obtener lista de servicios"""
    try:
        services = Service.query.filter_by(is_active=True).all()
        return jsonify({
            'success': True,
            'services': [{
                'id': service.id,
                'name': service.name_es,
                'name_es': service.name_es,
                'name_en': service.name_en,
                'description': service.description_es,
                'description_es': service.description_es,
                'description_en': service.description_en,
                'base_price': float(service.base_price) if service.base_price else 0
            } for service in services]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/services/search')
@login_required
def search_services():
    """Buscar servicios por nombre"""
    try:
        query = request.args.get('q', '').strip()
        if not query:
            services = Service.query.filter_by(is_active=True).limit(20).all()
        else:
            services = Service.query.filter(
                Service.is_active == True,
                (Service.name_es.ilike(f'%{query}%') | 
                 Service.name_en.ilike(f'%{query}%') |
                 Service.description_es.ilike(f'%{query}%') |
                 Service.description_en.ilike(f'%{query}%'))
            ).limit(20).all()
        
        return jsonify({
            'success': True,
            'services': [{
                'id': service.id,
                'name': service.name_es,
                'name_es': service.name_es,
                'name_en': service.name_en,
                'description': service.description_es,
                'description_es': service.description_es,
                'description_en': service.description_en,
                'base_price': float(service.base_price) if service.base_price else 0
            } for service in services]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/services/<int:service_id>/price')
@login_required
def get_service_price(service_id):
    """Obtener el precio de un servicio considerando la ubicación (hotel)"""
    try:
        hotel_id = request.args.get('hotel_id', type=int)

        service = Service.query.get_or_404(service_id)
        unit_price = float(service.base_price) if service.base_price else 0.0
        source = 'base_price'
        category_payload = None

        if hotel_id:
            hotel = Hotel.query.get(hotel_id)
            if not hotel or not hotel.is_active:
                return jsonify({'success': False, 'message': 'Hotel no encontrado o inactivo'}), 404

            category = hotel.service_category
            category_id = category.id if category else None
            multiplier = float(category.price_multiplier) if category and category.price_multiplier else 1.0
            category_payload = {
                'id': category_id,
                'name': category.name if category else 'Sin categoría',
                'multiplier': multiplier
            }

            # Intentar obtener precio específico por categoría
            if category_id:
                price_for_category = service.get_price_for_category(category_id)
                if price_for_category is not None:
                    unit_price = float(price_for_category)
                    source = 'category_price'
                elif service.base_price is not None:
                    unit_price = float(service.base_price) * multiplier
                    source = 'multiplier'
            elif service.base_price is not None:
                unit_price = float(service.base_price) * multiplier
                source = 'multiplier'

        return jsonify({
            'success': True,
            'service_id': service.id,
            'name_es': service.name_es,
            'name_en': service.name_en,
            'unit_price': round(unit_price, 2),
            'currency': 'USD',
            'source': source,
            'category': category_payload
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/formulas')
@login_required
def get_formulas():
    """Obtener lista de fórmulas"""
    try:
        formulas = Formula.query.filter_by(is_active=True).all()
        return jsonify({
            'success': True,
            'formulas': [{
                'id': formula.id,
                'name': formula.name,
                'description': formula.description,
                'base_price': 0  # Las fórmulas no tienen precio base
            } for formula in formulas]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/medical-items')
@login_required
def get_medical_items():
    """Obtener lista de medical items disponibles para fórmulas"""
    try:
        from models.inventory import InventoryItem
        items = InventoryItem.query.filter_by(is_active=True).all()
        return jsonify({
            'success': True,
            'items': [{
                'id': item.id,
                'name': item.name,
                'description': item.description,
                'item_code': item.item_code
            } for item in items]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/formulas', methods=['POST'])
@login_required
def create_formula():
    """Crear nueva fórmula con validación de items"""
    try:
        data = request.get_json()
        name = data.get('name')
        description = data.get('description', '')
        category = data.get('category', '')
        items = data.get('items', [])  # Array de {item_id, quantity}
        
        if not name:
            return jsonify({'success': False, 'message': 'Nombre de fórmula requerido'}), 400
        
        if not items:
            return jsonify({'success': False, 'message': 'Debe agregar al menos un elemento a la fórmula'}), 400
        
        # Validar que todos los items existen
        from models.inventory import InventoryItem
        item_ids = [item['item_id'] for item in items]
        existing_items = InventoryItem.query.filter(
            InventoryItem.id.in_(item_ids),
            InventoryItem.is_active == True
        ).all()
        
        existing_ids = {item.id for item in existing_items}
        missing_ids = set(item_ids) - existing_ids
        
        if missing_ids:
            return jsonify({
                'success': False, 
                'message': f'Los siguientes items no existen o están inactivos: {list(missing_ids)}'
            }), 400
        
        # Crear la fórmula
        from models.formula import Formula, FormulaItem
        from extensions import db
        
        formula = Formula(
            name=name,
            description=description,
            category=category,
            created_by=current_user.id
        )
        
        db.session.add(formula)
        db.session.flush()  # Para obtener el ID de la fórmula
        
        # Crear los items de la fórmula
        for item_data in items:
            formula_item = FormulaItem(
                formula_id=formula.id,
                item_id=item_data['item_id'],
                quantity=item_data.get('quantity', 1),
                notes=item_data.get('notes', '')
            )
            db.session.add(formula_item)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Fórmula creada correctamente',
            'formula': {
                'id': formula.id,
                'name': formula.name,
                'description': formula.description
            }
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/formulas/search')
@login_required
def search_formulas():
    """Buscar fórmulas por nombre"""
    try:
        query = request.args.get('q', '').strip()
        if not query:
            formulas = Formula.query.filter_by(is_active=True).limit(20).all()
        else:
            formulas = Formula.query.filter(
                Formula.is_active == True,
                (Formula.name.ilike(f'%{query}%') | 
                 Formula.description.ilike(f'%{query}%'))
            ).limit(20).all()
        
        return jsonify({
            'success': True,
            'formulas': [{
                'id': formula.id,
                'name': formula.name,
                'description': formula.description,
                'base_price': 0
            } for formula in formulas]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/inventory-items')
@login_required
def get_inventory_items():
    """Obtener lista de items de inventario"""
    try:
        # Obtener parámetros de ubicación si se proporcionan
        location_id = request.args.get('location_id')
        medical_attention_id = request.args.get('medical_attention_id')
        
        items = InventoryItem.query.filter_by(is_active=True).all()
        
        # Si se especifica una ubicación, filtrar solo items disponibles en esa ubicación
        if location_id:
            from models.location import LocationStock
            location_stocks = LocationStock.query.filter_by(location_id=location_id).all()
            available_items = {stock.inventory_item_id: stock for stock in location_stocks}
            
            filtered_items = []
            for item in items:
                if item.id in available_items:
                    stock_info = available_items[item.id]
                    if stock_info.current_stock > 0:  # Solo items con stock > 0
                        filtered_items.append({
                            'id': item.id,
                            'name': item.name,
                            'description': item.description,
                            'sale_price': float(item.sale_price) if item.sale_price else 0,
                            'current_stock': stock_info.current_stock,
                            'unit_measure': item.unit_measure,
                            'minimum_stock': stock_info.minimum_stock,
                            'location_stock': stock_info.current_stock
                        })
            items_data = filtered_items
        else:
            # Comportamiento original para compatibilidad
            items_data = [{
                'id': item.id,
                'name': item.name,
                'description': item.description,
                'sale_price': float(item.sale_price) if item.sale_price else 0,
                'current_stock': item.get_current_stock(),
                'unit_measure': item.unit_measure,
                'minimum_stock': item.minimum_stock
            } for item in items]
        
        return jsonify({
            'success': True,
            'inventory_items': items_data
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/locations/available')
@login_required
def get_available_locations():
    """Obtener ubicaciones disponibles para asignar a atenciones médicas"""
    try:
        from models.location import Location
        from models.inventory import EmergencyBag
        
        # Obtener solo las maletas y cajas desde emergency_bags (NO desde locations)
        # Las locations de tipo maleta/caja son solo para el sistema de inventario interno
        emergency_bags = EmergencyBag.query.filter_by(is_active=True).all()
        
        return jsonify({
            'success': True,
            'locations': [{
                'id': bag.id,
                'name': bag.name,
                'location_code': bag.bag_code,
                'location_type': 'emergency_bag' if bag.bag_type == 'emergency' else 'hospitalization_box',
                'description': bag.description,
                'current_status': 'occupied' if bag.is_occupied else 'available'
            } for bag in emergency_bags]
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/medical-attention/<int:attention_id>/assign-location', methods=['POST'])
@login_required
def assign_location_to_attention(attention_id):
    """Asignar una ubicación (maleta/caja) a una atención médica"""
    try:
        from models.medical_attention import MedicalAttention
        from models.inventory import EmergencyBag
        
        data = request.get_json()
        location_id = data.get('location_id')  # En realidad es emergency_bag_id
        
        if not location_id:
            return jsonify({'success': False, 'message': 'ID de ubicación requerido'}), 400
        
        # Verificar que la atención médica existe
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar que la emergency_bag existe (las locations de tipo maleta/caja son solo para inventario)
        emergency_bag = EmergencyBag.query.get_or_404(location_id)
        
        # Asignar la emergency_bag a la atención
        attention.emergency_bag_id = location_id
        if emergency_bag:
            emergency_bag.is_occupied = True
            emergency_bag.current_location = f"Atención {attention.attention_code}"
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Ubicación {emergency_bag.name} asignada exitosamente',
            'location': {
                'id': emergency_bag.id,
                'name': emergency_bag.name,
                'location_code': emergency_bag.bag_code,
                'description': emergency_bag.description
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/inventory-items/search')
@login_required
def search_inventory_items():
    """Buscar items de inventario por nombre"""
    try:
        query = request.args.get('q', '').strip()
        location_id = request.args.get('location_id')
        
        if not query:
            items = InventoryItem.query.filter_by(is_active=True).limit(20).all()
        else:
            items = InventoryItem.query.filter(
                InventoryItem.is_active == True,
                (InventoryItem.name.ilike(f'%{query}%') | 
                 InventoryItem.description.ilike(f'%{query}%'))
            ).limit(20).all()
        
        # Si se especifica una ubicación, filtrar solo items disponibles en esa ubicación
        if location_id:
            from models.location import LocationStock
            location_stocks = LocationStock.query.filter_by(location_id=location_id).all()
            available_items = {stock.inventory_item_id: stock for stock in location_stocks}
            
            filtered_items = []
            for item in items:
                if item.id in available_items:
                    stock_info = available_items[item.id]
                    if stock_info.current_stock > 0:  # Solo items con stock > 0
                        filtered_items.append({
                            'id': item.id,
                            'name': item.name,
                            'description': item.description,
                            'sale_price': float(item.sale_price) if item.sale_price else 0,
                            'current_stock': stock_info.current_stock,
                            'unit_measure': item.unit_measure,
                            'minimum_stock': stock_info.minimum_stock,
                            'location_stock': stock_info.current_stock
                        })
            items_data = filtered_items
        else:
            # Comportamiento original para compatibilidad
            items_data = [{
                'id': item.id,
                'name': item.name,
                'description': item.description,
                'sale_price': float(item.sale_price) if item.sale_price else 0,
                'current_stock': item.get_current_stock(),
                'unit_measure': item.unit_measure,
                'minimum_stock': item.minimum_stock
            } for item in items]
        
        return jsonify({
            'success': True,
            'inventory_items': items_data
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/laboratory-exams')
@login_required
def get_laboratory_exams():
    """Obtener lista de exámenes de laboratorio"""
    try:
        exams = LaboratoryExam.query.filter_by(is_active=True).all()
        return jsonify({
            'success': True,
            'laboratory_exams': [{
                'id': exam.id,
                'name': exam.name_es,
                'name_es': exam.name_es,
                'description': exam.description_es,
                'description_es': exam.description_es,
                'base_price': float(exam.base_price) if exam.base_price else 0,
                'urgent_price': float(exam.urgent_price) if exam.urgent_price else 0,
                'insurance_price': float(exam.insurance_price) if exam.insurance_price else 0
            } for exam in exams]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/laboratory-exams/search')
@login_required
def search_laboratory_exams():
    """Buscar exámenes de laboratorio por nombre"""
    try:
        query = request.args.get('q', '').strip()
        if not query:
            exams = LaboratoryExam.query.filter_by(is_active=True).limit(20).all()
        else:
            exams = LaboratoryExam.query.filter(
                LaboratoryExam.is_active == True,
                (LaboratoryExam.name_es.ilike(f'%{query}%') | 
                 LaboratoryExam.name_en.ilike(f'%{query}%') |
                 LaboratoryExam.description_es.ilike(f'%{query}%') |
                 LaboratoryExam.description_en.ilike(f'%{query}%'))
            ).limit(20).all()
        
        return jsonify({
            'success': True,
            'laboratory_exams': [{
                'id': exam.id,
                'name': exam.name_es,
                'name_es': exam.name_es,
                'description': exam.description_es,
                'description_es': exam.description_es,
                'base_price': float(exam.base_price) if exam.base_price else 0,
                'urgent_price': float(exam.urgent_price) if exam.urgent_price else 0,
                'insurance_price': float(exam.insurance_price) if exam.insurance_price else 0
            } for exam in exams]
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


# ===== RUTAS PARA AGREGAR ITEMS =====

@api_bp.route('/medical-attention/<int:attention_id>/add-service', methods=['POST'])
@login_required
def add_service_to_attention(attention_id):
    """Agregar servicio a atención médica"""
    try:
        data = request.get_json()
        service_id = data.get('service_id')
        quantity = data.get('quantity', 1)

        if not service_id:
            return jsonify({'success': False, 'message': 'ID de servicio requerido'}), 400

        # Verificar que la atención médica existe
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar que el servicio existe
        service = Service.query.get_or_404(service_id)
        
        # Obtener la categoría de servicio basada en la location_category de la atención
        category_id = get_service_category_from_location(attention.location_category)
        
        # Calcular precio según la categoría
        unit_price = service.get_price_for_category(category_id) or 0.0
        total_price = unit_price * quantity
        
        # Crear relación
        from models.medical_attention import MedicalAttentionService
        from extensions import db
        
        # NUEVA LÓGICA: Siempre crear un nuevo registro individual
        # Esto permite que múltiples personas puedan ejecutar el mismo servicio
        attention_service = MedicalAttentionService(
            medical_attention_id=attention_id,
            service_id=service_id,
            quantity=quantity,  # Siempre 1 para servicios individuales
            unit_price=unit_price,
            total_price=total_price,
            created_by=current_user.id
        )
        db.session.add(attention_service)
        db.session.commit()
        
        message = f'Servicio "{service.name_es}" agregado correctamente'
        
        return jsonify({
            'success': True,
            'message': message,
            'service': {
                'id': service.id,
                'name': service.name_es,
                'quantity': quantity,
                'unit_price': float(unit_price),
                'total_price': float(total_price),
                'category_id': category_id
            }
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@api_bp.route('/medical-attention/<int:attention_id>/add-formula', methods=['POST'])
@login_required
def add_formula_to_attention(attention_id):
    """Agregar fórmula a atención médica"""
    try:
        data = request.get_json()
        formula_id = data.get('formula_id')
        quantity = data.get('quantity', 1)

        if not formula_id:
            return jsonify({'success': False, 'message': 'ID de fórmula requerido'}), 400

        # Verificar que la atención médica existe
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar que la fórmula existe
        formula = Formula.query.get_or_404(formula_id)
        
        # Crear relación
        from models.medical_attention import MedicalAttentionFormula
        from extensions import db
        
        # Verificar si ya existe esta fórmula en la atención
        existing_formula = MedicalAttentionFormula.query.filter_by(
            medical_attention_id=attention_id,
            formula_id=formula_id
        ).first()
        
        if existing_formula:
            # Si ya existe, actualizar la cantidad
            existing_formula.quantity += quantity
            db.session.commit()
            message = f'Cantidad de fórmula actualizada (total: {existing_formula.quantity})'
        else:
            # Si no existe, crear nueva relación
            attention_formula = MedicalAttentionFormula(
                medical_attention_id=attention_id,
                formula_id=formula_id,
                quantity=quantity,
                created_by=current_user.id
            )
            db.session.add(attention_formula)
            db.session.commit()
            message = 'Fórmula agregada correctamente'
        
        return jsonify({
            'success': True,
            'message': message,
            'formula': {
                'id': formula.id,
                'name': formula.name,
                'quantity': existing_formula.quantity if existing_formula else quantity
            }
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# Alejandro Duque - 02/12/2026
@api_bp.route('/medical-attention/<int:attention_id>/add-inventory', methods=['POST'])
@login_required
def add_inventory_to_attention(attention_id):
    """Registrar consumo de inventario en una atención médica."""

    from models.medical_attention import (
        MedicalAttention,
        MedicalAttentionInventory
    )
    from models.inventory import (
        InventoryItem,
        InventoryMovement,
        EmergencyBag,
        EmergencyBagItem
    )
    from extensions import db
    from decimal import Decimal, InvalidOperation
    from sqlalchemy import func
    from utils.realtime_updates import json_response_no_cache
    import logging

    logger = logging.getLogger(__name__)

    def error_response(message, status=400):
        db.session.rollback()

        return jsonify({
            'success': False,
            'message': message
        }), status

    def positive_integer(value, field):
        try:
            number = Decimal(str(value))

            if (
                not number.is_finite()
                or number <= 0
                or number != number.to_integral_value()
            ):
                raise ValueError()

            return int(number)

        except (InvalidOperation, ValueError, TypeError):
            raise ValueError(
                f'{field} debe ser un número entero positivo'
            )

    try:
        # 1. Obtener y validar datos
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return error_response('Datos de inventario inválidos')

        inventory_id = positive_integer(
            data.get('inventory_id'),
            'ID de inventario'
        )

        quantity = positive_integer(
            data.get('quantity', 1),
            'Cantidad'
        )

        batches = data.get('batches', [])

        if not isinstance(batches, list):
            return error_response('Formato de lotes inválido')

        # 2. Preparar consumos antes de modificar existencias
        consumption_batches = []

        if batches:
            for batch in batches:

                if not isinstance(batch, dict):
                    return error_response('Datos de lote inválidos')

                batch_quantity = positive_integer(
                    batch.get('quantity'),
                    'Cantidad del lote'
                )

                consumption_batches.append({
                    'quantity': batch_quantity,
                    'batch_number': batch.get('batch_number'),
                    'manufacturer': batch.get('manufacturer')
                })

        else:
            consumption_batches.append({
                'quantity': quantity,
                'batch_number': data.get('batch_number'),
                'manufacturer': data.get('manufacturer')
            })

        total_requested = sum(
            batch['quantity']
            for batch in consumption_batches
        )

        if total_requested != quantity:
            return error_response(
                'La suma de las cantidades por lote '
                'no coincide con la cantidad total'
            )

        # 3. Obtener y bloquear atención médica
        attention = (
            MedicalAttention.query
            .filter_by(id=attention_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not attention:
            return error_response(
                'Atención médica no encontrada',
                404
            )

        if not attention.emergency_bag_id:
            return error_response(
                'No se puede agregar medicamentos '
                'sin una maleta asignada'
            )

        # 4. Verificar maleta asignada
        bag = EmergencyBag.query.get(
            attention.emergency_bag_id
        )

        if not bag or not bag.is_active:
            return error_response(
                'La maleta asignada no existe o está inactiva'
            )

        # 5. Obtener y bloquear producto
        inventory_item = (
            InventoryItem.query
            .filter_by(id=inventory_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not inventory_item:
            return error_response(
                'Producto no encontrado',
                404
            )

        if not inventory_item.is_active:
            return error_response(
                'El producto se encuentra inactivo'
            )

        unit_price = Decimal(
            str(inventory_item.sale_price or 0)
        )

        created_inventories = []

        # 6. Procesar cada lote seleccionado
        for batch in consumption_batches:

            batch_quantity = batch['quantity']

            # Descontar existencias mediante la función central
            deduct_result = (
                EmergencyBagItem
                .deduct_stock_for_medical_attention(
                    medical_attention_id=attention_id,
                    inventory_item_id=inventory_id,
                    quantity_requested=batch_quantity,
                    batch_number=batch['batch_number'],
                    manufacturer=batch['manufacturer']
                )
            )

            if not deduct_result['success']:
                return error_response(
                    deduct_result['message']
                )

            # Obtener procedencia real del consumo
            actual_batch = deduct_result['batch_number']
            actual_manufacturer = deduct_result['manufacturer']
            actual_bag_id = deduct_result['emergency_bag_id']
            movement_id = deduct_result['movement_id']

            # 7. Registrar trazabilidad utilizando campos existentes
            batch_notes = (
                f"Lote: {actual_batch or 'SIN_LOTE'}; "
                f"Fabricante: "
                f"{actual_manufacturer or 'SIN_FABRICANTE'}; "
                f"Maleta ID: {actual_bag_id}; "
                f"Movimiento ID: {movement_id}"
            )

            # 8. Crear un registro independiente por consumo
            attention_inventory = MedicalAttentionInventory(
                medical_attention_id=attention_id,
                inventory_item_id=inventory_id,
                quantity=batch_quantity,
                unit_price=unit_price,
                total_price=unit_price * batch_quantity,
                notes=batch_notes,
                is_discharged=False,
                created_by=current_user.id
            )

            db.session.add(attention_inventory)
            db.session.flush()

            # 9. Vincular movimiento con registro de consumo
            movement = InventoryMovement.query.get(
                movement_id
            )

            if not movement:
                raise RuntimeError(
                    'No se encontró el movimiento generado'
                )

            movement.notes = (
                f"{movement.notes or ''} | "
                f"Inventory Relation ID: "
                f"{attention_inventory.id}"
            )

            created_inventories.append(
                attention_inventory
            )

        db.session.flush()

        # 10. Obtener todos los consumos del producto
        attention_items = (
            MedicalAttentionInventory.query
            .filter_by(
                medical_attention_id=attention_id,
                inventory_item_id=inventory_id
            )
            .order_by(MedicalAttentionInventory.id.asc())
            .all()
        )

        total_quantity = sum(
            item.quantity
            for item in attention_items
        )

        total_price = sum(
            (
                Decimal(str(item.total_price or 0))
                for item in attention_items
            ),
            Decimal('0')
        )

        combined_notes = "; ".join(
            item.notes
            for item in attention_items
            if item.notes
        )

        # 11. Obtener stock físico disponible en la maleta
        bag_stock = (
            db.session.query(
                func.coalesce(
                    func.sum(EmergencyBagItem.quantity),
                    0
                )
            )
            .filter(
                EmergencyBagItem.emergency_bag_id == bag.id,
                EmergencyBagItem.inventory_item_id == inventory_id,
                EmergencyBagItem.quantity > 0
            )
            .scalar()
        )

        # 12. Preparar respuesta compatible con el frontend
        final_item = created_inventories[0]

        inventory_data = {
            'id': final_item.id,
            'inventory_item_id': inventory_item.id,
            'name': inventory_item.name,
            'quantity': total_quantity,
            'unit_price': float(unit_price),
            'total_price': float(total_price),
            'notes': combined_notes,
            'current_stock': int(bag_stock or 0),
            'general_stock': inventory_item.current_stock or 0,
            'sale_price': float(unit_price),
            'added_quantity': quantity,
            'records': [
                item.to_dict()
                for item in attention_items
            ],
            'created_records': [
                item.to_dict()
                for item in created_inventories
            ]
        }

        response = json_response_no_cache({
            'success': True,
            'message': 'Consumo de inventario registrado correctamente',
            'inventory': inventory_data
        })

        # 13. Confirmar toda la operación una sola vez
        db.session.commit()

        return response

    except ValueError as e:
        return error_response(str(e))

    except Exception as e:
        db.session.rollback()

        logger.error(
            f'Error al registrar inventario en atención '
            f'{attention_id}: {str(e)}',
            exc_info=True
        )

        return jsonify({
            'success': False,
            'message': 'Error al registrar el consumo de inventario'
        }), 500

    
@api_bp.route('/medical-attention/<int:attention_id>/add-laboratory', methods=['POST'])
@login_required
def add_laboratory_to_attention(attention_id):
    """Agregar examen de laboratorio a atención médica"""
    try:
        data = request.get_json()
        exam_id = data.get('exam_id')
        quantity = data.get('quantity', 1)
        price_type = data.get('price_type', 'base_price')

        if not exam_id:
            return jsonify({'success': False, 'message': 'ID de examen requerido'}), 400

        # Verificar que la atención médica existe
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar que el examen existe
        exam = LaboratoryExam.query.get_or_404(exam_id)
        
        # Calcular precio según tipo
        if price_type == 'urgent_price':
            price = exam.urgent_price or exam.base_price or 0
        elif price_type == 'insurance_price':
            price = exam.insurance_price or exam.base_price or 0
        else:
            price = exam.base_price or 0
        
        # Crear relación usando MedicalAttentionLaboratory
        from models.medical_attention import MedicalAttentionLaboratory
        from extensions import db
        
        # Verificar si ya existe este examen en la atención
        existing_exam = MedicalAttentionLaboratory.query.filter_by(
            medical_attention_id=attention_id,
            laboratory_exam_id=exam_id,
            price_type=price_type
        ).first()
        
        if existing_exam:
            # Si ya existe, actualizar la cantidad
            existing_exam.quantity += quantity
            existing_exam.total_price = existing_exam.unit_price * existing_exam.quantity
            db.session.commit()
            message = f'Cantidad de examen actualizada (total: {existing_exam.quantity})'
        else:
            # Si no existe, crear nuevo item
            attention_lab = MedicalAttentionLaboratory(
                medical_attention_id=attention_id,
                laboratory_exam_id=exam_id,
                price_type=price_type,
                unit_price=price,
                quantity=quantity,
                total_price=price * quantity,
                created_by=current_user.id
            )
            db.session.add(attention_lab)
            db.session.commit()
            message = 'Examen de laboratorio agregado correctamente'
        
        return jsonify({
            'success': True,
            'message': message,
            'laboratory': {
                'id': exam.id,
                'name': exam.name_es,
                'quantity': existing_exam.quantity if existing_exam else quantity,
                'price': float(price),
                'price_type': price_type
            }
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ===== RUTAS PARA ELIMINAR ITEMS =====

@api_bp.route('/medical-attention/<int:attention_id>/remove-service-record/<int:service_record_id>', methods=['DELETE'])
@login_required
def remove_service_record_from_attention(attention_id, service_record_id):
    """Eliminar registro específico de servicio de atención médica"""
    try:
        from models.medical_attention import MedicalAttentionService
        from extensions import db
        
        # Buscar el registro específico por su ID
        attention_service = MedicalAttentionService.query.filter_by(
            id=service_record_id,
            medical_attention_id=attention_id
        ).first()
        
        if not attention_service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Verificar permisos - solo el usuario que lo creó puede eliminarlo
        if attention_service.created_by != current_user.id:
            return jsonify({'success': False, 'message': 'No tienes permisos para eliminar este servicio'}), 403
        
        # Verificar que el servicio no esté iniciado o finalizado
        if attention_service.hora_inicio:
            return jsonify({'success': False, 'message': 'No se puede eliminar un servicio que ya ha sido iniciado'}), 400
        
        db.session.delete(attention_service)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Servicio eliminado correctamente'
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/remove-service/<int:service_id>', methods=['DELETE'])
@login_required
def remove_service_from_attention(attention_id, service_id):
    """Eliminar servicio de atención médica (método legacy - mantener para compatibilidad)"""
    try:
        from models.medical_attention import MedicalAttentionService
        from extensions import db
        
        # Buscar la relación
        attention_service = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id,
            service_id=service_id
        ).first()
        
        if not attention_service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Verificar permisos - solo el usuario que lo creó puede eliminarlo
        if attention_service.created_by != current_user.id:
            return jsonify({'success': False, 'message': 'No tienes permisos para eliminar este servicio'}), 403
        
        db.session.delete(attention_service)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Servicio eliminado correctamente'
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# Alejandro Duque - 03/12/2026
@api_bp.route('/medical-attention/<int:attention_id>/remove-formula/<int:formula_id>', methods=['DELETE'])
@login_required
def remove_formula_from_attention(attention_id, formula_id):

    from models.medical_attention import (
        MedicalAttention,
        MedicalAttentionFormula,
        MedicalAttentionInventory,
        MedicalAttentionOutOfInventory
    )
    from extensions import db

    def fail(message, status=409):
        db.session.rollback()

        return jsonify({
            'success': False,
            'message': message
        }), status

    try:
        # 1. Confirmar devolución física
        data = request.get_json(silent=True)

        if (
            not isinstance(data, dict)
            or data.get('confirm_physical_return') is not True
        ):
            return fail(
                'Debe confirmar la devolución física del kit.',
                400
            )

        # 2. Bloquear atención médica
        attention = (
            MedicalAttention.query
            .filter_by(id=attention_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not attention:
            return fail(
                'Atención médica no encontrada.',
                404
            )

        # 3. Validar estado de la atención
        if (attention.status or '').upper() in (
            'COMPLETADA',
            'VERIFICADO',
            'POR_FACTURAR',
            'FACTURADA',
            'CANCELADA',
            'ANULADO'
        ):
            return fail(
                'La atención no permite devoluciones.'
            )

        # 4. Identificar registro del kit
        relations = (
            MedicalAttentionFormula.query
            .filter_by(
                medical_attention_id=attention_id,
                formula_id=formula_id
            )
            .populate_existing()
            .with_for_update()
            .all()
        )

        if not relations:
            return fail(
                'Kit no encontrado en la atención.',
                404
            )

        if len(relations) != 1:
            return fail(
                'Existen registros duplicados del kit. '
                'Se requiere revisión manual.'
            )

        kit = relations[0]

        # 5. Validar propietario
        if kit.created_by != current_user.id:
            return fail(
                'No tienes permisos para corregir este kit.',
                403
            )

        marker = f'; Kit Relation ID: {kit.id};'

        # 6. Obtener componentes consumidos del inventario
        inventory_records = (
            MedicalAttentionInventory.query
            .filter(
                MedicalAttentionInventory.medical_attention_id == attention_id,
                MedicalAttentionInventory.notes.startswith('Kit:'),
                MedicalAttentionInventory.notes.contains(marker)
            )
            .order_by(
                MedicalAttentionInventory.inventory_item_id,
                MedicalAttentionInventory.id
            )
            .populate_existing()
            .with_for_update()
            .all()
        )

        # 7. Obtener componentes externos
        external_records = (
            MedicalAttentionOutOfInventory.query
            .filter(
                MedicalAttentionOutOfInventory.medical_attention_id == attention_id,
                MedicalAttentionOutOfInventory.notes.startswith(
                    'Kit - Fuera del inventario:'
                ),
                MedicalAttentionOutOfInventory.notes.contains(marker)
            )
            .populate_existing()
            .with_for_update()
            .all()
        )

        # 8. Bloquear registros históricos sin trazabilidad
        if not inventory_records and not external_records:
            return fail(
                'Kit histórico sin trazabilidad suficiente. '
                'Se requiere revisión manual.'
            )

        # 9. Validar componentes del inventario
        for record in inventory_records:

            if record.is_discharged:
                return fail(
                    'El kit contiene consumos aprobados.'
                )

            if record.created_by != current_user.id:
                return fail(
                    'El kit contiene consumos de otro usuario.',
                    403
                )

        # 10. Validar componentes externos
        for record in external_records:

            if record.created_by != current_user.id:
                return fail(
                    'El kit contiene registros de otro usuario.',
                    403
                )

            if record.is_priced:
                return fail(
                    'El kit contiene productos externos '
                    'que ya fueron valorados.'
                )

        returned_quantity = 0
        returned_records = len(inventory_records)
        external_count = len(external_records)

        # 11. Devolver componentes a sus maletas originales
        for record in inventory_records:

            result = _return_inventory_consumption(
                attention_id,
                record.id,
                kit_relation_id=kit.id
            )

            if isinstance(result, tuple):
                response, status = result
            else:
                response = result
                status = response.status_code

            payload = response.get_json() or {}

            if status >= 400 or not payload.get('success'):
                return fail(
                    payload.get(
                        'message',
                        'No se pudo devolver el componente.'
                    ),
                    status if status >= 400 else 409
                )

            returned_quantity += payload.get(
                'returned_quantity',
                0
            )

        # 12. Eliminar registros externos
        # No afectan las existencias del inventario.
        for record in external_records:
            db.session.delete(record)

        # 13. Eliminar relación del kit
        db.session.delete(kit)

        db.session.flush()

        # 14. Confirmar toda la operación
        db.session.commit()

        return jsonify({
            'success': True,
            'message': (
                'Kit corregido y existencias '
                'devueltas correctamente.'
            ),
            'returned_quantity': returned_quantity,
            'returned_records': returned_records,
            'external_records_removed': external_count
        })

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            f'Error al devolver kit {formula_id} '
            f'de atención {attention_id}'
        )

        return jsonify({
            'success': False,
            'message': 'No se pudo realizar la devolución del kit.'
        }), 500

@api_bp.route('/medical-attention/out-of-inventory/<int:medication_id>/set-price', methods=['POST'])
@login_required
def set_out_of_inventory_price(medication_id):
    """Asignar precio a medicamento fuera del inventario"""
    try:
        from models.medical_attention import MedicalAttentionOutOfInventory
        from extensions import db
        
        data = request.get_json()
        unit_price = data.get('unit_price')
        
        if not unit_price or unit_price <= 0:
            return jsonify({'success': False, 'message': 'Precio debe ser mayor a 0'}), 400
        
        medication = MedicalAttentionOutOfInventory.query.get(medication_id)
        if not medication:
            return jsonify({'success': False, 'message': 'Medicamento no encontrado'}), 404
        
        # Actualizar precio
        medication.unit_price = unit_price
        medication.total_price = unit_price * medication.quantity
        medication.is_priced = True
        medication.priced_by = current_user.id
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Precio asignado correctamente',
            'medication': {
                'id': medication.id,
                'unit_price': float(medication.unit_price),
                'total_price': float(medication.total_price)
            }
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error al asignar precio a medicamento {medication_id}: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/test-remove', methods=['GET'])
@login_required
def test_remove():
    """Ruta de prueba para verificar conectividad"""
    return jsonify({'success': True, 'message': 'Ruta de prueba funcionando'})

# Alejandro Duque - 02/12/2026
@api_bp.route(
    '/medical-attention/<int:attention_id>/remove-inventory/<int:inventory_id>',
    methods=['DELETE']
)
@login_required
def remove_inventory_from_attention(attention_id, inventory_id):
    """Bloquear la eliminación ambigua por ID de producto."""

    return jsonify({
        'success': False,
        'message': (
            'Debe seleccionar el registro específico del consumo '
            'para realizar la devolución.'
        )
    }), 409


@api_bp.route(
    '/medical-attention/<int:attention_id>/remove-inventory-record/<int:record_id>',
    methods=['DELETE']
)

# Alejandro Duque - 03/12/2026
@api_bp.route('/medical-attention/<int:attention_id>/remove-inventory-record/<int:record_id>', methods=['DELETE'])
@login_required
def remove_inventory_record_from_attention(attention_id, record_id):
    return _return_inventory_consumption(
        attention_id,
        record_id
    )


# Alejandro Duque - 03/12/2026
def _return_inventory_consumption(
    attention_id,
    record_id,
    *,
    kit_relation_id=None
):
    """Corregir un consumo individual o un componente de un kit."""

    from models.medical_attention import (
        MedicalAttention,
        MedicalAttentionInventory
    )
    from models.inventory import (
        InventoryItem,
        InventoryMovement,
        EmergencyBag,
        EmergencyBagItem
    )
    from sqlalchemy import func, or_
    from extensions import db
    import re

    def error_response(message, status=400):
        db.session.rollback()

        return jsonify({
            'success': False,
            'message': message
        }), status

    try:
        # 1. Confirmar devolución física
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return error_response('Datos inválidos')

        if data.get('confirm_physical_return') is not True:
            return error_response(
                'Debe confirmar que el medicamento no fue '
                'consumido y está disponible físicamente '
                'para devolverlo al maletín.'
            )

        # 2. Bloquear atención médica
        attention = (
            MedicalAttention.query
            .filter_by(id=attention_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not attention:
            return error_response(
                'Atención médica no encontrada',
                404
            )

        # 3. Validar estado de la atención
        if (attention.status or '').upper() in (
            'COMPLETADA',
            'VERIFICADO',
            'POR_FACTURAR',
            'FACTURADA',
            'CANCELADA',
            'ANULADO'
        ):
            return error_response(
                'La atención no permite devoluciones.',
                409
            )

        # 4. Obtener registro específico del consumo
        attention_inventory = (
            MedicalAttentionInventory.query
            .filter_by(
                id=record_id,
                medical_attention_id=attention_id
            )
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not attention_inventory:
            return error_response(
                'Registro de consumo no encontrado',
                404
            )

        # 5. Validar si pertenece a un kit
        notes = attention_inventory.notes or ''

        if 'Kit:' in notes:

            kit_match = re.search(
                r'; Kit Relation ID: (\d+);',
                notes
            )

            if (
                kit_relation_id is None
                or not kit_match
                or int(kit_match.group(1)) != kit_relation_id
            ):
                return error_response(
                    'Este consumo debe corregirse desde su kit.',
                    409
                )

        elif kit_relation_id is not None:
            return error_response(
                'El consumo no pertenece al kit.',
                409
            )

        # 6. Validar propietario
        if attention_inventory.created_by != current_user.id:
            return error_response(
                'No tienes permisos para eliminar este consumo',
                403
            )

        # 7. Bloquear consumos aprobados
        if attention_inventory.is_discharged:
            return error_response(
                'No se puede eliminar un consumo '
                'que ya fue aprobado',
                409
            )

        inventory_id = attention_inventory.inventory_item_id
        quantity = attention_inventory.quantity

        if not quantity or quantity <= 0:
            return error_response(
                'La cantidad registrada no es válida'
            )

        # 8. Identificar movimiento original
        movement_match = re.search(
            r'(?:^|;\s*)Movimiento ID:\s*(\d+)\s*$',
            notes
        )

        if not movement_match:
            return error_response(
                'Este consumo no tiene trazabilidad suficiente. '
                'Debe revisarse manualmente antes de devolver stock.',
                409
            )

        movement_id = int(movement_match.group(1))

        # 9. Bloquear producto general
        inventory_item = (
            InventoryItem.query
            .filter_by(id=inventory_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not inventory_item:
            return error_response(
                'Producto no encontrado',
                404
            )

        # 10. Validar movimiento original
        original_movement = (
            InventoryMovement.query
            .filter_by(
                id=movement_id,
                inventory_item_id=inventory_id,
                medical_attention_id=attention_id,
                movement_type='transferencia'
            )
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not original_movement:
            return error_response(
                'No se encontró el movimiento original',
                409
            )

        original_notes = original_movement.notes or ''

        relation_match = re.search(
            r'Inventory Relation ID:\s*(\d+)\s*$',
            original_notes
        )

        if (
            not original_notes.startswith(
                '[TRANSFERENCIA MALETA->ATENCIÓN]'
            )
            or not relation_match
            or int(relation_match.group(1)) != record_id
            or original_movement.quantity != quantity
            or not original_movement.from_emergency_bag_id
            or original_movement.to_emergency_bag_id is not None
            or original_movement.from_location_id is not None
            or original_movement.to_location_id is not None
        ):
            return error_response(
                'El movimiento original no coincide '
                'con el consumo registrado',
                409
            )

        # 11. Verificar que no exista una devolución anterior
        return_reference = (
            f'[DEVOLUCIÓN ATENCIÓN->MALETA] '
            f'Movimiento original ID: {movement_id}; '
            f'Inventory Relation ID: {record_id}'
        )

        previous_return = (
            InventoryMovement.query
            .filter_by(
                medical_attention_id=attention_id,
                inventory_item_id=inventory_id,
                movement_type='transferencia',
                notes=return_reference
            )
            .first()
        )

        if previous_return:
            return error_response(
                'Este consumo ya tiene una devolución registrada',
                409
            )

        # 12. Verificar que no exista una aprobación anterior
        previous_approval = InventoryMovement.query.filter(
            InventoryMovement.medical_attention_id == attention_id,
            InventoryMovement.inventory_item_id == inventory_id,
            InventoryMovement.movement_type == 'egreso',
            InventoryMovement.notes.endswith(
                f'Inventory Relation ID: {record_id}'
            )
        ).first()

        if previous_approval:
            return error_response(
                'Este consumo tiene un movimiento de aprobación.',
                409
            )

        # 13. Obtener maleta, lote y fabricante originales
        bag_id = original_movement.from_emergency_bag_id

        batch_number = (
            original_movement.batch_number or ''
        ).strip().upper()

        manufacturer = (
            original_movement.manufacturer or ''
        ).strip().upper()

        NO_BATCH_VALUES = (
            '',
            'SIN_LOTE',
            'SIN LOTE',
            'NONE',
            'NULL'
        )

        if batch_number in NO_BATCH_VALUES:
            batch_number = None

        manufacturer = manufacturer or None

        # 14. Validar maleta original
        bag = (
            EmergencyBag.query
            .filter_by(id=bag_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not bag or not bag.is_active:
            return error_response(
                'La maleta original no existe o está inactiva',
                409
            )

        # 15. Buscar exactamente el lote y fabricante
        query = EmergencyBagItem.query.filter_by(
            emergency_bag_id=bag_id,
            inventory_item_id=inventory_id
        )

        if batch_number:
            query = query.filter(
                func.upper(
                    func.trim(EmergencyBagItem.batch_number)
                ) == batch_number
            )
        else:
            query = query.filter(
                or_(
                    EmergencyBagItem.batch_number.is_(None),
                    func.upper(
                        func.trim(EmergencyBagItem.batch_number)
                    ).in_(NO_BATCH_VALUES)
                )
            )

        if manufacturer:
            query = query.filter(
                func.upper(
                    func.trim(EmergencyBagItem.manufacturer)
                ) == manufacturer
            )
        else:
            query = query.filter(
                or_(
                    EmergencyBagItem.manufacturer.is_(None),
                    func.trim(EmergencyBagItem.manufacturer) == ''
                )
            )

        bag_items = (
            query
            .order_by(EmergencyBagItem.id.asc())
            .populate_existing()
            .with_for_update()
            .all()
        )

        if len(bag_items) != 1:
            return error_response(
                'No se pudo identificar un único registro '
                'del lote original en la maleta. '
                'Se requiere una revisión manual.',
                409
            )

        bag_item = bag_items[0]

        if bag_item.quantity is None or bag_item.quantity < 0:
            return error_response(
                'Las existencias del lote presentan inconsistencias',
                409
            )

        # 16. Obtener stock general antes de devolver
        stock_before = inventory_item.get_current_stock()

        now = get_current_local_time().replace(tzinfo=None)

        # 17. Devolver existencias físicas
        bag_item.quantity += quantity
        bag_item.updated_at = now

        bag_item.notes = (
            f"Devuelto {quantity} unidades desde atención "
            f"médica {attention_id}, consumo ID {record_id} "
            f"- {bag_item.notes or ''}"
        )

        # 18. Registrar movimiento de devolución
        return_movement = InventoryMovement(
            inventory_item_id=inventory_id,
            medical_attention_id=attention_id,
            movement_type='transferencia',
            quantity=quantity,
            stock_before=stock_before,
            batch_number=batch_number,
            manufacturer=manufacturer,
            expiry_date=original_movement.expiry_date,
            provider=original_movement.provider,
            provider_contact=original_movement.provider_contact,
            unit_price=original_movement.unit_price,
            notes=return_reference,
            movement_date=now,
            created_by=current_user.id,
            from_location_id=None,
            to_location_id=None,
            from_emergency_bag_id=None,
            to_emergency_bag_id=bag_id
        )

        db.session.add(return_movement)

        # 19. Eliminar relación del consumo incorrecto
        db.session.delete(attention_inventory)

        db.session.flush()

        # 20. Actualizar stock general
        InventoryMovement.update_item_stock(inventory_id)

        db.session.flush()

        response = jsonify({
            'success': True,
            'message': (
                'Consumo corregido y existencias '
                'devueltas correctamente'
            ),
            'record_id': record_id,
            'inventory_item_id': inventory_id,
            'returned_quantity': quantity,
            'emergency_bag_id': bag_id,
            'batch_number': batch_number,
            'manufacturer': manufacturer,
            'general_stock': inventory_item.current_stock,
            'return_movement_id': return_movement.id
        })

        # 21. Confirmar únicamente devoluciones individuales.
        # Para kits, el commit se realizará al finalizar
        # la devolución de todos sus componentes.
        if kit_relation_id is None:
            db.session.commit()

        return response

    except Exception as e:
        db.session.rollback()

        current_app.logger.error(
            f'Error al devolver consumo {record_id}: {str(e)}',
            exc_info=True
        )

        return jsonify({
            'success': False,
            'message': 'Error al realizar la devolución de inventario'
        }), 500  

@api_bp.route('/medical-attention/<int:attention_id>/remove-laboratory/<int:exam_id>', methods=['DELETE'])
@login_required
def remove_laboratory_from_attention(attention_id, exam_id):
    """Eliminar examen de laboratorio de atención médica"""
    try:
        from models.medical_attention import MedicalAttentionLaboratory
        from extensions import db
        
        # Buscar el item específico
        lab_item = MedicalAttentionLaboratory.query.filter_by(
            medical_attention_id=attention_id,
            laboratory_exam_id=exam_id
        ).first()
        
        if not lab_item:
            return jsonify({'success': False, 'message': 'Examen de laboratorio no encontrado'}), 404
        
        # Verificar permisos - solo el usuario que creó el item puede eliminar
        if lab_item.created_by != current_user.id:
            return jsonify({'success': False, 'message': 'No tienes permisos para eliminar este examen de laboratorio'}), 403
        
        db.session.delete(lab_item)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio eliminado correctamente'
        })
        
    except Exception as e:
        from extensions import db
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

# ===== RUTAS PARA BITÁCORA DE SERVICIOS =====

@api_bp.route('/medical-attention/<int:attention_id>/services/available', methods=['GET'])
@login_required
def get_available_services_for_bitacora(attention_id):
    """Obtener servicios disponibles para iniciar bitácora (sin hora_inicio)"""
    try:
        from models.medical_attention import MedicalAttentionService
        # Buscar servicios sin hora_inicio
        available_services = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id,
            hora_inicio=None
        ).all()
        services_data = []
        for service in available_services:
            services_data.append({
                'id': service.id,
                'service_id': service.service_id,
                'service_name': service.service.name_es if service.service else 'Servicio no encontrado',
                'quantity': service.quantity,
                'unit_price': float(service.unit_price) if service.unit_price else 0.0,
                'total_price': float(service.total_price) if service.total_price else 0.0
            })
        return jsonify({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/services/active', methods=['GET'])
@login_required
def get_active_services_for_bitacora(attention_id):
    """Obtener servicios activos para finalizar bitácora (con hora_inicio pero sin hora_fin)"""
    try:
        from models.medical_attention import MedicalAttentionService
        
        # Buscar servicios con hora_inicio pero sin hora_fin
        active_services = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None)
        ).all()
        
        services_data = []
        for service in active_services:
            services_data.append({
                'id': service.id,
                'service_id': service.service_id,
                'service_name': service.service.name_es if service.service else 'Servicio no encontrado',
                'quantity': service.quantity,
                'hora_inicio': service.hora_inicio.isoformat() if service.hora_inicio else None,
                'session_user_name': f"{service.session_user.first_name} {service.session_user.last_name}" if service.session_user else None
            })
        
        return jsonify({
            'success': True,
            'services': services_data
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>/start', methods=['POST'])
@login_required
def start_service_bitacora(attention_id, service_id):
    """Iniciar bitácora de un servicio"""
    try:
        from models.medical_attention import MedicalAttentionService
        from models.employee import Employee

        # VALIDACIÓN: Verificar estado médico del usuario
        employee = Employee.query.get(current_user.id)
        if employee and employee.medical_status == 'OCUPADO':
            return jsonify({
                'success': False, 
                'message': f'No puedes iniciar servicios. Tu estado médico es OCUPADO. Debes finalizar tus actividades actuales antes de iniciar nuevas jornadas.'
            }), 400

        # Buscar el servicio
        service = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id,
            id=service_id
        ).first()
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        if service.hora_inicio is not None:
            return jsonify({'success': False, 'message': 'Este servicio ya fue iniciado'}), 400
        
        # Registrar inicio
        service.hora_inicio = get_current_local_time()
        service.session_user_id = current_user.id
        service.status = 'E'  # Ejecutando
        
        # Actualizar estado médico del usuario a OCUPADO
        if employee:
            employee.medical_status = 'OCUPADO'
        
        # Actualizar turno activo en la atención médica según el rol del usuario
        from models.medical_attention import get_role_for_employee, MedicalAttention
        attention = MedicalAttention.query.get(attention_id)
        if attention and employee:
            role = get_role_for_employee(employee)
            if role == 'doctor':
                # Solo actualizar si no hay otro doctor activo
                if attention.active_doctor_id is None:
                    attention.active_doctor_id = current_user.id
            elif role == 'nurse':
                # Solo actualizar si no hay otra enfermera activa
                if attention.active_nurse_id is None:
                    attention.active_nurse_id = current_user.id
        
        db.session.commit()
        return jsonify({
            'success': True,
            'message': 'Servicio iniciado correctamente',
            'hora_inicio': service.hora_inicio.isoformat()
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>/finish', methods=['POST'])
@login_required
def finish_service_bitacora(attention_id, service_id):
    """Finalizar bitácora de un servicio"""
    try:
        from models.medical_attention import MedicalAttentionService
        
        # Buscar el servicio
        service = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id,
            id=service_id
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        if service.hora_inicio is None:
            return jsonify({'success': False, 'message': 'Este servicio no ha sido iniciado'}), 400
        
        if service.hora_fin is not None:
            return jsonify({'success': False, 'message': 'Este servicio ya fue finalizado'}), 400
        
        # Obtener diagnóstico del request
        data = request.get_json() or {}
        diagnosis = data.get('diagnosis', '').strip()
        
        # Registrar fin
        service.hora_fin = get_current_local_time()
        service.status = 'F'  # Finalizado
        service.diagnosis = diagnosis if diagnosis else None
        
        # Verificar si el usuario puede volver a estar disponible
        from models.employee import Employee
        from models.medical_attention import MedicalAttention, get_role_for_employee
        from models.hospitalization import Hospitalization, HospitalizationStaff
        
        employee = Employee.query.get(current_user.id)
        attention = MedicalAttention.query.get(attention_id)
        
        # Verificar si tiene otros servicios activos en ESTA atención
        has_other_active_services_same_attention = MedicalAttentionService.query.filter(
            MedicalAttentionService.medical_attention_id == attention_id,
            MedicalAttentionService.session_user_id == current_user.id,
            MedicalAttentionService.id != service_id,
            MedicalAttentionService.hora_inicio.isnot(None),
            MedicalAttentionService.hora_fin.is_(None),
            MedicalAttentionService.status == 'E'
        ).first()
        
        # Si no tiene otros servicios activos en esta atención, liberar el turno
        if not has_other_active_services_same_attention and attention and employee:
            role = get_role_for_employee(employee)
            if role == 'doctor' and attention.active_doctor_id == current_user.id:
                attention.active_doctor_id = None
            elif role == 'nurse' and attention.active_nurse_id == current_user.id:
                attention.active_nurse_id = None
        
        if employee and employee.medical_status == 'OCUPADO':
            # Verificar si tiene otras actividades activas
            has_active_attention = MedicalAttention.query.filter(
                (MedicalAttention.doctor_id == current_user.id) | (MedicalAttention.nurse_id == current_user.id),
                MedicalAttention.end_datetime.is_(None),
                MedicalAttention.status.in_(['iniciada', 'en_proceso'])
            ).first()
            
            has_active_services = MedicalAttentionService.query.filter(
                MedicalAttentionService.session_user_id == current_user.id,
                MedicalAttentionService.hora_inicio.isnot(None),
                MedicalAttentionService.hora_fin.is_(None)
            ).first()
            
            has_active_hospitalization = Hospitalization.query.join(
                HospitalizationStaff,
                Hospitalization.id == HospitalizationStaff.hospitalization_id
            ).filter(
                HospitalizationStaff.employee_id == current_user.id,
                HospitalizationStaff.shift_status == 'active',  # Solo turnos activos
                HospitalizationStaff.is_active == True,  # Solo registros activos
                Hospitalization.discharge_date.is_(None),
                Hospitalization.status.in_(['active', 'ACTIVE'])  # Incluir ambos casos
            ).first()
            
            # Si no tiene otras actividades activas, marcar como disponible
            if not has_active_attention and not has_active_services and not has_active_hospitalization:
                employee.medical_status = 'DISPONIBLE'
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Servicio finalizado correctamente',
            'hora_fin': service.hora_fin.isoformat()
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>/approve', methods=['POST'])
@login_required
def approve_service_bitacora(attention_id, service_id):
    """Aprobar un servicio finalizado"""
    try:
        from models.medical_attention import MedicalAttentionService

        # Verificar que el usuario es administrador
        if not current_user.has_role('admin') and not current_user.has_role('general'):
            return jsonify({'success': False, 'message': 'Solo administradores pueden aprobar servicios'}), 403
        
        # Buscar el servicio
        service = MedicalAttentionService.query.filter_by(
            medical_attention_id=attention_id,
            id=service_id
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        if service.status != 'F':
            return jsonify({'success': False, 'message': 'Solo se pueden aprobar servicios finalizados'}), 400
        
        # Aprobar servicio
        service.status = 'A'  # Aprobado
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Servicio aprobado correctamente'
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/search-diagnosis', methods=['GET'])
@login_required
def search_diagnosis():
    """Buscar diagnósticos CIE-10 (API externa con fallback local)."""
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'success': False, 'message': 'Término de búsqueda requerido'}), 400
    
    limit = request.args.get('limit', 25, type=int) or 25
    limit = max(1, min(limit, 100))

    normalized_query = query.replace('%', '').strip()

    api_url = "https://clinicaltables.nlm.nih.gov/api/icd10cm/v3/search"
    params = {
        'sf': 'code,name',
        'terms': normalized_query,
        'maxList': limit
    }

    try:
        response = requests.get(api_url, params=params, timeout=5)
        response.raise_for_status()
        data = response.json() if response.content else []

        total = data[0] if isinstance(data, list) and len(data) > 0 else 0
        results = data[3] if isinstance(data, list) and len(data) > 3 else []

        descriptions_en = []
        codes = []
        for item in results:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            code, name = item[0], item[1]
            codes.append(code)
            descriptions_en.append(name)

        descriptions_es = translate_texts_to_es(descriptions_en)

        diagnoses = []
        for code, name_en, name_es in zip(codes, descriptions_en, descriptions_es):
            diagnoses.append({
                'code': code,
                'description': name_es,
                'description_en': name_en,
                'chapter': None,
                'block': None,
                'category': None,
                'subcategory': None,
                'notes': None,
                'keywords': None,
                'is_active': True
            })
        
        return jsonify({
            'success': True,
            'diagnoses': diagnoses,
            'total': total,
            'source': 'clinicaltables'
        })
        
    except Exception as api_error:
        current_app.logger.warning(
            f"Fallo en ClinicalTables (query='{normalized_query}'): {api_error}"
        )

    like_term = f"%{normalized_query}%"

    diagnoses_query = CIE10Diagnosis.query.filter(CIE10Diagnosis.is_active.is_(True)).filter(
        or_(
            CIE10Diagnosis.code.ilike(f"{normalized_query}%"),
            CIE10Diagnosis.description.ilike(like_term),
            CIE10Diagnosis.description_en.ilike(like_term),
            CIE10Diagnosis.keywords.ilike(like_term)
        )
    ).order_by(CIE10Diagnosis.code.asc()).limit(limit)

    diagnoses = [diag.to_dict() for diag in diagnoses_query]

    return jsonify({
        'success': True,
        'diagnoses': diagnoses,
        'total': len(diagnoses),
        'source': 'local'
    })


def perform_direct_extraction(query):
    """Extracción directa y simple de Mediately"""
    import requests
    from urllib.parse import quote
    import re
    from bs4 import BeautifulSoup
    
    diagnoses = []
    
    try:
        current_app.logger.info(f"🚀 EXTRACCIÓN DIRECTA para: '{query}'")
        
        # Headers robustos
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
            'Accept-Language': 'es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Cache-Control': 'max-age=0'
        }
        
        # URL de búsqueda
        search_url = f"https://mediately.co/es/icd?q={quote(query)}"
        current_app.logger.info(f"🌐 URL: {search_url}")
        
        # Hacer request
        response = requests.get(search_url, headers=headers, timeout=20, allow_redirects=True)
        current_app.logger.info(f"📊 Status: {response.status_code}, Length: {len(response.content)}")
        
        if response.status_code == 200:
            soup = BeautifulSoup(response.content, 'html.parser')
            full_text = soup.get_text()
            
            # ESTRATEGIA INTELIGENTE GENERAL: Análisis completo del texto
            diagnoses = []
            
            # Función para extraer códigos y descripciones de manera inteligente
            def extract_codes_and_descriptions(text):
                results = []
                
                # Estrategia: Buscar patrones específicos de CIE-10 conocidos
                # Patrones comunes: W64, W64.X, W64.XX, W64.XXX, W64.XXXA, etc.
                patterns = [
                    # Códigos básicos: W64, Q30, A00, etc.
                    r'([A-Z]\d{2})([A-Z][a-záéíóúñü][^A-Z]*?)(?=[A-Z]\d{2}|Cambia|MEDIATELY|©|$)',
                    # Códigos con punto: W64.X, Q30.2, etc.
                    r'([A-Z]\d{2}\.\d{1,3})([A-Z][a-záéíóúñü][^A-Z]*?)(?=[A-Z]\d{2}|Cambia|MEDIATELY|©|$)',
                    # Códigos con sufijos: W64.XXXA, W54.1XXA, etc.
                    r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]{1,4})([A-Z][a-záéíóúñü][^A-Z]*?)(?=[A-Z]\d{2}|Cambia|MEDIATELY|©|$)',
                    # Códigos pegados sin espacio: W64Exposición, W64.XExposición, etc.
                    r'([A-Z]\d{2}(?:\.\d{1,3})?)([A-Z][a-záéíóúñü][^A-Z]*?)(?=[A-Z]\d{2}|Cambia|MEDIATELY|©|$)'
                ]
                
                for pattern in patterns:
                    matches = re.findall(pattern, text, re.MULTILINE)
                    for match in matches:
                        code = match[0].strip()
                        description = match[1].strip()
                        
                        # Validar código
                        if re.match(r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]{0,4}$', code):
                            # Limpiar descripción
                            description = re.sub(r'^[A-Z]{2,10}$', '', description)  # Remover solo mayúsculas
                            description = description.strip()
                            
                            # Validación adicional: si el código termina con una letra y la descripción empieza con la misma letra,
                            # probablemente sea una descripción pegada
                            if len(code) > 3 and code[-1].isalpha() and description and description[0].isalpha():
                                if code[-1].upper() == description[0].upper():
                                    # Remover la letra duplicada del código
                                    letter_to_restore = code[-1].upper()
                                    code = code[:-1]
                                    # Agregar la letra al inicio de la descripción
                                    description = letter_to_restore + description
                            
                            if description and len(description) > 5:
                                results.append((code, description))
                
                return results
            
            # Extraer códigos y descripciones de manera inteligente
            extracted_items = extract_codes_and_descriptions(full_text)
            
            current_app.logger.info(f"🔍 Extracción inteligente encontró {len(extracted_items)} elementos")
            
            # Procesar todos los elementos extraídos
            for code, description in extracted_items:
                # Limpiar descripción de manera inteligente
                description = clean_description_general(description)
                
                # Validar código CIE-10
                if (is_valid_cie10_code(code) and 
                    len(description) > 5 and 
                    len(description) < 200 and 
                    not description.lower().startswith('http')):
                    
                    diagnoses.append({
                        'code': code,
                        'description': description
                    })
            
            # Eliminar duplicados exactos (mismo código y misma descripción)
            unique_diagnoses = []
            seen_combinations = set()
            for diag in diagnoses:
                combination = (diag['code'], diag['description'])
                if combination not in seen_combinations:
                    seen_combinations.add(combination)
                    unique_diagnoses.append(diag)
            
            current_app.logger.info(f"✅ Extracción directa: {len(unique_diagnoses)} diagnósticos únicos")
            
    except Exception as e:
        current_app.logger.error(f"❌ Error en extracción directa: {str(e)}")
        unique_diagnoses = []
    
    return unique_diagnoses


def perform_comprehensive_search(query):
    """Realizar búsqueda integral con múltiples estrategias"""
    import requests
    from urllib.parse import quote
    import re
    from bs4 import BeautifulSoup
    import time
    
    diagnoses = []
    
    # Headers robustos
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
        'Accept-Language': 'es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Cache-Control': 'max-age=0'
    }
    
    session = requests.Session()
    session.headers.update(headers)
    
    # ESTRATEGIA 1: Búsqueda principal en Mediately
    try:
        current_app.logger.info("🚀 ESTRATEGIA 1: Búsqueda principal")
        search_url = f"https://mediately.co/es/icd?q={quote(query)}"
        
        response = session.get(search_url, timeout=20, allow_redirects=True)
        current_app.logger.info(f"📊 Status: {response.status_code}, Length: {len(response.content)}")
        
        if response.status_code == 200:
            soup = BeautifulSoup(response.content, 'html.parser')
            diagnoses = extract_comprehensive_diagnoses(soup, query)
            current_app.logger.info(f"✅ Estrategia 1: {len(diagnoses)} diagnósticos")
            
    except Exception as e:
        current_app.logger.error(f"❌ Error en estrategia 1: {str(e)}")
    
    # ESTRATEGIA 2: Búsqueda con variaciones del término
    if len(diagnoses) < 10:
        try:
            current_app.logger.info("🔄 ESTRATEGIA 2: Variaciones del término")
            variations = get_term_variations(query)
            
            for variation in variations[:5]:  # Máximo 5 variaciones
                if len(diagnoses) >= 30:  # Si ya tenemos suficientes, parar
                    break
                    
                time.sleep(0.8)  # Pausa entre requests
                variation_url = f"https://mediately.co/es/icd?q={quote(variation)}"
                
                try:
                    var_response = session.get(variation_url, timeout=15)
                    if var_response.status_code == 200:
                        var_soup = BeautifulSoup(var_response.content, 'html.parser')
                        var_diagnoses = extract_comprehensive_diagnoses(var_soup, variation)
                        
                        # Agregar diagnósticos únicos
                        for diag in var_diagnoses:
                            if not any(d['code'] == diag['code'] for d in diagnoses):
                                diagnoses.append(diag)
                        
                        current_app.logger.info(f"📈 Variación '{variation}': +{len(var_diagnoses)} nuevos")
                        
                except Exception as e:
                    current_app.logger.warning(f"⚠️ Error con variación '{variation}': {str(e)}")
                    
        except Exception as e:
            current_app.logger.error(f"❌ Error en estrategia 2: {str(e)}")
    
    # ESTRATEGIA 3: Búsqueda por categorías relacionadas
    if len(diagnoses) < 15:
        try:
            current_app.logger.info("🔄 ESTRATEGIA 3: Categorías relacionadas")
            related_categories = get_related_categories(query)
            
            for category in related_categories[:3]:  # Máximo 3 categorías
                if len(diagnoses) >= 40:  # Si ya tenemos suficientes, parar
                    break
                    
                time.sleep(1.0)  # Pausa más larga entre requests
                category_url = f"https://mediately.co/es/icd?q={quote(category)}"
                
                try:
                    cat_response = session.get(category_url, timeout=15)
                    if cat_response.status_code == 200:
                        cat_soup = BeautifulSoup(cat_response.content, 'html.parser')
                        cat_diagnoses = extract_comprehensive_diagnoses(cat_soup, category)
                        
                        # Agregar diagnósticos únicos
                        for diag in cat_diagnoses:
                            if not any(d['code'] == diag['code'] for d in diagnoses):
                                diagnoses.append(diag)
                        
                        current_app.logger.info(f"📈 Categoría '{category}': +{len(cat_diagnoses)} nuevos")
                        
                except Exception as e:
                    current_app.logger.warning(f"⚠️ Error con categoría '{category}': {str(e)}")
                    
        except Exception as e:
            current_app.logger.error(f"❌ Error en estrategia 3: {str(e)}")
    
    # Limpiar y ordenar resultados
    diagnoses = clean_comprehensive_results(diagnoses, query)
    
    return diagnoses[:50]  # Máximo 50 resultados


def extract_comprehensive_diagnoses(soup, query):
    """Extraer diagnósticos de manera integral del HTML - VERSIÓN MEJORADA"""
    diagnoses = []
    
    try:
        # Obtener todo el texto de la página
        full_text = soup.get_text()
        current_app.logger.info(f"📄 Texto total de la página: {len(full_text)} caracteres")
        
        # ESTRATEGIA MEJORADA: Buscar patrones específicos de Mediately
        # Los códigos en Mediately suelen estar en formato: "O00.00Embarazo ectópico"
        patterns = [
            r'([A-Z]\d{2}\.\d{2,3})([A-Z][^\n\r]*?)(?=\n|[A-Z]\d{2}|$)',
            r'([A-Z]\d{2}\.\d{1})([A-Z][^\n\r]*?)(?=\n|[A-Z]\d{2}|$)',
            r'([A-Z]\d{2})([A-Z][^\n\r]*?)(?=\n|[A-Z]\d{2}|$)',
        ]
        
        for pattern in patterns:
            matches = re.findall(pattern, full_text, re.MULTILINE)
            current_app.logger.info(f"🔍 Patrón encontrado {len(matches)} coincidencias")
            
            for match in matches:
                code = match[0].strip()
                description = match[1].strip()
                
                # Limpiar la descripción
                description = re.sub(r'\s+', ' ', description)
                description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
                
                # Validar que sea un diagnóstico válido
                if (len(description) > 5 and 
                    len(description) < 200 and 
                    not description.lower().startswith('http') and
                    re.match(r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?$', code)):
                    
                    # Verificar que no esté duplicado
                    if not any(d['code'] == code for d in diagnoses):
                        diagnoses.append({
                            'code': code,
                            'description': description
                        })
        
        # ESTRATEGIA ADICIONAL: Búsqueda por líneas específicas
        if len(diagnoses) < 20:
            lines = full_text.split('\n')
            for line in lines:
                line = line.strip()
                if len(line) > 10 and len(line) < 150:
                    # Buscar códigos en la línea
                    code_match = re.search(r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?)', line)
                    if code_match:
                        code = code_match.group(1)
                        # Extraer descripción después del código
                        description = re.sub(r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?\s*', '', line).strip()
                        
                        if (len(description) > 5 and 
                            len(description) < 200 and
                            not any(d['code'] == code for d in diagnoses)):
                            diagnoses.append({
                                'code': code,
                                'description': description
                            })
        
        # ESTRATEGIA FINAL: Búsqueda general mejorada
        if len(diagnoses) < 10:
            # Buscar todos los códigos CIE-10 posibles
            cie_pattern = r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?)'
            all_codes = re.findall(cie_pattern, full_text)
            unique_codes = list(set(all_codes))
            
            current_app.logger.info(f"🔍 Encontrados {len(unique_codes)} códigos únicos")
            
            for code in unique_codes:
                description = extract_description_for_code_improved(full_text, code)
                if description and len(description.strip()) > 3:
                    if not any(d['code'] == code for d in diagnoses):
                        diagnoses.append({
                            'code': code,
                            'description': description.strip()
                        })
        
        current_app.logger.info(f"📊 Total extraídos: {len(diagnoses)} diagnósticos")
        
    except Exception as e:
        current_app.logger.error(f"❌ Error en extracción: {str(e)}")
    
    return diagnoses


def extract_description_for_code_improved(text, code):
    """Extraer descripción para un código específico - VERSIÓN MEJORADA"""
    try:
        # Buscar el código seguido de su descripción con múltiples patrones
        patterns = [
            rf'{re.escape(code)}([A-Z][^\n\r]*?)(?=\n|[A-Z]\d{2}|$)',  # Patrón específico de Mediately
            rf'{re.escape(code)}\s+([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*-\s*([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*:\s*([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*([A-Z][^\n\r]*?)(?:\n|$)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.MULTILINE | re.IGNORECASE)
            if match:
                description = match.group(1).strip()
                # Limpiar la descripción
                description = re.sub(r'\s+', ' ', description)
                description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
                
                if len(description) > 3 and len(description) < 200:
                    return description
        
        return None
    except Exception:
        return None


def extract_description_for_code(text, code):
    """Extraer descripción para un código específico"""
    try:
        # Buscar el código seguido de su descripción
        patterns = [
            rf'{re.escape(code)}\s+([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*-\s*([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*:\s*([^\n\r]+?)(?:\n|$)',
            rf'{re.escape(code)}\s*([A-Z][^\n\r]*?)(?:\n|$)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.MULTILINE | re.IGNORECASE)
            if match:
                description = match.group(1).strip()
                # Limpiar la descripción
                description = re.sub(r'\s+', ' ', description)
                description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
                
                if len(description) > 3 and len(description) < 200:
                    return description
        
        return None
    except Exception:
        return None


def extract_description_from_text(text, code):
    """Extraer descripción de un texto específico"""
    try:
        # Buscar el código en el texto y extraer lo que le sigue
        pattern = rf'{re.escape(code)}\s*([^\n\r]+?)(?:\n|$)'
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            description = match.group(1).strip()
            description = re.sub(r'\s+', ' ', description)
            description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
            return description if len(description) > 3 else None
        return None
    except Exception:
        return None


def get_term_variations(query):
    """Obtener variaciones del término de búsqueda"""
    query_lower = query.lower()
    variations = []
    
    # Variaciones básicas
    if query_lower.endswith('s'):
        variations.append(query_lower[:-1])  # Singular
    else:
        variations.append(query_lower + 's')  # Plural
    
    # Variaciones con acentos
    accent_map = {'a': 'á', 'e': 'é', 'i': 'í', 'o': 'ó', 'u': 'ú', 'n': 'ñ'}
    for char, accented in accent_map.items():
        if char in query_lower:
            variations.append(query_lower.replace(char, accented))
        if accented in query_lower:
            variations.append(query_lower.replace(accented, char))
    
    # Variaciones específicas por término
    specific_variations = {
        'embarazo': ['embarazada', 'gestacion', 'gestación', 'prenatal', 'materno'],
        'neoplasia': ['tumor', 'cancer', 'cáncer', 'maligno', 'benigno'],
        'fractura': ['fracturado', 'quebrado', 'roto', 'lesion', 'lesión'],
        'deshidratacion': ['deshidratación', 'deshidratado', 'hidratacion', 'hidratación'],
        'dolor': ['doloroso', 'dolencia', 'sindrome', 'síndrome'],
        'fiebre': ['febril', 'temperatura', 'hipertermia', 'piréxia'],
        'tos': ['expectoracion', 'expectoración', 'catarro', 'bronquitis'],
        'nausea': ['náuseas', 'vomito', 'vómito', 'emesis'],
        'mareo': ['vértigo', 'vertigo', 'mareado', 'desorientacion'],
        'fatiga': ['cansancio', 'agotamiento', 'astenia', 'debilidad'],
        'ansiedad': ['nervios', 'estres', 'estrés', 'angustia', 'preocupacion'],
        'depresion': ['depresión', 'tristeza', 'melancolia', 'melancolía'],
    }
    
    for key, terms in specific_variations.items():
        if key in query_lower:
            variations.extend([term for term in terms if term != query_lower])
            break
    
    return list(set(variations))[:8]  # Máximo 8 variaciones


def get_related_categories(query):
    """Obtener categorías relacionadas para búsquedas adicionales"""
    query_lower = query.lower()
    categories = []
    
    category_map = {
        'embarazo': ['obstetricia', 'ginecologia', 'ginecología', 'materno', 'perinatal'],
        'neoplasia': ['oncologia', 'oncológica', 'tumor', 'cancer', 'cáncer'],
        'fractura': ['traumatologia', 'traumatológica', 'ortopedia', 'hueso', 'lesion'],
        'deshidratacion': ['hidratacion', 'hidratación', 'metabolismo', 'electrolitos'],
        'dolor': ['dolor', 'sindrome', 'síndrome', 'sintomas', 'síntomas'],
        'fiebre': ['infeccion', 'infección', 'inflamacion', 'inflamación', 'sepsis'],
        'respiratorio': ['pulmon', 'pulmón', 'bronquio', 'respiratorio', 'oxigeno'],
        'cardiovascular': ['corazon', 'corazón', 'cardiaco', 'cardíaco', 'vascular'],
        'digestivo': ['estomago', 'estómago', 'intestino', 'digestivo', 'hepático'],
        'neurologico': ['cerebro', 'neurologico', 'neurológico', 'nervio', 'craneo'],
        'urinario': ['riñon', 'riñón', 'vejiga', 'urinario', 'nefrologia'],
        'endocrino': ['tiroides', 'hormona', 'diabetes', 'endocrino', 'metabolismo'],
    }
    
    for key, terms in category_map.items():
        if any(term in query_lower for term in [key] + terms):
            categories.extend([term for term in terms if term != query_lower])
            break
    
    return list(set(categories))[:5]  # Máximo 5 categorías


def clean_comprehensive_results(diagnoses, query):
    """Limpiar y ordenar resultados de manera integral"""
    try:
        # Remover duplicados
        seen_codes = set()
        cleaned_diagnoses = []
        
        for diag in diagnoses:
            if diag['code'] not in seen_codes:
                # Validar código CIE-10
                if re.match(r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?$', diag['code']):
                    # Limpiar descripción
                    description = diag['description'].strip()
                    description = re.sub(r'\s+', ' ', description)
                    
                    # Filtrar descripciones válidas
                    if (len(description) >= 5 and 
                        len(description) <= 200 and 
                        not description.lower().startswith('http') and
                        not description.lower().startswith('www')):
                        
                        cleaned_diagnoses.append({
                            'code': diag['code'],
                            'description': description
                        })
                        seen_codes.add(diag['code'])
        
        # Ordenar por relevancia
        query_lower = query.lower()
        def relevance_score(diag):
            score = 0
            desc_lower = diag['description'].lower()
            code_lower = diag['code'].lower()
            
            # Coincidencia exacta en descripción
            if query_lower in desc_lower:
                score += 20
            # Coincidencia en código
            if query_lower in code_lower:
                score += 10
            
            # Coincidencia de palabras
            words = query_lower.split()
            for word in words:
                if len(word) > 2:  # Solo palabras significativas
                    if word in desc_lower:
                        score += 5
                    if word in code_lower:
                        score += 2
            
            return score
        
        cleaned_diagnoses.sort(key=relevance_score, reverse=True)
        
        return cleaned_diagnoses
        
    except Exception as e:
        current_app.logger.error(f"❌ Error en limpieza: {str(e)}")
        return diagnoses


def extract_diagnoses_from_html(soup, query):
    """Extraer diagnósticos CIE-10 del HTML de Mediately de manera robusta"""
    diagnoses = []
    try:
        # Estrategia 1: Buscar en elementos específicos de Mediately
        # Buscar en divs que contengan códigos CIE-10
        code_elements = soup.find_all(text=re.compile(r'[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?'))
        
        for element in code_elements:
            parent = element.parent
            if parent:
                text = parent.get_text().strip()
                # Buscar códigos CIE-10 en el texto
                codes = re.findall(r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?)', text)
                
                for code in codes:
                    # Extraer descripción del mismo elemento o elemento hermano
                    description = extract_description_from_element(parent, code)
                    if description and len(description) > 3:
                        diagnoses.append({
                            'code': code,
                            'description': description
                        })
        
        # Estrategia 2: Búsqueda general en todo el texto
        if len(diagnoses) < 10:
            full_text = soup.get_text()
            codes = re.findall(r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?)', full_text)
            unique_codes = list(set(codes))
            
            for code in unique_codes:
                description = extract_code_description_advanced(full_text, code)
                if description and len(description) > 3:
                    # Verificar que no esté duplicado
                    if not any(d['code'] == code for d in diagnoses):
                        diagnoses.append({
                            'code': code,
                            'description': description
                        })
        
        # Estrategia 3: Buscar en elementos con clases específicas
        if len(diagnoses) < 5:
            # Buscar en elementos que podrían contener diagnósticos
            diagnostic_elements = soup.find_all(['div', 'span', 'p', 'td'], 
                                              string=re.compile(r'[A-Z]\d{2}'))
            
            for element in diagnostic_elements:
                text = element.get_text().strip()
                codes = re.findall(r'([A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?)', text)
                
                for code in codes:
                    description = extract_description_from_context(text, code)
                    if description and len(description) > 3:
                        if not any(d['code'] == code for d in diagnoses):
                            diagnoses.append({
                                'code': code,
                                'description': description
                            })
        
        # Limpiar y filtrar resultados
        diagnoses = clean_and_filter_diagnoses(diagnoses, query)
        
        return diagnoses[:50]  # Limitar a 50 resultados
        
    except Exception as e:
        current_app.logger.error(f"Error en extracción de HTML: {str(e)}")
        return []


def extract_description_from_element(element, code):
    """Extraer descripción de un elemento HTML específico"""
    try:
        text = element.get_text().strip()
        
        # Buscar el código seguido de su descripción
        pattern = rf'{re.escape(code)}\s*([^\n\r]+?)(?:\n|$)'
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            description = match.group(1).strip()
            # Limpiar la descripción
            description = re.sub(r'\s+', ' ', description)
            return description[:150]  # Limitar longitud
        
        return None
    except Exception:
        return None


def extract_description_from_context(text, code):
    """Extraer descripción del contexto del texto"""
    try:
        # Buscar el código y extraer la descripción que le sigue
        pattern = rf'{re.escape(code)}\s*([^\n\r]+?)(?:\n|$)'
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            description = match.group(1).strip()
            # Limpiar la descripción
            description = re.sub(r'\s+', ' ', description)
            # Remover texto innecesario
            description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
            return description[:150]
        
        return None
    except Exception:
        return None


def extract_code_description_advanced(text, code):
    """Extraer la descripción asociada a un código CIE-10 del texto de manera avanzada"""
    try:
        # Buscar el código seguido de su descripción
        pattern = rf'{re.escape(code)}\s*([^\n\r]+?)(?:\n|$)'
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            description = match.group(1).strip()
            # Limpiar la descripción
            description = re.sub(r'\s+', ' ', description)
            # Remover texto innecesario
            description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
            return description[:150]  # Limitar longitud
        return None
    except Exception:
        return None


def get_related_search_terms(query):
    """Obtener términos relacionados para búsquedas adicionales"""
    query_lower = query.lower()
    related_terms = []
    
    # Mapeo de términos relacionados
    term_mapping = {
        'fractura': ['fracturas', 'fracturado', 'fracturada', 'quebrado', 'roto'],
        'neoplasia': ['neoplasias', 'tumor', 'tumores', 'cancer', 'cáncer', 'maligno', 'benigno'],
        'deshidratacion': ['deshidratación', 'deshidratado', 'deshidratada', 'hidratacion', 'hidratación'],
        'dolor': ['dolores', 'doloroso', 'dolorosa', 'dolencia'],
        'fiebre': ['fiebres', 'febril', 'temperatura', 'hipertermia'],
        'tos': ['toser', 'expectoracion', 'expectoración', 'catarro'],
        'nausea': ['nauseas', 'náuseas', 'vomito', 'vómito', 'vomitos', 'vómitos'],
        'mareo': ['mareos', 'vertigo', 'vértigo', 'mareado', 'mareada'],
        'fatiga': ['fatigas', 'cansancio', 'agotamiento', 'cansado', 'cansada'],
        'ansiedad': ['ansiedades', 'nervios', 'estres', 'estrés', 'nervioso', 'nerviosa'],
        'depresion': ['depresión', 'depresiones', 'tristeza', 'triste', 'tristeza'],
    }
    
    # Buscar términos relacionados
    for key, terms in term_mapping.items():
        if any(term in query_lower for term in terms + [key]):
            related_terms.extend([term for term in terms if term != query_lower])
            break
    
    # Si no se encontraron términos específicos, generar variaciones
    if not related_terms:
        if query_lower.endswith('s'):
            related_terms.append(query_lower[:-1])  # Singular
        else:
            related_terms.append(query_lower + 's')  # Plural
        
        # Agregar variaciones con acentos
        if 'a' in query_lower:
            related_terms.append(query_lower.replace('a', 'á'))
        if 'e' in query_lower:
            related_terms.append(query_lower.replace('e', 'é'))
        if 'i' in query_lower:
            related_terms.append(query_lower.replace('i', 'í'))
        if 'o' in query_lower:
            related_terms.append(query_lower.replace('o', 'ó'))
        if 'u' in query_lower:
            related_terms.append(query_lower.replace('u', 'ú'))
    
    return related_terms[:5]  # Máximo 5 términos relacionados


def clean_and_filter_diagnoses(diagnoses, query):
    """Limpiar y filtrar diagnósticos para mejorar la calidad"""
    try:
        # Remover duplicados
        seen_codes = set()
        cleaned_diagnoses = []
        
        for diag in diagnoses:
            if diag['code'] not in seen_codes:
                # Validar que el código sea válido
                if re.match(r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]?$', diag['code']):
                    # Limpiar descripción
                    description = diag['description'].strip()
                    description = re.sub(r'\s+', ' ', description)
                    
                    # Filtrar descripciones muy cortas o irrelevantes
                    if len(description) >= 5 and not description.lower().startswith('http'):
                        cleaned_diagnoses.append({
                            'code': diag['code'],
                            'description': description
                        })
                        seen_codes.add(diag['code'])
        
        # Ordenar por relevancia al término de búsqueda
        query_lower = query.lower()
        def relevance_score(diag):
            score = 0
            desc_lower = diag['description'].lower()
            code_lower = diag['code'].lower()
            
            # Puntuar por coincidencia exacta
            if query_lower in desc_lower:
                score += 10
            if query_lower in code_lower:
                score += 5
            
            # Puntuar por coincidencia parcial
            words = query_lower.split()
            for word in words:
                if word in desc_lower:
                    score += 2
                if word in code_lower:
                    score += 1
            
            return score
        
        cleaned_diagnoses.sort(key=relevance_score, reverse=True)
        
        return cleaned_diagnoses
        
    except Exception as e:
        current_app.logger.error(f"Error en limpieza de diagnósticos: {str(e)}")
        return diagnoses


def get_local_diagnoses(query):
    """Obtener diagnósticos de la base de datos local expandida"""
    query_lower = query.lower()
    
    # Base de datos expandida de diagnósticos CIE-10
    all_diagnoses = [
        # FRACTURAS - Basado en los resultados de Mediately
        {'code': 'M48.40X', 'description': 'Fractura vertebral por fatiga, localización no especificada'},
        {'code': 'M48.40XA', 'description': 'Fractura vertebral por fatiga, localización no especificada, contacto inicial por fractura'},
        {'code': 'M48.40XD', 'description': 'Fractura vertebral por fatiga, localización no especificada, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.40XG', 'description': 'Fractura vertebral por fatiga, localización no especificada, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.40XS', 'description': 'Fractura vertebral por fatiga, localización no especificada, secuela'},
        {'code': 'M48.41X', 'description': 'Fractura vertebral por fatiga, región occipitoatloaxoidea'},
        {'code': 'M48.41XA', 'description': 'Fractura vertebral por fatiga, región occipitoatloaxoidea, contacto inicial por fractura'},
        {'code': 'M48.41XD', 'description': 'Fractura vertebral por fatiga, región occipitoatloaxoidea, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.41XG', 'description': 'Fractura vertebral por fatiga, región occipitoatloaxoidea, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.41XS', 'description': 'Fractura vertebral por fatiga, región occipitoatloaxoidea, secuela'},
        {'code': 'M48.42X', 'description': 'Fractura vertebral por fatiga, región cervical'},
        {'code': 'M48.42XA', 'description': 'Fractura vertebral por fatiga, región cervical, contacto inicial por fractura'},
        {'code': 'M48.42XD', 'description': 'Fractura vertebral por fatiga, región cervical, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.42XG', 'description': 'Fractura vertebral por fatiga, región cervical, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.42XS', 'description': 'Fractura vertebral por fatiga, región cervical, secuela'},
        {'code': 'M48.43X', 'description': 'Fractura vertebral por fatiga, región cervicotorácica'},
        {'code': 'M48.43XA', 'description': 'Fractura vertebral por fatiga, región cervicotorácica, contacto inicial por fractura'},
        {'code': 'M48.43XD', 'description': 'Fractura vertebral por fatiga, región cervicotorácica, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.43XG', 'description': 'Fractura vertebral por fatiga, región cervicotorácica, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.43XS', 'description': 'Fractura vertebral por fatiga, región cervicotorácica, secuela'},
        {'code': 'M48.44X', 'description': 'Fractura vertebral por fatiga, región torácica'},
        {'code': 'M48.44XA', 'description': 'Fractura vertebral por fatiga, región torácica, contacto inicial por fractura'},
        {'code': 'M48.44XD', 'description': 'Fractura vertebral por fatiga, región torácica, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.44XG', 'description': 'Fractura vertebral por fatiga, región torácica, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.44XS', 'description': 'Fractura vertebral por fatiga, región torácica, secuela'},
        {'code': 'M48.45X', 'description': 'Fractura vertebral por fatiga, región dorsolumbar'},
        {'code': 'M48.45XA', 'description': 'Fractura vertebral por fatiga, región dorsolumbar, contacto inicial por fractura'},
        {'code': 'M48.45XD', 'description': 'Fractura vertebral por fatiga, región dorsolumbar, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.45XG', 'description': 'Fractura vertebral por fatiga, región dorsolumbar, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.45XS', 'description': 'Fractura vertebral por fatiga, región dorsolumbar, secuela'},
        {'code': 'M48.46X', 'description': 'Fractura vertebral por fatiga, región lumbar'},
        {'code': 'M48.46XA', 'description': 'Fractura vertebral por fatiga, región lumbar, contacto inicial por fractura'},
        {'code': 'M48.46XD', 'description': 'Fractura vertebral por fatiga, región lumbar, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.46XG', 'description': 'Fractura vertebral por fatiga, región lumbar, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.46XS', 'description': 'Fractura vertebral por fatiga, región lumbar, secuela'},
        {'code': 'M48.47X', 'description': 'Fractura vertebral por fatiga, región lumbosacra'},
        {'code': 'M48.47XA', 'description': 'Fractura vertebral por fatiga, región lumbosacra, contacto inicial por fractura'},
        {'code': 'M48.47XD', 'description': 'Fractura vertebral por fatiga, región lumbosacra, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.47XG', 'description': 'Fractura vertebral por fatiga, región lumbosacra, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.47XS', 'description': 'Fractura vertebral por fatiga, región lumbosacra, secuela'},
        {'code': 'M48.48X', 'description': 'Fractura vertebral por fatiga, regiones sacra y sacrococcígea'},
        {'code': 'M48.48XA', 'description': 'Fractura vertebral por fatiga, regiones sacra y sacrococcígea, contacto inicial por fractura'},
        {'code': 'M48.48XD', 'description': 'Fractura vertebral por fatiga, regiones sacra y sacrococcígea, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.48XG', 'description': 'Fractura vertebral por fatiga, regiones sacra y sacrococcígea, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.48XS', 'description': 'Fractura vertebral por fatiga, regiones sacra y sacrococcígea, secuela'},
        
        # VÉRTEBRA COLAPSADA
        {'code': 'M48.50XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, localización no especificada, contacto inicial por fractura'},
        {'code': 'M48.50XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, localización no especificada, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.50XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, localización no especificada, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.51XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región occipitoatloaxoidea, contacto inicial por fractura'},
        {'code': 'M48.51XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región occipitoatloaxoidea, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.51XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región occipitoatloaxoidea, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.52XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervical, contacto inicial por fractura'},
        {'code': 'M48.52XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervical, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.52XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervical, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.53XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervicodorsal, contacto inicial por fractura'},
        {'code': 'M48.53XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervicodorsal, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.53XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región cervicodorsal, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.54XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región torácica, contacto inicial por fractura'},
        {'code': 'M48.54XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región torácica, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.54XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región torácica, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.55XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región dorsolumbar, contacto inicial por fractura'},
        {'code': 'M48.55XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región dorsolumbar, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.55XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región dorsolumbar, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.56XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbar, contacto inicial por fractura'},
        {'code': 'M48.56XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbar, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.56XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbar, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.57XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbosacra, contacto inicial por fractura'},
        {'code': 'M48.57XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbosacra, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.57XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región lumbosacra, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M48.58XA', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región sacra y sacrococcígea, contacto inicial por fractura'},
        {'code': 'M48.58XD', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región sacra y sacrococcígea, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M48.58XG', 'description': 'Vértebra colapsada, no clasificada bajo otro concepto, región sacra y sacrococcígea, contacto sucesivo por fractura con retardo de consolidación'},
        
        # OSTEOPOROSIS CON FRACTURA
        {'code': 'M80.00X', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada'},
        {'code': 'M80.00XA', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, contacto inicial por fractura'},
        {'code': 'M80.00XD', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M80.00XG', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M80.00XK', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, contacto sucesivo por fractura con fracaso de consolidación'},
        {'code': 'M80.00XP', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, contacto sucesivo por fractura con unión defectuosa'},
        {'code': 'M80.00XS', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, localización no especificada, secuela'},
        {'code': 'M80.011', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho'},
        {'code': 'M80.011A', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, contacto inicial por fractura'},
        {'code': 'M80.011D', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M80.011G', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M80.011K', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, contacto sucesivo por fractura con fracaso de consolidación'},
        {'code': 'M80.011P', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, contacto sucesivo por fractura con unión defectuosa'},
        {'code': 'M80.011S', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro derecho, secuela'},
        {'code': 'M80.012', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo'},
        {'code': 'M80.012A', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, contacto inicial por fractura'},
        {'code': 'M80.012D', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, contacto sucesivo por fractura con curas rutinarias'},
        {'code': 'M80.012G', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, contacto sucesivo por fractura con retardo de consolidación'},
        {'code': 'M80.012K', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, contacto sucesivo por fractura con fracaso de consolidación'},
        {'code': 'M80.012P', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, contacto sucesivo por fractura con unión defectuosa'},
        {'code': 'M80.012S', 'description': 'Osteoporosis relacionada con la edad con fractura patológica actual, hombro izquierdo, secuela'},
        
        # FRACTURAS DENTALES
        {'code': 'K08.53', 'description': 'Fractura de materiales de restauración dental'},
        {'code': 'K08.530', 'description': 'Fractura de material de restauración dental, sin pérdida de material'},
        {'code': 'K08.531', 'description': 'Fractura de material de restauración dental, con pérdida de material'},
        {'code': 'K08.539', 'description': 'Fractura de material de restauración dental, no especificada'},
        
        # DIAGNÓSTICOS COMUNES ADICIONALES
            # Síntomas digestivos
            {'code': 'R19.7', 'description': 'Diarrea, no especificada'},
            {'code': 'K59.1', 'description': 'Diarrea funcional'},
            {'code': 'K58.0', 'description': 'Síndrome de intestino irritable con diarrea'},
            {'code': 'K58.9', 'description': 'Síndrome de intestino irritable sin diarrea'},
            {'code': 'P78.3', 'description': 'Diarrea neonatal no infecciosa'},
            {'code': 'R10.9', 'description': 'Dolor abdominal, no especificado'},
            {'code': 'R10.0', 'description': 'Dolor abdominal agudo'},
            {'code': 'R10.1', 'description': 'Dolor localizado en parte superior del abdomen'},
            {'code': 'R10.2', 'description': 'Dolor pélvico y perineal'},
            {'code': 'R10.3', 'description': 'Dolor localizado en otras partes del abdomen inferior'},
            {'code': 'R10.4', 'description': 'Dolor abdominal, no especificado'},
            {'code': 'K59.0', 'description': 'Estreñimiento'},
            {'code': 'K59.2', 'description': 'Megacolon neurogénico'},
            {'code': 'K59.3', 'description': 'Impactación fecal'},
            {'code': 'K59.4', 'description': 'Espasmo del esfínter anal'},
            
            # Síntomas generales
            {'code': 'R50.9', 'description': 'Fiebre, no especificada'},
            {'code': 'R50.0', 'description': 'Fiebre con escalofríos'},
            {'code': 'R50.1', 'description': 'Fiebre persistente'},
            {'code': 'R50.8', 'description': 'Otras fiebres especificadas'},
            {'code': 'R06.0', 'description': 'Disnea'},
            {'code': 'R06.1', 'description': 'Estridor'},
            {'code': 'R06.2', 'description': 'Sibilancia'},
            {'code': 'R06.3', 'description': 'Respiración periódica'},
            {'code': 'R06.4', 'description': 'Hiperventilación'},
            {'code': 'R06.5', 'description': 'Respiración bucal'},
            {'code': 'R06.6', 'description': 'Hipo'},
            {'code': 'R06.7', 'description': 'Estornudo'},
            {'code': 'R06.8', 'description': 'Otros trastornos de la respiración'},
            {'code': 'R06.9', 'description': 'Trastorno de la respiración, no especificado'},
            {'code': 'R05', 'description': 'Tos'},
            {'code': 'R51', 'description': 'Cefalea'},
            {'code': 'R52', 'description': 'Dolor, no clasificado en otra parte'},
            {'code': 'R52.0', 'description': 'Dolor agudo'},
            {'code': 'R52.1', 'description': 'Dolor crónico intratable'},
            {'code': 'R52.2', 'description': 'Otro dolor crónico'},
            {'code': 'R52.9', 'description': 'Dolor, no especificado'},
            
            # Síntomas cardiovasculares
            {'code': 'R00.0', 'description': 'Taquicardia, no especificada'},
            {'code': 'R00.1', 'description': 'Bradicardia, no especificada'},
            {'code': 'R00.2', 'description': 'Palpitaciones'},
            {'code': 'R00.8', 'description': 'Otras anormalidades del latido cardíaco'},
            {'code': 'R00.9', 'description': 'Anormalidad del latido cardíaco, no especificada'},
            {'code': 'R01.0', 'description': 'Soplo cardíaco benigno o inocente'},
            {'code': 'R01.1', 'description': 'Soplo cardíaco, no especificado'},
            {'code': 'R01.2', 'description': 'Otros sonidos cardíacos'},
            
            # Síntomas neurológicos
            {'code': 'R40.0', 'description': 'Somnolencia'},
            {'code': 'R40.1', 'description': 'Estupor'},
            {'code': 'R40.2', 'description': 'Coma, no especificado'},
            {'code': 'R40.3', 'description': 'Coma persistente'},
            {'code': 'R40.4', 'description': 'Coma transitorio'},
            {'code': 'R41.0', 'description': 'Desorientación, no especificada'},
            {'code': 'R41.1', 'description': 'Amnesia anterógrada'},
            {'code': 'R41.2', 'description': 'Amnesia retrógrada'},
            {'code': 'R41.3', 'description': 'Otras amnesias'},
            {'code': 'R41.4', 'description': 'Pérdida de memoria, no especificada'},
            {'code': 'R41.8', 'description': 'Otros síntomas y signos que involucran funciones cognitivas'},
            {'code': 'R41.9', 'description': 'Síntomas y signos que involucran funciones cognitivas, no especificados'},
            
            # Síntomas dermatológicos
            {'code': 'R21', 'description': 'Erupciones y otras lesiones cutáneas no especificadas'},
            {'code': 'R22.0', 'description': 'Tumoración, masa o bulto localizado en la cabeza'},
            {'code': 'R22.1', 'description': 'Tumoración, masa o bulto localizado en el cuello'},
            {'code': 'R22.2', 'description': 'Tumoración, masa o bulto localizado en el tronco'},
            {'code': 'R22.3', 'description': 'Tumoración, masa o bulto localizado en el miembro superior'},
            {'code': 'R22.4', 'description': 'Tumoración, masa o bulto localizado en el miembro inferior'},
            {'code': 'R22.9', 'description': 'Tumoración, masa o bulto localizado en sitio no especificado'},
            
            # Síntomas urinarios
            {'code': 'R30.0', 'description': 'Disuria'},
            {'code': 'R30.1', 'description': 'Tenesmo vesical'},
            {'code': 'R30.9', 'description': 'Micción dolorosa, no especificada'},
            {'code': 'R31', 'description': 'Hematuria no especificada'},
            {'code': 'R32', 'description': 'Incontinencia urinaria no especificada'},
            {'code': 'R33', 'description': 'Retención urinaria'},
            {'code': 'R34', 'description': 'Anuria y oliguria'},
            {'code': 'R35', 'description': 'Poliuria'},
            {'code': 'R36', 'description': 'Secreción uretral'},
            {'code': 'R39.0', 'description': 'Extravasación de orina'},
            {'code': 'R39.1', 'description': 'Otras dificultades con la micción'},
            {'code': 'R39.2', 'description': 'Uremia extrarenal'},
            {'code': 'R39.8', 'description': 'Otros síntomas y signos que involucran el sistema urinario'},
            {'code': 'R39.9', 'description': 'Síntomas y signos que involucran el sistema urinario, no especificados'},
            
        # Diagnósticos de deshidratación y depleción
        {'code': 'E86.0', 'description': 'Deshidratación'},
        {'code': 'E86.1', 'description': 'Hipovolemia'},
        {'code': 'E86.2', 'description': 'Depleción de volumen, no especificada'},
        {'code': 'E86.9', 'description': 'Depleción de volumen, no especificada'},
        {'code': 'E86', 'description': 'Depleción de volumen'},
        {'code': 'P74.1', 'description': 'Deshidratación del recién nacido'},
        {'code': 'P74.2', 'description': 'Alteraciones del equilibrio acidobásico del recién nacido'},
        {'code': 'P74.3', 'description': 'Alteraciones del equilibrio hidroelectrolítico del recién nacido'},
        
        # Diagnósticos de neoplasias
        {'code': 'C00', 'description': 'Neoplasia maligna del labio'},
        {'code': 'C01', 'description': 'Neoplasia maligna de la base de la lengua'},
        {'code': 'C02', 'description': 'Neoplasia maligna de otras partes y las no especificadas de la lengua'},
        {'code': 'C03', 'description': 'Neoplasia maligna de la encía'},
        {'code': 'C04', 'description': 'Neoplasia maligna del suelo de la boca'},
        {'code': 'C05', 'description': 'Neoplasia maligna del paladar'},
        {'code': 'C06', 'description': 'Neoplasia maligna de otras partes y las no especificadas de la boca'},
        {'code': 'C07', 'description': 'Neoplasia maligna de la glándula parótida'},
        {'code': 'C08', 'description': 'Neoplasia maligna de otras glándulas salivales mayores y las no especificadas'},
        {'code': 'C09', 'description': 'Neoplasia maligna de la amígdala'},
        {'code': 'C10', 'description': 'Neoplasia maligna de la orofaringe'},
        {'code': 'C11', 'description': 'Neoplasia maligna de la nasofaringe'},
        {'code': 'C12', 'description': 'Neoplasia maligna del seno piriforme'},
        {'code': 'C13', 'description': 'Neoplasia maligna de la hipofaringe'},
        {'code': 'C14', 'description': 'Neoplasia maligna de otras partes y las mal definidas de labio, cavidad bucal y faringe'},
        {'code': 'C15', 'description': 'Neoplasia maligna del esófago'},
        {'code': 'C16', 'description': 'Neoplasia maligna del estómago'},
        {'code': 'C17', 'description': 'Neoplasia maligna del intestino delgado'},
        {'code': 'C18', 'description': 'Neoplasia maligna del colon'},
        {'code': 'C19', 'description': 'Neoplasia maligna de la unión rectosigmoidea'},
        {'code': 'C20', 'description': 'Neoplasia maligna del recto'},
        {'code': 'C21', 'description': 'Neoplasia maligna del ano y del conducto anal'},
        {'code': 'C22', 'description': 'Neoplasia maligna del hígado y de las vías biliares intrahepáticas'},
        {'code': 'C23', 'description': 'Neoplasia maligna de la vesícula biliar'},
        {'code': 'C24', 'description': 'Neoplasia maligna de otras partes y las no especificadas de las vías biliares'},
        {'code': 'C25', 'description': 'Neoplasia maligna del páncreas'},
        {'code': 'C26', 'description': 'Neoplasia maligna de otros órganos digestivos y de localizaciones mal definidas dentro del aparato digestivo'},
        {'code': 'C30', 'description': 'Neoplasia maligna de la cavidad nasal y del oído medio'},
        {'code': 'C31', 'description': 'Neoplasia maligna de los senos paranasales'},
        {'code': 'C32', 'description': 'Neoplasia maligna de la laringe'},
        {'code': 'C33', 'description': 'Neoplasia maligna de la tráquea'},
        {'code': 'C34', 'description': 'Neoplasia maligna de los bronquios y del pulmón'},
        {'code': 'C37', 'description': 'Neoplasia maligna del timo'},
        {'code': 'C38', 'description': 'Neoplasia maligna del corazón, mediastino y pleura'},
        {'code': 'C39', 'description': 'Neoplasia maligna de otros órganos respiratorios y de localizaciones mal definidas del aparato respiratorio'},
        {'code': 'C40', 'description': 'Neoplasia maligna del hueso y del cartílago articular de los miembros'},
        {'code': 'C41', 'description': 'Neoplasia maligna del hueso y del cartílago articular de otras localizaciones y las no especificadas'},
        {'code': 'C43', 'description': 'Melanoma maligno de la piel'},
        {'code': 'C44', 'description': 'Otras neoplasias malignas de la piel'},
        {'code': 'C45', 'description': 'Mesotelioma'},
        {'code': 'C46', 'description': 'Sarcoma de Kaposi'},
        {'code': 'C47', 'description': 'Neoplasia maligna de los nervios periféricos y del sistema nervioso autónomo'},
        {'code': 'C48', 'description': 'Neoplasia maligna del tejido conjuntivo y de otros tejidos blandos del retroperitoneo y del peritoneo'},
        {'code': 'C49', 'description': 'Neoplasia maligna del tejido conjuntivo y de otros tejidos blandos de otras localizaciones y las no especificadas'},
        {'code': 'C50', 'description': 'Neoplasia maligna de la mama'},
        {'code': 'C51', 'description': 'Neoplasia maligna de la vulva'},
        {'code': 'C52', 'description': 'Neoplasia maligna de la vagina'},
        {'code': 'C53', 'description': 'Neoplasia maligna del cuello del útero'},
        {'code': 'C54', 'description': 'Neoplasia maligna del cuerpo del útero'},
        {'code': 'C55', 'description': 'Neoplasia maligna del útero, parte no especificada'},
        {'code': 'C56', 'description': 'Neoplasia maligna del ovario'},
        {'code': 'C57', 'description': 'Neoplasia maligna de otros órganos genitales femeninos y los no especificados'},
        {'code': 'C58', 'description': 'Neoplasia maligna de la placenta'},
        {'code': 'C60', 'description': 'Neoplasia maligna del pene'},
        {'code': 'C61', 'description': 'Neoplasia maligna de la próstata'},
        {'code': 'C62', 'description': 'Neoplasia maligna del testículo'},
        {'code': 'C63', 'description': 'Neoplasia maligna de otros órganos genitales masculinos y los no especificados'},
        {'code': 'C64', 'description': 'Neoplasia maligna del riñón, excepto de la pelvis renal'},
        {'code': 'C65', 'description': 'Neoplasia maligna de la pelvis renal'},
        {'code': 'C66', 'description': 'Neoplasia maligna del uréter'},
        {'code': 'C67', 'description': 'Neoplasia maligna de la vejiga urinaria'},
        {'code': 'C68', 'description': 'Neoplasia maligna de otros órganos urinarios y los no especificados'},
        {'code': 'C69', 'description': 'Neoplasia maligna del ojo y sus anexos'},
        {'code': 'C70', 'description': 'Neoplasia maligna de las meninges'},
        {'code': 'C71', 'description': 'Neoplasia maligna del encéfalo'},
        {'code': 'C72', 'description': 'Neoplasia maligna de la médula espinal, de los nervios craneales y de otras partes del sistema nervioso central'},
        {'code': 'C73', 'description': 'Neoplasia maligna de la glándula tiroides'},
        {'code': 'C74', 'description': 'Neoplasia maligna de la glándula suprarrenal'},
        {'code': 'C75', 'description': 'Neoplasia maligna de otras glándulas endocrinas y estructuras afines'},
        {'code': 'C76', 'description': 'Neoplasia maligna de otras localizaciones y las mal definidas'},
        {'code': 'C77', 'description': 'Neoplasia maligna de los ganglios linfáticos'},
        {'code': 'C78', 'description': 'Neoplasia maligna secundaria del aparato respiratorio y digestivo'},
        {'code': 'C79', 'description': 'Neoplasia maligna secundaria de otros órganos'},
        {'code': 'C80', 'description': 'Neoplasia maligna sin especificación de localización'},
        {'code': 'C81', 'description': 'Enfermedad de Hodgkin'},
        {'code': 'C82', 'description': 'Linfoma no Hodgkin, folicular'},
        {'code': 'C83', 'description': 'Linfoma no Hodgkin, difuso'},
        {'code': 'C84', 'description': 'Linfoma de células T, cutáneo y periférico'},
        {'code': 'C85', 'description': 'Linfoma no Hodgkin, de otro tipo y el no especificado'},
        {'code': 'C86', 'description': 'Otros tipos de linfoma T'},
        {'code': 'C88', 'description': 'Trastornos proliferativos malignos de células B'},
        {'code': 'C90', 'description': 'Mieloma múltiple y neoplasias malignas de células plasmáticas'},
        {'code': 'C91', 'description': 'Leucemia linfoide'},
        {'code': 'C92', 'description': 'Leucemia mieloide'},
        {'code': 'C93', 'description': 'Leucemia monocítica'},
        {'code': 'C94', 'description': 'Otras leucemias de tipo celular especificado'},
        {'code': 'C95', 'description': 'Leucemia de tipo celular no especificado'},
        {'code': 'C96', 'description': 'Otros tipos de neoplasias malignas de tejido linfático, hemopoyético y relacionados y los no especificados'},
        {'code': 'D00', 'description': 'Carcinoma in situ de la cavidad bucal, esófago y estómago'},
        {'code': 'D01', 'description': 'Carcinoma in situ de otros órganos digestivos y los no especificados'},
        {'code': 'D02', 'description': 'Carcinoma in situ del oído medio y del aparato respiratorio'},
        {'code': 'D03', 'description': 'Melanoma in situ'},
        {'code': 'D04', 'description': 'Carcinoma in situ de la piel'},
        {'code': 'D05', 'description': 'Carcinoma in situ de la mama'},
        {'code': 'D06', 'description': 'Carcinoma in situ del cuello del útero'},
        {'code': 'D07', 'description': 'Carcinoma in situ de otros órganos genitales y los no especificados'},
        {'code': 'D09', 'description': 'Carcinoma in situ de otros órganos y los no especificados'},
        {'code': 'D10', 'description': 'Neoplasia benigna de la boca y la faringe'},
        {'code': 'D11', 'description': 'Neoplasia benigna de las glándulas salivales mayores'},
        {'code': 'D12', 'description': 'Neoplasia benigna del colon, recto, conducto anal y ano'},
        {'code': 'D13', 'description': 'Neoplasia benigna de otras partes y las mal definidas del aparato digestivo'},
        {'code': 'D14', 'description': 'Neoplasia benigna del oído medio y del aparato respiratorio'},
        {'code': 'D15', 'description': 'Neoplasia benigna de otros órganos intratorácicos y los no especificados'},
        {'code': 'D16', 'description': 'Neoplasia benigna del hueso y del cartílago articular'},
        {'code': 'D17', 'description': 'Neoplasia benigna del tejido adiposo'},
        {'code': 'D18', 'description': 'Hemangioma y linfangioma, cualquier localización'},
        {'code': 'D19', 'description': 'Neoplasia benigna del tejido mesotelial'},
        {'code': 'D20', 'description': 'Neoplasia benigna del tejido conjuntivo y de otros tejidos blandos'},
        {'code': 'D21', 'description': 'Otras neoplasias benignas del tejido conjuntivo y de otros tejidos blandos'},
        {'code': 'D22', 'description': 'Nevo melanocítico'},
        {'code': 'D23', 'description': 'Otras neoplasias benignas de la piel'},
        {'code': 'D24', 'description': 'Neoplasia benigna de la mama'},
        {'code': 'D25', 'description': 'Leiomioma del útero'},
        {'code': 'D26', 'description': 'Otras neoplasias benignas del útero'},
        {'code': 'D27', 'description': 'Neoplasia benigna del ovario'},
        {'code': 'D28', 'description': 'Neoplasia benigna de otros órganos genitales femeninos y los no especificados'},
        {'code': 'D29', 'description': 'Neoplasia benigna de los órganos genitales masculinos'},
        {'code': 'D30', 'description': 'Neoplasia benigna de los órganos urinarios'},
        {'code': 'D31', 'description': 'Neoplasia benigna del ojo y sus anexos'},
        {'code': 'D32', 'description': 'Neoplasia benigna de las meninges'},
        {'code': 'D33', 'description': 'Neoplasia benigna del encéfalo y otras partes del sistema nervioso central'},
        {'code': 'D34', 'description': 'Neoplasia benigna de la glándula tiroides'},
        {'code': 'D35', 'description': 'Neoplasia benigna de otras glándulas endocrinas y las no especificadas'},
        {'code': 'D36', 'description': 'Neoplasia benigna de otras localizaciones y las no especificadas'},
        {'code': 'D37', 'description': 'Neoplasia de comportamiento incierto o desconocido de la cavidad bucal y de los órganos digestivos'},
        {'code': 'D38', 'description': 'Neoplasia de comportamiento incierto o desconocido del oído medio y de los órganos respiratorios e intratorácicos'},
        {'code': 'D39', 'description': 'Neoplasia de comportamiento incierto o desconocido de los órganos genitales femeninos'},
        {'code': 'D40', 'description': 'Neoplasia de comportamiento incierto o desconocido de los órganos genitales masculinos'},
        {'code': 'D41', 'description': 'Neoplasia de comportamiento incierto o desconocido de los órganos urinarios'},
        {'code': 'D42', 'description': 'Neoplasia de comportamiento incierto o desconocido de las meninges'},
        {'code': 'D43', 'description': 'Neoplasia de comportamiento incierto o desconocido del encéfalo y del sistema nervioso central'},
        {'code': 'D44', 'description': 'Neoplasia de comportamiento incierto o desconocido de las glándulas endocrinas'},
        {'code': 'D45', 'description': 'Policitemia vera'},
        {'code': 'D46', 'description': 'Síndromes mielodisplásicos'},
        {'code': 'D47', 'description': 'Otras neoplasias de comportamiento incierto del tejido linfático, hemopoyético y relacionado'},
        {'code': 'D48', 'description': 'Neoplasia de comportamiento incierto o desconocido de otras localizaciones y las no especificadas'},
        {'code': 'D49', 'description': 'Neoplasia de comportamiento no especificado'},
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
            
            # MORDEDURAS DE ANIMALES - W54.0x
            {'code': 'W54.0XA', 'description': 'Mordedura de perro, contacto inicial'},
            {'code': 'W54.0XD', 'description': 'Mordedura de perro, contacto subsiguiente con curas rutinarias'},
            {'code': 'W54.0XS', 'description': 'Mordedura de perro, secuela'},
            {'code': 'W54.0XG', 'description': 'Mordedura de perro, contacto subsiguiente con retraso en la curación'},
            {'code': 'W54.0XP', 'description': 'Mordedura de perro, contacto subsiguiente con mal unión'},
            {'code': 'W54.0XX', 'description': 'Mordedura de perro, contacto subsiguiente no especificado'},
            {'code': 'W54.0X', 'description': 'Mordedura de perro'},
            
            # Otras mordeduras de perro
            {'code': 'W54.1XA', 'description': 'Arañazo de perro, contacto inicial'},
            {'code': 'W54.2XA', 'description': 'Otro contacto traumático con perro, contacto inicial'},
            {'code': 'W54.3XA', 'description': 'Contacto traumático con perro no especificado, contacto inicial'},
    ]
    
    # Filtrar diagnósticos por término de búsqueda
    query_lower = query.lower()
    diagnoses = []
    
    # Función para normalizar texto (remover acentos)
    def normalize_text(text):
        replacements = {
            'á': 'a', 'é': 'e', 'í': 'i', 'ó': 'o', 'ú': 'u',
            'ñ': 'n', 'ü': 'u', 'ç': 'c'
        }
        for old, new in replacements.items():
            text = text.replace(old, new).replace(old.upper(), new.upper())
        return text
    
    query_normalized = normalize_text(query_lower)
    
    for diagnosis in all_diagnoses:
        description_normalized = normalize_text(diagnosis['description'].lower())
        code_lower = diagnosis['code'].lower()
        
        if (query_normalized in description_normalized or 
            query_normalized in code_lower or
            query_lower in diagnosis['description'].lower() or 
            query_lower in code_lower):
            diagnoses.append(diagnosis)
    
    # Si no hay resultados específicos, mostrar diagnósticos relacionados
    if not diagnoses:
        # Buscar diagnósticos que contengan palabras relacionadas
        related_terms = {
            'dolor': ['dolor', 'doloroso', 'dolores'],
            'fiebre': ['fiebre', 'febril', 'temperatura'],
            'tos': ['tos', 'toser', 'expectoración'],
            'nausea': ['nausea', 'náusea', 'vómito', 'vomito'],
            'mareo': ['mareo', 'vértigo', 'vertigo', 'mareos'],
            'fatiga': ['fatiga', 'cansancio', 'agotamiento'],
            'ansiedad': ['ansiedad', 'nervios', 'estrés', 'estres'],
            'depresion': ['depresión', 'depresion', 'tristeza'],
            'deplec': ['deplec', 'depleción', 'deplecion', 'depletion'],
        }
        
        for term, synonyms in related_terms.items():
            if any(syn in query_lower for syn in synonyms):
                for diagnosis in all_diagnoses:
                    if any(syn in diagnosis['description'].lower() for syn in synonyms):
                        diagnoses.append(diagnosis)
                break
    
    # Si aún no hay resultados, mostrar diagnósticos comunes
    if not diagnoses:
        common_diagnoses = [
            {'code': 'R19.7', 'description': 'Diarrea, no especificada'},
            {'code': 'R10.9', 'description': 'Dolor abdominal, no especificado'},
            {'code': 'R50.9', 'description': 'Fiebre, no especificada'},
            {'code': 'R06.0', 'description': 'Disnea'},
            {'code': 'R05', 'description': 'Tos'},
            {'code': 'R51', 'description': 'Cefalea'},
            {'code': 'R52.9', 'description': 'Dolor, no especificado'},
            {'code': 'R00.2', 'description': 'Palpitaciones'},
        ]
        diagnoses = common_diagnoses
    
    return diagnoses

# ===== RUTAS PARA GESTIÓN DE BITÁCORA =====

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>', methods=['GET'])
@login_required
def get_service_details(attention_id, service_id):
    """Obtener detalles de un servicio específico"""
    try:
        from models.medical_attention import MedicalAttentionService, MedicalAttentionDiagnosis
        
        service = MedicalAttentionService.query.filter_by(
            id=service_id,
            medical_attention_id=attention_id
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Cargar diagnósticos múltiples
        diagnoses = MedicalAttentionDiagnosis.query.filter_by(
            medical_attention_service_id=service_id
        ).order_by(
            MedicalAttentionDiagnosis.diagnosis_type, 
            MedicalAttentionDiagnosis.created_at
        ).all()
        
        # Convertir diagnósticos a diccionario
        diagnoses_data = []
        for diagnosis in diagnoses:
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
            
            # Agregar campos de display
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
        
        return jsonify({
            'success': True,
            'service': {
                'id': service.id,
                'service_name': service.service.name_es if service.service else 'N/A',
                'hora_inicio': format_datetime_for_frontend(service.hora_inicio),
                'hora_fin': format_datetime_for_frontend(service.hora_fin),
                'session_user_id': service.session_user_id,
                'diagnosis': service.diagnosis,
                'status': service.status,
                'observations': getattr(service, 'observations', None),
                'diagnoses': diagnoses_data  # Agregar diagnósticos múltiples
            }
        })
        
    except Exception as e:
        print(f"Error al obtener detalles del servicio: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>/update', methods=['PUT'])
@login_required
def update_service_bitacora(attention_id, service_id):
    """Actualizar datos de bitácora de un servicio"""
    try:
        from models.medical_attention import MedicalAttentionService
        
        data = request.get_json()
        
        service = MedicalAttentionService.query.filter_by(
            id=service_id,
            medical_attention_id=attention_id
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Importar modelos necesarios antes de hacer cambios
        from models.employee import Employee
        from models.medical_attention import MedicalAttention
        from models.hospitalization import Hospitalization, HospitalizationStaff
        
        # Guardar el session_user_id anterior ANTES de cualquier cambio
        old_session_user_id = service.session_user_id
        
        # Validar que la hora de inicio no sea mayor que la hora de fin
        start_time_dt = None
        end_time_dt = None
        
        if 'start_time' in data and data['start_time']:
            start_time_dt = parse_datetime_from_frontend(data['start_time'])
        
        if 'end_time' in data and data['end_time']:
            end_time_dt = parse_datetime_from_frontend(data['end_time'])
        elif 'end_time' in data and not data['end_time']:
            # Si se está quitando end_time, usar None
            end_time_dt = None
        else:
            # Si no viene end_time en el request, mantener el valor actual
            end_time_dt = service.hora_fin
        
        # Usar el start_time actual si no viene en el request
        if not start_time_dt:
            start_time_dt = service.hora_inicio
        
        # Validar solo si ambos tienen valores
        if start_time_dt and end_time_dt and start_time_dt > end_time_dt:
            return jsonify({
                'success': False,
                'message': 'La hora de inicio no puede ser mayor que la hora de fin'
            }), 400
        
        # Actualizar campos
        if 'staff_id' in data:
            service.session_user_id = data['staff_id']
        
        if 'start_time' in data and data['start_time']:
            service.hora_inicio = start_time_dt
        
        if 'end_time' in data and data['end_time']:
            service.hora_fin = end_time_dt
            # Si se establece hora_fin, cambiar status a 'F' (Finalizado) si no está ya establecido
            if 'status' not in data:
                service.status = 'F'
        elif 'end_time' in data and not data['end_time']:
            service.hora_fin = None
            # Si se quita hora_fin, cambiar status a 'E' (Ejecutando) si no está ya establecido
            if service.hora_inicio and 'status' not in data:
                service.status = 'E'
        
        if 'diagnosis' in data:
            service.diagnosis = data['diagnosis']
        
        if 'observations' in data:
            service.observations = data['observations']
        
        if 'status' in data:
            service.status = data['status']
            # Si el estado se cambia a 'F' (Finalizado) y no hay hora_fin, establecerla a la hora actual
            if service.status == 'F' and service.hora_fin is None and service.hora_inicio:
                from utils.timezone import get_current_local_time
                service.hora_fin = get_current_local_time()
        
        # ===== MANEJAR DESCUENTOS =====
        if 'discount_percentage' in data:
            from decimal import Decimal
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            service.discount_percentage = discount_percentage
            
            # Calcular subtotal (precio unitario * cantidad)
            subtotal = (service.unit_price or Decimal('0')) * (service.quantity or Decimal('1'))
            
            # Calcular monto de descuento
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            service.discount_amount = discount_amount
            
            # Calcular total con descuento
            service.total_price = subtotal - discount_amount
            
            current_app.logger.info(
                f"Descuento aplicado a servicio {service_id}: "
                f"subtotal=${subtotal:.2f}, descuento={discount_percentage}% "
                f"(${discount_amount:.2f}), total=${service.total_price:.2f}"
            )
        
        # Obtener el session_user_id actual después de posibles cambios
        current_session_user_id = service.session_user_id
        
        # Si el servicio se finaliza (status='F'), liberar al médico asignado directamente
        # No se valida otras actividades porque el sistema no permite más de dos actividades abiertas
        is_finalized = service.status == 'F'
        
        current_app.logger.info(
            f"Verificando liberacion de medico - Servicio {service_id}: "
            f"status={service.status}, is_finalized={is_finalized}, "
            f"session_user_id={current_session_user_id}"
        )
        
        if is_finalized and current_session_user_id:
            employee = Employee.query.get(current_session_user_id)
            current_app.logger.info(
                f"Empleado encontrado: {employee.id if employee else 'None'}, "
                f"estado actual: {employee.medical_status if employee else 'N/A'}"
            )
            
            if employee:
                # Cambiar directamente a DISPONIBLE sin validar otras actividades
                employee.medical_status = 'DISPONIBLE'
                current_app.logger.info(
                    f"Medico {employee.id} ({employee.first_name} {employee.last_name}) "
                    f"marcado como DISPONIBLE despues de finalizar servicio"
                )
                # Forzar el flush para asegurar que el cambio se registre
                db.session.flush()
        
        # Si se cambió el personal médico, liberar al médico anterior directamente
        if old_session_user_id and old_session_user_id != current_session_user_id:
            old_employee = Employee.query.get(old_session_user_id)
            if old_employee:
                # Cambiar directamente a DISPONIBLE sin validar otras actividades
                old_employee.medical_status = 'DISPONIBLE'
                current_app.logger.info(
                    f"Medico anterior {old_employee.id} "
                    f"({old_employee.first_name} {old_employee.last_name}) "
                    f"marcado como DISPONIBLE"
                )
                db.session.flush()
        
        # ===== CALCULAR PRECIO DE HORA VARIABLE SI ES SERVICIO DE TIPO VARIABLE_HOURS =====
        if (service.service and 
            service.service.multiplier_type == 'variable_hours' and 
            service.hora_inicio and 
            service.hora_fin):
            
            from models.service import ServicePrice
            from decimal import Decimal
            from math import ceil
            
            # Obtener la categoría del servicio desde la atención médica
            attention = MedicalAttention.query.get(attention_id)
            category_id = None
            if attention and attention.location_category:
                category_id = get_service_category_from_location(attention.location_category)
            else:
                # Si no hay categoría, usar la categoría estándar (2)
                category_id = 2
            
            # Buscar el precio de hora variable para esta categoría
            service_price = ServicePrice.query.filter_by(
                service_id=service.service_id,
                service_category_id=category_id,
                is_active=True
            ).first()
            
            if service_price and service_price.first_hour_price and service_price.additional_hour_price:
                # Calcular tiempo transcurrido en minutos
                time_difference = service.hora_fin - service.hora_inicio
                total_minutes = int(time_difference.total_seconds() / 60)
                
                # Aplicar fórmula de hora variable
                first_hour_price = float(service_price.first_hour_price)
                additional_hour_price = float(service_price.additional_hour_price)
                
                if total_minutes <= 60:
                    # Si es 60 minutos o menos, solo cobrar la primera hora
                    calculated_price = first_hour_price
                else:
                    # Si pasa de 60 minutos, calcular horas adicionales (redondear hacia arriba)
                    remaining_minutes = total_minutes - 60
                    additional_hours = ceil(remaining_minutes / 60.0)
                    calculated_price = first_hour_price + (additional_hours * additional_hour_price)
                
                # Actualizar precios del servicio
                service.unit_price = Decimal(str(calculated_price))
                # Guardar cantidad como horas para mostrar en la interfaz
                service.quantity = Decimal(str(total_minutes / 60.0))
                
                print(f"💰 Precio de hora variable calculado para servicio {service_id}:")
                print(f"   - Categoría: {category_id}")
                print(f"   - Tiempo: {total_minutes} minutos")
                print(f"   - Primera hora: ${first_hour_price:.2f}")
                print(f"   - Hora adicional: ${additional_hour_price:.2f}")
                print(f"   - Precio calculado: ${calculated_price:.2f}")
        
        # ===== RECALCULAR TOTAL CON DESCUENTO DESPUÉS DE CUALQUIER CAMBIO =====
        # Esto asegura que el total_price siempre refleje el descuento actual
        # IMPORTANTE: Esto debe ejecutarse DESPUÉS de cualquier cambio en unit_price o quantity
        from decimal import Decimal
        
        # Verificar si es servicio con horas variables
        is_variable_hours = service.service and service.service.multiplier_type and service.service.multiplier_type.upper() == 'VARIABLE_HOURS'
        
        if is_variable_hours:
            # Para servicios con horas variables, el unit_price ya contiene el precio total calculado
            # (primera hora + horas adicionales), NO multiplicar por quantity
            subtotal = service.unit_price or Decimal('0')
        else:
            # Para otros servicios, multiplicar precio unitario por cantidad
            subtotal = (service.unit_price or Decimal('0')) * (service.quantity or Decimal('1'))
        
        discount_percentage = service.discount_percentage or Decimal('0')
        discount_amount = subtotal * (discount_percentage / Decimal('100'))
        service.discount_amount = discount_amount
        service.total_price = subtotal - discount_amount
        
        current_app.logger.info(
            f"Total recalculado para servicio {service_id}: "
            f"subtotal=${subtotal:.2f}, descuento={discount_percentage}% "
            f"(${discount_amount:.2f}), total_final=${service.total_price:.2f}"
        )
        
        # Guardar todos los cambios en la base de datos
        db.session.commit()
        current_app.logger.info(f"Cambios guardados en la base de datos para servicio {service_id}")
        
        # Refrescar el servicio para obtener datos actualizados
        db.session.refresh(service)
        
        # Preparar respuesta con datos actualizados
        service_data = {
            'id': service.id,
            'quantity': float(service.quantity) if service.quantity else 0.0,
            'unit_price': float(service.unit_price) if service.unit_price else 0.0,
            'total_price': float(service.total_price) if service.total_price else 0.0,
            'discount_percentage': float(service.discount_percentage) if service.discount_percentage else 0.0,
            'discount_amount': float(service.discount_amount) if service.discount_amount else 0.0,
            'hora_inicio': format_datetime_for_frontend(service.hora_inicio) if service.hora_inicio else None,
            'hora_fin': format_datetime_for_frontend(service.hora_fin) if service.hora_fin else None,
            'status': service.status
        }
        
        return jsonify({
            'success': True,
            'message': 'Servicio actualizado correctamente',
            'service': service_data
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error al actualizar servicio: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/service/<int:service_id>/register-activity', methods=['POST'])
@login_required
def register_service_activity(attention_id, service_id):
    """Registrar actividad de servicio desde modal de administrador"""
    try:
        from models.medical_attention import MedicalAttentionService
        
        data = request.get_json()
        
        service = MedicalAttentionService.query.filter_by(
            id=service_id,
            medical_attention_id=attention_id
        ).first()
        
        if not service:
            return jsonify({'success': False, 'message': 'Servicio no encontrado'}), 404
        
        # Validar que la hora de inicio no sea mayor que la hora de fin
        start_time_dt = None
        end_time_dt = None
        
        if 'start_time' in data and data['start_time']:
            start_time_dt = parse_datetime_from_frontend(data['start_time'])
        
        if 'end_time' in data and data['end_time']:
            end_time_dt = parse_datetime_from_frontend(data['end_time'])
        
        if start_time_dt and end_time_dt and start_time_dt > end_time_dt:
            return jsonify({
                'success': False,
                'message': 'La hora de inicio no puede ser mayor que la hora de fin'
            }), 400
        
        # Actualizar campos de bitácora
        if 'staff_id' in data:
            service.session_user_id = data['staff_id']
        
        if start_time_dt:
            service.hora_inicio = start_time_dt
        
        if end_time_dt:
            service.hora_fin = end_time_dt
            service.status = 'F'  # Finalizado
        else:
            service.status = 'E'  # Ejecutando
        
        if 'diagnosis' in data:
            service.diagnosis = data['diagnosis']
        
        if 'observations' in data:
            service.observations = data['observations']
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Actividad registrada correctamente'
        })
        
    except Exception as e:
        db.session.rollback()
        print(f"Error al registrar actividad: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500

# ============================================================================
# RUTAS PARA MEDICAMENTOS FUERA DE INVENTARIO
# ============================================================================

@api_bp.route('/medical-attention/<int:attention_id>/add-out-of-inventory', methods=['POST'])
@login_required
def add_out_of_inventory_medication(attention_id):
    """Agregar medicamento fuera de inventario a atención médica"""
    try:
        from models.medical_attention import MedicalAttentionOutOfInventory, MedicalAttention
        from extensions import db
        from utils.realtime_updates import json_response_no_cache
        
        # Verificar que la atención existe
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return json_response_no_cache({'success': False, 'message': 'Atención médica no encontrada'}, 404)
        
        # NOTA: No se requiere maleta para medicamentos fuera de inventario
        # Estos son medicamentos externos que el paciente trae o se obtienen de otra fuente
        
        # Obtener datos del request
        data = request.get_json()
        medication_name = data.get('medication_name', '').strip()
        quantity = data.get('quantity', 1)
        unit_measure = data.get('unit_measure', 'unidades')
        notes = data.get('notes', '').strip()
        
        # Validaciones
        if not medication_name:
            return json_response_no_cache({'success': False, 'message': 'El nombre del medicamento es requerido'}, 400)
        
        if quantity <= 0:
            return json_response_no_cache({'success': False, 'message': 'La cantidad debe ser mayor a 0'}, 400)
        
        # Crear el medicamento fuera de inventario
        out_of_inventory_medication = MedicalAttentionOutOfInventory(
            medical_attention_id=attention_id,
            medication_name=medication_name,
            quantity=quantity,
            unit_measure=unit_measure,
            notes=notes,
            created_by=current_user.id
        )
        
        db.session.add(out_of_inventory_medication)
        db.session.commit()
        
        # Refrescar para obtener datos actualizados
        db.session.refresh(out_of_inventory_medication)
        
        return json_response_no_cache({
            'success': True,
            'message': 'Medicamento fuera de inventario agregado correctamente',
            'medication': out_of_inventory_medication.to_dict()
        })
        
    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': str(e)}, 500)

@api_bp.route('/medical-attention/<int:attention_id>/remove-out-of-inventory/<int:medication_id>', methods=['DELETE'])
@login_required
def remove_out_of_inventory_medication(attention_id, medication_id):
    """Eliminar medicamento fuera de inventario de atención médica"""
    from models.medical_attention import MedicalAttentionOutOfInventory
    from extensions import db
    from utils.realtime_updates import json_response_no_cache
    
    try:
        # Buscar el medicamento
        medication = MedicalAttentionOutOfInventory.query.filter_by(
            medical_attention_id=attention_id,
            id=medication_id
        ).first()
        
        if not medication:
            return json_response_no_cache({'success': False, 'message': 'Medicamento fuera de inventario no encontrado'}, 404)
        
        # Verificar permisos (solo quien lo creó o administrador puede eliminarlo)
        if medication.created_by != current_user.id and not current_user.has_role('admin') and not current_user.has_role('general'):
            return json_response_no_cache({'success': False, 'message': 'No tienes permisos para eliminar este medicamento'}, 403)
        
        medication_name = medication.medication_name
        
        db.session.delete(medication)
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': 'Medicamento fuera de inventario eliminado correctamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': str(e)}, 500)

@api_bp.route('/medical-attention/<int:attention_id>/out-of-inventory/<int:medication_id>/update-pricing', methods=['POST'])
@login_required
def update_out_of_inventory_pricing(attention_id, medication_id):
    """Actualizar precio de medicamento fuera de inventario (solo administradores)"""
    try:
        from models.medical_attention import MedicalAttentionOutOfInventory
        from extensions import db
        # Verificar que el usuario es administrador
        if not current_user.has_role('admin') and not current_user.has_role('general'):
            return jsonify({'success': False, 'message': 'Solo administradores pueden asignar precios'}), 403
        
        # Buscar el medicamento
        medication = MedicalAttentionOutOfInventory.query.filter_by(
            medical_attention_id=attention_id,
            id=medication_id
        ).first()
        
        if not medication:
            return jsonify({'success': False, 'message': 'Medicamento fuera de inventario no encontrado'}), 404
        
        # Obtener precio del request
        data = request.get_json()
        unit_price = data.get('unit_price')
        
        if unit_price is None:
            return jsonify({'success': False, 'message': 'El precio unitario es requerido'}), 400
        
        try:
            unit_price = float(unit_price)
            if unit_price < 0:
                return jsonify({'success': False, 'message': 'El precio no puede ser negativo'}), 400
        except (ValueError, TypeError):
            return jsonify({'success': False, 'message': 'El precio debe ser un número válido'}), 400
        
        # Actualizar precio
        medication.update_pricing(unit_price, current_user.id)
        
        # Manejar descuentos si vienen en el request
        if 'discount_percentage' in data:
            from decimal import Decimal
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            medication.discount_percentage = discount_percentage
            
            # Recalcular total con descuento
            subtotal = Decimal(str(medication.unit_price or 0)) * Decimal(str(medication.quantity or 1))
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            medication.discount_amount = discount_amount
            medication.total_price = subtotal - discount_amount
        
        db.session.commit()
        return jsonify({
            'success': True,
            'message': 'Precio actualizado correctamente',
            'medication': medication.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/inventory/<int:inventory_id>/update', methods=['PUT'])
@login_required
def update_inventory_discount(attention_id, inventory_id):
    """Actualizar descuento de item de inventario"""
    try:
        from models.medical_attention import MedicalAttentionInventory
        from decimal import Decimal
        
        data = request.get_json()
        inventory_item = MedicalAttentionInventory.query.filter_by(
            id=inventory_id,
            medical_attention_id=attention_id
        ).first()
        
        if not inventory_item:
            return jsonify({'success': False, 'message': 'Item de inventario no encontrado'}), 404
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            inventory_item.discount_percentage = discount_percentage
            
            # Recalcular total con descuento
            subtotal = Decimal(str(inventory_item.unit_price or 0)) * Decimal(str(inventory_item.quantity or 1))
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            inventory_item.discount_amount = discount_amount
            inventory_item.total_price = subtotal - discount_amount
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Descuento de inventario actualizado correctamente',
            'inventory': {
                'id': inventory_item.id,
                'total_price': float(inventory_item.total_price) if inventory_item.total_price else 0.0,
                'discount_percentage': float(inventory_item.discount_percentage) if inventory_item.discount_percentage else 0.0,
                'discount_amount': float(inventory_item.discount_amount) if inventory_item.discount_amount else 0.0
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/formula/<int:formula_id>/update', methods=['PUT'])
@login_required
def update_formula_discount(attention_id, formula_id):
    """Actualizar descuento de fórmula"""
    try:
        from models.medical_attention import MedicalAttentionFormula
        from decimal import Decimal
        
        data = request.get_json()
        formula_item = MedicalAttentionFormula.query.filter_by(
            id=formula_id,
            medical_attention_id=attention_id
        ).first()
        
        if not formula_item:
            return jsonify({'success': False, 'message': 'Fórmula no encontrada'}), 404
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            formula_item.discount_percentage = discount_percentage
            
            # Recalcular total con descuento
            subtotal = Decimal(str(formula_item.unit_price or 0)) * Decimal(str(formula_item.quantity or 1))
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            formula_item.discount_amount = discount_amount
            formula_item.total_price = subtotal - discount_amount
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Descuento de fórmula actualizado correctamente',
            'formula': {
                'id': formula_item.id,
                'total_price': float(formula_item.total_price) if formula_item.total_price else 0.0,
                'discount_percentage': float(formula_item.discount_percentage) if formula_item.discount_percentage else 0.0,
                'discount_amount': float(formula_item.discount_amount) if formula_item.discount_amount else 0.0
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/laboratory/<int:laboratory_id>/update', methods=['PUT'])
@login_required
def update_laboratory_discount(attention_id, laboratory_id):
    """Actualizar descuento de examen de laboratorio"""
    try:
        from models.medical_attention import MedicalAttentionLaboratory
        from decimal import Decimal
        
        data = request.get_json()
        lab_exam = MedicalAttentionLaboratory.query.filter_by(
            id=laboratory_id,
            medical_attention_id=attention_id
        ).first()
        
        if not lab_exam:
            return jsonify({'success': False, 'message': 'Examen de laboratorio no encontrado'}), 404
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            lab_exam.discount_percentage = discount_percentage
            
            # Recalcular total con descuento
            subtotal = Decimal(str(lab_exam.unit_price or 0)) * Decimal(str(lab_exam.quantity or 1))
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            lab_exam.discount_amount = discount_amount
            lab_exam.total_price = subtotal - discount_amount
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Descuento de laboratorio actualizado correctamente',
            'laboratory': {
                'id': lab_exam.id,
                'total_price': float(lab_exam.total_price) if lab_exam.total_price else 0.0,
                'discount_percentage': float(lab_exam.discount_percentage) if lab_exam.discount_percentage else 0.0,
                'discount_amount': float(lab_exam.discount_amount) if lab_exam.discount_amount else 0.0
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/out-of-inventory/<int:medication_id>/update', methods=['PUT'])
@login_required
def update_out_of_inventory_discount(attention_id, medication_id):
    """Actualizar descuento de medicamento fuera de inventario"""
    try:
        from models.medical_attention import MedicalAttentionOutOfInventory
        from decimal import Decimal
        
        data = request.get_json()
        medication = MedicalAttentionOutOfInventory.query.filter_by(
            id=medication_id,
            medical_attention_id=attention_id
        ).first()
        
        if not medication:
            return jsonify({'success': False, 'message': 'Medicamento fuera de inventario no encontrado'}), 404
        
        # Manejar descuentos
        if 'discount_percentage' in data:
            discount_percentage = Decimal(str(data.get('discount_percentage', 0)))
            medication.discount_percentage = discount_percentage
            
            # Recalcular total con descuento
            subtotal = Decimal(str(medication.unit_price or 0)) * Decimal(str(medication.quantity or 1))
            discount_amount = subtotal * (discount_percentage / Decimal('100'))
            medication.discount_amount = discount_amount
            medication.total_price = subtotal - discount_amount
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Descuento de medicamento actualizado correctamente',
            'medication': {
                'id': medication.id,
                'total_price': float(medication.total_price) if medication.total_price else 0.0,
                'discount_percentage': float(medication.discount_percentage) if medication.discount_percentage else 0.0,
                'discount_amount': float(medication.discount_amount) if medication.discount_amount else 0.0
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@api_bp.route('/medical-attention/<int:attention_id>/out-of-inventory', methods=['GET'])
@login_required
def get_out_of_inventory_medications(attention_id):
    """Obtener medicamentos fuera de inventario de una atención médica"""
    try:
        from models.medical_attention import MedicalAttentionOutOfInventory, MedicalAttention
        
        # Verificar que la atención existe
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return jsonify({'success': False, 'message': 'Atención médica no encontrada'}), 404
        
        # Obtener medicamentos fuera de inventario
        medications = MedicalAttentionOutOfInventory.query.filter_by(
            medical_attention_id=attention_id
        ).all()
        
        return jsonify({
            'success': True,
            'medications': [medication.to_dict() for medication in medications]
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


def clean_description_general(description):
    """Limpiar descripción de manera general para cualquier código CIE-10"""
    import re
    
    # Limpiar espacios múltiples
    description = re.sub(r'\s+', ' ', description)
    
    # Remover palabras comunes al inicio
    description = re.sub(r'^(de|del|la|el|los|las|un|una|con|sin|para|por)\s+', '', description, flags=re.IGNORECASE)
    
    # Remover sufijos específicos de códigos CIE-10 que se mezclan con la descripción
    # Solo remover patrones específicos como X, XA, XD, XS, etc.
    # PERO NO remover letras que son parte de palabras válidas
    description = re.sub(r'^X[A-Z]?\s*', '', description)  # Remover X seguido de 0-1 letras
    
    # Arreglar casos específicos donde se removió incorrectamente
    if description.startswith('ordido'):
        description = 'M' + description
    if description.startswith('olpeado'):
        description = 'G' + description
    if description.startswith('tro contacto'):
        description = 'O' + description
    if description.startswith('initis'):
        description = 'R' + description
    if description.startswith('ermatitis'):
        description = 'D' + description
    if description.startswith('nfermedades'):
        description = 'E' + description
    if description.startswith('ontacto'):
        description = 'C' + description
    
    # Remover texto de footer de Mediately (más agresivo)
    footer_patterns = [
        r'Cambia.*$',
        r'MEDIATELY.*$',
        r'©.*$',
        r'España.*$',
        r'Journal.*$',
        r'Publicidad.*$',
        r'Empleo.*$',
        r'PRO para empresas.*$',
        r'Interacciones.*$',
        r'ASISTENCIA.*$',
        r'Ayuda y soporte.*$',
        r'Contacto.*$',
        r'POLÍTICAS.*$',
        r'Términos y condiciones.*$',
        r'Política de privacidad.*$',
        r'Configuración de cookies.*$',
        r'Política de cookies.*$',
        r'DESCARGAR LA APP.*$',
        r'Escanee con la cámara.*$',
        r'Ask Elly.*$',
        r'La inteligencia artificial.*$',
        r'Acuerdo de IA.*$',
        r'¡Hola, soy Elly!.*$',
        r'България.*$',
        r'Česká republika.*$',
        r'Deutschland.*$',
        r'France.*$',
        r'Ελλάδα.*$',
        r'Hrvatska.*$',
        r'Magyarország.*$',
        r'Italia.*$',
        r'Polska.*$',
        r'Română.*$',
        r'Srbija.*$',
        r'Slovenija.*$',
        r'Slovensko.*$'
    ]
    
    for pattern in footer_patterns:
        description = re.sub(pattern, '', description)
    
    # Limpiar texto que parece ser de navegación o categorías
    description = re.sub(r'^[A-Z]+\s*$', '', description)  # Solo mayúsculas
    description = re.sub(r'^[A-Z\s]+ENFERMEDADES.*$', '', description)  # Categorías de enfermedades
    description = re.sub(r'^[A-Z\s]+RASTORNOS.*$', '', description)  # Trastornos
    description = re.sub(r'^[A-Z\s]+EXTERNAS.*$', '', description)  # Causas externas
    
    # NO remover caracteres al inicio - pueden ser parte de la descripción válida
    # description = re.sub(r'^[a-záéíóúñü]\s*', '', description)  # Minúsculas al inicio
    
    # Limpiar texto extra que aparece después de la descripción principal
    # Buscar patrones comunes de texto extra y códigos CIE-10
    extra_patterns = [
        r'Fissura.*$', r'Cholera.*$', r'[A-Z]\d{2}-[A-Z]\d{2}.*$',  # Códigos de rango como Q90-Q99
        r'Q\d{2}\.\d+.*$', r'[A-Z]\d{2}\.\d+.*$',  # Códigos específicos como Q99.0
        r'Anomaliae.*$', r'Chromosoma.*$', r'Hermaphroditismus.*$'  # Texto en latín
    ]
    
    for pattern in extra_patterns:
        description = re.sub(pattern, '', description)
    
    # Si la descripción es muy larga, tomar solo la primera parte
    if len(description) > 150:
        # Buscar un punto natural para cortar
        sentences = description.split('.')
        if len(sentences) > 1:
            description = sentences[0] + '.'
        else:
            description = description[:150] + '...'
    
    return description.strip()


def is_valid_cie10_code(code):
    """Validar si un código es un código CIE-10 válido"""
    import re
    
    # Patrón para códigos CIE-10: letra + 2-3 dígitos + opcional punto + 1-3 dígitos + opcional sufijos
    pattern = r'^[A-Z]\d{2}(?:\.\d{1,3})?[A-Z]*$'
    return bool(re.match(pattern, code))
