"""
Utilidades para filtros de atención médica
Funciones helper para filtrar atenciones según el rol del usuario
"""

from flask_login import current_user
from extensions import db
from models.medical_attention import MedicalAttention, MedicalAttentionAdditionalStaff
from models.employee import Employee
from sqlalchemy import or_

def get_filtered_medical_attentions_query():
    """
    Retorna una query filtrada de atenciones médicas según el rol del usuario
    
    Returns:
        Query: Query de SQLAlchemy filtrada según el rol
    """
    # Construir query base
    query = MedicalAttention.query
    
    # FILTRO POR ROL DEL USUARIO
    # Administradores y recepcionistas ven todas las atenciones
    if not (current_user.has_role('admin') or current_user.has_role('recepcionista')):
        # Doctores y enfermeros solo ven atenciones donde están asignados
        # has_role() ya considera el modo activo (administrativo u operativo)
        if current_user.has_role('doctor') or current_user.has_role('enfermero'):
            # IMPORTANTE: Buscar el empleado correspondiente al usuario actual
            # para obtener el ID correcto de la tabla employees
            employee = Employee.query.filter_by(username=current_user.username).first()
            
            if employee:
                # Buscar atenciones donde el empleado está involucrado de cualquier manera:
                # 1. Como creador (created_by)
                # 2. Como doctor principal (doctor_id)
                # 3. Como enfermera principal (nurse_id)
                # 4. Como personal adicional (MedicalAttentionAdditionalStaff)
                
                # Crear subquery para personal adicional
                additional_staff_subquery = db.session.query(MedicalAttentionAdditionalStaff.medical_attention_id).filter(
                    MedicalAttentionAdditionalStaff.staff_member_id == employee.id
                ).subquery()
                
                # Aplicar filtro combinado
                query = query.filter(
                    or_(
                        MedicalAttention.created_by == employee.id,
                        MedicalAttention.doctor_id == employee.id,
                        MedicalAttention.nurse_id == employee.id,
                        MedicalAttention.id.in_(additional_staff_subquery)
                    )
                )
            else:
                # Si no se encuentra el empleado, no mostrar atenciones
                query = query.filter(MedicalAttention.id == None)
    
    return query

def get_user_attentions_count():
    """
    Retorna el conteo de atenciones médicas para el usuario actual
    
    Returns:
        int: Número de atenciones que puede ver el usuario
    """
    query = get_filtered_medical_attentions_query()
    return query.count()

def get_user_recent_attentions(limit=5):
    """
    Retorna las atenciones más recientes para el usuario actual
    
    Args:
        limit (int): Número máximo de atenciones a retornar
        
    Returns:
        list: Lista de atenciones médicas
    """
    query = get_filtered_medical_attentions_query()
    return query.order_by(MedicalAttention.created_at.desc()).limit(limit).all()

def get_user_attentions_with_roles():
    """
    Retorna las atenciones del usuario actual con información sobre su rol en cada una
    
    Returns:
        list: Lista de tuplas (attention, role_type) donde role_type puede ser:
              'admin', 'creator', 'doctor_principal', 'nurse_principal', 'additional_staff'
    """
    if current_user.has_role('admin') or current_user.has_role('recepcionista'):
        # Administradores y recepcionistas ven todas las atenciones
        attentions = MedicalAttention.query.all()
        return [(att, 'admin') for att in attentions]
    
    # has_role() ya considera el modo activo (administrativo u operativo)
    if not (current_user.has_role('doctor') or current_user.has_role('enfermero')):
        return []
    
    employee = Employee.query.filter_by(username=current_user.username).first()
    if not employee:
        return []
    
    result = []
    
    # Obtener atenciones como creador
    creator_attentions = MedicalAttention.query.filter(
        MedicalAttention.created_by == employee.id
    ).all()
    for att in creator_attentions:
        result.append((att, 'creator'))
    
    # Obtener atenciones como doctor principal
    doctor_attentions = MedicalAttention.query.filter(
        MedicalAttention.doctor_id == employee.id
    ).all()
    for att in doctor_attentions:
        result.append((att, 'doctor_principal'))
    
    # Obtener atenciones como enfermera principal
    nurse_attentions = MedicalAttention.query.filter(
        MedicalAttention.nurse_id == employee.id
    ).all()
    for att in nurse_attentions:
        result.append((att, 'nurse_principal'))
    
    # Obtener atenciones como personal adicional
    additional_staff_attentions = MedicalAttention.query.join(
        MedicalAttentionAdditionalStaff,
        MedicalAttention.id == MedicalAttentionAdditionalStaff.medical_attention_id
    ).filter(
        MedicalAttentionAdditionalStaff.staff_member_id == employee.id
    ).all()
    for att in additional_staff_attentions:
        result.append((att, 'additional_staff'))
    
    # Eliminar duplicados basado en el ID de la atención
    seen_ids = set()
    unique_result = []
    for att, role in result:
        if att.id not in seen_ids:
            seen_ids.add(att.id)
            unique_result.append((att, role))
    
    return unique_result