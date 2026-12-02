"""
Rutas de Solicitudes de Personal para GUESTMEDICAL
Gestiona solicitudes de personal médico adicional
"""

from flask import Blueprint, request, jsonify, flash
from flask_login import login_required, current_user
from datetime import datetime
import pytz
from extensions import db
from models.staff_request import StaffRequest
from models.medical_attention import MedicalAttention
from models.employee import Employee

staff_requests_bp = Blueprint('staff_requests', __name__, url_prefix='/staff-requests')

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

@staff_requests_bp.route('/create', methods=['POST'])
@login_required
def create_request():
    """Crear nueva solicitud de personal adicional"""
    try:
        data = request.get_json()
        
        # Validar datos requeridos
        if not data.get('medical_attention_id'):
            return jsonify({'success': False, 'message': 'ID de atención médica requerido'}), 400
        
        if not data.get('staff_type'):
            return jsonify({'success': False, 'message': 'Tipo de personal requerido'}), 400
        
        if not data.get('notes'):
            return jsonify({'success': False, 'message': 'Notas requeridas'}), 400
        
        # Verificar que la atención médica existe
        attention = MedicalAttention.query.get(data['medical_attention_id'])
        if not attention:
            return jsonify({'success': False, 'message': 'Atención médica no encontrada'}), 404
        
        # Buscar empleado del usuario actual
        employee = Employee.query.filter_by(username=current_user.username).first()
        if not employee:
            return jsonify({'success': False, 'message': 'No se encontró información de empleado'}), 400
        
        # Crear solicitud
        staff_request = StaffRequest(
            medical_attention_id=data['medical_attention_id'],
            requested_by_id=employee.id,
            staff_type=data['staff_type'],
            specialty=data.get('specialty', ''),
            notes=data['notes']
        )
        
        db.session.add(staff_request)
        db.session.commit()
        
        return jsonify({
            'success': True, 
            'message': 'Solicitud de personal creada exitosamente',
            'request_id': staff_request.id
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al crear solicitud: {str(e)}'}), 500

@staff_requests_bp.route('/attention/<int:attention_id>')
@login_required
def get_requests_by_attention(attention_id):
    """Obtener solicitudes de personal para una atención específica"""
    try:
        # Verificar que el usuario tiene acceso a esta atención
        from models.medical_attention import MedicalAttention
        attention = MedicalAttention.query.get(attention_id)
        if not attention:
            return jsonify({'success': False, 'message': 'Atención médica no encontrada'}), 404
        
        # Obtener solicitudes
        requests = StaffRequest.query.filter_by(medical_attention_id=attention_id).order_by(StaffRequest.created_at.desc()).all()
        
        return jsonify({
            'success': True,
            'requests': [req.to_dict() for req in requests]
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': f'Error al obtener solicitudes: {str(e)}'}), 500

@staff_requests_bp.route('/pending')
@login_required
def get_pending_requests():
    """Obtener todas las solicitudes pendientes para administradores"""
    try:
        # Verificar que el usuario es administrador
        if not current_user.has_role('admin'):
            return jsonify({'success': False, 'message': 'No autorizado'}), 403
        
        # Obtener solicitudes pendientes
        requests = StaffRequest.query.filter_by(status='pending').order_by(StaffRequest.created_at.desc()).all()
        
        return jsonify({
            'success': True,
            'requests': [req.to_dict() for req in requests]
        })
        
    except Exception as e:
        return jsonify({'success': False, 'message': f'Error al obtener solicitudes: {str(e)}'}), 500

@staff_requests_bp.route('/available-staff')
@login_required
def get_available_staff():
    """Obtener personal disponible para asignación"""
    try:
        # Verificar que el usuario es administrador, general, DIR. MEDICO o DIR. ENFERMERÍA
        user_role = current_user.get_role_name().lower()
        if user_role not in ['admin', 'general', 'dir. medico', 'dir. enfermería']:
            return jsonify({'success': False, 'message': 'No autorizado'}), 403

        # Buscar TODOS los empleados activos con sus roles (sin filtros)
        from models.role import Role
        employees = Employee.query.join(Role, Employee.role_id == Role.id).filter(Employee.is_active == True).order_by(Employee.first_name, Employee.last_name).all()

        return jsonify({
            'success': True,
            'staff': [{
                'id': emp.id,
                'first_name': emp.first_name,
                'last_name': emp.last_name,
                'role_name': emp.get_role_name()
            } for emp in employees]
        })

    except Exception as e:
        return jsonify({'success': False, 'message': f'Error al obtener personal: {str(e)}'}), 500

@staff_requests_bp.route('/<int:request_id>/assign', methods=['POST'])
@login_required
def assign_staff(request_id):
    """Asignar personal a una solicitud"""
    try:
        # Verificar que el usuario es administrador, general, DIR. MEDICO o DIR. ENFERMERÍA
        user_role = current_user.get_role_name().lower()
        if user_role not in ['admin', 'general', 'dir. medico', 'dir. enfermería']:
            return jsonify({'success': False, 'message': 'No autorizado'}), 403
        
        data = request.form
        assigned_staff_id = data.get('assigned_staff_id')
        
        if not assigned_staff_id:
            return jsonify({'success': False, 'message': 'Personal asignado requerido'}), 400
        
        # Convertir a integer
        try:
            assigned_staff_id = int(assigned_staff_id)
        except (ValueError, TypeError):
            return jsonify({'success': False, 'message': 'ID de personal inválido'}), 400
        
        # Buscar solicitud
        staff_request = StaffRequest.query.get(request_id)
        if not staff_request:
            return jsonify({'success': False, 'message': 'Solicitud no encontrada'}), 404
        
        # Verificar que la solicitud está pendiente
        if staff_request.status != 'pending':
            return jsonify({'success': False, 'message': 'La solicitud ya fue procesada'}), 400
        
        # Buscar empleado asignado
        assigned_employee = Employee.query.get(assigned_staff_id)
        if not assigned_employee:
            return jsonify({'success': False, 'message': 'Personal no encontrado'}), 404
        
        # Actualizar solicitud
        staff_request.status = 'asignada'
        staff_request.assigned_staff_id = assigned_staff_id
        staff_request.assigned_at = get_current_local_time()
        staff_request.assigned_by_id = current_user.id
        staff_request.updated_at = get_current_local_time()
        
        # Agregar personal adicional a la atención médica
        from models.medical_attention import MedicalAttentionAdditionalStaff
        
        additional_staff = MedicalAttentionAdditionalStaff(
            medical_attention_id=staff_request.medical_attention_id,
            staff_member_id=assigned_staff_id,
            role=staff_request.staff_type
        )
        
        db.session.add(additional_staff)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Personal asignado exitosamente',
            'assigned_staff': {
                'id': assigned_employee.id,
                'name': f"{assigned_employee.first_name} {assigned_employee.last_name}",
                'role': assigned_employee.get_role_name()
            }
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al asignar personal: {str(e)}'}), 500

@staff_requests_bp.route('/<int:request_id>/status', methods=['PUT'])
@login_required
def update_request_status(request_id):
    """Actualizar estado de solicitud (solo administradores)"""
    try:
        # Verificar que el usuario es administrador
        if current_user.get_role_name().lower() != 'admin':
            return jsonify({'success': False, 'message': 'No autorizado'}), 403
        
        data = request.get_json()
        new_status = data.get('status')
        
        if not new_status:
            return jsonify({'success': False, 'message': 'Estado requerido'}), 400
        
        # Buscar solicitud
        staff_request = StaffRequest.query.get(request_id)
        if not staff_request:
            return jsonify({'success': False, 'message': 'Solicitud no encontrada'}), 404
        
        # Actualizar estado
        staff_request.status = new_status
        staff_request.updated_at = get_current_local_time()
        
        # Si se asigna personal, guardar información adicional
        if new_status == 'asignada' and data.get('assigned_staff_id'):
            staff_request.assigned_staff_id = data['assigned_staff_id']
            staff_request.assigned_at = get_current_local_time()
            staff_request.assigned_by_id = current_user.id
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Estado actualizado exitosamente'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al actualizar estado: {str(e)}'}), 500
