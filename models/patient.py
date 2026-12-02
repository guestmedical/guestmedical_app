"""
Modelo de Paciente para GUESTMEDICAL
Gestiona información de pacientes del sistema
"""

from datetime import datetime, date
import random
from sqlalchemy.ext.hybrid import hybrid_property
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Patient(TextNormalizationMixin, db.Model):
    """
    Modelo de Paciente del sistema médico
    """
    
    __tablename__ = 'patients'
    
    # Identificación
    id = db.Column(db.Integer, primary_key=True)
    patient_code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    
    # Información personal
    first_name = db.Column(db.String(50), nullable=False)
    last_name = db.Column(db.String(50), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.Text)
    city = db.Column(db.String(50))
    state = db.Column(db.String(50))
    blood_type = db.Column(db.String(5))  # A+, B-, O+, etc.
    allergies = db.Column(db.Text)
    chronic_conditions = db.Column(db.Text)
    current_medications = db.Column(db.Text)
    gender = db.Column(db.String(10), nullable=False)  # M, F, Other
    marital_status = db.Column(db.String(20))
    occupation = db.Column(db.String(100))
    insurance_provider = db.Column(db.String(100))
    insurance_number = db.Column(db.String(50))
    status = db.Column(db.String(20))
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    identification = db.Column(db.String(20))
    is_foreigner = db.Column(db.Boolean, nullable=True, default=None) 
    emergency_contact_name = db.Column(db.String(50))
    emergency_contact_lastname = db.Column(db.String(50))
    emergency_contact_phone = db.Column(db.String(20))
    emergency_contact_relationship = db.Column(db.String(30))
    other_relationship = db.Column(db.String(50))
    billing_name = db.Column(db.String(50))
    billing_lastname = db.Column(db.String(50))
    billing_identification = db.Column(db.String(20))
    billing_phone = db.Column(db.String(20))
    billing_email = db.Column(db.String(120))
    billing_address = db.Column(db.Text)
    
    # Estado
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    medical_attentions = db.relationship('MedicalAttention', lazy='dynamic')
    
    def __init__(self, **kwargs):
        """Constructor del paciente"""
        # Generar código único si no se proporciona
        if 'patient_code' not in kwargs:
            kwargs['patient_code'] = self.generate_patient_code()
        
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    @staticmethod
    def generate_patient_code():
        """Generar código único para el paciente"""
        while True:
            code = f"PAT{random.randint(100000, 999999)}"
            if not Patient.query.filter_by(patient_code=code).first():
                return code
    
    @hybrid_property
    def full_name(self):
        """Nombre completo del paciente"""
        return f"{self.first_name} {self.last_name}".strip()
    
    def get_full_name(self):
        """Obtener nombre completo del paciente"""
        return f"{self.first_name} {self.last_name}".strip()
    
    @hybrid_property
    def age(self):
        """Calcular edad del paciente"""
        if self.date_of_birth:
            today = date.today()
            return today.year - self.date_of_birth.year - ((today.month, today.day) < (self.date_of_birth.month, self.date_of_birth.day))
        return None
    
    def get_gender_display(self):
        """Obtener descripción del género"""
        gender_map = {
            'M': 'Masculino',
            'F': 'Femenino',
            'Other': 'Otro'
        }
        return gender_map.get(self.gender, self.gender)
    
    def get_id_type_display(self):
        """Obtener descripción del tipo de identificación"""
        id_type_map = {
            'cedula': 'Cédula',
            'passport': 'Pasaporte',
            'ruc': 'RUC'
        }
        return id_type_map.get(self.identification, self.identification)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'patient_code': self.patient_code,
            'first_name': self.first_name,
            'last_name': self.last_name,
            'full_name': self.full_name,
            'date_of_birth': self.date_of_birth.isoformat() if self.date_of_birth else None,
            'age': self.age,
            'gender': self.gender,
            'gender_display': self.get_gender_display(),
            'identification': self.identification,
            'phone': self.phone,
            'email': self.email,
            'address': self.address,
            'city': self.city,
            'state': self.state,
            'blood_type': self.blood_type,
            'allergies': self.allergies,
            'chronic_conditions': self.chronic_conditions,
            'current_medications': self.current_medications,
            'marital_status': self.marital_status,
            'occupation': self.occupation,
            'insurance_provider': self.insurance_provider,
            'insurance_number': self.insurance_number,
            'status': self.status,
            'emergency_contact_name': self.emergency_contact_name,
            'emergency_contact_lastname': self.emergency_contact_lastname,
            'emergency_contact_phone': self.emergency_contact_phone,
            'emergency_contact_relationship': self.emergency_contact_relationship,
            'other_relationship': self.other_relationship,
            'billing_name': self.billing_name,
            'billing_lastname': self.billing_lastname,
            'billing_identification': self.billing_identification,
            'billing_phone': self.billing_phone,
            'billing_email': self.billing_email,
            'billing_address': self.billing_address,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<Patient {self.patient_code}: {self.full_name}>'

# Configurar normalización de texto
setup_text_normalization(Patient)