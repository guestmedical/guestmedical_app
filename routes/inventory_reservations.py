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

# Alejandro Duque - 03/12/2026
@inventory_reservations_bp.route('/api/items/<int:item_id>/batches', methods=['GET'])
@login_required
def get_item_batches(item_id):
    """Consultar lotes desde las existencias físicas."""

    from models.inventory import (
        LocationStock,
        Location,
        EmergencyBagItem,
        EmergencyBag
    )
    from routes.inventory import get_batch_metadata

    item = InventoryItem.query.get_or_404(item_id)

    if not item.is_active:
        return jsonify({
            'error': 'El producto se encuentra inactivo'
        }), 400

    today = get_current_local_time().date()

    # 1. Obtener lotes físicos de ubicaciones
    location_stocks = (
        LocationStock.query
        .join(Location)
        .filter(
            LocationStock.inventory_item_id == item_id,
            LocationStock.current_stock > 0,
            Location.is_active.is_(True),
            Location.location_type != 'MALETA_EMERGENCIA'
        )
        .all()
    )

    # 2. Obtener lotes físicos de maletas activas
    bag_stocks = (
        EmergencyBagItem.query
        .join(EmergencyBag)
        .filter(
            EmergencyBagItem.inventory_item_id == item_id,
            EmergencyBagItem.quantity > 0,
            EmergencyBag.is_active.is_(True)
        )
        .all()
    )

    # 3. Identificar combinaciones de lote y fabricante
    unique_batches = set()

    for stock in location_stocks + bag_stocks:

        batch = str(
            stock.batch_number or ''
        ).strip().upper()

        if batch in (
            '', 'SIN_LOTE', 'SIN LOTE', 'NONE', 'NULL'
        ):
            batch = None

        manufacturer = str(
            stock.manufacturer or ''
        ).strip().upper()

        unique_batches.add((batch, manufacturer))

    # 4. Consultar disponibilidad física
    batches = []

    for batch, manufacturer in unique_batches:

        available_quantity = get_batch_available_stock(
            item_id,
            batch,
            manufacturer
        )

        if available_quantity <= 0:
            continue

        metadata = get_batch_metadata(
            item_id,
            batch,
            location_id=None,
            manufacturer=manufacturer
        )

        expiry_date = metadata.get('expiry_date')

        days_to_expiry = (
            (expiry_date - today).days
            if expiry_date else None
        )

        is_expired = (
            days_to_expiry is not None
            and days_to_expiry < 0
        )

        batches.append({
            'batch_number': batch or 'SIN_LOTE',
            'manufacturer': manufacturer,
            'expiry_date': (
                expiry_date.isoformat()
                if expiry_date else None
            ),
            'unit_price': float(
                metadata.get('unit_price') or 0
            ),
            'provider': metadata.get('provider') or '',
            'provider_contact': (
                metadata.get('provider_contact') or ''
            ),
            'available_quantity': available_quantity,
            'days_to_expiry': days_to_expiry,
            'is_expired': is_expired
        })

    # 5. Ordenar por vencimiento
    batches.sort(
        key=lambda batch: (
            batch['is_expired'],
            batch['expiry_date'] is None,
            batch['expiry_date'] or '',
            batch['batch_number'],
            batch['manufacturer']
        )
    )

    return jsonify({
        'item': {
            'id': item.id,
            'name': item.name,
            'unit_measure': item.unit_measure
        },
        'batches': batches
    })

# Alejandro Duque - 03/12/2026
@inventory_reservations_bp.route('/api/reserve', methods=['POST'])
@login_required
def create_reservation():
    """Deshabilitar el mecanismo antiguo de reservas."""

    return jsonify({
        'success': False,
        'error': (
            'Las reservas temporales están deshabilitadas. '
            'Registre el consumo directamente desde la atención médica.'
        )
    }), 409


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

# Alejandro Duque - 03/12/2026
@inventory_reservations_bp.route('/api/reservations/<int:medical_attention_id>/confirm', methods=['POST'])
@login_required
def confirm_reservations(medical_attention_id):
    """Impedir egresos mediante el mecanismo antiguo."""

    return jsonify({
        'success': False,
        'error': (
            'La confirmación de reservas está deshabilitada. '
            'El inventario se descuenta al registrar el consumo.'
        )
    }), 409

# Alejandro Duque - 03/12/2026
def get_item_available_stock(item_id):
    """Obtener existencias físicas generales del producto."""

    item = InventoryItem.query.get(item_id)

    if not item or not item.is_active:
        return 0

    return item.get_current_stock()

# Alejandro Duque - 03/12/2026
def get_batch_available_stock(
    item_id,
    batch_number,
    manufacturer=None
):
    """Consultar existencias físicas por lote y fabricante."""

    from models.inventory import (
        LocationStock,
        Location,
        EmergencyBagItem,
        EmergencyBag
    )
    from sqlalchemy import func

    batch = str(batch_number or '').strip().upper()

    no_batch_values = (
        '', 'SIN_LOTE', 'SIN LOTE', 'NONE', 'NULL'
    )

    if batch in no_batch_values:
        batch = ''

    def batch_filter(column):
        normalized = func.upper(
            func.trim(func.coalesce(column, ''))
        )

        if not batch:
            return normalized.in_(no_batch_values)

        return normalized == batch

    # Existencias físicas en ubicaciones
    location_query = (
        db.session.query(
            func.coalesce(
                func.sum(LocationStock.current_stock), 0
            )
        )
        .join(Location, Location.id == LocationStock.location_id)
        .filter(
            LocationStock.inventory_item_id == item_id,
            LocationStock.current_stock > 0,
            Location.is_active.is_(True),
            Location.location_type != 'MALETA_EMERGENCIA',
            batch_filter(LocationStock.batch_number)
        )
    )

    # Existencias físicas en maletas
    bag_query = (
        db.session.query(
            func.coalesce(
                func.sum(EmergencyBagItem.quantity), 0
            )
        )
        .join(
            EmergencyBag,
            EmergencyBag.id == EmergencyBagItem.emergency_bag_id
        )
        .filter(
            EmergencyBagItem.inventory_item_id == item_id,
            EmergencyBagItem.quantity > 0,
            EmergencyBag.is_active.is_(True),
            batch_filter(EmergencyBagItem.batch_number)
        )
    )

    if manufacturer is not None:
        manufacturer = str(manufacturer).strip().upper()

        location_query = location_query.filter(
            func.upper(
                func.trim(
                    func.coalesce(LocationStock.manufacturer, '')
                )
            ) == manufacturer
        )

        bag_query = bag_query.filter(
            func.upper(
                func.trim(
                    func.coalesce(EmergencyBagItem.manufacturer, '')
                )
            ) == manufacturer
        )

    return int(
        (location_query.scalar() or 0)
        + (bag_query.scalar() or 0)
    )