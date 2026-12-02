"""
Modelo de Prescripciones para GUESTMEDICAL
Gestiona prescripciones médicas del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Prescription(TextNormalizationMixin, db.Model):
    """
    Modelo de Prescripción Médica
    """
    
    __tablename__ = 'prescriptions'
    
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('patients.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=True)
    prescription_date = db.Column(db.DateTime, default=datetime.utcnow)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), default='active', nullable=False)  # active, completed, cancelled
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    patient = db.relationship('Patient', backref='prescriptions')
    doctor = db.relationship('Employee', backref='prescriptions')
    medical_attention = db.relationship('MedicalAttention', backref='prescriptions')
    prescription_items = db.relationship('PrescriptionItem', backref='prescription', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor de la prescripción"""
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
            'patient_id': self.patient_id,
            'doctor_id': self.doctor_id,
            'medical_attention_id': self.medical_attention_id,
            'prescription_date': self.prescription_date.isoformat() if self.prescription_date else None,
            'notes': self.notes,
            'status': self.status,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<Prescription {self.id}: {self.patient.full_name if self.patient else "Sin paciente"}>'

class PrescriptionItem(db.Model):
    """
    Modelo de Item de Prescripción
    """
    
    __tablename__ = 'prescription_items'
    
    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey('prescriptions.id'), nullable=False)
    formula_id = db.Column(db.Integer, db.ForeignKey('formulas.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    dosage = db.Column(db.String(100))
    frequency = db.Column(db.String(100))
    duration = db.Column(db.String(100))
    instructions = db.Column(db.Text)
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relaciones
    formula = db.relationship('Formula', backref='prescription_items')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'prescription_id': self.prescription_id,
            'formula_id': self.formula_id,
            'quantity': self.quantity,
            'dosage': self.dosage,
            'frequency': self.frequency,
            'duration': self.duration,
            'instructions': self.instructions,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<PrescriptionItem {self.id}: {self.formula.name if self.formula else "Sin fórmula"}>'

# Configurar normalización de texto
setup_text_normalization(Prescription)