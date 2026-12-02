"""
Rutas de Constataciones Físicas para GUESTMEDICAL
Gestión de constataciones físicas de inventario (bodega y maletas)
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.physical_check import PhysicalCheck, PhysicalCheckItem
from models.inventory import InventoryItem, EmergencyBag, EmergencyBagItem
from models.location import Location, LocationStock
from sqlalchemy import or_, and_, func
from datetime import datetime
import pytz

physical_checks_bp = Blueprint('physical_checks', __name__, url_prefix='/admin/physical-checks')


@physical_checks_bp.route('/create-tables', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'create')
def create_tables():
    """Endpoint temporal para crear las tablas de constataciones físicas"""
    try:
        from models.physical_check import PhysicalCheck, PhysicalCheckItem
        
        # Crear todas las tablas
        db.create_all()
        
        flash('Tablas creadas exitosamente', 'success')
        return redirect(url_for('physical_checks.index'))
    except Exception as e:
        flash(f'Error al crear tablas: {str(e)}', 'error')
        return redirect(url_for('physical_checks.index'))


def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)


@physical_checks_bp.route('/')
@login_required
@require_permission('inventory', 'view')
def index():
    """Lista de constataciones físicas"""
    # Verificar si las tablas existen, si no, mostrar mensaje
    try:
        # Intentar hacer una consulta simple para verificar si la tabla existe
        test_query = PhysicalCheck.query.limit(1).all()
    except Exception as e:
        if "doesn't exist" in str(e) or "1146" in str(e):
            flash('Las tablas de constataciones físicas no existen. Por favor, ejecuta el SQL para crearlas o visita /admin/physical-checks/create-tables', 'error')
            return render_template('physical_checks/index.html', 
                                 checks=[], 
                                 pagination=None,
                                 status_filter='',
                                 location_type_filter='',
                                 search='',
                                 show_create_tables_link=True)
    
    try:
        # Obtener parámetros de filtro
        status_filter = request.args.get('status', '')
        location_type_filter = request.args.get('location_type', '')
        search = request.args.get('search', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int) or 20
        
        # Construir query
        query = PhysicalCheck.query
        
        # Aplicar filtros
        if status_filter:
            query = query.filter(PhysicalCheck.status == status_filter)
        
        if location_type_filter:
            query = query.filter(PhysicalCheck.location_type == location_type_filter)
        
        if search:
            query = query.filter(
                or_(
                    PhysicalCheck.check_code.contains(search),
                    PhysicalCheck.notes.contains(search)
                )
            )
        
        # Ordenar por fecha más reciente
        query = query.order_by(PhysicalCheck.check_date.desc())
        
        # Paginación
        pagination = query.paginate(
            page=page,
            per_page=per_page,
            error_out=False
        )
        
        checks = pagination.items
        
        # Obtener información adicional para cada constatación
        checks_data = []
        for check in checks:
            checks_data.append({
                'check': check,
                'location_name': check.get_location_name(),
                'location_code': check.get_location_code(),
                'total_items': check.get_total_items(),
                'differences_summary': check.get_differences_summary()
            })
        
        return render_template(
            'physical_checks/index.html',
            checks=checks_data,
            pagination=pagination,
            status_filter=status_filter,
            location_type_filter=location_type_filter,
            search=search,
            show_create_tables_link=False
        )
        
    except Exception as e:
        # Si el error es que la tabla no existe, mostrar mensaje especial
        error_str = str(e)
        if "doesn't exist" in error_str or "1146" in error_str:
            flash('Las tablas de constataciones físicas no existen. Haz clic en el botón "Crear Tablas" para crearlas automáticamente.', 'error')
            return render_template('physical_checks/index.html', 
                                 checks=[], 
                                 pagination=None,
                                 status_filter=status_filter,
                                 location_type_filter=location_type_filter,
                                 search=search,
                                 show_create_tables_link=True)
        else:
            flash(f'Error al cargar constataciones: {error_str}', 'error')
            return render_template('physical_checks/index.html', 
                                 checks=[], 
                                 pagination=None,
                                 status_filter=status_filter,
                                 location_type_filter=location_type_filter,
                                 search=search,
                                 show_create_tables_link=False)


@physical_checks_bp.route('/new', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'create')
def new():
    """Crear nueva constatación física"""
    if request.method == 'POST':
        try:
            location_type = request.form.get('location_type')
            location_id = request.form.get('location_id')
            emergency_bag_id = request.form.get('emergency_bag_id')
            notes = request.form.get('notes', '')
            
            # Validar que se seleccione una ubicación
            if location_type == 'BODEGA' and not location_id:
                flash('Debe seleccionar una bodega', 'error')
                return redirect(url_for('physical_checks.new'))
            
            if location_type == 'MALETA_EMERGENCIA' and not emergency_bag_id:
                flash('Debe seleccionar una maleta', 'error')
                return redirect(url_for('physical_checks.new'))
            
            # Convertir IDs a enteros solo si tienen valor
            location_id_int = None
            emergency_bag_id_int = None
            
            if location_id and location_id.strip():
                try:
                    location_id_int = int(location_id)
                except ValueError:
                    flash('ID de ubicación inválido', 'error')
                    return redirect(url_for('physical_checks.new'))
            
            if emergency_bag_id and emergency_bag_id.strip():
                try:
                    emergency_bag_id_int = int(emergency_bag_id)
                except ValueError:
                    flash('ID de maleta inválido', 'error')
                    return redirect(url_for('physical_checks.new'))
            
            # Verificar que no haya una constatación abierta para esta ubicación (case-insensitive)
            if location_type == 'BODEGA' and location_id_int:
                existing_check = PhysicalCheck.query.filter(
                    db.func.lower(PhysicalCheck.status) == 'abierta',
                    PhysicalCheck.location_type == 'BODEGA',
                    PhysicalCheck.location_id == location_id_int
                ).first()
            elif location_type == 'MALETA_EMERGENCIA' and emergency_bag_id_int:
                existing_check = PhysicalCheck.query.filter(
                    db.func.lower(PhysicalCheck.status) == 'abierta',
                    PhysicalCheck.location_type == 'MALETA_EMERGENCIA',
                    PhysicalCheck.emergency_bag_id == emergency_bag_id_int
                ).first()
            else:
                existing_check = None
            
            if existing_check:
                flash(f'Ya existe una constatación abierta para esta ubicación. Código: {existing_check.check_code}', 'error')
                return redirect(url_for('physical_checks.new'))
            
            # Validar que se haya seleccionado el tipo de ubicación
            if not location_type:
                flash('Debe seleccionar el tipo de ubicación', 'error')
                return redirect(url_for('physical_checks.new'))
            
            # Validar que se haya seleccionado una ubicación según el tipo
            if location_type == 'BODEGA' and not location_id_int:
                flash('Debe seleccionar una bodega', 'error')
                return redirect(url_for('physical_checks.new'))
            
            if location_type == 'MALETA_EMERGENCIA' and not emergency_bag_id_int:
                flash('Debe seleccionar una maleta', 'error')
                return redirect(url_for('physical_checks.new'))
            
            # Generar código único antes de crear
            check_code = PhysicalCheck.generate_check_code()
            
            # Crear constatación (asegurar que el estado esté en minúsculas)
            check = PhysicalCheck(
                check_code=check_code,
                check_date=get_current_local_time(),
                location_id=location_id_int,
                emergency_bag_id=emergency_bag_id_int,
                location_type=location_type,
                status='abierta',  # Siempre en minúsculas
                notes=notes if notes else None,
                created_by=current_user.id
            )
            
            # Asegurar que el estado esté normalizado (por si acaso)
            if check.status:
                check.status = check.status.lower()
            
            print(f"=== CREANDO CONSTATACIÓN ===")
            print(f"Código: {check.check_code}")
            print(f"Tipo: {check.location_type}")
            print(f"Location ID: {check.location_id}")
            print(f"Emergency Bag ID: {check.emergency_bag_id}")
            print(f"Created by: {check.created_by}")
            print(f"Status: {check.status}")
            
            db.session.add(check)
            db.session.flush()  # Flush para obtener el ID sin hacer commit completo
            
            print(f"=== CREANDO CONSTATACIÓN ===")
            print(f"Código: {check.check_code}")
            print(f"Tipo: {check.location_type}")
            print(f"Location ID: {check.location_id}")
            print(f"Emergency Bag ID: {check.emergency_bag_id}")
            print(f"Created by: {check.created_by}")
            print(f"Status: {check.status}")
            print(f"Constatación creada con ID: {check.id}")
            
            # Verificar que se creó correctamente
            if not check.id:
                raise Exception('No se pudo obtener el ID de la constatación creada')
            
            # Hacer commit final
            db.session.commit()
            
            # Refrescar el objeto desde la base de datos para asegurar que tiene todos los datos
            db.session.refresh(check)
            
            print(f"Status después del commit: {check.status}")
            print(f"Puede ser editada: {check.can_be_edited()}")
            print(f"=== FIN CREACIÓN ===")
            
            flash(f'Constatación creada exitosamente. Código: {check.check_code}', 'success')
            
            # Redirigir a la página de edición
            return redirect(url_for('physical_checks.edit', check_id=check.id))
            
        except Exception as e:
            db.session.rollback()
            import traceback
            error_details = traceback.format_exc()
            print(f"=== ERROR AL CREAR CONSTATACIÓN ===")
            print(f"Error: {str(e)}")
            print(f"Traceback completo:")
            print(error_details)
            print(f"=== FIN DEL ERROR ===")
            flash(f'Error al crear constatación: {str(e)}. Revisa la consola para más detalles.', 'error')
            # Redirigir al formulario con los datos para que el usuario pueda corregir
            return redirect(url_for('physical_checks.new'))
    
    # GET: Mostrar formulario de creación
    try:
        # Obtener bodegas disponibles
        bodegas = Location.query.filter_by(
            location_type='BODEGA',
            is_active=True
        ).order_by(Location.name).all()
        
        # Obtener maletas disponibles
        maletas = EmergencyBag.query.filter_by(
            is_active=True
        ).order_by(EmergencyBag.name).all()
        
        return render_template(
            'physical_checks/new.html',
            bodegas=bodegas,
            maletas=maletas
        )
    except Exception as e:
        flash(f'Error al cargar formulario: {str(e)}', 'error')
        return redirect(url_for('physical_checks.index'))


@physical_checks_bp.route('/<int:check_id>')
@login_required
@require_permission('inventory', 'view')
def show(check_id):
    """Ver detalle de constatación física"""
    try:
        check = PhysicalCheck.query.get_or_404(check_id)
        
        # Obtener items de la constatación
        items = check.items.all()
        
        # Preparar datos de items
        items_data = []
        for item in items:
            items_data.append({
                'item': item,
                'inventory_item': item.inventory_item,
                'difference': item.get_difference(),
                'has_difference': item.has_difference()
            })
        
        return render_template(
            'physical_checks/show.html',
            check=check,
            items=items_data,
            location_name=check.get_location_name(),
            location_code=check.get_location_code(),
            differences_summary=check.get_differences_summary()
        )
    except Exception as e:
        flash(f'Error al cargar constatación: {str(e)}', 'error')
        return redirect(url_for('physical_checks.index'))


@physical_checks_bp.route('/<int:check_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('inventory', 'edit')
def edit(check_id):
    """Editar constatación física (llenar datos)"""
    check = PhysicalCheck.query.get_or_404(check_id)
    
    # Debug: Verificar el estado
    print(f"=== EDIT CONSTATACIÓN {check_id} ===")
    print(f"Status: {check.status}")
    print(f"Can be edited: {check.can_be_edited()}")
    print(f"Location type: {check.location_type}")
    print(f"Location ID: {check.location_id}")
    print(f"Emergency Bag ID: {check.emergency_bag_id}")
    print(f"=== FIN DEBUG ===")
    
    if not check.can_be_edited():
        flash('Esta constatación no puede ser editada porque ya está finalizada o cerrada', 'error')
        return redirect(url_for('physical_checks.show', check_id=check_id))
    
    if request.method == 'POST':
        try:
            # Procesar items de constatación
            physical_data = request.form.getlist('physical_quantity[]')
            item_ids = request.form.getlist('item_id[]')
            notes_items = request.form.getlist('notes_item[]')
            
            # Actualizar o crear items
            for i, item_id in enumerate(item_ids):
                if not item_id:
                    continue
                
                physical_quantity = physical_data[i] if i < len(physical_data) else None
                notes_item = notes_items[i] if i < len(notes_items) else ''
                
                # Buscar item existente
                check_item = PhysicalCheckItem.query.filter_by(
                    physical_check_id=check_id,
                    id=int(item_id)
                ).first()
                
                if check_item and physical_quantity:
                    try:
                        check_item.physical_quantity = int(physical_quantity)
                        check_item.notes = notes_item
                        check_item.updated_at = get_current_local_time()
                    except ValueError:
                        continue
            
            check.updated_at = get_current_local_time()
            db.session.commit()
            
            flash('Constatación actualizada exitosamente', 'success')
            return redirect(url_for('physical_checks.edit', check_id=check_id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar constatación: {str(e)}', 'error')
    
    # GET: Mostrar formulario de edición
    try:
        # Obtener productos según el tipo de ubicación
        products = []
        
        if check.location_type == 'BODEGA' and check.location_id:
            # Obtener productos de location_stocks
            location_stocks = db.session.query(LocationStock, InventoryItem).join(
                InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
            ).filter(
                LocationStock.location_id == check.location_id,
                LocationStock.current_stock > 0,
                InventoryItem.is_active == True
            ).order_by(
                InventoryItem.name.asc(),
                LocationStock.batch_number.asc()
            ).all()
            
            for location_stock, inventory_item in location_stocks:
                # Verificar si ya existe un item de constatación para este location_stock
                existing_item = PhysicalCheckItem.query.filter_by(
                    physical_check_id=check_id,
                    location_stock_id=location_stock.id
                ).first()
                
                if existing_item:
                    products.append({
                        'check_item': existing_item,
                        'inventory_item': inventory_item,
                        'location_stock': location_stock,
                        'initial_quantity': existing_item.initial_quantity,
                        'physical_quantity': existing_item.physical_quantity,
                        'batch_number': location_stock.batch_number,
                        'expiry_date': location_stock.expiry_date,
                        'notes': existing_item.notes
                    })
                else:
                    # Crear nuevo item de constatación
                    check_item = PhysicalCheckItem(
                        physical_check_id=check_id,
                        inventory_item_id=inventory_item.id,
                        location_stock_id=location_stock.id,
                        initial_quantity=location_stock.current_stock,
                        batch_number=location_stock.batch_number,
                        expiry_date=location_stock.expiry_date
                    )
                    db.session.add(check_item)
                    db.session.flush()
                    
                    products.append({
                        'check_item': check_item,
                        'inventory_item': inventory_item,
                        'location_stock': location_stock,
                        'initial_quantity': location_stock.current_stock,
                        'physical_quantity': None,
                        'batch_number': location_stock.batch_number,
                        'expiry_date': location_stock.expiry_date,
                        'notes': ''
                    })
        
        elif check.location_type == 'MALETA_EMERGENCIA' and check.emergency_bag_id:
            # Obtener productos de emergency_bag_items
            bag_items = db.session.query(EmergencyBagItem, InventoryItem).join(
                InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
            ).filter(
                EmergencyBagItem.emergency_bag_id == check.emergency_bag_id,
                EmergencyBagItem.quantity > 0,
                InventoryItem.is_active == True
            ).order_by(
                InventoryItem.name.asc(),
                EmergencyBagItem.batch_number.asc()
            ).all()
            
            for bag_item, inventory_item in bag_items:
                # Verificar si ya existe un item de constatación
                existing_item = PhysicalCheckItem.query.filter_by(
                    physical_check_id=check_id,
                    emergency_bag_item_id=bag_item.id
                ).first()
                
                if existing_item:
                    products.append({
                        'check_item': existing_item,
                        'inventory_item': inventory_item,
                        'bag_item': bag_item,
                        'initial_quantity': existing_item.initial_quantity,
                        'physical_quantity': existing_item.physical_quantity,
                        'batch_number': bag_item.batch_number,
                        'expiry_date': None,  # Las maletas no tienen fecha de vencimiento en bag_items
                        'notes': existing_item.notes
                    })
                else:
                    # Crear nuevo item de constatación
                    check_item = PhysicalCheckItem(
                        physical_check_id=check_id,
                        inventory_item_id=inventory_item.id,
                        emergency_bag_item_id=bag_item.id,
                        initial_quantity=bag_item.quantity,
                        batch_number=bag_item.batch_number
                    )
                    db.session.add(check_item)
                    db.session.flush()
                    
                    products.append({
                        'check_item': check_item,
                        'inventory_item': inventory_item,
                        'bag_item': bag_item,
                        'initial_quantity': bag_item.quantity,
                        'physical_quantity': None,
                        'batch_number': bag_item.batch_number,
                        'expiry_date': None,
                        'notes': ''
                    })
        
        db.session.commit()
        
        return render_template(
            'physical_checks/edit.html',
            check=check,
            products=products,
            location_name=check.get_location_name(),
            location_code=check.get_location_code()
        )
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cargar constatación: {str(e)}', 'error')
        return redirect(url_for('physical_checks.index'))


@physical_checks_bp.route('/<int:check_id>/finalize', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def finalize(check_id):
    """Finalizar constatación física"""
    try:
        check = PhysicalCheck.query.get_or_404(check_id)
        
        if not check.status or check.status.lower() != 'abierta':
            flash('Solo se pueden cerrar constataciones abiertas', 'error')
            return redirect(url_for('physical_checks.show', check_id=check_id))
        
        # Cerrar constatación
        check.finalize(current_user.id)
        db.session.commit()
        
        flash('Constatación cerrada exitosamente', 'success')
        return redirect(url_for('physical_checks.show', check_id=check_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al finalizar constatación: {str(e)}', 'error')
        return redirect(url_for('physical_checks.show', check_id=check_id))


@physical_checks_bp.route('/<int:check_id>/report')
@login_required
@require_permission('inventory', 'view')
def report(check_id):
    """Generar reporte de constatación física"""
    try:
        check = PhysicalCheck.query.get_or_404(check_id)
        
        if not check.status or check.status.lower() != 'cerrada':
            flash('Solo se pueden generar reportes de constataciones cerradas', 'error')
            return redirect(url_for('physical_checks.show', check_id=check_id))
        
        # Obtener items con diferencias
        items = check.items.filter(
            PhysicalCheckItem.physical_quantity != PhysicalCheckItem.initial_quantity
        ).all()
        
        # Preparar datos para el reporte
        items_data = []
        for item in items:
            items_data.append({
                'item': item,
                'inventory_item': item.inventory_item,
                'difference': item.get_difference(),
                'initial_quantity': item.initial_quantity,
                'physical_quantity': item.physical_quantity,
                'batch_number': item.batch_number,
                'expiry_date': item.expiry_date
            })
        
        return render_template(
            'physical_checks/report.html',
            check=check,
            items=items_data,
            location_name=check.get_location_name(),
            location_code=check.get_location_code(),
            differences_summary=check.get_differences_summary()
        )
        
    except Exception as e:
        flash(f'Error al generar reporte: {str(e)}', 'error')
        return redirect(url_for('physical_checks.show', check_id=check_id))


@physical_checks_bp.route('/<int:check_id>/api/products', methods=['GET'])
@login_required
@require_permission('inventory', 'view')
def api_get_products(check_id):
    """API: Obtener productos de una constatación en formato JSON"""
    try:
        check = PhysicalCheck.query.get_or_404(check_id)
        
        if not check.can_be_edited():
            return jsonify({
                'success': False,
                'message': 'Esta constatación no puede ser editada'
            }), 400
        
        # Obtener productos según el tipo de ubicación
        products = []
        
        if check.location_type == 'BODEGA' and check.location_id:
            # Obtener productos de location_stocks
            location_stocks = db.session.query(LocationStock, InventoryItem).join(
                InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
            ).filter(
                LocationStock.location_id == check.location_id,
                LocationStock.current_stock > 0,
                InventoryItem.is_active == True
            ).order_by(
                InventoryItem.name.asc(),
                LocationStock.batch_number.asc()
            ).all()
            
            for location_stock, inventory_item in location_stocks:
                # Verificar si ya existe un item de constatación
                existing_item = PhysicalCheckItem.query.filter_by(
                    physical_check_id=check_id,
                    location_stock_id=location_stock.id
                ).first()
                
                if existing_item:
                    products.append({
                        'check_item_id': existing_item.id,
                        'inventory_item_id': inventory_item.id,
                        'item_code': inventory_item.item_code,
                        'name': inventory_item.name,
                        'description': inventory_item.description,
                        'unit_measure': inventory_item.unit_measure,
                        'batch_number': location_stock.batch_number or 'SIN_LOTE',
                        'expiry_date': location_stock.expiry_date.strftime('%Y-%m-%d') if location_stock.expiry_date else None,
                        'initial_quantity': existing_item.initial_quantity,
                        'physical_quantity': existing_item.physical_quantity,
                        'notes': existing_item.notes or ''
                    })
                else:
                    # Crear nuevo item de constatación
                    check_item = PhysicalCheckItem(
                        physical_check_id=check_id,
                        inventory_item_id=inventory_item.id,
                        location_stock_id=location_stock.id,
                        initial_quantity=location_stock.current_stock,
                        batch_number=location_stock.batch_number,
                        expiry_date=location_stock.expiry_date
                    )
                    db.session.add(check_item)
                    db.session.flush()
                    
                    products.append({
                        'check_item_id': check_item.id,
                        'inventory_item_id': inventory_item.id,
                        'item_code': inventory_item.item_code,
                        'name': inventory_item.name,
                        'description': inventory_item.description,
                        'unit_measure': inventory_item.unit_measure,
                        'batch_number': location_stock.batch_number or 'SIN_LOTE',
                        'expiry_date': location_stock.expiry_date.strftime('%Y-%m-%d') if location_stock.expiry_date else None,
                        'initial_quantity': location_stock.current_stock,
                        'physical_quantity': None,
                        'notes': ''
                    })
        
        elif check.location_type == 'MALETA_EMERGENCIA' and check.emergency_bag_id:
            # Obtener productos de emergency_bag_items
            bag_items = db.session.query(EmergencyBagItem, InventoryItem).join(
                InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
            ).filter(
                EmergencyBagItem.emergency_bag_id == check.emergency_bag_id,
                EmergencyBagItem.quantity > 0,
                InventoryItem.is_active == True
            ).order_by(
                InventoryItem.name.asc(),
                EmergencyBagItem.batch_number.asc()
            ).all()
            
            for bag_item, inventory_item in bag_items:
                # Verificar si ya existe un item de constatación
                existing_item = PhysicalCheckItem.query.filter_by(
                    physical_check_id=check_id,
                    emergency_bag_item_id=bag_item.id
                ).first()
                
                if existing_item:
                    products.append({
                        'check_item_id': existing_item.id,
                        'inventory_item_id': inventory_item.id,
                        'item_code': inventory_item.item_code,
                        'name': inventory_item.name,
                        'description': inventory_item.description,
                        'unit_measure': inventory_item.unit_measure,
                        'batch_number': bag_item.batch_number or 'SIN_LOTE',
                        'expiry_date': None,
                        'initial_quantity': existing_item.initial_quantity,
                        'physical_quantity': existing_item.physical_quantity,
                        'notes': existing_item.notes or ''
                    })
                else:
                    # Crear nuevo item de constatación
                    check_item = PhysicalCheckItem(
                        physical_check_id=check_id,
                        inventory_item_id=inventory_item.id,
                        emergency_bag_item_id=bag_item.id,
                        initial_quantity=bag_item.quantity,
                        batch_number=bag_item.batch_number
                    )
                    db.session.add(check_item)
                    db.session.flush()
                    
                    products.append({
                        'check_item_id': check_item.id,
                        'inventory_item_id': inventory_item.id,
                        'item_code': inventory_item.item_code,
                        'name': inventory_item.name,
                        'description': inventory_item.description,
                        'unit_measure': inventory_item.unit_measure,
                        'batch_number': bag_item.batch_number or 'SIN_LOTE',
                        'expiry_date': None,
                        'initial_quantity': bag_item.quantity,
                        'physical_quantity': None,
                        'notes': ''
                    })
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'products': products,
            'check_notes': check.notes or ''
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        print(f"Error en api_get_products: {traceback.format_exc()}")
        return jsonify({
            'success': False,
            'message': f'Error al cargar productos: {str(e)}'
        }), 500


@physical_checks_bp.route('/<int:check_id>/api/save', methods=['POST'])
@login_required
@require_permission('inventory', 'edit')
def api_save_physical_check(check_id):
    """API: Guardar datos de constatación física desde el modal (solo guarda, no hace ajustes)"""
    try:
        check = PhysicalCheck.query.get_or_404(check_id)
        
        if not check.can_be_edited():
            return jsonify({
                'success': False,
                'message': 'Esta constatación no puede ser editada porque está cerrada'
            }), 400
        
        # Obtener datos JSON o FormData (compatibilidad con ambos)
        if request.is_json:
            data = request.get_json()
            items_data = data.get('items', [])
            check_notes = data.get('notes', '')
        else:
            # FormData (método antiguo para compatibilidad)
            physical_data = request.form.getlist('physical_quantity[]')
            item_ids = request.form.getlist('item_id[]')
            notes_items = request.form.getlist('notes_item[]')
            check_notes = request.form.get('notes', '')
            
            # Convertir FormData a formato JSON
            items_data = []
            for i, item_id in enumerate(item_ids):
                if not item_id:
                    continue
                items_data.append({
                    'item_id': item_id,
                    'physical_quantity': physical_data[i] if i < len(physical_data) else None,
                    'notes': notes_items[i] if i < len(notes_items) else ''
                })
        
        updated_count = 0
        
        # Actualizar items
        for item_data in items_data:
            item_id = item_data.get('item_id')
            if not item_id:
                continue
            
            try:
                item_id_int = int(item_id)
            except (ValueError, TypeError):
                continue
            
            physical_quantity = item_data.get('physical_quantity')
            notes_item = item_data.get('notes', '')
            
            # Buscar item existente
            check_item = PhysicalCheckItem.query.filter_by(
                physical_check_id=check_id,
                id=item_id_int
            ).first()
            
            if check_item:
                # Procesar cantidad física
                if physical_quantity is not None and physical_quantity != '':
                    try:
                        if isinstance(physical_quantity, str):
                            check_item.physical_quantity = int(float(physical_quantity.strip()))
                        else:
                            check_item.physical_quantity = int(physical_quantity)
                    except (ValueError, TypeError):
                        check_item.physical_quantity = None
                else:
                    check_item.physical_quantity = None
                
                # Procesar notas
                if notes_item:
                    check_item.notes = notes_item.strip() if isinstance(notes_item, str) else str(notes_item)
                else:
                    check_item.notes = None
                
                check_item.updated_at = get_current_local_time()
                updated_count += 1
        
        # Actualizar notas generales
        if check_notes:
            check.notes = check_notes.strip() if isinstance(check_notes, str) else str(check_notes)
        else:
            check.notes = None
        check.updated_at = get_current_local_time()
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Constatación guardada exitosamente. {updated_count} items actualizados.',
            'updated_count': updated_count
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        print(f"Error en api_save_physical_check: {traceback.format_exc()}")
        return jsonify({
            'success': False,
            'message': f'Error al guardar constatación: {str(e)}'
        }), 500

