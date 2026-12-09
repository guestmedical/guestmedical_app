"""
Modelo de Atención Médica para GUESTMEDICAL
Gestiona atenciones médicas, servicios, fórmulas, inventario y laboratorios
"""

from datetime import datetime
from flask import session
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization
import pytz

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

class MedicalAttention(TextNormalizationMixin, db.Model):
    """
    Modelo de Atención Médica
    """
    
    __tablename__ = 'medical_attentions'
    
    id = db.Column(db.Integer, primary_key=True)
    attention_code = db.Column(db.String(20), nullable=False)
    # Alejandro Duque - 08/12/2026
    invoice_number = db.Column(db.String(50), nullable=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('patients.id'), nullable=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    attention_type = db.Column(db.String(50), nullable=True)
    location_category = db.Column(db.String(50), nullable=True)
    location_name = db.Column(db.String(100), nullable=True)
    location_address = db.Column(db.Text, nullable=True)
    
    # Información de la atención
    start_datetime = db.Column(db.DateTime, nullable=False)
    end_datetime = db.Column(db.DateTime, nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=True)
    # Estados: iniciada, en_proceso, verificado, por_facturar, facturada, anulado, cancelada
    status = db.Column(db.String(20), default='iniciada', nullable=False)
    
    # Control de turnos activos (doctor y enfermera con turno activo)
    active_doctor_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    active_nurse_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    
    # Información adicional
    # notes = db.Column(db.Text)  # Comentado: no existe en DB
    # total_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Comentado: no existe en DB
    
    # Campos de emergencia
    is_emergency = db.Column(db.Boolean, default=False, nullable=False)
    emergency_service = db.Column(db.String(100), nullable=True)
    emergency_service_name = db.Column(db.String(100), nullable=True)
    
    # Asignación de maleta/caja para control de inventario
    assigned_location_id = db.Column(db.Integer, db.ForeignKey('locations.id'))
    emergency_bag_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'), nullable=True)
    
    # Campos de auditoría
    # Usar get_current_local_time para mantener consistencia con la zona horaria del servidor
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    patient = db.relationship('Patient')
    doctor = db.relationship('Employee', foreign_keys=[doctor_id], backref='medical_attentions_as_doctor')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='medical_attentions_created')
    assigned_location = db.relationship('Location')
    emergency_bag = db.relationship('EmergencyBag')
    active_doctor = db.relationship('Employee', foreign_keys=[active_doctor_id], backref='active_medical_attentions_as_doctor')
    active_nurse = db.relationship('Employee', foreign_keys=[active_nurse_id], backref='active_medical_attentions_as_nurse')
    # hotel = db.relationship('Hotel')  # Comentado: no existe hotel_id en DB
    attention_services = db.relationship('MedicalAttentionService', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    attention_formulas = db.relationship('MedicalAttentionFormula', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    attention_inventory = db.relationship('MedicalAttentionInventory', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    attention_laboratories = db.relationship('MedicalAttentionLaboratory', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    attention_equipment = db.relationship('MedicalAttentionEquipment', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    attention_external_equipment = db.relationship('MedicalAttentionExternalEquipment', backref='medical_attention', lazy='dynamic', cascade='all, delete-orphan')
    
    @classmethod
    def get_next_attention_code(cls):
        """Generar el siguiente código de atención"""
        from extensions import db
        import time
        
        # Buscar el código con el número más alto
        last_attention = cls.query.filter(
            cls.attention_code.isnot(None),
            cls.attention_code.like('ATT%')
        ).order_by(cls.id.desc()).first()
        
        if last_attention and last_attention.attention_code:
            try:
                # Extraer número del código (ej: "ATT001" -> 1)
                last_number = int(last_attention.attention_code.replace('ATT', ''))
                next_number = last_number + 1
            except (ValueError, AttributeError):
                next_number = 1
        else:
            next_number = 1
        
        # Verificar que el código no exista (por si hay concurrencia)
        while True:
            new_code = f"ATT{next_number:03d}"
            existing = cls.query.filter_by(attention_code=new_code).first()
            if not existing:
                return new_code
            next_number += 1
            
            # Prevenir bucle infinito
            if next_number > 999999:
                # Si llegamos a un número muy alto, usar timestamp
                timestamp = int(time.time() * 1000) % 1000000
                return f"ATT{timestamp:06d}"
    
    def __init__(self, **kwargs):
        """Constructor de la atención médica"""
        # Generar código de atención si no se proporciona
        if 'attention_code' not in kwargs or kwargs['attention_code'] is None:
            kwargs['attention_code'] = self.get_next_attention_code()
        
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def calculate_total_cost(self):
        """Calcular costo total de la atención"""
        total = 0.0
        
        # Sumar servicios
        for service_relation in self.attention_services:
            if service_relation.total_price:
                total += float(service_relation.total_price)
        
        # Sumar fórmulas
        for formula_relation in self.attention_formulas:
            if formula_relation.total_price:
                total += float(formula_relation.total_price)
        
        # Sumar inventario
        for inventory_relation in self.attention_inventory:
            if inventory_relation.total_price:
                total += float(inventory_relation.total_price)
        
        # Sumar laboratorios
        for lab_relation in self.attention_laboratories:
            if lab_relation.total_price:
                total += float(lab_relation.total_price)
        
        return total
    
    def calculate_real_total_cost(self):
        """
        Calcular costo real total usando exactamente la misma lógica que el template show.html
        Este método replica el cálculo que hace calculateTotalsWithDiscounts() en JavaScript
        """
        total = 0.0
        
        # 1. SUMAR SERVICIOS (igual que el template: svc_row_total = svc_subtotal - svc_discount_amt)
        for service_relation in self.attention_services:
            if service_relation.unit_price is not None:
                # Verificar si es servicio con horas variables
                is_variable_hours = False
                if service_relation.service:
                    calculation_type = (service_relation.service.calculation_type or '').upper()
                    multiplier_type = (service_relation.service.multiplier_type or '').upper()
                    is_variable_hours = calculation_type == 'MULTIPLIER' and multiplier_type == 'VARIABLE_HOURS'
                
                # Calcular subtotal (igual que el template)
                if is_variable_hours:
                    # Para hora variable, el unit_price ya es el precio total calculado
                    svc_subtotal = float(service_relation.unit_price)
                else:
                    # Para servicios normales, multiplicar por quantity
                    svc_subtotal = float(service_relation.unit_price) * float(service_relation.quantity or 1)
                
                # Aplicar descuento (igual que el template)
                discount_pct = float(service_relation.discount_percentage or 0)
                svc_discount_amt = svc_subtotal * (discount_pct / 100.0)
                svc_row_total = svc_subtotal - svc_discount_amt
                
                total += svc_row_total
        
        # 2. SUMAR FÓRMULAS (usa total_price directamente como en el template)
        for formula_relation in self.attention_formulas:
            if formula_relation.total_price:
                total += float(formula_relation.total_price)
        
        # 3. SUMAR INVENTARIO (usa total_price directamente, excluyendo items de kits)
        for inventory_relation in self.attention_inventory:
            # Solo incluir si NO viene de un kit (igual que el template)
            if (not inventory_relation.notes or 'Kit:' not in inventory_relation.notes):
                if inventory_relation.total_price:
                    total += float(inventory_relation.total_price)
        
        # 4. SUMAR LABORATORIOS (usa total_price directamente)
        for lab_relation in self.attention_laboratories:
            if lab_relation.total_price:
                total += float(lab_relation.total_price)
        
        # 5. SUMAR MEDICAMENTOS FUERA DE INVENTARIO (solo si tienen precio asignado)
        # Incluye tanto los de kits como los normales
        if hasattr(self, 'out_of_inventory_items'):
            for out_item in self.out_of_inventory_items:
                if out_item.is_priced and out_item.total_price:
                    total += float(out_item.total_price)
        
        # 6. SUMAR EQUIPOS MÉDICOS DEL INVENTARIO (usa total_cost directamente)
        for equipment in self.attention_equipment:
            if equipment.total_cost:
                total += float(equipment.total_cost)
        
        # 7. SUMAR EQUIPOS MÉDICOS EXTERNOS (usa total_cost directamente)
        for external_equipment in self.attention_external_equipment:
            if external_equipment.total_cost:
                total += float(external_equipment.total_cost)
        
        return total
    
    def calculate_cost_by_category(self):
        """Calcular costo base por categoría (sin multiplicadores)"""
        return self.calculate_total_cost()
    
    def get_total_cost(self):
        """Obtener costo total (alias para calculate_total_cost)"""
        return self.calculate_total_cost()
    
    def calculate_duration(self):
        """Calcular la duración de la atención en minutos"""
        if self.start_datetime and self.end_datetime:
            # Manejar diferencias entre datetime offset-aware y offset-naive
            start_dt = self.start_datetime
            end_dt = self.end_datetime
            
            # Si uno tiene timezone y el otro no, convertir ambos a naive
            if start_dt.tzinfo is not None and end_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=None)
            elif start_dt.tzinfo is None and end_dt.tzinfo is not None:
                end_dt = end_dt.replace(tzinfo=None)
            
            # Calcular la diferencia en minutos
            duration = end_dt - start_dt
            self.duration_minutes = int(duration.total_seconds() / 60)
        else:
            self.duration_minutes = None
    
    def get_status_display(self):
        """Obtener descripción del estado"""
        status_map = {
            'iniciada': 'Iniciada',
            'en_proceso': 'En Proceso',
            'completada': 'Completada',
            'verificado': 'Verificada',
            'por_facturar': 'Por Facturar',
            'facturada': 'Facturada',
            'anulado': 'Anulada',
            'cancelada': 'Cancelada'
        }
        return status_map.get(self.status, self.status)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'patient_id': self.patient_id,
            # 'hotel_id': self.hotel_id,  # Comentado: no existe en DB
            'start_datetime': self.start_datetime.isoformat() if self.start_datetime else None,
            'end_datetime': self.end_datetime.isoformat() if self.end_datetime else None,
            'status': self.status,
            'status_display': self.get_status_display(),
            # 'notes': self.notes,  # Comentado: no existe en DB
            # 'total_cost': float(self.total_cost) if self.total_cost else 0.0,  # Comentado: no existe en DB
            'real_total_cost': self.calculate_real_total_cost(),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<MedicalAttention {self.id}: {self.patient.full_name if self.patient else "Sin paciente"}>'

class MedicalAttentionService(db.Model):
    """
    Modelo de Servicio en Atención Médica
    """
    
    __tablename__ = 'medical_attention_services'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    service_id = db.Column(db.Integer, db.ForeignKey('services.id'), nullable=False)
    quantity = db.Column(db.Numeric(10, 2), default=1, nullable=False)  # Cambiado a Numeric para soportar decimales (km, horas)
    unit_price = db.Column(db.Numeric(10, 2))
    total_price = db.Column(db.Numeric(10, 2))
    # notes = db.Column(db.Text)  # Comentado: no existe en DB
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento

    # Información histórica del prestador
    provider_role_id = db.Column(
        db.Integer,
        db.ForeignKey('roles.id'),
        nullable=True
    )

    provider_level = db.Column(db.Integer, nullable=True)

    provider_service_price_id = db.Column(
        db.Integer,
        db.ForeignKey('provider_service_prices.id'),
        nullable=True
    )

    # Tarifas históricas del prestador
    provider_price = db.Column(db.Numeric(10, 2), nullable=True)

    provider_first_hour_price = db.Column(
        db.Numeric(10, 2), nullable=True
    )

    provider_additional_hour_price = db.Column(
        db.Numeric(10, 2), nullable=True
    )

    provider_initial_hours = db.Column(db.Integer, nullable=True)

    # Relaciones
    provider_role = db.relationship(
        'Role',
        foreign_keys=[provider_role_id]
    )

    provider_service_price = db.relationship(
        'ProviderServicePrice',
        foreign_keys=[provider_service_price_id]
    )

    # Campos de bitácora
    hora_inicio = db.Column(db.DateTime, nullable=True)
    hora_fin = db.Column(db.DateTime, nullable=True)
    session_user_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    diagnosis = db.Column(db.Text, nullable=True)
    status = db.Column(db.Enum('C', 'E', 'F', 'A', name='service_status'), default='C', nullable=False)
    observations = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    service = db.relationship('Service')
    session_user = db.relationship('Employee', foreign_keys=[session_user_id])
    
    def get_status_display(self):
        """Obtener descripción del estado"""
        status_map = {
            'C': 'Creado',
            'E': 'Ejecutando',
            'F': 'Finalizado',
            'A': 'Aprobado'
        }
        return status_map.get(self.status, self.status)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'service_id': self.service_id,
            'service_name': self.service.name_es if self.service else None,
            'quantity': float(self.quantity) if self.quantity else 1.0,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            # 'notes': self.notes,  # Comentado: no existe en DB
            'hora_inicio': self.hora_inicio.isoformat() if self.hora_inicio else None,
            'hora_fin': self.hora_fin.isoformat() if self.hora_fin else None,
            'session_user_id': self.session_user_id,
            'session_user_name': f"{self.session_user.first_name} {self.session_user.last_name}" if self.session_user else None,
            'diagnosis': self.diagnosis,
            'status': self.status,
            'status_display': self.get_status_display(),
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<MedicalAttentionService {self.id}: {self.service.name_es if self.service else "Sin servicio"}>'

class MedicalAttentionFormula(db.Model):
    """
    Modelo de Fórmula en Atención Médica
    """
    
    __tablename__ = 'medical_attention_formulas'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    formula_id = db.Column(db.Integer, db.ForeignKey('formulas.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2))
    total_price = db.Column(db.Numeric(10, 2))
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    formula = db.relationship('Formula')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'formula_id': self.formula_id,
            'formula_name': self.formula.name if self.formula else None,
            'quantity': self.quantity,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<MedicalAttentionFormula {self.id}: {self.formula.name if self.formula else "Sin fórmula"}>'

class MedicalAttentionInventory(db.Model):
    """
    Modelo de Inventario en Atención Médica
    """
    
    __tablename__ = 'medical_attention_inventory'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    # batch_number = db.Column(db.String(50))  # Comentado: no existe en DB
    unit_price = db.Column(db.Numeric(10, 2))
    total_price = db.Column(db.Numeric(10, 2))
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)
    notes = db.Column(db.Text)
    
    # Descargo (aprobación): evita depender de búsqueda en inventory_movements
    is_discharged = db.Column(db.Boolean, default=False, nullable=False)
    discharged_at = db.Column(db.DateTime, nullable=True)
    discharged_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem')
    discharged_by_user = db.relationship('Employee', foreign_keys=[discharged_by])
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'inventory_item_id': self.inventory_item_id,
            'inventory_item_name': self.inventory_item.name if self.inventory_item else None,
            'quantity': self.quantity,
            # 'batch_number': self.batch_number,  # Comentado: no existe en DB
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            'notes': self.notes,
            'is_discharged': self.is_discharged,
            'discharged_at': self.discharged_at.isoformat() if self.discharged_at else None,
            'discharged_by': self.discharged_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<MedicalAttentionInventory {self.id}: {self.inventory_item.name if self.inventory_item else "Sin item"}>'

class MedicalAttentionLaboratory(db.Model):
    """
    Modelo de Laboratorio en Atención Médica
    """
    
    __tablename__ = 'medical_laboratories'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    laboratory_exam_id = db.Column(db.Integer, db.ForeignKey('laboratory_exams.id'), nullable=False)
    price_type = db.Column(db.String(20), default='base_price')
    unit_price = db.Column(db.Numeric(10, 2))
    quantity = db.Column(db.Integer, default=1, nullable=False)
    total_price = db.Column(db.Numeric(10, 2))
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)
    # notes = db.Column(db.Text)  # Comentado: no existe en DB
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    laboratory_exam = db.relationship('LaboratoryExam')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'laboratory_exam_id': self.laboratory_exam_id,
            'laboratory_exam_name': self.laboratory_exam.name_es if self.laboratory_exam else None,
            'price_type': self.price_type,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'quantity': self.quantity,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            # 'notes': self.notes,  # Comentado: no existe en DB
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<MedicalAttentionLaboratory {self.id}: {self.laboratory_exam.name_es if self.laboratory_exam else "Sin examen"}>'

class LaboratoryQuote(db.Model):
    """
    Modelo de Cotización de Laboratorio
    """
    
    __tablename__ = 'laboratory_quotes'
    
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('patients.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    quote_code = db.Column(db.String(20))
    total_amount = db.Column(db.Numeric(10, 2))
    currency = db.Column(db.String(3), default='USD')
    status = db.Column(db.String(20), default='pendiente')
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    patient = db.relationship('Patient')
    medical_attention = db.relationship('MedicalAttention')
    quote_items = db.relationship('LaboratoryQuoteItem', backref='laboratory_quote', lazy='select')
    
    def generate_quote_code(self):
        """Generar código único para la cotización: COT + 6 dígitos"""
        import random
        
        # Generar código único
        while True:
            # Generar 6 dígitos aleatorios
            suffix = f"{random.randint(100000, 999999)}"
            code = f"COT{suffix}"
            
            # Verificar que no exista
            if not LaboratoryQuote.query.filter_by(quote_code=code).first():
                break
        
        return code
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'patient_id': self.patient_id,
            'medical_attention_id': self.medical_attention_id,
            'quote_code': self.quote_code,
            'total_amount': float(self.total_amount) if self.total_amount else 0.0,
            'currency': self.currency,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'patient_name': self.patient.get_full_name() if self.patient else None,
            'items_count': self.quote_items.count()
        }
    
    def __repr__(self):
        return f'<LaboratoryQuote {self.id}: {self.quote_code}>'

class LaboratoryQuoteItem(db.Model):
    """
    Modelo de Item de Cotización de Laboratorio
    """
    
    __tablename__ = 'laboratory_quote_items'
    
    id = db.Column(db.Integer, primary_key=True)
    laboratory_quote_id = db.Column(db.Integer, db.ForeignKey('laboratory_quotes.id'), nullable=False)
    exam_name = db.Column(db.String(100))
    exam_description = db.Column(db.Text)
    unit_price = db.Column(db.Numeric(10, 2))
    quantity = db.Column(db.Integer, default=1)
    total_price = db.Column(db.Numeric(10, 2))
    item_type = db.Column(db.String(20))  # 'exam' o 'package'
    laboratory_exam_id = db.Column(db.Integer, db.ForeignKey('laboratory_exams.id'))
    laboratory_package_id = db.Column(db.Integer, db.ForeignKey('laboratory_packages.id'))
    item_name = db.Column(db.String(200))
    item_description = db.Column(db.Text)
    
    # Relaciones
    laboratory_exam = db.relationship('LaboratoryExam')
    laboratory_package = db.relationship('LaboratoryPackage')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'laboratory_quote_id': self.laboratory_quote_id,
            'exam_name': self.exam_name,
            'exam_description': self.exam_description,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'quantity': self.quantity,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'item_type': self.item_type,
            'laboratory_exam_id': self.laboratory_exam_id,
            'laboratory_package_id': self.laboratory_package_id,
            'item_name': self.item_name,
            'item_description': self.item_description,
            'laboratory_exam_name': self.laboratory_exam.name_es if self.laboratory_exam else None,
            'laboratory_package_name': self.laboratory_package.name_es if self.laboratory_package else None
        }
    
    def __repr__(self):
        return f'<LaboratoryQuoteItem {self.id}: {self.item_name or self.exam_name}>'

class MedicalAttentionAdditionalStaff(db.Model):
    """
    Modelo de Personal Adicional en Atención Médica
    """
    
    __tablename__ = 'medical_attention_additional_staff'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    staff_member_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    role = db.Column(db.String(100), nullable=False, default='Colaborador Adicional')
    start_time = db.Column(db.DateTime, nullable=True)
    end_time = db.Column(db.DateTime, nullable=True)
    session_status = db.Column(db.String(20), default='activo', nullable=False)
    notes = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='additional_staff')
    staff_member = db.relationship('Employee', foreign_keys=[staff_member_id], backref='additional_staff_sessions')
    
    def __init__(self, **kwargs):
        """Constructor del personal adicional"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'staff_member_id': self.staff_member_id,
            'role': self.role,
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'end_time': self.end_time.isoformat() if self.end_time else None,
            'session_status': self.session_status,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'staff_member_name': self.staff_member.get_full_name() if self.staff_member else None
        }
    
    def __repr__(self):
        return f'<MedicalAttentionAdditionalStaff {self.id}: {self.role}>'

class MedicalAttentionDiagnosis(db.Model):
    """
    Modelo de Diagnósticos en Atención Médica (Múltiples diagnósticos por atención)
    """
    
    __tablename__ = 'medical_attention_diagnoses'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    medical_attention_service_id = db.Column(db.Integer, db.ForeignKey('medical_attention_services.id'), nullable=True)
    
    # Información del diagnóstico
    diagnosis_code = db.Column(db.String(50), nullable=True)  # Código ICD-10 o similar
    diagnosis_description = db.Column(db.Text, nullable=False)  # Descripción del diagnóstico
    diagnosis_type = db.Column(db.String(50), default='principal', nullable=False)  # principal, secundario, diferencial
    severity = db.Column(db.String(20), nullable=True)  # leve, moderado, severo
    status = db.Column(db.String(20), default='activo', nullable=False)  # activo, resuelto, crónico
    
    # Campos adicionales
    notes = db.Column(db.Text, nullable=True)
    treatment_plan = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='diagnoses')
    medical_attention_service = db.relationship('MedicalAttentionService', backref='diagnoses')
    creator = db.relationship('Employee', backref='diagnoses_created')
    
    def get_type_display(self):
        """Obtener descripción del tipo de diagnóstico"""
        type_map = {
            'principal': 'Principal',
            'secundario': 'Secundario',
            'diferencial': 'Diferencial',
            'comorbilidad': 'Comorbilidad'
        }
        return type_map.get(self.diagnosis_type, self.diagnosis_type.title())
    
    def get_severity_display(self):
        """Obtener descripción de la severidad"""
        severity_map = {
            'leve': 'Leve',
            'moderado': 'Moderado',
            'severo': 'Severo',
            'critico': 'Crítico'
        }
        return severity_map.get(self.severity, self.severity.title() if self.severity else None)
    
    def get_status_display(self):
        """Obtener descripción del estado"""
        status_map = {
            'activo': 'Activo',
            'resuelto': 'Resuelto',
            'cronico': 'Crónico',
            'mejorando': 'Mejorando'
        }
        return status_map.get(self.status, self.status.title())
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'medical_attention_service_id': self.medical_attention_service_id,
            'diagnosis_code': self.diagnosis_code,
            'diagnosis_description': self.diagnosis_description,
            'diagnosis_type': self.diagnosis_type,
            'diagnosis_type_display': self.get_type_display(),
            'severity': self.severity,
            'severity_display': self.get_severity_display(),
            'status': self.status,
            'status_display': self.get_status_display(),
            'notes': self.notes,
            'treatment_plan': self.treatment_plan,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'creator_name': self.creator.get_full_name() if self.creator else f'Usuario {self.created_by}'
        }
    
    def __repr__(self):
        return f'<MedicalAttentionDiagnosis {self.id}: {self.diagnosis_description[:50]}...>'

class MedicalAttentionOutOfInventory(TextNormalizationMixin, db.Model):
    """
    Modelo para medicamentos fuera de inventario (comprados específicamente para el paciente)
    """
    
    __tablename__ = 'medical_attention_out_of_inventory'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    medication_name = db.Column(db.String(200), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    unit_measure = db.Column(db.String(50), default='unidades')
    notes = db.Column(db.Text)
    
    # Campos de facturación
    unit_price = db.Column(db.Numeric(10, 2), default=0.0)
    total_price = db.Column(db.Numeric(10, 2), default=0.0)
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)
    is_priced = db.Column(db.Boolean, default=False, nullable=False)  # Si el administrador ya asignó precio
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    priced_by = db.Column(db.Integer, db.ForeignKey('employees.id'))  # Quien asignó el precio
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='out_of_inventory_items')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_out_of_inventory')
    pricer = db.relationship('Employee', foreign_keys=[priced_by], backref='priced_out_of_inventory')
    
    def __init__(self, **kwargs):
        """Constructor del medicamento fuera de inventario"""
        from decimal import Decimal
        
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Calcular precio total
        if self.unit_price and self.quantity:
            unit_price_decimal = Decimal(str(self.unit_price))
            quantity_decimal = Decimal(str(self.quantity))
            self.total_price = unit_price_decimal * quantity_decimal
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def update_pricing(self, unit_price, priced_by_user_id):
        """Actualizar el precio del medicamento"""
        from decimal import Decimal
        
        self.unit_price = unit_price
        unit_price_decimal = Decimal(str(unit_price))
        quantity_decimal = Decimal(str(self.quantity))
        self.total_price = unit_price_decimal * quantity_decimal
        self.is_priced = True
        self.priced_by = priced_by_user_id
        self.updated_at = datetime.utcnow()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'medication_name': self.medication_name,
            'quantity': self.quantity,
            'unit_measure': self.unit_measure,
            'notes': self.notes,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'total_price': float(self.total_price) if self.total_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            'is_priced': self.is_priced,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'priced_by': self.priced_by,
            'creator_name': self.creator.get_full_name() if self.creator else f'Usuario {self.created_by}',
            'pricer_name': self.pricer.get_full_name() if self.pricer else None
        }
    
    def __repr__(self):
        return f'<MedicalAttentionOutOfInventory {self.id}: {self.medication_name}>'

class MedicalAttentionEquipment(db.Model):
    """
    Modelo de Equipos Médicos del Inventario en Atención Médica
    Equipos que están en el inventario y se utilizan en atenciones médicas con control de tiempo
    """
    
    __tablename__ = 'medical_attention_equipment'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    emergency_bag_item_id = db.Column(db.Integer, db.ForeignKey('emergency_bag_items.id'), nullable=True)  # Item específico en la maleta (con número de serie)
    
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
    inventory_item = db.relationship('InventoryItem', backref='medical_attention_equipment_usage')
    emergency_bag_item = db.relationship('EmergencyBagItem', backref='medical_attention_equipment_usage')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_medical_attention_equipment')
    
    def calculate_usage_hours(self):
        """Calcular horas de uso basado en inicio y fin"""
        if self.usage_start and self.usage_end:
            delta = self.usage_end - self.usage_start
            hours = delta.total_seconds() / 3600.0
            self.actual_usage_hours = max(0.0, hours)
            return self.actual_usage_hours
        return 0.0
    
    def calculate_total_cost(self):
        """Calcular costo total basado en horas de uso y costo por hora, aplicando descuento si existe"""
        from decimal import Decimal
        if self.hourly_cost and self.actual_usage_hours:
            hourly_cost_decimal = Decimal(str(self.hourly_cost))
            hours_decimal = Decimal(str(self.actual_usage_hours))
            subtotal = float(hourly_cost_decimal * hours_decimal)
            
            # Aplicar descuento si existe
            discount_pct = self.discount_percentage or Decimal('0')
            discount_amount = Decimal(str(subtotal)) * (discount_pct / Decimal('100'))
            self.discount_amount = float(discount_amount)
            self.total_cost = subtotal - float(discount_amount)
        return self.total_cost or 0.0
    
    def to_dict(self):
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'inventory_item_id': self.inventory_item_id,
            'emergency_bag_item_id': self.emergency_bag_item_id,
            'item_code': self.inventory_item.item_code if self.inventory_item else None,
            'item_name': self.inventory_item.name if self.inventory_item else None,
            'item_description': self.inventory_item.description if self.inventory_item else None,
            # batch_number se usa como serial_number para equipos
            'serial_number': self.emergency_bag_item.batch_number if self.emergency_bag_item else None,
            'status': self.status,
            'usage_start': self.usage_start.isoformat() if self.usage_start else None,
            'usage_end': self.usage_end.isoformat() if self.usage_end else None,
            'actual_usage_hours': self.actual_usage_hours,
            'hourly_cost': float(self.hourly_cost) if self.hourly_cost else 0.0,
            'total_cost': float(self.total_cost) if self.total_cost else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else 'N/A'
        }
    
    def __repr__(self):
        return f'<MedicalAttentionEquipment {self.id}: {self.inventory_item.name if self.inventory_item else "N/A"}>'

class MedicalAttentionExternalEquipment(db.Model):
    """
    Modelo de Equipos Externos en Atención Médica
    Equipos que NO están en el inventario y se utilizan en atenciones médicas con control de tiempo
    """
    
    __tablename__ = 'medical_attention_external_equipment'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    equipment_name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    
    # Campos de tiempo de uso
    usage_hours = db.Column(db.Float, default=0.0)  # Horas estimadas
    actual_usage_hours = db.Column(db.Float, default=0.0)  # Horas reales de uso
    
    # Campos de costo
    hourly_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo por hora
    total_cost = db.Column(db.Numeric(10, 2), default=0.0)  # Costo total calculado
    
    # Campos de descuento
    discount_percentage = db.Column(db.Numeric(5, 2), default=0.00, nullable=True)  # Porcentaje de descuento (0-100)
    discount_amount = db.Column(db.Numeric(10, 2), default=0.00, nullable=True)  # Monto del descuento
    
    # Campos de estado del uso
    status = db.Column(db.String(20), default='pending')  # pending, in_use, completed, cancelled
    usage_start = db.Column(db.DateTime, nullable=True)  # Inicio del uso
    usage_end = db.Column(db.DateTime, nullable=True)  # Fin del uso
    
    # Observaciones
    observations = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_medical_attention_external_equipment')
    
    def calculate_usage_hours(self):
        """Calcular horas de uso basado en inicio y fin"""
        if self.usage_start and self.usage_end:
            delta = self.usage_end - self.usage_start
            hours = delta.total_seconds() / 3600.0
            self.actual_usage_hours = max(0.0, hours)
            return self.actual_usage_hours
        return self.usage_hours or 0.0
    
    def calculate_total_cost(self):
        """Calcular costo total basado en horas de uso y costo por hora, aplicando descuento si existe"""
        from decimal import Decimal
        if self.hourly_cost:
            hourly_cost_decimal = Decimal(str(self.hourly_cost))
            hours = self.actual_usage_hours or self.usage_hours or 0.0
            hours_decimal = Decimal(str(hours))
            subtotal = float(hourly_cost_decimal * hours_decimal)
            
            # Aplicar descuento si existe
            discount_pct = self.discount_percentage or Decimal('0')
            discount_amount = Decimal(str(subtotal)) * (discount_pct / Decimal('100'))
            self.discount_amount = float(discount_amount)
            self.total_cost = subtotal - float(discount_amount)
        return self.total_cost or 0.0
    
    def to_dict(self):
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
            'equipment_name': self.equipment_name,
            'description': self.description,
            'usage_hours': self.usage_hours,
            'actual_usage_hours': self.actual_usage_hours,
            'hourly_cost': float(self.hourly_cost) if self.hourly_cost else 0.0,
            'total_cost': float(self.total_cost) if self.total_cost else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'discount_amount': float(self.discount_amount) if self.discount_amount else 0.0,
            'status': self.status,
            'usage_start': self.usage_start.isoformat() if self.usage_start else None,
            'usage_end': self.usage_end.isoformat() if self.usage_end else None,
            'observations': self.observations,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'creator_name': f"{self.creator.first_name} {self.creator.last_name}" if self.creator else 'N/A'
        }
    
    def __repr__(self):
        return f'<MedicalAttentionExternalEquipment {self.id}: {self.equipment_name}>'

# Funciones helper para verificar roles
def is_doctor_role(employee):
    """
    Verifica si un empleado tiene rol de doctor (incluyendo DIR. MEDICO)
    Considera el modo activo (administrativo u operativo)
    """
    if not employee:
        return False
    
    active_role_obj = employee.get_active_role_obj()
    if not active_role_obj:
        return False
    
    role_name = active_role_obj.name.lower()
    doctor_roles = ['doctor', 'dir. medico', 'dir medico', 'medico']
    return role_name in doctor_roles

def is_nurse_role(employee):
    """
    Verifica si un empleado tiene rol de enfermero (incluyendo DIR. ENFERMERÍA)
    Considera el modo activo (administrativo u operativo)
    """
    if not employee:
        return False
    
    active_role_obj = employee.get_active_role_obj()
    if not active_role_obj:
        return False
    
    role_name = active_role_obj.name.lower()
    nurse_roles = ['enfermero', 'dir. enfermería', 'dir enfermería', 'nurse']
    return role_name in nurse_roles

def get_role_for_employee(employee):
    """
    Obtiene el rol ('doctor' o 'nurse') de un empleado para control de turnos
    Retorna None si no es ni doctor ni enfermero
    """
    if is_doctor_role(employee):
        return 'doctor'
    elif is_nurse_role(employee):
        return 'nurse'
    return None

class MedicalAttentionShiftHistory(db.Model):
    """
    Historial de turnos del personal médico en atenciones médicas
    Permite múltiples registros por empleado en la misma atención
    """
    
    __tablename__ = 'medical_attention_shift_history'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # doctor, nurse
    
    # Campos de turno
    shift_start = db.Column(db.DateTime, nullable=False)  # Hora de inicio del turno
    shift_end = db.Column(db.DateTime, nullable=True)     # Hora de fin del turno
    shift_status = db.Column(db.String(20), default='active')  # active, completed, cancelled
    shift_observations = db.Column(db.Text, nullable=True)  # Observaciones del turno
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='shift_history')
    employee = db.relationship('Employee', backref='medical_attention_shift_history')
    
    def to_dict(self):
        return {
            'id': self.id,
            'medical_attention_id': self.medical_attention_id,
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
        return f'<MedicalAttentionShiftHistory {self.id}: {self.employee.first_name if self.employee else "N/A"} - {self.shift_start}>'

# Configurar normalización de texto
setup_text_normalization(MedicalAttention)
setup_text_normalization(MedicalAttentionOutOfInventory)