"""
Modelo de Fórmulas para GUESTMEDICAL
Gestiona fórmulas médicas del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Formula(TextNormalizationMixin, db.Model):
    """
    Modelo de Fórmula Médica
    """
    
    __tablename__ = 'formulas'
    
    id = db.Column(db.Integer, primary_key=True)
    formula_code = db.Column(db.String(20))
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    category = db.Column(db.String(50))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor de la fórmula"""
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
            'formula_code': self.formula_code,
            'name': self.name,
            'description': self.description,
            'category': self.category,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<Formula {self.name}>'

class FormulaItem(db.Model):
    """
    Modelo de Item de Fórmula
    """
    
    __tablename__ = 'formula_items'
    
    id = db.Column(db.Integer, primary_key=True)
    formula_id = db.Column(db.Integer, db.ForeignKey('formulas.id'), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)  # Corregido: referencia inventory_items
    quantity = db.Column(db.Integer, nullable=False, default=1)
    notes = db.Column(db.Text)
    
    # Campos de auditoría (solo los que existen en la tabla)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)  # Comentado: no existe en DB
    # created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)  # Comentado: no existe en DB
    
    # Relaciones
    formula = db.relationship('Formula', backref='items')
    inventory_item = db.relationship('InventoryItem', backref='formula_items')  # Corregido: referencia InventoryItem
    
    @property
    def item(self):
        """Alias para compatibilidad con código que usa item"""
        return self.inventory_item
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'formula_id': self.formula_id,
            'item_id': self.item_id,
            'quantity': self.quantity,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<FormulaItem {self.id}: {self.item.name if self.item else "Sin item"}>'

# Configurar normalización de texto
setup_text_normalization(Formula)