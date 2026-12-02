"""
Modelo de Categorías de Servicio para GUESTMEDICAL
Gestiona categorías de servicio y hoteles
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class ServiceCategory(TextNormalizationMixin, db.Model):
    """
    Modelo de Categoría de Servicio
    """
    
    __tablename__ = 'service_categories'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    price_multiplier = db.Column(db.Float, default=1.0)  # Multiplicador de precio
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'))
    
    # Relaciones
    # services = db.relationship('Service', backref='service_category', lazy='dynamic')  # Comentado: no hay foreign key real
    # hotels = db.relationship('Hotel', backref='service_category', lazy='dynamic')  # Comentado: no hay foreign key real
    
    def __init__(self, **kwargs):
        """Constructor de la categoría de servicio"""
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
            'name': self.name,
            'description': self.description,
            'price_multiplier': float(self.price_multiplier) if self.price_multiplier else 1.0,
            'is_active': self.is_active,
            # 'services_count': self.services.count(),  # Comentado: no hay relación real
            # 'hotels_count': self.hotels.count(),  # Comentado: no hay relación real
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<ServiceCategory {self.name}>'

class Hotel(TextNormalizationMixin, db.Model):
    """
    Modelo de Hotel
    """
    
    __tablename__ = 'hotels'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    address = db.Column(db.Text)
    city = db.Column(db.String(100))
    phone = db.Column(db.String(50))
    email = db.Column(db.String(120))
    contact_person = db.Column(db.String(100))
    
    # Relación con categoría de servicio
    service_category_id = db.Column(db.Integer, db.ForeignKey('service_categories.id'), nullable=False)
    service_category = db.relationship('ServiceCategory', backref='hotels')
    
    # Estado
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'))
    
    def __init__(self, **kwargs):
        """Constructor del hotel"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def get_category_name(self):
        """Obtener nombre de la categoría"""
        return self.service_category.name if self.service_category else 'Sin categoría'
    
    def get_multiplier(self):
        """Obtener multiplicador de precio"""
        return float(self.service_category.price_multiplier) if self.service_category else 1.0
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'name': self.name,
            'address': self.address,
            'city': self.city,
            'phone': self.phone,
            'email': self.email,
            'contact_person': self.contact_person,
            'service_category_id': self.service_category_id,
            'category_name': self.get_category_name(),
            'multiplier': self.get_multiplier(),
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<Hotel {self.name} - {self.get_category_name()}>'

# Configurar normalización de texto
setup_text_normalization(ServiceCategory)
setup_text_normalization(Hotel)