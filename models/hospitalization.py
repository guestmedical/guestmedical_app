"""
Modelo de Hospitalizaciones para GUESTMEDICAL
Gestiona hospitalizaciones del sistema con turnos de enfermería y suministros
"""

from datetime import datetime
from extensions import db
import pytz

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Hospitalization(TextNormalizationMixin, db.Model):
    """
    Modelo de Hospitalización
    """
    
    __tablename__ = 'hospitalizations'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_code = db.Column(db.String(20), unique=True, nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey('patients.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=True)
    admission_date = db.Column(db.Date, nullable=False)
    discharge_date = db.Column(db.Date)
    address = db.Column(db.Text, nullable=False)  # Dirección completa para hospitalización domiciliaria
    status = db.Column(db.String(20), default='active')  # active, discharged, transferred
    observations = db.Column(db.Text)
    
    # Asignación de caja para control de inventario
    assigned_location_id = db.Column(db.Integer, db.ForeignKey('locations.id'))
    
    # Asignación de maleta médica para control de medicinas
    medical_kit_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'), nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    patient = db.relationship('Patient', backref='hospitalizations')
    medical_attention = db.relationship('MedicalAttention', backref='hospitalizations')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_hospitalizations')
    assigned_location = db.relationship('Location')
    medical_kit = db.relationship('EmergencyBag', foreign_keys=[medical_kit_id], backref='hospitalizations')
    assigned_staff = db.relationship('HospitalizationStaff', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    nursing_shifts = db.relationship('NursingShift', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    medication_supplies = db.relationship('MedicationSupply', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    
    # Nuevas relaciones para servicios
    hospitalization_services = db.relationship('HospitalizationService', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    hospitalization_inventory = db.relationship('HospitalizationInventory', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    hospitalization_laboratories = db.relationship('HospitalizationLaboratory', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    hospitalization_transports = db.relationship('HospitalizationTransport', backref='hospitalization', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor de la hospitalización"""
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
            'hospitalization_code': self.hospitalization_code,
            'patient_id': self.patient_id,
            'medical_attention_id': self.medical_attention_id,
            'admission_date': self.admission_date.isoformat() if self.admission_date else None,
            'discharge_date': self.discharge_date.isoformat() if self.discharge_date else None,
            'address': self.address,
            'status': self.status,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<Hospitalization {self.id}: {self.patient.full_name if self.patient else "Sin paciente"}>'

class HospitalizationStaff(db.Model):
    """
    Personal médico asignado a una hospitalización con control de turnos
    """
    
    __tablename__ = 'hospitalization_staff'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # doctor, nurse, supervisor
    assigned_at = db.Column(db.DateTime, default=get_current_local_time)
    assigned_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    
    # Campos de control de turnos
    shift_start = db.Column(db.DateTime, nullable=True)  # Hora de inicio del turno actual
    shift_end = db.Column(db.DateTime, nullable=True)    # Hora de fin del turno actual
    shift_status = db.Column(db.String(20), default='inactive')  # inactive, active, completed
    shift_observations = db.Column(db.Text, nullable=True)  # Observaciones del turno
    last_shift_update = db.Column(db.DateTime, nullable=True)  # Última actualización del turno
    is_anulado = db.Column(db.Boolean, default=False, nullable=False)  # Anulado (no eliminado)
    
    # Relaciones
    employee = db.relationship('Employee', foreign_keys=[employee_id], backref='hospitalization_assignments')
    assigner = db.relationship('Employee', foreign_keys=[assigned_by], backref='staff_assignments')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'employee_id': self.employee_id,
            'role': self.role,
            'assigned_at': self.assigned_at.isoformat() if self.assigned_at else None,
            'assigned_by': self.assigned_by,
            'is_active': self.is_active,
            'employee_name': f"{self.employee.first_name} {self.employee.last_name}" if self.employee else None,
            # Campos de turno
            'shift_start': self.shift_start.isoformat() if self.shift_start else None,
            'shift_end': self.shift_end.isoformat() if self.shift_end else None,
            'shift_status': self.shift_status,
            'shift_observations': self.shift_observations,
            'last_shift_update': self.last_shift_update.isoformat() if self.last_shift_update else None,
            'is_anulado': self.is_anulado
        }

class NursingShift(db.Model):
    """
    Turnos de enfermería en hospitalizaciones
    """
    
    __tablename__ = 'nursing_shifts'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    shift_start = db.Column(db.DateTime, nullable=False)
    shift_end = db.Column(db.DateTime)
    status = db.Column(db.String(20), default='active')  # active, completed, cancelled
    observations = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    nurse = db.relationship('Employee', backref='nursing_shifts')
    # NOTA: medication_supplies ahora se relaciona con HospitalizationStaff, no con NursingShift
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'nurse_id': self.nurse_id,
            'shift_start': self.shift_start.isoformat() if self.shift_start else None,
            'shift_end': self.shift_end.isoformat() if self.shift_end else None,
            'status': self.status,
            'observations': self.observations,
            'nurse_name': f"{self.nurse.first_name} {self.nurse.last_name}" if self.nurse else None
        }

class MedicationSupply(db.Model):
    """
    Suministros de medicamentos en hospitalizaciones
    """
    
    __tablename__ = 'medication_supplies'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    hospitalization_staff_id = db.Column(db.Integer, db.ForeignKey('hospitalization_staff.id'), nullable=True)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    formula_id = db.Column(db.Integer, db.ForeignKey('formulas.id'), nullable=True)
    quantity = db.Column(db.Float, nullable=False)
    lot_number = db.Column(db.String(50), nullable=False)
    administered_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    administered_at = db.Column(db.DateTime, default=get_current_local_time)
    status = db.Column(db.String(20), default='pending')  # pending, validated, dispensed
    observations = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    validated_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    validated_at = db.Column(db.DateTime)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem', backref='medication_supplies')
    formula = db.relationship('Formula', backref='medication_supplies')
    nurse = db.relationship('Employee', foreign_keys=[administered_by], backref='administered_medications')
    validator = db.relationship('Employee', foreign_keys=[validated_by], backref='validated_medications')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_medication_supplies')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'nursing_shift_id': self.nursing_shift_id,
            'inventory_item_id': self.inventory_item_id,
            'formula_id': self.formula_id,
            'quantity': self.quantity,
            'lot_number': self.lot_number,
            'administered_by': self.administered_by,
            'administered_at': self.administered_at.isoformat() if self.administered_at else None,
            'status': self.status,
            'observations': self.observations,
            'created_by': self.created_by,
            'validated_by': self.validated_by,
            'validated_at': self.validated_at.isoformat() if self.validated_at else None,
            'item_name': self.inventory_item.name if self.inventory_item else None,
            'nurse_name': f"{self.nurse.first_name} {self.nurse.last_name}" if self.nurse else None
        }

class InventoryValidation(db.Model):
    """
    Validaciones de inventario para hospitalizaciones
    """
    
    __tablename__ = 'inventory_validations'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    validation_type = db.Column(db.String(20), nullable=False)  # partial, final
    validated_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    validated_at = db.Column(db.DateTime, default=get_current_local_time)
    status = db.Column(db.String(20), default='pending')  # pending, approved, rejected
    observations = db.Column(db.Text)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='inventory_validations')
    validator = db.relationship('Employee', backref='inventory_validations')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'validation_type': self.validation_type,
            'validated_by': self.validated_by,
            'validated_at': self.validated_at.isoformat() if self.validated_at else None,
            'status': self.status,
            'observations': self.observations,
            'validator_name': f"{self.validator.first_name} {self.validator.last_name}" if self.validator else None
        }

# Modelos adicionales para funcionalidades de hospitalización

class DoctorShift(db.Model):
    """Turnos de doctores en hospitalizaciones"""
    
    __tablename__ = 'doctor_shifts'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    shift_start = db.Column(db.DateTime, nullable=False)
    shift_end = db.Column(db.DateTime)
    status = db.Column(db.String(20), nullable=False, default='active')
    observations = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    doctor = db.relationship('Employee', backref='doctor_shifts')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'doctor_id': self.doctor_id,
            'shift_start': self.shift_start.isoformat() if self.shift_start else None,
            'shift_end': self.shift_end.isoformat() if self.shift_end else None,
            'status': self.status,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class LaboratoryRecord(db.Model):
    """Registros de exámenes de laboratorio"""
    
    __tablename__ = 'laboratory_records'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    lab_type = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, nullable=False)
    observations = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default='pending')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    nurse = db.relationship('Employee', backref='laboratory_records')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'nurse_id': self.nurse_id,
            'lab_type': self.lab_type,
            'description': self.description,
            'observations': self.observations,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class FormulaRecord(db.Model):
    """Registros de fórmulas médicas utilizadas"""
    
    __tablename__ = 'formula_records'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    formula_id = db.Column(db.Integer, db.ForeignKey('formulas.id'), nullable=False)
    quantity = db.Column(db.Float, nullable=False)
    observations = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default='pending')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    nurse = db.relationship('Employee', backref='formula_records')
    formula = db.relationship('Formula', backref='formula_records')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'nurse_id': self.nurse_id,
            'formula_id': self.formula_id,
            'quantity': self.quantity,
            'observations': self.observations,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class VitalSigns(db.Model):
    """Registros de signos vitales"""
    
    __tablename__ = 'vital_signs'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    blood_pressure = db.Column(db.String(20))
    heart_rate = db.Column(db.Integer)
    temperature = db.Column(db.Float)
    respiratory_rate = db.Column(db.Integer)
    observations = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    nurse = db.relationship('Employee', backref='vital_signs')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'nurse_id': self.nurse_id,
            'blood_pressure': self.blood_pressure,
            'heart_rate': self.heart_rate,
            'temperature': self.temperature,
            'respiratory_rate': self.respiratory_rate,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class HospitalizationPrescription(db.Model):
    """Recetas médicas de hospitalización"""
    
    __tablename__ = 'hospitalization_prescriptions'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    medication_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    quantity = db.Column(db.Float, nullable=False)
    frequency = db.Column(db.String(100), nullable=False)
    instructions = db.Column(db.Text, nullable=False)
    duration = db.Column(db.String(100))
    status = db.Column(db.String(20), nullable=False, default='active')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    doctor = db.relationship('Employee', backref='hospitalization_prescriptions')
    medication = db.relationship('InventoryItem', backref='hospitalization_prescriptions')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'doctor_id': self.doctor_id,
            'medication_id': self.medication_id,
            'quantity': self.quantity,
            'frequency': self.frequency,
            'instructions': self.instructions,
            'duration': self.duration,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class LaboratoryOrder(db.Model):
    """Órdenes de laboratorio"""
    
    __tablename__ = 'laboratory_orders'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    lab_type = db.Column(db.String(50), nullable=False)
    tests = db.Column(db.Text, nullable=False)
    urgency = db.Column(db.String(20), nullable=False, default='rutina')
    observations = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default='pending')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    doctor = db.relationship('Employee', backref='laboratory_orders')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'doctor_id': self.doctor_id,
            'lab_type': self.lab_type,
            'tests': self.tests,
            'urgency': self.urgency,
            'observations': self.observations,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class HospitalizationDiagnosis(db.Model):
    """Diagnósticos de hospitalización"""
    
    __tablename__ = 'hospitalization_diagnoses'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    code = db.Column(db.String(20))
    description = db.Column(db.Text, nullable=False)
    secondary = db.Column(db.Text)
    observations = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default='active')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    doctor = db.relationship('Employee', backref='hospitalization_diagnoses')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'doctor_id': self.doctor_id,
            'code': self.code,
            'description': self.description,
            'secondary': self.secondary,
            'observations': self.observations,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class TreatmentPlan(db.Model):
    """Planes de tratamiento"""
    
    __tablename__ = 'treatment_plans'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    objectives = db.Column(db.Text, nullable=False)
    measures = db.Column(db.Text)
    follow_up = db.Column(db.Text)
    prognosis = db.Column(db.String(20))
    status = db.Column(db.String(20), nullable=False, default='active')
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    doctor = db.relationship('Employee', backref='treatment_plans')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'doctor_id': self.doctor_id,
            'objectives': self.objectives,
            'measures': self.measures,
            'follow_up': self.follow_up,
            'prognosis': self.prognosis,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

class ShiftHistory(db.Model):
    """
    Historial de turnos del personal médico en hospitalizaciones
    Permite múltiples registros por empleado en la misma hospitalización
    """
    
    __tablename__ = 'shift_history'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # doctor, nurse, supervisor
    
    # Campos de turno
    shift_start = db.Column(db.DateTime, nullable=False)  # Hora de inicio del turno
    shift_end = db.Column(db.DateTime, nullable=True)     # Hora de fin del turno
    shift_status = db.Column(db.String(20), default='active')  # active, completed, cancelled
    shift_observations = db.Column(db.Text, nullable=True)  # Observaciones del turno
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='shift_history')
    employee = db.relationship('Employee', backref='shift_history')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'employee_id': self.employee_id,
            'role': self.role,
            'shift_start': self.shift_start.isoformat() if self.shift_start else None,
            'shift_end': self.shift_end.isoformat() if self.shift_end else None,
            'shift_status': self.shift_status,
            'shift_observations': self.shift_observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'employee_name': f"{self.employee.first_name} {self.employee.last_name}" if self.employee else None
        }
    
    def __repr__(self):
        return f'<ShiftHistory {self.id}: {self.employee.first_name if self.employee else "N/A"} - {self.shift_start}>'

class HospitalizationService(db.Model):
    """
    Modelo de Servicio en Hospitalización (similar a MedicalAttentionService)
    """
    
    __tablename__ = 'hospitalization_services'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    service_id = db.Column(db.Integer, db.ForeignKey('services.id'), nullable=False)
    hospitalization_staff_id = db.Column(db.Integer, db.ForeignKey('hospitalization_staff.id'), nullable=True)  # Turno que generó este servicio (máx. uno por turno)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2))
    total_price = db.Column(db.Numeric(10, 2))
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Campos de bitácora
    hora_inicio = db.Column(db.DateTime, nullable=True)
    hora_fin = db.Column(db.DateTime, nullable=True)
    session_user_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    diagnosis = db.Column(db.Text, nullable=True)
    status = db.Column(db.Enum('C', 'E', 'F', 'A', name='hosp_service_status'), default='C', nullable=False)
    observations = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    service = db.relationship('Service')
    hospitalization_staff = db.relationship('HospitalizationStaff', foreign_keys=[hospitalization_staff_id])
    session_user = db.relationship('Employee', foreign_keys=[session_user_id])
    creator = db.relationship('Employee', foreign_keys=[created_by])
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'service_id': self.service_id,
            'service_name': self.service.name_es if self.service else None,
            'quantity': self.quantity,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'hora_inicio': self.hora_inicio.isoformat() if self.hora_inicio else None,
            'hora_fin': self.hora_fin.isoformat() if self.hora_fin else None,
            'session_user_id': self.session_user_id,
            'session_user_name': f"{self.session_user.first_name} {self.session_user.last_name}" if self.session_user else None,
            'diagnosis': self.diagnosis,
            'status': self.status,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }

class HospitalizationInventory(db.Model):
    """
    Modelo de Inventario en Hospitalización (medicamentos y equipo médico).
    Tabla: hospitalization_inventory.
    Columnas usadas para "por egresar" en show_item: hospitalization_id, inventory_item_id,
    quantity, batch_number, item_type, is_approved (0 = pendiente de aprobar).
    """
    
    __tablename__ = 'hospitalization_inventory'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2))
    total_price = db.Column(db.Numeric(10, 2))
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    item_type = db.Column(db.String(20), default='medication')  # medication, equipment
    
    # Campos específicos para lotes de medicamentos
    batch_number = db.Column(db.String(50))  # Número de lote
    emergency_bag_item_id = db.Column(db.Integer, db.ForeignKey('emergency_bag_items.id'), nullable=True)  # Referencia al item específico de la maleta
    
    notes = db.Column(db.Text)
    
    # Campos de aprobación
    is_approved = db.Column(db.Boolean, default=False, nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_hospitalization_inventory')
    approver = db.relationship('Employee', foreign_keys=[approved_by], backref='approved_hospitalization_inventory')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'inventory_item_id': self.inventory_item_id,
            'inventory_item_name': self.inventory_item.name if self.inventory_item else None,
            'quantity': self.quantity,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'item_type': self.item_type,
            'batch_number': self.batch_number,
            'emergency_bag_item_id': self.emergency_bag_item_id,
            'notes': self.notes,
            'is_approved': self.is_approved,
            'approved_by': self.approved_by,
            'approved_at': self.approved_at.isoformat() if self.approved_at else None,
            'approver_name': f"{self.approver.first_name} {self.approver.last_name}" if self.approver else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }

class HospitalizationLaboratory(db.Model):
    """
    Modelo de Laboratorio en Hospitalización
    """
    
    __tablename__ = 'hospitalization_laboratories'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    laboratory_exam_id = db.Column(db.Integer, db.ForeignKey('laboratory_exams.id'), nullable=False)
    price_type = db.Column(db.String(20), default='base_price')
    unit_price = db.Column(db.Numeric(10, 2))
    quantity = db.Column(db.Integer, default=1, nullable=False)
    total_price = db.Column(db.Numeric(10, 2))
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Observaciones al ingresar el examen
    observations = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    laboratory_exam = db.relationship('LaboratoryExam')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_hospitalization_laboratories')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'laboratory_exam_id': self.laboratory_exam_id,
            'laboratory_exam_name': self.laboratory_exam.name_es if self.laboratory_exam else None,
            'price_type': self.price_type,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'quantity': self.quantity,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'observations': getattr(self, 'observations', None) or '',
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }

class HospitalizationTransport(db.Model):
    """
    Modelo de Transporte en Hospitalización (parametrizable)
    """
    
    __tablename__ = 'hospitalization_transports'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    transport_origin = db.Column(db.Text, nullable=False)  # Origen del transporte
    transport_destination = db.Column(db.Text, nullable=False)  # Destino del transporte
    transport_reason = db.Column(db.Text, nullable=False)  # Motivo del transporte
    unit_price = db.Column(db.Numeric(10, 2))  # Precio establecido por admin
    total_price = db.Column(db.Numeric(10, 2))
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    distance_km = db.Column(db.Float, nullable=True)  # Distancia estimada
    estimated_duration = db.Column(db.Integer, nullable=True)  # Duración estimada en minutos
    
    # Campos de estado
    status = db.Column(db.String(20), default='pending')  # pending, approved, completed, cancelled
    approved_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)  # Admin que aprueba
    approved_at = db.Column(db.DateTime, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    approver = db.relationship('Employee', foreign_keys=[approved_by], backref='approved_transports')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_transports')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'transport_origin': self.transport_origin,
            'transport_destination': self.transport_destination,
            'transport_reason': self.transport_reason,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'distance_km': self.distance_km,
            'estimated_duration': self.estimated_duration,
            'status': self.status,
            'approved_by': self.approved_by,
            'approved_at': self.approved_at.isoformat() if self.approved_at else None,
            'approver_name': f"{self.approver.first_name} {self.approver.last_name}" if self.approver else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }

class HospitalizationMedicalEquipment(db.Model):
    """
    Modelo de Equipos Médicos del Inventario en Hospitalización
    Equipos que están en el inventario y se utilizan en hospitalizaciones con control de tiempo
    """
    
    __tablename__ = 'hospitalization_medical_equipment'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    
    # Campos de control de tiempo de uso
    status = db.Column(db.String(20), default='pending')  # pending, in_use, completed, cancelled
    usage_start = db.Column(db.DateTime, nullable=True)  # Inicio del uso
    usage_end = db.Column(db.DateTime, nullable=True)  # Fin del uso
    actual_usage_hours = db.Column(db.Float, default=0.0)  # Horas reales de uso
    
    # Campos de costo (opcional, para equipos que se cobran por tiempo)
    hourly_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo por hora
    total_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo total calculado
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Observaciones del uso
    observations = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='medical_equipment')
    inventory_item = db.relationship('InventoryItem', backref='hospitalization_usage')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_medical_equipment')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'inventory_item_id': self.inventory_item_id,
            'item_code': self.inventory_item.item_code if self.inventory_item else None,
            'item_name': self.inventory_item.name if self.inventory_item else None,
            'item_description': self.inventory_item.description if self.inventory_item else None,
            'status': self.status,
            'usage_start': self.usage_start.isoformat() if self.usage_start else None,
            'usage_end': self.usage_end.isoformat() if self.usage_end else None,
            'actual_usage_hours': self.actual_usage_hours,
            'hourly_cost': float(self.hourly_cost) if self.hourly_cost else 0.0,
            'total_cost': float(self.total_cost) if self.total_cost else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def calculate_total_cost(self):
        """Calcular el costo total basado en las horas de uso y costo por hora"""
        if self.actual_usage_hours and self.hourly_cost:
            self.total_cost = self.actual_usage_hours * self.hourly_cost
        else:
            self.total_cost = 0.0
        return self.total_cost

    def __repr__(self):
        return f'<HospitalizationMedicalEquipment {self.id}: {self.inventory_item.name if self.inventory_item else "Sin equipo"}>'


class HospitalizationExternalEquipment(db.Model):
    """
    Modelo de Equipos Externos en Hospitalización
    Equipos que no están en el inventario pero se utilizan en hospitalizaciones
    """
    
    __tablename__ = 'hospitalization_external_equipment'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    equipment_name = db.Column(db.String(200), nullable=False)  # Nombre del equipo
    description = db.Column(db.Text)  # Descripción del equipo
    usage_hours = db.Column(db.Float, default=0.0)  # Horas de uso estimadas
    hourly_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo por hora (establecido por admin)
    total_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo total calculado
    
    # Campos de estado del uso
    status = db.Column(db.String(20), default='pending')  # pending, in_use, completed, cancelled
    usage_start = db.Column(db.DateTime, nullable=True)  # Inicio del uso
    usage_end = db.Column(db.DateTime, nullable=True)  # Fin del uso
    actual_usage_hours = db.Column(db.Float, default=0.0)  # Horas reales de uso
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='external_equipment')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_external_equipment')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'equipment_name': self.equipment_name,
            'description': self.description,
            'usage_hours': self.usage_hours,
            'hourly_cost': float(self.hourly_cost) if self.hourly_cost else 0.0,
            'total_cost': float(self.total_cost) if self.total_cost else 0.0,
            'status': self.status,
            'usage_start': self.usage_start.isoformat() if self.usage_start else None,
            'usage_end': self.usage_end.isoformat() if self.usage_end else None,
            'actual_usage_hours': self.actual_usage_hours,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def calculate_total_cost(self):
        """Calcular el costo total basado en las horas de uso y costo por hora"""
        if self.actual_usage_hours and self.hourly_cost:
            self.total_cost = self.actual_usage_hours * self.hourly_cost
        elif self.usage_hours and self.hourly_cost:
            self.total_cost = self.usage_hours * self.hourly_cost
        else:
            self.total_cost = 0.0
        return self.total_cost

    def __repr__(self):
        return f'<HospitalizationExternalEquipment {self.id}: {self.equipment_name}>'


class HospitalizationExternalMedication(db.Model):
    """
    Modelo para medicamentos fuera del inventario en hospitalizaciones
    """
    
    __tablename__ = 'hospitalization_external_medications'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    medication_name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    dosage = db.Column(db.String(100))  # Dosificación (ej: 500mg, 10ml)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2), default=0.0)
    total_price = db.Column(db.Numeric(10, 2), default=0.0)
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Campos de estado
    status = db.Column(db.String(20), default='pending')  # pending, administered, cancelled
    administration_date = db.Column(db.DateTime, nullable=True)
    administration_notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='external_medications')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_external_medications')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'medication_name': self.medication_name,
            'description': self.description,
            'dosage': self.dosage,
            'quantity': self.quantity,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'status': self.status,
            'administration_date': self.administration_date.isoformat() if self.administration_date else None,
            'administration_notes': self.administration_notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def calculate_total_price(self):
        """Calcular el precio total basado en la cantidad y precio unitario"""
        if self.quantity and self.unit_price:
            self.total_price = self.quantity * self.unit_price
        else:
            self.total_price = 0.0
        return self.total_price
    
    def __repr__(self):
        return f'<HospitalizationExternalMedication {self.id}: {self.medication_name}>'


class HospitalizationWaste(db.Model):
    """
    Modelo de Gestión de Desechos en Hospitalización
    Registra el peso de diferentes tipos de desechos generados durante la hospitalización
    """
    
    __tablename__ = 'hospitalization_waste'
    
    id = db.Column(db.Integer, primary_key=True)
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'), nullable=False)
    
    # Tipos de desechos con sus pesos en kg
    infectious_weight = db.Column(db.Float, default=0.0)  # INFECCIOSOS
    sharps_weight = db.Column(db.Float, default=0.0)     # CORTOPUNZANTES  
    glass_weight = db.Column(db.Float, default=0.0)      # FRASCOS DE VIDRIO
    
    # Costo por gestión de desechos (opcional)
    management_cost = db.Column(db.Numeric(10, 2), default=0.0)
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Observaciones sobre el pesaje
    observations = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    hospitalization = db.relationship('Hospitalization', backref='waste_records')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_waste_records')
    
    def to_dict(self):
        return {
            'id': self.id,
            'hospitalization_id': self.hospitalization_id,
            'infectious_weight': float(self.infectious_weight) if self.infectious_weight else 0.0,
            'sharps_weight': float(self.sharps_weight) if self.sharps_weight else 0.0,
            'glass_weight': float(self.glass_weight) if self.glass_weight else 0.0,
            'total_weight': float(self.infectious_weight or 0) + float(self.sharps_weight or 0) + float(self.glass_weight or 0),
            'management_cost': float(self.management_cost) if self.management_cost else 0.0,
            'discount_percentage': float(getattr(self, 'discount_percentage', None) or 0),
            'discount_amount': float(getattr(self, 'discount_amount', None) or 0),
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else 'N/A'
        }
    
    def __repr__(self):
        return f'<HospitalizationWaste {self.hospitalization_id}>'


# Configurar normalización de texto
setup_text_normalization(Hospitalization)