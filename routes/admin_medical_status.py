"""
Rutas de Administración del Estado Médico para GUESTMEDICAL
Permite al administrador liberar usuarios ocupados
"""

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user
from extensions import db, require_permission
from models.user import User
from models.medical_attention import MedicalAttention

admin_medical_status_bp = Blueprint('admin_medical_status', __name__, url_prefix='/admin/medical-status')

@admin_medical_status_bp.route('/')
@login_required
@require_permission('admin')
def index():
    """Vista principal del estado médico del personal"""
    # Obtener todos los usuarios que son personal médico
    medical_staff = User.query.filter(
        User.role.in_(['doctor', 'enfermero', 'medico', 'nurse', 'nurse_practitioner'])
    ).all()
    
    # Obtener atenciones activas para mostrar información adicional
    active_attentions = MedicalAttention.query.filter(
        MedicalAttention.status.in_(['en_proceso', 'asignada'])
    ).all()
    
    return render_template('admin/medical_status/index.html', 
                         medical_staff=medical_staff,
                         active_attentions=active_attentions)

@admin_medical_status_bp.route('/api/medical-staff-status', methods=['GET'])
@login_required
@require_permission('admin')
def get_medical_staff_status():
    """API para obtener el estado de todo el personal médico"""
    try:
        medical_staff = User.query.filter(
            User.role.in_(['doctor', 'enfermero', 'medico', 'nurse', 'nurse_practitioner'])
        ).all()
        
        staff_data = []
        for staff in medical_staff:
            active_attention = None
            if staff.active_attention_id:
                active_attention = MedicalAttention.query.get(staff.active_attention_id)
            
            staff_data.append({
                'id': staff.id,
                'username': staff.username,
                'full_name': f"{staff.first_name} {staff.last_name}".strip(),
                'role': staff.role,
                'medical_status': staff.medical_status,
                'active_attention_id': staff.active_attention_id,
                'is_available': staff.is_available(),
                'active_attention': {
                    'id': active_attention.id if active_attention else None,
                    'patient_name': f"{active_attention.patient.first_name} {active_attention.patient.last_name}".strip() if active_attention and active_attention.patient else None,
                    'is_emergency': active_attention.is_emergency if active_attention else None,
                    'status': active_attention.status if active_attention else None
                } if active_attention else None
            })
        
        return jsonify({
            'success': True,
            'medical_staff': staff_data
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error obteniendo estado del personal médico: {str(e)}'
        }), 500

@admin_medical_status_bp.route('/api/liberate-user', methods=['POST'])
@login_required
@require_permission('admin')
def liberate_user():
    """API para liberar un usuario ocupado (solo administrador)"""
    try:
        data = request.get_json()
        user_id = data.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'message': 'ID de usuario requerido'}), 400
        
        # Obtener el usuario
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'message': 'Usuario no encontrado'}), 404
        
        # Verificar que sea personal médico
        if not user.is_medical_staff():
            return jsonify({'success': False, 'message': 'El usuario no es personal médico'}), 400
        
        # Verificar que esté ocupado
        if user.medical_status != 'ocupado':
            return jsonify({'success': False, 'message': 'El usuario no está ocupado'}), 400
        
        # Liberar al usuario
        user.set_available()
        
        return jsonify({
            'success': True,
            'message': f'Usuario {user.full_name} liberado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error liberando usuario: {str(e)}'
        }), 500

@admin_medical_status_bp.route('/api/force-finish-attention', methods=['POST'])
@login_required
@require_permission('admin')
def force_finish_attention():
    """API para forzar el cierre de una atención (solo administrador)"""
    try:
        data = request.get_json()
        attention_id = data.get('attention_id')
        
        if not attention_id:
            return jsonify({'success': False, 'message': 'ID de atención requerido'}), 400
        
        # Obtener la atención
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return jsonify({'success': False, 'message': 'Atención no encontrada'}), 404
        
        # Cambiar estado de la atención
        attention.status = 'completada'
        attention.end_datetime = db.func.now()
        
        # Liberar al personal médico asignado
        if attention.assigned_doctor_id:
            doctor = User.query.get(attention.assigned_doctor_id)
            if doctor and doctor.is_medical_staff():
                doctor.set_available()
        
        if attention.assigned_nurse_id:
            nurse = User.query.get(attention.assigned_nurse_id)
            if nurse and nurse.is_medical_staff():
                nurse.set_available()
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'Atención {attention_id} cerrada y personal liberado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': f'Error cerrando atención: {str(e)}'
        }), 500

