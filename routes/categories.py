"""
Rutas de Categorías para el Sistema de Inventario
Gestión de categorías con siglas para códigos automáticos
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db
from models.catalog_admin import CatalogAdmin

categories_bp = Blueprint('categories', __name__, url_prefix='/categories')

@categories_bp.route('/')
@login_required
def index():
    """Lista de categorías"""
    categories = CatalogAdmin.query.filter_by(catalog_type='category').order_by(CatalogAdmin.name).all()
    return render_template('categories/index.html', categories=categories)

@categories_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Crear nueva categoría"""
    if request.method == 'POST':
        try:
            # Verificar si la categoría ya existe
            name = request.form.get('name').strip()
            acronym = request.form.get('acronym').strip().upper()
            
            existing_category = CatalogAdmin.query.filter(
                CatalogAdmin.catalog_type == 'category',
                (CatalogAdmin.name == name) | (CatalogAdmin.code == acronym)
            ).first()
            
            if existing_category:
                if existing_category.name == name:
                    flash('Ya existe una categoría con ese nombre', 'error')
                else:
                    flash('Ya existe una categoría con esas siglas', 'error')
                return render_template('categories/new.html')
            
            # Crear nueva categoría
            category = CatalogAdmin(
                catalog_type='category',
                name=name,
                description=request.form.get('description'),
                code=acronym,
                is_active=True,
                created_by=current_user.id
            )
            
            db.session.add(category)
            db.session.commit()
            
            flash('Categoría creada exitosamente', 'success')
            return redirect(url_for('categories.index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear categoría: {str(e)}', 'error')
            return render_template('categories/new.html')
    
    return render_template('categories/new.html')

@categories_bp.route('/<int:category_id>')
@login_required
def show(category_id):
    """Ver detalles de la categoría"""
    category = CatalogAdmin.query.filter_by(catalog_type='category', id=category_id).first_or_404()
    return render_template('categories/show.html', category=category)

@categories_bp.route('/<int:category_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(category_id):
    """Editar categoría"""
    category = CatalogAdmin.query.filter_by(catalog_type='category', id=category_id).first_or_404()
    
    if request.method == 'POST':
        try:
            # Verificar si el nombre o siglas ya existen en otra categoría
            name = request.form.get('name').strip()
            acronym = request.form.get('acronym').strip().upper()
            
            existing_category = CatalogAdmin.query.filter(
                CatalogAdmin.catalog_type == 'category',
                CatalogAdmin.id != category_id,
                (CatalogAdmin.name == name) | (CatalogAdmin.code == acronym)
            ).first()
            
            if existing_category:
                if existing_category.name == name:
                    flash('Ya existe otra categoría con ese nombre', 'error')
                else:
                    flash('Ya existe otra categoría con esas siglas', 'error')
                return render_template('categories/edit.html', category=category)
            
            # Actualizar categoría
            category.name = name
            category.description = request.form.get('description')
            category.code = acronym
            
            db.session.commit()
            flash('Categoría actualizada exitosamente', 'success')
            return redirect(url_for('categories.show', category_id=category.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar categoría: {str(e)}', 'error')
            return render_template('categories/edit.html', category=category)
    
    return render_template('categories/edit.html', category=category)

@categories_bp.route('/<int:category_id>/delete', methods=['POST'])
@login_required
def delete(category_id):
    """Eliminar categoría (soft delete)"""
    category = CatalogAdmin.query.filter_by(catalog_type='category', id=category_id).first_or_404()
    
    try:
        # Verificar si hay ítems usando esta categoría
        if category.items.count() > 0:
            flash('No se puede eliminar la categoría porque tiene ítems asociados', 'error')
            return redirect(url_for('categories.index'))
        
        category.is_active = False
        db.session.commit()
        flash('Categoría eliminada exitosamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar categoría: {str(e)}', 'error')
    
    return redirect(url_for('categories.index'))

@categories_bp.route('/api/active')
@login_required
def api_active():
    """API para obtener categorías activas (para formularios)"""
    categories = CatalogAdmin.query.filter_by(catalog_type='category', is_active=True).order_by(CatalogAdmin.name).all()
    return jsonify([cat.to_dict() for cat in categories])

@categories_bp.route('/api/<acronym>/next-code')
@login_required
def api_next_code(acronym):
    """API para obtener el siguiente código de una categoría"""
    try:
        # Buscar el siguiente código disponible para la sigla
        category = CatalogAdmin.query.filter_by(catalog_type='category', code=acronym).first()
        if category:
            # Si existe la categoría, buscar el siguiente número
            from models.inventory import InventoryItem
            last_item = InventoryItem.query.filter(
                InventoryItem.item_code.like(f'{acronym}%')
            ).order_by(InventoryItem.item_code.desc()).first()
            
            if last_item:
                try:
                    last_number = int(last_item.item_code.replace(acronym, ''))
                    next_code = f"{acronym}{last_number + 1:03d}"
                except ValueError:
                    next_code = f"{acronym}001"
            else:
                next_code = f"{acronym}001"
        else:
            next_code = f"{acronym}001"
        return jsonify({'next_code': next_code})
    except Exception as e:
        return jsonify({'error': str(e)}), 400
