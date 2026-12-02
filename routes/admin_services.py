"""
Rutas de Administración de Servicios para GUESTMEDICAL
Gestión de la cartera de servicios médicos con tarifas por categoría
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, send_file
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.service import Service, ServicePrice
from models.service_category import ServiceCategory
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
import io
from datetime import datetime

admin_services_bp = Blueprint('admin_services', __name__, url_prefix='/admin/services')

@admin_services_bp.before_request
def require_admin():
    """Verificar que el usuario sea administrador"""
    if not current_user.is_authenticated or not current_user.has_permission('admin'):
        flash('Acceso denegado. Se requieren permisos de administrador.', 'error')
        return redirect(url_for('main.dashboard'))

# ============================================================================
# SERVICIOS
# ============================================================================

@admin_services_bp.route('/')
@login_required
@require_permission('admin', 'view')
def index():
    """Lista de servicios"""
    services = Service.query.order_by(Service.name_es).all()
    categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    return render_template('admin/services/index.html', services=services, categories=categories)

@admin_services_bp.route('/new', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'create')
def new_service():
    """Crear nuevo servicio"""
    # Obtener categorías y fórmulas para el formulario
    categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    
    if request.method == 'POST':
        try:
            name_es = request.form.get('name_es').strip()
            name_en = request.form.get('name_en').strip()
            code = request.form.get('code').strip()
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            service_type = request.form.get('service_type')
            duration_minutes = request.form.get('duration_minutes')
            
            # Nuevos campos de cálculo
            calculation_type = request.form.get('calculation_type', 'fixed')
            base_price = request.form.get('base_price')
            formula_id = request.form.get('formula_id')
            multiplier_type = request.form.get('multiplier_type', 'km')
            
            if not name_es or not name_en or not code:
                flash('Los nombres en español e inglés, y el código del servicio son obligatorios', 'error')
                return render_template('admin/services/new.html', categories=categories, formulas=[])
            
            # Verificar que no exista un servicio con el mismo código
            existing_code = Service.query.filter_by(code=code).first()
            if existing_code:
                flash('Ya existe un servicio con ese código', 'error')
                return render_template('admin/services/new.html', categories=categories, formulas=[])
            
            # Obtener checkbox de exclusivo para enfermeras
            is_nurse_exclusive = request.form.get('is_nurse_exclusive') == 'on'
            
            # Crear el servicio
            service = Service(
                name_es=name_es,
                name_en=name_en,
                code=code,
                description_es=description_es,
                description_en=description_en,
                service_type=service_type,
                duration_minutes=int(duration_minutes) if duration_minutes else None,
                calculation_type=calculation_type,
                base_price=float(base_price) if base_price else 0.0,
                formula_id=int(formula_id) if formula_id else None,
                multiplier_type=multiplier_type,
                is_nurse_exclusive=is_nurse_exclusive,
                created_by=current_user.id
            )
            
            db.session.add(service)
            db.session.flush()  # Para obtener el ID
            
            # Procesar tarifas por categoría
            categories = ServiceCategory.query.filter_by(is_active=True).all()
            for category in categories:
                price_key = f'price_category_{category.id}'
                price_value = request.form.get(price_key)
                multiplier_key = f'multiplier_category_{category.id}'
                multiplier_value = request.form.get(multiplier_key, '1.0')
                billing_code_key = f'billing_code_category_{category.id}'
                billing_code_value = request.form.get(billing_code_key, '').strip()
                
                # Campos para hora variable
                first_hour_key = f'first_hour_price_category_{category.id}'
                first_hour_value = request.form.get(first_hour_key)
                additional_hour_key = f'additional_hour_price_category_{category.id}'
                additional_hour_value = request.form.get(additional_hour_key)
                
                # Si es hora variable, usar esos campos
                if multiplier_type == 'variable_hours':
                    if first_hour_value and additional_hour_value:
                        try:
                            first_hour_price = float(first_hour_value)
                            additional_hour_price = float(additional_hour_value)
                            if first_hour_price > 0 and additional_hour_price > 0:
                                service_price = ServicePrice(
                                    service_id=service.id,
                                    service_category_id=category.id,
                                    price=first_hour_price,  # Guardar primera hora como precio base
                                    first_hour_price=first_hour_price,
                                    additional_hour_price=additional_hour_price,
                                    category_multiplier=multiplier_value if multiplier_value else 1.0,
                                    billing_code=billing_code_value if billing_code_value else None,
                                    created_by=current_user.id
                                )
                                db.session.add(service_price)
                        except ValueError:
                            flash(f'Precios inválidos para {category.name}', 'error')
                            continue
                elif price_value and price_value.strip():
                    try:
                        price = float(price_value)
                        multiplier = float(multiplier_value)
                        if price > 0:
                            service_price = ServicePrice(
                                service_id=service.id,
                                service_category_id=category.id,
                                price=price,
                                category_multiplier=multiplier,
                                billing_code=billing_code_value if billing_code_value else None,
                                created_by=current_user.id
                            )
                            db.session.add(service_price)
                    except ValueError:
                        flash(f'Precio o multiplicador inválido para {category.name}', 'error')
                        continue
            
            db.session.commit()
            
            flash(f'Servicio "{name_es}" / "{name_en}" creado exitosamente', 'success')
            return redirect(url_for('admin_services.index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear servicio: {str(e)}', 'error')
            return render_template('admin/services/new.html')
    
    # Obtener fórmulas disponibles
    from models.formula import Formula
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).all()
    
    return render_template('admin/services/new.html', categories=categories, formulas=formulas)

@admin_services_bp.route('/<int:service_id>')
@login_required
@require_permission('admin', 'view')
def show_service(service_id):
    """Ver detalles de un servicio"""
    service = Service.query.get_or_404(service_id)
    prices = ServicePrice.get_prices_for_service(service_id)
    categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    return render_template('admin/services/show.html', service=service, prices=prices, categories=categories)

@admin_services_bp.route('/<int:service_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'edit')
def edit_service(service_id):
    """Editar servicio"""
    service = Service.query.get_or_404(service_id)
    
    # Cargar datos necesarios para el formulario
    categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    prices = ServicePrice.get_prices_for_service(service_id)
    
    # Obtener fórmulas disponibles
    from models.formula import Formula
    formulas = Formula.query.filter_by(is_active=True).order_by(Formula.name).all()
    
    if request.method == 'POST':
        try:
            name_es = request.form.get('name_es').strip()
            name_en = request.form.get('name_en').strip()
            description_es = request.form.get('description_es')
            description_en = request.form.get('description_en')
            service_type = request.form.get('service_type')
            duration_minutes = request.form.get('duration_minutes')
            
            # Nuevos campos de cálculo
            calculation_type = request.form.get('calculation_type', 'fixed')
            base_price = request.form.get('base_price')
            formula_id = request.form.get('formula_id')
            multiplier_type = request.form.get('multiplier_type', 'km')
            
            if not name_es or not name_en:
                flash('Los nombres en español e inglés son obligatorios', 'error')
                return render_template('admin/services/edit.html', service=service, categories=categories, prices=prices, formulas=formulas)
            
            # Obtener checkbox de exclusivo para enfermeras
            is_nurse_exclusive = request.form.get('is_nurse_exclusive') == 'on'
            
            # Actualizar el servicio (el código NO se modifica)
            service.name_es = name_es
            service.name_en = name_en
            # service.code NO se actualiza - es inmutable después de la creación
            service.description_es = description_es
            service.description_en = description_en
            service.service_type = service_type if service_type else None
            service.duration_minutes = int(duration_minutes) if duration_minutes else None
            service.calculation_type = calculation_type if calculation_type else 'fixed'
            service.base_price = float(base_price) if base_price else 0.0
            service.formula_id = int(formula_id) if formula_id else None
            service.multiplier_type = multiplier_type if multiplier_type else 'km'
            service.is_nurse_exclusive = is_nurse_exclusive
            
            # Actualizar tarifas
            categories = ServiceCategory.query.filter_by(is_active=True).all()
            for category in categories:
                price_key = f'price_category_{category.id}'
                price_value = request.form.get(price_key)
                
                # Campos para hora variable
                first_hour_key = f'first_hour_price_category_{category.id}'
                first_hour_value = request.form.get(first_hour_key)
                additional_hour_key = f'additional_hour_price_category_{category.id}'
                additional_hour_value = request.form.get(additional_hour_key)
                
                # Buscar tarifa existente
                existing_price = ServicePrice.get_price(service_id, category.id)
                
                # Si es hora variable, usar esos campos
                if multiplier_type == 'variable_hours':
                    if first_hour_value and additional_hour_value:
                        try:
                            first_hour_price = float(first_hour_value)
                            additional_hour_price = float(additional_hour_value)
                            if first_hour_price > 0 and additional_hour_price > 0:
                                if existing_price:
                                    existing_price.price = first_hour_price
                                    existing_price.first_hour_price = first_hour_price
                                    existing_price.additional_hour_price = additional_hour_price
                                    existing_price.is_active = True
                                else:
                                    service_price = ServicePrice(
                                        service_id=service_id,
                                        service_category_id=category.id,
                                        price=first_hour_price,
                                        first_hour_price=first_hour_price,
                                        additional_hour_price=additional_hour_price,
                                        created_by=current_user.id
                                    )
                                    db.session.add(service_price)
                        except ValueError:
                            flash(f'Precios inválidos para {category.name}', 'error')
                            continue
                    elif existing_price:
                        # Si no se especifican precios, desactivar la tarifa
                        existing_price.is_active = False
                elif price_value and price_value.strip():
                    try:
                        price = float(price_value)
                        if price > 0:
                            if existing_price:
                                existing_price.price = price
                                existing_price.first_hour_price = None
                                existing_price.additional_hour_price = None
                                existing_price.is_active = True
                            else:
                                service_price = ServicePrice(
                                    service_id=service_id,
                                    service_category_id=category.id,
                                    price=price,
                                    created_by=current_user.id
                                )
                                db.session.add(service_price)
                        elif existing_price:
                            # Si el precio es 0 o negativo, desactivar la tarifa
                            existing_price.is_active = False
                    except ValueError:
                        flash(f'Precio inválido para {category.name}', 'error')
                        continue
                elif existing_price:
                    # Si no se especifica precio, desactivar la tarifa
                    existing_price.is_active = False
            
            db.session.commit()
            
            flash(f'Servicio "{name_es}" / "{name_en}" actualizado exitosamente', 'success')
            return redirect(url_for('admin_services.show_service', service_id=service.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar servicio: {str(e)}', 'error')
            return render_template('admin/services/edit.html', service=service, categories=categories, prices=prices, formulas=formulas)
    
    return render_template('admin/services/edit.html', service=service, categories=categories, prices=prices, formulas=formulas)

@admin_services_bp.route('/<int:service_id>/delete', methods=['POST'])
@login_required
@require_permission('admin', 'delete')
def delete_service(service_id):
    """Eliminar servicio"""
    try:
        service = Service.query.get_or_404(service_id)
        name = service.name_es
        
        # Verificar si el servicio tiene atenciones médicas asociadas
        if service.attention_services.count() > 0:
            flash(f'No se puede eliminar el servicio "{name}" porque tiene atenciones médicas asociadas', 'error')
            return redirect(url_for('admin_services.index'))
        
        # Eliminar primero los precios asociados
        ServicePrice.query.filter_by(service_id=service_id).delete()
        
        # Eliminar el servicio
        db.session.delete(service)
        db.session.commit()
        
        flash(f'Servicio "{name}" eliminado exitosamente', 'success')
        return redirect(url_for('admin_services.index'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar servicio: {str(e)}', 'error')
        return redirect(url_for('admin_services.index'))

@admin_services_bp.route('/<int:service_id>/toggle-status', methods=['POST'])
@login_required
@require_permission('admin', 'edit')
def toggle_service_status(service_id):
    """Activar/desactivar servicio"""
    try:
        service = Service.query.get_or_404(service_id)
        service.is_active = not service.is_active
        status = 'activado' if service.is_active else 'desactivado'
        
        db.session.commit()
        
        flash(f'Servicio "{service.name_es}" {status} exitosamente', 'success')
        return redirect(url_for('admin_services.index'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado del servicio: {str(e)}', 'error')
        return redirect(url_for('admin_services.index'))

# ============================================================================
# TARIFAS
# ============================================================================

@admin_services_bp.route('/<int:service_id>/prices', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'edit')
def manage_prices(service_id):
    """Gestionar tarifas de un servicio"""
    service = Service.query.get_or_404(service_id)
    
    if request.method == 'POST':
        try:
            # Actualizar tarifas existentes
            existing_prices = ServicePrice.get_prices_for_service(service_id)
            for price in existing_prices:
                price_key = f'price_{price.id}'
                price_value = request.form.get(price_key)
                billing_code_key = f'billing_code_{price.id}'
                billing_code_value = request.form.get(billing_code_key, '').strip()
                
                # Campos para hora variable
                first_hour_key = f'first_hour_price_{price.id}'
                first_hour_value = request.form.get(first_hour_key)
                additional_hour_key = f'additional_hour_price_{price.id}'
                additional_hour_value = request.form.get(additional_hour_key)
                
                # Si es hora variable, usar esos campos
                if service.multiplier_type == 'variable_hours':
                    if first_hour_value and additional_hour_value:
                        try:
                            first_hour_price = float(first_hour_value)
                            additional_hour_price = float(additional_hour_value)
                            if first_hour_price > 0 and additional_hour_price > 0:
                                price.price = first_hour_price
                                price.first_hour_price = first_hour_price
                                price.additional_hour_price = additional_hour_price
                                price.billing_code = billing_code_value if billing_code_value else None
                                price.is_active = True
                            else:
                                price.is_active = False
                        except ValueError:
                            flash(f'Precios inválidos para {price.service_category.name}', 'error')
                            continue
                    else:
                        price.is_active = False
                elif price_value and price_value.strip():
                    try:
                        new_price = float(price_value)
                        if new_price > 0:
                            price.price = new_price
                            price.first_hour_price = None
                            price.additional_hour_price = None
                            price.billing_code = billing_code_value if billing_code_value else None
                            price.is_active = True
                        else:
                            price.is_active = False
                    except ValueError:
                        flash(f'Precio inválido para {price.service_category.name}', 'error')
                        continue
                else:
                    price.is_active = False
            
            # Agregar nuevas tarifas
            categories = ServiceCategory.query.filter_by(is_active=True).all()
            for category in categories:
                # Verificar si ya existe una tarifa para esta categoría
                existing_price = ServicePrice.get_price(service_id, category.id)
                if not existing_price:
                    price_key = f'new_price_category_{category.id}'
                    price_value = request.form.get(price_key)
                    billing_code_key = f'new_billing_code_category_{category.id}'
                    billing_code_value = request.form.get(billing_code_key, '').strip()
                    
                    # Campos para hora variable
                    first_hour_key = f'new_first_hour_price_category_{category.id}'
                    first_hour_value = request.form.get(first_hour_key)
                    additional_hour_key = f'new_additional_hour_price_category_{category.id}'
                    additional_hour_value = request.form.get(additional_hour_key)
                    
                    # Si es hora variable, usar esos campos
                    if service.multiplier_type == 'variable_hours':
                        if first_hour_value and additional_hour_value:
                            try:
                                first_hour_price = float(first_hour_value)
                                additional_hour_price = float(additional_hour_value)
                                if first_hour_price > 0 and additional_hour_price > 0:
                                    service_price = ServicePrice(
                                        service_id=service_id,
                                        service_category_id=category.id,
                                        price=first_hour_price,
                                        first_hour_price=first_hour_price,
                                        additional_hour_price=additional_hour_price,
                                        billing_code=billing_code_value if billing_code_value else None,
                                        created_by=current_user.id
                                    )
                                    db.session.add(service_price)
                            except ValueError:
                                flash(f'Precios inválidos para {category.name}', 'error')
                                continue
                    elif price_value and price_value.strip():
                        try:
                            price = float(price_value)
                            if price > 0:
                                service_price = ServicePrice(
                                    service_id=service_id,
                                    service_category_id=category.id,
                                    price=price,
                                    billing_code=billing_code_value if billing_code_value else None,
                                    created_by=current_user.id
                                )
                                db.session.add(service_price)
                        except ValueError:
                            flash(f'Precio inválido para {category.name}', 'error')
                            continue
            
            db.session.commit()
            flash('Tarifas actualizadas exitosamente', 'success')
            return redirect(url_for('admin_services.show_service', service_id=service_id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar tarifas: {str(e)}', 'error')
    
    prices = ServicePrice.get_prices_for_service(service_id)
    categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
    return render_template('admin/services/manage_prices.html', service=service, prices=prices, categories=categories)

@admin_services_bp.route('/<int:service_id>/prices/<int:price_id>/toggle', methods=['POST'])
@login_required
@require_permission('admin', 'edit')
def toggle_price_status(service_id, price_id):
    """Activar/desactivar tarifa específica"""
    try:
        price = ServicePrice.query.get_or_404(price_id)
        if price.service_id != service_id:
            flash('Tarifa no válida para este servicio', 'error')
            return redirect(url_for('admin_services.show_service', service_id=service_id))
        
        price.is_active = not price.is_active
        status = 'activada' if price.is_active else 'desactivada'
        
        db.session.commit()
        
        flash(f'Tarifa {status} exitosamente', 'success')
        return redirect(url_for('admin_services.show_service', service_id=service_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado de la tarifa: {str(e)}', 'error')
        return redirect(url_for('admin_services.show_service', service_id=service_id))

@admin_services_bp.route('/<int:service_id>/prices/<int:price_id>/delete', methods=['POST'])
@login_required
@require_permission('admin', 'delete')
def delete_price(service_id, price_id):
    """Eliminar tarifa específica"""
    try:
        price = ServicePrice.query.get_or_404(price_id)
        if price.service_id != service_id:
            flash('Tarifa no válida para este servicio', 'error')
            return redirect(url_for('admin_services.show_service', service_id=service_id))
        
        # Obtener información antes de eliminar
        category_name = price.service_category.name if price.service_category else 'Sin categoría'
        
        # Eliminar la tarifa
        db.session.delete(price)
        db.session.commit()
        
        flash(f'Tarifa de la categoría "{category_name}" eliminada exitosamente', 'success')
        return redirect(url_for('admin_services.show_service', service_id=service_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar la tarifa: {str(e)}', 'error')
        return redirect(url_for('admin_services.show_service', service_id=service_id))

# ============================================================================
# EXPORTACIÓN A EXCEL Y CSV
# ============================================================================

@admin_services_bp.route('/export/excel')
@login_required
@require_permission('admin', 'view')
def export_services_excel():
    """Exportar servicios a Excel con todas las tarifas por categoría"""
    try:
        # Obtener todos los servicios con sus precios
        services = Service.query.order_by(Service.name_es).all()
        categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
        
        # Crear libro de Excel
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Servicios y Tarifas"
        
        # Configurar columnas básicas
        columns = [
            ("ID", 8),
            ("Código", 15),
            ("Nombre Español", 30),
            ("Nombre Inglés", 30),
            ("Tipo", 20),
            ("Duración (min)", 15),
            ("Estado", 10)
        ]
        
        # Agregar columnas de categorías
        for category in categories:
            columns.append((f"Precio {category.name}", 15))
        
        # Escribir encabezados
        for col_num, (column_title, width) in enumerate(columns, 1):
            cell = ws.cell(row=1, column=col_num, value=column_title)
            cell.font = Font(bold=True)
            ws.column_dimensions[get_column_letter(col_num)].width = width
        
        # Escribir datos de servicios
        for row_num, service in enumerate(services, 2):
            # Datos básicos del servicio
            basic_data = [
                service.id,
                service.code,
                service.name_es,
                service.name_en,
                service.service_type or "",
                service.duration_minutes or "",
                "Activo" if service.is_active else "Inactivo"
            ]
            
            # Escribir datos básicos
            for col_num, value in enumerate(basic_data, 1):
                ws.cell(row=row_num, column=col_num, value=value)
            
            # Obtener precios para cada categoría
            service_prices = {price.service_category_id: price for price in service.prices.filter_by(is_active=True)}
            
            # Escribir precios por categoría
            for col_num, category in enumerate(categories, len(basic_data) + 1):
                price_obj = service_prices.get(category.id)
                if price_obj and price_obj.is_active:
                    price_value = price_obj.price
                    cell = ws.cell(row=row_num, column=col_num, value=price_value)
                    cell.number_format = '#,##0.00'  # Formato de moneda
                else:
                    ws.cell(row=row_num, column=col_num, value="")
        
        # Crear archivo en memoria
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        # Preparar respuesta
        filename = f"servicios_tarifas_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        
        from flask import Response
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
        
        # Devolver error como JSON para mejor debugging
        from flask import jsonify
        return jsonify({
            'error': True,
            'message': f'Error al exportar servicios a Excel: {str(e)}',
            'details': str(e)
        }), 500

@admin_services_bp.route('/export/csv')
@login_required
@require_permission('admin', 'view')
def export_services_csv():
    """Exportar servicios a CSV con todas las tarifas por categoría"""
    try:
        # Obtener todos los servicios con sus precios
        services = Service.query.order_by(Service.name_es).all()
        categories = ServiceCategory.query.filter_by(is_active=True).order_by(ServiceCategory.name).all()
        
        # Crear contenido CSV
        import csv
        import io
        
        output = io.StringIO()
        writer = csv.writer(output)
        
        # Escribir encabezados
        headers = [
            "ID", "Código", "Nombre Español", "Nombre Inglés", 
            "Tipo", "Duración (min)", "Estado"
        ]
        
        # Agregar columnas de categorías
        for category in categories:
            headers.append(f"Precio {category.name}")
        
        writer.writerow(headers)
        
        # Escribir datos de servicios
        for service in services:
            # Datos básicos del servicio
            row_data = [
                service.id,
                service.code,
                service.name_es,
                service.name_en,
                service.service_type or "",
                service.duration_minutes or "",
                "Activo" if service.is_active else "Inactivo"
            ]
            
            # Obtener precios para cada categoría
            service_prices = {price.service_category_id: price for price in service.prices.filter_by(is_active=True)}
            
            # Agregar precios por categoría
            for category in categories:
                price_obj = service_prices.get(category.id)
                if price_obj and price_obj.is_active:
                    price_value = price_obj.price or 0
                    row_data.append(str(price_value))
                else:
                    row_data.append("")
            
            writer.writerow(row_data)
        
        # Preparar respuesta
        filename = f"servicios_tarifas_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        
        from flask import Response
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'text/csv; charset=utf-8'
            }
        )
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        
        # Devolver error como JSON para mejor debugging
        from flask import jsonify
        return jsonify({
            'error': True,
            'message': f'Error al exportar servicios a CSV: {str(e)}',
            'details': str(e)
        }), 500
