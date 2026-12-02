"""
Rutas de Fórmulas para GUESTMEDICAL
Gestión de fórmulas médicas predeterminadas con insumos específicos
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db
from models.formula import Formula, FormulaItem
from models.inventory import InventoryItem
from sqlalchemy import or_
import re

formulas_bp = Blueprint('formulas', __name__, url_prefix='/formulas')

def generate_formula_code():
    """Generar código único para fórmula"""
    last_formula = Formula.query.order_by(Formula.id.desc()).first()
    if last_formula:
        # Extraer número del último código
        match = re.search(r'F(\d+)', last_formula.formula_code)
        if match:
            last_number = int(match.group(1))
            new_number = last_number + 1
        else:
            new_number = 1
    else:
        new_number = 1
    
    return f'F{new_number:03d}'


@formulas_bp.route('/')
@login_required
def index():
    """Lista de fórmulas con filtros y paginación"""
    # Obtener parámetros de filtro
    search = request.args.get('search', '')
    category = request.args.get('category', '')
    status = request.args.get('status', '')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 10, type=int)
    
    # Validar per_page para evitar valores muy altos
    if per_page > 100:
        per_page = 100
    elif per_page < 5:
        per_page = 10
    
    # Construir query base - por defecto solo mostrar activas
    if status == 'inactive':
        query = Formula.query.filter(Formula.is_active == False)
    else:
        # Por defecto mostrar solo activas, a menos que se especifique 'all'
        query = Formula.query.filter(Formula.is_active == True)
    
    # Aplicar filtros
    if search:
        query = query.filter(
            db.or_(
                Formula.name.contains(search),
                Formula.formula_code.contains(search),
                Formula.description.contains(search)
            )
        )
    
    if category:
        query = query.filter(Formula.category == category)
    
    # El filtro de status ya se aplicó arriba
    
    # Ordenar y paginar
    formulas = query.order_by(Formula.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
    
    # Obtener categorías únicas para el filtro
    categories = db.session.query(Formula.category).distinct().all()
    categories = [cat[0] for cat in categories if cat[0]]
    
    return render_template('formulas/index.html', 
                         formulas=formulas, 
                         categories=categories,
                         search=search,
                         category=category,
                         status=status,
                         per_page=per_page)

@formulas_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Crear nueva fórmula"""
    if request.method == 'POST':
        try:
            # Generar código único
            formula_code = generate_formula_code()
            
            # Crear nueva fórmula
            formula = Formula(
                formula_code=formula_code,
                name=request.form.get('name'),
                description=request.form.get('description'),
                category=request.form.get('category', 'general'),
                created_by=current_user.id
            )
            
            db.session.add(formula)
            db.session.flush()  # Para obtener el ID de la fórmula
            
            # Procesar items de la fórmula
            item_ids = request.form.getlist('item_id[]')
            quantities = request.form.getlist('quantity[]')
            notes = request.form.getlist('notes[]')
            
            for i, item_id in enumerate(item_ids):
                if item_id and quantities[i]:
                    formula_item = FormulaItem(
                        formula_id=formula.id,
                        item_id=int(item_id),
                        quantity=int(quantities[i]),
                        notes=notes[i] if notes[i] else None
                    )
                    db.session.add(formula_item)
            
            db.session.commit()
            flash('Fórmula creada exitosamente', 'success')
            return redirect(url_for('formulas.show', formula_id=formula.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear fórmula: {str(e)}', 'error')
            return render_template('formulas/new.html')
    
    # Obtener items médicos disponibles para el formulario
    medical_items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    return render_template('formulas/new.html', medical_items=medical_items)

@formulas_bp.route('/<int:formula_id>')
@login_required
def show(formula_id):
    """Ver detalles de la fórmula"""
    formula = Formula.query.get_or_404(formula_id)
    return render_template('formulas/show.html', formula=formula)

@formulas_bp.route('/<int:formula_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(formula_id):
    """Editar fórmula"""
    formula = Formula.query.get_or_404(formula_id)
    
    if request.method == 'POST':
        try:
            # Actualizar datos básicos
            formula.name = request.form.get('name')
            formula.description = request.form.get('description')
            formula.category = request.form.get('category', 'general')
            
            # Eliminar items existentes
            FormulaItem.query.filter_by(formula_id=formula.id).delete()
            
            # Procesar nuevos items
            item_ids = request.form.getlist('item_id[]')
            quantities = request.form.getlist('quantity[]')
            notes = request.form.getlist('notes[]')
            
            for i, item_id in enumerate(item_ids):
                if item_id and quantities[i]:
                    formula_item = FormulaItem(
                        formula_id=formula.id,
                        item_id=int(item_id),
                        quantity=int(quantities[i]),
                        notes=notes[i] if notes[i] else None
                    )
                    db.session.add(formula_item)
            
            db.session.commit()
            flash('Fórmula actualizada exitosamente', 'success')
            return redirect(url_for('formulas.show', formula_id=formula.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar fórmula: {str(e)}', 'error')
    
    # Obtener items médicos disponibles
    medical_items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    
    return render_template('formulas/edit.html', formula=formula, medical_items=medical_items)

@formulas_bp.route('/<int:formula_id>/delete', methods=['POST'])
@login_required
def delete(formula_id):
    """Eliminar fórmula (soft delete)"""
    formula = Formula.query.get_or_404(formula_id)
    try:
        formula.is_active = False
        db.session.commit()
        flash('Fórmula eliminada exitosamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar fórmula: {str(e)}', 'error')
    
    return redirect(url_for('formulas.index'))

@formulas_bp.route('/api/search-items')
@login_required
def api_search_items():
    """API para buscar items médicos (para búsqueda AJAX)"""
    search = request.args.get('q', '').strip()
    
    if not search or len(search) < 2:
        return jsonify([])
    
    try:
        # Buscar por nombre o código del ítem
        items = InventoryItem.query.filter(
            or_(
                InventoryItem.name.ilike(f'%{search}%'),
                InventoryItem.item_code.ilike(f'%{search}%')
            ),
            InventoryItem.is_active == True
        ).limit(10).all()
        
        result = [{
            'id': item.id,
            'name': item.name,
            'item_code': item.item_code,
            'current_stock': item.get_current_stock(),
            'unit_measure': item.unit_measure,
            'category': 'Sin categoría'  # Temporalmente sin categoría
        } for item in items]
        
        return jsonify(result)
        
    except Exception as e:
        print(f"Error en búsqueda de ítems: {str(e)}")
        return jsonify([])











