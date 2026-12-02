"""
Rutas para manejo de reservas temporales de inventario
"""

from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user
from datetime import datetime, timedelta
import pytz
from extensions import db
from models.inventory import InventoryItem, InventoryMovement
from models.inventory_reservation import InventoryReservation
from models.medical_attention import MedicalAttention

inventory_reservations_bp = Blueprint('inventory_reservations', __name__, url_prefix='/inventory/reservations')

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

@inventory_reservations_bp.route('/api/items/search', methods=['GET'])
@login_required
def search_items():
    """Buscar items de inventario disponibles para reserva"""
    search_term = request.args.get('q', '').strip()
    
    if not search_term:
        return jsonify({'items': []})
    
    # Buscar items que tengan stock disponible
    items = InventoryItem.query.filter(
        InventoryItem.is_active == True,
        InventoryItem.name.ilike(f'%{search_term}%')
    ).limit(20).all()
    
    result = []
    for item in items:
        # Verificar si tiene stock disponible
        available_stock = get_item_available_stock(item.id)
        if available_stock > 0:
            result.append({
                'id': item.id,
                'name': item.name,
                'description': item.description,
                'item_code': item.item_code,
                'available_stock': available_stock,
                'unit_measure': item.unit_measure,
                'sale_price': float(item.sale_price) if item.sale_price else 0.0
            })
    
    return jsonify({'items': result})

@inventory_reservations_bp.route('/api/items/<int:item_id>/batches', methods=['GET'])
@login_required
def get_item_batches(item_id):
    """Obtener lotes disponibles para un item específico"""
    item = InventoryItem.query.get_or_404(item_id)
    
    # Obtener lotes con stock disponible
    batches_query = db.session.query(
        InventoryMovement.batch_number,
        InventoryMovement.manufacturer,
        InventoryMovement.expiry_date,
        InventoryMovement.unit_price,
        InventoryMovement.provider,
        InventoryMovement.provider_contact,
        db.func.sum(InventoryMovement.quantity).label('total_quantity')
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'ingreso',
        InventoryMovement.batch_number.isnot(None)
    ).group_by(
        InventoryMovement.batch_number,
        InventoryMovement.manufacturer,
        InventoryMovement.expiry_date,
        InventoryMovement.unit_price,
        InventoryMovement.provider,
        InventoryMovement.provider_contact
    ).all()
    
    batches = []
    for batch in batches_query:
        # Calcular stock disponible del lote específico
        available_quantity = get_batch_available_stock(item_id, batch.batch_number)
        
        if available_quantity > 0:
            # Calcular días hasta vencimiento
            days_to_expiry = None
            is_expired = False
            if batch.expiry_date:
                delta = batch.expiry_date - get_current_local_time().date()
                days_to_expiry = delta.days
                is_expired = days_to_expiry < 0
            
            batches.append({
                'batch_number': batch.batch_number,
                'manufacturer': batch.manufacturer or 'N/A',
                'expiry_date': batch.expiry_date.isoformat() if batch.expiry_date else None,
                'unit_price': float(batch.unit_price) if batch.unit_price else 0.0,
                'provider': batch.provider or 'N/A',
                'provider_contact': batch.provider_contact or 'N/A',
                'available_quantity': available_quantity,
                'days_to_expiry': days_to_expiry,
                'is_expired': is_expired
            })
    
    return jsonify({
        'item': {
            'id': item.id,
            'name': item.name,
            'unit_measure': item.unit_measure
        },
        'batches': batches
    })

@inventory_reservations_bp.route('/api/reserve', methods=['POST'])
@login_required
def create_reservation():
    """Crear una reserva temporal de inventario"""
    data = request.get_json()
    
    medical_attention_id = data.get('medical_attention_id')
    inventory_item_id = data.get('inventory_item_id')
    batch_number = data.get('batch_number')
    quantity = data.get('quantity', 0)
    
    if not all([inventory_item_id, batch_number, quantity]):
        return jsonify({'error': 'Faltan datos requeridos'}), 400
    
    # Verificar disponibilidad
    available_stock = InventoryReservation.get_available_stock(inventory_item_id, batch_number)
    if quantity > available_stock:
        return jsonify({
            'error': f'Stock insuficiente. Disponible: {available_stock}'
        }), 400
    
    # Obtener información del lote
    batch_info = db.session.query(InventoryMovement).filter(
        InventoryMovement.inventory_item_id == inventory_item_id,
        InventoryMovement.batch_number == batch_number,
        InventoryMovement.movement_type == 'ingreso'
    ).first()
    
    if not batch_info:
        return jsonify({'error': 'Lote no encontrado'}), 404
    
    # Crear reserva
    reservation = InventoryReservation(
        medical_attention_id=medical_attention_id,
        medical_item_id=inventory_item_id,
        batch_number=batch_number,
        quantity_reserved=quantity,
        unit_price=batch_info.unit_price,
        manufacturer=batch_info.manufacturer,
        expiry_date=batch_info.expiry_date,
        provider=batch_info.provider,
        provider_contact=batch_info.provider_contact,
        created_by=current_user.id
    )
    
    db.session.add(reservation)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'reservation_id': reservation.id,
        'message': 'Reserva creada exitosamente'
    })

@inventory_reservations_bp.route('/api/reservations/<int:medical_attention_id>', methods=['GET'])
@login_required
def get_medical_attention_reservations(medical_attention_id):
    """Obtener reservas de una atención médica específica"""
    reservations = InventoryReservation.query.filter(
        InventoryReservation.medical_attention_id == medical_attention_id,
        InventoryReservation.status == 'reserved'
    ).all()
    
    result = []
    for reservation in reservations:
        result.append({
            'id': reservation.id,
            'item_name': reservation.medical_item.name,
            'batch_number': reservation.batch_number,
            'quantity': reservation.quantity_reserved,
            'unit_price': float(reservation.unit_price) if reservation.unit_price else 0.0,
            'manufacturer': reservation.manufacturer,
            'expiry_date': reservation.expiry_date.isoformat() if reservation.expiry_date else None,
            'provider': reservation.provider,
            'reservation_date': reservation.reservation_date.isoformat(),
            'expires_at': reservation.expires_at.isoformat()
        })
    
    return jsonify({'reservations': result})

@inventory_reservations_bp.route('/api/reservations/<int:reservation_id>/cancel', methods=['POST'])
@login_required
def cancel_reservation(reservation_id):
    """Cancelar una reserva"""
    reservation = InventoryReservation.query.get_or_404(reservation_id)
    
    if reservation.cancel():
        db.session.commit()
        return jsonify({'success': True, 'message': 'Reserva cancelada exitosamente'})
    else:
        return jsonify({'error': 'No se puede cancelar esta reserva'}), 400

@inventory_reservations_bp.route('/api/reservations/<int:medical_attention_id>/confirm', methods=['POST'])
@login_required
def confirm_reservations(medical_attention_id):
    """Confirmar todas las reservas de una atención médica (convertir a egresos reales)"""
    from utils.movement_code import get_next_movement_codes
    reservations = InventoryReservation.query.filter(
        InventoryReservation.medical_attention_id == medical_attention_id,
        InventoryReservation.status == 'reserved'
    ).all()
    
    if not reservations:
        return jsonify({'error': 'No hay reservas para confirmar'}), 400
    
    codes = get_next_movement_codes(len(reservations))
    if not codes:
        return jsonify({'error': 'No se pudo reservar código de movimiento. Intente de nuevo.'}), 503
    
    confirmed_count = 0
    for i, reservation in enumerate(reservations):
        if reservation.confirm():
            # Crear movimiento de egreso real
            movement = InventoryMovement(
                movement_code=codes[i],
                inventory_item_id=reservation.medical_item_id,
                medical_attention_id=reservation.medical_attention_id,
                movement_type='egreso',
                quantity=reservation.quantity_reserved,
                unit_price=reservation.unit_price,
                batch_number=reservation.batch_number,
                manufacturer=reservation.manufacturer,
                expiry_date=reservation.expiry_date,
                provider=reservation.provider,
                provider_contact=reservation.provider_contact,
                notes=f"[ATENCIÓN MÉDICA] Egreso confirmado desde reserva #{reservation.id}",
                movement_date=get_current_local_time().replace(tzinfo=None),
                created_by=current_user.id
            )
            db.session.add(movement)
            confirmed_count += 1
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'confirmed_count': confirmed_count,
        'message': f'{confirmed_count} reservas confirmadas y convertidas a egresos'
    })

def get_item_available_stock(item_id):
    """Función auxiliar para calcular stock disponible de un item"""
    # Stock total de todos los lotes
    total_stock = db.session.query(db.func.sum(InventoryMovement.quantity)).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'ingreso'
    ).scalar() or 0
    
    # Egresos confirmados
    confirmed_egress = db.session.query(db.func.sum(InventoryMovement.quantity)).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'egreso'
    ).scalar() or 0
    
    # Reservas activas
    active_reservations = db.session.query(db.func.sum(InventoryReservation.quantity_reserved)).filter(
        InventoryReservation.medical_item_id == item_id,
        InventoryReservation.status == 'reserved',
        InventoryReservation.expires_at > get_current_local_time()
    ).scalar() or 0
    
    return total_stock - confirmed_egress - active_reservations

def get_batch_available_stock(item_id, batch_number):
    """Calcular stock disponible de un lote específico"""
    # Stock total del lote específico
    total_stock = db.session.query(db.func.sum(InventoryMovement.quantity)).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'ingreso',
        InventoryMovement.batch_number == batch_number
    ).scalar() or 0
    
    # Egresos confirmados del lote específico
    confirmed_egress = db.session.query(db.func.sum(InventoryMovement.quantity)).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'egreso',
        InventoryMovement.batch_number == batch_number
    ).scalar() or 0
    
    # Reservas activas del lote específico
    active_reservations = db.session.query(db.func.sum(InventoryReservation.quantity_reserved)).filter(
        InventoryReservation.medical_item_id == item_id,
        InventoryReservation.batch_number == batch_number,
        InventoryReservation.status == 'reserved',
        InventoryReservation.expires_at > get_current_local_time()
    ).scalar() or 0
    
    return total_stock - confirmed_egress - active_reservations
