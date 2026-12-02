"""
Rutas para gestión de Maletas Médicas
Sistema simplificado integrado con EmergencyBag existente
"""

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user
from extensions import db
from models.inventory import EmergencyBag, EmergencyBagItem, InventoryItem
from models.medical_attention import MedicalAttention
from models.hospitalization import Hospitalization
from models.employee import Employee
from datetime import datetime
import pytz

maletas_bp = Blueprint('maletas', __name__, url_prefix='/maletas')

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

@maletas_bp.route('/')
@login_required
def index():
    """Lista de maletas médicas"""
    maletas = EmergencyBag.query.filter_by(is_active=True).all()
    empleados = Employee.query.filter_by(is_active=True).all()
    return render_template('maletas/index.html', maletas=maletas, empleados=empleados)

@maletas_bp.route('/crear', methods=['GET', 'POST'])
@login_required
def crear():
    """Crear nueva maleta médica"""
    if request.method == 'POST':
        try:
            # Obtener datos del formulario
            name = request.form.get('name')
            description = request.form.get('description', '')
            assigned_to = request.form.get('assigned_to')
            bag_type = request.form.get('bag_type', 'EMERGENCIA')
            
            # Crear nueva maleta usando EmergencyBag
            maleta = EmergencyBag(
                bag_code=EmergencyBag.get_next_bag_code(),
                name=name,
                description=description,
                bag_type=bag_type,
                is_active=True,
                assigned_to=int(assigned_to) if assigned_to else None,
                status='ACTIVA',
                created_by=current_user.id
            )
            
            db.session.add(maleta)
            db.session.commit()
            
            flash(f'Maleta "{name}" creada exitosamente con código {maleta.bag_code}', 'success')
            return redirect(url_for('maletas.detalle', id=maleta.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear maleta: {str(e)}', 'error')
    
    # Obtener empleados para asignación
    empleados = Employee.query.filter_by(is_active=True).all()
    return render_template('maletas/crear.html', empleados=empleados)

@maletas_bp.route('/<int:id>')
@login_required
def detalle(id):
    """Detalle de maleta médica"""
    maleta = EmergencyBag.query.get_or_404(id)
    
    # Obtener items de la maleta
    items_maleta = db.session.query(EmergencyBagItem, InventoryItem).join(
        InventoryItem, EmergencyBagItem.inventory_item_id == InventoryItem.id
    ).filter(EmergencyBagItem.emergency_bag_id == id).all()
    
    # Verificar si está asignada a alguna atención
    atencion_asignada = None
    hospitalizacion_asignada = None
    
    if maleta.assigned_to:
        # Buscar atenciones activas asignadas al empleado
        atencion_asignada = MedicalAttention.query.filter(
            MedicalAttention.doctor_id == maleta.assigned_to,
            MedicalAttention.status.in_(['iniciada', 'en_proceso'])
        ).first()
        
        hospitalizacion_asignada = Hospitalization.query.filter(
            Hospitalization.created_by == maleta.assigned_to,
            Hospitalization.status == 'active'
        ).first()
    
    # Obtener empleados para asignación
    empleados = Employee.query.filter_by(is_active=True).all()
    
    return render_template('maletas/detalle.html', 
                         maleta=maleta,
                         items_maleta=items_maleta,
                         atencion_asignada=atencion_asignada,
                         hospitalizacion_asignada=hospitalizacion_asignada,
                         empleados=empleados)

@maletas_bp.route('/<int:id>/asignar', methods=['POST'])
@login_required
def asignar(id):
    """Asignar maleta a empleado"""
    maleta = EmergencyBag.query.get_or_404(id)
    
    try:
        assigned_to = request.form.get('assigned_to')
        
        if assigned_to:
            maleta.assigned_to = int(assigned_to)
            maleta.status = 'EN_USO'
        else:
            maleta.assigned_to = None
            maleta.status = 'ACTIVA'
        
        db.session.commit()
        flash('Asignación actualizada exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al asignar maleta: {str(e)}', 'error')
    
    return redirect(url_for('maletas.detalle', id=id))

@maletas_bp.route('/<int:id>/liberar', methods=['POST'])
@login_required
def liberar(id):
    """Liberar maleta para nueva asignación"""
    maleta = EmergencyBag.query.get_or_404(id)
    
    try:
        # Cambiar estado a disponible
        maleta.status = 'ACTIVA'
        maleta.assigned_to = None
        
        db.session.commit()
        flash('Maleta liberada exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al liberar maleta: {str(e)}', 'error')
    
    return redirect(url_for('maletas.detalle', id=id))

@maletas_bp.route('/api/disponibles')
@login_required
def api_disponibles():
    """API para obtener maletas disponibles"""
    maletas = EmergencyBag.query.filter(
        EmergencyBag.is_active == True,
        EmergencyBag.status == 'ACTIVA'
    ).all()
    
    return jsonify([maleta.to_dict() for maleta in maletas])