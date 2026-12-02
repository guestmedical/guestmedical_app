"""
Rutas Principales para GUESTMEDICAL
Dashboard y funcionalidades principales del sistema
"""

from flask import Blueprint, render_template, redirect, url_for
from flask_login import login_required, current_user
from utils.medical_attention_filters import get_user_attentions_count, get_user_recent_attentions
from models.patient import Patient
from models.hospitalization import Hospitalization
from models.inventory import InventoryItem

main_bp = Blueprint('main', __name__)

@main_bp.route('/')
def index():
    """Página principal"""
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return render_template('main/index.html')

@main_bp.route('/test_botones')
def test_botones():
    """Página de prueba para verificar JavaScript"""
    return render_template('test_botones.html')

@main_bp.route('/dashboard')
@login_required
def dashboard():
    """Dashboard principal del usuario"""
    # Obtener estadísticas filtradas según el rol del usuario
    attentions_count = get_user_attentions_count()
    recent_attentions = get_user_recent_attentions(limit=5)
    
    # Contar total de pacientes activos
    patients_count = Patient.query.filter_by(is_active=True).count()
    
    # Contar hospitalizaciones activas (sin fecha de alta)
    hospitalizations_count = Hospitalization.query.filter(
        Hospitalization.discharge_date.is_(None),
        Hospitalization.status == 'active'
    ).count()
    
    # Contar ítems con stock bajo (current_stock <= minimum_stock)
    low_stock_count = InventoryItem.query.filter(
        InventoryItem.is_active == True,
        InventoryItem.current_stock <= InventoryItem.minimum_stock
    ).count()
    
    return render_template('main/dashboard.html', 
                         attentions_count=attentions_count,
                         recent_attentions=recent_attentions,
                         patients_count=patients_count,
                         hospitalizations_count=hospitalizations_count,
                         low_stock_count=low_stock_count)

@main_bp.route('/about')
def about():
    """Acerca de GUESTMEDICAL"""
    return render_template('main/about.html')


