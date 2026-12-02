"""
Rutas para gestión de movimientos de inventario
Maneja ingresos, salidas, transferencias y ajustes de inventario
"""

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, make_response, current_app
from flask_login import login_required, current_user
from sqlalchemy import and_, or_, desc, func, text
from sqlalchemy.orm import joinedload, defer
from sqlalchemy.exc import OperationalError, IntegrityError
from datetime import datetime, date, timedelta
from collections import defaultdict
from decimal import Decimal
import json
import time
import pytz

from extensions import db
from models.inventory import InventoryItem, InventoryMovement, MedicalItem, EmergencyBag, EmergencyBagItem, get_current_local_time as get_local_time_naive, _normalize_batch_upper, _normalize_manufacturer_upper
from utils.movement_code import get_next_movement_codes
from models.catalog_admin import CatalogAdmin
from models.location import Location, LocationStock
from models.medical_attention import MedicalAttention
from models.hospitalization import Hospitalization
from utils.realtime_updates import json_response_no_cache, html_response_no_cache

def get_current_local_time():
    """Obtener la hora actual en zona horaria de Ecuador (timezone-aware, para comparaciones)."""
    ecuador_tz = pytz.timezone('America/Guayaquil')
    return datetime.now(ecuador_tz)


def _movement_date_from_data(data):
    """Fecha/hora para movement_date: día del formulario (o hoy) + hora actual Ecuador, naive para BD."""
    now_naive = get_local_time_naive()
    date_str = data.get('movement_date') or now_naive.strftime('%Y-%m-%d')
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d')
        return now_naive.replace(year=d.year, month=d.month, day=d.day)
    except (ValueError, TypeError):
        return now_naive


def _egreso_movement_date(data):
    """Alias para egresos por lote."""
    return _movement_date_from_data(data)


# Bodega principal: siempre id 1 para ingresos
BODEGA_LOCATION_ID = 1

# Cache: si las columnas de bitácora (stock_before, stock_before_bodega) existen en la BD
_bodega_bitacora_columns_exist = None


def _check_bodega_bitacora_columns():
    """Comprueba una sola vez si las columnas de bitácora existen (para no fallar INSERT si no se ha migrado)."""
    global _bodega_bitacora_columns_exist
    if _bodega_bitacora_columns_exist is not None:
        return _bodega_bitacora_columns_exist
    try:
        db.session.execute(text("SELECT stock_before_bodega FROM inventory_movements LIMIT 1"))
        _bodega_bitacora_columns_exist = True
    except OperationalError:
        _bodega_bitacora_columns_exist = False
    return _bodega_bitacora_columns_exist


def _add_ingreso_to_bodega(movement):
    """
    Ingreso simple: siempre suma a bodega (location_id=1).
    - Busca en location_stock por producto + lote + fabricante en bodega.
    - Si existe el mismo lote y fabricante → suma la cantidad.
    - Si no existe → crea nuevo registro con manufacturer.
    El stock total del ítem ya se actualiza en create_movement con update_item_stock().
    """
    if movement.movement_type not in ('ingreso', 'entrada'):
        return

    batch_normalized = _normalize_batch_upper(movement.batch_number)
    manufacturer_normalized = _normalize_manufacturer_upper(movement.manufacturer)

    filters = [
        LocationStock.location_id == BODEGA_LOCATION_ID,
        LocationStock.inventory_item_id == movement.inventory_item_id,
    ]
    if batch_normalized is not None:
        filters.append(LocationStock.batch_number == batch_normalized)
    else:
        filters.append(or_(LocationStock.batch_number.is_(None), LocationStock.batch_number == ''))
    if manufacturer_normalized is not None:
        filters.append(func.upper(LocationStock.manufacturer) == manufacturer_normalized)
    else:
        filters.append(or_(LocationStock.manufacturer.is_(None), LocationStock.manufacturer == '', func.trim(LocationStock.manufacturer) == ''))
    existing = LocationStock.query.filter(*filters).first()

    if _check_bodega_bitacora_columns():
        movement.stock_before_bodega = existing.current_stock if existing else 0

    if existing:
        existing.current_stock += movement.quantity
        existing.updated_at = datetime.now()
    else:
        db.session.add(LocationStock(
            location_id=BODEGA_LOCATION_ID,
            inventory_item_id=movement.inventory_item_id,
            current_stock=movement.quantity,
            minimum_stock=0,
            maximum_stock=1000,
            batch_number=batch_normalized,
            manufacturer=manufacturer_normalized or movement.manufacturer,
            expiry_date=movement.expiry_date,
            created_at=datetime.now(),
            updated_at=datetime.now()
        ))


def _apply_egreso_from_bodega(movement):
    """
    Egreso simple: siempre descuenta de bodega (location_id=1).
    Valida por lote (sin fabricante); si hay stock suficiente, resta de location_stock.
    Retorna: (True, None) si ok, (False, mensaje_error) si falla validación.
    """
    if movement.movement_type not in ('egreso', 'consumo', 'vencimiento', 'perdida'):
        return (True, None)

    batch_normalized = _normalize_batch_upper(movement.batch_number)
    filters = [
        LocationStock.location_id == BODEGA_LOCATION_ID,
        LocationStock.inventory_item_id == movement.inventory_item_id,
    ]
    if batch_normalized is not None:
        filters.append(LocationStock.batch_number == batch_normalized)
    else:
        filters.append(or_(LocationStock.batch_number.is_(None), LocationStock.batch_number == ''))
    lot_rows = LocationStock.query.filter(*filters).order_by(LocationStock.current_stock.desc()).all()

    if not lot_rows:
        lote_txt = (batch_normalized or 'sin lote')
        return (False, f'No hay stock en bodega para este producto con lote "{lote_txt}".')
    total_available = sum(row.current_stock for row in lot_rows)
    if total_available < movement.quantity:
        return (False, f'Cantidad insuficiente en bodega para el lote "{batch_normalized or "sin lote"}". Disponible: {total_available}, solicitado: {movement.quantity}.')

    if _check_bodega_bitacora_columns():
        movement.stock_before_bodega = total_available

    # Descontar de forma acumulada si el lote está repartido en varias filas.
    remaining = movement.quantity
    for row in lot_rows:
        if remaining <= 0:
            break
        take = min(row.current_stock, remaining)
        row.current_stock -= take
        row.updated_at = datetime.now()
        remaining -= take

    return (True, None)


# Ventana en segundos para considerar un movimiento "duplicado" (doble clic / reconexión)
DUPLICATE_MOVEMENT_WINDOW_SECONDS = 60


def _get_next_movement_codes_with_lock(count):
    """Wrapper que usa la generación atómica compartida (ingresos y egresos)."""
    return get_next_movement_codes(count)


def _recent_duplicate_movement(created_by_user_id, inventory_item_id, movement_type, quantity,
                                batch_number_input, from_location_id, to_location_id,
                                from_emergency_bag_id, to_emergency_bag_id, manufacturer_input=None):
    """
    Verifica si ya existe un movimiento idéntico creado por el mismo usuario en los últimos
    DUPLICATE_MOVEMENT_WINDOW_SECONDS segundos (evita duplicados por doble clic o reconexión).
    Considera lote y fabricante para identificar duplicados.
    """
    mov_type = (movement_type or '').strip().lower()
    if mov_type not in ('ingreso', 'entrada', 'egreso', 'consumo', 'vencimiento', 'perdida'):
        return False
    ecuador_tz = pytz.timezone('America/Guayaquil')
    now_dt = datetime.now(ecuador_tz).replace(tzinfo=None)
    threshold = now_dt - timedelta(seconds=DUPLICATE_MOVEMENT_WINDOW_SECONDS)
    q = InventoryMovement.query.filter(
        InventoryMovement.created_by == created_by_user_id,
        InventoryMovement.inventory_item_id == inventory_item_id,
        func.lower(InventoryMovement.movement_type) == mov_type,
        InventoryMovement.quantity == quantity,
        InventoryMovement.created_at >= threshold
    )
    # Mismo origen/destino
    if from_location_id is not None:
        q = q.filter(InventoryMovement.from_location_id == from_location_id)
    else:
        q = q.filter(InventoryMovement.from_location_id.is_(None))
    if to_location_id is not None:
        q = q.filter(InventoryMovement.to_location_id == to_location_id)
    else:
        q = q.filter(InventoryMovement.to_location_id.is_(None))
    if from_emergency_bag_id is not None:
        q = q.filter(InventoryMovement.from_emergency_bag_id == from_emergency_bag_id)
    else:
        q = q.filter(InventoryMovement.from_emergency_bag_id.is_(None))
    if to_emergency_bag_id is not None:
        q = q.filter(InventoryMovement.to_emergency_bag_id == to_emergency_bag_id)
    else:
        q = q.filter(InventoryMovement.to_emergency_bag_id.is_(None))
    # Mismo lote (normalizado)
    batch_norm = _normalize_batch_upper(batch_number_input)
    if batch_norm:
        q = q.filter(func.upper(InventoryMovement.batch_number) == batch_norm)
    else:
        q = q.filter(
            or_(
                InventoryMovement.batch_number.is_(None),
                InventoryMovement.batch_number == '',
                func.upper(InventoryMovement.batch_number).in_(['SIN_LOTE', 'SIN LOTE'])
            )
        )
    # Mismo fabricante (normalizado) si se indica
    if manufacturer_input is not None and str(manufacturer_input).strip():
        mfr_norm = _normalize_manufacturer_upper(manufacturer_input)
        if mfr_norm:
            q = q.filter(func.upper(InventoryMovement.manufacturer) == mfr_norm)
    return q.first() is not None


inventory_movements_bp = Blueprint('inventory_movements', __name__, url_prefix='/inventory/movements')


def _test_duplicate_allowed():
    """Solo permitir rutas de prueba de duplicados en modo debug/desarrollo."""
    if current_app.config.get('TEST_DUPLICATE_INGRESO'):
        return True
    return current_app.debug


@inventory_movements_bp.route('/test-duplicate')
@login_required
def test_duplicate_page():
    """Página para simular doble ingreso y ver el bloqueo de códigos (solo en debug)."""
    if not _test_duplicate_allowed():
        flash('Esta página solo está disponible en modo desarrollo.', 'warning')
        return redirect(url_for('inventory_movements.index'))
    return render_template('inventory/movements/test_duplicate.html')


@inventory_movements_bp.route('/test-duplicate/simulate', methods=['POST'])
@login_required
def test_duplicate_simulate():
    """
    Simula una petición que mantiene el lock unos segundos, para que puedas lanzar
    dos peticiones a la vez y ver cómo la segunda espera. Solo en debug.
    """
    if not _test_duplicate_allowed():
        return jsonify({'success': False, 'message': 'No disponible'}), 404
    delay = min(10, max(0, request.args.get('delay', 2, type=int)))
    from extensions import db
    lock_name = 'inv_movement_code_seq'
    t0 = time.time()
    r = db.session.execute(text("SELECT GET_LOCK(:name, 20)"), {'name': lock_name}).scalar()
    if r != 1:
        return jsonify({
            'success': False,
            'message': 'No se pudo obtener el lock en 20 s (otra petición lo tiene).',
            'waited_seconds': round(time.time() - t0, 2)
        }), 503
    try:
        time.sleep(delay)
        row = db.session.execute(
            text("""
                SELECT COALESCE(MAX(CAST(SUBSTRING(movement_code, 4) AS UNSIGNED)), 0) AS m
                FROM inventory_movements
                WHERE movement_code LIKE 'MOV%' AND movement_code REGEXP '^MOV[0-9]+$'
            """)
        ).fetchone()
        next_num = int(row[0] or 0) + 1
        code = f"MOV{next_num:05d}"
        return jsonify({
            'success': True,
            'code': code,
            'delay_seconds': delay,
            'total_seconds': round(time.time() - t0, 2),
            'message': 'Código reservado (simulación; no se creó ningún movimiento).'
        })
    finally:
        db.session.execute(text("SELECT RELEASE_LOCK(:name)"), {'name': lock_name})


@inventory_movements_bp.route('/')
@login_required
def index():
    """Lista de movimientos de inventario con filtros"""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 10, type=int)
    
    # Validar per_page para evitar valores muy altos
    if per_page > 100:
        per_page = 100
    elif per_page < 5:
        per_page = 5
    
    # Filtros
    movement_type = request.args.get('type', '')
    item_search = request.args.get('item', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    provider = request.args.get('provider', '')
    origin_type = request.args.get('origin_type', '')
    origin_id = request.args.get('origin_id', '', type=str)
    destination_type = request.args.get('destination_type', '')
    destination_id = request.args.get('destination_id', '', type=str)
    if origin_id and origin_id.isdigit():
        origin_id = int(origin_id)
    else:
        origin_id = None
    if destination_id and destination_id.isdigit():
        destination_id = int(destination_id)
    else:
        destination_id = None

    # Construir consulta (defer columnas de bitácora por si no existen en BD; joinedload para relaciones)
    query = db.session.query(InventoryMovement).options(
        defer(InventoryMovement.stock_before),
        defer(InventoryMovement.stock_before_bodega),
        joinedload(InventoryMovement.creator),
        joinedload(InventoryMovement.from_location),
        joinedload(InventoryMovement.to_location),
        joinedload(InventoryMovement.from_emergency_bag),
        joinedload(InventoryMovement.to_emergency_bag),
        joinedload(InventoryMovement.inventory_item),
        joinedload(InventoryMovement.medical_attention),
        joinedload(InventoryMovement.hospitalization)
    ).join(
        InventoryItem, InventoryMovement.inventory_item_id == InventoryItem.id
    )
    
    # Aplicar filtros
    if movement_type:
        query = query.filter(InventoryMovement.movement_type == movement_type)
    
    if item_search:
        query = query.filter(
            or_(
                InventoryItem.name.ilike(f'%{item_search}%'),
                InventoryItem.item_code.ilike(f'%{item_search}%')
            )
        )
    
    if date_from:
        try:
            date_from = datetime.strptime(date_from, '%Y-%m-%d').date()
            query = query.filter(InventoryMovement.movement_date >= date_from)
        except ValueError:
            pass
    
    if date_to:
        try:
            date_to = datetime.strptime(date_to, '%Y-%m-%d').date()
            query = query.filter(InventoryMovement.movement_date <= date_to)
        except ValueError:
            pass
    
    if provider:
        query = query.filter(InventoryMovement.provider.ilike(f'%{provider}%'))

    # Filtro por Origen (tipo + detalle)
    if origin_type == 'bodega':
        bodega_ids = [loc.id for loc in Location.query.filter_by(location_type='BODEGA', is_active=True).all()]
        if bodega_ids:
            query = query.filter(InventoryMovement.from_location_id.in_(bodega_ids))
        if origin_id:
            query = query.filter(InventoryMovement.from_location_id == origin_id)
    elif origin_type == 'maleta':
        # Origen maleta: from_emergency_bag_id (nuevo) o from_location_id tipo maleta (histórico)
        maleta_loc_ids = [loc.id for loc in Location.query.filter(
            Location.location_type.in_(['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION'])
        ).all()]
        bag_ids = [b.id for b in EmergencyBag.query.all()]
        conds = []
        if maleta_loc_ids:
            conds.append(InventoryMovement.from_location_id.in_(maleta_loc_ids))
        if bag_ids:
            conds.append(InventoryMovement.from_emergency_bag_id.in_(bag_ids))
        if conds:
            query = query.filter(or_(*conds))
        if origin_id:
            query = query.filter(
                or_(
                    InventoryMovement.from_location_id == origin_id,
                    InventoryMovement.from_emergency_bag_id == origin_id
                )
            )
    elif origin_type == 'atencion':
        query = query.filter(InventoryMovement.medical_attention_id.isnot(None))
        if origin_id:
            query = query.filter(InventoryMovement.medical_attention_id == origin_id)
    elif origin_type == 'hospitalizacion':
        query = query.filter(InventoryMovement.hospitalization_id.isnot(None))
        if origin_id:
            query = query.filter(InventoryMovement.hospitalization_id == origin_id)
    elif origin_type == 'ninguno':
        query = query.filter(
            InventoryMovement.from_location_id.is_(None),
            InventoryMovement.from_emergency_bag_id.is_(None),
            InventoryMovement.medical_attention_id.is_(None),
            InventoryMovement.hospitalization_id.is_(None)
        )

    # Filtro por Destino (tipo + detalle)
    if destination_type == 'bodega':
        bodega_ids_d = [loc.id for loc in Location.query.filter_by(location_type='BODEGA', is_active=True).all()]
        if bodega_ids_d:
            query = query.filter(
                or_(
                    InventoryMovement.to_location_id.in_(bodega_ids_d),
                    and_(InventoryMovement.movement_type == 'ingreso', InventoryMovement.to_location_id.is_(None))
                )
            )
        if destination_id:
            query = query.filter(
                or_(
                    InventoryMovement.to_location_id == destination_id,
                    and_(InventoryMovement.movement_type == 'ingreso', InventoryMovement.to_location_id.is_(None))
                )
            )
    elif destination_type == 'maleta':
        # Destino maleta: to_emergency_bag_id (nuevo) o to_location_id tipo maleta (histórico)
        maleta_loc_ids_d = [loc.id for loc in Location.query.filter(
            Location.location_type.in_(['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION'])
        ).all()]
        bag_ids_d = [b.id for b in EmergencyBag.query.all()]
        conds_d = []
        if maleta_loc_ids_d:
            conds_d.append(InventoryMovement.to_location_id.in_(maleta_loc_ids_d))
        if bag_ids_d:
            conds_d.append(InventoryMovement.to_emergency_bag_id.in_(bag_ids_d))
        if conds_d:
            query = query.filter(or_(*conds_d))
        if destination_id:
            query = query.filter(
                or_(
                    InventoryMovement.to_location_id == destination_id,
                    InventoryMovement.to_emergency_bag_id == destination_id
                )
            )
    elif destination_type == 'atencion':
        query = query.filter(InventoryMovement.medical_attention_id.isnot(None))
        if destination_id:
            query = query.filter(InventoryMovement.medical_attention_id == destination_id)
    elif destination_type == 'hospitalizacion':
        query = query.filter(InventoryMovement.hospitalization_id.isnot(None))
        if destination_id:
            query = query.filter(InventoryMovement.hospitalization_id == destination_id)
    elif destination_type == 'egreso':
        query = query.filter(
            InventoryMovement.movement_type == 'egreso',
            InventoryMovement.medical_attention_id.is_(None),
            InventoryMovement.hospitalization_id.is_(None)
        )

    # Contar total sin incluir columnas deferred (evita error si stock_before_bodega no existe en BD)
    total_movements = query.with_entities(db.func.count(InventoryMovement.id)).scalar() or 0
    total_pages = (total_movements + per_page - 1) // per_page

    # Aplicar paginado (query ya tiene defer de columnas bitácora)
    offset = (page - 1) * per_page
    movements_data = query.order_by(desc(InventoryMovement.movement_date)).offset(offset).limit(per_page).all()
    
    # Crear objeto de paginación
    class Pagination:
        def __init__(self, items, page, per_page, total):
            self.items = items
            self.page = page
            self.per_page = per_page
            self.total = total
            self.pages = (total + per_page - 1) // per_page
            self.has_prev = page > 1
            self.has_next = page < self.pages
            self.prev_num = page - 1 if self.has_prev else None
            self.next_num = page + 1 if self.has_next else None
            
        def iter_pages(self, left_edge=2, right_edge=2, left_current=2, right_current=3):
            last = self.pages
            for num in range(1, last + 1):
                if num <= left_edge or \
                   (num > self.page - left_current - 1 and num < self.page + right_current) or \
                   num > last - right_edge:
                    yield num
    
    movements = Pagination(movements_data, page, per_page, total_movements)
    
    # Obtener items para filtro
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    
    # Obtener tipos de movimiento
    movement_types = [
        {'value': 'ingreso', 'label': 'Ingreso'},
        {'value': 'egreso', 'label': 'Egreso'},
        {'value': 'transferencia', 'label': 'Transferencia'},
        {'value': 'ajuste', 'label': 'Ajuste'}
    ]

    # Listas para filtros Origen/Destino (cascada)
    filter_bodegas = Location.query.filter_by(location_type='BODEGA', is_active=True).order_by(Location.name).all()
    # Maletas y cajas de hospitalización: todas (activas e inactivas) para poder filtrar movimientos históricos
    filter_maletas = Location.query.filter(
        Location.location_type.in_(['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION'])
    ).order_by(Location.name).all()
    filter_atenciones = MedicalAttention.query.order_by(MedicalAttention.id.desc()).limit(500).all()
    filter_hospitalizaciones = Hospitalization.query.order_by(Hospitalization.id.desc()).limit(500).all()
    filter_bodegas_json = json.dumps([{'id': l.id, 'name': l.name} for l in filter_bodegas])
    filter_maletas_json = json.dumps([{'id': l.id, 'name': l.name} for l in filter_maletas])
    filter_atenciones_json = json.dumps([{'id': a.id, 'code': a.attention_code} for a in filter_atenciones])
    filter_hospitalizaciones_json = json.dumps([{'id': h.id, 'code': h.hospitalization_code} for h in filter_hospitalizaciones])

    return render_template('inventory/movements/index.html',
                         movements=movements,
                         items=items,
                         movement_types=movement_types,
                         filter_bodegas=filter_bodegas,
                         filter_maletas=filter_maletas,
                         filter_atenciones=filter_atenciones,
                         filter_hospitalizaciones=filter_hospitalizaciones,
                         filter_bodegas_json=filter_bodegas_json,
                         filter_maletas_json=filter_maletas_json,
                         filter_atenciones_json=filter_atenciones_json,
                         filter_hospitalizaciones_json=filter_hospitalizaciones_json,
                         current_filters={
                             'type': movement_type,
                             'item': item_search,
                             'date_from': date_from,
                             'date_to': date_to,
                             'provider': provider,
                             'per_page': per_page,
                             'origin_type': origin_type,
                             'origin_id': origin_id,
                             'destination_type': destination_type,
                             'destination_id': destination_id
                         },
                         pagination={
                             'page': page,
                             'total_pages': total_pages,
                             'total_movements': total_movements,
                             'per_page': per_page
                         })

@inventory_movements_bp.route('/new')
@login_required
def new_movement():
    """Formulario para crear nuevo movimiento"""
    movement_type = request.args.get('type', 'ingreso')
    
    # Obtener items activos
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    
    # Obtener tipos de movimiento
    movement_types = [
        {'value': 'ingreso', 'label': 'Ingreso', 'description': 'Entrada de productos por compra'},
        {'value': 'egreso', 'label': 'Egreso', 'description': 'Salida de productos por uso'},
        {'value': 'transferencia', 'label': 'Transferencia', 'description': 'Movimiento entre ubicaciones'},
        {'value': 'ajuste', 'label': 'Ajuste', 'description': 'Corrección de inventario'}
    ]
    
    return render_template('inventory/movements/new.html',
                         movement_type=movement_type,
                         items=items,
                         movement_types=movement_types,
                         current_date=get_current_local_time().strftime('%Y-%m-%d'))

@inventory_movements_bp.route('/create', methods=['POST'])
@login_required
def create_movement():
    """Crear nuevo movimiento de inventario"""
    try:
        data = request.get_json()
        
        # Validar datos requeridos
        if not data.get('movement_type'):
            return jsonify({'success': False, 'message': 'Tipo de movimiento es requerido'}), 400
        
        if not data.get('items') or len(data['items']) == 0:
            return jsonify({'success': False, 'message': 'Debe seleccionar al menos un item'}), 400
        
        # Códigos únicos por movimiento (generados con bloqueo para evitar duplicados entre peticiones)
        num_items = len(data['items'])
        movement_codes_list = _get_next_movement_codes_with_lock(num_items)
        if not movement_codes_list:
            return jsonify({
                'success': False,
                'message': 'No se pudo reservar código de movimiento. Intente de nuevo en unos segundos.'
            }), 503
        
        # Crear movimientos para cada item
        created_movements = []
        is_adjustment = data.get('is_adjustment', False)
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        
        for idx, item_data in enumerate(data['items']):
            # Validar datos del item
            if not item_data.get('item_id') or not item_data.get('quantity'):
                continue
            
            # Preparar notas según el tipo
            notes = data.get('notes', '')
            if is_adjustment:
                notes = f"[AJUSTE] {notes}" if notes else "[AJUSTE] Reingreso por ajuste de inventario"
            
            # Ubicaciones: bodega = from/to_location_id; maletas = from/to_emergency_bag_id
            from_loc = data.get('from_location_id')
            to_loc = data.get('to_location_id')
            from_bag = data.get('from_emergency_bag_id')
            to_bag = data.get('to_emergency_bag_id')
            if data['movement_type'].lower() in ('ingreso', 'entrada'):
                to_loc = to_loc or warehouse.id if warehouse else BODEGA_LOCATION_ID
                from_loc = None
                from_bag = None
                to_bag = None
            elif data['movement_type'].lower() in ('egreso', 'consumo', 'vencimiento', 'perdida'):
                from_loc = from_loc or (warehouse.id if warehouse else BODEGA_LOCATION_ID)
                to_loc = None
                from_bag = None
                to_bag = None
            # Evitar duplicados por doble envío / conectividad: mismo ingreso o egreso en los últimos segundos
            if data['movement_type'].lower() in ('ingreso', 'entrada', 'egreso', 'consumo', 'vencimiento', 'perdida'):
                if _recent_duplicate_movement(
                    current_user.id,
                    int(item_data['item_id']),
                    data['movement_type'],
                    int(item_data['quantity']),
                    item_data.get('batch_number', ''),
                    from_loc,
                    to_loc,
                    from_bag,
                    to_bag,
                    item_data.get('manufacturer')
                ):
                    return jsonify({
                        'success': False,
                        'message': (
                            'Se detectó un posible duplicado: ya existe un movimiento idéntico '
                            f'(mismo ítem, cantidad y lote) creado hace menos de {DUPLICATE_MOVEMENT_WINDOW_SECONDS} segundos. '
                            'No se creó otro movimiento. Si no fue intencional, puede deberse a doble clic o reconexión.'
                        )
                    }), 409
            # Bitácora: stock del ítem antes de este movimiento (solo ingreso/egreso)
            stock_before_val = None
            if data['movement_type'].lower() in ('ingreso', 'entrada', 'egreso', 'consumo', 'vencimiento', 'perdida'):
                item_for_stock = InventoryItem.query.get(int(item_data['item_id']))
                if item_for_stock is not None:
                    stock_before_val = item_for_stock.get_current_stock()
            movement = InventoryMovement(
                movement_code=movement_codes_list[idx],
                inventory_item_id=int(item_data['item_id']),
                movement_type=data['movement_type'],
                quantity=int(item_data['quantity']),
                unit_price=Decimal(str(item_data.get('unit_price', 0))) if item_data.get('unit_price') else None,
                batch_number=item_data.get('batch_number', ''),
                manufacturer=item_data.get('manufacturer', ''),
                expiry_date=datetime.strptime(item_data['expiry_date'], '%Y-%m-%d').date() if item_data.get('expiry_date') else None,
                provider=data.get('provider', ''),
                provider_contact=data.get('provider_contact', ''),
                notes=notes,
                invoice_number=data.get('invoice_number', ''),
                movement_date=_movement_date_from_data(data),
                is_adjustment=is_adjustment,
                created_by=current_user.id,
                from_location_id=from_loc,
                to_location_id=to_loc,
                from_emergency_bag_id=from_bag,
                to_emergency_bag_id=to_bag,
                stock_before=stock_before_val
            )
            
            db.session.add(movement)
            created_movements.append(movement)
        
        # Egresos: validar y descontar de bodega (cantidad y lote)
        for movement in created_movements:
            if movement.movement_type in ('egreso', 'consumo', 'vencimiento', 'perdida'):
                ok, err = _apply_egreso_from_bodega(movement)
                if not ok:
                    db.session.rollback()
                    return jsonify({'success': False, 'message': err}), 400
        
        # Alejandro Duque - 01/12/2026

        # Actualizar existencias en bodega
        for movement in created_movements:
            _add_ingreso_to_bodega(movement)

        # Actualizar stock general por producto
        item_ids = {
            movement.inventory_item_id
            for movement in created_movements
        }

        for item_id in sorted(item_ids):
            InventoryMovement.update_item_stock(item_id)
        
        # Confirmar transacción (movimientos + stock total + location_stocks)
        try:
            db.session.commit()
        except IntegrityError as e:
            db.session.rollback()
            err = str(e).lower()
            if 'movement_code' in err or 'duplicate' in err or 'unique' in err:
                # Reintento: dos usuarios/requests pueden haber recibido el mismo código; reasignar y volver a intentar una vez
                new_codes = _get_next_movement_codes_with_lock(len(created_movements))
                if not new_codes:
                    return jsonify({
                        'success': False,
                        'message': 'No se pudo reservar nuevo código. Intente de nuevo en unos segundos.'
                    }), 503
                for i, m in enumerate(created_movements):
                    m.movement_code = new_codes[i]
                db.session.add_all(created_movements)
                for movement in created_movements:
                    if movement.movement_type in ('egreso', 'consumo', 'vencimiento', 'perdida'):
                        ok, err_msg = _apply_egreso_from_bodega(movement)
                        if not ok:
                            db.session.rollback()
                            return jsonify({'success': False, 'message': err_msg}), 400
                # Alejandro Duque - 01/12/2026
                # Actualizar existencias en bodega
                for movement in created_movements:
                    _add_ingreso_to_bodega(movement)

                # Actualizar stock general por producto
                item_ids = {
                    movement.inventory_item_id
                    for movement in created_movements
                }

                for item_id in sorted(item_ids):
                    InventoryMovement.update_item_stock(item_id)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    return jsonify({
                        'success': False,
                        'message': 'Se detectó un código de movimiento duplicado. Intente crear el ingreso de nuevo.'
                    }), 409
            else:
                raise
        
        # Preparar respuesta
        movement_codes = [m.movement_code for m in created_movements]
        movement_type_text = "Ajuste de inventario" if is_adjustment else (
            "Egreso" if data['movement_type'].lower() in ('egreso', 'consumo', 'vencimiento', 'perdida') else "Ingreso"
        )
        
        return jsonify({
            'success': True,
            'message': f'{movement_type_text} creado exitosamente. Códigos: {", ".join(movement_codes)}',
            'movement_codes': movement_codes
        })
        
    except OperationalError as e:
        db.session.rollback()
        err = str(e)
        if 'stock_before_bodega' in err or 'stock_before' in err:
            return jsonify({
                'success': False,
                'message': (
                    'Falta agregar columnas de bitácora en la base de datos. '
                    'Ejecuta en MySQL: '
                    'ALTER TABLE inventory_movements ADD COLUMN stock_before INT NULL; '
                    'ALTER TABLE inventory_movements ADD COLUMN stock_before_bodega INT NULL;'
                )
            }), 500
        return jsonify({'success': False, 'message': f'Error al crear movimiento: {err}'}), 500
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al crear movimiento: {str(e)}'}), 500

@inventory_movements_bp.route('/<int:id>')
@login_required
def show_movement(id):
    """Ver detalles de un movimiento"""
    from sqlalchemy.orm import joinedload
    movement = InventoryMovement.query.options(
        joinedload(InventoryMovement.creator)
    ).get_or_404(id)
    item = InventoryItem.query.get(movement.inventory_item_id)
    
    return render_template('inventory/movements/show.html',
                         movement=movement,
                         item=item)

@inventory_movements_bp.route('/<int:id>/edit')
@login_required
def edit_movement(id):
    """Formulario para editar movimiento"""
    movement = InventoryMovement.query.get_or_404(id)
    item = InventoryItem.query.get(movement.inventory_item_id)
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    
    # Crear una lista con el item actual para mantener consistencia con el template
    movement_items = [movement] if movement else []
    
    return render_template('inventory/movements/edit.html',
                         movement=movement,
                         item=item,
                         items=items,
                         movement_items=movement_items,
                         current_date=get_current_local_time().strftime('%Y-%m-%d'))

@inventory_movements_bp.route('/<int:id>/update', methods=['POST'])
@login_required
def update_movement(id):
    """Actualizar movimiento"""
    try:
        movement = InventoryMovement.query.get_or_404(id)
        
        # Obtener datos del formulario
        movement_type = request.form.get('movement_type', movement.movement_type)
        quantity = int(request.form.get('quantity', movement.quantity))
        unit_price = request.form.get('unit_price')
        batch_number = request.form.get('batch_number', '')
        manufacturer = request.form.get('manufacturer', '')
        expiry_date = request.form.get('expiry_date')
        provider = request.form.get('provider', '')
        provider_contact = request.form.get('provider_contact', '')
        notes = request.form.get('notes', '')
        invoice_number = request.form.get('invoice_number', '')
        movement_date = request.form.get('movement_date')
        
        # Actualizar campos
        movement.movement_type = movement_type
        movement.quantity = quantity
        movement.unit_price = Decimal(str(unit_price)) if unit_price else None
        movement.batch_number = batch_number
        movement.manufacturer = manufacturer
        movement.expiry_date = datetime.strptime(expiry_date, '%Y-%m-%d').date() if expiry_date else None
        movement.provider = provider
        movement.provider_contact = provider_contact
        movement.notes = notes
        movement.invoice_number = invoice_number
        if movement_date:
            movement.movement_date = datetime.strptime(movement_date, '%Y-%m-%d').date()
        
        db.session.commit()
        
        flash('Movimiento actualizado exitosamente', 'success')
        return redirect(url_for('inventory_movements.show_movement', id=movement.id))
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al actualizar movimiento: {str(e)}'}), 500

@inventory_movements_bp.route('/<int:id>/delete', methods=['POST'])
@login_required
def delete_movement(id):
    """Eliminar movimiento"""
    try:
        movement = InventoryMovement.query.get_or_404(id)
        
        # Verificar si se puede eliminar (solo movimientos recientes)
        days_old = (get_current_local_time().date() - movement.movement_date).days
        if days_old > 30:
            return jsonify({'success': False, 'message': 'No se pueden eliminar movimientos de más de 30 días'}), 400
        
        db.session.delete(movement)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Movimiento eliminado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al eliminar movimiento: {str(e)}'}), 500

# API Routes
@inventory_movements_bp.route('/api/items/search')
@login_required
def search_items():
    """API para buscar items de inventario (usa LocationStock como fuente única de verdad para stock en bodega)"""
    query = request.args.get('q', '')
    
    if not query:
        return jsonify([])
    
    items = InventoryItem.query.filter(
        and_(
            InventoryItem.is_active == True,
            or_(
                InventoryItem.name.ilike(f'%{query}%'),
                InventoryItem.item_code.ilike(f'%{query}%')
            )
        )
    ).limit(10).all()
    
    # Obtener la bodega principal
    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    
    result = []
    for item in items:
        # Obtener stock desde LocationStock si hay bodega
        stock_in_bodega = 0
        if warehouse:
            location_stocks = LocationStock.query.filter_by(
                location_id=warehouse.id,
                inventory_item_id=item.id
            ).all()
            stock_in_bodega = sum(ls.current_stock for ls in location_stocks)
        
        result.append({
            'id': item.id,
            'item_code': item.item_code,
            'name': item.name,
            'unit_measure': item.unit_measure,
            'current_stock': stock_in_bodega  # Stock desde LocationStock en bodega
        })
    
    response = jsonify(result)
    
    # Agregar headers para evitar caché
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    
    return response

@inventory_movements_bp.route('/api/items/<int:item_id>')
@login_required
def get_item_details(item_id):
    """API para obtener detalles de un item"""
    item = InventoryItem.query.get_or_404(item_id)
    
    return jsonify({
        'id': item.id,
        'item_code': item.item_code,
        'name': item.name,
        'description': item.description,
        'unit_measure': item.unit_measure,
        'current_stock': item.get_current_stock(),
        'minimum_stock': item.minimum_stock,
        'maximum_stock': item.maximum_stock,
        'sale_price': float(item.sale_price) if item.sale_price else None
    })

@inventory_movements_bp.route('/egress-by-batch')
@login_required
def egress_by_batch():
    """Formulario para egresos por lotes"""
    # Obtener items activos
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    
    return render_template('inventory/movements/egress_by_batch.html',
                         items=items,
                         current_date=get_current_local_time().strftime('%Y-%m-%d'))


@inventory_movements_bp.route('/api/items/<int:item_id>/batches')
@login_required
def get_item_batches(item_id):
    """API para obtener lotes disponibles de un item específico SOLO EN BODEGA (usa LocationStock como fuente única de verdad)"""
    try:
        item = InventoryItem.query.get_or_404(item_id)
        
        # Obtener la bodega principal
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        if not warehouse:
            return jsonify({
                'error': 'No se encontró una bodega activa en el sistema',
                'item': None,
                'batches': []
            }), 500
        
        # Obtener todos los lotes directamente desde LocationStock para la bodega
        location_stocks = LocationStock.query.filter_by(
            location_id=warehouse.id,
            inventory_item_id=item_id
        ).filter(
            LocationStock.current_stock > 0
        ).all()
        
        # Calcular stock total en bodega desde LocationStock
        stock_in_bodega = sum(ls.current_stock for ls in location_stocks)
        
        batch_list = []
        total_batch_stock = 0
        
        # Procesar cada registro de LocationStock (cada uno representa un lote con stock)
        for location_stock in location_stocks:
            batch_number = location_stock.batch_number
            batch_stock = location_stock.current_stock
            latest_movement = None
            
            if batch_stock > 0:
                total_batch_stock += batch_stock
                
                # Obtener información adicional del lote desde LocationStock o movimientos
                expiry_date = location_stock.expiry_date
                if not expiry_date and batch_number:
                    latest_movement = InventoryMovement.query.filter(
                        InventoryMovement.inventory_item_id == item_id,
                        func.upper(InventoryMovement.batch_number) == (batch_number or '')
                    ).order_by(InventoryMovement.movement_date.desc(), InventoryMovement.created_at.desc()).first()
                    if latest_movement:
                        expiry_date = latest_movement.expiry_date
                # Preferir fabricante de LocationStock; si no, del último movimiento
                manufacturer_display = getattr(location_stock, 'manufacturer', None)
                if not manufacturer_display and batch_number:
                    if latest_movement is None:
                        latest_movement = InventoryMovement.query.filter(
                            InventoryMovement.inventory_item_id == item_id,
                            InventoryMovement.batch_number == batch_number
                        ).order_by(InventoryMovement.movement_date.desc(), InventoryMovement.created_at.desc()).first()
                    manufacturer_display = latest_movement.manufacturer if latest_movement else None
                
                from datetime import date
                is_expired = expiry_date < date.today() if expiry_date else False
                days_to_expiry = (expiry_date - date.today()).days if expiry_date else None
                
                batch_list.append({
                    'batch_number': batch_number,
                    'manufacturer': manufacturer_display,
                    'expiry_date': expiry_date.isoformat() if expiry_date else None,
                    'unit_price': float(latest_movement.unit_price) if latest_movement and latest_movement.unit_price else 0,
                    'available_quantity': float(batch_stock),
                    'is_expired': is_expired,
                    'days_to_expiry': days_to_expiry
                })
        
        # Calcular stock sin lote: stock total en bodega menos stock de lotes
        stock_without_batch = stock_in_bodega - total_batch_stock
        
        # Agregar entrada para items sin lote si hay stock disponible en bodega
        if stock_without_batch > 0:
            batch_list.append({
                'batch_number': None,  # Sin lote
                'manufacturer': None,
                'expiry_date': None,
                'unit_price': 0,
                'available_quantity': float(stock_without_batch),
                'is_expired': False,
                'days_to_expiry': None
            })
        
        response = jsonify({
            'item': {
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'unit_measure': item.unit_measure,
                'current_stock': stock_in_bodega  # Stock desde LocationStock (fuente única de verdad)
            },
            'batches': batch_list
        })
        
        # Agregar headers para evitar caché
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
    except Exception as e:
        import traceback
        print(f"Error en get_item_batches: {str(e)}")
        print(traceback.format_exc())
        return jsonify({
            'error': str(e),
            'item': None,
            'batches': []
        }), 500


@inventory_movements_bp.route('/api/items/<int:item_id>/lots-for-ingreso')
@login_required
def get_item_lots_for_ingreso(item_id):
    """
    Lotes existentes en bodega para el formulario de ingreso (todos, con o sin stock).
    Permite elegir un lote ya creado y rellenar fabricante/caducidad; o elegir 'Lote nuevo'.
    """
    item = InventoryItem.query.get_or_404(item_id)
    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    if not warehouse:
        return jsonify({'lots': []})
    rows = db.session.query(
        LocationStock.batch_number,
        LocationStock.manufacturer,
        LocationStock.expiry_date
    ).filter(
        LocationStock.location_id == warehouse.id,
        LocationStock.inventory_item_id == item_id
    ).distinct().all()
    lots = []
    for r in rows:
        lots.append({
            'batch_number': r.batch_number,
            'manufacturer': r.manufacturer or '',
            'expiry_date': r.expiry_date.isoformat() if r.expiry_date else None
        })
    return jsonify({'lots': lots})


@inventory_movements_bp.route('/api/items/<int:item_id>/stock-bodega')
@login_required
def get_item_stock_bodega(item_id):
    """
    Stock actual en bodega (suma de todos los lotes) para mostrar en el formulario de ingreso
    como validación visual: stock actual + cantidad del ingreso = total proyectado.
    """
    InventoryItem.query.get_or_404(item_id)
    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    if not warehouse:
        return jsonify({'stock_bodega': 0})
    stock = get_stock_in_bodega(item_id, warehouse.id)
    return jsonify({'stock_bodega': stock})


def _duplicate_lote_row_count_bodega(item_id, batch_number, warehouse_id):
    """Cantidad de filas en location_stocks (bodega) para el mismo ítem y mismo lote normalizado."""
    bn = _normalize_batch_upper(batch_number)
    if not bn:
        return 0
    return LocationStock.query.filter(
        LocationStock.location_id == warehouse_id,
        LocationStock.inventory_item_id == item_id,
        func.upper(LocationStock.batch_number) == bn
    ).count()


def _merge_emergency_bag_items_same_lote(item_id, batch_norm_upper, manufacturer_normalized):
    """Une filas duplicadas en maletas: misma maleta, mismo ítem, mismo número de lote."""
    bag_rows = db.session.query(EmergencyBagItem.emergency_bag_id).filter(
        EmergencyBagItem.inventory_item_id == item_id,
        func.upper(EmergencyBagItem.batch_number) == batch_norm_upper
    ).distinct().all()
    for (bag_id,) in bag_rows:
        items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == bag_id,
            EmergencyBagItem.inventory_item_id == item_id,
            func.upper(EmergencyBagItem.batch_number) == batch_norm_upper
        ).order_by(EmergencyBagItem.id).all()
        if len(items) < 2:
            continue
        keeper = items[0]
        total_qty = sum(x.quantity for x in items)
        for x in items[1:]:
            db.session.delete(x)
        keeper.quantity = total_qty
        keeper.manufacturer = manufacturer_normalized
        keeper.updated_at = datetime.now()


@inventory_movements_bp.route('/api/items/<int:item_id>/lote-duplicate-groups')
@login_required
def get_lote_duplicate_groups(item_id):
    """
    Lista grupos de registros en bodega con el mismo número de lote pero distinto fabricante/caducidad
    (varias filas en location_stocks). Sirve para el modal de unificación.
    """
    item = InventoryItem.query.get_or_404(item_id)
    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    if not warehouse:
        return jsonify({
            'item': {'id': item.id, 'name': item.name, 'item_code': item.item_code},
            'groups': []
        })

    rows = LocationStock.query.filter(
        LocationStock.location_id == warehouse.id,
        LocationStock.inventory_item_id == item_id,
        LocationStock.batch_number.isnot(None),
        LocationStock.batch_number != '',
    ).all()

    by_batch = defaultdict(list)
    for r in rows:
        key = _normalize_batch_upper(r.batch_number)
        if not key:
            continue
        by_batch[key].append(r)

    groups = []
    for bn in sorted(by_batch.keys()):
        lst = by_batch[bn]
        if len(lst) < 2:
            continue
        lst.sort(key=lambda x: x.id)
        groups.append({
            'batch_number': bn,
            'total_stock': sum(x.current_stock for x in lst),
            'rows': [{
                'location_stock_id': x.id,
                'manufacturer': (x.manufacturer or '').strip(),
                'expiry_date': x.expiry_date.isoformat() if x.expiry_date else None,
                'current_stock': x.current_stock
            } for x in lst]
        })

    resp = jsonify({
        'item': {'id': item.id, 'name': item.name, 'item_code': item.item_code},
        'groups': groups
    })
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return resp


@inventory_movements_bp.route('/api/lots/merge-bodega', methods=['POST'])
@login_required
def merge_bodega_duplicate_lotes():
    """
    Unifica varias filas de location_stocks en bodega con el mismo lote en una sola:
    suma cantidades, aplica fabricante y caducidad elegidos, elimina el resto.
    También fusiona filas duplicadas del mismo lote en emergency_bag_items por maleta.
    """
    data = request.get_json() or {}
    item_id = data.get('inventory_item_id')
    batch_number = data.get('batch_number')
    keep_location_stock_id = data.get('keep_location_stock_id')
    manufacturer = (data.get('manufacturer') or '').strip() or None
    expiry_date_str = data.get('expiry_date')

    if not item_id:
        return jsonify({'success': False, 'message': 'Falta inventory_item_id'}), 400
    item_id = int(item_id)
    InventoryItem.query.get_or_404(item_id)

    batch_norm = _normalize_batch_upper(batch_number)
    if not batch_norm:
        return jsonify({'success': False, 'message': 'Solo se pueden unificar lotes con número (no "sin lote").'}), 400

    try:
        keep_location_stock_id = int(keep_location_stock_id)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'message': 'Falta o es inválido keep_location_stock_id'}), 400

    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    if not warehouse:
        return jsonify({'success': False, 'message': 'No hay bodega activa'}), 400

    rows = LocationStock.query.filter(
        LocationStock.location_id == warehouse.id,
        LocationStock.inventory_item_id == item_id,
        func.upper(LocationStock.batch_number) == batch_norm
    ).order_by(LocationStock.id).all()

    if len(rows) < 2:
        return jsonify({'success': False, 'message': 'No hay registros duplicados para este lote en bodega.'}), 400

    keeper = LocationStock.query.filter(
        LocationStock.id == keep_location_stock_id,
        LocationStock.location_id == warehouse.id,
        LocationStock.inventory_item_id == item_id,
        func.upper(LocationStock.batch_number) == batch_norm
    ).first()
    if not keeper:
        return jsonify({'success': False, 'message': 'El registro a conservar no pertenece a este ítem y lote.'}), 400

    total_stock = sum(r.current_stock for r in rows)

    expiry_date = None
    if expiry_date_str:
        try:
            expiry_date = datetime.strptime(str(expiry_date_str).strip(), '%Y-%m-%d').date()
        except (ValueError, TypeError):
            pass

    mfr_norm = _normalize_manufacturer_upper(manufacturer) if manufacturer else None

    for r in rows:
        if r.id != keeper.id:
            db.session.delete(r)

    keeper.current_stock = total_stock
    keeper.manufacturer = mfr_norm
    keeper.expiry_date = expiry_date
    keeper.updated_at = datetime.now()

    _merge_emergency_bag_items_same_lote(item_id, batch_norm, mfr_norm)

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

    return jsonify({
        'success': True,
        'message': (
            f'Lote {batch_norm} unificado: queda un solo registro en bodega con {total_stock} unidades. '
            f'Fabricante: {mfr_norm or "—"}. '
            f'Caducidad: {expiry_date.isoformat() if expiry_date else "—"}.'
        ),
        'batch_number': batch_norm,
        'total_stock': total_stock,
        'manufacturer': mfr_norm,
        'expiry_date': expiry_date.isoformat() if expiry_date else None
    })


@inventory_movements_bp.route('/api/lots/update', methods=['POST'])
@login_required
def update_lot_data():
    """
    Corregir fabricante o fecha de caducidad de un lote en todos lados:
    location_stocks (bodega y demás) y emergency_bag_items.
    No modifica inventory_movements (auditoría).
    """
    data = request.get_json()
    item_id = data.get('inventory_item_id')
    batch_number = data.get('batch_number')
    manufacturer = data.get('manufacturer', '').strip() or None
    expiry_date_str = data.get('expiry_date')
    if not item_id:
        return jsonify({'success': False, 'message': 'Falta inventory_item_id'}), 400
    item_id = int(item_id)
    batch_norm = _normalize_batch_upper(batch_number) if batch_number else None
    expiry_date = None
    if expiry_date_str:
        try:
            from datetime import datetime
            expiry_date = datetime.strptime(expiry_date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            pass
    # Actualizar location_stocks: mismo ítem y mismo lote (comparación normalizada)
    q_ls = LocationStock.query.filter(LocationStock.inventory_item_id == item_id)
    if batch_norm:
        q_ls = q_ls.filter(func.upper(LocationStock.batch_number) == batch_norm)
    else:
        q_ls = q_ls.filter(
            or_(
                LocationStock.batch_number.is_(None),
                LocationStock.batch_number == '',
                func.upper(LocationStock.batch_number).in_(['SIN_LOTE', 'SIN LOTE'])
            )
        )
    for ls in q_ls.all():
        ls.manufacturer = (manufacturer and manufacturer.strip().upper()) or None
        ls.expiry_date = expiry_date
        ls.updated_at = datetime.now()
    # Actualizar emergency_bag_items (solo manufacturer; el modelo no tiene expiry_date)
    q_ebi = EmergencyBagItem.query.filter(EmergencyBagItem.inventory_item_id == item_id)
    if batch_norm:
        q_ebi = q_ebi.filter(func.upper(EmergencyBagItem.batch_number) == batch_norm)
    else:
        q_ebi = q_ebi.filter(
            or_(
                EmergencyBagItem.batch_number.is_(None),
                EmergencyBagItem.batch_number == '',
                func.upper(EmergencyBagItem.batch_number).in_(['SIN_LOTE', 'SIN LOTE'])
            )
        )
    for ebi in q_ebi.all():
        ebi.manufacturer = (manufacturer and manufacturer.strip().upper()) or None
        ebi.updated_at = datetime.now()
    try:
        db.session.commit()
        return jsonify({'success': True, 'message': 'Datos del lote actualizados en bodega y maletas.'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@inventory_movements_bp.route('/create-batch-egress', methods=['POST'])
@login_required
def create_batch_egress():
    """Crear egreso por lotes"""
    try:
        data = request.get_json()
        
        # Validar datos requeridos
        if not data.get('items') or len(data['items']) == 0:
            return jsonify({'success': False, 'message': 'Debe seleccionar al menos un item'}), 400
        
        # Contar cuántos movimientos se crearán (un por lote con cantidad > 0)
        total_movements_count = sum(
            1 for item_data in data['items']
            for b in item_data.get('batches', [])
            if b.get('quantity', 0) > 0
        )
        if total_movements_count == 0:
            return jsonify({'success': False, 'message': 'Debe indicar al menos un lote con cantidad mayor a 0'}), 400
        
        movement_codes_list = _get_next_movement_codes_with_lock(total_movements_count)
        if not movement_codes_list:
            return jsonify({
                'success': False,
                'message': 'No se pudo reservar código de movimiento. Intente de nuevo en unos segundos.'
            }), 503
        
        # Crear movimientos para cada item y lote
        created_movements = []
        is_readjustment = data.get('is_readjustment', False)
        
        # Obtener la bodega principal (ubicación tipo BODEGA)
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        if not warehouse:
            return jsonify({
                'success': False,
                'message': 'No se encontró una bodega activa en el sistema. Contacte al administrador.'
            }), 400
        
        movement_idx = 0
        for item_data in data['items']:
            item_id = int(item_data['item_id'])
            total_quantity = int(item_data['total_quantity'])
            
            # Verificar que la cantidad total no exceda el stock disponible EN BODEGA
            item = InventoryItem.query.get(item_id)
            
            # Calcular stock solo en bodega (no incluye maletas)
            stock_in_bodega = get_stock_in_bodega(item_id, warehouse.id)
            
            if total_quantity > stock_in_bodega:
                return jsonify({
                    'success': False, 
                    'message': f'La cantidad solicitada ({total_quantity}) excede el stock disponible en bodega ({stock_in_bodega}) para {item.name}. Los egresos solo pueden realizarse desde bodega.'
                }), 400
            
            # Bitácora: stock del ítem antes de cada movimiento (acumulativo por item en esta solicitud)
            stock_before_running = item.get_current_stock()
            
            # Procesar cada lote
            for batch_data in item_data['batches']:
                if batch_data['quantity'] > 0:
                    # La validación del stock del lote se hace más abajo antes de crear el movimiento
                    
                    # Normalizar batch_number para búsqueda
                    batch_number_for_query = batch_data['batch_number']
                    if batch_number_for_query and batch_number_for_query.upper() in ('SIN_LOTE', 'SIN LOTE'):
                        batch_number_for_query = None
                    manufacturer_for_query = batch_data.get('manufacturer') or None
                    if manufacturer_for_query and not str(manufacturer_for_query).strip():
                        manufacturer_for_query = None
                    
                    # Obtener información del lote original (por lote y fabricante si aplica)
                    if batch_number_for_query is None:
                        q_ingreso = db.session.query(InventoryMovement).filter(
                            InventoryMovement.inventory_item_id == item_id,
                            or_(
                                InventoryMovement.batch_number.is_(None),
                                InventoryMovement.batch_number == ''
                            ),
                            InventoryMovement.movement_type == 'ingreso'
                        )
                    else:
                        q_ingreso = db.session.query(InventoryMovement).filter(
                            InventoryMovement.inventory_item_id == item_id,
                            InventoryMovement.batch_number == batch_number_for_query,
                            InventoryMovement.movement_type == 'ingreso'
                        )
                    if manufacturer_for_query:
                        q_ingreso = q_ingreso.filter(func.upper(InventoryMovement.manufacturer) == _normalize_manufacturer_upper(manufacturer_for_query))
                    original_batch = q_ingreso.first()
                    
                    # Preparar notas según el tipo
                    notes = data.get('notes', '')
                    if is_readjustment:
                        notes = f"[REAJUSTE] {notes}" if notes else "[REAJUSTE] Reajuste de egreso previo"
                    
                    # Verificar que el stock del lote esté disponible en bodega
                    batch_stock_in_bodega = get_batch_stock_in_bodega(item_id, batch_data['batch_number'], warehouse.id, batch_data.get('manufacturer'))
                    if batch_data['quantity'] > batch_stock_in_bodega:
                        payload = {
                            'success': False,
                            'message': f'La cantidad solicitada ({batch_data["quantity"]}) del lote {batch_data["batch_number"]} excede el stock disponible en bodega ({batch_stock_in_bodega}). Los egresos solo pueden realizarse desde bodega.'
                        }
                        if _duplicate_lote_row_count_bodega(item_id, batch_data.get('batch_number'), warehouse.id) >= 2:
                            payload['suggest_lote_merge'] = True
                            payload['inventory_item_id'] = item_id
                        return jsonify(payload), 400
                    
                    # Evitar duplicados por doble envío / conectividad
                    if _recent_duplicate_movement(
                        current_user.id,
                        item_id,
                        'egreso',
                        batch_data['quantity'],
                        batch_data.get('batch_number', ''),
                        warehouse.id,
                        None,
                        None,
                        None,
                        batch_data.get('manufacturer')
                    ):
                        return jsonify({
                            'success': False,
                            'message': (
                                'Se detectó un posible duplicado: ya existe un egreso idéntico '
                                f'(mismo ítem, cantidad y lote) creado hace menos de {DUPLICATE_MOVEMENT_WINDOW_SECONDS} segundos. '
                                'No se creó otro movimiento.'
                            )
                        }), 409
                    
                    # Normalizar batch_number para guardar en la base de datos (None en lugar de "SIN_LOTE")
                    batch_number_to_save = None
                    if batch_data['batch_number'] and batch_data['batch_number'].upper() not in ('SIN_LOTE', 'SIN LOTE'):
                        batch_number_to_save = batch_data['batch_number']
                    
                    # Egreso desde bodega → from_location_id = bodega. Bitácora: stock antes de este movimiento.
                    manufacturer_to_save = _normalize_manufacturer_upper(batch_data.get('manufacturer')) if batch_data.get('manufacturer') else (original_batch.manufacturer if original_batch else None)
                    movement = InventoryMovement(
                        movement_code=movement_codes_list[movement_idx],
                        inventory_item_id=item_id,
                        movement_type='egreso',
                        quantity=batch_data['quantity'],
                        unit_price=original_batch.unit_price if original_batch else None,
                        batch_number=batch_number_to_save,  # None para items sin lote
                        manufacturer=manufacturer_to_save,
                        expiry_date=original_batch.expiry_date if original_batch else None,
                        provider=data.get('provider', ''),
                        provider_contact=data.get('provider_contact', ''),
                        notes=notes,
                        invoice_number=data.get('invoice_number', ''),
                        movement_date=_egreso_movement_date(data),
                        is_adjustment=is_readjustment,
                        created_by=current_user.id,
                        from_location_id=warehouse.id,
                        to_location_id=None,
                        from_emergency_bag_id=None,
                        to_emergency_bag_id=None,
                        stock_before=stock_before_running
                    )
                    
                    db.session.add(movement)
                    created_movements.append(movement)
                    movement_idx += 1
                    stock_before_running -= batch_data['quantity']
        
        # Descontar de bodega (misma lógica simple: valida lote/cantidad y resta)
        for movement in created_movements:
            ok, err = _apply_egreso_from_bodega(movement)
            if not ok:
                db.session.rollback()
                payload = {'success': False, 'message': err}
                if movement.batch_number and warehouse and _duplicate_lote_row_count_bodega(
                    movement.inventory_item_id, movement.batch_number, warehouse.id
                ) >= 2:
                    payload['suggest_lote_merge'] = True
                    payload['inventory_item_id'] = movement.inventory_item_id
                return jsonify(payload), 400
        
        # Actualizar stock global de cada item
        for movement in created_movements:
            InventoryMovement.update_item_stock(movement.inventory_item_id)
        
        # Confirmar transacción (movimientos + stock total + location_stocks)
        try:
            db.session.commit()
        except IntegrityError as e:
            db.session.rollback()
            err = str(e).lower()
            if 'movement_code' in err or 'duplicate' in err or 'unique' in err:
                new_codes = _get_next_movement_codes_with_lock(len(created_movements))
                if not new_codes:
                    return jsonify({'success': False, 'message': 'No se pudo reservar nuevo código. Intente de nuevo.'}), 503
                for i, m in enumerate(created_movements):
                    m.movement_code = new_codes[i]
                db.session.add_all(created_movements)
                for movement in created_movements:
                    ok, err_msg = _apply_egreso_from_bodega(movement)
                    if not ok:
                        db.session.rollback()
                        payload2 = {'success': False, 'message': err_msg}
                        if movement.batch_number and warehouse and _duplicate_lote_row_count_bodega(
                            movement.inventory_item_id, movement.batch_number, warehouse.id
                        ) >= 2:
                            payload2['suggest_lote_merge'] = True
                            payload2['inventory_item_id'] = movement.inventory_item_id
                        return jsonify(payload2), 400
                for movement in created_movements:
                    InventoryMovement.update_item_stock(movement.inventory_item_id)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    return jsonify({'success': False, 'message': 'Código de movimiento duplicado. Intente el egreso de nuevo.'}), 409
            else:
                raise
        
        # Preparar respuesta
        movement_codes = [m.movement_code for m in created_movements]
        movement_type_text = "Reajuste de egreso" if is_readjustment else "Egreso por lotes"
        
        return jsonify({
            'success': True,
            'message': f'{movement_type_text} creado exitosamente. Códigos: {", ".join(movement_codes)}',
            'movement_codes': movement_codes
        })
        
    except OperationalError as e:
        db.session.rollback()
        err = str(e)
        if 'stock_before_bodega' in err or 'stock_before' in err:
            return jsonify({
                'success': False,
                'message': (
                    'Falta agregar columnas de bitácora en la base de datos. '
                    'Ejecuta en MySQL: '
                    'ALTER TABLE inventory_movements ADD COLUMN stock_before INT NULL; '
                    'ALTER TABLE inventory_movements ADD COLUMN stock_before_bodega INT NULL;'
                )
            }), 500
        return jsonify({'success': False, 'message': f'Error al crear egreso por lotes: {err}'}), 500
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al crear egreso por lotes: {str(e)}'}), 500

def get_batch_available_quantity(item_id, batch_number):
    """Obtiene la cantidad disponible de un lote específico (total en todas las ubicaciones)"""
    result = db.session.query(
        db.func.sum(
            db.case(
                (InventoryMovement.movement_type == 'ingreso', InventoryMovement.quantity),
                else_=-InventoryMovement.quantity
            )
        )
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.batch_number == batch_number
    ).scalar()
    
    return result or 0

def get_stock_in_bodega(item_id, warehouse_id):
    """Obtiene el stock disponible de un item SOLO en bodega (usa LocationStock como fuente única de verdad)"""
    # Obtener stock directamente desde LocationStock (fuente única de verdad)
    location_stocks = LocationStock.query.filter_by(
        location_id=warehouse_id,
        inventory_item_id=item_id
    ).all()
    
    # Sumar todo el stock disponible en bodega
    total_stock = sum(ls.current_stock for ls in location_stocks)
    
    return total_stock

def get_batch_stock_in_bodega(item_id, batch_number, warehouse_id, manufacturer=None):
    """Obtiene el stock disponible de un lote (y fabricante si se indica) en bodega.
    Usa LocationStock. Comparación case-insensitive para lote y fabricante."""
    normalized_batch = None
    if batch_number and batch_number.strip() and batch_number.upper() not in ('SIN_LOTE', 'SIN LOTE', ''):
        normalized_batch = batch_number.strip().upper()
    
    if normalized_batch:
        q = LocationStock.query.filter(
            LocationStock.location_id == warehouse_id,
            LocationStock.inventory_item_id == item_id,
            func.upper(LocationStock.batch_number) == normalized_batch
        )
    else:
        q = LocationStock.query.filter_by(
            location_id=warehouse_id,
            inventory_item_id=item_id
        ).filter(
            or_(
                LocationStock.batch_number.is_(None),
                LocationStock.batch_number == '',
                LocationStock.batch_number == 'SIN_LOTE',
                LocationStock.batch_number == 'SIN LOTE'
            )
        )
    # Regla operativa para egresos por lote: validar solo por item + lote en bodega,
    # sin bloquear por diferencias de fabricante (se unifica manualmente).
    location_stocks = q.all()
    total = sum(ls.current_stock for ls in location_stocks)
    return int(total) if total > 0 else 0

@inventory_movements_bp.route('/descargos')
@login_required
def descargos():
    """Gestión de descargos de atenciones médicas verificadas"""
    # Buscar atenciones médicas verificadas que tengan inventario sin descargar
    from models.medical_attention import MedicalAttention, MedicalAttentionInventory, MedicalAttentionFormula
    
    # Obtener filtro de estado (pendientes o completadas)
    status_filter = request.args.get('status', 'pendientes')
    
    # Obtener atenciones verificadas con inventario o fórmulas
    completed_attentions = MedicalAttention.query.filter(
        MedicalAttention.status.ilike('VERIFICADO')
    ).order_by(MedicalAttention.end_datetime.desc()).all()
    
    # Filtrar solo las que tienen inventario o fórmulas válidas
    attentions_with_items = []
    for attention in completed_attentions:
        # Contar solo items válidos (que existen en inventario)
        valid_inventory_count = 0
        for inv_item in attention.attention_inventory:
            if inv_item.inventory_item:  # Solo contar si el item existe
                valid_inventory_count += 1
        
        # Contar solo items de fórmulas válidos
        valid_formula_items_count = 0
        for formula_rel in attention.attention_formulas:
            if formula_rel.formula and formula_rel.formula.items:
                for formula_item in formula_rel.formula.items:
                    if formula_item.item:  # Solo contar si el item existe
                        valid_formula_items_count += 1
        
        total_valid_items = valid_inventory_count + valid_formula_items_count
        
        if total_valid_items > 0:
            # Descargados debe coincidir con la pantalla de detalle (descargos_detail):
            # - Inventario: una fila = un registro medical_attention_inventory; se usa is_discharged
            #   (varias filas pueden compartir el mismo inventory_item_id / distinto lote → varios
            #   movimientos o el mismo código mostrado con .first(); contar movimientos totales
            #   desincroniza el listado frente al detalle).
            # - Fórmulas: misma regla que en detalle (existe movimiento egreso para ese item en la atención).
            discharged_inventory = sum(
                1 for inv in attention.attention_inventory
                if inv.inventory_item and inv.is_discharged
            )
            discharged_formula = 0
            for formula_rel in attention.attention_formulas:
                if formula_rel.formula and formula_rel.formula.items:
                    for formula_item in formula_rel.formula.items:
                        if not formula_item.item:
                            continue
                        if InventoryMovement.query.filter_by(
                            medical_attention_id=attention.id,
                            inventory_item_id=formula_item.item_id,
                            movement_type='egreso',
                        ).first():
                            discharged_formula += 1
            discharged_total = discharged_inventory + discharged_formula
            
            attention.has_pending_discharge = discharged_total < total_valid_items
            attention.total_items = total_valid_items
            attention.discharged_items = discharged_total
            
            # Aplicar filtro
            if status_filter == 'pendientes':
                # Solo mostrar atenciones con descargos pendientes
                if attention.has_pending_discharge:
                    attentions_with_items.append(attention)
            elif status_filter == 'completadas':
                # Solo mostrar atenciones completamente descargadas
                if not attention.has_pending_discharge:
                    attentions_with_items.append(attention)
            else:
                # Mostrar todas
                attentions_with_items.append(attention)
    
    # Usar html_response_no_cache para evitar caché en producción
    template = render_template('inventory/descargos.html', 
                              attentions=attentions_with_items,
                              status_filter=status_filter)
    return html_response_no_cache(template)

@inventory_movements_bp.route('/descargos/<int:attention_id>')
@login_required
def descargos_detail(attention_id):
    """Detalle de descargos para una atención médica específica"""
    from models.medical_attention import MedicalAttention, MedicalAttentionInventory, MedicalAttentionFormula
    
    attention = MedicalAttention.query.get_or_404(attention_id)
    
    # Verificar que esté verificada
    if attention.status.upper() != 'VERIFICADO':
        flash('Solo se pueden gestionar descargos de atenciones verificadas', 'error')
        return redirect(url_for('inventory_movements.descargos'))
    
    # Obtener inventarios y fórmulas con información de descargo
    # is_discharged viene de la columna en medical_attention_inventory (evita búsqueda en inventory_movements)
    inventory_items = []
    for inv_item in attention.attention_inventory:
        # Verificar que el item de inventario exista
        if not inv_item.inventory_item:
            continue  # Saltar items que no existen
        
        # is_discharged ya viene del modelo (columna en BD); movimiento por fila (varias filas pueden ser el mismo producto/lotes distintos)
        if inv_item.is_discharged:
            marker = f'Inventory Relation ID: {inv_item.id}'
            inv_item.discharge_movement = InventoryMovement.query.filter(
                InventoryMovement.medical_attention_id == attention.id,
                InventoryMovement.inventory_item_id == inv_item.inventory_item_id,
                InventoryMovement.movement_type == 'egreso',
                InventoryMovement.notes.like(f'%{marker}%'),
            ).first()
            if not inv_item.discharge_movement:
                inv_item.discharge_movement = InventoryMovement.query.filter_by(
                    medical_attention_id=attention.id,
                    inventory_item_id=inv_item.inventory_item_id,
                    movement_type='egreso',
                ).order_by(InventoryMovement.id.desc()).first()
        else:
            inv_item.discharge_movement = None
        inventory_items.append(inv_item)
    
    # Ordenar: primero los pendientes (is_discharged=False), luego los descargados (is_discharged=True)
    inventory_items.sort(key=lambda x: (x.is_discharged, x.id))
    
    # Obtener fórmulas y sus items
    formula_items = []
    for formula_rel in attention.attention_formulas:
        if formula_rel.formula and formula_rel.formula.items:
            for formula_item in formula_rel.formula.items:
                # Verificar que el item de inventario exista
                if not formula_item.item:
                    continue  # Saltar items que no existen
                
                # Calcular cantidad total (item de fórmula * cantidad de fórmula)
                total_quantity = formula_item.quantity * (formula_rel.quantity or 1)
                
                # Verificar si ya se descargó
                existing_movement = InventoryMovement.query.filter_by(
                    medical_attention_id=attention.id,
                    inventory_item_id=formula_item.item_id,
                    movement_type='egreso'
                ).first()
                
                formula_item_data = {
                    'formula_name': formula_rel.formula.name,
                    'item': formula_item.item,
                    'quantity': total_quantity,
                    'unit_price': formula_item.item.sale_price or 0,
                    'total_price': total_quantity * (formula_item.item.sale_price or 0),
                    'is_discharged': existing_movement is not None,
                    'discharge_movement': existing_movement,
                    'formula_relation_id': formula_rel.id,
                    'item_id': formula_item.item_id
                }
                formula_items.append(formula_item_data)
    
    # Ordenar: primero los pendientes (is_discharged=False), luego los descargados (is_discharged=True)
    formula_items.sort(key=lambda x: (x['is_discharged'], x['item_id']))
    
    # Usar html_response_no_cache para evitar caché en producción
    template = render_template('inventory/descargos_detail.html',
                              attention=attention,
                              inventory_items=inventory_items,
                              formula_items=formula_items)
    return html_response_no_cache(template)

@inventory_movements_bp.route('/descargos/approve-inventory/<int:item_id>', methods=['POST'])
@login_required
def approve_inventory_discharge(item_id):
    """Aprobar descargo de un item de inventario"""
    try:
        from models.medical_attention import MedicalAttentionInventory
        
        data = request.get_json()
        attention_id = data.get('attention_id')
        
        # Verificar permisos - usar sistema de permisos basado en módulos
        # Aprobar descargos requiere permiso de crear o actualizar en inventario
        if not hasattr(current_user, 'has_permission') or not (current_user.has_permission('inventory', 'create') or current_user.has_permission('inventory', 'update')):
            return jsonify({'success': False, 'message': 'No tienes permisos para aprobar descargos'}), 403
        
        # Obtener el item de inventario de la atención
        inventory_item = MedicalAttentionInventory.query.filter_by(
            id=item_id,
            medical_attention_id=attention_id
        ).first()
        
        if not inventory_item:
            return json_response_no_cache({'success': False, 'message': 'Item de inventario no encontrado'}, 404)
        
        # Verificar que no esté ya descargado (columna en BD, sin buscar en inventory_movements)
        if inventory_item.is_discharged:
            return jsonify({'success': False, 'message': 'Este item ya ha sido descargado'}), 400
        
        # Obtener datos de la atención
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return json_response_no_cache({'success': False, 'message': 'Atención médica no encontrada'}, 404)
        
        # Verificar stock disponible
        available_stock = inventory_item.inventory_item.get_current_stock()
        if available_stock < inventory_item.quantity:
            return json_response_no_cache({
                'success': False, 
                'message': f'Stock insuficiente. Disponible: {available_stock} {inventory_item.inventory_item.unit_measure}'
            }, 400)
        
        # Crear movimiento de egreso
        patient_name = f"{attention.patient.first_name} {attention.patient.last_name}" if attention.patient else "Paciente no identificado"
        doctor_name = f"{attention.doctor.first_name} {attention.doctor.last_name}" if attention.doctor else "Doctor no identificado"
        
        reference = f"ATT-{attention.attention_code}"
        notes = f"Egreso por atención médica verificada - Paciente: {patient_name} | Doctor: {doctor_name}"
        if inventory_item.notes:
            notes += f" | Observaciones: {inventory_item.notes}"
        notes += f" | Inventory Relation ID: {inventory_item.id}"
        
        # Egreso desde maleta (descargo atención) → from_emergency_bag_id = maleta
        bag_id = attention.emergency_bag_id if attention else None
        codes = _get_next_movement_codes_with_lock(1)
        if not codes:
            return json_response_no_cache({'success': False, 'message': 'No se pudo reservar código de movimiento. Intente de nuevo.'}, 503)
        movement = InventoryMovement(
            movement_code=codes[0],
            inventory_item_id=inventory_item.inventory_item_id,
            medical_attention_id=attention.id,
            movement_type='egreso',
            quantity=inventory_item.quantity,
            unit_price=inventory_item.unit_price or inventory_item.inventory_item.sale_price or 0.0,
            reference=reference,
            notes=notes,
            movement_date=get_local_time_naive(),
            created_by=current_user.id,
            from_location_id=None,
            to_location_id=None,
            from_emergency_bag_id=bag_id,
            to_emergency_bag_id=None
        )
        
        db.session.add(movement)
        
        # Marcar ítem como descargado en la tabla (columna is_discharged)
        inventory_item.is_discharged = True
        inventory_item.discharged_at = get_local_time_naive()
        inventory_item.discharged_by = current_user.id
        
        # Actualizar stock
        InventoryMovement.update_item_stock(inventory_item.inventory_item_id)
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': f'Descargo aprobado exitosamente. Movimiento: {movement.movement_code}'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': f'Error al aprobar descargo: {str(e)}'}, 500)

@inventory_movements_bp.route('/descargos/approve-formula/<int:item_id>', methods=['POST'])
@login_required
def approve_formula_discharge(item_id):
    """Aprobar descargo de un item de fórmula"""
    try:
        data = request.get_json()
        attention_id = data.get('attention_id')
        formula_relation_id = data.get('formula_relation_id')
        quantity = data.get('quantity')
        
        # Verificar permisos - usar sistema de permisos basado en módulos
        # Aprobar descargos requiere permiso de crear o actualizar en inventario
        if not hasattr(current_user, 'has_permission') or not (current_user.has_permission('inventory', 'create') or current_user.has_permission('inventory', 'update')):
            return json_response_no_cache({'success': False, 'message': 'No tienes permisos para aprobar descargos'}, 403)
        
        # Obtener datos
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get(attention_id)
        inventory_item = InventoryItem.query.get(item_id)
        
        if not attention or not inventory_item:
            return json_response_no_cache({'success': False, 'message': 'Datos no encontrados'}, 404)
        
        # Verificar que no esté ya descargado
        existing_movement = InventoryMovement.query.filter_by(
            medical_attention_id=attention_id,
            inventory_item_id=item_id,
            movement_type='egreso'
        ).first()
        
        if existing_movement:
            return json_response_no_cache({'success': False, 'message': 'Este item ya ha sido descargado'}, 400)
        
        # Verificar stock disponible
        available_stock = inventory_item.get_current_stock()
        if available_stock < quantity:
            return json_response_no_cache({
                'success': False, 
                'message': f'Stock insuficiente. Disponible: {available_stock} {inventory_item.unit_measure}'
            }, 400)
        
        # Crear movimiento de egreso
        patient_name = f"{attention.patient.first_name} {attention.patient.last_name}" if attention.patient else "Paciente no identificado"
        doctor_name = f"{attention.doctor.first_name} {attention.doctor.last_name}" if attention.doctor else "Doctor no identificado"
        
        reference = f"ATT-{attention.attention_code}"
        notes = f"Egreso por fórmula de atención médica verificada - Paciente: {patient_name} | Doctor: {doctor_name}"
        notes += f" | Formula Relation ID: {formula_relation_id}"
        
        # Egreso desde maleta (descargo fórmula) → from_emergency_bag_id = maleta
        bag_id = attention.emergency_bag_id if attention else None
        codes = _get_next_movement_codes_with_lock(1)
        if not codes:
            return json_response_no_cache({'success': False, 'message': 'No se pudo reservar código de movimiento. Intente de nuevo.'}, 503)
        movement = InventoryMovement(
            movement_code=codes[0],
            inventory_item_id=item_id,
            medical_attention_id=attention.id,
            movement_type='egreso',
            quantity=quantity,
            unit_price=inventory_item.sale_price or 0.0,
            reference=reference,
            notes=notes,
            movement_date=get_local_time_naive(),
            created_by=current_user.id,
            from_location_id=None,
            to_location_id=None,
            from_emergency_bag_id=bag_id,
            to_emergency_bag_id=None
        )
        
        db.session.add(movement)
        
        # Actualizar stock
        InventoryMovement.update_item_stock(item_id)
        
        db.session.commit()
        
        return json_response_no_cache({
            'success': True,
            'message': f'Descargo de fórmula aprobado exitosamente. Movimiento: {movement.movement_code}'
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': f'Error al aprobar descargo: {str(e)}'}, 500)

@inventory_movements_bp.route('/descargos/approve-all/<int:attention_id>', methods=['POST'])
@login_required
def approve_all_discharges(attention_id):
    """Aprobar todos los descargos pendientes de una atención médica"""
    try:
        from models.medical_attention import MedicalAttention, MedicalAttentionInventory, MedicalAttentionFormula
        
        # Verificar permisos - usar sistema de permisos basado en módulos
        # Aprobar descargos requiere permiso de crear o actualizar en inventario
        if not hasattr(current_user, 'has_permission') or not (current_user.has_permission('inventory', 'create') or current_user.has_permission('inventory', 'update')):
            return json_response_no_cache({'success': False, 'message': 'No tienes permisos para aprobar descargos'}, 403)
        
        attention = MedicalAttention.query.get_or_404(attention_id)
        
        if attention.status.upper() != 'VERIFICADO':
            return json_response_no_cache({'success': False, 'message': 'Solo se pueden descargar atenciones verificadas'}, 400)
        
        # Reservar códigos para todos los movimientos que podríamos crear (límite superior)
        # attention_inventory y attention_formulas son relaciones lazy='dynamic' (Query/AppenderQuery);
        # no se puede usar len() sobre ellas. Usar .count() o convertir a lista.
        inv_count = attention.attention_inventory.count()
        formulas_list = list(attention.attention_formulas)
        formula_items_count = sum(
            len(list(fr.formula.items)) for fr in formulas_list
            if getattr(fr, 'formula', None) and getattr(fr.formula, 'items', None)
        )
        max_movements = inv_count + formula_items_count
        if max_movements == 0:
            return json_response_no_cache({'success': False, 'message': 'No hay ítems para descargar'}, 400)
        movement_codes_list = _get_next_movement_codes_with_lock(max_movements)
        if not movement_codes_list:
            return json_response_no_cache({'success': False, 'message': 'No se pudo reservar código de movimiento. Intente de nuevo.'}, 503)
        
        movements_created = 0
        errors = []
        code_idx = 0
        
        # Procesar inventarios directos
        for inv_item in attention.attention_inventory:
            # Verificar que el item de inventario exista
            if not inv_item.inventory_item:
                continue  # Saltar items que no existen
            
            # Verificar si ya está descargado (columna en BD)
            if inv_item.is_discharged:
                continue  # Ya descargado, saltar
            
            # Verificar stock
            available_stock = inv_item.inventory_item.get_current_stock()
            if available_stock < inv_item.quantity:
                errors.append(f'{inv_item.inventory_item.name}: Stock insuficiente')
                continue
            
            # Crear movimiento
            patient_name = f"{attention.patient.first_name} {attention.patient.last_name}" if attention.patient else "Paciente no identificado"
            doctor_name = f"{attention.doctor.first_name} {attention.doctor.last_name}" if attention.doctor else "Doctor no identificado"
            
            reference = f"ATT-{attention.attention_code}"
            notes = f"Egreso por atención médica verificada - Paciente: {patient_name} | Doctor: {doctor_name}"
            if inv_item.notes:
                notes += f" | Observaciones: {inv_item.notes}"
            notes += f" | Inventory Relation ID: {inv_item.id}"
            
            # Egreso desde maleta (descargo todos) → from_emergency_bag_id = maleta
            bag_id = attention.emergency_bag_id if attention else None
            movement = InventoryMovement(
                movement_code=movement_codes_list[code_idx],
                inventory_item_id=inv_item.inventory_item_id,
                medical_attention_id=attention.id,
                movement_type='egreso',
                quantity=inv_item.quantity,
                unit_price=inv_item.unit_price or inv_item.inventory_item.sale_price or 0.0,
                reference=reference,
                notes=notes,
                movement_date=get_local_time_naive(),
                created_by=current_user.id,
                from_location_id=None,
                to_location_id=None,
                from_emergency_bag_id=bag_id,
                to_emergency_bag_id=None
            )
            
            db.session.add(movement)
            code_idx += 1
            # Marcar ítem como descargado en la tabla (columna is_discharged)
            inv_item.is_discharged = True
            inv_item.discharged_at = get_local_time_naive()
            inv_item.discharged_by = current_user.id
            InventoryMovement.update_item_stock(inv_item.inventory_item_id)
            movements_created += 1
        
        # Procesar items de fórmulas
        for formula_rel in attention.attention_formulas:
            if formula_rel.formula and formula_rel.formula.items:
                for formula_item in formula_rel.formula.items:
                    # Verificar que el item de inventario exista
                    if not formula_item.item:
                        continue  # Saltar items que no existen
                    
                    total_quantity = formula_item.quantity * (formula_rel.quantity or 1)
                    
                    # Verificar si ya está descargado
                    existing_movement = InventoryMovement.query.filter_by(
                        medical_attention_id=attention.id,
                        inventory_item_id=formula_item.item_id,
                        movement_type='egreso'
                    ).first()
                    
                    if existing_movement:
                        continue  # Ya descargado, saltar
                    
                    # Verificar stock
                    available_stock = formula_item.item.get_current_stock()
                    if available_stock < total_quantity:
                        errors.append(f'{formula_item.item.name} (fórmula): Stock insuficiente')
                        continue
                    
                    # Crear movimiento
                    patient_name = f"{attention.patient.first_name} {attention.patient.last_name}" if attention.patient else "Paciente no identificado"
                    doctor_name = f"{attention.doctor.first_name} {attention.doctor.last_name}" if attention.doctor else "Doctor no identificado"
                    
                    reference = f"ATT-{attention.attention_code}"
                    notes = f"Egreso por fórmula de atención médica verificada - Paciente: {patient_name} | Doctor: {doctor_name}"
                    notes += f" | Formula: {formula_rel.formula.name} | Formula Relation ID: {formula_rel.id}"
                    
                    # Egreso desde maleta (descargo fórmula en approve-all) → from_emergency_bag_id = maleta
                    bag_id_f = attention.emergency_bag_id if attention else None
                    movement = InventoryMovement(
                        movement_code=movement_codes_list[code_idx],
                        inventory_item_id=formula_item.item_id,
                        medical_attention_id=attention.id,
                        movement_type='egreso',
                        quantity=total_quantity,
                        unit_price=formula_item.item.sale_price or 0.0,
                        reference=reference,
                        notes=notes,
                        movement_date=get_local_time_naive(),
                        created_by=current_user.id,
                        from_location_id=None,
                        to_location_id=None,
                        from_emergency_bag_id=bag_id_f,
                        to_emergency_bag_id=None
                    )
                    
                    db.session.add(movement)
                    code_idx += 1
                    InventoryMovement.update_item_stock(formula_item.item_id)
                    movements_created += 1
        
        db.session.commit()
        
        # Mensaje de resultado
        message = f'Se aprobaron {movements_created} descargos exitosamente'
        if errors:
            message += f'. Errores: {", ".join(errors)}'
        
        return json_response_no_cache({
            'success': True,
            'message': message,
            'movements_created': movements_created,
            'errors': errors
        })
        
    except Exception as e:
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': f'Error al aprobar descargos: {str(e)}'}, 500)
