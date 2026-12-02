"""
Modelo de Laboratorios para GUESTMEDICAL
Gestiona laboratorios y exámenes del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class LaboratoryExam(TextNormalizationMixin, db.Model):
    """
    Modelo de Examen de Laboratorio
    """
    
    __tablename__ = 'laboratory_exams'
    
    id = db.Column(db.Integer, primary_key=True)
    exam_code = db.Column(db.String(20), nullable=False, unique=True)
    name_es = db.Column(db.String(200), nullable=False)
    name_en = db.Column(db.String(200), nullable=False)
    description_es = db.Column(db.Text)
    description_en = db.Column(db.Text)
    category = db.Column(db.String(100))
    subcategory = db.Column(db.String(100))
    base_price = db.Column(db.Numeric(10, 2), nullable=False)
    urgent_price = db.Column(db.Numeric(10, 2))
    insurance_price = db.Column(db.Numeric(10, 2))
    delivery_time_hours = db.Column(db.Integer)
    urgent_delivery_hours = db.Column(db.Integer)
    fasting_required = db.Column(db.Boolean, default=False)
    special_instructions = db.Column(db.Text)
    preparation_notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    metropolylab_code = db.Column(db.String(50))
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def generate_exam_code(self):
        """Generar código único para el examen: 3 letras de categoría + 4 dígitos aleatorios"""
        import random
        
        # Obtener prefijo de la categoría
        if self.category:
            # Tomar las primeras 3 letras de la categoría, limpiar y convertir a mayúsculas
            prefix = ''.join(c for c in self.category[:3] if c.isalpha()).upper()
            if len(prefix) < 3:
                prefix = prefix.ljust(3, 'X')  # Rellenar con X si es menor a 3
        else:
            prefix = "EXM"  # Por defecto
        
        # Generar código único
        while True:
            # Generar 4 dígitos aleatorios
            suffix = f"{random.randint(1000, 9999)}"
            code = f"{prefix}{suffix}"
            
            # Verificar que no exista
            if not LaboratoryExam.query.filter_by(exam_code=code).first():
                break
        
        return code
    
    def __init__(self, **kwargs):
        """Constructor del examen de laboratorio"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Generar código si no se proporciona
        if not self.exam_code:
            self.exam_code = self.generate_exam_code()
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def get_price(self, price_type='base'):
        """Obtener precio según el tipo especificado"""
        if price_type == 'urgent':
            return float(self.urgent_price) if self.urgent_price else float(self.base_price)
        elif price_type == 'insurance':
            return float(self.insurance_price) if self.insurance_price else float(self.base_price)
        else:  # base
            return float(self.base_price) if self.base_price else 0.0
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'exam_code': self.exam_code,
            'name_es': self.name_es,
            'name_en': self.name_en,
            'description_es': self.description_es,
            'description_en': self.description_en,
            'category': self.category,
            'subcategory': self.subcategory,
            'base_price': float(self.base_price) if self.base_price else 0.0,
            'urgent_price': float(self.urgent_price) if self.urgent_price else 0.0,
            'insurance_price': float(self.insurance_price) if self.insurance_price else 0.0,
            'delivery_time_hours': self.delivery_time_hours,
            'urgent_delivery_hours': self.urgent_delivery_hours,
            'fasting_required': self.fasting_required,
            'special_instructions': self.special_instructions,
            'preparation_notes': self.preparation_notes,
            'is_active': self.is_active,
            'metropolylab_code': self.metropolylab_code,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<LaboratoryExam {self.name_es}>'

class LaboratoryProvider(TextNormalizationMixin, db.Model):
    """
    Modelo de Proveedor de Laboratorio
    """
    
    __tablename__ = 'laboratory_providers'
    
    id = db.Column(db.Integer, primary_key=True)
    provider_code = db.Column(db.String(20))
    name_es = db.Column(db.String(200), nullable=False)
    name_en = db.Column(db.String(200), nullable=False)
    description_es = db.Column(db.Text)
    description_en = db.Column(db.Text)
    contact_person = db.Column(db.String(100))
    phone = db.Column(db.String(20))
    email = db.Column(db.String(100))
    address = db.Column(db.Text)
    tax_id = db.Column(db.String(50))
    payment_terms = db.Column(db.String(100))
    delivery_time_hours = db.Column(db.Integer)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor del proveedor de laboratorio"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def generate_provider_code(self):
        """Generar código único para el proveedor: PROV + 4 dígitos aleatorios"""
        import random
        
        # Generar código único
        while True:
            # Generar 4 dígitos aleatorios
            suffix = f"{random.randint(1000, 9999)}"
            code = f"PROV{suffix}"
            
            # Verificar que no exista
            if not LaboratoryProvider.query.filter_by(provider_code=code).first():
                break
        
        return code
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'provider_code': self.provider_code,
            'name_es': self.name_es,
            'name_en': self.name_en,
            'description_es': self.description_es,
            'description_en': self.description_en,
            'contact_person': self.contact_person,
            'phone': self.phone,
            'email': self.email,
            'address': self.address,
            'tax_id': self.tax_id,
            'payment_terms': self.payment_terms,
            'delivery_time_hours': self.delivery_time_hours,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<LaboratoryProvider {self.name_es}>'

class LaboratoryProviderPrice(db.Model):
    """
    Modelo de Precio de Proveedor de Laboratorio
    """
    
    __tablename__ = 'laboratory_provider_prices'
    
    id = db.Column(db.Integer, primary_key=True)
    laboratory_exam_id = db.Column(db.Integer, db.ForeignKey('laboratory_exams.id'), nullable=False)
    laboratory_provider_id = db.Column(db.Integer, db.ForeignKey('laboratory_providers.id'), nullable=False)
    cost_price = db.Column(db.Numeric(10, 2), nullable=False)
    urgent_cost_price = db.Column(db.Numeric(10, 2))
    delivery_time_hours = db.Column(db.Integer)
    urgent_delivery_hours = db.Column(db.Integer)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    laboratory_exam = db.relationship('LaboratoryExam', backref='provider_prices')
    laboratory_provider = db.relationship('LaboratoryProvider', backref='provider_prices')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'laboratory_exam_id': self.laboratory_exam_id,
            'laboratory_provider_id': self.laboratory_provider_id,
            'cost_price': float(self.cost_price) if self.cost_price else 0.0,
            'urgent_cost_price': float(self.urgent_cost_price) if self.urgent_cost_price else 0.0,
            'delivery_time_hours': self.delivery_time_hours,
            'urgent_delivery_hours': self.urgent_delivery_hours,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<LaboratoryProviderPrice {self.id}: {self.laboratory_exam.name_es if self.laboratory_exam else "Sin examen"}>'

class LaboratoryPackage(TextNormalizationMixin, db.Model):
    """
    Modelo de Paquete de Laboratorio
    """
    
    __tablename__ = 'laboratory_packages'
    
    id = db.Column(db.Integer, primary_key=True)
    package_code = db.Column(db.String(20))
    name_es = db.Column(db.String(200), nullable=False)
    name_en = db.Column(db.String(200), nullable=False)
    description_es = db.Column(db.Text)
    description_en = db.Column(db.Text)
    package_price = db.Column(db.Numeric(10, 2))
    discount_percentage = db.Column(db.Numeric(5, 2))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor del paquete de laboratorio"""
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
            'package_code': self.package_code,
            'name_es': self.name_es,
            'name_en': self.name_en,
            'description_es': self.description_es,
            'description_en': self.description_en,
            'package_price': float(self.package_price) if self.package_price else 0.0,
            'discount_percentage': float(self.discount_percentage) if self.discount_percentage else 0.0,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<LaboratoryPackage {self.name_es}>'

# Configurar normalización de texto
setup_text_normalization(LaboratoryExam)
setup_text_normalization(LaboratoryProvider)
setup_text_normalization(LaboratoryPackage)