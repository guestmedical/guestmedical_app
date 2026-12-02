"""
Modelo de Catálogo de Administración para GUESTMEDICAL
Gestiona catálogos del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class CatalogAdmin(TextNormalizationMixin, db.Model):
    """
    Modelo de Catálogo de Administración
    """
    
    __tablename__ = 'catalog_admin'
    
    id = db.Column(db.Integer, primary_key=True)
    catalog_type = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    code = db.Column(db.String(20))
    value = db.Column(db.String(100))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    sort_order = db.Column(db.Integer)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor del catálogo de administración"""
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
            'catalog_type': self.catalog_type,
            'name': self.name,
            'description': self.description,
            'code': self.code,
            'value': self.value,
            'is_active': self.is_active,
            'sort_order': self.sort_order,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<CatalogAdmin {self.name}>'

# Configurar normalización de texto
setup_text_normalization(CatalogAdmin)