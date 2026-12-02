"""
Rutas de Administración de Categorías de Servicios para GUESTMEDICAL
Gestión de categorías de servicios y hoteles
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.service_category import ServiceCategory, Hotel
from models.user import User

admin_service_categories_bp = Blueprint('admin_service_categories', __name__, url_prefix='/admin/service-categories')

@admin_service_categories_bp.before_request
def require_admin():
    """Verificar que el usuario sea administrador"""
    if not current_user.is_authenticated or not current_user.has_permission('admin'):
        flash('Acceso denegado. Se requieren permisos de administrador.', 'error')
        return redirect(url_for('main.dashboard'))

# ============================================================================
# CATEGORÍAS DE SERVICIOS
# ============================================================================

@admin_service_categories_bp.route('/')
@login_required
@require_permission('admin', 'view')
def index():
    """Lista de categorías de servicios"""
    categories = ServiceCategory.query.order_by(ServiceCategory.name).all()
    return render_template('admin/service_categories/index.html', categories=categories)

@admin_service_categories_bp.route('/new', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'create')
def new_category():
    """Crear nueva categoría de servicio"""
    if request.method == 'POST':
        try:
            name = request.form.get('name').strip()
            description = request.form.get('description')
            price_multiplier = float(request.form.get('price_multiplier', 1.0))
            
            if not name:
                flash('El nombre de la categoría es obligatorio', 'error')
                return render_template('admin/service_categories/new.html')
            
            # Verificar que no exista una categoría con el mismo nombre
            existing = ServiceCategory.query.filter_by(name=name).first()
            if existing:
                flash('Ya existe una categoría con ese nombre', 'error')
                return render_template('admin/service_categories/new.html')
            
            category = ServiceCategory(
                name=name,
                description=description,
                price_multiplier=price_multiplier,
                created_by=current_user.id
            )
            
            db.session.add(category)
            db.session.commit()
            
            flash(f'Categoría "{name}" creada exitosamente', 'success')
            return redirect(url_for('admin_service_categories.index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear categoría: {str(e)}', 'error')
            return render_template('admin/service_categories/new.html')
    
    return render_template('admin/service_categories/new.html')

@admin_service_categories_bp.route('/<int:category_id>')
@login_required
@require_permission('admin', 'view')
def show_category(category_id):
    """Ver detalles de una categoría de servicio"""
    category = ServiceCategory.query.get_or_404(category_id)
    hotels = Hotel.query.filter_by(service_category_id=category_id).order_by(Hotel.name).all()
    return render_template('admin/service_categories/show.html', category=category, hotels=hotels)

@admin_service_categories_bp.route('/<int:category_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'edit')
def edit_category(category_id):
    """Editar categoría de servicio"""
    category = ServiceCategory.query.get_or_404(category_id)
    
    if request.method == 'POST':
        try:
            name = request.form.get('name').strip()
            description = request.form.get('description')
            price_multiplier = float(request.form.get('price_multiplier', 1.0))
            
            if not name:
                flash('El nombre de la categoría es obligatorio', 'error')
                return render_template('admin/service_categories/edit.html', category=category)
            
            # Verificar que no exista otra categoría con el mismo nombre
            existing = ServiceCategory.query.filter(ServiceCategory.name == name, ServiceCategory.id != category_id).first()
            if existing:
                flash('Ya existe otra categoría con ese nombre', 'error')
                return render_template('admin/service_categories/edit.html', category=category)
            
            category.name = name
            category.description = description
            category.price_multiplier = price_multiplier
            
            db.session.commit()
            
            flash(f'Categoría "{name}" actualizada exitosamente', 'success')
            return redirect(url_for('admin_service_categories.show_category', category_id=category.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar categoría: {str(e)}', 'error')
            return render_template('admin/service_categories/edit.html', category=category)
    
    return render_template('admin/service_categories/edit.html', category=category)

@admin_service_categories_bp.route('/<int:category_id>/delete', methods=['POST'])
@login_required
@require_permission('admin', 'delete')
def delete_category(category_id):
    """Eliminar categoría de servicio"""
    try:
        category = ServiceCategory.query.get_or_404(category_id)
        
        # Verificar si tiene hoteles asociados
        if category.hotels:
            flash('No se puede eliminar la categoría porque tiene hoteles asociados', 'error')
            return redirect(url_for('admin_service_categories.show_category', category_id=category.id))
        
        name = category.name
        db.session.delete(category)
        db.session.commit()
        
        flash(f'Categoría "{name}" eliminada exitosamente', 'success')
        return redirect(url_for('admin_service_categories.index'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar categoría: {str(e)}', 'error')
        return redirect(url_for('admin_service_categories.index'))

@admin_service_categories_bp.route('/<int:category_id>/toggle-status', methods=['POST'])
@login_required
@require_permission('admin', 'edit')
def toggle_category_status(category_id):
    """Activar/desactivar categoría de servicio"""
    try:
        category = ServiceCategory.query.get_or_404(category_id)
        category.is_active = not category.is_active
        status = 'activada' if category.is_active else 'desactivada'
        
        db.session.commit()
        
        flash(f'Categoría "{category.name}" {status} exitosamente', 'success')
        return redirect(url_for('admin_service_categories.index'))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado de la categoría: {str(e)}', 'error')
        return redirect(url_for('admin_service_categories.index'))

# ============================================================================
# HOTELES
# ============================================================================

@admin_service_categories_bp.route('/<int:category_id>/hotels/new', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'create')
def new_hotel(category_id):
    """Crear nuevo hotel en una categoría"""
    category = ServiceCategory.query.get_or_404(category_id)
    
    if request.method == 'POST':
        try:
            name = request.form.get('name').strip()
            address = request.form.get('address')
            city = request.form.get('city')
            phone = request.form.get('phone')
            email = request.form.get('email')
            contact_person = request.form.get('contact_person')
            
            if not name:
                flash('El nombre del hotel es obligatorio', 'error')
                return render_template('admin/service_categories/new_hotel.html', category=category)
            
            hotel = Hotel(
                name=name,
                address=address,
                city=city,
                phone=phone,
                email=email,
                contact_person=contact_person,
                service_category_id=category_id,
                created_by=current_user.id
            )
            
            db.session.add(hotel)
            db.session.commit()
            
            flash(f'Hotel "{name}" creado exitosamente en {category.name}', 'success')
            return redirect(url_for('admin_service_categories.show_category', category_id=category_id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear hotel: {str(e)}', 'error')
            return render_template('admin/service_categories/new_hotel.html', category=category)
    
    return render_template('admin/service_categories/new_hotel.html', category=category)

@admin_service_categories_bp.route('/hotels/<int:hotel_id>/edit', methods=['GET', 'POST'])
@login_required
@require_permission('admin', 'edit')
def edit_hotel(hotel_id):
    """Editar hotel"""
    hotel = Hotel.query.get_or_404(hotel_id)
    
    if request.method == 'POST':
        try:
            name = request.form.get('name').strip()
            address = request.form.get('address')
            city = request.form.get('city')
            phone = request.form.get('phone')
            email = request.form.get('email')
            contact_person = request.form.get('contact_person')
            
            if not name:
                flash('El nombre del hotel es obligatorio', 'error')
                return render_template('admin/service_categories/edit_hotel.html', hotel=hotel)
            
            hotel.name = name
            hotel.address = address
            hotel.city = city
            hotel.phone = phone
            hotel.email = email
            hotel.contact_person = contact_person
            
            db.session.commit()
            
            flash(f'Hotel "{name}" actualizado exitosamente', 'success')
            return redirect(url_for('admin_service_categories.show_category', category_id=hotel.service_category_id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar hotel: {str(e)}', 'error')
            return render_template('admin/service_categories/edit_hotel.html', hotel=hotel)
    
    return render_template('admin/service_categories/edit_hotel.html', hotel=hotel)

@admin_service_categories_bp.route('/hotels/<int:hotel_id>/delete', methods=['POST'])
@login_required
@require_permission('admin', 'delete')
def delete_hotel(hotel_id):
    """Eliminar hotel"""
    try:
        hotel = Hotel.query.get_or_404(hotel_id)
        category_id = hotel.service_category_id
        name = hotel.name
        
        db.session.delete(hotel)
        db.session.commit()
        
        flash(f'Hotel "{name}" eliminado exitosamente', 'success')
        return redirect(url_for('admin_service_categories.show_category', category_id=category_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar hotel: {str(e)}', 'error')
        return redirect(url_for('admin_service_categories.index'))

@admin_service_categories_bp.route('/hotels/<int:hotel_id>/toggle-status', methods=['POST'])
@login_required
@require_permission('admin', 'edit')
def toggle_hotel_status(hotel_id):
    """Activar/desactivar hotel"""
    try:
        hotel = Hotel.query.get_or_404(hotel_id)
        hotel.is_active = not hotel.is_active
        status = 'activado' if hotel.is_active else 'desactivado'
        
        db.session.commit()
        
        flash(f'Hotel "{hotel.name}" {status} exitosamente', 'success')
        return redirect(url_for('admin_service_categories.show_category', category_id=hotel.service_category_id))
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al cambiar estado del hotel: {str(e)}', 'error')
        return redirect(url_for('admin_service_categories.index'))























