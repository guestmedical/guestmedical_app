"""
Modelo de Reservas de Inventario para GUESTMEDICAL
Gestiona reservas de inventario del sistema
"""

from datetime import datetime, timedelta
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class InventoryReservation(TextNormalizationMixin, db.Model):
    """
    Modelo de Reserva de Inventario
    """
    
    __tablename__ = 'inventory_reservations'
    
    id = db.Column(db.Integer, primary_key=True)
    medical_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    quantity_reserved = db.Column(db.Integer, nullable=False)
    batch_number = db.Column(db.String(50))
    unit_price = db.Column(db.Numeric(10, 2))
    manufacturer = db.Column(db.String(100))
    expiry_date = db.Column(db.Date)
    provider = db.Column(db.String(100))
    provider_contact = db.Column(db.String(100))
    status = db.Column(db.String(20), default='reserved', nullable=False)  # reserved, confirmed, cancelled
    reservation_date = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, default=lambda: datetime.utcnow() + timedelta(hours=2))
    confirmed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    
    # Campos de auditoría
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem', backref='reservations')
    medical_attention = db.relationship('MedicalAttention', backref='inventory_reservations')
    
    def __init__(self, **kwargs):
        """Constructor de la reserva de inventario"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def is_expired(self):
        """Verificar si la reserva ha expirado"""
        return datetime.utcnow() > self.expires_at
    
    def confirm_reservation(self):
        """Confirmar la reserva"""
        self.status = 'confirmed'
        self.updated_at = datetime.utcnow()
    
    def cancel_reservation(self):
        """Cancelar la reserva"""
        self.status = 'cancelled'
        self.updated_at = datetime.utcnow()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'medical_item_id': self.medical_item_id,
            'medical_attention_id': self.medical_attention_id,
            'quantity_reserved': self.quantity_reserved,
            'batch_number': self.batch_number,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'manufacturer': self.manufacturer,
            'expiry_date': self.expiry_date.isoformat() if self.expiry_date else None,
            'provider': self.provider,
            'provider_contact': self.provider_contact,
            'status': self.status,
            'reservation_date': self.reservation_date.isoformat() if self.reservation_date else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'confirmed_at': self.confirmed_at.isoformat() if self.confirmed_at else None,
            'cancelled_at': self.cancelled_at.isoformat() if self.cancelled_at else None,
            'is_expired': self.is_expired(),
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<InventoryReservation {self.id}: {self.status}>'

# Configurar normalización de texto
setup_text_normalization(InventoryReservation)