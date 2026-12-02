"""
Rutas de Administración de Catálogos para GUESTMEDICAL
Sistema centralizado para gestionar todos los catálogos del sistema
"""

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.catalog_admin import CatalogAdmin

# Crear blueprint
catalog_admin_bp = Blueprint('catalog_admin', __name__, url_prefix='/admin/catalogs')

@catalog_admin_bp.route('/')
@login_required
@require_permission('admin', 'view')
def index():
    """Dashboard de administración de catálogos"""
    try:
        # Obtener todos los catálogos activos
        catalogs = CatalogAdmin.get_active_catalogs()
        
        # Estadísticas
        stats = {
            'total_types': len(catalogs),
            'total_items': sum(len(cat['items']) for cat in catalogs.values()),
            'most_used': max(catalogs.items(), key=lambda x: len(x[1]['items'])) if catalogs else None
        }
        
        return render_template('admin/catalogs/index_simple.html', 
                             catalogs=catalogs, 
                             stats=stats)
    except Exception as e:
        flash(f'Error al cargar catálogos: {str(e)}', 'error')
        # Estadísticas por defecto en caso de error
        default_stats = {
            'total_types': 0,
            'total_items': 0,
            'most_used': None
        }
        return render_template('admin/catalogs/index_simple.html', catalogs={}, stats=default_stats)

@catalog_admin_bp.route('/<catalog_type>')
@login_required
@require_permission('admin', 'view')
def list_items(catalog_type):
    """Lista de elementos de un catálogo específico"""
    try:
        # Validar tipo de catálogo
        catalog_types = [ct['type'] for ct in CatalogAdmin.get_catalog_types()]
        if catalog_type not in catalog_types:
            flash('Tipo de catálogo no válido', 'error')
            return redirect(url_for('catalog_admin.index'))
        
        # Obtener información del tipo de catálogo
        catalog_info = next(ct for ct in CatalogAdmin.get_catalog_types() if ct['type'] == catalog_type)
        
        # Obtener elementos del catálogo
        items = CatalogAdmin.get_by_type(catalog_type, active_only=False)
        
        return render_template('admin/catalogs/list.html', 
                             catalog_type=catalog_type,
                             catalog_info=catalog_info,
                             items=items)
    except Exception as e:
        flash(f'Error al cargar elementos del catálogo: {str(e)}', 'error')
        return redirect(url_for('catalog_admin.index'))

@catalog_admin_bp.route('/<catalog_type>/new', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'create')
def new_item(catalog_type):
    """Crear nuevo elemento en un catálogo"""
    try:
        # Validar tipo de catálogo
        catalog_types = [ct['type'] for ct in CatalogAdmin.get_catalog_types()]
        if catalog_type not in catalog_types:
            flash('Tipo de catálogo no válido', 'error')
            return redirect(url_for('catalog_admin.index'))
        
        # Obtener información del tipo de catálogo
        catalog_info = next(ct for ct in CatalogAdmin.get_catalog_types() if ct['type'] == catalog_type)
        
        if request.method == 'POST':
            # Obtener datos del formulario
            name = request.form.get('name', '').strip()
            description = request.form.get('description', '').strip()
            code = request.form.get('code', '').strip()
            value = request.form.get('value', '').strip()
            sort_order = int(request.form.get('sort_order', 0))
            is_active = request.form.get('is_active') == 'on'
            
            # Validaciones
            if not name:
                flash('El nombre es obligatorio', 'error')
                return render_template('admin/catalogs/new.html', 
                                     catalog_type=catalog_type,
                                     catalog_info=catalog_info)
            
            # Verificar si ya existe un elemento con el mismo nombre o código
            existing_name = CatalogAdmin.query.filter_by(
                catalog_type=catalog_type, 
                name=name.upper()
            ).first()
            
            if existing_name:
                flash('Ya existe un elemento con ese nombre', 'error')
                return render_template('admin/catalogs/new.html', 
                                     catalog_type=catalog_type,
                                     catalog_info=catalog_info)
            
            if code:
                existing_code = CatalogAdmin.query.filter_by(
                    catalog_type=catalog_type, 
                    code=code.upper()
                ).first()
                
                if existing_code:
                    flash('Ya existe un elemento con ese código', 'error')
                    return render_template('admin/catalogs/new.html', 
                                         catalog_type=catalog_type,
                                         catalog_info=catalog_info)
            
            # Crear nuevo elemento
            new_item = CatalogAdmin(
                catalog_type=catalog_type,
                name=name,
                description=description,
                code=code if code else None,
                value=value if value else None,
                sort_order=sort_order,
                is_active=is_active,
                created_by=current_user.id
            )
            
            db.session.add(new_item)
            db.session.commit()
            
            flash(f'Elemento "{name}" creado exitosamente', 'success')
            return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))
        
        return render_template('admin/catalogs/new.html', 
                             catalog_type=catalog_type,
                             catalog_info=catalog_info)
    except Exception as e:
        db.session.rollback()
        flash(f'Error al crear elemento: {str(e)}', 'error')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))

@catalog_admin_bp.route('/<catalog_type>/<int:item_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'edit')
def edit_item(catalog_type, item_id):
    """Editar elemento de un catálogo"""
    try:
        # Obtener elemento
        item = CatalogAdmin.query.filter_by(
            catalog_type=catalog_type, 
            id=item_id
        ).first_or_404()
        
        # Obtener información del tipo de catálogo
        catalog_info = next(ct for ct in CatalogAdmin.get_catalog_types() if ct['type'] == catalog_type)
        
        if request.method == 'POST':
            # Obtener datos del formulario
            name = request.form.get('name', '').strip()
            description = request.form.get('description', '').strip()
            code = request.form.get('code', '').strip()
            value = request.form.get('value', '').strip()
            sort_order = int(request.form.get('sort_order', 0))
            is_active = request.form.get('is_active') == 'on'
            
            # Validaciones
            if not name:
                flash('El nombre es obligatorio', 'error')
                return render_template('admin/catalogs/edit.html', 
                                     catalog_type=catalog_type,
                                     catalog_info=catalog_info,
                                     item=item)
            
            # Verificar si ya existe otro elemento con el mismo nombre o código
            existing_name = CatalogAdmin.query.filter(
                CatalogAdmin.catalog_type == catalog_type,
                CatalogAdmin.name == name.upper(),
                CatalogAdmin.id != item_id
            ).first()
            
            if existing_name:
                flash('Ya existe otro elemento con ese nombre', 'error')
                return render_template('admin/catalogs/edit.html', 
                                     catalog_type=catalog_type,
                                     catalog_info=catalog_info,
                                     item=item)
            
            if code:
                existing_code = CatalogAdmin.query.filter(
                    CatalogAdmin.catalog_type == catalog_type,
                    CatalogAdmin.code == code.upper(),
                    CatalogAdmin.id != item_id
                ).first()
                
                if existing_code:
                    flash('Ya existe otro elemento con ese código', 'error')
                    return render_template('admin/catalogs/edit.html', 
                                         catalog_type=catalog_type,
                                         catalog_info=catalog_info,
                                         item=item)
            
            # Actualizar elemento
            item.name = name
            item.description = description
            item.code = code if code else None
            item.value = value if value else None
            item.sort_order = sort_order
            item.is_active = is_active
            
            db.session.commit()
            
            flash(f'Elemento "{name}" actualizado exitosamente', 'success')
            return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))
        
        return render_template('admin/catalogs/edit.html', 
                             catalog_type=catalog_type,
                             catalog_info=catalog_info,
                             item=item)
    except Exception as e:
        db.session.rollback()
        flash(f'Error al actualizar elemento: {str(e)}', 'error')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))

@catalog_admin_bp.route('/<catalog_type>/<int:item_id>/delete', methods=['POST'])
@login_required
@require_permission('admin', 'delete')
def delete_item(catalog_type, item_id):
    """Eliminar elemento de un catálogo"""
    try:
        # Obtener elemento
        item = CatalogAdmin.query.filter_by(
            catalog_type=catalog_type, 
            id=item_id
        ).first_or_404()
        
        item_name = item.name
        
        # Verificar si el elemento está siendo usado
        # Aquí podrías agregar validaciones específicas según el tipo de catálogo
        
        # Eliminar elemento
        db.session.delete(item)
        db.session.commit()
        
        flash(f'Elemento "{item_name}" eliminado exitosamente', 'success')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar elemento: {str(e)}', 'error')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))

@catalog_admin_bp.route('/<catalog_type>/<int:item_id>/toggle', methods=['POST'])
@login_required
@require_permission('admin', 'edit')
def toggle_item(catalog_type, item_id):
    """Activar/desactivar elemento de un catálogo"""
    try:
        # Obtener elemento
        item = CatalogAdmin.query.filter_by(
            catalog_type=catalog_type, 
            id=item_id
        ).first_or_404()
        
        # Cambiar estado
        item.is_active = not item.is_active
        db.session.commit()
        
        status = 'activado' if item.is_active else 'desactivado'
        flash(f'Elemento "{item.name}" {status} exitosamente', 'success')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado del elemento: {str(e)}', 'error')
        return redirect(url_for('catalog_admin.list_items', catalog_type=catalog_type))

@catalog_admin_bp.route('/api/<catalog_type>')
@login_required
@require_permission('admin', 'view')
def api_get_catalog(catalog_type):
    """API para obtener elementos de un catálogo"""
    try:
        items = CatalogAdmin.get_by_type(catalog_type)
        return jsonify([item.to_dict() for item in items])
    except Exception as e:
        return jsonify({'error': str(e)}), 500
