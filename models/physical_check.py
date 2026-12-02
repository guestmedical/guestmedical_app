"""
Modelo de Constataciones Físicas para GUESTMEDICAL
Gestiona constataciones físicas de inventario (bodega y maletas)
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class PhysicalCheck(TextNormalizationMixin, db.Model):
    """
    Modelo de Constatación Física
    Puede ser para bodega o maleta de emergencia
    """
    
    __tablename__ = 'physical_checks'
    
    id = db.Column(db.Integer, primary_key=True)
    check_code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    check_date = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    
    # Ubicación constatada (puede ser bodega o maleta)
    location_id = db.Column(db.Integer, db.ForeignKey('locations.id'), nullable=True)  # Para bodegas
    emergency_bag_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'), nullable=True)  # Para maletas
    location_type = db.Column(db.String(50), nullable=False)  # 'BODEGA' o 'MALETA_EMERGENCIA'
    
    # Estado de la constatación
    status = db.Column(db.String(20), default='abierta', nullable=False)  # abierta, cerrada
    
    # Observaciones generales
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    finalized_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    finalized_at = db.Column(db.DateTime, nullable=True)
    
    # Relaciones
    location = db.relationship('Location', foreign_keys=[location_id])
    emergency_bag = db.relationship('EmergencyBag', foreign_keys=[emergency_bag_id])
    creator = db.relationship('Employee', foreign_keys=[created_by])
    finalizer = db.relationship('Employee', foreign_keys=[finalized_by])
    items = db.relationship('PhysicalCheckItem', backref='physical_check', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor de constatación física"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
        
        # Generar código si no se proporciona
        if not self.check_code:
            self.check_code = self.generate_check_code()
    
    @classmethod
    def generate_check_code(cls):
        """Generar código único para la constatación"""
        from datetime import datetime
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        return f'CF-{timestamp}'
    
    def get_location_name(self):
        """Obtener nombre de la ubicación constatada"""
        if self.location_type == 'BODEGA' and self.location:
            return self.location.name
        elif self.location_type == 'MALETA_EMERGENCIA' and self.emergency_bag:
            return self.emergency_bag.name
        return 'N/A'
    
    def get_location_code(self):
        """Obtener código de la ubicación constatada"""
        if self.location_type == 'BODEGA' and self.location:
            return self.location.location_code
        elif self.location_type == 'MALETA_EMERGENCIA' and self.emergency_bag:
            return self.emergency_bag.bag_code or f'MALETA-{self.emergency_bag.id}'
        return 'N/A'
    
    def can_be_edited(self):
        """Verificar si la constatación puede ser editada"""
        return self.status and self.status.lower() == 'abierta'
    
    def finalize(self, user_id):
        """Cerrar la constatación"""
        self.status = 'cerrada'
        self.finalized_by = user_id
        self.finalized_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()
    
    def get_total_items(self):
        """Obtener total de items constatados"""
        return self.items.count()
    
    def get_items_with_differences(self):
        """Obtener items con diferencias"""
        from sqlalchemy import or_
        return self.items.filter(
            or_(
                PhysicalCheckItem.physical_quantity != PhysicalCheckItem.initial_quantity
            )
        ).all()
    
    def get_differences_summary(self):
        """Obtener resumen de diferencias"""
        items_with_diff = self.get_items_with_differences()
        total_differences = 0
        positive_differences = 0
        negative_differences = 0
        
        for item in items_with_diff:
            diff = item.physical_quantity - item.initial_quantity
            total_differences += abs(diff)
            if diff > 0:
                positive_differences += diff
            else:
                negative_differences += abs(diff)
        
        return {
            'total_items_with_diff': len(items_with_diff),
            'total_differences': total_differences,
            'positive_differences': positive_differences,
            'negative_differences': negative_differences
        }
    
    def __repr__(self):
        return f'<PhysicalCheck {self.check_code} - {self.get_location_name()}>'


class PhysicalCheckItem(db.Model):
    """
    Modelo de Item de Constatación Física
    Detalle de cada item constatado
    """
    
    __tablename__ = 'physical_check_items'
    
    id = db.Column(db.Integer, primary_key=True)
    physical_check_id = db.Column(db.Integer, db.ForeignKey('physical_checks.id'), nullable=False)
    
    # Item constatado
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    
    # Referencia al stock original (puede ser location_stock o bag_item)
    location_stock_id = db.Column(db.Integer, db.ForeignKey('location_stocks.id'), nullable=True)  # Para bodega
    emergency_bag_item_id = db.Column(db.Integer, db.ForeignKey('emergency_bag_items.id'), nullable=True)  # Para maleta
    
    # Cantidades
    initial_quantity = db.Column(db.Integer, nullable=False)  # Cantidad registrada al momento de la constatación
    physical_quantity = db.Column(db.Integer, nullable=True)  # Cantidad física constatada
    
    # Información del lote
    batch_number = db.Column(db.String(100), nullable=True)
    expiry_date = db.Column(db.Date, nullable=True)
    
    # Observaciones específicas del item
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem')
    location_stock = db.relationship('LocationStock', foreign_keys=[location_stock_id])
    emergency_bag_item = db.relationship('EmergencyBagItem', foreign_keys=[emergency_bag_item_id])
    
    def get_difference(self):
        """Calcular diferencia entre cantidad física e inicial"""
        if self.physical_quantity is None:
            return None
        return self.physical_quantity - self.initial_quantity
    
    def has_difference(self):
        """Verificar si hay diferencia"""
        diff = self.get_difference()
        return diff is not None and diff != 0
    
    def __repr__(self):
        return f'<PhysicalCheckItem {self.id} - Item: {self.inventory_item_id}>'

