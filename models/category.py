"""
Modelo de Categorías para el Sistema de Inventario
Gestiona las categorías de ítems médicos con siglas para códigos automáticos
"""
from datetime import datetime
import pytz
from extensions import db
from models.inventory import InventoryItem
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

def get_server_timezone():
    """Obtener la zona horaria del servidor (Ecuador)"""
    return pytz.timezone('America/Guayaquil')

def get_current_local_time():
    """Obtener la fecha/hora actual en la zona horaria del servidor"""
    server_tz = get_server_timezone()
    return datetime.now(server_tz)

class Category(TextNormalizationMixin, db.Model):
    """
    Modelo de Categoría del sistema de inventario
    Almacena información de categorías con siglas para códigos automáticos
    """
    __tablename__ = 'categories'
    
    # Identificación única
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text)
    acronym = db.Column(db.String(10), nullable=False, unique=True)  # Siglas (MED, EQU, SUM, etc.)
    
    # Estado de la categoría
    is_active = db.Column(db.Boolean, default=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    updated_at = db.Column(db.DateTime, default=get_current_local_time, onupdate=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'))
    
    # Relaciones
    items = db.relationship('InventoryItem', backref='category', lazy='dynamic')
    
    def __init__(self, **kwargs):
        super(Category, self).__init__(**kwargs)
    
    def __repr__(self):
        return f'<Category {self.name} ({self.acronym})>'
    
    @staticmethod
    def get_next_code(acronym):
        """
        Genera el siguiente código consecutivo para una categoría
        Formato: SIGLA_0001, SIGLA_0002, etc.
        """
        # Buscar el último ítem de esta categoría
        last_item = InventoryItem.query.filter(
            InventoryItem.item_code.like(f'{acronym}_%')
        ).order_by(InventoryItem.item_code.desc()).first()
        
        if last_item:
            # Extraer el número del último código
            try:
                last_number = int(last_item.item_code.split('_')[1])
                next_number = last_number + 1
            except (ValueError, IndexError):
                next_number = 1
        else:
            next_number = 1
        
        # Formatear con ceros a la izquierda (4 dígitos)
        return f"{acronym}_{next_number:04d}"
    
    @staticmethod
    def get_active_categories():
        return Category.query.filter_by(is_active=True).order_by(Category.name).all()
    
    @staticmethod
    def get_by_acronym(acronym):
        return Category.query.filter_by(acronym=acronym, is_active=True).first()
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'acronym': self.acronym,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

# Configurar normalización automática para el modelo Category
setup_text_normalization(Category)