"""
Modelo de Ubicaciones para GUESTMEDICAL
Gestiona ubicaciones de inventario: bodega, maletas, cajas, etc.
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Location(TextNormalizationMixin, db.Model):
    """
    Modelo de Ubicación de Inventario
    """
    
    __tablename__ = 'locations'
    
    id = db.Column(db.Integer, primary_key=True)
    location_code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    location_type = db.Column(db.String(50), nullable=False)  # 'bodega', 'maleta_emergencia', 'caja_hospitalizacion', 'consultorio', etc.
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Información específica por tipo
    assigned_to = db.Column(db.Integer, db.ForeignKey('employees.id'))  # Para maletas/cajas asignadas
    current_status = db.Column(db.String(20), default='disponible')  # disponible, en_uso, mantenimiento
    location_address = db.Column(db.Text)  # Para ubicaciones físicas específicas
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    assigned_employee = db.relationship('Employee', foreign_keys=[assigned_to])
    creator = db.relationship('Employee', foreign_keys=[created_by])
    
    def __init__(self, **kwargs):
        """Constructor de ubicación"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    @classmethod
    def get_next_location_code(cls, location_type):
        """Generar el siguiente código de ubicación basado en el tipo"""
        from extensions import db
        
        # Mapeo de tipos a prefijos
        type_prefixes = {
            'bodega': 'BOD',
            'maleta_emergencia': 'MAL',
            'caja_hospitalizacion': 'CAJ',
            'consultorio': 'CON',
            'ambulancia': 'AMB'
        }
        
        prefix = type_prefixes.get(location_type, 'UBI')
        
        # Buscar el último código usado para este tipo
        last_location = cls.query.filter(
            cls.location_code.like(f"{prefix}%")
        ).order_by(cls.location_code.desc()).first()
        
        if last_location and last_location.location_code:
            try:
                # Extraer el número del código
                last_number = int(last_location.location_code.replace(prefix, ''))
                next_number = last_number + 1
            except (ValueError, AttributeError):
                next_number = 1
        else:
            next_number = 1
        
        return f"{prefix}{next_number:03d}"
    
    def is_bodega(self):
        """Verificar si es una bodega"""
        return self.location_type.lower() == 'bodega'
    
    def is_maleta(self):
        """Verificar si es una maleta de emergencia"""
        return self.location_type.lower() == 'maleta_emergencia'
    
    def is_caja_hospitalizacion(self):
        """Verificar si es una caja de hospitalización"""
        return self.location_type.lower() == 'caja_hospitalizacion'
    
    def can_receive_transfers(self):
        """Verificar si puede recibir transferencias de bodega"""
        return self.location_type.lower() in ['maleta_emergencia', 'caja_hospitalizacion', 'consultorio']
    
    def can_consume_inventory(self):
        """Verificar si puede consumir inventario directamente"""
        return not self.is_bodega()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'location_code': self.location_code,
            'name': self.name,
            'description': self.description,
            'location_type': self.location_type,
            'is_active': self.is_active,
            'assigned_to': self.assigned_to,
            'current_status': self.current_status,
            'location_address': self.location_address,
            'assigned_employee_name': f"{self.assigned_employee.first_name} {self.assigned_employee.last_name}" if self.assigned_employee else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def __repr__(self):
        return f'<Location {self.name} ({self.location_type})>'

class LocationStock(db.Model):
    """
    Modelo de Stock por Ubicación
    Gestiona el stock de cada item en cada ubicación específica
    Ahora soporta lotes (batch_number) y fechas de vencimiento
    """
    
    __tablename__ = 'location_stocks'
    
    id = db.Column(db.Integer, primary_key=True)
    location_id = db.Column(db.Integer, db.ForeignKey('locations.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    current_stock = db.Column(db.Integer, default=0, nullable=False)
    minimum_stock = db.Column(db.Integer, default=0)
    maximum_stock = db.Column(db.Integer, default=1000)
    
    # Campos de lote (nuevos)
    batch_number = db.Column(db.String(100), nullable=True)  # Número de lote
    manufacturer = db.Column(db.String(100), nullable=True)   # Fabricante (doble validación con lote)
    expiry_date = db.Column(db.Date(), nullable=True)  # Fecha de vencimiento
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    location = db.relationship('Location', backref='stocks')
    inventory_item = db.relationship('InventoryItem', backref='location_stocks')
    
    def get_available_stock(self):
        """Obtener stock disponible (actual - reservado)"""
        # TODO: Implementar lógica de reservas si es necesario
        return self.current_stock
    
    def is_low_stock(self):
        """Verificar si el stock está bajo"""
        return self.current_stock <= self.minimum_stock
    
    def is_out_of_stock(self):
        """Verificar si está sin stock"""
        return self.current_stock <= 0
    
    def is_expired(self):
        """Verificar si el lote está vencido"""
        if not self.expiry_date:
            return False
        from datetime import date
        return self.expiry_date < date.today()
    
    def days_to_expiry(self):
        """Obtener días hasta el vencimiento"""
        if not self.expiry_date:
            return None
        from datetime import date
        return (self.expiry_date - date.today()).days
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'location_id': self.location_id,
            'inventory_item_id': self.inventory_item_id,
            'current_stock': self.current_stock,
            'minimum_stock': self.minimum_stock,
            'maximum_stock': self.maximum_stock,
            'batch_number': self.batch_number,
            'manufacturer': self.manufacturer,
            'expiry_date': self.expiry_date.isoformat() if self.expiry_date else None,
            'is_expired': self.is_expired(),
            'days_to_expiry': self.days_to_expiry(),
            'available_stock': self.get_available_stock(),
            'is_low_stock': self.is_low_stock(),
            'is_out_of_stock': self.is_out_of_stock(),
            'location_name': self.location.name if self.location else None,
            'inventory_item_name': self.inventory_item.name if self.inventory_item else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<LocationStock {self.inventory_item.name if self.inventory_item else "Sin item"} en {self.location.name if self.location else "Sin ubicación"}: {self.current_stock}>'

# Configurar normalización de texto
setup_text_normalization(Location)
