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


# Alejandro Duque - 03/12/2026
def _add_ingreso_to_bodega(movement):
    """
    Registra ingresos físicos en bodega por producto,
    lote, fabricante y fecha de vencimiento.

    No realiza commit.
    """

    from decimal import Decimal, InvalidOperation
    from sqlalchemy import func

    # 1. Validar tipo de movimiento
    if movement.movement_type not in ('ingreso', 'entrada'):
        return

    # 2. Validar cantidad
    try:
        quantity = Decimal(str(movement.quantity))

        if (
            not quantity.is_finite()
            or quantity <= 0
            or quantity != quantity.to_integral_value()
        ):
            raise ValueError(
                'La cantidad de ingreso debe ser un entero positivo.'
            )

        quantity = int(quantity)

    except (InvalidOperation, TypeError):
        raise ValueError('Cantidad de ingreso inválida.')

    # 3. Validar y bloquear producto
    item = (
        InventoryItem.query
        .filter_by(id=movement.inventory_item_id)
        .with_for_update()
        .first()
    )

    if not item:
        raise ValueError('Producto de inventario no encontrado.')

    if not item.is_active:
        raise ValueError(f'El producto {item.name} está inactivo.')

    # 4. Validar bodega
    warehouse = Location.query.filter_by(
        id=BODEGA_LOCATION_ID,
        location_type='BODEGA',
        is_active=True
    ).first()

    if not warehouse:
        raise ValueError('La bodega principal no está disponible.')

    if movement.to_location_id != warehouse.id:
        raise ValueError('La ubicación de destino no corresponde a bodega.')

    # 5. Normalizar lote y fabricante
    batch_normalized = (
        _normalize_batch_upper(movement.batch_number) or ''
    )

    manufacturer_normalized = (
        _normalize_manufacturer_upper(movement.manufacturer) or ''
    )

    movement.batch_number = batch_normalized or None
    movement.manufacturer = manufacturer_normalized or None

    # 6. Buscar coincidencia exacta
    filters = [
        LocationStock.location_id == warehouse.id,
        LocationStock.inventory_item_id == item.id,

        func.upper(
            func.trim(
                func.coalesce(LocationStock.batch_number, '')
            )
        ) == batch_normalized,

        func.upper(
            func.trim(
                func.coalesce(LocationStock.manufacturer, '')
            )
        ) == manufacturer_normalized
    ]

    # Respetar fecha de vencimiento
    if movement.expiry_date:

        filters.append(
            LocationStock.expiry_date == movement.expiry_date
        )

    else:

        filters.append(
            LocationStock.expiry_date.is_(None)
        )

    existing_rows = (
        LocationStock.query
        .filter(*filters)
        .order_by(LocationStock.id.asc())
        .with_for_update()
        .all()
    )

    # 7. Evitar modificar registros duplicados
    if len(existing_rows) > 1:
        raise ValueError(
            f'El producto {item.name} tiene registros duplicados '
            f'en bodega para el lote '
            f'{batch_normalized or "Sin lote"}, fabricante '
            f'{manufacturer_normalized or "Sin fabricante"} '
            'y fecha de vencimiento. Debe revisarlos primero.'
        )

    existing = existing_rows[0] if existing_rows else None

    # 8. Validar existencias anteriores
    if existing and (
        existing.current_stock is None
        or existing.current_stock < 0
    ):
        raise ValueError(
            f'El producto {item.name} presenta existencias '
            'inconsistentes en el lote seleccionado.'
        )

    # 9. Registrar stock anterior
    if _check_bodega_bitacora_columns():

        movement.stock_before_bodega = (
            existing.current_stock if existing else 0
        )

    # 10. Actualizar o crear existencia física
    if existing:

        existing.current_stock += quantity
        existing.updated_at = datetime.now()

    else:

        new_stock = LocationStock(
            location_id=warehouse.id,
            inventory_item_id=item.id,
            current_stock=quantity,
            minimum_stock=0,
            maximum_stock=1000,
            batch_number=batch_normalized or None,
            manufacturer=manufacturer_normalized or None,
            expiry_date=movement.expiry_date,
            created_at=datetime.now(),
            updated_at=datetime.now()
        )

        db.session.add(new_stock)

    # 11. Aplicar cambios dentro de la transacción
    db.session.flush()

# Alejandro Duque - 03/12/2026
def _apply_egreso_from_bodega(movement):
    """
    Descuenta existencias físicas de bodega por lote y fabricante.
    No realiza commit ni modifica descargos administrativos.
    """

    from decimal import Decimal, InvalidOperation
    from sqlalchemy import func

    # 1. Validar tipo de movimiento
    if movement.movement_type not in (
        'egreso',
        'consumo',
        'vencimiento',
        'perdida'
    ):
        return True, None

    # 2. Impedir descuentos administrativos desde bodega
    if (
        movement.medical_attention_id
        or movement.hospitalization_id
        or (movement.notes or '').startswith(
            '[APROBACIÓN DE CONSUMO'
        )
    ):
        return False, (
            'Los consumos médicos deben gestionarse '
            'desde su proceso correspondiente.'
        )

    # 3. Validar cantidad
    try:
        quantity = Decimal(str(movement.quantity))

        if (
            not quantity.is_finite()
            or quantity <= 0
            or quantity != quantity.to_integral_value()
        ):
            return False, 'La cantidad debe ser un entero positivo.'

        quantity = int(quantity)

    except (InvalidOperation, ValueError, TypeError):
        return False, 'Cantidad de egreso inválida.'

    # 4. Bloquear producto
    item = (
        InventoryItem.query
        .filter_by(id=movement.inventory_item_id)
        .with_for_update()
        .first()
    )

    if not item:
        return False, 'Producto de inventario no encontrado.'

    # 5. Normalizar lote y fabricante
    batch_normalized = (
        _normalize_batch_upper(movement.batch_number) or ''
    )

    manufacturer_normalized = (
        movement.manufacturer or ''
    ).strip().upper()

    # 6. Buscar existencias del lote exacto
    lot_rows = (
        LocationStock.query
        .filter(
            LocationStock.location_id == BODEGA_LOCATION_ID,
            LocationStock.inventory_item_id == item.id,
            func.upper(
                func.trim(
                    func.coalesce(LocationStock.batch_number, '')
                )
            ) == batch_normalized,
            func.upper(
                func.trim(
                    func.coalesce(LocationStock.manufacturer, '')
                )
            ) == manufacturer_normalized
        )
        .order_by(
            LocationStock.expiry_date.asc(),
            LocationStock.id.asc()
        )
        .with_for_update()
        .all()
    )

    if not lot_rows:
        return False, (
            f'No existen registros en bodega para el lote '
            f'"{batch_normalized or "Sin lote"}" y fabricante '
            f'"{manufacturer_normalized or "Sin fabricante"}".'
        )

    # 7. Detectar inconsistencias existentes
    if any(
        row.current_stock is None or row.current_stock < 0
        for row in lot_rows
    ):
        return False, (
            'El lote presenta existencias inconsistentes. '
            'Debe revisarse antes de realizar el egreso.'
        )

    # 8. Seleccionar existencias positivas
    available_rows = [
        row for row in lot_rows
        if row.current_stock > 0
    ]

    # Si se especificó vencimiento, respetarlo
    if movement.expiry_date:
        available_rows = [
            row for row in available_rows
            if row.expiry_date == movement.expiry_date
        ]

    # Evitar mezclar vencimientos diferentes
    expiry_dates = {
        row.expiry_date
        for row in available_rows
    }

    if len(expiry_dates) > 1:
        return False, (
            'Existen diferentes fechas de vencimiento '
            'para este lote y fabricante. '
            'Seleccione la fecha correspondiente.'
        )

    total_available = sum(
        row.current_stock
        for row in available_rows
    )

    # 9. Validar disponibilidad
    if total_available < quantity:
        return False, (
            f'Cantidad insuficiente en bodega. '
            f'Lote: {batch_normalized or "Sin lote"}. '
            f'Fabricante: {manufacturer_normalized or "Sin fabricante"}. '
            f'Disponible: {total_available}. '
            f'Solicitado: {quantity}.'
        )

    # 10. Registrar existencias anteriores
    movement.stock_before = item.get_current_stock()

    if _check_bodega_bitacora_columns():
        movement.stock_before_bodega = total_available

    # Completar vencimiento cuando sea identificable
    if not movement.expiry_date and len(expiry_dates) == 1:
        movement.expiry_date = next(iter(expiry_dates))

    # 11. Descontar existencias físicas
    remaining = quantity

    for row in available_rows:

        if remaining <= 0:
            break

        take = min(row.current_stock, remaining)

        row.current_stock -= take
        row.updated_at = datetime.now()

        remaining -= take

    # 12. Sincronizar stock general
    db.session.flush()

    InventoryMovement.update_item_stock(item.id)

    db.session.flush()

    return True, None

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

# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/create', methods=['POST'])
@login_required
def create_movement():
    """Crear movimientos físicos de inventario en bodega."""

    from decimal import Decimal, InvalidOperation

    def fail(message, status=400):
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': message
        }), status

    def positive_integer(value):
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
                'La cantidad y el identificador deben ser enteros positivos.'
            )

    try:

        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return fail('Datos de solicitud inválidos.')

        # 1. Validar tipo de movimiento
        movement_type = str(
            data.get('movement_type') or ''
        ).strip().lower()

        income_types = ('ingreso', 'entrada')

        expense_types = (
            'egreso',
            'consumo',
            'vencimiento',
            'perdida'
        )

        if movement_type not in income_types + expense_types:
            return fail(
                'Tipo de movimiento no permitido en este proceso. '
                'Utilice el módulo correspondiente.'
            )

        is_income = movement_type in income_types

        # 2. Validar productos
        items = data.get('items')

        if not isinstance(items, list) or not items:
            return fail('Debe seleccionar al menos un producto.')

        is_adjustment = data.get('is_adjustment', False)

        if not isinstance(is_adjustment, bool):
            return fail('Indicador de ajuste inválido.')

        # 3. Validar bodega principal
        warehouse = Location.query.filter_by(
            id=BODEGA_LOCATION_ID,
            location_type='BODEGA',
            is_active=True
        ).first()

        if not warehouse:
            return fail('La bodega principal no está disponible.')

        # Este proceso no permite movimientos de maletas
        if (
            data.get('from_emergency_bag_id')
            or data.get('to_emergency_bag_id')
        ):
            return fail(
                'Los movimientos de maletas deben realizarse '
                'desde el módulo correspondiente.'
            )

        from_loc = None if is_income else warehouse.id
        to_loc = warehouse.id if is_income else None

        requested_location = (
            data.get('to_location_id')
            if is_income
            else data.get('from_location_id')
        )

        if requested_location not in (None, ''):

            if positive_integer(requested_location) != warehouse.id:
                return fail(
                    'Este proceso solo permite movimientos '
                    'de la bodega principal.'
                )

        # 4. Preparar notas
        notes = str(data.get('notes') or '').strip()

        if is_adjustment:
            notes = (
                f'[AJUSTE] {notes}'
                if notes
                else '[AJUSTE] Ajuste de inventario'
            )

        movement_date = _movement_date_from_data(data)

        # 5. Validar todos los productos antes de modificar stock
        validated_items = []
        request_items = set()

        for index, item_data in enumerate(items, start=1):

            if not isinstance(item_data, dict):
                return fail(f'Producto {index}: datos inválidos.')

            item_id = positive_integer(
                item_data.get('item_id')
            )

            quantity = positive_integer(
                item_data.get('quantity')
            )

            batch_number = (
                _normalize_batch_upper(
                    item_data.get('batch_number')
                ) or ''
            )

            manufacturer = str(
                item_data.get('manufacturer') or ''
            ).strip().upper()

            expiry_date = None

            if item_data.get('expiry_date'):

                expiry_date = datetime.strptime(
                    item_data['expiry_date'],
                    '%Y-%m-%d'
                ).date()

            unit_price = None

            if item_data.get('unit_price') not in (None, ''):

                unit_price = Decimal(
                    str(item_data['unit_price'])
                )

                if (
                    not unit_price.is_finite()
                    or unit_price < 0
                ):
                    return fail(
                        f'Producto {index}: precio unitario inválido.'
                    )

            # Evitar filas idénticas dentro de la solicitud
            item_key = (
                item_id,
                batch_number,
                manufacturer,
                expiry_date
            )

            if item_key in request_items:
                return fail(
                    f'Producto {index}: lote y fabricante repetidos. '
                    'Unifique las cantidades antes de continuar.'
                )

            request_items.add(item_key)

            validated_items.append({
                'item_id': item_id,
                'quantity': quantity,
                'batch_number': batch_number,
                'manufacturer': manufacturer,
                'expiry_date': expiry_date,
                'unit_price': unit_price
            })

        # 6. Reservar códigos
        movement_codes_list = _get_next_movement_codes_with_lock(
            len(validated_items)
        )

        if (
            not movement_codes_list
            or len(movement_codes_list) != len(validated_items)
            or len(set(movement_codes_list)) != len(validated_items)
        ):
            return fail(
                'No se pudieron reservar los códigos de movimiento.',
                503
            )

        # 7. Bloquear productos en orden consistente
        item_ids = sorted({
            item['item_id']
            for item in validated_items
        })

        locked_items = {}

        for item_id in item_ids:

            item = (
                InventoryItem.query
                .filter_by(id=item_id)
                .with_for_update()
                .first()
            )

            if not item:
                return fail(
                    f'Producto ID {item_id} no encontrado.'
                )

            if not item.is_active:
                return fail(
                    f'El producto {item.name} está inactivo.'
                )

            locked_items[item_id] = item

        # 8. Verificar posibles duplicados
        for item_data in validated_items:

            if _recent_duplicate_movement(
                current_user.id,
                item_data['item_id'],
                movement_type,
                item_data['quantity'],
                item_data['batch_number'],
                from_loc,
                to_loc,
                None,
                None,
                item_data['manufacturer']
            ):
                return fail(
                    'Se detectó un posible movimiento duplicado. '
                    'Verifique los movimientos recientes.',
                    409
                )

        # 9. Procesar cada movimiento
        created_movements = []

        for index, item_data in enumerate(validated_items):

            item = locked_items[item_data['item_id']]

            # Obtener stock físico antes de este movimiento
            stock_before = item.get_current_stock()

            movement = InventoryMovement(
                movement_code=movement_codes_list[index],
                inventory_item_id=item.id,
                movement_type=movement_type,
                quantity=item_data['quantity'],
                unit_price=item_data['unit_price'],
                batch_number=item_data['batch_number'],
                manufacturer=item_data['manufacturer'],
                expiry_date=item_data['expiry_date'],
                provider=data.get('provider') or '',
                provider_contact=data.get('provider_contact') or '',
                notes=notes,
                invoice_number=data.get('invoice_number') or '',
                movement_date=movement_date,
                is_adjustment=is_adjustment,
                created_by=current_user.id,
                from_location_id=from_loc,
                to_location_id=to_loc,
                from_emergency_bag_id=None,
                to_emergency_bag_id=None,
                stock_before=stock_before
            )

            db.session.add(movement)

            # 10. Actualizar existencias físicas
            if is_income:

                _add_ingreso_to_bodega(movement)

                db.session.flush()

                InventoryMovement.update_item_stock(
                    item.id
                )

            else:

                ok, error = _apply_egreso_from_bodega(
                    movement
                )

                if not ok:
                    return fail(error)

            db.session.flush()

            # 11. Verificar resultado físico
            stock_after = item.get_current_stock()

            expected_stock = (
                stock_before + movement.quantity
                if is_income
                else stock_before - movement.quantity
            )

            if stock_after != expected_stock:
                return fail(
                    f'Inconsistencia de existencias para {item.name}. '
                    f'Esperado: {expected_stock}. '
                    f'Obtenido: {stock_after}. '
                    'Se cancelaron todos los movimientos.',
                    409
                )

            created_movements.append(movement)

        # 12. Preparar respuesta antes del commit
        movement_codes = [
            movement.movement_code
            for movement in created_movements
        ]

        movement_type_text = (
            'Ajuste de inventario'
            if is_adjustment
            else ('Ingreso' if is_income else 'Egreso')
        )

        # 13. Confirmar toda la operación
        db.session.commit()

        return jsonify({
            'success': True,
            'message': (
                f'{movement_type_text} creado exitosamente. '
                f'Códigos: {", ".join(movement_codes)}'
            ),
            'movement_codes': movement_codes
        })

    except (ValueError, InvalidOperation, TypeError) as error:

        return fail(str(error))

    except IntegrityError:

        db.session.rollback()

        return jsonify({
            'success': False,
            'message': (
                'Conflicto de integridad al registrar el movimiento. '
                'No se completó la operación. '
                'Verifique los datos antes de volver a intentar.'
            )
        }), 409

    except OperationalError:

        db.session.rollback()

        return jsonify({
            'success': False,
            'message': (
                'Error de base de datos. '
                'Verifique el resultado antes de volver a intentar.'
            )
        }), 500

    except Exception as error:

        db.session.rollback()

        return jsonify({
            'success': False,
            'message': f'Error al crear movimiento: {str(error)}'
        }), 500

    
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

# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/<int:id>/update', methods=['POST'])
@login_required
def update_movement(id):
    """Actualizar únicamente información administrativa."""

    try:
        movement = (
            InventoryMovement.query
            .filter_by(id=id)
            .with_for_update()
            .first()
        )

        if not movement:
            return jsonify({
                'success': False,
                'message': 'Movimiento no encontrado'
            }), 404

        if (
            movement.medical_attention_id
            or movement.hospitalization_id
            or movement.from_emergency_bag_id
            or movement.to_emergency_bag_id
            or movement.movement_type not in (
                'ingreso', 'entrada', 'egreso',
                'consumo', 'vencimiento', 'perdida'
            )
        ):
            db.session.rollback()

            return jsonify({
                'success': False,
                'message': (
                    'Este movimiento está vinculado a otro proceso '
                    'y no puede editarse directamente.'
                )
            }), 409

        protected_fields = (
            'movement_type',
            'quantity',
            'batch_number',
            'manufacturer',
            'expiry_date',
            'movement_date',
            'unit_price',
            'inventory_item_id',
            'from_location_id',
            'to_location_id'
        )

        for field in protected_fields:

            if field not in request.form:
                continue

            old_value = getattr(movement, field)
            new_value = request.form.get(field)

            if field == 'movement_date' and old_value:
                old_value = old_value.strftime('%Y-%m-%d')

            if field in ('quantity', 'unit_price'):
                old_value = (
                    Decimal(str(old_value))
                    if old_value is not None else None
                )

                new_value = (
                    Decimal(str(new_value))
                    if new_value else None
                )
            else:
                old_value = str(old_value or '').strip()
                new_value = str(new_value or '').strip()

            if old_value != new_value:
                db.session.rollback()

                return jsonify({
                    'success': False,
                    'message': (
                        f'No se permite modificar el campo {field}. '
                        'Debe realizar un movimiento de corrección.'
                    )
                }), 400

        # Únicamente campos administrativos
        for field in (
            'provider',
            'provider_contact',
            'invoice_number'
        ):
            if field in request.form:
                setattr(
                    movement,
                    field,
                    request.form.get(field, '').strip()
                )

        movement_id = movement.id

        db.session.commit()

        flash(
            'Movimiento actualizado exitosamente',
            'success'
        )

        return redirect(url_for(
            'inventory_movements.show_movement',
            id=movement_id
        ))

    except Exception:
        db.session.rollback()

        return jsonify({
            'success': False,
            'message': 'Error al actualizar el movimiento'
        }), 500

    
# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/<int:id>/delete', methods=['POST'])
@login_required
def delete_movement(id):
    """Proteger el historial de movimientos de inventario."""

    movement = InventoryMovement.query.get(id)

    if not movement:
        return jsonify({
            'success': False,
            'message': 'Movimiento no encontrado'
        }), 404

    return jsonify({
        'success': False,
        'message': (
            'No se permite eliminar movimientos de inventario. '
            'Debe registrar un movimiento de corrección '
            'para mantener las existencias y la trazabilidad.'
        )
    }), 409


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


# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/create-batch-egress', methods=['POST'])
@login_required
def create_batch_egress():
    """Registrar egresos por lotes desde bodega."""

    from decimal import Decimal, InvalidOperation

    def fail(message, status=400):
        db.session.rollback()

        return jsonify({
            'success': False,
            'message': message
        }), status

    def integer(value):
        try:
            number = Decimal(str(value))

            if (
                not number.is_finite()
                or number < 0
                or number != number.to_integral_value()
            ):
                raise ValueError()

            return int(number)

        except (InvalidOperation, ValueError, TypeError):
            raise ValueError('Cantidad o identificador inválido')

    try:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return fail('Datos inválidos')

        items = data.get('items')

        if not isinstance(items, list) or not items:
            return fail('Debe seleccionar al menos un producto')

        warehouse = Location.query.filter_by(
            id=BODEGA_LOCATION_ID,
            location_type='BODEGA',
            is_active=True
        ).first()

        if not warehouse:
            return fail('No existe una bodega principal activa')

        prepared = []
        selected_batches = set()

        # 1. Validar toda la solicitud
        for item_data in items:

            item_id = integer(item_data['item_id'])
            total_quantity = integer(item_data['total_quantity'])

            if item_id <= 0 or total_quantity <= 0:
                return fail('Producto o cantidad inválida')

            batches = item_data.get('batches', [])

            if not isinstance(batches, list):
                return fail('Formato de lotes inválido')

            batch_total = 0

            for batch in batches:

                quantity = integer(batch.get('quantity', 0))

                if quantity == 0:
                    continue

                batch_number = str(
                    batch.get('batch_number') or ''
                ).strip().upper()

                if batch_number in (
                    '', 'SIN_LOTE', 'SIN LOTE', 'NONE', 'NULL'
                ):
                    batch_number = None

                manufacturer = _normalize_manufacturer_upper(
                    batch.get('manufacturer') or ''
                ) or None

                expiry_date = (
                    batch.get('expiry_date')
                    or batch.get('expiration_date')
                )

                if expiry_date:
                    expiry_date = datetime.strptime(
                        expiry_date, '%Y-%m-%d'
                    ).date()
                else:
                    expiry_date = None

                key = (
                    item_id,
                    batch_number,
                    manufacturer,
                    expiry_date
                )

                if key in selected_batches:
                    return fail(
                        'Existe un lote duplicado en la solicitud'
                    )

                selected_batches.add(key)

                prepared.append({
                    'item_id': item_id,
                    'quantity': quantity,
                    'batch_number': batch_number,
                    'manufacturer': manufacturer,
                    'expiry_date': expiry_date
                })

                batch_total += quantity

            if batch_total != total_quantity:
                return fail(
                    'La suma de los lotes no coincide '
                    'con la cantidad total'
                )

        if not prepared:
            return fail('Debe indicar cantidades mayores a cero')

        # 2. Bloquear productos en orden
        item_ids = sorted({
            row['item_id'] for row in prepared
        })

        locked_items = (
            InventoryItem.query
            .filter(
                InventoryItem.id.in_(item_ids),
                InventoryItem.is_active.is_(True)
            )
            .order_by(InventoryItem.id.asc())
            .populate_existing()
            .with_for_update()
            .all()
        )

        if len(locked_items) != len(item_ids):
            return fail(
                'Existen productos inexistentes o inactivos'
            )

        inventory_map = {
            item.id: item for item in locked_items
        }

        # 3. Generar códigos
        codes = _get_next_movement_codes_with_lock(
            len(prepared)
        )

        if len(codes) != len(prepared):
            return fail(
                'No se pudieron generar los códigos',
                503
            )

        is_readjustment = data.get('is_readjustment', False)

        if not isinstance(is_readjustment, bool):
            return fail('Tipo de reajuste inválido')

        notes = str(data.get('notes') or '').strip()

        if is_readjustment:
            notes = f"[REAJUSTE] {notes}"

        movement_date = _egreso_movement_date(data)

        # 4. Registrar y descontar cada lote
        for index, row in enumerate(prepared):

            item = inventory_map[row['item_id']]

            if _recent_duplicate_movement(
                current_user.id,
                item.id,
                'egreso',
                row['quantity'],
                row['batch_number'] or '',
                warehouse.id,
                None,
                None,
                None,
                row['manufacturer']
            ):
                return fail(
                    'Se detectó un posible egreso duplicado',
                    409
                )

            movement = InventoryMovement(
                movement_code=codes[index],
                inventory_item_id=item.id,
                movement_type='egreso',
                quantity=row['quantity'],
                unit_price=None,
                batch_number=row['batch_number'],
                manufacturer=row['manufacturer'],
                expiry_date=row['expiry_date'],
                provider=data.get('provider', ''),
                provider_contact=data.get('provider_contact', ''),
                invoice_number=data.get('invoice_number', ''),
                notes=notes,
                movement_date=movement_date,
                is_adjustment=is_readjustment,
                created_by=current_user.id,
                from_location_id=warehouse.id,
                to_location_id=None,
                from_emergency_bag_id=None,
                to_emergency_bag_id=None,
                stock_before=item.get_current_stock()
            )

            db.session.add(movement)

            # Utilizar la lógica central de egresos
            ok, error = _apply_egreso_from_bodega(movement)

            if not ok:
                return fail(error)

            db.session.flush()

        # 5. Confirmar toda la operación una sola vez
        db.session.commit()

        movement_type_text = (
            'Reajuste de egreso'
            if is_readjustment
            else 'Egreso por lotes'
        )

        return jsonify({
            'success': True,
            'message': (
                f'{movement_type_text} creado exitosamente. '
                f'Códigos: {", ".join(codes)}'
            ),
            'movement_codes': codes
        })

    except IntegrityError:
        return fail(
            'Conflicto al registrar el egreso. '
            'Verifique los movimientos antes de reintentar.',
            409
        )

    except (ValueError, KeyError, TypeError) as e:
        return fail(f'Datos inválidos: {str(e)}')

    except Exception as e:
        return fail(
            f'Error al registrar egreso por lotes: {str(e)}',
            500
        )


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

# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/descargos')
@login_required
def descargos():
    """Gestión de descargos y cierres administrativos históricos."""

    import re

    from models.medical_attention import (
        MedicalAttention,
        MedicalAttentionOutOfInventory
    )

    historical_markers = (
        '[CIERRE_HISTORICO_ADMIN]',
        '[CIERRE_HISTORICO_LOCAL]'
    )

    def is_historically_closed(record):
        notes = record.notes or ''

        return any(
            marker in notes
            for marker in historical_markers
        )

    status_filter = request.args.get(
        'status', 'pendientes'
    )

    completed_attentions = (
        MedicalAttention.query
        .filter(
            MedicalAttention.status.ilike('VERIFICADO')
        )
        .order_by(
            MedicalAttention.end_datetime.desc()
        )
        .all()
    )

    attentions_with_items = []

    for attention in completed_attentions:

        total_items = 0
        discharged_items = 0
        review_items = 0
        historical_closed = 0

        formula_relations = {
            relation.id: relation
            for relation in attention.attention_formulas
        }

        identified_kits = set()

        # 1. Revisar consumos de inventario
        for record in attention.attention_inventory:

            notes = record.notes or ''

            requires_review = not record.inventory_item

            if 'Kit:' in notes:

                kit_match = re.search(
                    r'; Kit Relation ID:\s*(\d+);',
                    notes
                )

                if not kit_match:
                    requires_review = True

                else:
                    kit_relation_id = int(
                        kit_match.group(1)
                    )

                    if kit_relation_id not in formula_relations:
                        requires_review = True
                    else:
                        identified_kits.add(
                            kit_relation_id
                        )

            # Resolver registros históricos
            if requires_review:

                if (
                    record.is_discharged
                    and is_historically_closed(record)
                ):
                    historical_closed += 1
                else:
                    review_items += 1

                continue

            total_items += 1

            if record.is_discharged:
                discharged_items += 1

        # 2. Identificar componentes externos
        external_records = (
            MedicalAttentionOutOfInventory.query
            .filter_by(
                medical_attention_id=attention.id
            )
            .all()
        )

        for record in external_records:

            notes = record.notes or ''

            if not notes.startswith(
                'Kit - Fuera del inventario:'
            ):
                continue

            kit_match = re.search(
                r'; Kit Relation ID:\s*(\d+);',
                notes
            )

            if kit_match:

                kit_relation_id = int(
                    kit_match.group(1)
                )

                if kit_relation_id in formula_relations:
                    identified_kits.add(
                        kit_relation_id
                    )

        # 3. Revisar fórmulas históricas
        for relation_id, relation in formula_relations.items():

            if relation_id in identified_kits:
                continue

            if is_historically_closed(relation):
                historical_closed += 1
            else:
                review_items += 1

        # 4. Calcular pendientes
        pending_items = total_items - discharged_items

        if (
            total_items == 0
            and review_items == 0
            and historical_closed == 0
            and not formula_relations
        ):
            continue

        # 5. Preparar información para la vista
        attention.total_items = total_items
        attention.discharged_items = discharged_items
        attention.pending_items = pending_items
        attention.review_items = review_items
        attention.historical_closed = historical_closed

        attention.has_pending_discharge = (
            pending_items > 0
            or review_items > 0
        )

        attention.has_review_items = (
            review_items > 0
        )

        # 6. Aplicar filtros
        if status_filter == 'pendientes':

            if attention.has_pending_discharge:
                attentions_with_items.append(attention)

        elif status_filter == 'completadas':

            if not attention.has_pending_discharge:
                attentions_with_items.append(attention)

        else:
            attentions_with_items.append(attention)

    # 7. Renderizar listado
    template = render_template(
        'inventory/descargos.html',
        attentions=attentions_with_items,
        status_filter=status_filter
    )

    return html_response_no_cache(template)


# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route('/descargos/<int:attention_id>')
@login_required
def descargos_detail(attention_id):
    """Detalle de descargos basado en consumos reales."""

    import re

    from models.medical_attention import (
        MedicalAttention,
        MedicalAttentionInventory,
        MedicalAttentionFormula,
        MedicalAttentionOutOfInventory
    )

    attention = MedicalAttention.query.get_or_404(attention_id)

    # 1. Validar estado de la atención
    if (attention.status or '').upper() != 'VERIFICADO':

        flash(
            'Solo se pueden gestionar descargos '
            'de atenciones verificadas',
            'error'
        )

        return redirect(
            url_for('inventory_movements.descargos')
        )

    inventory_items = []
    formula_items = []
    historical_items = []
    historical_kits = []
    kit_summaries = []

    # 2. Obtener relaciones de kits de la atención
    formula_relations = {
        relation.id: relation
        for relation in attention.attention_formulas
    }

    # 3. Obtener consumos reales registrados
    consumption_records = (
        MedicalAttentionInventory.query
        .filter_by(medical_attention_id=attention.id)
        .order_by(MedicalAttentionInventory.id)
        .all()
    )

    # 4. Obtener movimientos de aprobación
    discharge_movements = (
        InventoryMovement.query
        .filter_by(
            medical_attention_id=attention.id,
            movement_type='egreso'
        )
        .order_by(InventoryMovement.id.desc())
        .all()
    )

    movements_by_relation = {}

    for movement in discharge_movements:

        match = re.search(
            r'Inventory Relation ID:\s*(\d+)\s*$',
            movement.notes or ''
        )

        if match:

            relation_id = int(match.group(1))

            movements_by_relation.setdefault(
                relation_id,
                movement
            )

    # 5. Separar consumos individuales y componentes de kits
    for record in consumption_records:

        notes = record.notes or ''

        if not record.inventory_item:

            historical_items.append({
                'record_id': record.id,
                'message': 'Producto de inventario no encontrado.'
            })

            continue

        # Asociar únicamente el movimiento de este consumo
        movement = movements_by_relation.get(record.id)

        if (
            movement
            and movement.inventory_item_id
            != record.inventory_item_id
        ):
            movement = None

        record.discharge_movement = (
            movement if record.is_discharged else None
        )

        origin_match = re.search(
            r'(?:^|;\s*)Movimiento ID:\s*(\d+)\s*$',
            notes
        )

        record.has_traceability = bool(origin_match)

        # 6. Identificar componentes de kits
        if 'Kit:' in notes:

            kit_match = re.search(
                r'; Kit Relation ID:\s*(\d+);',
                notes
            )

            if not kit_match:

                historical_items.append({
                    'record_id': record.id,
                    'message': (
                        f'{record.inventory_item.name}: '
                        'componente histórico sin relación de kit.'
                    )
                })

                continue

            kit_relation_id = int(kit_match.group(1))

            kit_relation = formula_relations.get(
                kit_relation_id
            )

            if not kit_relation:

                historical_items.append({
                    'record_id': record.id,
                    'message': (
                        f'{record.inventory_item.name}: '
                        'relación de kit no encontrada.'
                    )
                })

                continue

            formula_name = (
                kit_relation.formula.name
                if kit_relation.formula
                else f'Kit ID {kit_relation_id}'
            )

            formula_items.append({
                'record_id': record.id,
                'formula_name': formula_name,
                'formula_relation_id': kit_relation_id,
                'item': record.inventory_item,
                'item_id': record.inventory_item_id,
                'quantity': record.quantity,
                'unit_price': record.unit_price or 0,
                'total_price': record.total_price or 0,
                'is_discharged': bool(record.is_discharged),
                'discharge_movement': record.discharge_movement,
                'has_traceability': record.has_traceability,
                'notes': notes
            })

        else:

            # Consumo individual
            inventory_items.append(record)

    # 7. Obtener productos externos
    external_records = (
        MedicalAttentionOutOfInventory.query
        .filter_by(medical_attention_id=attention.id)
        .all()
    )

    external_by_kit = {}

    for record in external_records:

        notes = record.notes or ''

        if not notes.startswith('Kit - Fuera del inventario:'):
            continue

        match = re.search(
            r'; Kit Relation ID:\s*(\d+);',
            notes
        )

        if match:

            relation_id = int(match.group(1))

            external_by_kit.setdefault(
                relation_id,
                []
            ).append(record)

    # 8. Generar resumen de cada kit
    for relation_id, relation in formula_relations.items():

        components = [
            item
            for item in formula_items
            if item['formula_relation_id'] == relation_id
        ]

        external_components = external_by_kit.get(
            relation_id,
            []
        )

        formula_name = (
            relation.formula.name
            if relation.formula
            else f'Kit ID {relation_id}'
        )

        # Detectar kits históricos sin consumos identificados
        if not components and not external_components:

            historical_kits.append({
                'formula_relation_id': relation_id,
                'formula_name': formula_name,
                'message': 'Kit histórico sin trazabilidad suficiente.'
            })

            continue

        pending_components = [
            item
            for item in components
            if not item['is_discharged']
        ]

        approved_components = [
            item
            for item in components
            if item['is_discharged']
        ]

        kit_summaries.append({
            'formula_relation_id': relation_id,
            'formula_name': formula_name,
            'components': components,
            'total_components': len(components),
            'pending_components': len(pending_components),
            'approved_components': len(approved_components),
            'external_components': len(external_components),
            'is_discharged': not pending_components,
            'can_approve': (
                bool(pending_components)
                and all(
                    item['has_traceability']
                    for item in pending_components
                )
            )
        })

    # 9. Ordenar pendientes primero
    inventory_items.sort(
        key=lambda item: (
            bool(item.is_discharged),
            item.id
        )
    )

    formula_items.sort(
        key=lambda item: (
            item['is_discharged'],
            item['formula_relation_id'],
            item['record_id']
        )
    )

    kit_summaries.sort(
        key=lambda kit: (
            kit['is_discharged'],
            kit['formula_relation_id']
        )
    )

    # 10. Calcular resumen sin duplicar consumos
    total_items = len(inventory_items) + len(formula_items)

    total_approved = (
        sum(
            1 for item in inventory_items
            if item.is_discharged
        )
        +
        sum(
            1 for item in formula_items
            if item['is_discharged']
        )
    )

    total_pending = total_items - total_approved

    total_review = (
        len(historical_items)
        + len(historical_kits)
    )

    # 11. Renderizar pantalla
    template = render_template(
        'inventory/descargos_detail.html',
        attention=attention,
        inventory_items=inventory_items,
        formula_items=formula_items,
        kit_summaries=kit_summaries,
        historical_items=historical_items,
        historical_kits=historical_kits,
        total_items=total_items,
        total_approved=total_approved,
        total_pending=total_pending,
        total_review=total_review
    )

    return html_response_no_cache(template)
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

# Alejandro Duque - 03/12/2026
def _approve_consumed_inventory(attention, inventory_record, movement_code):
    import re

    if inventory_record.is_discharged:
        raise ValueError('El consumo ya está aprobado.')

    if inventory_record.quantity <= 0:
        raise ValueError('Cantidad de consumo inválida.')

    match = re.search(
        r'(?:^|;\s*)Movimiento ID:\s*(\d+)\s*$',
        inventory_record.notes or ''
    )

    if not match:
        raise ValueError(
            f'Consumo ID {inventory_record.id}: '
            'registro histórico sin movimiento de origen identificado.'
        )

    original_movement = InventoryMovement.query.filter_by(
        id=int(match.group(1)),
        inventory_item_id=inventory_record.inventory_item_id,
        medical_attention_id=attention.id,
        movement_type='transferencia'
    ).with_for_update().first()

    if not original_movement:
        raise ValueError('No se encontró el movimiento original.')

    original_notes = original_movement.notes or ''

    if (
        not original_notes.startswith('[TRANSFERENCIA MALETA->ATENCIÓN]')
        or not original_notes.endswith(
            f'Inventory Relation ID: {inventory_record.id}'
        )
        or original_movement.quantity != inventory_record.quantity
        or not original_movement.from_emergency_bag_id
    ):
        raise ValueError('El movimiento original no coincide con el consumo.')

    existing_discharge = InventoryMovement.query.filter(
        InventoryMovement.medical_attention_id == attention.id,
        InventoryMovement.inventory_item_id == inventory_record.inventory_item_id,
        InventoryMovement.movement_type == 'egreso',
        InventoryMovement.notes.endswith(
            f'Inventory Relation ID: {inventory_record.id}'
        )
    ).first()

    if existing_discharge:
        raise ValueError('Ya existe un movimiento de aprobación.')

    now = get_local_time_naive()

    movement = InventoryMovement(
        movement_code=movement_code,
        inventory_item_id=inventory_record.inventory_item_id,
        medical_attention_id=attention.id,
        movement_type='egreso',
        quantity=inventory_record.quantity,
        unit_price=inventory_record.unit_price or 0,
        batch_number=original_movement.batch_number,
        manufacturer=original_movement.manufacturer,
        expiry_date=original_movement.expiry_date,
        provider=original_movement.provider,
        provider_contact=original_movement.provider_contact,
        notes=(
            '[APROBACIÓN DE CONSUMO - SIN AFECTACIÓN DE STOCK] '
            f'Movimiento original ID: {original_movement.id}'
            f' | Inventory Relation ID: {inventory_record.id}'
        ),
        movement_date=now,
        created_by=current_user.id,
        from_emergency_bag_id=original_movement.from_emergency_bag_id
    )

    db.session.add(movement)

    inventory_record.is_discharged = True
    inventory_record.discharged_at = now
    inventory_record.discharged_by = current_user.id

    db.session.flush()

    return movement


# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route(
    '/descargos/approve-inventory/<int:item_id>',
    methods=['POST']
)
@login_required
def approve_inventory_discharge(item_id):
    from models.medical_attention import MedicalAttentionInventory

    try:
        if not hasattr(current_user, 'has_permission') or not (
            current_user.has_permission('inventory', 'create')
            or current_user.has_permission('inventory', 'update')
        ):
            return json_response_no_cache({
                'success': False,
                'message': 'No tienes permisos para aprobar descargos.'
            }, 403)

        data = request.get_json(silent=True) or {}
        attention_id = data.get('attention_id')

        attention = MedicalAttention.query.filter_by(
            id=attention_id
        ).populate_existing().with_for_update().first()

        if not attention:
            return json_response_no_cache({
                'success': False,
                'message': 'Atención médica no encontrada.'
            }, 404)

        if (attention.status or '').upper() != 'VERIFICADO':
            return json_response_no_cache({
                'success': False,
                'message': 'Solo se pueden aprobar atenciones verificadas.'
            }, 400)

        inventory_record = MedicalAttentionInventory.query.filter_by(
            id=item_id,
            medical_attention_id=attention.id
        ).populate_existing().with_for_update().first()

        if not inventory_record:
            return json_response_no_cache({
                'success': False,
                'message': 'Consumo no encontrado.'
            }, 404)

        if inventory_record.is_discharged:
            return json_response_no_cache({
                'success': False,
                'message': 'El consumo ya está aprobado.'
            }, 409)

        codes = _get_next_movement_codes_with_lock(1)

        if not codes:
            db.session.rollback()
            return json_response_no_cache({
                'success': False,
                'message': 'No se pudo reservar código de movimiento.'
            }, 503)

        movement = _approve_consumed_inventory(
            attention,
            inventory_record,
            codes[0]
        )

        movement_code = movement.movement_code

        db.session.commit()

        return json_response_no_cache({
            'success': True,
            'message': (
                'Consumo aprobado sin modificar existencias. '
                f'Movimiento: {movement_code}'
            )
        })

    except ValueError as e:
        db.session.rollback()

        return json_response_no_cache({
            'success': False,
            'message': str(e)
        }, 409)

    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al aprobar consumo')

        return json_response_no_cache({
            'success': False,
            'message': 'Error al aprobar el consumo.'
        }, 500)

    
# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route(
    '/descargos/approve-formula/<int:item_id>',
    methods=['POST']
)
@login_required
def approve_formula_discharge(item_id):

    from models.medical_attention import (
        MedicalAttentionFormula,
        MedicalAttentionInventory,
        MedicalAttentionOutOfInventory
    )

    def fail(message, status=409):
        db.session.rollback()

        return json_response_no_cache({
            'success': False,
            'message': message
        }, status)

    try:

        # 1. Validar permisos
        if not hasattr(current_user, 'has_permission') or not (
            current_user.has_permission('inventory', 'create')
            or current_user.has_permission('inventory', 'update')
        ):
            return fail(
                'No tienes permisos para aprobar descargos.',
                403
            )

        # 2. Identificar relación del kit
        kit = MedicalAttentionFormula.query.get(item_id)

        if not kit:
            return fail(
                'Kit no encontrado.',
                404
            )

        attention_id = kit.medical_attention_id

        # 3. Bloquear atención médica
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

        # 4. Validar estado de la atención
        if (attention.status or '').upper() != 'VERIFICADO':
            return fail(
                'Solo se pueden aprobar atenciones verificadas.',
                400
            )

        # 5. Bloquear relación del kit
        kit = (
            MedicalAttentionFormula.query
            .filter_by(
                id=item_id,
                medical_attention_id=attention.id
            )
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not kit:
            return fail(
                'El kit ya no se encuentra en la atención.',
                404
            )

        marker = f'; Kit Relation ID: {kit.id};'

        # 6. Obtener componentes realmente consumidos
        kit_records = (
            MedicalAttentionInventory.query
            .filter(
                MedicalAttentionInventory.medical_attention_id == attention.id,
                MedicalAttentionInventory.notes.startswith('Kit:'),
                MedicalAttentionInventory.notes.contains(marker)
            )
            .order_by(MedicalAttentionInventory.id)
            .populate_existing()
            .with_for_update()
            .all()
        )

        # 7. Identificar componentes externos
        external_count = (
            MedicalAttentionOutOfInventory.query
            .filter(
                MedicalAttentionOutOfInventory.medical_attention_id == attention.id,
                MedicalAttentionOutOfInventory.notes.startswith(
                    'Kit - Fuera del inventario:'
                ),
                MedicalAttentionOutOfInventory.notes.contains(marker)
            )
            .count()
        )

        # 8. Validar trazabilidad
        if not kit_records and not external_count:
            return fail(
                'El kit no tiene consumos identificados. '
                'Los registros históricos requieren revisión manual.'
            )

        # 9. Obtener únicamente consumos pendientes
        pending_records = [
            record
            for record in kit_records
            if not record.is_discharged
        ]

        if not pending_records:

            db.session.rollback()

            return json_response_no_cache({
                'success': True,
                'message': (
                    'El kit no tiene consumos de inventario '
                    'pendientes de aprobación.'
                ),
                'movements_created': 0,
                'formula_relation_id': item_id
            })

        # 10. Reservar códigos de movimientos
        codes = _get_next_movement_codes_with_lock(
            len(pending_records)
        )

        if not codes or len(codes) != len(pending_records):
            return fail(
                'No se pudieron reservar los códigos.',
                503
            )

        movements_created = 0

        # 11. Aprobar componentes sin descontar stock
        for index, inventory_record in enumerate(pending_records):

            _approve_consumed_inventory(
                attention,
                inventory_record,
                codes[index]
            )

            movements_created += 1

        # 12. Confirmar toda la aprobación
        db.session.flush()
        db.session.commit()

        return json_response_no_cache({
            'success': True,
            'message': (
                f'Kit aprobado correctamente. '
                f'Se aprobaron {movements_created} consumos '
                'sin modificar existencias.'
            ),
            'movements_created': movements_created,
            'formula_relation_id': item_id
        })

    except ValueError as e:

        return fail(str(e))

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            f'Error al aprobar kit ID {item_id}'
        )

        return json_response_no_cache({
            'success': False,
            'message': 'Error al aprobar los consumos del kit.'
        }, 500)


# Alejandro Duque - 03/12/2026
@inventory_movements_bp.route(
    '/descargos/approve-all/<int:attention_id>',
    methods=['POST']
)

# Alejandro Duque - 03/12/2026
@login_required
def approve_all_discharges(attention_id):

    from models.medical_attention import (
        MedicalAttentionInventory,
        MedicalAttentionOutOfInventory
    )

    try:

        # 1. Validar permisos
        if not hasattr(current_user, 'has_permission') or not (
            current_user.has_permission('inventory', 'create')
            or current_user.has_permission('inventory', 'update')
        ):
            return json_response_no_cache({
                'success': False,
                'message': 'No tienes permisos para aprobar descargos.'
            }, 403)

        # 2. Bloquear atención médica
        attention = (
            MedicalAttention.query
            .filter_by(id=attention_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

        if not attention:
            return json_response_no_cache({
                'success': False,
                'message': 'Atención médica no encontrada.'
            }, 404)

        # 3. Validar estado
        if (attention.status or '').upper() != 'VERIFICADO':
            return json_response_no_cache({
                'success': False,
                'message': 'Solo se pueden aprobar atenciones verificadas.'
            }, 400)

        # 4. Obtener consumos pendientes
        # Incluye medicamentos individuales y componentes de kits.
        pending_records = (
            MedicalAttentionInventory.query
            .filter_by(
                medical_attention_id=attention.id,
                is_discharged=False
            )
            .order_by(MedicalAttentionInventory.id)
            .populate_existing()
            .with_for_update()
            .all()
        )

        movements_created = 0
        errors = []

        # 5. Aprobar consumos pendientes
        if pending_records:

            codes = _get_next_movement_codes_with_lock(
                len(pending_records)
            )

            if not codes or len(codes) != len(pending_records):

                db.session.rollback()

                return json_response_no_cache({
                    'success': False,
                    'message': 'No se pudieron reservar los códigos.'
                }, 503)

            for index, inventory_record in enumerate(pending_records):

                try:

                    _approve_consumed_inventory(
                        attention,
                        inventory_record,
                        codes[index]
                    )

                    movements_created += 1

                except ValueError as e:

                    errors.append(
                        f'Consumo ID {inventory_record.id}: {str(e)}'
                    )

        # 6. Verificar componentes de cada kit
        for kit in attention.attention_formulas:

            marker = f'; Kit Relation ID: {kit.id};'

            kit_records = (
                MedicalAttentionInventory.query
                .filter(
                    MedicalAttentionInventory.medical_attention_id == attention.id,
                    MedicalAttentionInventory.notes.startswith('Kit:'),
                    MedicalAttentionInventory.notes.contains(marker)
                )
                .all()
            )

            external_count = (
                MedicalAttentionOutOfInventory.query
                .filter(
                    MedicalAttentionOutOfInventory.medical_attention_id == attention.id,
                    MedicalAttentionOutOfInventory.notes.startswith(
                        'Kit - Fuera del inventario:'
                    ),
                    MedicalAttentionOutOfInventory.notes.contains(marker)
                )
                .count()
            )

            # Detectar kits históricos
            if not kit_records and not external_count:

                errors.append(
                    f'Kit ID {kit.id}: registro histórico '
                    'sin trazabilidad suficiente.'
                )

                continue

            # Verificar consumos pendientes del kit
            if any(
                not record.is_discharged
                for record in kit_records
            ):
                errors.append(
                    f'Kit ID {kit.id}: contiene consumos pendientes.'
                )

        # 7. Confirmar aprobaciones válidas
        db.session.flush()
        db.session.commit()

        message = (
            f'Se aprobaron {movements_created} consumos '
            'sin modificar existencias.'
        )

        if errors:
            message += (
                ' Existen registros pendientes de revisión.'
            )

        return json_response_no_cache({
            'success': not errors,
            'message': message,
            'movements_created': movements_created,
            'errors': errors
        })

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            f'Error en aprobación masiva de atención {attention_id}'
        )

        return json_response_no_cache({
            'success': False,
            'message': 'Error al aprobar los consumos.'
        }, 500)