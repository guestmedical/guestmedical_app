"""
Modelo de Solicitudes de Personal para GUESTMEDICAL
Gestiona solicitudes de personal del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class StaffRequest(TextNormalizationMixin, db.Model):
    """
    Modelo de Solicitud de Personal
    """
    
    __tablename__ = 'staff_requests'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    staff_type = db.Column(db.String(50), nullable=False)  # enfermero, doctor, etc.
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), default='pending', nullable=False)  # pending, assigned, completed, cancelled
    assigned_staff_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    assigned_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='staff_requests')
    requested_by = db.relationship('Employee', foreign_keys=[requested_by_id], backref='staff_requests_requested')
    assigned_staff = db.relationship('Employee', foreign_keys=[assigned_staff_id], backref='staff_requests_assigned')
    assigned_by = db.relationship('Employee', foreign_keys=[assigned_by_id], backref='staff_requests_assigned_by')
    
    def __init__(self, **kwargs):
        """Constructor de la solicitud de personal"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'requested_by_id': self.requested_by_id,
            'requested_by': f"{self.requested_by.first_name} {self.requested_by.last_name}" if self.requested_by else 'Usuario no encontrado',
            'staff_type': self.staff_type,
            'notes': self.notes,
            'status': self.status,
            'assigned_staff_id': self.assigned_staff_id,
            'assigned_by_id': self.assigned_by_id,
            'assigned_at': self.assigned_at.isoformat() if self.assigned_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<StaffRequest {self.id}: {self.staff_type}>'

# Configurar normalización de texto
setup_text_normalization(StaffRequest)