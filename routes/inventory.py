"""
Rutas de Inventario para GUESTMEDICAL
Gestión de bodega, ítems médicos y maletas de emergencia
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, make_response, Response
from flask_login import login_required, current_user
from extensions import db, require_permission
from utils.realtime_updates import json_response_no_cache, html_response_no_cache, redirect_no_cache, url_with_cache_bust
from models.inventory import InventoryItem, InventoryMovement, EmergencyBag, EmergencyBagItem, _normalize_manufacturer_upper
from models.catalog_admin import CatalogAdmin
from models.location import LocationStock, Location
from models.medical_attention import MedicalAttentionInventory, MedicalAttention
from sqlalchemy import or_, and_, func, inspect as sqla_inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import joinedload, load_only
from sqlalchemy import case
from datetime import datetime, timedelta, date
import pytz
import json
import io
from collections import Counter, defaultdict
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib.enums import TA_CENTER, TA_LEFT

inventory_bp = Blueprint('inventory', __name__, url_prefix='/inventory')


def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')


def normalize_batch_for_save(batch):
    """Normalizar lote para guardar en location_stock o emergency_bag_items (mayúsculas).
    Así bodega (location_stock) y maletas (emergency_bag_items) usan el mismo criterio."""
    if batch is None or not str(batch).strip():
        return None
    s = str(batch).strip().upper()
    if s in ('', 'SIN_LOTE', 'SIN LOTE'):
        return None
    return s

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

def get_active_categories():
    """Obtener categorías activas desde catalog_admin"""
    return CatalogAdmin.query.filter_by(
        catalog_type='category', 
        is_active=True
    ).order_by(CatalogAdmin.name).all()

def get_all_categories():
    """Obtener todas las categorías desde catalog_admin (activas e inactivas)"""
    return CatalogAdmin.query.filter_by(
        catalog_type='category'
    ).order_by(CatalogAdmin.name).all()

def get_unique_subcategories():
    """Obtener subcategorías únicas de los ítems activos"""
    subcategories = db.session.query(InventoryItem.subcategory).filter(
        InventoryItem.is_active == True,
        InventoryItem.subcategory.isnot(None),
        InventoryItem.subcategory != ''
    ).distinct().order_by(InventoryItem.subcategory).all()
    
    return [sub[0] for sub in subcategories if sub[0]]


def get_or_create_location_for_bag(bag):
    """Una Location por maleta (emergency_bags). Solo usamos from/to_location_id: bodega=1, maletas=este id."""
    from utils.inventory_locations import get_or_create_location_for_bag as _get
    return _get(bag, created_by=current_user.id if current_user.is_authenticated else 1)


def get_bodega_stock_for_batch(item_id, batch_number, bodega_id=1, manufacturer=None):
    """Stock actual en bodega para ese ítem y lote.

    Sin fabricante: suma todas las filas LocationStock del lote (total real en bodega).
    Antes se filtraba solo manufacturer NULL y devolvía 0 si el stock estaba en una fila con
    fabricante — descuadraba bitácora/seguimiento y stock_before_bodega en devoluciones maleta→bodega.

    Con fabricante: solo filas de ese fabricante (p. ej. descuento puntual en una fila).
    """
    from models.inventory import _normalize_manufacturer_upper
    batch_norm = normalize_batch_for_save(batch_number)
    manufacturer_norm = _normalize_manufacturer_upper(manufacturer) if manufacturer is not None else None
    if manufacturer_norm and manufacturer_norm in ('SIN FABRICANTE', 'N/A', 'SIN ESPECIFICAR', 'NO ESPECIFICADO'):
        manufacturer_norm = None
    if batch_norm is not None:
        q = LocationStock.query.filter_by(
            location_id=bodega_id,
            inventory_item_id=item_id,
            batch_number=batch_norm
        )
    else:
        q = LocationStock.query.filter_by(
            location_id=bodega_id,
            inventory_item_id=item_id
        ).filter(
            or_(
                LocationStock.batch_number.is_(None),
                LocationStock.batch_number == ''
            )
        )
    if manufacturer_norm is not None:
        q = q.filter(func.upper(LocationStock.manufacturer) == manufacturer_norm)
    rows = q.all()
    return sum(r.current_stock for r in rows)


def get_bodega_stock_total(item_id, bodega_id=1):
    """Stock total en bodega para ese ítem (suma de todos los lotes). Para transferencias sin lote."""
    rows = LocationStock.query.filter_by(
        location_id=bodega_id,
        inventory_item_id=item_id
    ).all()
    return sum(r.current_stock for r in rows)


# Alejandro Duque - 01/12/2026
def add_devolucion_to_bodega(
    inventory_item_id,
    batch_number,
    quantity,
    bodega_id=1,
    expiry_date=None,
    manufacturer=None
):
    """Devolver existencias a bodega por producto, lote y fabricante."""

    if quantity <= 0:
        raise ValueError("La cantidad debe ser mayor a cero.")

    batch_norm = normalize_batch_for_save(batch_number)
    manufacturer_norm = _normalize_manufacturer_upper(manufacturer)

    query = LocationStock.query.filter_by(
        location_id=bodega_id,
        inventory_item_id=inventory_item_id
    )

    # Validar lote
    if batch_norm is not None:
        query = query.filter(
            func.upper(func.trim(LocationStock.batch_number)) == batch_norm
        )
    else:
        query = query.filter(
            or_(
                LocationStock.batch_number.is_(None),
                func.upper(func.trim(LocationStock.batch_number)).in_(
                    ['', 'SIN_LOTE', 'SIN LOTE']
                )
            )
        )

    # Validar fabricante
    if manufacturer_norm is not None:
        query = query.filter(
            func.upper(func.trim(LocationStock.manufacturer)) == manufacturer_norm
        )
    else:
        query = query.filter(
            or_(
                LocationStock.manufacturer.is_(None),
                func.trim(LocationStock.manufacturer) == ''
            )
        )

    # Validar vencimiento
    if expiry_date is not None:
        query = query.filter(
            LocationStock.expiry_date == expiry_date
        )

    existing = query.order_by(
        LocationStock.id.asc()
    ).with_for_update().all()

    if len(existing) > 1:
        raise ValueError(
            "Existen varios registros coincidentes en bodega."
        )

    if existing:
        stock = existing[0]
        stock.current_stock += quantity
        stock.updated_at = get_current_local_time()

    else:
        item = InventoryItem.query.get(inventory_item_id)

        if not item:
            raise ValueError("El producto no existe.")

        db.session.add(LocationStock(
            location_id=bodega_id,
            inventory_item_id=inventory_item_id,
            current_stock=quantity,
            minimum_stock=item.minimum_stock or 0,
            maximum_stock=item.maximum_stock or 1000,
            batch_number=batch_norm,
            manufacturer=manufacturer_norm,
            expiry_date=expiry_date,
            created_at=get_current_local_time(),
            updated_at=get_current_local_time()
        ))

    db.session.flush()

# Alejandro Duque - 01/12/2026
def subtract_transfer_from_bodega(
    inventory_item_id,
    batch_number,
    quantity,
    bodega_id=1,
    manufacturer=None
):
    """Descontar existencias de bodega por producto, lote y fabricante."""

    if quantity <= 0:
        return False

    batch_norm = normalize_batch_for_save(batch_number)
    manufacturer_norm = _normalize_manufacturer_upper(manufacturer)

    if manufacturer_norm in (
        'SIN FABRICANTE', 'N/A',
        'SIN ESPECIFICAR', 'NO ESPECIFICADO'
    ):
        manufacturer_norm = None

    query = LocationStock.query.filter_by(
        location_id=bodega_id,
        inventory_item_id=inventory_item_id
    )

    # Validar lote
    if batch_norm is not None:
        query = query.filter(
            func.upper(func.trim(LocationStock.batch_number)) == batch_norm
        )
    else:
        query = query.filter(
            or_(
                LocationStock.batch_number.is_(None),
                func.upper(func.trim(LocationStock.batch_number)).in_(
                    ['', 'SIN_LOTE', 'SIN LOTE']
                )
            )
        )

    # Validar fabricante
    if manufacturer_norm is not None:
        query = query.filter(
            func.upper(func.trim(LocationStock.manufacturer)) == manufacturer_norm
        )
    else:
        query = query.filter(
            or_(
                LocationStock.manufacturer.is_(None),
                func.upper(func.trim(LocationStock.manufacturer)).in_(
                    ['', 'SIN FABRICANTE', 'N/A',
                     'SIN ESPECIFICAR', 'NO ESPECIFICADO']
                )
            )
        )

    # Obtener y bloquear registros disponibles
    stocks = query.filter(
        LocationStock.current_stock > 0
    ).order_by(
        LocationStock.id.asc()
    ).with_for_update().all()

    total_available = sum(stock.current_stock for stock in stocks)

    if total_available < quantity:
        return False

    remaining = quantity

    # Descontar existencias
    for stock in stocks:
        if remaining == 0:
            break

        deduction = min(stock.current_stock, remaining)

        stock.current_stock -= deduction
        stock.updated_at = get_current_local_time()

        remaining -= deduction

    db.session.flush()

    return True


def _duplicate_lote_row_count_bodega_inv(item_id, batch_number, warehouse_id):
    """Número de filas en location_stocks (bodega) para el mismo ítem y lote (detectar duplicados)."""
    batch_norm = normalize_batch_for_save(batch_number)
    if not batch_norm:
        return 0
    return LocationStock.query.filter(
        LocationStock.location_id == warehouse_id,
        LocationStock.inventory_item_id == item_id,
        func.upper(LocationStock.batch_number) == batch_norm
    ).count()


@inventory_bp.route('/')
@login_required
@require_permission('inventory', 'view')
def index():
    """Dashboard de inventario"""
    try:
        # Contar ítems médicos activos
        medical_items_count = InventoryItem.query.filter_by(is_active=True).count()
        
        # Contar maletas de emergencia activas
        emergency_bags_count = EmergencyBag.query.filter_by(is_active=True).count()
        
        # Contar ítems con stock bajo
        low_stock_count = InventoryItem.query.filter(
            InventoryItem.is_active == True,
            InventoryItem.current_stock <= InventoryItem.minimum_stock
        ).count()
        
        # Contar movimientos de hoy
        today = get_current_local_time().date()
        today_movements_count = InventoryMovement.query.filter(
            db.func.date(InventoryMovement.created_at) == today
        ).count()
        
        # Obtener movimientos recientes (últimos 5) con información del ítem
        recent_movements = InventoryMovement.query.join(
            InventoryItem, InventoryMovement.inventory_item_id == InventoryItem.id
        ).order_by(
            InventoryMovement.created_at.desc()
        ).limit(5).all()
        
        # Obtener ítems con stock bajo para alertas
        low_stock_items = InventoryItem.query.filter(
            InventoryItem.is_active == True,
            InventoryItem.current_stock <= InventoryItem.minimum_stock
        ).limit(10).all()
        
        return render_template('inventory/index.html',
                             medical_items_count=medical_items_count,
                             emergency_bags_count=emergency_bags_count,
                             low_stock_count=low_stock_count,
                             today_movements_count=today_movements_count,
                             recent_movements=recent_movements,
                             low_stock_items=low_stock_items)
    
    except Exception as e:
        flash(f'Error al cargar el dashboard: {str(e)}', 'error')
        return render_template('inventory/index.html',
                             medical_items_count=0,
                             emergency_bags_count=0,
                             low_stock_count=0,
                             today_movements_count=0,
                             recent_movements=[],
                             low_stock_items=[])

@inventory_bp.route('/items')
@login_required
@require_permission('inventory', 'view')
def items():
    """Lista de ítems médicos con filtros y paginado"""
    try:
        # Obtener parámetros de filtro y paginado de la URL
        search = request.args.get('search', '').strip()
        category_filter = request.args.get('category', '')
        subcategory_filter = request.args.get('subcategory', '')
        status_filter = request.args.get('status', '')
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 500, type=int) or 500
        per_page = max(1, min(per_page, 500))
        
        # Validar parámetros de paginado
        if per_page not in [10, 20, 50, 100, 500]:
            per_page = 500
        if page < 1:
            page = 1
        # Construir query base con join
        query = db.session.query(InventoryItem, CatalogAdmin).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        )
        
        # Aplicar filtros
        if search:
            query = query.filter(
                db.or_(
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search),
                    InventoryItem.description.contains(search),
                    CatalogAdmin.name.contains(search)
                )
            )
        
        if category_filter:
            try:
                category_id = int(category_filter)
                query = query.filter(CatalogAdmin.id == category_id)
            except ValueError:
                # Si no es un número válido, ignorar el filtro
                pass
        
        if subcategory_filter:
            query = query.filter(InventoryItem.subcategory.ilike(f'%{subcategory_filter}%'))
        
        if status_filter:
            if status_filter == 'agotado':
                pass  # TODO: Implementar filtro de stock agotado con movimientos
            elif status_filter == 'bajo_stock':
                pass  # TODO: Implementar filtro de stock bajo con movimientos
            else:
                query = query.filter(InventoryItem.status == status_filter)
        
        # Contar total de resultados para paginado
        total_items = query.count()
        total_pages = (total_items + per_page - 1) // per_page
        
        # Ajustar página si excede el total
        if page > total_pages and total_pages > 0:
            page = total_pages
        
        # Aplicar paginado
        offset = (page - 1) * per_page
        items = query.order_by(InventoryItem.name).offset(offset).limit(per_page).all()


        # Preparar datos para la plantilla - pasar objetos directamente
        items_data = []
        for item, category in items:
            # Agregar información de categoría al objeto item
            item.category_name = category.name
            item.category_code = category.code
            # Stock real: suma en bodega + maletas (fuente única de verdad)
            stock_by_loc = item.get_stock_by_location()
            item.real_stock = (stock_by_loc.get('total_stock', 0) or 0) if isinstance(stock_by_loc, dict) else 0
            item.total_bodega = (stock_by_loc.get('stock_bodega', 0) or 0) if isinstance(stock_by_loc, dict) else 0
            items_data.append(item)
        
        # Obtener todas las categorías y subcategorías para el filtro
        categories = get_active_categories()
        subcategories = get_unique_subcategories()
        
        # Información de paginado
        pagination_info = {
            'page': page,
            'per_page': per_page,
            'total_items': total_items,
            'total_pages': total_pages,
            'has_prev': page > 1,
            'has_next': page < total_pages,
            'prev_page': page - 1 if page > 1 else None,
            'next_page': page + 1 if page < total_pages else None,
            'start_item': (page - 1) * per_page + 1 if total_items > 0 else 0,
            'end_item': min(page * per_page, total_items)
        }


        return render_template('inventory/items.html', 
                             items=items_data, 
                             categories=categories,
                             subcategories=subcategories,
                             search=search,
                             category_filter=category_filter,
                             subcategory_filter=subcategory_filter,
                             status_filter=status_filter,
                             pagination=pagination_info)
    
    except Exception as e:
        print(f"ERROR en items(): {str(e)}")
        db.session.rollback()
        flash(f'Error al cargar los ítems: {str(e)}', 'error')
        
        # En caso de error, devolver datos básicos
        try:
            items_data = []
            categories = get_active_categories()
            subcategories = get_unique_subcategories()
            return render_template('inventory/items.html', 
                                 items=items_data, 
                                 categories=categories,
                                 subcategories=subcategories,
                                 search='',
                                 category_filter='',
                                 subcategory_filter='',
                                 status_filter='')
        except:
            return render_template('inventory/items.html', 
                                 items=[], 
                                 categories=[],
                                 subcategories=[],
                                 search='',
                                 category_filter='',
                                 subcategory_filter='',
                                 status_filter='')

@inventory_bp.route('/items/new', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'create')
def new_item():
    """Crear nuevo ítem médico"""
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name = request.form.get('name').strip()
            description = request.form.get('description')
            category_id = request.form.get('category')
            subcategory = request.form.get('subcategory')
            minimum_stock = int(request.form.get('minimum_stock', 0))
            maximum_stock = request.form.get('maximum_stock')
            unit_measure = request.form.get('unit_measure')
            sale_price = request.form.get('sale_price')
            location = request.form.get('location')
            status = request.form.get('status', 'abastecido')
            notes = request.form.get('notes')
            requires_prescription = request.form.get('requires_prescription') == 'on'
            
            # Validar que la categoría existe
            from models.catalog_admin import CatalogAdmin
            category = CatalogAdmin.query.filter_by(catalog_type='category', id=category_id).first()
            if not category:
                flash('Categoría no válida', 'error')
                return render_template('inventory/new_item.html')
            
            # Generar código automático basado en la categoría
            try:
                item_code = InventoryItem.generate_item_code(category.code)
            except Exception as e:
                # Si falla la generación automática, crear uno básico
                import random
                import time
                timestamp = str(int(time.time()))[-4:]
                random_num = str(random.randint(100, 999))
                item_code = f"{category.code}_{timestamp}{random_num}"
            
            # Crear nuevo ítem médico
            item = InventoryItem(
                item_code=item_code,
                name=name,
                description=description,
                category_id=category_id,
                subcategory=subcategory,
                minimum_stock=minimum_stock,
                maximum_stock=int(maximum_stock) if maximum_stock else None,
                unit_measure=unit_measure,
                sale_price=float(sale_price) if sale_price else None,
                location=location,
                status=status,
                notes=notes,
                requires_prescription=requires_prescription,
                created_by=current_user.id
            )
            
            db.session.add(item)
            db.session.commit()
            
            flash(f'Ítem médico creado exitosamente con código: {item_code}', 'success')
            return redirect(url_for('inventory.items'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear ítem: {str(e)}', 'error')
            return render_template('inventory/new_item.html')
    
    # Obtener categorías para el formulario
    from models.catalog_admin import CatalogAdmin
    categories = get_active_categories()
    return render_template('inventory/new_item.html', categories=categories)

def get_batch_location_details(item_id):
    """
    Obtener detalles de lotes por ubicación para un item específico.
    Retorna una lista de diccionarios, uno por cada lote, con la distribución por ubicaciones.
    """
    from collections import defaultdict
    
    # Normalizar batch_number para comparación (siempre mayúsculas para unificar "Lote1" y "lote1")
    def normalize_batch(batch):
        if batch is None or not batch or not str(batch).strip():
            return None
        batch_str = str(batch).strip().upper()
        if batch_str in ('SIN_LOTE', 'SIN LOTE', ''):
            return None
        return batch_str
    
    # Estructura para almacenar datos por lote
    # {batch_number: {maletas: {nombre_maleta: cantidad}, bodega: cantidad, por_egresar: cantidad}}
    # Todas las maletas y cajas se tratan igual, usando el nombre de la maleta como clave
    batch_data = defaultdict(lambda: {
        'maletas': defaultdict(int),  # Todas las maletas/cajas aquí con su nombre real
        'bodega': 0,
        'por_egresar': 0
    })
    
    # 1. Obtener stock en bodega desde LocationStock
    location_stocks = db.session.query(LocationStock, Location).join(
        Location, LocationStock.location_id == Location.id
    ).filter(
        LocationStock.inventory_item_id == item_id,
        LocationStock.current_stock > 0,
        Location.location_type == 'BODEGA',
        Location.is_active == True
    ).all()
    
    for stock, location in location_stocks:
        batch_key = normalize_batch(stock.batch_number)
        batch_data[batch_key]['bodega'] += stock.current_stock
    
    # 2. Obtener stock en maletas y cajas desde EmergencyBagItem
    bag_items = db.session.query(EmergencyBagItem, EmergencyBag).join(
        EmergencyBag, EmergencyBagItem.emergency_bag_id == EmergencyBag.id
    ).filter(
        EmergencyBagItem.inventory_item_id == item_id,
        EmergencyBagItem.quantity > 0,
        EmergencyBag.is_active == True
    ).all()
    
    for bag_item, bag in bag_items:
        batch_key = normalize_batch(bag_item.batch_number)
        # Todas las maletas se tratan igual, usando el nombre real de la maleta
        batch_data[batch_key]['maletas'][bag.name] += bag_item.quantity
    
    # 3. Items por egresar de atención médica: por (medical_attention_id, lote) sumar unidades asignadas
    #    menos unidades ya egresadas (varios registros por misma atención+ítem deben contar bien)
    def _batch_from_attention_notes(att_inv):
        batch_key = None
        if att_inv.notes:
            notes_str = att_inv.notes.strip()
            notes_lower = notes_str.lower()
            if ';' in notes_str and 'lote:' in notes_lower:
                batch_parts = notes_str.split(';')
                if batch_parts and 'lote:' in batch_parts[0].lower():
                    first_part = batch_parts[0].strip().split('Lote:', 1)
                    if len(first_part) > 1:
                        extracted_batch = first_part[1].strip().split()[0] if ' ' in first_part[1].strip() else first_part[1].strip()
                        batch_key = normalize_batch(extracted_batch)
            elif 'lote:' in notes_lower:
                parts = notes_str.split('Lote:', 1)
                if len(parts) > 1:
                    extracted_batch = parts[1].strip().split()[0] if ' ' in parts[1].strip() else parts[1].strip()
                    batch_key = normalize_batch(extracted_batch)
            elif notes_lower.startswith('lote '):
                extracted_batch = notes_str.split('Lote ', 1)[1].strip()
                if ':' in extracted_batch:
                    extracted_batch = extracted_batch.split(':')[0].strip()
                batch_key = normalize_batch(extracted_batch)
        return batch_key

    # Solo ítems pendientes de descargo (is_discharged=False) para "Por Egresar"
    attention_inventories = db.session.query(MedicalAttentionInventory).filter(
        MedicalAttentionInventory.inventory_item_id == item_id,
        MedicalAttentionInventory.is_discharged == False
    ).all()
    att_by_key = defaultdict(int)  # (medical_attention_id, batch_key) -> total quantity
    for att_inv in attention_inventories:
        batch_key = _batch_from_attention_notes(att_inv)
        att_by_key[(att_inv.medical_attention_id, batch_key)] += att_inv.quantity
    egreso_att = db.session.query(
        InventoryMovement.medical_attention_id,
        func.upper(func.coalesce(InventoryMovement.batch_number, '')).label('bk'),
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'egreso',
        InventoryMovement.medical_attention_id.isnot(None)
    ).group_by(InventoryMovement.medical_attention_id, func.upper(func.coalesce(InventoryMovement.batch_number, ''))).all()
    mov_att_by_key = {}
    for mid, bk, total in egreso_att:
        bkn = normalize_batch(bk) if bk else None
        mov_att_by_key[(mid, bkn)] = int(total or 0)
    for (att_id, batch_key), qty in att_by_key.items():
        covered = mov_att_by_key.get((att_id, batch_key), 0) or 0
        batch_data[batch_key]['por_egresar'] += max(0, qty - covered)

    # 4. Items por egresar de hospitalizaciones (tabla: hospitalization_inventory)
    #    "Por egresar" = solo suma de quantity con is_approved=0 por lote (no restar egresos:
    #    el egreso se crea al aprobar; si restamos egresos, un lote con 1 fila no aprobada
    #    y 1 egreso de otra aprobación anterior salía 0).
    from models.hospitalization import HospitalizationInventory
    hospitalization_inventories = db.session.query(HospitalizationInventory).filter(
        HospitalizationInventory.inventory_item_id == item_id,
        HospitalizationInventory.item_type.in_(['medication', 'inventory']),
        or_(
            HospitalizationInventory.is_approved == False,
            HospitalizationInventory.is_approved == 0,
            HospitalizationInventory.is_approved.is_(None)
        )
    ).all()
    for hosp_inv in hospitalization_inventories:
        batch_key = None
        if hosp_inv.batch_number:
            batch_key = normalize_batch(hosp_inv.batch_number)
        elif hosp_inv.notes:
            notes_str = (hosp_inv.notes or '').strip()
            notes_lower = notes_str.lower()
            if 'lote:' in notes_lower:
                parts = notes_str.split('Lote:', 1)
                if len(parts) > 1:
                    extracted_batch = parts[1].strip().split()[0] if ' ' in parts[1].strip() else parts[1].strip()
                    batch_key = normalize_batch(extracted_batch)
        if batch_key is not None:
            batch_data[batch_key]['por_egresar'] += int(hosp_inv.quantity or 0)
        else:
            batch_data[None]['por_egresar'] += int(hosp_inv.quantity or 0)
    
    # Convertir a lista de diccionarios para el template
    result = []
    for batch_key, data in batch_data.items():
        # Calcular total
        total = data['bodega'] + data['por_egresar'] + sum(data['maletas'].values())
        
        # Solo incluir lotes con total > 0
        if total > 0:
            # Obtener nombres de maletas ordenadas
            maletas_dict = dict(data['maletas'])
            
            result.append({
                'batch_number': batch_key if batch_key else 'SIN LOTE',
                'maletas': maletas_dict,
                'bodega': data['bodega'],
                'por_egresar': data['por_egresar'],
                'total': total
            })
    
    # Ordenar por batch_number (SIN LOTE al final)
    result.sort(key=lambda x: (x['batch_number'] == 'SIN LOTE', x['batch_number']))
    
    return result


def get_recalculate_stock_preview(item_id):
    """
    Análisis por lote para vista previa de recálculo de stock.
    Compara lo esperado (desde movimientos) vs lo actual (LocationStock + EmergencyBagItem).
    Detecta egresos sin from_location_id que restaban de bodega incorrectamente.
    Retorna: dict con batches (por lote), errors (movimientos problemáticos), summary.
    """
    from collections import defaultdict
    from models.hospitalization import HospitalizationInventory
    
    def _norm_batch(b):
        if b is None or not str(b).strip():
            return None
        s = str(b).strip().upper()
        if s in ('', 'SIN_LOTE', 'SIN LOTE'):
            return None
        return s
    
    warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
    maleta_location = Location.query.filter_by(location_type='MALETA_EMERGENCIA', is_active=True).first()
    warehouse_id = warehouse.id if warehouse else 1
    maleta_loc_id = maleta_location.id if maleta_location else None
    maleta_caja_locations = Location.query.filter(
        Location.location_type.in_(['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION']),
        Location.is_active == True
    ).all()
    maleta_caja_ids = {loc.id for loc in maleta_caja_locations}
    
    movements = InventoryMovement.query.filter_by(inventory_item_id=item_id).order_by(
        InventoryMovement.movement_date.asc(), InventoryMovement.created_at.asc()
    ).all()
    
    # Paso 1 (nueva lógica): por lote ingresos, transf bodega→maleta/caja, devol maleta/caja→bodega, egresos desde bodega
    batch_paso1 = defaultdict(lambda: {
        'ingresos': 0, 'num_ingresos': 0,
        'transf_bodega_maleta_caja': 0, 'num_transf_bodega_maleta_caja': 0,
        'devol_maleta_caja_bodega': 0, 'num_devol_maleta_caja_bodega': 0,
        'egreso_desde_bodega': 0, 'num_egreso_desde_bodega': 0
    })
    
    # Por lote: acumular desde movimientos (misma lógica que recalculate_location_stocks)
    # batch_key -> { bodega_delta, maletas_delta, egresos_sin_origen[], egresos_desde_bodega }
    batch_calc = defaultdict(lambda: {
        'ingresos_bodega': 0, 'devolucion_a_bodega': 0, 'transf_bodega_a_maleta': 0,
        'egreso_desde_bodega': 0, 'transf_a_maleta': 0, 'transf_maleta_a_hosp': 0,
        'devolucion_desde_maleta': 0, 'egreso_sin_origen': [], 'egreso_desde_maleta': 0,
        'num_ingresos': 0, 'num_transf_bodega_maleta': 0, 'num_transf_maleta_hosp': 0,
        'num_devolucion': 0, 'num_egreso_bodega': 0, 'num_egreso_maleta': 0
    })
    errors = []  # { movement_id, tipo, descripcion }
    
    for m in movements:
        batch_key = _norm_batch(m.batch_number)
        d = batch_calc[batch_key]
        p1 = batch_paso1[batch_key]
        qty = int(m.quantity) if m.quantity is not None else 0
        tipo = (m.movement_type or '').strip().lower()
        
        if tipo in ('ingreso', 'entrada'):
            # Paso 1: todos los ingresos del lote (suma por lote)
            p1['ingresos'] += qty
            p1['num_ingresos'] += 1
            to_id = m.to_location_id or warehouse_id
            if to_id == warehouse_id:
                d['ingresos_bodega'] += qty
                d['num_ingresos'] += 1
        
        elif tipo == 'transferencia':
            from_id = m.from_location_id
            to_id = m.to_location_id
            to_bag = getattr(m, 'to_emergency_bag_id', None)
            from_bag = getattr(m, 'from_emergency_bag_id', None)
            if from_id == warehouse_id and (to_id and to_id in maleta_caja_ids or to_bag):
                p1['transf_bodega_maleta_caja'] += qty
                p1['num_transf_bodega_maleta_caja'] += 1
            if (from_id and from_id in maleta_caja_ids or from_bag) and to_id == warehouse_id:
                p1['devol_maleta_caja_bodega'] += qty
                p1['num_devol_maleta_caja_bodega'] += 1
            if from_id == warehouse_id and to_bag:
                d['transf_bodega_a_maleta'] += qty
                d['num_transf_bodega_maleta'] += 1
            if from_id == warehouse_id and to_id == maleta_loc_id:
                d['transf_bodega_a_maleta'] += qty
                d['num_transf_bodega_maleta'] += 1
            if from_id == warehouse_id and to_id and to_id in maleta_caja_ids:
                d['transf_bodega_a_maleta'] += qty
                d['num_transf_bodega_maleta'] += 1
            if from_bag and (to_id is None or to_id != warehouse_id):
                d['transf_maleta_a_hosp'] += qty
                d['num_transf_maleta_hosp'] += 1
            if from_id == maleta_loc_id and (to_id is None or to_id != warehouse_id):
                d['transf_maleta_a_hosp'] += qty
                d['num_transf_maleta_hosp'] += 1
            if from_id and from_id in maleta_caja_ids and (to_id is None or to_id != warehouse_id):
                d['transf_maleta_a_hosp'] += qty
                d['num_transf_maleta_hosp'] += 1
            if from_bag and to_id == warehouse_id:
                d['devolucion_a_bodega'] += qty
                d['devolucion_desde_maleta'] += qty
                d['num_devolucion'] += 1
            if from_id == maleta_loc_id and to_id == warehouse_id:
                d['devolucion_a_bodega'] += qty
                d['devolucion_desde_maleta'] += qty
                d['num_devolucion'] += 1
            if from_id and from_id in maleta_caja_ids and to_id == warehouse_id:
                d['devolucion_a_bodega'] += qty
                d['devolucion_desde_maleta'] += qty
                d['num_devolucion'] += 1
            if to_bag and from_id == warehouse_id:
                d['transf_a_maleta'] += qty
            if to_id == maleta_loc_id and from_id == warehouse_id:
                d['transf_a_maleta'] += qty
            if to_id and to_id in maleta_caja_ids and from_id == warehouse_id:
                d['transf_a_maleta'] += qty
        
        elif tipo in ('egreso', 'consumo', 'vencimiento', 'perdida', 'salida'):
            from_id = m.from_location_id
            from_bag = getattr(m, 'from_emergency_bag_id', None)
            if from_id == warehouse_id:
                p1['egreso_desde_bodega'] += qty
                p1['num_egreso_desde_bodega'] += 1
            if from_id is None and not from_bag:
                d['egreso_sin_origen'].append({
                    'id': m.id, 'quantity': qty, 'notes': (m.notes or '')[:80],
                    'movement_date': m.movement_date.isoformat() if m.movement_date else None
                })
                errors.append({
                    'movement_id': m.id, 'tipo': 'egreso_sin_origen',
                    'descripcion': f"Egreso ID {m.id}: {qty} ud. sin ubicación origen (se restaba de bodega por error). Notes: {(m.notes or '')[:60]}"
                })
            elif from_id == warehouse_id:
                d['egreso_desde_bodega'] += qty
                d['num_egreso_bodega'] += 1
            elif from_bag or (maleta_loc_id and from_id == maleta_loc_id) or (from_id and from_id in maleta_caja_ids):
                d['egreso_desde_maleta'] += qty
                d['num_egreso_maleta'] += 1
    
    # Esperado: bodega = ingresos + devoluciones - transf a maleta - egresos desde bodega
    # Maletas = transf a maleta - transf maleta->hosp - devoluciones (EmergencyBagItem se actualiza con transferencias)
    batches_result = []
    # Solo mostrar lotes que tienen al menos un movimiento (evita fila "SIN LOTE" fantasma por LocationStock con batch null sin movimientos)
    all_batch_keys = set(batch_calc.keys())
    
    batches_paso1_list = []
    for batch_key in sorted(all_batch_keys, key=lambda x: (x is None or x == 'SIN_LOTE', x or '')):
        d = batch_calc[batch_key]
        p1 = batch_paso1[batch_key]
        expected_bodega = d['ingresos_bodega'] + d['devolucion_a_bodega'] - d['transf_bodega_a_maleta'] - d['egreso_desde_bodega']
        expected_maletas = d['transf_a_maleta'] - d['transf_maleta_a_hosp'] - d['devolucion_desde_maleta']
        
        # Actual bodega (LocationStock)
        q_bodega = db.session.query(db.func.coalesce(db.func.sum(LocationStock.current_stock), 0)).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            LocationStock.inventory_item_id == item_id,
            Location.location_type == 'BODEGA',
            Location.is_active == True
        )
        if batch_key:
            q_bodega = q_bodega.filter(db.func.upper(LocationStock.batch_number) == batch_key)
        else:
            q_bodega = q_bodega.filter(
                or_(LocationStock.batch_number.is_(None), LocationStock.batch_number == '', db.func.upper(LocationStock.batch_number).in_(['SIN_LOTE', 'SIN LOTE']))
            )
        current_bodega = q_bodega.scalar() or 0
        
        # Actual maletas (EmergencyBagItem) por lote
        q_bag = db.session.query(db.func.coalesce(db.func.sum(EmergencyBagItem.quantity), 0)).join(EmergencyBag).filter(
            EmergencyBagItem.inventory_item_id == item_id,
            EmergencyBag.is_active == True
        )
        if batch_key:
            q_bag = q_bag.filter(db.func.upper(EmergencyBagItem.batch_number) == batch_key)
        else:
            q_bag = q_bag.filter(
                or_(EmergencyBagItem.batch_number.is_(None), EmergencyBagItem.batch_number == '', db.func.upper(EmergencyBagItem.batch_number).in_(['SIN_LOTE', 'SIN LOTE']))
            )
        current_maletas = q_bag.scalar() or 0
        
        # Paso 1: cantidad en bodega según movimientos = ingresos - transf a maleta/caja + devol - egresos desde bodega
        cantidad_bodega_movimientos = p1['ingresos'] - p1['transf_bodega_maleta_caja'] + p1['devol_maleta_caja_bodega'] - p1['egreso_desde_bodega']
        diferencia_bodega = int(current_bodega) - cantidad_bodega_movimientos
        batches_paso1_list.append({
            'batch_number': batch_key if batch_key else 'SIN LOTE',
            'ingresos': p1['ingresos'],
            'num_ingresos': p1['num_ingresos'],
            'transf_bodega_maleta_caja': p1['transf_bodega_maleta_caja'],
            'num_transf_bodega_maleta_caja': p1['num_transf_bodega_maleta_caja'],
            'devol_maleta_caja_bodega': p1['devol_maleta_caja_bodega'],
            'num_devol_maleta_caja_bodega': p1['num_devol_maleta_caja_bodega'],
            'egreso_desde_bodega': p1['egreso_desde_bodega'],
            'num_egreso_desde_bodega': p1['num_egreso_desde_bodega'],
            'cantidad_bodega_movimientos': cantidad_bodega_movimientos,
            'actual_bodega': int(current_bodega),
            'diferencia_bodega': diferencia_bodega,
        })
        
        batches_result.append({
            'batch_number': batch_key if batch_key else 'SIN LOTE',
            'expected_bodega': expected_bodega,
            'current_bodega': int(current_bodega),
            'expected_maletas': expected_maletas,
            'current_maletas': int(current_maletas),
            'diff_bodega': int(current_bodega) - expected_bodega,
            'diff_maletas': int(current_maletas) - expected_maletas,
            'ingresos_bodega': d['ingresos_bodega'],
            'devolucion_a_bodega': d['devolucion_a_bodega'],
            'transf_bodega_a_maleta': d['transf_bodega_a_maleta'],
            'egreso_desde_bodega': d['egreso_desde_bodega'],
            'transf_a_maleta': d['transf_a_maleta'],
            'transf_maleta_a_hosp': d['transf_maleta_a_hosp'],
            'devolucion_desde_maleta': d['devolucion_desde_maleta'],
            'egreso_sin_origen': d['egreso_sin_origen'],
            'egreso_desde_maleta': d['egreso_desde_maleta'],
            'num_ingresos': d['num_ingresos'],
            'num_transf_bodega_maleta': d['num_transf_bodega_maleta'],
            'num_transf_maleta_hosp': d['num_transf_maleta_hosp'],
            'num_devolucion': d['num_devolucion'],
            'num_egreso_bodega': d['num_egreso_bodega'],
            'num_egreso_maleta': d['num_egreso_maleta'],
        })
    
    # Por egresar: solo pendientes (is_discharged=False atenciones, is_approved=False hosp)
    att_inv_list = db.session.query(MedicalAttentionInventory).filter(
        MedicalAttentionInventory.inventory_item_id == item_id,
        MedicalAttentionInventory.is_discharged == False
    ).all()
    att_by_key = defaultdict(int)
    for a in att_inv_list:
        bk = None
        if a.notes:
            ns, nl = a.notes.strip(), a.notes.strip().lower()
            if 'lote:' in nl:
                parts = ns.split('Lote:', 1)
                if len(parts) > 1:
                    bk = (parts[1].strip().split()[0] if ' ' in parts[1].strip() else parts[1].strip()).upper() or None
            elif nl.startswith('lote '):
                p = ns.split('Lote ', 1)[1].strip()
                bk = (p.split(':')[0].strip() if ':' in p else p).upper() or None
        att_by_key[(a.medical_attention_id, _norm_batch(bk))] += a.quantity
    egreso_att = db.session.query(
        InventoryMovement.medical_attention_id,
        func.upper(func.coalesce(InventoryMovement.batch_number, '')),
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'egreso',
        InventoryMovement.medical_attention_id.isnot(None)
    ).group_by(InventoryMovement.medical_attention_id, func.upper(func.coalesce(InventoryMovement.batch_number, ''))).all()
    mov_att = {}
    for mid, raw_bk, tot in egreso_att:
        bkn = _norm_batch(raw_bk) if raw_bk else None
        mov_att[(mid, bkn)] = int(tot or 0)
    por_egresar_atencion_sum = sum(max(0, qty - mov_att.get((aid, bk), 0)) for (aid, bk), qty in att_by_key.items())
    por_egresar_atencion_count = sum(1 for (aid, bk), qty in att_by_key.items() if (qty - mov_att.get((aid, bk), 0)) > 0)

    # Por egresar hospitalizaciones: tabla hospitalization_inventory (is_approved=0 o NULL)
    hosp_inv_list = db.session.query(HospitalizationInventory).filter(
        HospitalizationInventory.inventory_item_id == item_id,
        HospitalizationInventory.item_type.in_(['medication', 'inventory']),
        or_(
            HospitalizationInventory.is_approved == False,
            HospitalizationInventory.is_approved == 0,
            HospitalizationInventory.is_approved.is_(None)
        )
    ).all()
    hosp_by_key = defaultdict(int)
    for h in hosp_inv_list:
        bk = _norm_batch(h.batch_number) if h.batch_number else None
        if bk is None and h.notes and 'lote:' in h.notes.strip().lower():
            parts = h.notes.strip().split('Lote:', 1)
            if len(parts) > 1:
                bk = _norm_batch(parts[1].strip().split()[0] if ' ' in parts[1].strip() else parts[1].strip())
        hosp_by_key[(h.hospitalization_id, bk)] += int(h.quantity or 0)
    # Por egresar hospitalización = solo suma de no aprobados (no restar egresos, igual que get_batch_location_details)
    por_egresar_hosp_sum = sum(hosp_by_key.values())
    por_egresar_hosp_count = sum(1 for qty in hosp_by_key.values() if qty > 0)

    total_expected_bodega = sum(b['expected_bodega'] for b in batches_result)
    total_current_bodega = sum(b['current_bodega'] for b in batches_result)
    total_expected_maletas = sum(b['expected_maletas'] for b in batches_result)
    total_current_maletas = sum(b['current_maletas'] for b in batches_result)
    total_por_egresar = por_egresar_atencion_sum + por_egresar_hosp_sum
    # Total global (bodega + maletas + por egresar) para que cuadre con la tabla de detalle del ítem
    total_expected_all = total_expected_bodega + total_expected_maletas + total_por_egresar
    total_current_all = total_current_bodega + total_current_maletas + total_por_egresar
    # Habilitar botón "Aplicar recálculo" solo si hay al menos un lote con diferencia
    tiene_diferencia_bodega = any(b['diferencia_bodega'] != 0 for b in batches_paso1_list)

    return {
        'item_id': item_id,
        'warehouse_name': warehouse.name if warehouse else 'Bodega',
        'batches': batches_result,
        'batches_paso1': batches_paso1_list,
        'tiene_diferencia_bodega': tiene_diferencia_bodega,
        'maleta_caja_locations': [{'id': l.id, 'name': l.name, 'location_type': l.location_type} for l in maleta_caja_locations],
        'errors': errors,
        'por_egresar_atencion': por_egresar_atencion_sum,
        'por_egresar_hosp': por_egresar_hosp_sum,
        'por_egresar_atencion_count': por_egresar_atencion_count,
        'por_egresar_hosp_count': por_egresar_hosp_count,
        'total_por_egresar': total_por_egresar,
        'summary': {
            'total_expected_bodega': total_expected_bodega,
            'total_current_bodega': total_current_bodega,
            'total_expected_maletas': total_expected_maletas,
            'total_current_maletas': total_current_maletas,
            'diff_bodega': total_current_bodega - total_expected_bodega,
            'diff_maletas': total_current_maletas - total_expected_maletas,
            'total_por_egresar': total_por_egresar,
            'total_expected_all': total_expected_all,
            'total_current_all': total_current_all,
            'diff_total': total_current_all - total_expected_all,
        }
    }


@inventory_bp.route('/items/<int:item_id>/recalculate-stock-preview')
@login_required
@require_permission('inventory', 'edit')
def recalculate_stock_preview(item_id):
    """Vista previa del recálculo de stock por ubicación (por lote). Sin modificar BD."""
    item = InventoryItem.query.get_or_404(item_id)
    preview = get_recalculate_stock_preview(item_id)
    template = render_template(
        'inventory/recalculate_stock_preview.html',
        item=item,
        preview=preview
    )
    return html_response_no_cache(template)


# Nota corta para movimientos de reajuste automático (recálculo bodega)
NOTAS_REAJUSTE_AUTO = "Reajuste automático"


# Alejandro Duque - 01/12/2026
def sync_location_stock_from_movements_for_item(item_id):
    """Impedir que el historial sobrescriba las existencias actuales."""
    return False, (
        "Recálculo histórico deshabilitado. "
        "Las existencias deben corregirse mediante ajustes de inventario."
    )


# Alejandro Duque - 01/12/2026
def apply_bodega_recalculate_for_item(item_id, created_by_user_id):
    """Deshabilitar ajustes automáticos basados en movimientos históricos."""
    return 0, (
        "Reajuste automático deshabilitado. "
        "Debe realizarse una verificación física del inventario."
    )


@inventory_bp.route('/items/<int:item_id>/recalculate-stock-apply', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def recalculate_stock_apply(item_id):
    """
    Sincroniza location_stock con la cadena de movimientos existente.
    No crea ingresos ni egresos de ajuste.
    """
    item = InventoryItem.query.get_or_404(item_id)
    ok, err = sync_location_stock_from_movements_for_item(item_id)
    if err:
        flash(f'Error al sincronizar bodega: {err}', 'error')
    elif ok:
        flash(
            f'Stock en ubicaciones físicas actualizado para "{item.name}" según los movimientos '
            f'registrados. No se crearon movimientos nuevos.',
            'success',
        )
    url = url_with_cache_bust(url_for('inventory.recalculate_stock_preview', item_id=item_id))
    return redirect_no_cache(url)


def get_item_ids_with_bag_deactivation_movement():
    """Ítems que tienen al menos un movimiento de devolución por desactivación de maleta."""
    from sqlalchemy import distinct
    return [
        r[0] for r in db.session.query(distinct(InventoryMovement.inventory_item_id)).filter(
            InventoryMovement.notes.like('%DEVOLUCIÓN POR DESACTIVACIÓN DE MALETA%')
        ).all()
    ]


def get_items_with_bodega_inconsistencies(restrict_item_ids=None):
    """
    Retorna lista de ítems que tienen al menos un lote con diferencia entre
    cantidad en bodega (según movimientos) y actual en BD.
    Cada elemento: { item_id, name, item_code, batches_with_diff, total_diferencia_abs }

    restrict_item_ids: si se pasa, solo se evalúan esos IDs (p. ej. solo tocados por desactivación de maleta).
    """
    from sqlalchemy import distinct
    item_ids_movements = [r[0] for r in db.session.query(distinct(InventoryMovement.inventory_item_id)).all()]
    item_ids_stock = [r[0] for r in db.session.query(distinct(LocationStock.inventory_item_id)).join(
        Location, LocationStock.location_id == Location.id
    ).filter(Location.location_type == 'BODEGA', Location.is_active == True).all()]
    if restrict_item_ids is not None:
        pool = set(restrict_item_ids)
        item_ids_to_check = sorted(pool & (set(item_ids_movements) | set(item_ids_stock)))
    else:
        item_ids_to_check = sorted(set(item_ids_movements) | set(item_ids_stock))
    result = []
    for iid in item_ids_to_check:
        preview = get_recalculate_stock_preview(iid)
        if not preview.get('tiene_diferencia_bodega'):
            continue
        item = InventoryItem.query.get(iid)
        batches_with_diff = [b for b in preview.get('batches_paso1', []) if b.get('diferencia_bodega', 0) != 0]
        total_abs = sum(abs(b.get('diferencia_bodega', 0)) for b in batches_with_diff)
        result.append({
            'item_id': iid,
            'name': item.name if item else '',
            'item_code': item.item_code if item else '',
            'batches_with_diff': batches_with_diff,
            'total_diferencia_abs': total_abs,
        })
    return result


@inventory_bp.route('/bodega-conciliacion')
@login_required
@require_permission('inventory', 'edit')
def bodega_conciliacion():
    """
    Lista ítems cuya bodega (suma LocationStock) no coincide con la cantidad derivada de movimientos.
    La corrección solo reescribe location_stock desde movimientos existentes (sin ingresos/egresos nuevos).
    """
    solo_desactivacion = request.args.get('solo_desactivacion_maleta') == '1'
    restrict = get_item_ids_with_bag_deactivation_movement() if solo_desactivacion else None
    inconsistent = get_items_with_bodega_inconsistencies(restrict_item_ids=restrict)
    template = render_template(
        'inventory/bodega_conciliacion.html',
        inconsistent=inconsistent,
        total=len(inconsistent),
        solo_desactivacion_maleta=solo_desactivacion,
    )
    return html_response_no_cache(template)


@inventory_bp.route('/bodega-conciliacion/aplicar', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def bodega_conciliacion_apply():
    """
    Sincroniza location_stock desde movimientos para ítems descuadrados (sin crear ingresos/egresos).
    """
    solo_desactivacion = request.form.get('solo_desactivacion_maleta') == '1'
    restrict = get_item_ids_with_bag_deactivation_movement() if solo_desactivacion else None

    apply_all = request.form.get('apply_all') == '1'
    if apply_all:
        item_ids = [row['item_id'] for row in get_items_with_bodega_inconsistencies(restrict_item_ids=restrict)]
    else:
        raw = request.form.getlist('item_ids')
        item_ids = []
        for x in raw:
            try:
                item_ids.append(int(x))
            except (TypeError, ValueError):
                continue
        item_ids = sorted(set(item_ids))
        allowed = {row['item_id'] for row in get_items_with_bodega_inconsistencies(restrict_item_ids=restrict)}
        item_ids = [i for i in item_ids if i in allowed]

    if not item_ids:
        flash('No hay ítems seleccionados o no quedan diferencias que corregir.', 'warning')
        redir = url_for('inventory.bodega_conciliacion', solo_desactivacion_maleta=1) if solo_desactivacion else url_for('inventory.bodega_conciliacion')
        return redirect_no_cache(url_with_cache_bust(redir))

    ok_count = 0
    err_lines = []
    for iid in item_ids:
        sync_ok, err = sync_location_stock_from_movements_for_item(iid)
        if err or not sync_ok:
            err_lines.append(f'Ítem ID {iid}: {err or "error desconocido"}')
            continue
        ok_count += 1

    if ok_count:
        flash(
            f'Sincronización: {ok_count} ítem(s) actualizado(s) según movimientos existentes. '
            f'No se registraron ingresos ni egresos nuevos.',
            'success',
        )
    if err_lines:
        flash('Algunos ítems fallaron: ' + ' | '.join(err_lines[:5]) + ('…' if len(err_lines) > 5 else ''), 'error')
    elif not ok_count:
        flash('No se aplicó ningún cambio.', 'info')

    redir = url_for('inventory.bodega_conciliacion', solo_desactivacion_maleta=1) if solo_desactivacion else url_for('inventory.bodega_conciliacion')
    return redirect_no_cache(url_with_cache_bust(redir))


@inventory_bp.route('/items/<int:item_id>')
@login_required
@require_permission('inventory', 'view')
def show_item(item_id):
    """Ver detalles de un ítem médico"""
    item = InventoryItem.query.get_or_404(item_id)
    category = CatalogAdmin.query.filter_by(catalog_type='category', id=item.category_id).first() if item.category_id else None
    
    # Obtener datos de lotes por ubicación
    batch_location_details = get_batch_location_details(item_id)
    
    # Obtener TODAS las maletas activas para las columnas dinámicas (incluyendo cajas de hospitalización)
    # Ordenar por nombre para mantener consistencia
    all_bags = EmergencyBag.query.filter(
        EmergencyBag.is_active == True
    ).order_by(EmergencyBag.name).all()
    
    template = render_template('inventory/show_item.html', 
                         item=item, 
                         category=category,
                         batch_location_details=batch_location_details,
                         all_bags=all_bags)
    return html_response_no_cache(template)


@inventory_bp.route('/api/items/<int:item_id>/details')
@login_required
@require_permission('inventory', 'view')
def api_item_details(item_id):
    """API endpoint para obtener detalles actualizados de un item"""
    try:
        item = InventoryItem.query.get_or_404(item_id)
        category = CatalogAdmin.query.filter_by(catalog_type='category', id=item.category_id).first() if item.category_id else None
        
        # Obtener stock actual desde la columna current_stock (se actualiza con cada movimiento)
        current_stock = item.current_stock or 0
        
        # Obtener distribución por ubicaciones (retorna un diccionario)
        stock_info = item.get_stock_by_location()
        
        # Serializar distribución (stock_info es un diccionario)
        distribution = []
        total_stock = 0
        
        if stock_info and isinstance(stock_info, dict):
            # Obtener total_stock del diccionario
            total_stock = stock_info.get('total_stock', 0) or 0
            
            # Obtener distribución si existe
            stock_distribution = stock_info.get('distribution', [])
            if stock_distribution:
                for loc in stock_distribution:
                    # loc es siempre un diccionario según el modelo
                    if isinstance(loc, dict):
                        stock_value = loc.get('stock', 0) or 0
                        if stock_value > 0:  # Solo incluir ubicaciones con stock
                            distribution.append({
                                'location_name': loc.get('location_name', '') or '',
                                'location_code': loc.get('location_code', '') or '',
                                'location_type': loc.get('location_type', '') or '',
                                'stock': float(stock_value)
                            })
        
        # Obtener datos de lotes por ubicación
        batch_location_details = get_batch_location_details(item_id)
        
        # Obtener TODAS las maletas activas para las columnas dinámicas
        all_bags = EmergencyBag.query.filter(
            EmergencyBag.is_active == True
        ).order_by(EmergencyBag.name).all()
        
        # Serializar batch_location_details para JSON
        batch_details_serialized = []
        for batch_detail in batch_location_details:
            batch_details_serialized.append({
                'batch_number': batch_detail['batch_number'],
                'maletas': batch_detail['maletas'],
                'bodega': batch_detail['bodega'],
                'por_egresar': batch_detail['por_egresar'],
                'total': batch_detail['total']
            })
        
        # Serializar all_bags para JSON
        bags_serialized = [{'id': bag.id, 'name': bag.name} for bag in all_bags]
        
        return json_response_no_cache({
            'success': True,
            'item': {
                'id': item.id,
                'name': item.name,
                'item_code': item.item_code,
                'unit_measure': item.unit_measure,
                'current_stock': float(current_stock),
                'minimum_stock': float(item.minimum_stock) if item.minimum_stock else 0,
                'maximum_stock': float(item.maximum_stock) if item.maximum_stock else None,
                'sale_price': float(item.sale_price) if item.sale_price else None,
                'status': item.status,
                'is_active': item.is_active
            },
            'category': {
                'name': category.name if category else None
            },
            'stock_info': {
                'current_stock': float(current_stock),
                'total_stock': float(total_stock) if total_stock else 0,
                'distribution': distribution
            },
            'batch_location_details': batch_details_serialized,
            'all_bags': bags_serialized
        })
        
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        print(f"Error en api_item_details: {str(e)}")
        print(f"Traceback: {error_trace}")
        return jsonify({
            'success': False,
            'message': f'Error al obtener detalles del item: {str(e)}'
        }), 500

@inventory_bp.route('/items/<int:item_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'edit')
def edit_item(item_id):
    """Editar un ítem médico"""
    item = InventoryItem.query.get_or_404(item_id)
    
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name = request.form.get('name').strip()
            description = request.form.get('description')
            category_id = request.form.get('category')
            subcategory = request.form.get('subcategory')
            minimum_stock = int(request.form.get('minimum_stock', 0))
            maximum_stock = request.form.get('maximum_stock')
            unit_measure = request.form.get('unit_measure')
            sale_price = request.form.get('sale_price')
            location = request.form.get('location')
            status = request.form.get('status', 'abastecido')
            notes = request.form.get('notes')
            requires_prescription = request.form.get('requires_prescription') == 'on'
            
            # Validar que la categoría existe
            category = CatalogAdmin.query.filter_by(catalog_type='category', id=category_id).first()
            if not category:
                flash('Categoría no válida', 'error')
                return render_template('inventory/edit_item.html', item=item, categories=categories)
            
            # Actualizar ítem
            item.name = name
            item.description = description
            item.category_id = category_id
            item.subcategory = subcategory
            item.minimum_stock = minimum_stock
            item.maximum_stock = int(maximum_stock) if maximum_stock else None
            item.unit_measure = unit_measure
            item.sale_price = float(sale_price) if sale_price else None
            item.location = location
            item.status = status
            item.notes = notes
            item.requires_prescription = requires_prescription
            
            db.session.commit()
            
            flash('Ítem médico actualizado exitosamente', 'success')
            return redirect(url_for('inventory.show_item', item_id=item.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar ítem: {str(e)}', 'error')
            return render_template('inventory/edit_item.html', item=item, categories=categories)
    
    # Obtener categorías para el formulario
    categories = get_active_categories()
    cvi = CatalogAdmin.query.filter_by(
        catalog_type='CALCULOS_FINAN',
        code='CVI',
        is_active=1
    ).first()

    
    return render_template('inventory/edit_item.html', item=item, categories=categories, factor_cvi=float(cvi.value) if cvi else None)

@inventory_bp.route('/items/<int:item_id>/delete', methods=['POST'])
@login_required
@require_permission('inventory', 'delete')
def delete_item(item_id):
    """Eliminar un ítem médico (soft delete)"""
    item = InventoryItem.query.get_or_404(item_id)
    
    try:
        # Soft delete - marcar como inactivo
        item.is_active = False
        db.session.commit()
        
        flash('Ítem médico eliminado exitosamente', 'success')
        return redirect(url_for('inventory.items'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar ítem: {str(e)}', 'error')
        return redirect(url_for('inventory.show_item', item_id=item.id))

@inventory_bp.route('/emergency-bags')
@login_required
@require_permission('inventory', 'view')
def emergency_bags():
    """Lista de maletas de emergencia (activas y desactivadas). El filtro por estado se aplica en el cliente."""
    bags = EmergencyBag.query.order_by(EmergencyBag.name).all()
    active_bag_assignments = get_active_bag_assignments([bag.id for bag in bags])
    return render_template(
        'inventory/emergency_bags.html',
        bags=bags,
        active_bag_assignments=active_bag_assignments
    )


def get_active_bag_assignments(bag_ids):
    """Retorna las asignaciones activas por maleta para evitar estados visuales inconsistentes."""
    if not bag_ids:
        return {}

    from models.hospitalization import Hospitalization
    from models.medical_attention import MedicalAttention

    assignments = {}

    active_hospitalizations = Hospitalization.query.filter(
        Hospitalization.medical_kit_id.in_(bag_ids),
        Hospitalization.status.in_(['active', 'ACTIVE'])
    ).order_by(Hospitalization.created_at.desc()).all()

    for hospitalization in active_hospitalizations:
        if hospitalization.medical_kit_id not in assignments:
            assignments[hospitalization.medical_kit_id] = {
                'type': 'Hospitalización',
                'code': hospitalization.hospitalization_code,
                'patient': hospitalization.patient.full_name if hospitalization.patient else 'Sin paciente'
            }

    active_attentions = MedicalAttention.query.filter(
        MedicalAttention.emergency_bag_id.in_(bag_ids),
        MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
    ).order_by(MedicalAttention.created_at.desc()).all()

    for attention in active_attentions:
        if attention.emergency_bag_id not in assignments:
            assignments[attention.emergency_bag_id] = {
                'type': 'Atención',
                'code': attention.attention_code,
                'patient': attention.patient.full_name if attention.patient else 'Sin paciente'
            }

    return assignments


def release_active_bag_assignments(bag):
    """Desvincula una maleta de atenciones/hospitalizaciones activas al liberarla manualmente."""
    from models.hospitalization import Hospitalization
    from models.medical_attention import MedicalAttention

    released = []

    active_hospitalizations = Hospitalization.query.filter(
        Hospitalization.medical_kit_id == bag.id,
        Hospitalization.status.in_(['active', 'ACTIVE'])
    ).all()
    for hospitalization in active_hospitalizations:
        released.append(f"hospitalización {hospitalization.hospitalization_code}")
        hospitalization.medical_kit_id = None

    active_attentions = MedicalAttention.query.filter(
        MedicalAttention.emergency_bag_id == bag.id,
        MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
    ).all()
    for attention in active_attentions:
        released.append(f"atención {attention.attention_code}")
        attention.emergency_bag_id = None

    return released

@inventory_bp.route('/emergency-bags/new', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'create')
def new_emergency_bag():
    """Crear nueva maleta de emergencia"""
    if request.method == 'POST':
        try:
            # Generar código automático
            bag_code = EmergencyBag.get_next_bag_code()
            
            # Procesar fechas
            last_review_date = request.form.get('last_review_date')
            next_review_date = request.form.get('next_review_date')
            
            # Crear nueva maleta con todos los campos
            new_bag = EmergencyBag(
                bag_code=bag_code,
                name=request.form.get('name'),
                description=request.form.get('description'),
                bag_type=request.form.get('type'),
                status=request.form.get('status'),
                current_location=request.form.get('location'),
                responsible_person=request.form.get('responsible_person'),
                last_review_date=datetime.strptime(last_review_date, '%Y-%m-%d').date() if last_review_date else None,
                next_review_date=datetime.strptime(next_review_date, '%Y-%m-%d').date() if next_review_date else None,
                assigned_to=request.form.get('assigned_to') if request.form.get('assigned_to') else None,
                created_by=current_user.id
            )
            
            db.session.add(new_bag)
            db.session.commit()
            
            flash(f'Maleta de emergencia {bag_code} creada exitosamente. Ahora puedes agregar productos.', 'success')
            return redirect(url_for('inventory.edit_emergency_bag', bag_id=new_bag.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear maleta: {str(e)}', 'error')
            return render_template('inventory/new_emergency_bag.html')
    
    # Obtener código automático para mostrar
    next_code = EmergencyBag.get_next_bag_code()
    
    return render_template('inventory/new_emergency_bag.html', next_code=next_code)

@inventory_bp.route('/emergency-bags/sync-all')
@login_required
def sync_all_emergency_bags():
    """Sincronizar todas las maletas con sus respectivos LocationStock"""
    try:
        from models.inventory import EmergencyBag
        
        # Obtener el bag_id desde los parámetros de la URL
        bag_id = request.args.get('bag_id', type=int)
        
        # Ejecutar sincronización
        EmergencyBag.sync_all_bags_with_location_stocks()
        
        flash('Sincronización completada exitosamente', 'success')
        
        # Redirigir a la maleta correcta o al listado si no hay bag_id
        if bag_id:
            return redirect(url_for('inventory.edit_emergency_bag', bag_id=bag_id))
        else:
            return redirect(url_for('inventory.emergency_bags'))
        
    except Exception as e:
        flash(f'Error durante la sincronización: {str(e)}', 'error')
        
        # Redirigir a la maleta correcta o al listado si no hay bag_id
        bag_id = request.args.get('bag_id', type=int)
        if bag_id:
            return redirect(url_for('inventory.edit_emergency_bag', bag_id=bag_id))
        else:
            return redirect(url_for('inventory.emergency_bags'))

@inventory_bp.route('/emergency-bags/<int:bag_id>/edit')
@login_required
@require_permission('inventory', 'edit')
def edit_emergency_bag(bag_id):
    """Editar maleta de emergencia y gestionar productos (solo si está activa)."""
    try:
        bag = EmergencyBag.query.get_or_404(bag_id)
        if not bag.is_active:
            flash('No puede editar una maleta desactivada. Reactívela desde la lista si desea modificarla.', 'warning')
            return redirect(url_for('inventory.emergency_bags'))
        from models.hospitalization import Hospitalization
        from models.medical_attention import MedicalAttention

        # Usar is_occupied como fuente de verdad para el estado
        bag_status = 'OCUPADA' if bag.is_occupied else 'DISPONIBLE'
        bag_current_location = bag.current_location or 'No especificada'
        
        # Obtener productos actuales de la maleta
        current_items = db.session.query(EmergencyBagItem, InventoryItem, CatalogAdmin).join(
            InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(EmergencyBagItem.emergency_bag_id == bag_id).all()
        
        # Obtener productos del inventario para agregar
        search = request.args.get('search', '').strip()
        category_filter = request.args.get('category', '')
        status_filter = request.args.get('status', '')
        sort = request.args.get('sort', 'stock_desc')
        
        # Construir query para productos disponibles
        query = db.session.query(InventoryItem, CatalogAdmin).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True, 
            # InventoryItem.current_stock > 0,  # TODO: Implementar con movimientos
            CatalogAdmin.catalog_type == 'category'
        )
        
        # Aplicar filtros
        if search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search),
                    InventoryItem.description.contains(search),
                    CatalogAdmin.name.contains(search)
                )
            )
        
        if category_filter:
            query = query.filter(CatalogAdmin.name == category_filter)
        
        if status_filter:
            if status_filter == 'bajo_stock':
                pass  # TODO: Implementar filtro de stock bajo con movimientos
            else:
                query = query.filter(InventoryItem.status == status_filter)
        
        # Aplicar ordenamiento
        if sort == 'stock_desc':
            query = query.order_by(InventoryItem.name.asc())  # TODO: Implementar ordenamiento por stock con movimientos
        elif sort == 'stock_asc':
            query = query.order_by(InventoryItem.name.asc())  # TODO: Implementar ordenamiento por stock con movimientos
        elif sort == 'code':
            query = query.order_by(InventoryItem.item_code.asc())
        else:
            query = query.order_by(InventoryItem.name.asc())
        
        # Paginación
        page = request.args.get('page', 1, type=int)
        per_page = 20  # 20 productos por página
        
        # Aplicar paginación
        pagination = query.paginate(
            page=page, 
            per_page=per_page, 
            error_out=False
        )
        available_items = pagination.items
        
        # Formatear productos disponibles
        products = []
        for item, category in available_items:
            # Usar get_bodega_stock_only() para obtener solo stock en bodega (excluye maletas)
            current_stock = item.get_bodega_stock_only()
            if current_stock <= 0:
                continue
            products.append({
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'description': item.description,
                'current_stock': current_stock,  # Solo stock en bodega, excluye maletas
                'minimum_stock': item.minimum_stock,
                'unit': item.unit_measure,
                'category_name': category.name
            })
        
        # Formatear productos actuales - Agrupar por inventory_item_id y agrupar lotes
        from collections import defaultdict
        products_dict = defaultdict(lambda: {
            'inventory_item_id': None,
            'item_code': '',
            'name': '',
            'description': '',
            'unit': '',
            'category_name': '',
            'total_quantity': 0,
            'batches': [],  # Lista de lotes: [{'batch_number': '...', 'quantity': X, 'bag_item_id': Y}]
            'first_bag_item_id': None  # ID del primer bag_item para acciones (eliminar)
        })
        
        for bag_item, medical_item, category in current_items:
            available_quantity = bag_item.quantity or 0
            if available_quantity > 0:
                item_id = medical_item.id
                if products_dict[item_id]['inventory_item_id'] is None:
                    # Primera vez que vemos este item
                    products_dict[item_id]['inventory_item_id'] = item_id
                    products_dict[item_id]['item_code'] = medical_item.item_code
                    products_dict[item_id]['name'] = medical_item.name
                    products_dict[item_id]['description'] = medical_item.description or ''
                    products_dict[item_id]['unit'] = medical_item.unit_measure
                    products_dict[item_id]['category_name'] = category.name
                    products_dict[item_id]['first_bag_item_id'] = bag_item.id
                
                # Agregar lote
                batch_number = bag_item.batch_number if bag_item.batch_number else 'SIN LOTE'
                products_dict[item_id]['batches'].append({
                    'batch_number': batch_number,
                    'quantity': available_quantity,
                    'bag_item_id': bag_item.id
                })
                products_dict[item_id]['total_quantity'] += available_quantity
        
        # Convertir a lista
        current_products = []
        for item_id, product_data in products_dict.items():
            # Ordenar lotes por batch_number
            product_data['batches'].sort(key=lambda x: (x['batch_number'] == 'SIN LOTE', x['batch_number']))
            current_products.append(product_data)
        
        total_products = len(current_products)
        total_items = sum(product.get('total_quantity', 0) for product in current_products)
        unique_inventory_items = {product['inventory_item_id'] for product in current_products}
        total_types = len(unique_inventory_items)

        # Estadísticas por categoría
        from collections import Counter
        category_counter = Counter()
        for product in current_products:
            category_counter[product['category_name']] += product.get('total_quantity', 0)

        category_summary = {
            'MEDICAMENTOS': category_counter.get('MEDICAMENTOS', 0),
            'INSUMOS MEDICOS': category_counter.get('INSUMOS MEDICOS', 0),
            'EQUIPOS': category_counter.get('EQUIPOS', 0)
        }

        # Obtener información de asignaciones
        active_assignment = None
        active_hosp = Hospitalization.query.filter(
            Hospitalization.medical_kit_id == bag.id,
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).order_by(Hospitalization.created_at.desc()).first()

        if active_hosp:
            active_assignment = {
                'type': 'Hospitalización',
                'code': active_hosp.hospitalization_code,
                'patient': active_hosp.patient.full_name if active_hosp.patient else 'Sin paciente'
            }
            bag_status = 'OCUPADA'
            bag_current_location = f"Hospitalización {active_hosp.hospitalization_code}"
        else:
            active_attention = MedicalAttention.query.filter(
                MedicalAttention.emergency_bag_id == bag.id,
                MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
            ).order_by(MedicalAttention.created_at.desc()).first()

            if active_attention:
                active_assignment = {
                    'type': 'Atención',
                    'code': active_attention.attention_code,
                    'patient': active_attention.patient.full_name if active_attention.patient else 'Sin paciente'
                }
                bag_status = 'OCUPADA'
                bag_current_location = f"Atención {active_attention.attention_code}"
            elif bag_status == 'OCUPADA':
                bag_current_location = bag_current_location
        
        # Obtener solo las categorías que tienen items en inventario
        categories_query = db.session.query(CatalogAdmin).join(
            InventoryItem, CatalogAdmin.id == InventoryItem.category_id
        ).filter(
            CatalogAdmin.catalog_type == 'category',
            CatalogAdmin.is_active == True,
            InventoryItem.is_active == True
        ).distinct().order_by(CatalogAdmin.name).all()
        
        # Otras maletas activas (para transferencia entre maletas)
        other_bags = EmergencyBag.query.filter(
            EmergencyBag.is_active == True,
            EmergencyBag.id != bag_id
        ).order_by(EmergencyBag.name).all()

        # Crear respuesta con headers para evitar caché
        response = make_response(render_template('inventory/edit_emergency_bag.html', 
                             bag=bag, 
                             current_products=current_products,
                             available_products=products,
                             pagination=pagination,
                             categories=categories_query,
                             search=search,
                             category_filter=category_filter,
                             status_filter=status_filter,
                             sort=sort,
                             total_products=total_products,
                             total_items=total_items,
                             total_types=total_types,
                             category_summary=category_summary,
                             active_assignment=active_assignment,
                             bag_status=bag_status,
                             bag_current_location=bag_current_location,
                             other_bags=other_bags))
        
        # Agregar headers para evitar caché
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
        
    except Exception as e:
        flash(f'Error al cargar maleta: {str(e)}', 'error')
        return redirect(url_for('inventory.emergency_bags'))

@inventory_bp.route('/api/search-products', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def search_products_api():
    """API para búsqueda de productos en tiempo real"""
    try:
        # Obtener parámetros de búsqueda
        search = request.args.get('search', '').strip()
        category_filter = request.args.get('category', '')
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int) or 20
        per_page = max(1, min(per_page, 100))
        
        # Construir query para productos disponibles
        query = db.session.query(InventoryItem, CatalogAdmin).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True, 
            CatalogAdmin.catalog_type == 'category'
        )
        
        # Aplicar filtros
        if search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search),
                    InventoryItem.description.contains(search),
                    CatalogAdmin.name.contains(search)
                )
            )
        
        if category_filter:
            query = query.filter(CatalogAdmin.name == category_filter)
        
        # Ordenar por nombre
        query = query.order_by(InventoryItem.name.asc())
        
        # Aplicar paginación
        pagination = query.paginate(
            page=page, 
            per_page=per_page, 
            error_out=False
        )
        available_items = pagination.items
        
        # Formatear productos disponibles - Solo stock en BODEGA (no en maletas)
        products = []
        for item, category in available_items:
            # Usar el método get_bodega_stock_only() para obtener stock solo en bodega
            stock_in_bodega = item.get_bodega_stock_only()
            if stock_in_bodega <= 0:
                continue
            
            products.append({
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'description': item.description,
                'current_stock': stock_in_bodega,  # Solo stock en bodega, excluye maletas
                'minimum_stock': item.minimum_stock,
                'unit': item.unit_measure,
                'category_name': category.name
            })
        
        # Información de paginación
        pagination_info = {
            'page': pagination.page,
            'per_page': pagination.per_page,
            'total': pagination.total,
            'pages': pagination.pages,
            'has_prev': pagination.has_prev,
            'has_next': pagination.has_next,
            'prev_num': pagination.prev_num,
            'next_num': pagination.next_num
        }
        
        return json_response_no_cache({
            'success': True,
            'products': products,
            'pagination': pagination_info
        })
        
    except Exception as e:
        return json_response_no_cache({
            'success': False,
            'error': str(e)
        }, 500)

@inventory_bp.route('/api/bag-batches/<int:product_id>', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def get_bag_batches_api(product_id):
    """
    API para obtener lotes disponibles de un producto en bodega
    Ahora usa LocationStock con batch_number para obtener información precisa
    """
    try:
        product = InventoryItem.query.get_or_404(product_id)
        
        # Obtener la bodega principal
        from models.location import Location, LocationStock
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        
        if not warehouse:
            return json_response_no_cache({
                'success': False,
                'error': 'No se encontró una bodega activa en el sistema',
                'batches': []
            }, 500)
        
        # Leer directamente de LocationStock (fuente de verdad)
        location_stocks = LocationStock.query.filter_by(
            location_id=warehouse.id,
            inventory_item_id=product_id
        ).filter(
            LocationStock.current_stock > 0
        ).all()
        
        # Convertir al formato esperado por el frontend
        available_batches = []
        stock_in_bodega = 0
        
        for location_stock in location_stocks:
            batch_number = location_stock.batch_number if location_stock.batch_number else 'SIN LOTE'
            manufacturer = getattr(location_stock, 'manufacturer', None) or ''
            if isinstance(manufacturer, str) and not manufacturer.strip():
                manufacturer = 'Sin fabricante'
            
            # Formatear fecha de vencimiento
            expiry_date_str = 'Sin fecha'
            if location_stock.expiry_date:
                expiry_date_str = location_stock.expiry_date.strftime('%Y-%m-%d')
            
            available_batches.append({
                'id': f'batch_{product_id}_{location_stock.id}',
                'batch_number': batch_number,
                'manufacturer': manufacturer,
                'quantity': location_stock.current_stock,
                'expiration_date': expiry_date_str,
                'supplier': 'Sin proveedor',
            })
            
            stock_in_bodega += location_stock.current_stock
        
        return json_response_no_cache({
            'success': True,
            'batches': available_batches,
            'product': {
                'id': product.id,
                'name': product.name,
                'item_code': product.item_code,
                'current_stock': stock_in_bodega  # Solo stock en bodega, excluye maletas
            }
        })
        
    except Exception as e:
        import traceback
        return json_response_no_cache({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, 500)

@inventory_bp.route('/api/add-batch-product-to-bag', methods=['POST'])
@login_required
@require_permission('inventory', 'create')
def add_batch_product_to_bag_api():
    """API para agregar producto a maleta por lotes"""
    try:
        data = request.get_json()
        product_id = data.get('product_id')
        quantity = data.get('quantity', 1)
        
        if not product_id:
            return jsonify({'success': False, 'error': 'ID de producto requerido'})
        
        # bag_id desde query (ej. ?bag_id=53) para que sea dinámico por maleta
        bag_id = request.args.get('bag_id')
        if not bag_id:
            return jsonify({'success': False, 'error': 'Falta bag_id (ID de la maleta)'}), 400
        try:
            bag_id = int(bag_id)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'bag_id inválido'}), 400
        bag = EmergencyBag.query.get(bag_id)
        if not bag or not bag.is_active:
            return jsonify({'success': False, 'error': 'Maleta no encontrada o desactivada'}), 404
        
        # Obtener el producto
        product = InventoryItem.query.get_or_404(product_id)
        
        # Obtener información del lote del movimiento de ingreso más reciente
        latest_ingress = InventoryMovement.query.filter(
            InventoryMovement.inventory_item_id == product_id,
            InventoryMovement.movement_type == 'ingreso'
        ).order_by(InventoryMovement.movement_date.desc()).first()
        
        batch_raw = latest_ingress.batch_number if latest_ingress else 'SIN_LOTE'
        batch_to_save = normalize_batch_for_save(batch_raw)  # Mayúsculas para unificar con location_stock
        manufacturer_to_save = (latest_ingress.manufacturer if latest_ingress and getattr(latest_ingress, 'manufacturer', None) else None) or None
        
        stock_before_bodega_val = get_bodega_stock_for_batch(product_id, batch_to_save, bodega_id=1)
        if not subtract_transfer_from_bodega(product_id, batch_to_save, quantity, bodega_id=1, manufacturer=manufacturer_to_save):
            return jsonify({'success': False, 'error': f'Stock insuficiente del lote en bodega. Disponible: {stock_before_bodega_val}'}), 400
        
        movement = InventoryMovement(
            inventory_item_id=product_id,
            movement_type='transferencia',
            quantity=quantity,
            batch_number=batch_to_save,
            notes=f"[AGREGAR A MALETA] Transferencia de {quantity} unidades - {product.name}",
            movement_date=get_current_local_time().replace(tzinfo=None),
            created_by=current_user.id,
            from_location_id=1,
            to_location_id=None,
            to_emergency_bag_id=bag_id,
            stock_before_bodega=stock_before_bodega_val
        )
        db.session.add(movement)
        
        # Verificar si ya existe el producto con este lote en la maleta (comparación case-insensitive)
        q_existing = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == bag_id,
            EmergencyBagItem.inventory_item_id == product_id
        )
        if batch_to_save:
            q_existing = q_existing.filter(func.upper(EmergencyBagItem.batch_number) == batch_to_save)
        else:
            q_existing = q_existing.filter(
                or_(
                    EmergencyBagItem.batch_number.is_(None),
                    EmergencyBagItem.batch_number == '',
                    func.upper(EmergencyBagItem.batch_number).in_(['SIN_LOTE', 'SIN LOTE'])
                )
            )
        existing_item = EmergencyBagItem.find_existing_in_query(q_existing)
        
        if existing_item:
            existing_item.quantity += quantity
            existing_item.notes = f"Cantidad actualizada - Total: {existing_item.quantity}"
        else:
            bag_item = EmergencyBagItem(
                emergency_bag_id=bag_id,
                inventory_item_id=product_id,
                quantity=quantity,
                batch_number=batch_to_save,
                manufacturer=_normalize_manufacturer_upper(manufacturer_to_save) if manufacturer_to_save else None,
                required=True,
                notes=f"Agregado por lotes - {quantity} unidades del lote {batch_raw or 'SIN LOTE'}"
            )
            db.session.add(bag_item)
        
        db.session.commit()
        
        InventoryMovement.update_item_stock(product_id)
        
        return jsonify({
            'success': True,
            'message': f'Producto agregado exitosamente: {quantity} unidades de {product.name}'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)})

# Alejandro Duque - 01/12/2026
@inventory_bp.route('/emergency-bags/<int:bag_id>/add-product', methods=['POST'])
@login_required
@require_permission('inventory', 'create')
def add_product_to_bag(bag_id):
    """Transferir productos de bodega a una maleta."""
    try:
        data = request.get_json() or {}

        inventory_item_id = data.get('inventory_item_id')

        if not inventory_item_id:
            return jsonify({
                'success': False,
                'error': 'ID de producto requerido'
            })

        try:
            quantity = int(data.get('quantity'))
        except (ValueError, TypeError):
            return jsonify({
                'success': False,
                'error': 'Cantidad inválida'
            })

        if quantity <= 0:
            return jsonify({
                'success': False,
                'error': 'Cantidad debe ser mayor a 0'
            })

        bag = EmergencyBag.query.filter_by(
            id=bag_id
        ).with_for_update().first_or_404()

        if not bag.is_active:
            return jsonify({
                'success': False,
                'error': 'No puede agregar productos a una maleta desactivada.'
            }), 403

        medical_item = InventoryItem.query.get_or_404(
            inventory_item_id
        )

        bodega_id = 1

        # Buscar un lote disponible en bodega
        stock = LocationStock.query.filter(
            LocationStock.location_id == bodega_id,
            LocationStock.inventory_item_id == inventory_item_id,
            LocationStock.current_stock >= quantity,
            or_(
                LocationStock.expiry_date.is_(None),
                LocationStock.expiry_date >= get_current_local_time().date()
            )
        ).order_by(
            LocationStock.expiry_date.is_(None).asc(),
            LocationStock.expiry_date.asc(),
            LocationStock.id.asc()
        ).with_for_update().first()

        if not stock:
            db.session.rollback()

            return jsonify({
                'success': False,
                'error': 'No existe un lote vigente con cantidad suficiente en bodega.'
            }), 400

        batch_to_save = normalize_batch_for_save(
            stock.batch_number
        )

        manufacturer_to_save = _normalize_manufacturer_upper(
            stock.manufacturer
        )

        batch_metadata = get_batch_metadata(
            inventory_item_id,
            batch_to_save,
            location_id=bodega_id,
            manufacturer=manufacturer_to_save or ''
        )

        stock_before = medical_item.get_current_stock()

        stock_before_bodega_val = get_bodega_stock_for_batch(
            inventory_item_id,
            batch_to_save,
            bodega_id=bodega_id
        )

        # Buscar el mismo producto, lote y fabricante en la maleta
        q_existing = EmergencyBagItem.query.filter_by(
            emergency_bag_id=bag_id,
            inventory_item_id=inventory_item_id
        )

        if batch_to_save is not None:
            q_existing = q_existing.filter(
                func.upper(
                    func.trim(EmergencyBagItem.batch_number)
                ) == batch_to_save
            )
        else:
            q_existing = q_existing.filter(
                or_(
                    EmergencyBagItem.batch_number.is_(None),
                    func.upper(
                        func.trim(EmergencyBagItem.batch_number)
                    ).in_(['', 'SIN_LOTE', 'SIN LOTE'])
                )
            )

        if manufacturer_to_save:
            q_existing = q_existing.filter(
                func.upper(
                    func.trim(EmergencyBagItem.manufacturer)
                ) == manufacturer_to_save
            )
        else:
            q_existing = q_existing.filter(
                or_(
                    EmergencyBagItem.manufacturer.is_(None),
                    func.trim(EmergencyBagItem.manufacturer) == ''
                )
            )

        existing_items = q_existing.with_for_update().all()

        if len(existing_items) > 1:
            raise ValueError(
                'Existen registros duplicados del producto en la maleta.'
            )

        # Descontar del registro exacto seleccionado en bodega
        stock.current_stock -= quantity
        stock.updated_at = get_current_local_time()

        # Agregar existencias a la maleta
        if existing_items:
            bag_item = existing_items[0]
            bag_item.quantity += quantity
            bag_item.notes = "Cantidad actualizada"
        else:
            bag_item = EmergencyBagItem(
                emergency_bag_id=bag_id,
                inventory_item_id=inventory_item_id,
                quantity=quantity,
                batch_number=batch_to_save,
                manufacturer=manufacturer_to_save,
                notes="Agregado a la maleta"
            )

            db.session.add(bag_item)

        # Registrar transferencia
        movement = InventoryMovement(
            inventory_item_id=inventory_item_id,
            movement_type='transferencia',
            quantity=quantity,
            batch_number=batch_to_save,
            manufacturer=manufacturer_to_save,
            expiry_date=stock.expiry_date,
            provider=batch_metadata.get('provider'),
            provider_contact=batch_metadata.get('provider_contact'),
            unit_price=batch_metadata.get('unit_price') or medical_item.sale_price,
            notes=(
                f"[AGREGAR A MALETA] "
                f"Transferencia de {quantity} unidades - "
                f"{medical_item.name}"
            ),
            movement_date=get_current_local_time().replace(tzinfo=None),
            created_by=current_user.id,
            from_location_id=bodega_id,
            to_location_id=None,
            to_emergency_bag_id=bag_id,
            stock_before=stock_before,
            stock_before_bodega=stock_before_bodega_val
        )

        db.session.add(movement)

        # Actualizar stock general
        InventoryMovement.update_item_stock(inventory_item_id)

        bodega_stock_updated = medical_item.get_bodega_stock_only()
        maleta_stock_updated = bag_item.quantity

        # Confirmar toda la operación en una sola transacción
        db.session.commit()

        response = jsonify({
            'success': True,
            'message': 'Producto agregado exitosamente',
            'bodega_stock': bodega_stock_updated,
            'maleta_stock': maleta_stock_updated,
            'inventory_item_id': inventory_item_id
        })

        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'

        return response

    except Exception as e:
        db.session.rollback()

        return jsonify({
            'success': False,
            'error': str(e)
        })

# Alejandro Duque - 01/12/2026
@inventory_bp.route('/emergency-bags/items/<int:item_id>/update', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def update_bag_item_quantity(item_id):
    """Actualizar cantidad mediante transferencias entre bodega y maleta."""
    try:
        data = request.get_json() or {}

        try:
            new_quantity = int(data.get('quantity'))
        except (ValueError, TypeError):
            return jsonify({
                'success': False,
                'error': 'Cantidad inválida'
            })

        if new_quantity <= 0:
            return jsonify({
                'success': False,
                'error': 'Cantidad debe ser mayor a 0'
            })

        bag_item = EmergencyBagItem.query.filter_by(
            id=item_id
        ).with_for_update().first_or_404()

        if not bag_item.emergency_bag or not bag_item.emergency_bag.is_active:
            return jsonify({
                'success': False,
                'error': 'No puede modificar una maleta desactivada.'
            }), 403

        medical_item = InventoryItem.query.get_or_404(
            bag_item.inventory_item_id
        )

        old_quantity = bag_item.quantity
        quantity_diff = new_quantity - old_quantity

        if quantity_diff == 0:
            return jsonify({
                'success': True,
                'message': 'No hay cambios en la cantidad'
            })

        bag = bag_item.emergency_bag
        bodega_id = 1
        batch_number = normalize_batch_for_save(bag_item.batch_number)
        manufacturer = _normalize_manufacturer_upper(bag_item.manufacturer)

        stock_before = medical_item.get_current_stock()

        stock_before_bodega_val = get_bodega_stock_for_batch(
            medical_item.id,
            batch_number,
            bodega_id=bodega_id
        )

        # Alejandro Duque - 01/12/2026
        batch_metadata = get_batch_metadata(
            medical_item.id,
            batch_number,
            location_id=bodega_id if quantity_diff > 0 else None,
            manufacturer=manufacturer or ''
        )

        expiry_date = batch_metadata.get('expiry_date')

        # BODEGA → MALETA
        if quantity_diff > 0:

            success = subtract_transfer_from_bodega(
                inventory_item_id=medical_item.id,
                batch_number=batch_number,
                quantity=quantity_diff,
                bodega_id=bodega_id,
                manufacturer=manufacturer
            )

            if not success:
                db.session.rollback()

                return jsonify({
                    'success': False,
                    'error': 'Stock insuficiente en bodega para el lote y fabricante.'
                })

            from_location_id = bodega_id
            to_location_id = None
            from_emergency_bag_id = None
            to_emergency_bag_id = bag.id

        # MALETA → BODEGA
        else:

            add_devolucion_to_bodega(
                inventory_item_id=medical_item.id,
                batch_number=batch_number,
                quantity=abs(quantity_diff),
                bodega_id=bodega_id,
                expiry_date=expiry_date,
                manufacturer=manufacturer
            )

            from_location_id = None
            to_location_id = bodega_id
            from_emergency_bag_id = bag.id
            to_emergency_bag_id = None

        # Actualizar existencias en maleta
        bag_item.quantity = new_quantity
        bag_item.notes = "Cantidad actualizada"

        # Registrar movimiento para auditoría
        movement = InventoryMovement(
            inventory_item_id=medical_item.id,
            movement_type='transferencia',
            quantity=abs(quantity_diff),
            batch_number=batch_number,
            manufacturer=manufacturer,
            expiry_date=expiry_date,
            provider=batch_metadata.get('provider'),
            provider_contact=batch_metadata.get('provider_contact'),
            unit_price=batch_metadata.get('unit_price') or medical_item.sale_price,
            notes=(
                f"[AJUSTE MALETA] "
                f"{'Agregar' if quantity_diff > 0 else 'Devolver'} "
                f"{abs(quantity_diff)} unidades - {bag.name}"
            ),
            movement_date=get_current_local_time().replace(tzinfo=None),
            created_by=current_user.id,
            from_location_id=from_location_id,
            to_location_id=to_location_id,
            from_emergency_bag_id=from_emergency_bag_id,
            to_emergency_bag_id=to_emergency_bag_id,
            stock_before=stock_before,
            stock_before_bodega=stock_before_bodega_val
        )

        db.session.add(movement)

        # Actualizar stock general desde existencias
        InventoryMovement.update_item_stock(medical_item.id)

        bodega_stock = medical_item.get_bodega_stock_only()
        maleta_stock = bag_item.quantity

        # Confirmar toda la operación
        db.session.commit()

        response = jsonify({
            'success': True,
            'message': f'Cantidad actualizada de {old_quantity} a {new_quantity} unidades',
            'bodega_stock': bodega_stock,
            'maleta_stock': maleta_stock,
            'inventory_item_id': medical_item.id
        })

        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'

        return response

    except Exception as e:
        db.session.rollback()

        return jsonify({
            'success': False,
            'error': str(e)
        })

# Alejandro Duque - 01/12/2026
@inventory_bp.route('/emergency-bags/items/<int:item_id>/remove', methods=['POST'])
@login_required
@require_permission('inventory', 'delete')
def remove_bag_item(item_id):
    """Devolver todas las existencias del producto a bodega."""
    try:
        bag_item = EmergencyBagItem.query.filter_by(
            id=item_id
        ).with_for_update().first_or_404()

        if not bag_item.emergency_bag or not bag_item.emergency_bag.is_active:
            return jsonify({
                'success': False,
                'error': 'No puede modificar una maleta desactivada.'
            }), 403

        quantity_to_return = bag_item.quantity

        if quantity_to_return <= 0:
            return jsonify({
                'success': False,
                'error': 'No hay cantidad para devolver'
            }), 400

        bag = bag_item.emergency_bag
        bodega_id = 1

        inventory_item_id = bag_item.inventory_item_id

        medical_item = InventoryItem.query.get_or_404(
            inventory_item_id
        )

        batch_number = normalize_batch_for_save(
            bag_item.batch_number
        )

        manufacturer = _normalize_manufacturer_upper(
            bag_item.manufacturer
        )

        # Existencias antes de la devolución
        stock_before = medical_item.get_current_stock()

        stock_before_bodega_val = get_bodega_stock_for_batch(
            inventory_item_id,
            batch_number,
            bodega_id=bodega_id
        )

        # Obtener información del lote y fabricante
        batch_metadata = get_batch_metadata(
            inventory_item_id,
            batch_number,
            location_id=None,
            manufacturer=manufacturer or ''
        )

        expiry_date = batch_metadata.get('expiry_date')

        # Devolver existencias directamente a bodega
        add_devolucion_to_bodega(
            inventory_item_id=inventory_item_id,
            batch_number=batch_number,
            quantity=quantity_to_return,
            bodega_id=bodega_id,
            expiry_date=expiry_date,
            manufacturer=manufacturer
        )

        # Registrar transferencia
        movement = InventoryMovement(
            inventory_item_id=inventory_item_id,
            movement_type='transferencia',
            quantity=quantity_to_return,
            batch_number=batch_number,
            manufacturer=manufacturer,
            expiry_date=expiry_date,
            provider=batch_metadata.get('provider'),
            provider_contact=batch_metadata.get('provider_contact'),
            unit_price=batch_metadata.get('unit_price') or medical_item.sale_price,
            notes=(
                f"[DEVOLUCIÓN MALETA] "
                f"Devolver {quantity_to_return} unidades - {bag.name}"
            ),
            movement_date=get_current_local_time().replace(tzinfo=None),
            created_by=current_user.id,
            from_location_id=None,
            to_location_id=bodega_id,
            from_emergency_bag_id=bag.id,
            to_emergency_bag_id=None,
            stock_before=stock_before,
            stock_before_bodega=stock_before_bodega_val
        )

        db.session.add(movement)

        # Eliminar producto de la maleta
        db.session.delete(bag_item)

        db.session.flush()

        # Actualizar stock general
        InventoryMovement.update_item_stock(inventory_item_id)

        # Confirmar toda la operación
        db.session.commit()

        return jsonify({
            'success': True,
            'message': (
                f'Producto eliminado de la maleta. '
                f'{quantity_to_return} unidades devueltas a bodega'
            )
        })

    except Exception as e:
        db.session.rollback()

        return jsonify({
            'success': False,
            'error': str(e)
        })

# Alejandro Duque - 01/12/2026
@inventory_bp.route('/emergency-bags/items/remove-partial', methods=['POST'])
@login_required
def remove_bag_item_partial():
    """Devolver cantidades parciales de una maleta a bodega."""
    try:
        # Verificar permisos
        if not current_user.is_authenticated:
            return jsonify({
                'success': False,
                'error': 'No autenticado'
            }), 401

        if not hasattr(current_user, 'has_permission') or not current_user.has_permission('inventory', 'delete'):
            return jsonify({
                'success': False,
                'error': 'No tienes permisos para eliminar items'
            }), 403

        data = request.get_json() or {}
        removals = data.get('removals', [])

        if not isinstance(removals, list) or not removals:
            return jsonify({
                'success': False,
                'error': 'No se especificaron cantidades a eliminar'
            }), 400

        bodega_id = 1
        total_returned = 0
        processed_items = []
        affected_item_ids = set()
        processed_bag_item_ids = set()

        for removal in removals:

            bag_item_id = removal.get('bag_item_id')

            try:
                quantity_to_remove = int(removal.get('quantity', 0))
            except (ValueError, TypeError):
                raise ValueError('Cantidad inválida.')

            if quantity_to_remove <= 0:
                continue

            if bag_item_id in processed_bag_item_ids:
                raise ValueError(
                    'El mismo registro de la maleta está duplicado en la solicitud.'
                )

            processed_bag_item_ids.add(bag_item_id)

            # Bloquear registro durante la operación
            bag_item = EmergencyBagItem.query.filter_by(
                id=bag_item_id
            ).with_for_update().first()

            if not bag_item:
                raise ValueError(
                    f'No existe el registro {bag_item_id} en la maleta.'
                )

            if not bag_item.emergency_bag or not bag_item.emergency_bag.is_active:
                raise ValueError(
                    'No puede modificar una maleta desactivada.'
                )

            bag = bag_item.emergency_bag

            batch_number = normalize_batch_for_save(
                bag_item.batch_number
            )

            requested_batch = normalize_batch_for_save(
                removal.get('batch_number')
            )

            if batch_number != requested_batch:
                raise ValueError(
                    'El lote solicitado no coincide con el lote de la maleta.'
                )

            if quantity_to_remove > bag_item.quantity:
                raise ValueError(
                    f'Cantidad solicitada ({quantity_to_remove}) '
                    f'excede la disponible ({bag_item.quantity}) '
                    f'para el lote {batch_number or "SIN LOTE"}.'
                )

            inventory_item_id = bag_item.inventory_item_id

            medical_item = InventoryItem.query.get_or_404(
                inventory_item_id
            )

            manufacturer = _normalize_manufacturer_upper(
                bag_item.manufacturer
            )

            # Existencias antes de la devolución
            stock_before = medical_item.get_current_stock()

            stock_before_bodega_val = get_bodega_stock_for_batch(
                inventory_item_id,
                batch_number,
                bodega_id=bodega_id
            )

            # Obtener metadatos del lote y fabricante
            batch_metadata_partial = get_batch_metadata(
                inventory_item_id,
                batch_number,
                location_id=None,
                manufacturer=manufacturer or ''
            )

            expiry_date = batch_metadata_partial.get('expiry_date')

            # Incrementar existencias en bodega
            add_devolucion_to_bodega(
                inventory_item_id=inventory_item_id,
                batch_number=batch_number,
                quantity=quantity_to_remove,
                bodega_id=bodega_id,
                expiry_date=expiry_date,
                manufacturer=manufacturer
            )

            # Registrar movimiento de transferencia
            movement = InventoryMovement(
                inventory_item_id=inventory_item_id,
                movement_type='transferencia',
                quantity=quantity_to_remove,
                batch_number=batch_number,
                manufacturer=manufacturer,
                expiry_date=expiry_date,
                provider=batch_metadata_partial.get('provider'),
                provider_contact=batch_metadata_partial.get('provider_contact'),
                unit_price=batch_metadata_partial.get('unit_price') or medical_item.sale_price,
                notes=(
                    f"[DEVOLUCIÓN PARCIAL MALETA] "
                    f"Devolver {quantity_to_remove} unidades "
                    f"del lote {batch_number or 'SIN LOTE'} - "
                    f"{bag.name}"
                ),
                movement_date=get_current_local_time().replace(tzinfo=None),
                created_by=current_user.id,
                from_location_id=None,
                to_location_id=bodega_id,
                from_emergency_bag_id=bag.id,
                to_emergency_bag_id=None,
                stock_before=stock_before,
                stock_before_bodega=stock_before_bodega_val
            )

            db.session.add(movement)

            # Descontar existencias de la maleta
            bag_item.quantity -= quantity_to_remove

            if bag_item.quantity == 0:
                db.session.delete(bag_item)
            else:
                bag_item.updated_at = get_current_local_time()

            affected_item_ids.add(inventory_item_id)

            total_returned += quantity_to_remove

            processed_items.append({
                'item_name': medical_item.name,
                'batch_number': batch_number or 'SIN LOTE',
                'quantity': quantity_to_remove
            })

            db.session.flush()

        if total_returned == 0:
            db.session.rollback()

            return jsonify({
                'success': False,
                'error': 'No se pudo procesar ninguna devolución.'
            }), 400

        # Actualizar stock general de todos los productos afectados
        for inventory_item_id in sorted(affected_item_ids):
            InventoryMovement.update_item_stock(inventory_item_id)

        # Confirmar todas las devoluciones en una sola transacción
        db.session.commit()

        return jsonify({
            'success': True,
            'message': (
                f'Se devolvieron {total_returned} unidades '
                f'de la maleta a bodega.'
            ),
            'processed_items': processed_items
        })

    except ValueError as e:
        db.session.rollback()

        return jsonify({
            'success': False,
            'error': str(e)
        }), 400

    except Exception as e:
        db.session.rollback()

        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@inventory_bp.route('/emergency-bags/items/transfer-between-bags', methods=['POST'])
@login_required
def transfer_between_bags():
    """Transferir cantidades directamente de una maleta a otra (sin pasar por bodega).
    No actualiza LocationStock ni stock_before_bodega; el seguimiento de bodega no incluye estos movimientos."""
    try:
        if not current_user.is_authenticated:
            return jsonify({'success': False, 'error': 'No autenticado'}), 401
        if hasattr(current_user, 'has_permission') and not current_user.has_permission('inventory', 'edit'):
            return jsonify({'success': False, 'error': 'No tienes permisos para editar inventario'}), 403

        data = request.get_json()
        source_bag_id = data.get('source_bag_id')
        dest_bag_id = data.get('dest_bag_id')
        removals = data.get('removals', [])

        if not source_bag_id or not dest_bag_id:
            return jsonify({'success': False, 'error': 'Faltan maleta origen o destino'}), 400
        source_bag_id = int(source_bag_id)
        dest_bag_id = int(dest_bag_id)
        if source_bag_id == dest_bag_id:
            return jsonify({'success': False, 'error': 'Origen y destino deben ser maletas distintas'}), 400

        source_bag = EmergencyBag.query.get(source_bag_id)
        dest_bag = EmergencyBag.query.get(dest_bag_id)
        if not source_bag or not source_bag.is_active:
            return jsonify({'success': False, 'error': 'Maleta origen no encontrada o inactiva'}), 400
        if not dest_bag or not dest_bag.is_active:
            return jsonify({'success': False, 'error': 'Maleta destino no encontrada o inactiva'}), 400

        if not removals:
            return jsonify({'success': False, 'error': 'Indica lotes y cantidades a transferir'}), 400

        processed = []
        for removal in removals:
            bag_item_id = removal.get('bag_item_id')
            batch_number = removal.get('batch_number', 'SIN LOTE')
            quantity = int(removal.get('quantity', 0))
            if quantity <= 0:
                continue

            bag_item = EmergencyBagItem.query.get(bag_item_id)
            if not bag_item or bag_item.emergency_bag_id != source_bag_id:
                return jsonify({'success': False, 'error': f'Ítem de maleta no válido (id {bag_item_id})'}), 400
            if not bag_item.emergency_bag or not bag_item.emergency_bag.is_active:
                continue
            def _norm_batch(b):
                s = (str(b or '').strip().upper())
                return 'SIN LOTE' if s in ('', 'SIN LOTE', 'SIN LOTE') else s
            if _norm_batch(bag_item.batch_number) != _norm_batch(batch_number):
                return jsonify({'success': False, 'error': 'El lote no coincide para el ítem'}), 400
            if quantity > bag_item.quantity:
                return jsonify({
                    'success': False,
                    'error': f'Cantidad ({quantity}) excede lo disponible ({bag_item.quantity}) en el lote {batch_number}'
                }), 400

            batch_to_save = normalize_batch_for_save(batch_number) if (batch_number and str(batch_number).strip().upper() not in ('SIN LOTE', 'SIN LOTE', '')) else None
            batch_for_movement = batch_to_save
            inv_item_id = bag_item.inventory_item_id
            item_name = bag_item.inventory_item.name

            movement = InventoryMovement(
                inventory_item_id=inv_item_id,
                movement_type='transferencia',
                quantity=quantity,
                batch_number=batch_for_movement,
                notes=f"[MALETA A MALETA] De {source_bag.name} a {dest_bag.name}",
                movement_date=get_current_local_time().replace(tzinfo=None),
                created_by=current_user.id,
                from_location_id=None,
                to_location_id=None,
                from_emergency_bag_id=source_bag_id,
                to_emergency_bag_id=dest_bag_id
            )
            db.session.add(movement)

            # Restar de la maleta origen
            if quantity >= bag_item.quantity:
                db.session.delete(bag_item)
            else:
                bag_item.quantity -= quantity
                bag_item.updated_at = get_current_local_time()

            # Sumar en la maleta destino (mismo ítem y lote)
            q_dest = EmergencyBagItem.query.filter_by(
                emergency_bag_id=dest_bag_id,
                inventory_item_id=inv_item_id
            )
            if batch_to_save:
                q_dest = q_dest.filter(EmergencyBagItem.batch_number == batch_to_save)
            else:
                q_dest = q_dest.filter(
                    or_(
                        EmergencyBagItem.batch_number.is_(None),
                        EmergencyBagItem.batch_number == ''
                    )
                )
            dest_item = q_dest.first()
            if dest_item:
                dest_item.quantity += quantity
                dest_item.updated_at = get_current_local_time()
            else:
                dest_item = EmergencyBagItem(
                    emergency_bag_id=dest_bag_id,
                    inventory_item_id=bag_item.inventory_item_id,
                    quantity=quantity,
                    batch_number=batch_to_save,
                    required=False,
                    notes=f"Transferido desde maleta {source_bag.name}"
                )
                db.session.add(dest_item)

            processed.append({
                'item_name': item_name,
                'batch_number': batch_number,
                'quantity': quantity
            })

        if not processed:
            return jsonify({'success': False, 'error': 'Ninguna cantidad a transferir válida'}), 400

        db.session.commit()
        return jsonify({
            'success': True,
            'message': f'Transferido a {dest_bag.name}: {sum(p["quantity"] for p in processed)} unidad(es)',
            'processed_items': processed
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)})


@inventory_bp.route('/emergency-bags/<int:bag_id>/show')
@login_required
@require_permission('inventory', 'view')
def show_emergency_bag(bag_id):
    """Ver detalles de una maleta de emergencia (solo si está activa)."""
    try:
        from collections import Counter
        from models.inventory import EmergencyBag, EmergencyBagItem, InventoryItem
        from models.catalog_admin import CatalogAdmin
        from models.hospitalization import Hospitalization
        from models.medical_attention import MedicalAttention

        bag = EmergencyBag.query.get_or_404(bag_id)
        if not bag.is_active:
            flash('No puede ver una maleta desactivada. Reactívela desde la lista si desea acceder.', 'warning')
            return redirect(url_for('inventory.emergency_bags'))
        products = []
        
        # Obtener productos de la maleta desde EmergencyBagItem
        items = db.session.query(EmergencyBagItem, InventoryItem, CatalogAdmin).join(
            InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(EmergencyBagItem.emergency_bag_id == bag_id).all()
        
        for bag_item, medical_item, category in items:
            if (bag_item.quantity or 0) <= 0:
                continue
            products.append({
                'id': bag_item.id,
                'inventory_item_id': medical_item.id,
                'item_code': medical_item.item_code,
                'name': medical_item.name,
                'description': medical_item.description,
                'quantity': bag_item.quantity,
                'unit': medical_item.unit_measure,
                'category_name': category.name if category else 'SIN CATEGORÍA',
                'batch_number': bag_item.batch_number,
                'notes': bag_item.notes
            })
        
        total_products = len(products)
        total_items = sum(product['quantity'] for product in products)
        total_types = len({product['inventory_item_id'] for product in products})

        category_counter = Counter()
        for product in products:
            category_counter[product['category_name']] += product['quantity']

        category_summary = {
            'MEDICAMENTOS': category_counter.get('MEDICAMENTOS', 0),
            'INSUMOS MEDICOS': category_counter.get('INSUMOS MEDICOS', 0),
            'EQUIPOS': category_counter.get('EQUIPOS', 0)
        }

        # Usar is_occupied como fuente de verdad para el estado
        bag_status = 'OCUPADA' if bag.is_occupied else 'DISPONIBLE'
        
        active_assignment = None
        
        # Buscar hospitalizaciones activas
        active_hosp = Hospitalization.query.filter(
            Hospitalization.medical_kit_id == bag.id,
            Hospitalization.status.in_(['active', 'ACTIVE'])
        ).order_by(Hospitalization.created_at.desc()).first()

        # Buscar atenciones activas
        active_attention = MedicalAttention.query.filter(
            MedicalAttention.emergency_bag_id == bag.id,
            MedicalAttention.status.in_(['en_proceso', 'EN_PROCESO'])
        ).order_by(MedicalAttention.created_at.desc()).first()

        # Priorizar el campo current_location que se actualiza automáticamente
        # Si existe y la maleta está ocupada, usarlo como fuente de verdad
        if bag.is_occupied and bag.current_location:
            bag_current_location = bag.current_location
            
            # Determinar el tipo de asignación basándose en el current_location
            if 'Hospitalización' in bag.current_location:
                if active_hosp:
                    active_assignment = {
                        'type': 'Hospitalización',
                        'code': active_hosp.hospitalization_code,
                        'patient': active_hosp.patient.full_name if active_hosp.patient else 'Sin paciente'
                    }
            elif 'Atención' in bag.current_location:
                if active_attention:
                    active_assignment = {
                        'type': 'Atención',
                        'code': active_attention.attention_code,
                        'patient': active_attention.patient.full_name if active_attention.patient else 'Sin paciente'
                    }
        # Si no hay current_location, buscar en asignaciones activas para mostrar información
        elif active_hosp or active_attention:
            # Determinar la asignación más reciente (solo para mostrar información, no para cambiar estado)
            if active_hosp and active_attention:
                # Si hay ambas, usar la más reciente por fecha de creación
                if active_hosp.created_at >= active_attention.created_at:
                    active_assignment = {
                        'type': 'Hospitalización',
                        'code': active_hosp.hospitalization_code,
                        'patient': active_hosp.patient.full_name if active_hosp.patient else 'Sin paciente'
                    }
                    bag_current_location = f"Hospitalización {active_hosp.hospitalization_code}"
                    # Actualizar is_occupied si hay asignación activa pero el campo no está actualizado
                    if not bag.is_occupied:
                        bag.is_occupied = True
                        bag.current_location = bag_current_location
                        db.session.commit()
                else:
                    active_assignment = {
                        'type': 'Atención',
                        'code': active_attention.attention_code,
                        'patient': active_attention.patient.full_name if active_attention.patient else 'Sin paciente'
                    }
                    bag_current_location = f"Atención {active_attention.attention_code}"
                    # Actualizar is_occupied si hay asignación activa pero el campo no está actualizado
                    if not bag.is_occupied:
                        bag.is_occupied = True
                        bag.current_location = bag_current_location
                        db.session.commit()
            elif active_hosp:
                active_assignment = {
                    'type': 'Hospitalización',
                    'code': active_hosp.hospitalization_code,
                    'patient': active_hosp.patient.full_name if active_hosp.patient else 'Sin paciente'
                }
                bag_current_location = f"Hospitalización {active_hosp.hospitalization_code}"
                # Actualizar is_occupied si hay asignación activa pero el campo no está actualizado
                if not bag.is_occupied:
                    bag.is_occupied = True
                    bag.current_location = bag_current_location
                    db.session.commit()
            elif active_attention:
                active_assignment = {
                    'type': 'Atención',
                    'code': active_attention.attention_code,
                    'patient': active_attention.patient.full_name if active_attention.patient else 'Sin paciente'
                }
                bag_current_location = f"Atención {active_attention.attention_code}"
                # Actualizar is_occupied si hay asignación activa pero el campo no está actualizado
                if not bag.is_occupied:
                    bag.is_occupied = True
                    bag.current_location = bag_current_location
                    db.session.commit()
            
            # Actualizar bag_status basándose en is_occupied (fuente de verdad)
            bag_status = 'OCUPADA' if bag.is_occupied else 'DISPONIBLE'
        else:
            # Si no hay asignaciones activas, usar el campo current_location o mostrar "No especificada"
            bag_current_location = bag.current_location if bag.current_location else 'No especificada'

        return render_template(
            'inventory/show_emergency_bag.html',
            bag=bag,
            products=products,
            bag_status=bag_status,
            bag_current_location=bag_current_location,
            category_summary=category_summary,
            active_assignment=active_assignment,
            total_products=total_products,
            total_items=total_items,
            total_types=total_types
        )
        
    except Exception as e:
        flash(f'Error al cargar maleta: {str(e)}', 'error')
        return redirect(url_for('inventory.emergency_bags'))

@inventory_bp.route('/emergency-bags/<int:bag_id>/update-name', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def update_emergency_bag_name(bag_id):
    """Actualizar el nombre visible de la maleta (campo name)."""
    try:
        bag = EmergencyBag.query.get_or_404(bag_id)
        if not bag.is_active:
            return jsonify({'success': False, 'message': 'No puede editar una maleta desactivada.'}), 403
        data = request.get_json() or {}
        name = (data.get('name') or '').strip()
        if not name:
            return jsonify({'success': False, 'message': 'El nombre es obligatorio.'}), 400
        if len(name) > 100:
            return jsonify({'success': False, 'message': 'El nombre no puede superar 100 caracteres.'}), 400
        bag.name = name
        bag.updated_at = get_current_local_time().replace(tzinfo=None)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Nombre de la maleta actualizado.', 'name': bag.name})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@inventory_bp.route('/emergency-bags/<int:bag_id>/toggle-status', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def toggle_bag_status(bag_id):
    """Alternar el estado de ocupación de una maleta"""
    try:
        bag = EmergencyBag.query.get_or_404(bag_id)
        data = request.get_json()
        
        new_status = data.get('is_occupied', False)
        released_assignments = []
        bag.is_occupied = new_status
        
        # Si se libera la maleta, limpiar ubicación y cualquier atención/hospitalización activa asociada.
        if not new_status:
            bag.current_location = None
            released_assignments = release_active_bag_assignments(bag)
        
        db.session.commit()
        
        status_text = "ocupada" if new_status else "liberada"
        message = f'Maleta {bag.bag_code} marcada como {status_text} exitosamente'
        if released_assignments:
            released_text = ', '.join(released_assignments)
            message += (
                f'. También se liberó de {released_text}. '
                'No se podrán hacer descargos de medicamentos para esa atención u hospitalización '
                'hasta que se vuelva a asignar una maleta.'
            )
        return jsonify({
            'success': True,
            'message': message
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error al cambiar el estado: {str(e)}'
        }), 400

# Alejandro Duque - 01/12/2026
@inventory_bp.route('/emergency-bags/<int:bag_id>/delete', methods=['POST'])
@login_required
@require_permission('inventory', 'delete')
def delete_emergency_bag(bag_id):
    """Desactivar maleta y devolver sus existencias directamente a bodega."""
    try:
        bag = EmergencyBag.query.filter_by(
            id=bag_id
        ).with_for_update().first_or_404()

        if not bag.is_active:
            flash('La maleta ya se encuentra desactivada.', 'warning')
            return redirect(url_for('inventory.emergency_bags'))

        bag_code = bag.bag_code
        bag_name = bag.name

        warehouse = Location.query.filter_by(
            id=1,
            location_type='BODEGA',
            is_active=True
        ).first()

        if not warehouse:
            flash(
                'No hay ubicación de bodega principal configurada.',
                'error'
            )
            return redirect(url_for('inventory.emergency_bags'))

        bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == bag_id,
            EmergencyBagItem.quantity > 0
        ).order_by(
            EmergencyBagItem.id.asc()
        ).with_for_update().all()

        affected_item_ids = set()
        returned_count = len(bag_items)

        for bag_item in bag_items:

            item_id = bag_item.inventory_item_id
            quantity = bag_item.quantity

            medical_item = InventoryItem.query.get(item_id)

            if not medical_item:
                raise ValueError(f'No existe el producto ID {item_id}.')

            batch_number = normalize_batch_for_save(
                bag_item.batch_number
            )

            manufacturer = _normalize_manufacturer_upper(
                bag_item.manufacturer
            )

            # Alejandro Duque - 01/12/2026
            batch_metadata = get_batch_metadata(
                item_id,
                batch_number,
                location_id=warehouse.id,
                manufacturer=manufacturer or ''
            )

            expiry_date = batch_metadata.get('expiry_date')

            # Existencias antes de la transferencia
            stock_before = medical_item.get_current_stock()

            stock_before_bodega_val = get_bodega_stock_for_batch(
                item_id,
                batch_number,
                bodega_id=warehouse.id
            )

            # Devolver directamente a bodega
            add_devolucion_to_bodega(
                inventory_item_id=item_id,
                batch_number=batch_number,
                quantity=quantity,
                bodega_id=warehouse.id,
                expiry_date=expiry_date,
                manufacturer=manufacturer
            )

            # Registrar transferencia para auditoría
            movement = InventoryMovement(
                inventory_item_id=item_id,
                movement_type='transferencia',
                quantity=quantity,
                batch_number=batch_number,
                manufacturer=manufacturer,
                expiry_date=expiry_date,
                provider=batch_metadata.get('provider'),
                provider_contact=batch_metadata.get('provider_contact'),
                unit_price=batch_metadata.get('unit_price') or medical_item.sale_price,
                notes=(
                    f"[DEVOLUCIÓN POR DESACTIVACIÓN DE MALETA] "
                    f"Maleta {bag_code} ({bag_name}) - "
                    f"{quantity} ud(s) a bodega principal"
                ),
                movement_date=get_current_local_time().replace(tzinfo=None),
                created_by=current_user.id,
                from_location_id=None,
                to_location_id=warehouse.id,
                from_emergency_bag_id=bag_id,
                to_emergency_bag_id=None,
                stock_before=stock_before,
                stock_before_bodega=stock_before_bodega_val
            )

            db.session.add(movement)

            # Vaciar existencias sin eliminar el registro
            bag_item.quantity = 0

            affected_item_ids.add(item_id)

            db.session.flush()

        # Desactivar maleta conservando su historial
        bag.is_active = False

        db.session.flush()

        # Actualizar stock general de los productos afectados
        for item_id in sorted(affected_item_ids):
            InventoryMovement.update_item_stock(item_id)

        # Confirmar toda la operación
        db.session.commit()

        if returned_count:
            flash(
                f'Maleta {bag_code} desactivada. '
                f'{returned_count} registro(s) de productos devueltos a bodega.',
                'success'
            )
        else:
            flash(
                f'Maleta {bag_code} desactivada.',
                'success'
            )

        return redirect(url_for('inventory.emergency_bags'))

    except Exception as e:
        db.session.rollback()

        flash(
            f'Error al desactivar maleta: {str(e)}',
            'error'
        )

        return redirect(url_for('inventory.emergency_bags'))


@inventory_bp.route('/emergency-bags/<int:bag_id>/reactivate', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def reactivate_emergency_bag(bag_id):
    """Reactivar una maleta desactivada (volver a mostrarla en listados activos)."""
    try:
        bag = EmergencyBag.query.get_or_404(bag_id)
        if bag.is_active:
            flash(f'La maleta {bag.bag_code} ya está activa.', 'info')
        else:
            bag.is_active = True
            db.session.commit()
            flash(f'Maleta {bag.bag_code} reactivada. Volverá a aparecer en listados activos.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al reactivar maleta: {str(e)}', 'error')
    return redirect(url_for('inventory.emergency_bags'))


@inventory_bp.route('/emergency-bags/<int:bag_id>/print')
@login_required
@require_permission('inventory', 'view')
def print_emergency_bag(bag_id):
    """Imprimir maleta de emergencia (solo si está activa)."""
    try:
        bag = EmergencyBag.query.get_or_404(bag_id)
        if not bag.is_active:
            flash('No puede imprimir una maleta desactivada. Reactívela desde la lista si desea acceder.', 'warning')
            return redirect(url_for('inventory.emergency_bags'))
        
        # Obtener productos de la maleta
        items = db.session.query(EmergencyBagItem, InventoryItem, CatalogAdmin).join(
            InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(EmergencyBagItem.emergency_bag_id == bag_id).all()
        
        # Formatear productos
        products = []
        for bag_item, medical_item, category in items:
            products.append({
                'id': bag_item.id,
                'inventory_item_id': medical_item.id,
                'item_code': medical_item.item_code,
                'name': medical_item.name,
                'description': medical_item.description,
                'quantity': bag_item.quantity,
                'unit': medical_item.unit_measure,
                'category_name': category.name,
                'notes': bag_item.notes
            })
        
        return render_template('inventory/print_emergency_bag.html', bag=bag, products=products)
        
    except Exception as e:
        flash(f'Error al generar impresión: {str(e)}', 'error')
        return redirect(url_for('inventory.emergency_bags'))

@inventory_bp.route('/emergency-bags/search-items')
@login_required
@require_permission('inventory', 'view')
def search_inventory_items():
    """API para buscar ítems del inventario para agregar a maletas"""
    try:
        # Obtener parámetros de filtro de la URL
        search = request.args.get('search', '').strip()
        category_filter = request.args.get('category', '')
        status_filter = request.args.get('status', '')
        limit = request.args.get('limit', 50, type=int)
        sort = request.args.get('sort', 'name')  # Nuevo parámetro de ordenamiento
        # Construir query base con join
        query = db.session.query(InventoryItem, CatalogAdmin).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        )
        
        # Filtrar solo ítems con stock disponible (excluir stock cero)
        # query = query.filter(InventoryItem.current_stock > 0)  # TODO: Implementar con movimientos
        
        # Aplicar filtros
        if search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search),
                    InventoryItem.description.contains(search),
                    CatalogAdmin.name.contains(search)
                )
            )
        
        if category_filter:
            try:
                category_id = int(category_filter)
                query = query.filter(CatalogAdmin.id == category_id)
            except ValueError:
                pass  # Si no es un número válido, ignorar el filtro
        
        if status_filter:
            if status_filter == 'agotado':
                pass  # TODO: Implementar filtro de stock agotado con movimientos
            elif status_filter == 'bajo_stock':
                pass  # TODO: Implementar filtro de stock bajo con movimientos
            else:
                query = query.filter(InventoryItem.status == status_filter)
        
        # Aplicar ordenamiento
        if sort == 'stock_desc':
            query = query.order_by(InventoryItem.name.asc())  # TODO: Implementar ordenamiento por stock con movimientos
        elif sort == 'stock_asc':
            query = query.order_by(InventoryItem.name.asc())  # TODO: Implementar ordenamiento por stock con movimientos
        elif sort == 'code':
            query = query.order_by(InventoryItem.item_code.asc())
        elif sort == 'category':
            query = query.order_by(CatalogAdmin.name.asc(), InventoryItem.name.asc())
        else:  # Por defecto ordenar por nombre
            query = query.order_by(InventoryItem.name.asc())
        
        # Ejecutar query con límite
        items = query.limit(limit).all()
        # Preparar datos para la respuesta JSON
        items_data = []
        for item, category in items:
            # Determinar el estado del stock
            stock_status = 'normal'
            if item.get_current_stock() <= item.minimum_stock:
                stock_status = 'low'
            if item.get_current_stock() <= 3:
                stock_status = 'critical'
                
            item_dict = {
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'description': item.description,
                'current_stock': item.get_current_stock(),
                'minimum_stock': item.minimum_stock,
                'unit': item.unit_measure,
                'unit_cost': float(item.sale_price) if item.sale_price else 0,
                'category_name': category.name,
                'category_code': category.code,
                'subcategory': item.subcategory,
                'location': item.location,
                'supplier': 'N/A',  # Se maneja en movimientos
                'stock_status': stock_status
            }
            items_data.append(item_dict)
        
        return jsonify(items_data)
        
    except Exception as e:
        print(f"ERROR en search_inventory_items(): {str(e)}")
        db.session.rollback()
        return jsonify({'error': f'Error al buscar ítems: {str(e)}'}), 500

@inventory_bp.route('/movements')
@login_required
@require_permission('inventory', 'view')
def movements():
    """Movimientos de inventario"""
    try:
        # Obtener parámetros de filtro
        page = request.args.get('page', 1, type=int)
        search = request.args.get('search', '').strip()
        movement_type = request.args.get('type', '')
        item_search = request.args.get('item', '').strip()
        date_filter = request.args.get('date', '')
        user_filter = request.args.get('user', '')
        
        # Construir query base con joins
        query = db.session.query(InventoryMovement, InventoryItem).join(
            InventoryItem, InventoryMovement.inventory_item_id == InventoryItem.id
        )
        
        # Aplicar filtros
        if search:
            query = query.filter(
                or_(
                    InventoryMovement.notes.contains(search),
                    InventoryMovement.movement_code.contains(search),
                    InventoryMovement.invoice_number.contains(search),
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search)
                )
            )
        
        if movement_type:
            query = query.filter(InventoryMovement.movement_type == movement_type)
        
        if item_search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(item_search),
                    InventoryItem.item_code.contains(item_search)
                )
            )
        
        if date_filter:
            try:
                date_obj = datetime.strptime(date_filter, '%Y-%m-%d').date()
                query = query.filter(db.func.date(InventoryMovement.movement_date) == date_obj)
            except ValueError:
                pass
        
        if user_filter:
            query = query.filter(InventoryMovement.created_by == user_filter)
        
        # Ordenar por fecha descendente
        query = query.order_by(InventoryMovement.movement_date.desc())
        
        # Paginación
        movements = query.paginate(
            page=page, 
            per_page=20, 
            error_out=False
        )
        
        # Obtener tipos de movimiento disponibles
        movement_types = db.session.query(InventoryMovement.movement_type).distinct().all()
        movement_types = [mt[0] for mt in movement_types if mt[0]]
        
        # Obtener usuarios que han creado movimientos
        users = db.session.query(InventoryMovement.created_by).distinct().all()
        users = [u[0] for u in users if u[0]]
        
        return render_template('inventory/movements.html',
                             movements=movements,
                             movement_types=movement_types,
                             users=users,
                             current_filters={
                                 'search': search,
                                 'type': movement_type,
                                 'item': item_search,
                                 'date': date_filter,
                                 'user': user_filter
                             })
    
    except Exception as e:
        flash(f'Error al cargar movimientos: {str(e)}', 'error')
        return render_template('inventory/movements.html',
                             movements=None,
                             movement_types=[],
                             users=[],
                             current_filters={})

@inventory_bp.route('/api/movements/count', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def api_movements_count():
    """API para contar movimientos con filtros aplicados"""
    try:
        # Obtener parámetros de filtro (igual que en movements())
        search = request.args.get('search', '').strip()
        movement_type = request.args.get('type', '')
        item_search = request.args.get('item', '').strip()
        date_filter = request.args.get('date', '')
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')
        user_filter = request.args.get('user', '')
        provider = request.args.get('provider', '').strip()
        
        # Construir query base con joins (igual que en movements())
        query = db.session.query(InventoryMovement, InventoryItem).join(
            InventoryItem, InventoryMovement.inventory_item_id == InventoryItem.id
        )
        
        # Aplicar filtros (igual que en movements())
        if search:
            query = query.filter(
                or_(
                    InventoryMovement.notes.contains(search),
                    InventoryMovement.movement_code.contains(search),
                    InventoryMovement.invoice_number.contains(search),
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search)
                )
            )
        
        if movement_type:
            query = query.filter(InventoryMovement.movement_type == movement_type)
        
        if item_search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(item_search),
                    InventoryItem.item_code.contains(item_search)
                )
            )
        
        if date_filter:
            try:
                date_obj = datetime.strptime(date_filter, '%Y-%m-%d').date()
                query = query.filter(db.func.date(InventoryMovement.movement_date) == date_obj)
            except ValueError:
                pass
        
        if user_filter:
            query = query.filter(InventoryMovement.created_by == user_filter)
        
        # Contar total de registros
        total_count = query.count()
        
        return jsonify({
            'success': True,
            'count': total_count,
            'filters_applied': {
                'search': bool(search),
                'type': bool(movement_type),
                'item': bool(item_search),
                'date': bool(date_filter),
                'user': bool(user_filter)
            }
        })
    
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al contar movimientos: {str(e)}'
        }), 500

@inventory_bp.route('/movements/export/excel', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def export_movements_excel():
    """Exportar movimientos de inventario a Excel con filtros aplicados"""
    try:
        print(">>> EJECUTANDO EXPORTACION DE INVENTARIO <<<", flush=True)
        # Obtener parámetros de filtro (igual que en movements())
        search = request.args.get('search', '').strip()
        movement_type = request.args.get('type', '')
        item_search = request.args.get('item', '').strip()
        date_filter = request.args.get('date', '')
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')
        user_filter = request.args.get('user', '')
        provider = request.args.get('provider', '').strip()
        
        # Construir query base con joins
        query = db.session.query(InventoryMovement, InventoryItem).join(
            InventoryItem, InventoryMovement.inventory_item_id == InventoryItem.id
        )
        
        # Aplicar filtros (igual que en movements())
        if search:
            query = query.filter(
                or_(
                    InventoryMovement.notes.contains(search),
                    InventoryMovement.movement_code.contains(search),
                    InventoryMovement.invoice_number.contains(search),
                    InventoryItem.name.contains(search),
                    InventoryItem.item_code.contains(search)
                )
            )
        
        if movement_type:
            query = query.filter(InventoryMovement.movement_type == movement_type)
        
        if item_search:
            query = query.filter(
                or_(
                    InventoryItem.name.contains(item_search),
                    InventoryItem.item_code.contains(item_search)
                )
            )
        
        if date_filter:
            try:
                date_obj = datetime.strptime(date_filter, '%Y-%m-%d').date()
                query = query.filter(db.func.date(InventoryMovement.movement_date) == date_obj)
            except ValueError:
                pass
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
                query = query.filter(InventoryMovement.movement_date >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
                query = query.filter(InventoryMovement.movement_date <= date_to_obj)
            except ValueError:
                pass
        
        if user_filter:
            query = query.filter(InventoryMovement.created_by == user_filter)
        
        if provider:
            query = query.filter(InventoryMovement.provider.ilike(f'%{provider}%'))
        
        # Ordenar por fecha descendente
        query = query.order_by(InventoryMovement.movement_date.desc())
        
        # Obtener todos los movimientos (sin paginación)
        movements_list = query.all()
        
        # Crear libro de Excel
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Movimientos de Inventario"
        
        # Encabezados
        headers = ['Fecha', 'Hora', 'Tipo', 'Código Item', 'Nombre Item', 'Cantidad', 'Unidad', 'Precio Unit.', 'Total', 'Usuario', 'Motivo', 'Lote', 'Proveedor']
        for col_num, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_num, value=header)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[get_column_letter(col_num)].width = 18
        
        # Datos
        from models.employee import Employee
        for row_num, (movement, item) in enumerate(movements_list, 2):
            # Obtener nombre de usuario
            user = Employee.query.get(movement.created_by) if movement.created_by else None
            user_name = f"{user.first_name} {user.last_name}" if user else f"Usuario {movement.created_by}"
            
            # Tipo de movimiento
            type_map = {
                'ingreso': 'Entrada',
                'egreso': 'Salida',
                'transferencia': 'Transferencia',
                'ajuste': 'Ajuste'
            }
            movement_type_display = type_map.get(movement.movement_type, movement.movement_type or 'N/A')
            
            # Calcular total
            total_cost = movement.calculate_total_cost()
            
            ws.cell(row=row_num, column=1, value=movement.movement_date.strftime('%d/%m/%Y') if movement.movement_date else 'N/A')
            ws.cell(row=row_num, column=2, value=movement.movement_date.strftime('%H:%M') if movement.movement_date else 'N/A')
            ws.cell(row=row_num, column=3, value=movement_type_display)
            ws.cell(row=row_num, column=4, value=item.item_code or 'N/A')
            ws.cell(row=row_num, column=5, value=item.name or 'N/A')
            ws.cell(row=row_num, column=6, value=movement.quantity or 0)
            ws.cell(row=row_num, column=7, value=item.unit_measure or 'N/A')
            ws.cell(row=row_num, column=8, value=float(movement.unit_price) if movement.unit_price else 0.0)
            ws.cell(row=row_num, column=9, value=total_cost)
            ws.cell(row=row_num, column=10, value=user_name)
            ws.cell(row=row_num, column=11, value=(movement.notes or '')[:100])  # Limitar a 100 caracteres
            ws.cell(row=row_num, column=12, value=movement.batch_number or 'N/A')
            ws.cell(row=row_num, column=13, value=movement.provider or 'N/A')
        

       
        # Crear archivo en memoria
        output = io.BytesIO()
        print(">>> HOJAS GENERADAS:", wb.sheetnames, flush=True)
        wb.save(output)
        output.seek(0)
        
        # Preparar respuesta
        filename = f"movimientos_inventario_{get_current_local_time().strftime('%Y%m%d_%H%M%S')}.xlsx"
        
        return Response(
            output.getvalue(),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            }
        )
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f'Error al exportar movimientos: {str(e)}', 'error')
        return redirect(url_for('inventory.movements'))

@inventory_bp.route('/reports')
@login_required
@require_permission('inventory', 'view')
def reports():
    """Reportes de inventario"""
    try:
        # Obtener estadísticas básicas
        total_items = InventoryItem.query.filter_by(is_active=True).count()
        
        # Calcular valor total del inventario
        total_value = db.session.query(
            func.sum(InventoryItem.current_stock * InventoryItem.sale_price)
        ).filter(InventoryItem.is_active == True).scalar() or 0
        
        # Calcular stock bajo basado SOLO en stock en bodega (LocationStock donde location_type == 'BODEGA')
        # func y and_ ya están importados al inicio del archivo
        
        # Obtener stock en bodega por item (suma de LocationStock donde location_type == 'BODEGA')
        stock_in_bodega = db.session.query(
            LocationStock.inventory_item_id,
            func.sum(LocationStock.current_stock).label('total_bodega_stock')
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            and_(
                Location.location_type == 'BODEGA',
                Location.is_active == True
            )
        ).group_by(LocationStock.inventory_item_id).subquery()
        
        # Obtener todos los items activos con su stock en bodega
        items_with_bodega_stock = db.session.query(
            InventoryItem,
            func.coalesce(stock_in_bodega.c.total_bodega_stock, 0).label('bodega_stock')
        ).outerjoin(
            stock_in_bodega, InventoryItem.id == stock_in_bodega.c.inventory_item_id
        ).filter(
            InventoryItem.is_active == True
        ).all()
        
        # Filtrar items con stock bajo en bodega y sin stock
        low_stock_items_list = []
        out_of_stock_items_list = []
        low_stock_count = 0
        out_of_stock_count = 0
        
        for item, bodega_stock in items_with_bodega_stock:
            bodega_stock_value = int(bodega_stock or 0)
            minimum_stock_value = int(item.minimum_stock or 0)
            
            if bodega_stock_value == 0:
                out_of_stock_count += 1
                out_of_stock_items_list.append((item, bodega_stock_value))
            elif bodega_stock_value > 0 and bodega_stock_value <= minimum_stock_value:
                low_stock_count += 1
                low_stock_items_list.append((item, bodega_stock_value))
        
        # Ordenar por stock en bodega (ascendente)
        low_stock_items_list.sort(key=lambda x: x[1])
        out_of_stock_items_list.sort(key=lambda x: x[0].name)
        
        # Obtener categorías para los items con stock bajo y agregar stock en bodega a cada item
        low_stock_items = []
        for item, bodega_stock in low_stock_items_list:
            category = CatalogAdmin.query.filter_by(
                id=item.category_id,
                catalog_type='category'
            ).first()
            if category:
                # Agregar atributo temporal para stock en bodega
                item._bodega_stock = bodega_stock
                low_stock_items.append((item, category))
        
        # Obtener categorías para los items sin stock
        out_of_stock_items = []
        for item, bodega_stock in out_of_stock_items_list:
            category = CatalogAdmin.query.filter_by(
                id=item.category_id,
                catalog_type='category'
            ).first()
            if category:
                # Agregar atributo temporal para stock en bodega (será 0)
                item._bodega_stock = bodega_stock
                out_of_stock_items.append((item, category))
        
        # Obtener categorías para el filtro
        categories = get_active_categories()
        
        # Obtener movimientos recientes para estadísticas
        today = get_current_local_time().date()
        today_movements = InventoryMovement.query.filter(
            db.func.date(InventoryMovement.movement_date) == today
        ).count()
        
        # Calcular movimientos del mes
        from datetime import timedelta, date
        month_start = today.replace(day=1)
        month_movements = InventoryMovement.query.filter(
            InventoryMovement.movement_date >= month_start
        ).count()
        
        # Obtener items con fechas de vencimiento próximas (próximos 90 días)
        days_ahead = 90
        expiry_threshold = today + timedelta(days=days_ahead)
        
        # Obtener LocationStock con fechas de vencimiento próximas
        expiring_stocks = db.session.query(LocationStock, InventoryItem, CatalogAdmin).join(
            InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            LocationStock.expiry_date.isnot(None),
            LocationStock.expiry_date >= today,
            LocationStock.expiry_date <= expiry_threshold,
            LocationStock.current_stock > 0,
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        ).order_by(LocationStock.expiry_date.asc()).limit(50).all()
        
        # Preparar datos de vencimientos
        expiring_items = []
        for location_stock, item, category in expiring_stocks:
            days_remaining = (location_stock.expiry_date - today).days
            expiring_items.append({
                'item': item,
                'category': category,
                'location_stock': location_stock,
                'expiry_date': location_stock.expiry_date,
                'days_remaining': days_remaining,
                'stock': location_stock.current_stock,
                'batch_number': location_stock.batch_number
            })
        
        return render_template('inventory/reports.html',
                             total_items=total_items,
                             total_value=float(total_value) if total_value else 0.0,
                             low_stock_count=low_stock_count,
                             out_of_stock_count=out_of_stock_count,
                             low_stock_items=low_stock_items,
                             out_of_stock_items=out_of_stock_items,
                             expiring_items=expiring_items,
                             categories=categories,
                             today_movements=today_movements,
                             month_movements=month_movements)
    except Exception as e:
        flash(f'Error al cargar reportes: {str(e)}', 'error')
        return render_template('inventory/reports.html',
                             total_items=0,
                             total_value=0.0,
                             low_stock_count=0,
                             out_of_stock_count=0,
                             low_stock_items=[],
                             out_of_stock_items=[],
                             expiring_items=[],
                             categories=[],
                             today_movements=0,
                             month_movements=0)

@inventory_bp.route('/api/reports/data', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def api_reports_data():
    """API para obtener datos del reporte de inventario con filtros"""
    try:
        # Obtener parámetros de filtro
        report_type = request.args.get('report_type', 'general')
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        category_id = request.args.get('category_id')
        
        # Construir query base
        query = db.session.query(InventoryItem, CatalogAdmin).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        )
        
        # Aplicar filtro de categoría
        if category_id:
            try:
                category_id_int = int(category_id)
                query = query.filter(CatalogAdmin.id == category_id_int)
            except ValueError:
                pass
        
        # Aplicar filtros según tipo de reporte
        if report_type == 'stock':
            # Solo items con stock bajo o sin stock
            query = query.filter(
                or_(
                    InventoryItem.current_stock <= InventoryItem.minimum_stock,
                    InventoryItem.current_stock == 0
                )
            )
        elif report_type == 'movements':
            # Filtrar por movimientos en el rango de fechas
            if start_date and end_date:
                try:
                    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                    end_dt = datetime.strptime(end_date, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
                    # Obtener items que tienen movimientos en ese rango
                    items_with_movements = db.session.query(
                        InventoryMovement.inventory_item_id
                    ).filter(
                        InventoryMovement.movement_date >= start_dt,
                        InventoryMovement.movement_date <= end_dt
                    ).distinct().all()
                    item_ids = [item[0] for item in items_with_movements]
                    if item_ids:
                        query = query.filter(InventoryItem.id.in_(item_ids))
                    else:
                        # Si no hay movimientos, retornar lista vacía
                        return jsonify({
                            'success': True,
                            'items': [],
                            'stats': {
                                'total_items': 0,
                                'total_value': 0.0,
                                'low_stock_count': 0,
                                'out_of_stock_count': 0
                            }
                        })
                except ValueError:
                    pass
        
        # Obtener items
        items = query.order_by(InventoryItem.name).all()
        
        # Calcular estadísticas
        total_items = len(items)
        total_value = sum(
            float(item.current_stock or 0) * float(item.sale_price or 0)
            for item, category in items
        )
        low_stock_count = sum(
            1 for item, category in items
            if item.current_stock and item.current_stock > 0 and item.current_stock <= (item.minimum_stock or 0)
        )
        out_of_stock_count = sum(
            1 for item, category in items
            if not item.current_stock or item.current_stock == 0
        )
        
        # Formatear datos de items
        items_data = []
        for item, category in items:
            items_data.append({
                'id': item.id,
                'code': item.item_code or 'N/A',
                'name': item.name,
                'category': category.name,
                'current_stock': float(item.current_stock or 0),
                'minimum_stock': float(item.minimum_stock or 0),
                'sale_price': float(item.sale_price or 0),
                'total_value': float(item.current_stock or 0) * float(item.sale_price or 0),
                'status': 'sin_stock' if (not item.current_stock or item.current_stock == 0) else ('bajo_stock' if item.current_stock <= (item.minimum_stock or 0) else 'normal')
            })
        
        # Calcular distribución por categoría
        category_distribution = {}
        for item, category in items:
            cat_name = category.name
            if cat_name not in category_distribution:
                category_distribution[cat_name] = {
                    'count': 0,
                    'total_stock': 0,
                    'total_value': 0.0
                }
            category_distribution[cat_name]['count'] += 1
            category_distribution[cat_name]['total_stock'] += float(item.current_stock or 0)
            category_distribution[cat_name]['total_value'] += float(item.current_stock or 0) * float(item.sale_price or 0)
        
        return jsonify({
            'success': True,
            'items': items_data,
            'stats': {
                'total_items': total_items,
                'total_value': total_value,
                'low_stock_count': low_stock_count,
                'out_of_stock_count': out_of_stock_count
            },
            'category_distribution': category_distribution
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al generar reporte: {str(e)}'
        }), 500

@inventory_bp.route('/reports/export/excel')
@login_required
@require_permission('inventory', 'view')
def export_reports_excel():
    """Exportar reportes de inventario a Excel con tres hojas: Stock Bajo, Sin Stock y Próximos Vencimientos"""
    try:
        # Calcular stock en bodega por item (igual que en reports())
        stock_in_bodega = db.session.query(
            LocationStock.inventory_item_id,
            func.sum(LocationStock.current_stock).label('total_bodega_stock')
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            and_(
                Location.location_type == 'BODEGA',
                Location.is_active == True
            )
        ).group_by(LocationStock.inventory_item_id).subquery()
        
        # Obtener todos los items activos con su stock en bodega
        items_with_bodega_stock = db.session.query(
            InventoryItem,
            func.coalesce(stock_in_bodega.c.total_bodega_stock, 0).label('bodega_stock'),
            CatalogAdmin
        ).outerjoin(
            stock_in_bodega, InventoryItem.id == stock_in_bodega.c.inventory_item_id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        ).all()
        
        # Separar items con stock bajo y sin stock
        low_stock_items = []
        out_of_stock_items = []
        
        for item, bodega_stock, category in items_with_bodega_stock:
            bodega_stock_value = int(bodega_stock or 0)
            minimum_stock_value = int(item.minimum_stock or 0)
            
            if bodega_stock_value == 0:
                out_of_stock_items.append((item, category, bodega_stock_value))
            elif bodega_stock_value > 0 and bodega_stock_value <= minimum_stock_value:
                low_stock_items.append((item, category, bodega_stock_value))
        
        # Ordenar
        low_stock_items.sort(key=lambda x: x[2])  # Por stock en bodega
        out_of_stock_items.sort(key=lambda x: x[0].name)  # Por nombre
        
        # Obtener items con fechas de vencimiento próximas (próximos 90 días)
        today = get_current_local_time().date()
        days_ahead = 90
        expiry_threshold = today + timedelta(days=days_ahead)
        
        expiring_stocks = db.session.query(LocationStock, InventoryItem, CatalogAdmin).join(
            InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            LocationStock.expiry_date.isnot(None),
            LocationStock.expiry_date >= today,
            LocationStock.expiry_date <= expiry_threshold,
            LocationStock.current_stock > 0,
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        ).order_by(LocationStock.expiry_date.asc()).all()
        
        # Crear libro de Excel
        wb = openpyxl.Workbook()
        
        # Hoja 1: Stock Bajo
        ws_low = wb.active
        ws_low.title = "Stock Bajo"
        
        # Encabezados para Stock Bajo
        headers_low = ['Código', 'Nombre', 'Categoría', 'Stock Actual', 'Stock Mínimo', 'Estado']
        for col_num, header in enumerate(headers_low, 1):
            cell = ws_low.cell(row=1, column=col_num, value=header)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws_low.column_dimensions[get_column_letter(col_num)].width = 20
        
        # Datos de Stock Bajo
        for row_num, (item, category, bodega_stock) in enumerate(low_stock_items, 2):
            ws_low.cell(row=row_num, column=1, value=item.item_code or 'N/A')
            ws_low.cell(row=row_num, column=2, value=item.name)
            ws_low.cell(row=row_num, column=3, value=category.name)
            ws_low.cell(row=row_num, column=4, value=bodega_stock)
            ws_low.cell(row=row_num, column=5, value=item.minimum_stock or 0)
            ws_low.cell(row=row_num, column=6, value="Stock Bajo")
        
        # Hoja 2: Sin Stock
        ws_out = wb.create_sheet("Sin Stock")
        
        # Encabezados para Sin Stock
        headers_out = ['Código', 'Nombre', 'Categoría', 'Stock Actual', 'Stock Mínimo', 'Estado']
        for col_num, header in enumerate(headers_out, 1):
            cell = ws_out.cell(row=1, column=col_num, value=header)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="DC3545", end_color="DC3545", fill_type="solid")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws_out.column_dimensions[get_column_letter(col_num)].width = 20
        
        # Datos de Sin Stock
        for row_num, (item, category, bodega_stock) in enumerate(out_of_stock_items, 2):
            ws_out.cell(row=row_num, column=1, value=item.item_code or 'N/A')
            ws_out.cell(row=row_num, column=2, value=item.name)
            ws_out.cell(row=row_num, column=3, value=category.name)
            ws_out.cell(row=row_num, column=4, value=bodega_stock)
            ws_out.cell(row=row_num, column=5, value=item.minimum_stock or 0)
            ws_out.cell(row=row_num, column=6, value="Sin Stock")
        
        # Hoja 3: Próximos Vencimientos
        ws_exp = wb.create_sheet("Próximos Vencimientos")
        
        # Encabezados para Vencimientos
        headers_exp = ['Código', 'Nombre', 'Categoría', 'Stock', 'Lote', 'Fecha Vencimiento', 'Días Restantes']
        for col_num, header in enumerate(headers_exp, 1):
            cell = ws_exp.cell(row=1, column=col_num, value=header)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="C55A11", end_color="C55A11", fill_type="solid")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws_exp.column_dimensions[get_column_letter(col_num)].width = 20
        
        # Datos de Vencimientos
        for row_num, (location_stock, item, category) in enumerate(expiring_stocks, 2):
            days_remaining = (location_stock.expiry_date - today).days
            ws_exp.cell(row=row_num, column=1, value=item.item_code or 'N/A')
            ws_exp.cell(row=row_num, column=2, value=item.name)
            ws_exp.cell(row=row_num, column=3, value=category.name)
            ws_exp.cell(row=row_num, column=4, value=location_stock.current_stock)
            ws_exp.cell(row=row_num, column=5, value=location_stock.batch_number or 'N/A')
            ws_exp.cell(row=row_num, column=6, value=location_stock.expiry_date.strftime('%d/%m/%Y'))
            ws_exp.cell(row=row_num, column=7, value=days_remaining)
            
            # Colorear según días restantes
            if days_remaining <= 7:
                fill_color = "FF6B6B"  # Rojo
            elif days_remaining <= 30:
                fill_color = "FFD93D"  # Amarillo
            else:
                fill_color = "6BCF7F"  # Verde
            
            for col in range(1, 8):
                cell = ws_exp.cell(row=row_num, column=col)
                cell.fill = PatternFill(start_color=fill_color, end_color=fill_color, fill_type="solid")


        # Hoja 4: Stock Bajo - Proveedores
        ws_providers = wb.create_sheet("Stock - Proveedores")

        headers_providers = [
            'Código',
            'Nombre',
            'Categoría',
            'Stock Actual',
            'Stock Mínimo',
            'Proveedor',
            'Contacto del Proveedor',
            'Número de Factura',
            'Lote',
            'Fecha de Vencimiento',
            'Días Restantes'
        ]

        widths = [15, 65, 25, 18, 18, 35, 30, 30, 25, 25, 20]

        # Crear encabezados
        for col_num, header in enumerate(headers_providers, 1):
            cell = ws_providers.cell(
                row=1,
                column=col_num,
                value=header
            )
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(
                start_color="217346",
                end_color="217346",
                fill_type="solid"
            )
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center"
            )
            ws_providers.column_dimensions[
                get_column_letter(col_num)
            ].width = widths[col_num - 1]

        # Obtener IDs de los productos con stock bajo
        item_ids = [
            item.id
            for item, bodega_stock, category in items_with_bodega_stock
        ]

        # Obtener movimientos que tengan proveedor
        movements = db.session.query(InventoryMovement).filter(
            InventoryMovement.inventory_item_id.in_(item_ids),
            InventoryMovement.provider.isnot(None),
            func.trim(InventoryMovement.provider) != ''
        ).order_by(
            InventoryMovement.movement_date.desc(),
            InventoryMovement.id.desc()
        ).all()
        # Obtener stock real por producto y lote en bodega
        batch = func.coalesce(func.trim(LocationStock.batch_number), '')

        stocks_by_batch = db.session.query(
            LocationStock.inventory_item_id,
            batch.label('batch_number'),
            func.sum(LocationStock.current_stock).label('total_stock'),
            func.min(
                case(
                    (LocationStock.current_stock > 0,
                     LocationStock.expiry_date),
                    else_=None
                )
            ).label('expiry_date')
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            Location.location_type == 'BODEGA',
            Location.is_active == True
        ).group_by(
            LocationStock.inventory_item_id,
            batch
        ).all()

        # Fechas de vencimiento por producto y lote
        expiry_by_batch = {
            (stock.inventory_item_id, stock.batch_number):
                stock.expiry_date
            for stock in stocks_by_batch
        }
        # Diccionario de existencias por producto y lote
        stock_by_batch = {
            (stock.inventory_item_id, stock.batch_number):
                int(stock.total_stock or 0)
            for stock in stocks_by_batch
        }
        # Agrupar por producto, proveedor, factura y lote
        providers_by_item = {}

        for movement in movements:

            item_id = movement.inventory_item_id
            provider_name = movement.provider.strip()
            invoice_number = (movement.invoice_number or '').strip()
            batch_number = (movement.batch_number or '').strip()

            provider_key = (
                provider_name.casefold(),
                invoice_number,
                batch_number
            )

            if item_id not in providers_by_item:
                providers_by_item[item_id] = {}

            providers = providers_by_item[item_id]

            if provider_key not in providers:
                providers[provider_key] = {
                    'provider': provider_name,
                    'contact': '',
                    'invoice': invoice_number,
                    'batch': batch_number
                }

            provider_data = providers[provider_key]

            if not provider_data['contact']:
                provider_data['contact'] = (
                    movement.provider_contact or ''
                ).strip()
        # Agregar información de todos los productos
        total_stock_by_row = {}

        for item, bodega_stock, category in items_with_bodega_stock:

            providers = providers_by_item.get(item.id, {})

            # Obtener todos los lotes del producto
            item_batches = {
                batch_number: stock
                for (item_id, batch_number), stock in stock_by_batch.items()
                if item_id == item.id
            }

            # Excluir lotes con stock cero
            item_batches = {
                batch_number: stock
                for batch_number, stock in item_batches.items()
                if stock != 0
            }

            # Si todos los lotes están agotados,
            # mostrar el producto una sola vez
            if not item_batches:
                item_batches = {'': 0}

            for batch_number, batch_stock in item_batches.items():

                if bodega_stock == 0 and batch_number == '':
                    batch_providers = list(providers.values())
                else:
                    batch_providers = [
                        provider
                        for provider in providers.values()
                        if provider['batch'] == batch_number
                    ]

                provider_names = list(dict.fromkeys(
                    p['provider'] for p in batch_providers
                ))

                contacts = list(dict.fromkeys(
                    p['contact'] for p in batch_providers
                    if p['contact']
                ))

                invoices = list(dict.fromkeys(
                    p['invoice'] for p in batch_providers
                    if p['invoice']
                ))

                # Obtener fecha de vencimiento del lote
                expiry_date = expiry_by_batch.get(
                    (item.id, batch_number)
                ) if batch_stock > 0 else None

                # Calcular días restantes
                days_remaining = (
                    (expiry_date - today).days
                    if expiry_date else None
                )

                ws_providers.append([
                    item.item_code or 'N/A',
                    item.name,
                    category.name,
                    batch_stock,
                    item.minimum_stock or 0,
                    ' / '.join(provider_names) or 'Sin proveedor',
                    ' / '.join(contacts) or 'Sin contacto',
                    ' / '.join(invoices) or 'Sin factura',
                    batch_number or 'Sin lote',
                    expiry_date,
                    days_remaining
                ])


                # Formato de fecha
                ws_providers.cell(
                    row=ws_providers.max_row,
                    column=10
                ).number_format = 'dd/mm/yyyy'

                # Colorear días restantes
                if days_remaining is not None:

                    if days_remaining <= 7:
                        fill_color = "FF6B6B"
                    elif days_remaining <= 30:
                        fill_color = "FFD93D"
                    else:
                        fill_color = "6BCF7F"

                    ws_providers.cell(
                        row=ws_providers.max_row,
                        column=11
                    ).fill = PatternFill(
                        start_color=fill_color,
                        end_color=fill_color,
                        fill_type="solid"
                    )

                # Guardar stock total para calcular los colores
                total_stock_by_row[ws_providers.max_row] = int(
                    bodega_stock or 0
                )

                # Guardar stock total para calcular los colores
                total_stock_by_row[ws_providers.max_row] = int(
                    bodega_stock or 0
                )

              
        # Colorear el código según el nivel de stock
        for row_num in range(2, ws_providers.max_row + 1):

            stock_actual = total_stock_by_row[row_num]

            stock_minimo = int(
                ws_providers.cell(row=row_num, column=5).value or 0
            )

            if stock_actual < stock_minimo:
                fill_color = "FFC7CE"
                font_color = "9C0006"

            elif stock_actual == stock_minimo:
                fill_color = "FFEB9C"
                font_color = "9C6500"

            else:
                fill_color = "C6EFCE"
                font_color = "006100"

            # Aplicar color únicamente a la columna Código
            cell = ws_providers.cell(row=row_num, column=1)

            cell.fill = PatternFill(
                start_color=fill_color,
                end_color=fill_color,
                fill_type="solid"
            )

            cell.font = Font(
                bold=True,
                color=font_color
            )
        # Inmovilizar la primera fila
        ws_providers.freeze_panes = "A2"

        # Agregar filtros
        ws_providers.auto_filter.ref = ws_providers.dimensions

        # Altura del encabezado
        ws_providers.row_dimensions[1].height = 25
        
        # Crear archivo en memoria
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        # Preparar respuesta
        filename = f"reporte_inventario_{get_current_local_time().strftime('%Y%m%d_%H%M%S')}.xlsx"
        
        return Response(
            output.getvalue(),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            }
        )
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f'Error al exportar a Excel: {str(e)}', 'error')
        return redirect(url_for('inventory.reports'))

@inventory_bp.route('/reports/export/pdf')
@login_required
@require_permission('inventory', 'view')
def export_reports_pdf():
    """Exportar reportes de inventario a PDF"""
    try:
        # Calcular stock en bodega por item (igual que en reports())
        stock_in_bodega = db.session.query(
            LocationStock.inventory_item_id,
            func.sum(LocationStock.current_stock).label('total_bodega_stock')
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            and_(
                Location.location_type == 'BODEGA',
                Location.is_active == True
            )
        ).group_by(LocationStock.inventory_item_id).subquery()
        
        # Obtener todos los items activos con su stock en bodega
        items_with_bodega_stock = db.session.query(
            InventoryItem,
            func.coalesce(stock_in_bodega.c.total_bodega_stock, 0).label('bodega_stock'),
            CatalogAdmin
        ).outerjoin(
            stock_in_bodega, InventoryItem.id == stock_in_bodega.c.inventory_item_id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        ).all()
        
        # Separar items con stock bajo y sin stock
        low_stock_items = []
        out_of_stock_items = []
        
        for item, bodega_stock, category in items_with_bodega_stock:
            bodega_stock_value = int(bodega_stock or 0)
            minimum_stock_value = int(item.minimum_stock or 0)
            
            if bodega_stock_value == 0:
                out_of_stock_items.append((item, category, bodega_stock_value))
            elif bodega_stock_value > 0 and bodega_stock_value <= minimum_stock_value:
                low_stock_items.append((item, category, bodega_stock_value))
        
        # Ordenar
        low_stock_items.sort(key=lambda x: x[2])  # Por stock en bodega
        out_of_stock_items.sort(key=lambda x: x[0].name)  # Por nombre
        
        # Obtener datos
        total_items = InventoryItem.query.filter_by(is_active=True).count()
        total_value = db.session.query(
            func.sum(InventoryItem.current_stock * InventoryItem.sale_price)
        ).filter(InventoryItem.is_active == True).scalar() or 0
        
        today = get_current_local_time().date()
        days_ahead = 90
        expiry_threshold = today + timedelta(days=days_ahead)
        
        expiring_stocks = db.session.query(LocationStock, InventoryItem, CatalogAdmin).join(
            InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
        ).join(
            CatalogAdmin, InventoryItem.category_id == CatalogAdmin.id
        ).filter(
            LocationStock.expiry_date.isnot(None),
            LocationStock.expiry_date >= today,
            LocationStock.expiry_date <= expiry_threshold,
            LocationStock.current_stock > 0,
            InventoryItem.is_active == True,
            CatalogAdmin.catalog_type == 'category'
        ).order_by(LocationStock.expiry_date.asc()).all()
        
        # Crear PDF
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=0.5*inch, leftMargin=0.5*inch, topMargin=0.5*inch, bottomMargin=0.5*inch)
        
        # Estilos
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            textColor=colors.HexColor('#2c5aa0'),
            spaceAfter=20,
            alignment=TA_CENTER
        )
        
        # Contenido
        story = []
        
        # Título
        story.append(Paragraph("REPORTE DE INVENTARIO", title_style))
        story.append(Paragraph(f"Fecha: {get_current_local_time().strftime('%d/%m/%Y %H:%M')}", styles['Normal']))
        story.append(Spacer(1, 20))
        
        # Resumen
        story.append(Paragraph("RESUMEN", styles['Heading2']))
        summary_data = [
            ['Total de Ítems', str(total_items)],
            ['Valor Total', f"${total_value:,.2f}"],
            ['Ítems con Stock Bajo', str(len(low_stock_items))],
            ['Ítems Sin Stock', str(len(out_of_stock_items))],
            ['Ítems Próximos a Vencer', str(len(expiring_stocks))]
        ]
        summary_table = Table(summary_data, colWidths=[3*inch, 2*inch])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4472C4')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        story.append(summary_table)
        story.append(Spacer(1, 20))
        
        # Stock Bajo
        if low_stock_items:
            story.append(Paragraph("ÍTEMS CON STOCK BAJO", styles['Heading2']))
            story.append(Paragraph(f"Total: {len(low_stock_items)} ítems", styles['Normal']))
            story.append(Spacer(1, 10))
            
            low_stock_data = [['Código', 'Nombre', 'Categoría', 'Stock Actual', 'Stock Mínimo', 'Estado']]
            for item, category, bodega_stock in low_stock_items:
                low_stock_data.append([
                    item.item_code or 'N/A',
                    item.name[:40] if len(item.name) > 40 else item.name,
                    category.name[:25] if len(category.name) > 25 else category.name,
                    str(bodega_stock),
                    str(item.minimum_stock or 0),
                    "Stock Bajo"
                ])
            
            low_stock_table = Table(low_stock_data, colWidths=[0.9*inch, 2.2*inch, 1.1*inch, 0.9*inch, 0.9*inch, 0.9*inch])
            low_stock_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FF6B6B')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('ALIGN', (3, 1), (4, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                ('TOPPADDING', (0, 0), (-1, 0), 10),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
                ('TOPPADDING', (0, 1), (-1, -1), 6),
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')
            ]))
            story.append(low_stock_table)
            story.append(PageBreak())
        
        # Items Sin Stock
        if out_of_stock_items:
            story.append(Paragraph("ÍTEMS SIN STOCK", styles['Heading2']))
            story.append(Paragraph(f"Total: {len(out_of_stock_items)} ítems", styles['Normal']))
            story.append(Spacer(1, 10))
            
            out_of_stock_data = [['Código', 'Nombre', 'Categoría', 'Stock Actual', 'Stock Mínimo', 'Estado']]
            for item, category, bodega_stock in out_of_stock_items:
                out_of_stock_data.append([
                    item.item_code or 'N/A',
                    item.name[:40] if len(item.name) > 40 else item.name,
                    category.name[:25] if len(category.name) > 25 else category.name,
                    str(bodega_stock),
                    str(item.minimum_stock or 0),
                    "Sin Stock"
                ])
            
            out_of_stock_table = Table(out_of_stock_data, colWidths=[0.9*inch, 2.2*inch, 1.1*inch, 0.9*inch, 0.9*inch, 0.9*inch])
            out_of_stock_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#DC3545')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('ALIGN', (3, 1), (4, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                ('TOPPADDING', (0, 0), (-1, 0), 10),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
                ('TOPPADDING', (0, 1), (-1, -1), 6),
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')
            ]))
            story.append(out_of_stock_table)
            story.append(PageBreak())
        
        # Próximos Vencimientos
        if expiring_stocks:
            story.append(Paragraph("PRÓXIMOS VENCIMIENTOS", styles['Heading2']))
            story.append(Paragraph(f"Total: {len(expiring_stocks)} ítems", styles['Normal']))
            story.append(Spacer(1, 10))
            
            expiring_data = [['Código', 'Nombre', 'Categoría', 'Stock', 'Lote', 'Fecha Vencimiento', 'Días Restantes']]
            for location_stock, item, category in expiring_stocks:
                days_remaining = (location_stock.expiry_date - today).days
                status_text = f"{days_remaining} días"
                if days_remaining < 0:
                    status_text = f"Vencido ({-days_remaining} días)"
                elif days_remaining == 0:
                    status_text = "Vence hoy"
                
                expiring_data.append([
                    item.item_code or 'N/A',
                    item.name[:35] if len(item.name) > 35 else item.name,
                    category.name[:20] if len(category.name) > 20 else category.name,
                    str(location_stock.current_stock),
                    location_stock.batch_number or 'N/A',
                    location_stock.expiry_date.strftime('%d/%m/%Y'),
                    status_text
                ])
            
            expiring_table = Table(expiring_data, colWidths=[0.8*inch, 2*inch, 1*inch, 0.7*inch, 1*inch, 1*inch, 1*inch])
            expiring_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#C55A11')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('ALIGN', (3, 1), (3, -1), 'CENTER'),
                ('ALIGN', (6, 1), (6, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                ('TOPPADDING', (0, 0), (-1, 0), 10),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
                ('TOPPADDING', (0, 1), (-1, -1), 6),
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')
            ]))
            story.append(expiring_table)
        
        # Construir PDF
        doc.build(story)
        buffer.seek(0)
        
        # Preparar respuesta
        filename = f"reporte_inventario_{get_current_local_time().strftime('%Y%m%d_%H%M%S')}.pdf"
        
        return Response(
            buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/pdf'
            }
        )
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f'Error al exportar a PDF: {str(e)}', 'error')
        return redirect(url_for('inventory.reports'))


@inventory_bp.route('/items/<int:item_id>/movements')
@login_required
@require_permission('inventory', 'view')
def item_movements(item_id):
    """Bitácora de movimientos de un item específico"""
    item = InventoryItem.query.get_or_404(item_id)
    
    # Obtener parámetros de filtro
    page = request.args.get('page', 1, type=int)
    movement_type = request.args.get('type', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    
    # Construir query base
    query = InventoryMovement.query.filter_by(inventory_item_id=item_id)
    
    # Aplicar filtros
    if movement_type:
        query = query.filter_by(movement_type=movement_type)
    
    if date_from:
        try:
            date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
            query = query.filter(InventoryMovement.movement_date >= date_from_obj)
        except ValueError:
            pass
    
    if date_to:
        try:
            date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
            # Incluir todo el día
            date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
            query = query.filter(InventoryMovement.movement_date <= date_to_obj)
        except ValueError:
            pass
    
    # Ordenar por fecha descendente (más recientes primero)
    query = query.order_by(InventoryMovement.movement_date.desc())
    
    # Paginación
    movements = query.paginate(
        page=page, 
        per_page=20, 
        error_out=False
    )
    
    # Obtener tipos de movimiento disponibles
    movement_types = db.session.query(InventoryMovement.movement_type).distinct().all()
    movement_types = [mt[0] for mt in movement_types if mt[0]]
    
    # Calcular estadísticas
    # Incluir tanto 'ingreso' como 'entrada' para los ingresos
    total_entries = InventoryMovement.query.filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type.in_(['ingreso', 'entrada'])
    ).with_entities(db.func.sum(InventoryMovement.quantity)).scalar() or 0
    
    total_exits = InventoryMovement.query.filter_by(
        inventory_item_id=item_id, 
        movement_type='egreso'
    ).with_entities(db.func.sum(InventoryMovement.quantity)).scalar() or 0
    
    # Usar el método del modelo que calcula correctamente el stock (incluye todos los tipos de movimientos)
    current_stock = item.get_current_stock()
    
    return render_template('inventory/item_movements.html',
                         item=item,
                         movements=movements,
                         movement_types=movement_types,
                         current_filters={
                             'type': movement_type,
                             'date_from': date_from,
                             'date_to': date_to
                         },
                         stats={
                             'total_entries': total_entries,
                             'total_exits': total_exits,
                             'current_stock': current_stock
                         })


# ID de bodega para seguimiento (mismo criterio que módulo movimientos)
BODEGA_ID_SEGUIMIENTO = 1


def _movement_changes_bodega_balance(movement, bodega_id=1):
    """True si el movimiento altera el saldo de bodega en la misma lógica que la bitácora seguimiento."""
    t = (movement.movement_type or '').strip().lower()
    if t in ('ingreso', 'entrada'):
        return True
    if t in ('egreso', 'consumo', 'vencimiento', 'perdida'):
        return True
    if t == 'transferencia':
        if movement.from_location_id == bodega_id:
            return True
        if movement.to_location_id == bodega_id:
            return True
    return False


def _bodega_despues_explicit(movement, antes, bodega_id=1):
    """Saldo bodega después del movimiento dado un 'antes' (misma regla que _stock_bodega_despues)."""
    if antes is None:
        return None
    qty = movement.quantity or 0
    t = (movement.movement_type or '').strip().lower()
    if t in ('ingreso', 'entrada'):
        return int(antes) + int(qty)
    if t in ('egreso', 'consumo', 'vencimiento', 'perdida'):
        return int(antes) - int(qty)
    if t == 'transferencia':
        if movement.from_location_id == bodega_id:
            return int(antes) - int(qty)
        if movement.to_location_id == bodega_id:
            return int(antes) + int(qty)
    return None


def _stock_bodega_despues(movement, bodega_id=1):
    """Calcula stock en bodega después del movimiento. Usa stock_before_bodega si está guardado."""
    antes = getattr(movement, 'stock_before_bodega', None)
    return _bodega_despues_explicit(movement, antes, bodega_id)


def _parse_seguimiento_lote_param(lote_param):
    """Convierte parámetro lote (query/body) al filtro interno de item_seguimiento."""
    if lote_param is None:
        lote_param = ''
    if lote_param == '' or str(lote_param).lower() in ('todos', 'all'):
        return None
    if str(lote_param).strip().upper() in ('SIN_LOTE', 'SIN LOTE') or lote_param == '__sin_lote__':
        return '__sin_lote__'
    return str(lote_param).strip().upper()


def _seguimiento_movements_query(item_id, lote_filter):
    q = InventoryMovement.query.filter(InventoryMovement.inventory_item_id == item_id)
    if lote_filter is not None:
        if lote_filter == '__sin_lote__':
            q = q.filter(
                or_(
                    InventoryMovement.batch_number.is_(None),
                    InventoryMovement.batch_number == '',
                    db.func.upper(InventoryMovement.batch_number).in_(('SIN_LOTE', 'SIN LOTE'))
                )
            )
        else:
            q = q.filter(db.func.upper(InventoryMovement.batch_number) == lote_filter)
    return q.order_by(InventoryMovement.movement_date.asc(), InventoryMovement.id.asc())


def propagate_stock_before_bodega_chain(movements, edit_index, new_before, bodega_id=1):
    """
    Actualiza stock_before_bodega desde movements[edit_index] en adelante para movimientos
    que cambian saldo de bodega. Antes de edit_index se infiere cadena con stock_before existente
    o continuando desde el último saldo calculado.
    Retorna (ok, mensaje_error).
    """
    if edit_index < 0 or edit_index >= len(movements):
        return False, 'Índice de movimiento inválido.'
    try:
        new_before = int(new_before)
    except (TypeError, ValueError):
        return False, 'El valor debe ser un número entero.'
    if new_before < 0:
        return False, 'El saldo anterior no puede ser negativo.'

    last_after = None
    for j in range(edit_index):
        m = movements[j]
        if not _movement_changes_bodega_balance(m, bodega_id):
            continue
        antes = m.stock_before_bodega
        if antes is None:
            antes = last_after
        if antes is None:
            continue
        d = _bodega_despues_explicit(m, antes, bodega_id)
        if d is not None:
            last_after = d

    m_ed = movements[edit_index]
    if not _movement_changes_bodega_balance(m_ed, bodega_id):
        return False, 'Este movimiento no altera el saldo de bodega en esta vista; no se corrige aquí.'

    m_ed.stock_before_bodega = new_before
    last_after = _bodega_despues_explicit(m_ed, new_before, bodega_id)
    if last_after is None:
        return False, 'No se pudo calcular el saldo posterior a este movimiento.'

    for j in range(edit_index + 1, len(movements)):
        m = movements[j]
        if not _movement_changes_bodega_balance(m, bodega_id):
            continue
        m.stock_before_bodega = last_after
        d = _bodega_despues_explicit(m, last_after, bodega_id)
        if d is None:
            break
        last_after = d

    return True, None


@inventory_bp.route('/items/<int:item_id>/seguimiento')
@login_required
@require_permission('inventory', 'view')
def item_seguimiento(item_id):
    """Seguimiento cronológico de movimientos del ítem: ingresos, egresos, transferencias. Filtro por lote."""
    item = InventoryItem.query.get_or_404(item_id)
    bodega_id = BODEGA_ID_SEGUIMIENTO

    # Lotes distintos (movimientos + location_stock bodega)
    batches_mov = db.session.query(InventoryMovement.batch_number).filter(
        InventoryMovement.inventory_item_id == item_id
    ).distinct().all()
    batches_loc = db.session.query(LocationStock.batch_number).filter(
        LocationStock.inventory_item_id == item_id,
        LocationStock.location_id == bodega_id
    ).distinct().all()
    lotes_set = set()
    for (b,) in batches_mov + batches_loc:
        if b is None or (isinstance(b, str) and b.strip().upper() in ('SIN_LOTE', 'SIN LOTE', '')):
            lotes_set.add(None)
        else:
            lotes_set.add((b.strip().upper() if isinstance(b, str) else b))
    lotes_list = sorted([x for x in lotes_set if x is not None]) + [None]  # None = "SIN LOTE"

    # Filtro por lote (query param lote)
    lote_param = request.args.get('lote', '')
    lote_filter = _parse_seguimiento_lote_param(lote_param)
    if lote_filter is None:
        lote_actual_label = 'Todos'
    elif lote_filter == '__sin_lote__':
        lote_actual_label = 'SIN LOTE'
    else:
        lote_actual_label = lote_filter

    query = _seguimiento_movements_query(item_id, lote_filter).options(
        joinedload(InventoryMovement.from_location),
        joinedload(InventoryMovement.to_location),
        joinedload(InventoryMovement.from_emergency_bag),
        joinedload(InventoryMovement.to_emergency_bag)
    )

    has_stock_bodega_column = True
    try:
        movements = query.all()
    except OperationalError as e:
        if 'stock_before_bodega' not in (str(e) or ''):
            raise
        # La columna no existe aún en la BD: cargar solo columnas existentes
        try:
            insp = sqla_inspect(db.engine)
            db_cols = [c['name'] for c in insp.get_columns('inventory_movements')]
        except Exception:
            db_cols = []
        # load_only() requiere atributos del modelo (InstrumentedAttribute), no Column de la tabla
        load_columns = [getattr(InventoryMovement, name) for name in db_cols if hasattr(InventoryMovement, name)]
        if load_columns:
            query_fallback = _seguimiento_movements_query(item_id, lote_filter).options(
                load_only(*load_columns),
                joinedload(InventoryMovement.from_location),
                joinedload(InventoryMovement.to_location),
                joinedload(InventoryMovement.from_emergency_bag),
                joinedload(InventoryMovement.to_emergency_bag)
            )
            movements = query_fallback.all()
        else:
            movements = []
        has_stock_bodega_column = False

    # Enriquecer con "bodega después" calculado (solo si tenemos la columna; deferred puede hacer lazy load y fallar si no existe)
    can_edit_bitacora_bodega = False
    if current_user.is_authenticated and hasattr(current_user, 'has_permission'):
        can_edit_bitacora_bodega = current_user.has_permission('inventory', 'edit')

    for m in movements:
        m._affects_bodega_for_bitacora = _movement_changes_bodega_balance(m, bodega_id)
        if has_stock_bodega_column:
            try:
                m._bodega_despues = _stock_bodega_despues(m, bodega_id)
            except OperationalError:
                has_stock_bodega_column = False
                m._bodega_despues = None
        else:
            m._bodega_despues = None

    template = render_template(
        'inventory/item_seguimiento.html',
        item=item,
        movements=movements,
        lotes_list=lotes_list,
        lote_actual=lote_filter,
        lote_actual_label=lote_actual_label,
        bodega_id=bodega_id,
        has_stock_bodega_column=has_stock_bodega_column,
        can_edit_bitacora_bodega=can_edit_bitacora_bodega,
        ajustar_bitacora_url=url_for('inventory.item_seguimiento_ajustar_bitacora_bodega', item_id=item_id),
    )
    return html_response_no_cache(template)


@inventory_bp.route('/items/<int:item_id>/seguimiento/ajustar-bitacora-bodega', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def item_seguimiento_ajustar_bitacora_bodega(item_id):
    """
    Corrige stock_before_bodega en uno o más movimientos (propagación hacia abajo en el tiempo)
    y sincroniza location_stock desde la cadena de movimientos. No crea ingresos/egresos nuevos.
    """
    InventoryItem.query.get_or_404(item_id)
    if not request.is_json:
        return jsonify({'success': False, 'error': 'Se requiere cuerpo JSON.'}), 400
    data = request.get_json() or {}
    movement_id = data.get('movement_id')
    lote_raw = data.get('lote', '')
    try:
        new_val = int(data['stock_before_bodega'])
    except (KeyError, TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Indique stock_before_bodega (entero).'}), 400
    try:
        movement_id = int(movement_id)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'movement_id inválido.'}), 400

    movement = InventoryMovement.query.get_or_404(movement_id)
    if movement.inventory_item_id != item_id:
        return jsonify({'success': False, 'error': 'El movimiento no pertenece a este ítem.'}), 403

    lote_filter = _parse_seguimiento_lote_param(lote_raw)
    if lote_filter is None:
        return jsonify({
            'success': False,
            'error': 'Seleccione un lote en el filtro del seguimiento antes de corregir (no use «Todos los lotes»).'
        }), 400
    movements = _seguimiento_movements_query(item_id, lote_filter).all()
    edit_index = None
    for idx, m in enumerate(movements):
        if m.id == movement_id:
            edit_index = idx
            break
    if edit_index is None:
        return jsonify({'success': False, 'error': 'El movimiento no coincide con el filtro de lote enviado.'}), 400

    try:
        ok, err = propagate_stock_before_bodega_chain(movements, edit_index, new_val, BODEGA_ID_SEGUIMIENTO)
        if not ok:
            db.session.rollback()
            return jsonify({'success': False, 'error': err}), 400
        db.session.commit()
    except OperationalError as e:
        db.session.rollback()
        if 'stock_before_bodega' in (str(e) or ''):
            return jsonify({'success': False, 'error': 'La columna stock_before_bodega no está disponible en la base de datos.'}), 400
        raise

    sync_ok, sync_err = sync_location_stock_from_movements_for_item(item_id)
    if not sync_ok:
        return jsonify({'success': False, 'error': sync_err or 'Error al sincronizar stock en ubicaciones.'}), 500

    return jsonify({'success': True, 'message': 'Bitácora actualizada y stock en bodega sincronizado.'})


@inventory_bp.route('/api/items/<int:item_id>/movements')
@login_required
@require_permission('inventory', 'view')
def api_item_movements(item_id):
    """API endpoint para obtener movimientos y estadísticas actualizadas de un item"""
    try:
        item = InventoryItem.query.get_or_404(item_id)
        
        # Obtener parámetros de filtro
        page = request.args.get('page', 1, type=int)
        movement_type = request.args.get('type', '')
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')
        
        # Construir query base
        query = InventoryMovement.query.filter_by(inventory_item_id=item_id)
        
        # Aplicar filtros
        if movement_type:
            query = query.filter_by(movement_type=movement_type)
        
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(InventoryMovement.movement_date >= date_from_obj)
            except ValueError:
                pass
        
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
                date_to_obj = date_to_obj.replace(hour=23, minute=59, second=59)
                query = query.filter(InventoryMovement.movement_date <= date_to_obj)
            except ValueError:
                pass
        
        # Ordenar por fecha descendente
        query = query.order_by(InventoryMovement.movement_date.desc())
        
        # Paginación
        movements = query.paginate(
            page=page, 
            per_page=20, 
            error_out=False
        )
        
        # Calcular estadísticas
        total_entries = InventoryMovement.query.filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type.in_(['ingreso', 'entrada'])
        ).with_entities(db.func.sum(InventoryMovement.quantity)).scalar() or 0
        
        total_exits = InventoryMovement.query.filter_by(
            inventory_item_id=item_id, 
            movement_type='egreso'
        ).with_entities(db.func.sum(InventoryMovement.quantity)).scalar() or 0
        
        # Usar el método del modelo que calcula correctamente el stock (incluye todos los tipos de movimientos)
        current_stock = item.get_current_stock()
        
        # Serializar movimientos
        movements_data = []
        for movement in movements.items:
            movements_data.append({
                'id': movement.id,
                'movement_type': movement.movement_type,
                'quantity': float(movement.quantity),
                'unit_price': float(movement.unit_price) if movement.unit_price else None,
                'total_cost': float(movement.calculate_total_cost()) if movement.unit_price else None,
                'batch_number': movement.batch_number or None,
                'expiry_date': movement.expiry_date.strftime('%d/%m/%Y') if movement.expiry_date else None,
                'provider': movement.provider or None,
                'provider_contact': movement.provider_contact or None,
                'manufacturer': movement.manufacturer or None,
                'movement_date': movement.movement_date.strftime('%d/%m/%Y %H:%M'),
                'notes': movement.notes or None
            })
        
        response = jsonify({
            'success': True,
            'item': {
                'id': item.id,
                'name': item.name,
                'item_code': item.item_code,
                'unit_measure': item.unit_measure,
                'sale_price': float(item.sale_price) if item.sale_price else None
            },
            'movements': movements_data,
            'pagination': {
                'page': movements.page,
                'pages': movements.pages,
                'per_page': movements.per_page,
                'total': movements.total,
                'has_prev': movements.has_prev,
                'has_next': movements.has_next,
                'prev_num': movements.prev_num if movements.has_prev else None,
                'next_num': movements.next_num if movements.has_next else None
            },
            'stats': {
                'total_entries': float(total_entries),
                'total_exits': float(total_exits),
                'current_stock': float(current_stock)
            }
        })
        
        # Agregar headers para evitar caché
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al obtener movimientos: {str(e)}'
        }), 500


@inventory_bp.route('/api/bag-batches/<int:item_id>')
@login_required
@require_permission('inventory', 'view')
def get_bag_available_batches(item_id):
    """Obtener lotes disponibles de un producto para asignar a maletas"""
    try:
        # Verificar que el producto existe
        item = InventoryItem.query.get_or_404(item_id)
        
        # Obtener todos los movimientos de ingreso del producto
        ingress_movements = InventoryMovement.query.filter_by(
            inventory_item_id=item_id,
            movement_type='ingreso'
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
                    'available_quantity': 0,
                    'movement_date': movement.movement_date.strftime('%d/%m/%Y')
                }
            
            # Sumar cantidad de ingreso
            batch_stock[batch_number]['available_quantity'] += movement.quantity
        
        # Restar egresos por lote
        egress_movements = InventoryMovement.query.filter_by(
            inventory_item_id=item_id,
            movement_type='egreso'
        ).all()
        
        for movement in egress_movements:
            batch_number = movement.batch_number or 'SIN_LOTE'
            if batch_number in batch_stock:
                batch_stock[batch_number]['available_quantity'] -= movement.quantity
        
        # Restar transferencias a maletas por lote
        transfer_movements = InventoryMovement.query.filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type == 'transferencia'
        ).all()
        
        for movement in transfer_movements:
            batch_number = movement.batch_number or 'SIN_LOTE'
            if batch_number in batch_stock:
                to_location = movement.to_location
                if to_location and to_location.location_type in ['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION']:
                    batch_stock[batch_number]['available_quantity'] -= movement.quantity
        
        # Filtrar solo lotes con stock disponible
        available_batches = []
        for batch_data in batch_stock.values():
            if batch_data['available_quantity'] > 0:
                available_batches.append(batch_data)
        
        # Ordenar por fecha de vencimiento (FIFO)
        available_batches.sort(key=lambda x: x['expiry_date'] if x['expiry_date'] != 'No especificado' else '9999-12-31')
        
        return jsonify({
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
        return jsonify({'success': False, 'error': str(e)}), 500


@inventory_bp.route('/emergency-bags/<int:bag_id>/add-batch-product', methods=['POST'])
@login_required
@require_permission('inventory', 'create')
def add_batch_product_to_bag(bag_id):
    """Agregar producto por lotes a una maleta de emergencia con movimientos de transferencia"""
    try:
        data = request.get_json()
        inventory_item_id = data.get('inventory_item_id')
        batch_assignments = data.get('batch_assignments', [])  # Lista de {batch_number, quantity}
        notes = data.get('notes', '')
        
        if not inventory_item_id:
            return jsonify({'success': False, 'error': 'ID de producto requerido'})
        
        if not batch_assignments:
            return jsonify({'success': False, 'error': 'Debe asignar al menos un lote'})
        
        # Verificar que la maleta existe y está activa
        bag = EmergencyBag.query.get_or_404(bag_id)
        if not bag.is_active:
            return jsonify({'success': False, 'error': 'No puede agregar productos a una maleta desactivada. Reactívela desde la lista.'}), 403
        
        # Verificar que el producto existe
        medical_item = InventoryItem.query.get_or_404(inventory_item_id)
        
        # Obtener la bodega principal para validar stock (locations = solo bodega; maletas = emergency_bags)
        from models.location import LocationStock
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        if not warehouse:
            return jsonify({'success': False, 'error': 'No se encontró una bodega activa'}), 500
        
        # Validar que las cantidades no excedan el stock disponible por lote (y fabricante si aplica)
        for assignment in batch_assignments:
            batch_number = assignment.get('batch_number')
            quantity = assignment.get('quantity', 0)
            manufacturer_assignment = assignment.get('manufacturer')
            
            if quantity <= 0:
                batch_display = batch_number if batch_number else 'SIN LOTE'
                return jsonify({'success': False, 'error': f'Cantidad debe ser mayor a 0 para el lote {batch_display}'})
            
            normalized_batch = None
            if batch_number:
                batch_upper = batch_number.strip().upper()
                if batch_upper not in ('SIN_LOTE', 'SIN LOTE', ''):
                    normalized_batch = batch_number.strip()
            
            if normalized_batch is None:
                q_ls = LocationStock.query.filter(
                    LocationStock.location_id == warehouse.id,
                    LocationStock.inventory_item_id == inventory_item_id,
                    or_(
                        LocationStock.batch_number.is_(None),
                        LocationStock.batch_number == '',
                        LocationStock.batch_number == 'SIN_LOTE',
                        LocationStock.batch_number == 'SIN LOTE'
                    )
                )
            else:
                q_ls = LocationStock.query.filter(
                    LocationStock.location_id == warehouse.id,
                    LocationStock.inventory_item_id == inventory_item_id,
                    func.upper(LocationStock.batch_number) == normalized_batch.upper()
                )
            if manufacturer_assignment and getattr(LocationStock, 'manufacturer', None) is not None:
                mfr_n = _normalize_manufacturer_upper(manufacturer_assignment)
                # Fabricante con valor real: filtrar por coincidencia exacta
                if mfr_n and mfr_n not in ('SIN FABRICANTE', 'N/A', 'SIN ESPECIFICAR', 'NO ESPECIFICADO'):
                    q_ls = q_ls.filter(func.upper(LocationStock.manufacturer) == mfr_n)
                else:
                    # Placeholder o "Sin fabricante" → debe coincidir con NULL/vacío en BD (null con null)
                    q_ls = q_ls.filter(
                        or_(
                            LocationStock.manufacturer.is_(None),
                            LocationStock.manufacturer == ''
                        )
                    )
            elif getattr(LocationStock, 'manufacturer', None) is not None:
                # No se envió fabricante (None o ''): igual debe coincidir con NULL/vacío en BD (null con null)
                q_ls = q_ls.filter(
                    or_(
                        LocationStock.manufacturer.is_(None),
                        LocationStock.manufacturer == ''
                    )
                )
            location_stock = q_ls.first()
            
            available_stock = location_stock.current_stock if location_stock else 0
            if available_stock < quantity:
                batch_display = batch_number if batch_number else 'SIN LOTE'
                err_body = {
                    'success': False,
                    'error': f'Stock insuficiente en lote {batch_display}. Disponible: {available_stock}'
                }
                if _duplicate_lote_row_count_bodega_inv(inventory_item_id, batch_number, warehouse.id) >= 2:
                    err_body['suggest_lote_merge'] = True
                    err_body['inventory_item_id'] = inventory_item_id
                return jsonify(err_body)
        
        # Calcular cantidad total
        total_quantity = sum(assignment.get('quantity', 0) for assignment in batch_assignments)
        
        # Crear EmergencyBagItem separado para cada lote
        for assignment in batch_assignments:
            batch_number = assignment.get('batch_number')
            quantity = assignment.get('quantity', 0)
            manufacturer_assignment = assignment.get('manufacturer')
            
            batch_number_normalized = None
            if batch_number:
                batch_upper = batch_number.strip().upper()
                if batch_upper not in ('SIN_LOTE', 'SIN LOTE', ''):
                    batch_number_normalized = batch_number.strip()
            
            q_existing = EmergencyBagItem.query.filter_by(
                emergency_bag_id=bag_id,
                inventory_item_id=inventory_item_id
            )
            if batch_number_normalized:
                q_existing = q_existing.filter(func.upper(EmergencyBagItem.batch_number) == batch_number_normalized.upper())
            else:
                q_existing = q_existing.filter(
                    or_(EmergencyBagItem.batch_number.is_(None), EmergencyBagItem.batch_number == '')
                )
            mfr_for_db = None
            if manufacturer_assignment:
                mfr_n = _normalize_manufacturer_upper(manufacturer_assignment)
                if mfr_n and mfr_n not in ('SIN FABRICANTE', 'N/A', 'SIN ESPECIFICAR', 'NO ESPECIFICADO'):
                    mfr_for_db = mfr_n
            if getattr(EmergencyBagItem, 'manufacturer', None) is not None:
                if mfr_for_db:
                    q_existing = q_existing.filter(func.upper(EmergencyBagItem.manufacturer) == mfr_for_db)
                else:
                    q_existing = q_existing.filter(
                        or_(EmergencyBagItem.manufacturer.is_(None), EmergencyBagItem.manufacturer == '')
                    )
            existing_item = EmergencyBagItem.find_existing_in_query(q_existing)
            
            if existing_item:
                existing_item.quantity += quantity
                if notes:
                    existing_item.notes = notes
            else:
                new_bag_item = EmergencyBagItem(
                    emergency_bag_id=bag_id,
                    inventory_item_id=inventory_item_id,
                    quantity=quantity,
                    batch_number=batch_number_normalized,
                    manufacturer=mfr_for_db,
                    notes=notes
                )
                db.session.add(new_bag_item)
        
        # Lista para guardar los movimientos creados
        created_movements = []
        
        # Crear movimientos de transferencia por cada lote
        for assignment in batch_assignments:
            batch_number = assignment.get('batch_number')
            quantity = assignment.get('quantity', 0)
            
            # Normalizar batch_number para búsqueda y guardado: tratar "SIN LOTE" y "SIN_LOTE" como equivalentes
            batch_number_for_search = batch_number
            batch_number_to_save = batch_number
            if batch_number:
                batch_upper = batch_number.strip().upper()
                if batch_upper in ('SIN_LOTE', 'SIN LOTE', ''):
                    batch_number_for_search = None  # Buscar por None en la BD
                    batch_number_to_save = None  # Guardar como None en la BD
            
            # Obtener información del lote original del ingreso
            # Para lotes sin número, buscar movimientos con batch_number None o variaciones
            if batch_number_for_search is None:
                original_movement = InventoryMovement.query.filter(
                    InventoryMovement.inventory_item_id == inventory_item_id,
                    InventoryMovement.movement_type == 'ingreso',
                    or_(
                        InventoryMovement.batch_number.is_(None),
                        InventoryMovement.batch_number == '',
                        InventoryMovement.batch_number == 'SIN_LOTE',
                        InventoryMovement.batch_number == 'SIN LOTE'
                    )
                ).first()
            else:
                original_movement = InventoryMovement.query.filter(
                    InventoryMovement.inventory_item_id == inventory_item_id,
                    InventoryMovement.movement_type == 'ingreso',
                    InventoryMovement.batch_number == batch_number_for_search
                ).first()
            
            # Obtener metadatos completos del lote desde bodega
            batch_metadata = get_batch_metadata(inventory_item_id, batch_number_to_save, location_id=warehouse.id)
            # Bitácora: total del lote en bodega antes del movimiento (no solo una fila por fabricante)
            stock_before_bodega_val = get_bodega_stock_for_batch(
                inventory_item_id, batch_number_to_save, bodega_id=warehouse.id
            )
            # Crear movimiento de transferencia manteniendo información del lote original
            transfer_movement = InventoryMovement(
                inventory_item_id=inventory_item_id,
                movement_type='transferencia',
                quantity=quantity,
                unit_price=batch_metadata['unit_price'] or (original_movement.unit_price if original_movement else None),
                batch_number=batch_number_to_save,  # Usar el batch_number normalizado
                manufacturer=batch_metadata['manufacturer'] or (original_movement.manufacturer if original_movement else None),
                expiry_date=batch_metadata['expiry_date'] or (original_movement.expiry_date if original_movement else None),
                provider=batch_metadata['provider'] or (original_movement.provider if original_movement else None),
                provider_contact=batch_metadata['provider_contact'] or (original_movement.provider_contact if original_movement else None),
                notes=f"[TRANSFERENCIA A MALETA] {bag.name} - {notes}".strip(),
                movement_date=get_current_local_time().replace(tzinfo=None),
                created_by=current_user.id,
                from_location_id=warehouse.id,
                to_location_id=None,
                from_emergency_bag_id=None,
                to_emergency_bag_id=bag_id,
                stock_before_bodega=stock_before_bodega_val
            )
            db.session.add(transfer_movement)
            created_movements.append(transfer_movement)
        
        # Restar directamente de LocationStock por lote y fabricante (NO recalcular para no encerar)
        for assignment in batch_assignments:
            batch_number = assignment.get('batch_number')
            quantity = assignment.get('quantity', 0)
            batch_norm = normalize_batch_for_save(batch_number)
            manufacturer = assignment.get('manufacturer')
            if not subtract_transfer_from_bodega(inventory_item_id, batch_norm, quantity, bodega_id=warehouse.id, manufacturer=manufacturer):
                db.session.rollback()
                err_body = {
                    'success': False,
                    'error': f'No hay stock suficiente del lote {batch_number or "SIN LOTE"} en bodega'
                }
                if _duplicate_lote_row_count_bodega_inv(inventory_item_id, batch_norm, warehouse.id) >= 2:
                    err_body['suggest_lote_merge'] = True
                    err_body['inventory_item_id'] = inventory_item_id
                return jsonify(err_body), 400
        
        db.session.commit()
        
        InventoryMovement.update_item_stock(inventory_item_id)
        
        # Refrescar para obtener valores actualizados
        db.session.refresh(medical_item)
        bodega_stock_updated = medical_item.get_bodega_stock_only()
        
        # Calcular stock total en maleta
        total_maleta_stock = sum(assignment.get('quantity', 0) for assignment in batch_assignments)
        
        response = jsonify({
            'success': True,
            'message': f'Producto agregado exitosamente con {len(batch_assignments)} lote(s)',
            'bodega_stock': bodega_stock_updated,
            'maleta_stock': total_maleta_stock,
            'total_quantity': total_quantity,
            'inventory_item_id': inventory_item_id
        })
        
        # Agregar headers para evitar caché
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


# Alejandro Duque - 01/12/2026
def get_batch_metadata(
    inventory_item_id,
    batch_number,
    location_id=None,
    manufacturer=None
):
    """Obtener metadatos por producto, lote y fabricante."""

    metadata = {
        'manufacturer': None,
        'expiry_date': None,
        'provider': None,
        'provider_contact': None,
        'unit_price': None
    }

    normalized_batch = normalize_batch_for_save(batch_number)
    normalized_manufacturer = _normalize_manufacturer_upper(manufacturer)

    if normalized_batch in ('NONE', 'NULL'):
        normalized_batch = None

    if normalized_manufacturer in (
        '', 'SIN FABRICANTE', 'N/A',
        'SIN ESPECIFICAR', 'NO ESPECIFICADO'
    ):
        normalized_manufacturer = None

    metadata['manufacturer'] = normalized_manufacturer

    def filter_batch(query, model):
        if normalized_batch is not None:
            return query.filter(
                func.upper(func.trim(model.batch_number)) == normalized_batch
            )

        return query.filter(
            or_(
                model.batch_number.is_(None),
                func.upper(func.trim(model.batch_number)).in_(
                    ['', 'SIN_LOTE', 'SIN LOTE', 'NONE', 'NULL']
                )
            )
        )

    def filter_manufacturer(query, model, manufacturer_value):
        if manufacturer_value is not None:
            return query.filter(
                func.upper(func.trim(model.manufacturer)) == manufacturer_value
            )

        return query.filter(
            or_(
                model.manufacturer.is_(None),
                func.upper(func.trim(model.manufacturer)).in_(
                    ['', 'SIN FABRICANTE', 'N/A',
                     'SIN ESPECIFICAR', 'NO ESPECIFICADO']
                )
            )
        )

    # 1. Consultar existencias actuales
    if location_id is not None:

        query = LocationStock.query.filter_by(
            location_id=location_id,
            inventory_item_id=inventory_item_id
        )

        query = filter_batch(query, LocationStock)

        if manufacturer is not None:
            query = filter_manufacturer(
                query,
                LocationStock,
                normalized_manufacturer
            )

        stocks = query.order_by(
            LocationStock.current_stock.desc(),
            LocationStock.id.asc()
        ).all()

        manufacturers = {
            _normalize_manufacturer_upper(stock.manufacturer)
            for stock in stocks
        }

        if len(manufacturers) > 1:
            raise ValueError(
                "El lote tiene varios fabricantes. "
                "Debe especificar el fabricante."
            )

        if stocks:
            location_stock = stocks[0]

            metadata['manufacturer'] = _normalize_manufacturer_upper(
                location_stock.manufacturer
            )

            expiry_dates = {
                stock.expiry_date
                for stock in stocks
                if stock.expiry_date is not None
            }

            if len(expiry_dates) > 1:
                raise ValueError(
                    "El lote tiene varias fechas de vencimiento."
                )

            metadata['expiry_date'] = next(
                iter(expiry_dates), None
            )

    # 2. Complementar información desde ingresos históricos
    query = InventoryMovement.query.filter(
        InventoryMovement.inventory_item_id == inventory_item_id,
        InventoryMovement.movement_type.in_(['ingreso', 'entrada'])
    )

    query = filter_batch(query, InventoryMovement)

    if manufacturer is not None or metadata['manufacturer'] is not None:
        query = filter_manufacturer(
            query,
            InventoryMovement,
            metadata['manufacturer']
        )

    elif location_id is not None and stocks:
        query = filter_manufacturer(
            query,
            InventoryMovement,
            None
        )

    else:
        manufacturers = {
            _normalize_manufacturer_upper(row[0])
            for row in query.with_entities(
                InventoryMovement.manufacturer
            ).distinct().all()
        }

        if len(manufacturers) > 1:
            raise ValueError(
                "Existen varios fabricantes para este lote."
            )

    if metadata['expiry_date'] is not None:
        query = query.filter(
            or_(
                InventoryMovement.expiry_date == metadata['expiry_date'],
                InventoryMovement.expiry_date.is_(None)
            )
        )

    latest_movement = query.order_by(
        InventoryMovement.movement_date.desc(),
        InventoryMovement.created_at.desc(),
        InventoryMovement.id.desc()
    ).first()

    if latest_movement:

        if metadata['manufacturer'] is None:
            metadata['manufacturer'] = _normalize_manufacturer_upper(
                latest_movement.manufacturer
            )

        if metadata['expiry_date'] is None:
            metadata['expiry_date'] = latest_movement.expiry_date

        metadata['provider'] = latest_movement.provider
        metadata['provider_contact'] = latest_movement.provider_contact
        metadata['unit_price'] = latest_movement.unit_price

    return metadata


def get_all_batches_in_bodega(item_id, warehouse_id=1):
    """
    Obtener todos los lotes disponibles en bodega para un item específico
    Calcula desde los movimientos para tener información precisa de lotes
    También considera lotes que están en LocationStock pero no tienen movimientos recientes
    
    Args:
        item_id: ID del item de inventario
        warehouse_id: ID de la bodega (default: 1)
    
    Returns:
        Lista de diccionarios con información de cada lote disponible en bodega
    """
    from models.location import Location, LocationStock
    
    # Obtener la bodega
    warehouse = Location.query.get(warehouse_id)
    if not warehouse:
        return []
    
    # Primero, obtener lotes desde LocationStock (fuente de verdad actual)
    location_stocks = LocationStock.query.filter_by(
        location_id=warehouse_id,
        inventory_item_id=item_id
    ).filter(
        LocationStock.current_stock > 0
    ).all()
    
    # Normalizar batch a mayúsculas para unificar "Lote1" y "lote1"
    def _batch_key(b):
        if b is None or not str(b).strip():
            return 'SIN_LOTE'
        return str(b).strip().upper()
    
    # Crear un set de batch_numbers únicos desde LocationStock (clave normalizada en mayúsculas)
    batches_from_stock = {}
    for ls in location_stocks:
        batch_key = _batch_key(ls.batch_number)
        if batch_key not in batches_from_stock:
            batches_from_stock[batch_key] = {
                'batch_number': ls.batch_number,
                'expiry_date': ls.expiry_date,
                'stock_from_location': ls.current_stock
            }
        else:
            batches_from_stock[batch_key]['stock_from_location'] += ls.current_stock
    
    # Obtener todos los lotes únicos que han tenido movimientos relacionados con bodega
    unique_batches = db.session.query(
        InventoryMovement.batch_number,
        db.func.max(InventoryMovement.manufacturer).label('manufacturer'),
        db.func.max(InventoryMovement.expiry_date).label('expiry_date'),
        db.func.max(InventoryMovement.unit_price).label('unit_price')
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        or_(
            InventoryMovement.batch_number.isnot(None),
            InventoryMovement.batch_number == ''
        )
    ).group_by(InventoryMovement.batch_number).all()
    
    # Combinar lotes de LocationStock y movimientos (claves normalizadas en mayúsculas)
    all_batch_numbers = set()
    for ls in location_stocks:
        all_batch_numbers.add(_batch_key(ls.batch_number))
    for batch_info in unique_batches:
        all_batch_numbers.add(_batch_key(batch_info.batch_number))
    
    batches_list = []
    
    # Procesar cada lote único (batch_key ya está en mayúsculas)
    for batch_key in all_batch_numbers:
        if batch_key == 'SIN_LOTE':
            batch_number = None
            normalized_batch = None
            is_without_batch = True
        else:
            batch_number = batch_key
            normalized_batch = batch_key
            is_without_batch = False
        
        # Buscar información del lote en los movimientos (comparar normalizando a mayúsculas)
        batch_info = None
        for b in unique_batches:
            if _batch_key(b.batch_number) == batch_key:
                batch_info = b
                break
        
        # Si no hay información en movimientos, usar la de LocationStock
        if not batch_info and batch_key in batches_from_stock:
            from types import SimpleNamespace
            batch_info = SimpleNamespace(
                batch_number=batch_number,
                manufacturer=None,
                expiry_date=batches_from_stock[batch_key]['expiry_date'],
                unit_price=None
            )
        
        if not batch_info:
            continue
        
        # Construir filtro para batch_number (comparación case-insensitive para lotes con número)
        if is_without_batch:
            batch_filter = or_(
                InventoryMovement.batch_number.is_(None),
                InventoryMovement.batch_number == '',
                InventoryMovement.batch_number == 'SIN_LOTE',
                InventoryMovement.batch_number == 'SIN LOTE'
            )
        else:
            batch_filter = func.upper(InventoryMovement.batch_number) == normalized_batch
        
        # Sumar ingresos del lote a bodega (incluye 'ingreso' y 'entrada')
        total_ingress = db.session.query(
            func.sum(InventoryMovement.quantity)
        ).filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type.in_(['ingreso', 'entrada']),
            batch_filter,
            or_(
                InventoryMovement.to_location_id == warehouse_id,
                InventoryMovement.to_location_id.is_(None)
            )
        ).scalar() or 0
        
        # Restar egresos del lote desde bodega (no desde maleta)
        total_egress = db.session.query(
            func.sum(InventoryMovement.quantity)
        ).filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type.in_(['egreso', 'consumo', 'vencimiento', 'perdida']),
            batch_filter,
            InventoryMovement.from_location_id == warehouse_id,
            InventoryMovement.from_emergency_bag_id.is_(None)
        ).scalar() or 0
        
        # Restar transferencias del lote desde bodega a maletas
        total_transfers_out = db.session.query(
            func.sum(InventoryMovement.quantity)
        ).filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type == 'transferencia',
            batch_filter,
            InventoryMovement.from_location_id == warehouse_id
        ).scalar() or 0
        
        # Sumar transferencias del lote desde maletas a bodega (devoluciones)
        total_transfers_in = db.session.query(
            func.sum(InventoryMovement.quantity)
        ).filter(
            InventoryMovement.inventory_item_id == item_id,
            InventoryMovement.movement_type == 'transferencia',
            batch_filter,
            InventoryMovement.to_location_id == warehouse_id,
            or_(
                InventoryMovement.from_location_id != warehouse_id,
                InventoryMovement.from_emergency_bag_id.isnot(None)
            )
        ).scalar() or 0
        
        # Calcular stock disponible en bodega
        stock_in_bodega = total_ingress - total_egress - total_transfers_out + total_transfers_in
        
        # Si el cálculo desde movimientos da 0 o negativo, pero hay stock en LocationStock, usar ese
        if stock_in_bodega <= 0 and batch_key in batches_from_stock:
            stock_in_bodega = batches_from_stock[batch_key]['stock_from_location']
        
        # Solo incluir lotes con stock positivo
        if stock_in_bodega > 0:
            from datetime import date
            expiry_date = batch_info.expiry_date
            is_expired = False
            days_to_expiry = None
            
            if expiry_date:
                if isinstance(expiry_date, date):
                    is_expired = expiry_date < date.today()
                    days_to_expiry = (expiry_date - date.today()).days
                elif hasattr(expiry_date, 'date'):
                    expiry_date_obj = expiry_date.date()
                    is_expired = expiry_date_obj < date.today()
                    days_to_expiry = (expiry_date_obj - date.today()).days
            
            batches_list.append({
                'batch_number': batch_number if batch_number else 'SIN_LOTE',
                'manufacturer': batch_info.manufacturer,
                'expiry_date': expiry_date.isoformat() if expiry_date and hasattr(expiry_date, 'isoformat') else None,
                'unit_price': float(batch_info.unit_price) if batch_info.unit_price else 0,
                'available_quantity': int(stock_in_bodega),
                'is_expired': is_expired,
                'days_to_expiry': days_to_expiry
            })
    
    # Ordenar por fecha de vencimiento (los que vencen primero primero)
    batches_list.sort(key=lambda x: (
        x['expiry_date'] if x['expiry_date'] else '9999-12-31',
        x['batch_number']
    ))
    
    return batches_list


def get_batch_available_stock(item_id, batch_number, warehouse_id=1):
    """
    Obtener stock disponible de un lote específico en bodega
    Calcula desde movimientos considerando solo el stock en bodega
    """
    from models.location import Location
    
    # Obtener la bodega
    warehouse = Location.query.get(warehouse_id)
    if not warehouse:
        return 0
    
    normalized_batch = None
    is_without_batch = False
    
    # Normalizar batch_number a mayúsculas para unificar "Lote1" y "lote1"
    if batch_number:
        batch_upper = batch_number.strip().upper()
        if batch_upper in ('SIN_LOTE', 'SIN LOTE', ''):
            is_without_batch = True
            normalized_batch = None
        else:
            normalized_batch = batch_upper
            is_without_batch = False
    else:
        is_without_batch = True
        normalized_batch = None
    
    # Construir filtro para batch_number (comparación case-insensitive para lotes con número)
    if is_without_batch:
        batch_filter = or_(
            InventoryMovement.batch_number.is_(None),
            InventoryMovement.batch_number == '',
            InventoryMovement.batch_number == 'SIN_LOTE',
            InventoryMovement.batch_number == 'SIN LOTE'
        )
    else:
        batch_filter = func.upper(InventoryMovement.batch_number) == normalized_batch
    
    # Sumar ingresos del lote a bodega (incluye 'ingreso' y 'entrada')
    total_ingress = db.session.query(
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type.in_(['ingreso', 'entrada']),
        batch_filter,
        or_(
            InventoryMovement.to_location_id == warehouse_id,
            InventoryMovement.to_location_id.is_(None)
        )
    ).scalar() or 0
    
    # Restar egresos del lote desde bodega (no desde maleta)
    total_egress = db.session.query(
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type.in_(['egreso', 'consumo', 'vencimiento', 'perdida']),
        batch_filter,
        InventoryMovement.from_location_id == warehouse_id,
        InventoryMovement.from_emergency_bag_id.is_(None)
    ).scalar() or 0
    
    # Restar transferencias del lote desde bodega a maletas
    total_transfers_out = db.session.query(
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'transferencia',
        batch_filter,
        InventoryMovement.from_location_id == warehouse_id
    ).scalar() or 0
    
    # Sumar transferencias del lote desde maletas a bodega (devoluciones)
    total_transfers_in = db.session.query(
        func.sum(InventoryMovement.quantity)
    ).filter(
        InventoryMovement.inventory_item_id == item_id,
        InventoryMovement.movement_type == 'transferencia',
        batch_filter,
        InventoryMovement.to_location_id == warehouse_id,
        or_(
            InventoryMovement.from_location_id != warehouse_id,
            InventoryMovement.from_emergency_bag_id.isnot(None)
        )
    ).scalar() or 0
    
    # Calcular stock disponible en bodega
    available_stock = total_ingress - total_egress - total_transfers_out + total_transfers_in
    
    return int(available_stock) if available_stock > 0 else 0


@inventory_bp.route('/api/batches-in-bodega/<int:item_id>')
@login_required
@require_permission('inventory', 'view')
def get_batches_in_bodega_api(item_id):
    """
    API para obtener todos los lotes disponibles en bodega para un item
    Calcula desde los movimientos para tener información precisa
    """
    try:
        item = InventoryItem.query.get_or_404(item_id)
        
        # Obtener la bodega principal
        from models.location import Location
        warehouse = Location.query.filter_by(location_type='BODEGA', is_active=True).first()
        
        if not warehouse:
            return jsonify({
                'success': False,
                'error': 'No se encontró una bodega activa en el sistema',
                'item': None,
                'batches': []
            }), 500
        
        # Obtener lotes disponibles en bodega
        batches = get_all_batches_in_bodega(item_id, warehouse.id)
        
        # Obtener stock total en bodega desde LocationStock
        from models.location import LocationStock
        location_stock = LocationStock.query.filter_by(
            location_id=warehouse.id,
            inventory_item_id=item_id
        ).first()
        
        stock_in_bodega = location_stock.current_stock if location_stock else 0
        
        return jsonify({
            'success': True,
            'item': {
                'id': item.id,
                'item_code': item.item_code,
                'name': item.name,
                'unit_measure': item.unit_measure,
                'current_stock': stock_in_bodega
            },
            'warehouse': {
                'id': warehouse.id,
                'name': warehouse.name
            },
            'batches': batches,
            'total_batches': len(batches)
        })
        
    except Exception as e:
        import traceback
        return jsonify({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }), 500


@inventory_bp.route('/api/stock-location/<int:item_id>')
@login_required
@require_permission('inventory', 'view')
def get_stock_by_location(item_id):
    """Obtener stock de un producto por ubicación"""
    try:
        item = InventoryItem.query.get_or_404(item_id)
        
        return jsonify({
            'success': True,
            'item': {
                'id': item.id,
                'name': item.name,
                'item_code': item.item_code,
                'unit_measure': item.unit_measure
            },
            'stock': {
                'total': item.get_current_stock(),
                'inventario': item.get_stock_by_location('inventario'),
                'maletas': item.get_stock_by_location('maleta')
            }
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@inventory_bp.route('/api/physical-check/bodega', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def get_physical_check_bodega():
    """Obtener productos de bodega para constatación física desde location_stocks"""
    try:
        from models.location import LocationStock, Location
        
        # Obtener todas las ubicaciones de tipo BODEGA
        bodega_locations = Location.query.filter_by(
            location_type='BODEGA',
            is_active=True
        ).all()
        
        if not bodega_locations:
            return jsonify({
                'success': True,
                'products': [],
                'message': 'No hay bodegas configuradas'
            })
        
        # Obtener todos los location_stocks de las bodegas con stock > 0
        location_stocks = db.session.query(LocationStock, InventoryItem, Location).join(
            InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
        ).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            LocationStock.current_stock > 0,
            Location.location_type == 'BODEGA',
            Location.is_active == True,
            InventoryItem.is_active == True
        ).order_by(
            InventoryItem.name.asc(),
            LocationStock.batch_number.asc()
        ).all()
        
        products = []
        for location_stock, inventory_item, location in location_stocks:
            products.append({
                'location_stock_id': location_stock.id,
                'inventory_item_id': inventory_item.id,
                'item_code': inventory_item.item_code,
                'name': inventory_item.name,
                'description': inventory_item.description,
                'quantity': location_stock.current_stock,
                'unit': inventory_item.unit_measure or 'UNIDADES',
                'batch_number': location_stock.batch_number or 'SIN_LOTE',
                'expiry_date': location_stock.expiry_date.strftime('%d/%m/%Y') if location_stock.expiry_date else None,
                'location_name': location.name,
                'location_id': location.id
            })
        
        return jsonify({
            'success': True,
            'products': products,
            'total': len(products)
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e),
            'message': 'Error al cargar productos de bodega'
        }), 500

@inventory_bp.route('/api/physical-check/bodega/save', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def save_physical_check_bodega():
    """Guardar constatación física de bodega"""
    try:
        from models.location import LocationStock
        from datetime import datetime
        
        data = request.get_json()
        physical_data = data.get('physical_data', {})
        notes = data.get('notes', '')
        
        if not physical_data:
            return jsonify({
                'success': False,
                'message': 'No se proporcionaron datos de constatación física'
            }), 400
        
        differences = []
        updated_count = 0
        
        # Procesar cada item de la constatación
        for location_stock_id_str, check_data in physical_data.items():
            try:
                location_stock_id = int(location_stock_id_str)
                physical_quantity = float(check_data.get('physical_quantity', 0))
                registered_quantity = float(check_data.get('registered_quantity', 0))
                
                # Obtener el location_stock
                location_stock = LocationStock.query.get(location_stock_id)
                if not location_stock:
                    continue
                
                # Calcular diferencia
                difference = physical_quantity - registered_quantity
                
                # Si hay diferencia, actualizar location_stock y crear movimiento de ajuste
                if difference != 0:
                    # Actualizar el stock en location_stocks directamente
                    location_stock.current_stock = int(physical_quantity)
                    location_stock.updated_at = get_current_local_time()
                    
                    # Crear movimiento de ajuste para registro histórico
                    # Para ajustes: si es positivo, es un ingreso; si es negativo, es un egreso
                    # Constatación: bodega/ubicación física → from/to_location_id; no maletas
                    adjustment_movement = InventoryMovement(
                        inventory_item_id=location_stock.inventory_item_id,
                        movement_type='ingreso' if difference > 0 else 'egreso',
                        quantity=int(abs(difference)),
                        movement_date=get_current_local_time().replace(tzinfo=None),
                        from_location_id=location_stock.location_id if difference < 0 else None,
                        to_location_id=location_stock.location_id if difference > 0 else None,
                        from_emergency_bag_id=None,
                        to_emergency_bag_id=None,
                        batch_number=location_stock.batch_number,
                        expiry_date=location_stock.expiry_date,
                        notes=f"Constatación física - Diferencia: {difference:+.0f}. {notes}".strip() if notes else f"Constatación física - Diferencia: {difference:+.0f}",
                        created_by=current_user.id
                    )
                    db.session.add(adjustment_movement)
                    
                    # Alejandro Duque - 01/12/2026
                    # Actualizar stock general desde las existencias actuales
                    inventory_item = InventoryItem.query.get(location_stock.inventory_item_id)

                    if inventory_item:
                        InventoryMovement.update_item_stock(inventory_item.id)
                    
                    differences.append({
                        'item_id': location_stock.inventory_item_id,
                        'item_name': inventory_item.name if inventory_item else 'N/A',
                        'difference': difference,
                        'registered': registered_quantity,
                        'physical': physical_quantity
                    })
                    
                    updated_count += 1
                
            except (ValueError, TypeError) as e:
                continue
        
        # Guardar cambios
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Constatación física guardada exitosamente. {updated_count} items actualizados.',
            'updated_count': updated_count,
            'differences': differences
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': str(e),
            'message': 'Error al guardar la constatación física'
        }), 500




