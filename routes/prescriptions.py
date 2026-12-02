"""
Rutas de Prescripciones para GUESTMEDICAL
Módulo en desarrollo - Próximamente
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user

prescriptions_bp = Blueprint('prescriptions', __name__, url_prefix='/prescriptions')

@prescriptions_bp.route('/')
@login_required
def index():
    """Página principal de prescripciones - Próximamente"""
    return render_template('prescriptions/index.html')

@prescriptions_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Crear nueva prescripción - Próximamente"""
    flash('El módulo de prescripciones estará disponible próximamente', 'info')
    return redirect(url_for('prescriptions.index'))

@prescriptions_bp.route('/<int:prescription_id>')
@login_required
def show(prescription_id):
    """Ver detalles de la prescripción - Próximamente"""
    flash('El módulo de prescripciones estará disponible próximamente', 'info')
    return redirect(url_for('prescriptions.index'))

@prescriptions_bp.route('/<int:prescription_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(prescription_id):
    """Editar prescripción - Próximamente"""
    flash('El módulo de prescripciones estará disponible próximamente', 'info')
    return redirect(url_for('prescriptions.index'))