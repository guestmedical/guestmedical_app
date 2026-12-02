"""
Modelo de Servicio para GUESTMEDICAL
Gestiona servicios médicos del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Service(TextNormalizationMixin, db.Model):
    """
    Modelo de Servicio del sistema médico
    """
    
    __tablename__ = 'services'
    
    # Campos que deben preservar su capitalización (no convertir a mayúsculas)
    PRESERVE_CASE_FIELDS = ['service_type', 'calculation_type', 'multiplier_type', 'code']
    UPPERCASE_FIELDS = []
    
    id = db.Column(db.Integer, primary_key=True)
    name_es = db.Column(db.String(200), nullable=False)
    name_en = db.Column(db.String(200), nullable=False)
    code = db.Column(db.String(50))
    description_es = db.Column(db.Text)
    description_en = db.Column(db.Text)
    service_type = db.Column(db.String(100))
    duration_minutes = db.Column(db.Integer)
    
    # Precios
    base_price = db.Column(db.Numeric(10, 2))
    calculation_type = db.Column(db.String(50))
    formula_id = db.Column(db.Integer)
    multiplier_type = db.Column(db.String(50))
    
    # Estado
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_nurse_exclusive = db.Column(db.Boolean, default=False, nullable=False)  # Solo para enfermeras
    
    # Campos para servicios de acompañamiento (enfermería y médico)
    is_accompaniment_service = db.Column(db.Boolean, default=False, nullable=False)  # Identifica servicios de acompañamiento
    first_hour_price = db.Column(db.Numeric(10, 2), nullable=True)  # Precio de la primera hora
    additional_hour_price = db.Column(db.Numeric(10, 2), nullable=True)  # Precio por hora adicional
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    attention_services = db.relationship('MedicalAttentionService', lazy='dynamic', overlaps="service")
    prices = db.relationship('ServicePrice', backref='service', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor del servicio"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def get_price(self, price_type='base'):
        """Obtener precio según el tipo"""
        # Solo base_price está disponible en la DB real
        return self.base_price or 0
    
    def get_category_name(self):
        """Obtener nombre de la categoría"""
        return self.service_type if self.service_type else 'Sin categoría'
    
    def get_multiplier(self):
        """Obtener multiplicador de precio"""
        return 1.0  # Valor por defecto ya que no hay service_category
    
    def get_price_for_category(self, category_id):
        """Obtener precio del servicio para una categoría específica"""
        # Importar aquí para evitar problemas de importación circular
        from models.service import ServicePrice
        
        # Buscar precio específico para la categoría
        service_price = ServicePrice.query.filter_by(
            service_id=self.id,
            service_category_id=category_id,
            is_active=True
        ).first()
        
        if service_price:
            return service_price.price or 0
        
        # Si no hay precio específico, usar el precio base del servicio
        return self.base_price or 0
    
    def has_price_for_category(self, category_id):
        """Verificar si el servicio tiene precio para una categoría específica"""
        # Importar aquí para evitar problemas de importación circular
        from models.service import ServicePrice
        
        service_price = ServicePrice.query.filter_by(
            service_id=self.id,
            service_category_id=category_id,
            is_active=True
        ).first()
        
        return service_price is not None
    
    def get_prices_count(self):
        """Obtener el número de precios configurados para el servicio"""
        return self.prices.filter_by(is_active=True).count()
    
    def calculate_accompaniment_price(self, total_minutes):
        """
        Calcular el precio de un servicio de acompañamiento basado en los minutos totales
        
        Reglas:
        - Si es <= 60 minutos: solo se cobra first_hour_price
        - Si es > 60 minutos: first_hour_price + (horas adicionales * additional_hour_price)
        
        Args:
            total_minutes: Total de minutos del servicio
            
        Returns:
            float: Precio total calculado
        """
        if not self.is_accompaniment_service:
            return 0.0
        
        first_hour_price = float(self.first_hour_price) if self.first_hour_price else 0.0
        additional_hour_price = float(self.additional_hour_price) if self.additional_hour_price else 0.0
        
        # Si es 60 minutos o menos, solo cobrar la primera hora
        if total_minutes <= 60:
            return first_hour_price
        
        # Si pasa de 60 minutos, calcular horas adicionales
        # Redondear hacia arriba para cobrar horas completas
        from math import ceil
        additional_hours = ceil((total_minutes - 60) / 60.0)
        
        return first_hour_price + (additional_hours * additional_hour_price)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'name_es': self.name_es,
            'name_en': self.name_en,
            'code': self.code,
            'description_es': self.description_es,
            'description_en': self.description_en,
            'service_type': self.service_type,
            'duration_minutes': self.duration_minutes,
            'base_price': float(self.base_price) if self.base_price else 0.0,
            'calculation_type': self.calculation_type,
            'formula_id': self.formula_id,
            'multiplier_type': self.multiplier_type,
            'is_active': self.is_active,
            'is_nurse_exclusive': self.is_nurse_exclusive,
            'is_accompaniment_service': self.is_accompaniment_service,
            'first_hour_price': float(self.first_hour_price) if self.first_hour_price else None,
            'additional_hour_price': float(self.additional_hour_price) if self.additional_hour_price else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<Service {self.name_es}>'

class ServicePrice(db.Model):
    """
    Modelo de Precio de Servicio por Categoría
    """
    
    __tablename__ = 'service_prices'
    
    id = db.Column(db.Integer, primary_key=True)
    service_id = db.Column(db.Integer, db.ForeignKey('services.id'), nullable=False)
    service_category_id = db.Column(db.Integer, db.ForeignKey('service_categories.id'), nullable=False)
    
    # Precios
    price = db.Column(db.Numeric(10, 2))
    category_multiplier = db.Column(db.Numeric(10, 4))
    billing_code = db.Column(db.String(50))  # Código para facturación externa
    
    # Precios para servicios de hora variable (acompañamiento)
    first_hour_price = db.Column(db.Numeric(10, 2), nullable=True)  # Precio de la primera hora
    additional_hour_price = db.Column(db.Numeric(10, 2), nullable=True)  # Precio por hora adicional
    
    # Estado
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    service_category = db.relationship('ServiceCategory', backref='service_prices')
    
    @staticmethod
    def get_prices_for_service(service_id):
        """Obtener todos los precios de un servicio específico"""
        return ServicePrice.query.filter_by(
            service_id=service_id,
            is_active=True
        ).all()
    
    @staticmethod
    def get_price(service_id, category_id):
        """Obtener el precio de un servicio para una categoría específica"""
        return ServicePrice.query.filter_by(
            service_id=service_id,
            service_category_id=category_id,
            is_active=True
        ).first()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'service_id': self.service_id,
            'service_category_id': self.service_category_id,
            'price': float(self.price) if self.price else 0.0,
            'category_multiplier': float(self.category_multiplier) if self.category_multiplier else 1.0,
            'billing_code': self.billing_code,
            'first_hour_price': float(self.first_hour_price) if self.first_hour_price else None,
            'additional_hour_price': float(self.additional_hour_price) if self.additional_hour_price else None,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<ServicePrice {self.service_id} - {self.service_category_id}>'

# Configurar normalización de texto
setup_text_normalization(Service)