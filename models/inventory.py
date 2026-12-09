"""
Modelo de Inventario para GUESTMEDICAL
Gestiona inventario del sistema médico
"""

from datetime import datetime
import pytz
from sqlalchemy.orm import deferred
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

""" alejandro.duque - 2024-06-20: Se agrega para obtener el stock total en bodega y maletas"""
from flask import Response
from pprint import pformat

def get_current_local_time():
    """Hora actual en zona horaria Ecuador (America/Guayaquil). Retorna naive datetime para guardar en BD."""
    ecuador_tz = pytz.timezone('America/Guayaquil')
    now = datetime.now(ecuador_tz)
    return now.replace(tzinfo=None)


def _normalize_batch_upper(batch):
    """Normalizar lote a mayúsculas para guardar (location_stock y emergency_bag_items)."""
    if batch is None or not str(batch).strip():
        return None
    s = str(batch).strip().upper()
    if s in ('', 'SIN_LOTE', 'SIN LOTE'):
        return None
    return s


def _normalize_manufacturer_upper(manufacturer):
    """Normalizar fabricante a mayúsculas para comparación (lote + fabricante)."""
    if manufacturer is None or not str(manufacturer).strip():
        return None
    return str(manufacturer).strip().upper()


class InventoryItem(TextNormalizationMixin, db.Model):
    """
    Modelo de Item de Inventario
    """
    
    __tablename__ = 'inventory_items'
    
    id = db.Column(db.Integer, primary_key=True)
    item_code = db.Column(db.String(20))
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    category_id = db.Column(db.Integer)  # Sin foreign key: tabla inventory_categories no existe
    subcategory = db.Column(db.String(50))
    current_stock = db.Column(db.Integer, default=0)
    minimum_stock = db.Column(db.Integer, default=0)
    maximum_stock = db.Column(db.Integer, default=1000)
    unit_measure = db.Column(db.String(20))
    sale_price = db.Column(db.Numeric(10, 2))
    location = db.Column(db.String(100))
    status = db.Column(db.String(30))
    notes = db.Column(db.Text)
    # Nota: Para equipos, batch_number se usa como número de serie
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    requires_prescription = db.Column(db.Boolean, default=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    @classmethod
    def generate_item_code(cls, category_code):
        """Generar el siguiente código de item de inventario basado en la categoría
        Formato: CATEGORIA_000X (ej: ISM_0001, MED_0002, etc.)
        Maneja condiciones de carrera para múltiples usuarios
        """
        from extensions import db
        import time
        import re
        
        max_attempts = 10  # Máximo de intentos para evitar bucles infinitos
        
        for attempt in range(max_attempts):
            try:
                # Buscar todos los códigos existentes para esta categoría
                existing_items = db.session.query(cls).filter(
                    cls.item_code.like(f"{category_code}_%")
                ).all()
                
                # Filtrar solo códigos con formato correcto usando regex de Python
                # Patrón más estricto: solo números de 1-4 dígitos
                pattern = rf"^{re.escape(category_code)}_(\d{{1,4}})$"
                valid_numbers = []
                
                for item in existing_items:
                    if item.item_code:
                        match = re.match(pattern, item.item_code)
                        if match:
                            number = int(match.group(1))
                            # Solo considerar números válidos (1-9999)
                            if 1 <= number <= 9999:
                                valid_numbers.append(number)
                
                # Encontrar el siguiente número disponible
                if valid_numbers:
                    next_number = max(valid_numbers) + 1
                else:
                    next_number = 1
                
                # Generar el código propuesto
                proposed_code = f"{category_code}_{next_number:04d}"
                
                # Verificar que el código no exista (doble verificación para condiciones de carrera)
                existing = cls.query.filter_by(item_code=proposed_code).first()
                if not existing:
                    return proposed_code
                else:
                    # Si existe, incrementar y reintentar
                    next_number += 1
                    time.sleep(0.01)  # Pequeña pausa antes de reintentar
                    continue
                    
            except Exception as e:
                print(f"Error en generate_item_code (intento {attempt + 1}): {e}")
                time.sleep(0.01)
                continue
        
        # Si llegamos aquí, usar timestamp como fallback
        timestamp = str(int(time.time()))[-6:]  # Últimos 6 dígitos del timestamp
        return f"{category_code}_{timestamp}"
    
    def __init__(self, **kwargs):
        """Constructor del item de inventario"""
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
            'item_code': self.item_code,
            'name': self.name,
            'description': self.description,
            'category_id': self.category_id,
            'subcategory': self.subcategory,
            'current_stock': self.current_stock,
            'minimum_stock': self.minimum_stock,
            'maximum_stock': self.maximum_stock,
            'unit_measure': self.unit_measure,
            'sale_price': float(self.sale_price) if self.sale_price else 0.0,
            'location': self.location,
            'status': self.status,
            'notes': self.notes,
            # batch_number se usa como serial_number para equipos
            'is_active': self.is_active,
            'requires_prescription': self.requires_prescription,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    def get_current_stock(self):
        """Obtener el stock actual calculado desde los movimientos"""
        from sqlalchemy import func, case
        
        # Calcular stock actual basado en movimientos
        # Solo restar movimientos que realmente reducen el stock total (egreso, consumo, etc.)
        # Las transferencias NO reducen el stock total, solo lo mueven entre ubicaciones
        result = db.session.query(
            func.sum(
                case(
                    (InventoryMovement.movement_type.in_(['ingreso', 'entrada']), InventoryMovement.quantity),
                    (InventoryMovement.movement_type.in_(['egreso', 'consumo', 'vencimiento', 'perdida']), -InventoryMovement.quantity),
                    else_=0  # Transferencias y otros movimientos no afectan el stock total
                )
            )
        ).filter(
            InventoryMovement.inventory_item_id == self.id
        ).scalar()
        
        return result or 0
    
    def get_current_stock_value(self):
        """Obtener el valor del campo current_stock de la base de datos"""
        return self.current_stock or 0
    
    def is_out_of_stock(self):
        """Verificar si el item está sin stock"""
        return self.get_current_stock() == 0
    
    def is_low_stock(self):
        """Verificar si el item tiene stock bajo (menor o igual al mínimo)"""
        return self.get_current_stock() <= self.minimum_stock
    
    def get_stock_by_location(self):
        """Obtener distribución del stock por ubicaciones incluyendo maletas específicas
        Agrupa por ubicación (nombre + código) y suma las cantidades de diferentes lotes"""
        from models.location import LocationStock, Location
        from models.inventory import EmergencyBag, EmergencyBagItem
        from collections import defaultdict
        
        # Usar un diccionario para agrupar por ubicación (nombre + código)
        location_dict = defaultdict(lambda: {
            'location_name': None,
            'location_code': None,
            'location_type': None,
            'stock': 0,
            'location_id': None,
            'bag_id': None
        })
        total_stock = 0
        
        # IMPORTANTE: Para maletas, obtener información directamente de emergency_bag_items
        # que es la fuente de verdad para las maletas
        bag_items = EmergencyBagItem.query.filter(
            EmergencyBagItem.inventory_item_id == self.id,
            EmergencyBagItem.quantity > 0  # Solo items con stock disponible
        ).join(
            EmergencyBag, EmergencyBagItem.emergency_bag_id == EmergencyBag.id
        ).filter(
            EmergencyBag.is_active == True
        ).all()
        
        # Procesar items de maletas y agrupar por ubicación
        for bag_item in bag_items:
            bag = bag_item.emergency_bag
            if bag:
                location_key = f"{bag.name}|{bag.bag_code if bag.bag_code else f'MALETA-{bag.id}'}"
                location_dict[location_key]['location_name'] = bag.name
                location_dict[location_key]['location_code'] = bag.bag_code if bag.bag_code else f'MALETA-{bag.id}'
                location_dict[location_key]['location_type'] = 'MALETA_EMERGENCIA'
                location_dict[location_key]['stock'] += bag_item.quantity
                location_dict[location_key]['bag_id'] = bag.id
                total_stock += bag_item.quantity
        
        # Obtener ubicaciones físicas (BODEGA, CONSULTORIO, CAJA_HOSPITALIZACION, etc.) de location_stocks
        # NO incluir maletas aquí porque ya las obtuvimos de emergency_bag_items
        # PERO SÍ incluir CAJA_HOSPITALIZACION porque no tiene EmergencyBagItem, usa location_stocks
        location_stocks = db.session.query(LocationStock, Location).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            LocationStock.inventory_item_id == self.id,
            LocationStock.current_stock > 0,
            Location.is_active == True,
            ~Location.location_type.in_(['MALETA_EMERGENCIA'])  # Excluir solo maletas (no CAJA_HOSPITALIZACION)
        ).all()
        
        # Procesar ubicaciones físicas y agrupar por ubicación
        for stock, location in location_stocks:
            location_key = f"{location.name}|{location.location_code}"
            location_dict[location_key]['location_name'] = location.name
            location_dict[location_key]['location_code'] = location.location_code
            location_dict[location_key]['location_type'] = location.location_type
            location_dict[location_key]['stock'] += stock.current_stock
            location_dict[location_key]['location_id'] = location.id
            total_stock += stock.current_stock
        
        # Convertir el diccionario agrupado a lista
        stock_distribution = list(location_dict.values())
        # Alejandro Duque - 2024-06-20: Se agrega para obtener el total en bodega
        stock_bodega=0
        location_bodega= db.session.query(LocationStock, Location).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            LocationStock.inventory_item_id == self.id,
            LocationStock.current_stock > 0,
            Location.is_active == True,
            Location.location_type.in_(['BODEGA'])  
        ).all()

        for stock, location in location_bodega:
            stock_bodega += stock.current_stock

        return {
            'distribution': stock_distribution,
            'total_stock': total_stock,
            'stock_bodega': stock_bodega
        }
    
    def get_bodega_stock(self):
        """Obtener el stock total disponible (bodega + maletas)"""
        total_stock = 0
        
        # 1. Stock en BODEGA (ubicaciones fijas)
        from models.location import LocationStock, Location
        from sqlalchemy import and_
        
        location_stocks = db.session.query(LocationStock, Location).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            and_(
                LocationStock.inventory_item_id == self.id,
                Location.location_type == 'BODEGA'  # Solo bodegas
            )
        ).all()
        
        for stock, location in location_stocks:
            total_stock += stock.current_stock
        
        # 2. Stock en MALETAS (emergency_bags)
        from models.inventory import EmergencyBagItem, EmergencyBag
        
        bag_items = db.session.query(EmergencyBagItem, EmergencyBag).join(
            EmergencyBag, EmergencyBagItem.emergency_bag_id == EmergencyBag.id
        ).filter(
            and_(
                EmergencyBagItem.inventory_item_id == self.id,
                EmergencyBag.is_active == True
            )
        ).all()
        
        for bag_item, bag in bag_items:
            total_stock += bag_item.quantity
        
        return total_stock
    
    def get_bodega_stock_only(self):
        """Obtener el stock disponible SOLO en BODEGA (excluyendo maletas y cajas)"""
        from models.location import LocationStock, Location
        from sqlalchemy import and_
        
        total_stock = 0
        
        # Obtener stock solo de ubicaciones tipo BODEGA
        location_stocks = db.session.query(LocationStock, Location).join(
            Location, LocationStock.location_id == Location.id
        ).filter(
            and_(
                LocationStock.inventory_item_id == self.id,
                Location.location_type == 'BODEGA',  # Solo bodegas
                Location.is_active == True,
                LocationStock.current_stock > 0
            )
        ).all()
        
        for stock, location in location_stocks:
            total_stock += stock.current_stock
        
        return total_stock
    
    def is_equipment(self):
        """Verificar si este item es un equipo (no consumible) basado en la categoría"""
        if not self.category_id:
            return False
        
        from models.catalog_admin import CatalogAdmin
        category = CatalogAdmin.query.filter_by(
            catalog_type='category',
            id=self.category_id
        ).first()
        
        if not category:
            return False
        
        # Verificar si la categoría es "EQUIPOS" o tiene código "EQU"
        category_name_upper = (category.name or '').upper()
        category_code_upper = (category.code or '').upper()
        
        return 'EQUIPO' in category_name_upper or category_code_upper == 'EQU'
    
    def __repr__(self):
        return f'<InventoryItem {self.name}>'

class InventoryMovement(db.Model):
    """
    Modelo de Movimiento de Inventario
    """
    
    __tablename__ = 'inventory_movements'
    
    id = db.Column(db.Integer, primary_key=True)
    movement_code = db.Column(db.String(20))
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'))
    hospitalization_id = db.Column(db.Integer, db.ForeignKey('hospitalizations.id'))
    movement_type = db.Column(db.String(20), nullable=False)  # entrada, salida, transferencia, ajuste
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2))
    # True = ingreso/egreso por ajuste o reajuste automático (no compra/venta real).
    # Reportes "compras reales": filtrar por is_adjustment en (None, False) y movement_type in ('ingreso','entrada').
    is_adjustment = db.Column(db.Boolean, default=False, nullable=True)
    
    # Ubicaciones: bodega = locations (from/to_location_id). Maletas = emergency_bags (from/to_emergency_bag_id).
    from_location_id = db.Column(db.Integer, db.ForeignKey('locations.id'))
    to_location_id = db.Column(db.Integer, db.ForeignKey('locations.id'))
    from_emergency_bag_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'))
    to_emergency_bag_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'))
    
    # Información del lote
    batch_number = db.Column(db.String(50))
    manufacturer = db.Column(db.String(100))
    expiry_date = db.Column(db.Date)
    provider = db.Column(db.String(100))
    provider_contact = db.Column(db.String(100))
    invoice_number = db.Column(db.String(50))
    notes = db.Column(db.Text)
    movement_date = db.Column(db.DateTime, default=get_current_local_time)
    # Bitácora (deferred: no se incluyen en SELECT por defecto; así la app funciona si la columna no existe en BD)
    stock_before = deferred(db.Column(db.Integer, nullable=True))
    stock_before_bodega = deferred(db.Column(db.Integer, nullable=True))
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=get_current_local_time)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    inventory_item = db.relationship('InventoryItem', backref='movements')
    creator = db.relationship('Employee', foreign_keys=[created_by])
    medical_attention = db.relationship('MedicalAttention')
    hospitalization = db.relationship('Hospitalization')
    from_location = db.relationship('Location', foreign_keys=[from_location_id])
    to_location = db.relationship('Location', foreign_keys=[to_location_id])
    from_emergency_bag = db.relationship('EmergencyBag', foreign_keys=[from_emergency_bag_id], lazy='select')
    to_emergency_bag = db.relationship('EmergencyBag', foreign_keys=[to_emergency_bag_id], lazy='select')
    
    def calculate_total_cost(self):
        """Calcular el costo total del movimiento"""
        if self.unit_price and self.quantity:
            return float(self.unit_price) * self.quantity
        return 0.0
    
    def is_expired(self):
        """Verificar si el item está vencido"""
        if not self.expiry_date:
            return False
        from datetime import date
        return self.expiry_date < date.today()
    
    def days_to_expiry(self):
        """Calcular días hasta el vencimiento"""
        if not self.expiry_date:
            return None
        from datetime import date
        delta = self.expiry_date - date.today()
        return delta.days
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'movement_code': self.movement_code,
            'inventory_item_id': self.inventory_item_id,
            'medical_attention_id': self.medical_attention_id,
            'movement_type': self.movement_type,
            'is_adjustment': bool(self.is_adjustment) if self.is_adjustment is not None else False,
            'quantity': self.quantity,
            'unit_price': float(self.unit_price) if self.unit_price else 0.0,
            'batch_number': self.batch_number,
            'manufacturer': self.manufacturer,
            'expiry_date': self.expiry_date.isoformat() if self.expiry_date else None,
            'provider': self.provider,
            'provider_contact': self.provider_contact,
            'invoice_number': self.invoice_number,
            'notes': self.notes,
            'movement_date': self.movement_date.isoformat() if self.movement_date else None,
            'stock_before': self.stock_before,
            'stock_before_bodega': self.stock_before_bodega,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'created_by': self.created_by
        }
    
    # Alejandro Duque - 03/12/2026
    @classmethod
    def get_next_movement_code(cls):
        """Generar código mediante el mecanismo centralizado."""

        from utils.movement_code import get_next_movement_codes

        codes = get_next_movement_codes(1)

        if not codes:
            raise RuntimeError(
                'No se pudo generar el código de movimiento.'
            )

        return codes[0]
    
    def __init__(self, **kwargs):
        """Constructor del movimiento de inventario"""
        # Generar código automáticamente si no se proporciona
        if 'movement_code' not in kwargs or kwargs['movement_code'] is None:
            kwargs['movement_code'] = self.get_next_movement_code()
        
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
    
    # Alejandro Duque - 01/12/2026
    @staticmethod
    def update_item_stock(item_id):
        """Actualizar stock general desde las existencias por ubicación."""
        db.session.flush()

        item = InventoryItem.query.get(item_id)

        if not item:
            return

        stock_data = item.get_stock_by_location()
        item.current_stock = stock_data['total_stock']

        db.session.flush()
    def recalculate_location_stocks(self):
        """
        Recalcular automáticamente el stock por ubicaciones después de crear/actualizar un movimiento.
        IMPORTANTE: Actualiza LocationStock para BODEGA, CAJA_HOSPITALIZACION y otras ubicaciones físicas.
        Para maletas, se actualiza directamente EmergencyBagItems (no LocationStock).
        Para CAJA_HOSPITALIZACION, se actualiza LocationStock (no tiene EmergencyBagItems).
        AHORA SOPORTA LOTES: Calcula y actualiza stock por lote específico.
        """
        from models.location import LocationStock, Location
        from sqlalchemy import func, or_
        
        # Asegurar que movimientos pendientes en la sesión sean visibles para el query
        db.session.flush()
        
        # Obtener todos los movimientos del item ordenados por fecha
        movements = InventoryMovement.query.filter_by(inventory_item_id=self.inventory_item_id).order_by(InventoryMovement.created_at).all()
        
        # Diccionario para rastrear stock por ubicación, lote y fabricante
        # Estructura: {(location_id, batch_number, manufacturer): stock}
        location_stocks_by_batch = {}
        
        for movement in movements:
            batch_number = movement.batch_number
            if batch_number:
                batch_str = str(batch_number).strip()
                batch_upper = batch_str.upper()
                if batch_upper in ('SIN_LOTE', 'SIN LOTE', '') or not batch_str:
                    batch_key = None
                else:
                    batch_key = batch_upper
            else:
                batch_key = None
            manufacturer_key = _normalize_manufacturer_upper(movement.manufacturer)
            
            if movement.movement_type in ['ingreso', 'entrada']:
                if movement.to_emergency_bag_id:
                    continue
                target_location_id = movement.to_location_id or 1
                target_location = Location.query.get(target_location_id) if target_location_id else None
                if target_location and target_location.location_type in ['MALETA_EMERGENCIA']:
                    continue
                key = (target_location_id, batch_key, manufacturer_key)
                if key not in location_stocks_by_batch:
                    location_stocks_by_batch[key] = 0
                location_stocks_by_batch[key] += movement.quantity
            
            elif movement.movement_type == 'transferencia':
                if not movement.from_emergency_bag_id and movement.from_location_id is not None:
                    from_location_id = movement.from_location_id
                    from_location = Location.query.get(from_location_id)
                    if from_location and from_location.location_type not in ['MALETA_EMERGENCIA']:
                        key = (from_location_id, batch_key, manufacturer_key)
                        if key not in location_stocks_by_batch:
                            location_stocks_by_batch[key] = 0
                        location_stocks_by_batch[key] -= movement.quantity
                elif movement.from_emergency_bag_id:
                    pass
                else:
                    from_location_id = 1
                    key = (from_location_id, batch_key, manufacturer_key)
                    if key not in location_stocks_by_batch:
                        location_stocks_by_batch[key] = 0
                    location_stocks_by_batch[key] -= movement.quantity
                if movement.to_emergency_bag_id:
                    pass
                elif movement.to_location_id is not None:
                    to_location_id = movement.to_location_id
                    to_location = Location.query.get(to_location_id)
                    # Sumar a bodega/ubicación física: si no hay Location (ej. id=1 asumido) o no es maleta
                    is_physical = (
                        to_location is None
                        or (to_location.location_type and str(to_location.location_type).upper() != 'MALETA_EMERGENCIA')
                    )
                    if is_physical:
                        key = (to_location_id, batch_key, manufacturer_key)
                        if key not in location_stocks_by_batch:
                            location_stocks_by_batch[key] = 0
                        location_stocks_by_batch[key] += movement.quantity
            
            elif movement.movement_type in ['egreso', 'consumo', 'vencimiento', 'perdida']:
                if movement.from_emergency_bag_id:
                    continue
                from_location_id = movement.from_location_id
                if from_location_id is None:
                    continue
                from_location = Location.query.get(from_location_id) if from_location_id else None
                if from_location and from_location.location_type in ['MALETA_EMERGENCIA']:
                    continue
                key = (from_location_id, batch_key, manufacturer_key)
                if key not in location_stocks_by_batch:
                    location_stocks_by_batch[key] = 0
                location_stocks_by_batch[key] -= movement.quantity
        
        # Obtener ubicaciones físicas (no maletas/cajas)
        physical_locations = db.session.query(Location.id).filter(
            Location.location_type.notin_(['MALETA_EMERGENCIA', 'CAJA_HOSPITALIZACION'])
        ).all()
        physical_location_ids = [loc[0] for loc in physical_locations]
        # Asegurar que bodega principal (id=1) siempre se actualice aunque no exista en Location
        if 1 not in physical_location_ids:
            physical_location_ids = [1] + physical_location_ids
        
        # Actualizar o crear registros por lote y fabricante
        for (location_id, batch_number, manufacturer_key), stock in location_stocks_by_batch.items():
            if location_id not in physical_location_ids:
                continue
            
            # Normalizar batch_number a mayúsculas para unificar "Lote1" y "lote1"
            normalized_batch_for_search = None
            if batch_number and batch_number.strip():
                batch_upper = batch_number.strip().upper()
                if batch_upper not in ('SIN_LOTE', 'SIN LOTE'):
                    normalized_batch_for_search = batch_upper
            
            # Buscar registro(s) existente(s) para este lote y fabricante
            if normalized_batch_for_search is None:
                q_sin_lote = LocationStock.query.filter(
                    LocationStock.location_id == location_id,
                    LocationStock.inventory_item_id == self.inventory_item_id,
                    or_(
                        LocationStock.batch_number.is_(None),
                        LocationStock.batch_number == '',
                        LocationStock.batch_number == 'SIN_LOTE',
                        LocationStock.batch_number == 'SIN LOTE'
                    )
                )
                if manufacturer_key is not None:
                    q_sin_lote = q_sin_lote.filter(func.upper(LocationStock.manufacturer) == manufacturer_key)
                else:
                    q_sin_lote = q_sin_lote.filter(or_(LocationStock.manufacturer.is_(None), LocationStock.manufacturer == ''))
                existing_stocks_list = q_sin_lote.all()
                existing_stock = existing_stocks_list[0] if existing_stocks_list else None
            else:
                q_con_lote = LocationStock.query.filter(
                    LocationStock.location_id == location_id,
                    LocationStock.inventory_item_id == self.inventory_item_id,
                    func.upper(LocationStock.batch_number) == normalized_batch_for_search
                )
                if manufacturer_key is not None:
                    q_con_lote = q_con_lote.filter(func.upper(LocationStock.manufacturer) == manufacturer_key)
                else:
                    q_con_lote = q_con_lote.filter(or_(LocationStock.manufacturer.is_(None), LocationStock.manufacturer == ''))
                existing_stock = q_con_lote.first()
            
            if existing_stock:
                # Actualizar registro existente
                # IMPORTANTE: stock puede ser negativo temporalmente durante el cálculo
                # pero al final debe ser el resultado correcto de todos los movimientos
                # No permitir stock negativo en el resultado final
                final_stock = max(0, stock)
                existing_stock.current_stock = final_stock
                existing_stock.batch_number = normalized_batch_for_search
                existing_stock.manufacturer = manufacturer_key
                existing_stock.updated_at = datetime.now()
                # Si hay múltiples registros "sin lote", consolidar: poner a 0 los demás
                if normalized_batch_for_search is None and len(existing_stocks_list) > 1:
                    for other in existing_stocks_list[1:]:
                        other.current_stock = 0
                        other.updated_at = datetime.now()
            else:
                # Crear nuevo registro solo si tiene stock positivo
                if stock > 0:
                    if normalized_batch_for_search is None:
                        q_mov = InventoryMovement.query.filter(
                            InventoryMovement.inventory_item_id == self.inventory_item_id,
                            or_(
                                InventoryMovement.batch_number.is_(None),
                                InventoryMovement.batch_number == '',
                                InventoryMovement.batch_number == 'SIN_LOTE',
                                InventoryMovement.batch_number == 'SIN LOTE'
                            )
                        )
                    else:
                        q_mov = InventoryMovement.query.filter(
                            InventoryMovement.inventory_item_id == self.inventory_item_id,
                            func.upper(InventoryMovement.batch_number) == normalized_batch_for_search
                        )
                    if manufacturer_key is not None:
                        q_mov = q_mov.filter(func.upper(InventoryMovement.manufacturer) == manufacturer_key)
                    batch_movement = q_mov.order_by(InventoryMovement.created_at.desc()).first()
                    
                    location_stock = LocationStock(
                        location_id=location_id,
                        inventory_item_id=self.inventory_item_id,
                        current_stock=stock,
                        minimum_stock=0,
                        maximum_stock=1000,
                        batch_number=normalized_batch_for_search,
                        manufacturer=manufacturer_key,
                        expiry_date=batch_movement.expiry_date if batch_movement else None,
                        created_at=datetime.now(),
                        updated_at=datetime.now()
                    )
                    db.session.add(location_stock)
        
        # Normalizar claves para comparación (None, '', 'SIN_LOTE', 'SIN LOTE' deben ser equivalentes)
        def normalize_batch_key(batch_num):
            if batch_num is None or not batch_num or not str(batch_num).strip():
                return None
            batch_upper = str(batch_num).strip().upper()
            if batch_upper in ('SIN_LOTE', 'SIN LOTE'):
                return None
            return batch_upper  # Unificar "Lote1" y "lote1"
        
        # Crear diccionario normalizado para comparación
        normalized_location_stocks = {}
        for (loc_id, batch_num, mfr_key), stock_val in location_stocks_by_batch.items():
            normalized_key = (loc_id, normalize_batch_key(batch_num), mfr_key)
            if normalized_key not in normalized_location_stocks:
                normalized_location_stocks[normalized_key] = 0
            normalized_location_stocks[normalized_key] += stock_val
        
        # Actualizar registros existentes que no están en el cálculo
        existing_stocks = LocationStock.query.filter(
            LocationStock.inventory_item_id == self.inventory_item_id,
            LocationStock.location_id.in_(physical_location_ids)
        ).all()
        
        for existing in existing_stocks:
            normalized_existing_key = (existing.location_id, normalize_batch_key(existing.batch_number), _normalize_manufacturer_upper(existing.manufacturer))
            if normalized_existing_key not in normalized_location_stocks:
                # Verificar si realmente no hay movimientos para este lote o si es un problema de normalización
                # No poner a 0 automáticamente, dejar que el cálculo anterior maneje esto
                pass
        
        db.session.commit()
    
    def _update_emergency_bag_item_from_transfer(self, movement, to_location):
        """Actualizar EmergencyBagItem cuando hay una transferencia a una maleta/caja.
        Guarda batch_number y manufacturer para doble validación (lote + fabricante)."""
        from models.inventory import EmergencyBag, EmergencyBagItem
        from sqlalchemy import func, or_
        
        emergency_bag = EmergencyBag.query.filter_by(
            name=to_location.name,
            is_active=True
        ).first()
        
        if not emergency_bag:
            return
        
        normalized_batch = _normalize_batch_upper(movement.batch_number)
        normalized_manufacturer = _normalize_manufacturer_upper(movement.manufacturer)
        q = EmergencyBagItem.query.filter(
            EmergencyBagItem.emergency_bag_id == emergency_bag.id,
            EmergencyBagItem.inventory_item_id == movement.inventory_item_id
        )
        if normalized_batch:
            q = q.filter(func.upper(EmergencyBagItem.batch_number) == normalized_batch)
        else:
            q = q.filter(
                or_(
                    EmergencyBagItem.batch_number.is_(None),
                    EmergencyBagItem.batch_number == '',
                    func.upper(EmergencyBagItem.batch_number).in_(['SIN_LOTE', 'SIN LOTE'])
                )
            )
        if normalized_manufacturer is not None:
            q = q.filter(func.upper(EmergencyBagItem.manufacturer) == normalized_manufacturer)
        else:
            q = q.filter(or_(EmergencyBagItem.manufacturer.is_(None), EmergencyBagItem.manufacturer == ''))
        bag_item = q.first()
        
        if bag_item:
            bag_item.quantity += movement.quantity
            if bag_item.quantity < 0:
                bag_item.quantity = 0
        else:
            if movement.quantity > 0:
                bag_item = EmergencyBagItem(
                    emergency_bag_id=emergency_bag.id,
                    inventory_item_id=movement.inventory_item_id,
                    quantity=movement.quantity,
                    batch_number=normalized_batch,
                    manufacturer=normalized_manufacturer,
                    required=True,
                    notes=f"Agregado desde transferencia automática"
                )
                db.session.add(bag_item)
        
        db.session.flush()
    
    def sync_with_emergency_bags(self):
        """Sincroniza automáticamente LocationStock con EmergencyBagItem"""
        from models.location import LocationStock
        
        # Obtener todas las ubicaciones con stock para este item
        location_stocks = LocationStock.query.filter_by(
            inventory_item_id=self.inventory_item_id
        ).all()
        
        for location_stock in location_stocks:
            if location_stock.current_stock > 0:
                # Verificar si esta ubicación corresponde a una maleta
                # Por ahora, asumimos que ubicación 4 = maleta 17
                if location_stock.location_id == 4:  # CAJA DE HOSPITALIZACIÓN #1
                    self.sync_with_emergency_bag(17, location_stock.current_stock)
    
    def sync_with_emergency_bag(self, bag_id, quantity):
        """Sincroniza un item específico con una maleta específica"""
        # Verificar si ya existe el producto en la maleta
        existing_item = EmergencyBagItem.query.filter_by(
            emergency_bag_id=bag_id,
            inventory_item_id=self.inventory_item_id
        ).first()
        
        if existing_item:
            # Si ya existe, actualizar la cantidad
            existing_item.quantity = quantity
            existing_item.notes = f"Sincronizado automáticamente - Stock: {quantity} unidades"
        else:
            # Si no existe, crear nuevo registro
            bag_item = EmergencyBagItem(
                emergency_bag_id=bag_id,
                inventory_item_id=self.inventory_item_id,
                quantity=quantity,
                required=True,
                notes=f"Sincronizado automáticamente - Stock: {quantity} unidades"
            )
            db.session.add(bag_item)
        
        db.session.commit()
    
    def __repr__(self):
        return f'<InventoryMovement {self.id}: {self.movement_type}>'

class MedicalItem(TextNormalizationMixin, db.Model):
    """
    Modelo de Item Médico
    """
    
    __tablename__ = 'medical_items'
    
    id = db.Column(db.Integer, primary_key=True)
    item_code = db.Column(db.String(20))
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    subcategory = db.Column(db.String(50))
    unit = db.Column(db.String(20))
    presentation = db.Column(db.String(100))
    concentration = db.Column(db.String(50))
    current_stock = db.Column(db.Integer, default=0)
    minimum_stock = db.Column(db.Integer, default=0)
    maximum_stock = db.Column(db.Integer, default=1000)
    reorder_point = db.Column(db.Integer)
    unit_cost = db.Column(db.Numeric(10, 2))
    selling_price = db.Column(db.Numeric(10, 2))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    requires_prescription = db.Column(db.Boolean, default=False)
    category_id = db.Column(db.Integer)
    location = db.Column(db.String(100))
    supplier = db.Column(db.String(100))
    supplier_contact = db.Column(db.String(100))
    status = db.Column(db.String(20))
    is_controlled = db.Column(db.Boolean, default=False)
    shelf_life = db.Column(db.Integer)
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor del item médico"""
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
            'item_code': self.item_code,
            'name': self.name,
            'description': self.description,
            'subcategory': self.subcategory,
            'unit': self.unit,
            'presentation': self.presentation,
            'concentration': self.concentration,
            'current_stock': self.current_stock,
            'minimum_stock': self.minimum_stock,
            'maximum_stock': self.maximum_stock,
            'reorder_point': self.reorder_point,
            'unit_cost': float(self.unit_cost) if self.unit_cost else 0.0,
            'selling_price': float(self.selling_price) if self.selling_price else 0.0,
            'is_active': self.is_active,
            'requires_prescription': self.requires_prescription,
            'category_id': self.category_id,
            'location': self.location,
            'supplier': self.supplier,
            'supplier_contact': self.supplier_contact,
            'status': self.status,
            'is_controlled': self.is_controlled,
            'shelf_life': self.shelf_life,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
    
    # Alejandro Duque - 01/12/2026
    def get_current_stock(self):
        """Obtener el stock actual desde las existencias por ubicación."""
        return self.get_stock_by_location()['total_stock']
    
    def is_out_of_stock(self):
        """Verificar si el item está sin stock"""
        return self.get_current_stock() == 0
    
    def is_low_stock(self):
        """Verificar si el item tiene stock bajo (menor o igual al mínimo)"""
        return self.get_current_stock() <= self.minimum_stock
    
    def __repr__(self):
        return f'<MedicalItem {self.name}>'

class EmergencyBag(TextNormalizationMixin, db.Model):
    """
    Modelo de Bolsa de Emergencia
    """
    
    __tablename__ = 'emergency_bags'
    
    id = db.Column(db.Integer, primary_key=True)
    bag_code = db.Column(db.String(20))
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    bag_type = db.Column(db.String(50))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    current_location = db.Column(db.String(100))
    assigned_to = db.Column(db.Integer, db.ForeignKey('employees.id'))
    status = db.Column(db.String(20))
    is_occupied = db.Column(db.Boolean, default=False, nullable=False)
    responsible_person = db.Column(db.String(100))
    last_review_date = db.Column(db.Date)
    next_review_date = db.Column(db.Date)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __init__(self, **kwargs):
        """Constructor de la bolsa de emergencia"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    @classmethod
    def get_next_bag_code(cls):
        """Generar el siguiente código de bolsa de emergencia"""
        from extensions import db
        
        # Buscar todos los códigos que empiecen con BAG
        bag_codes = cls.query.filter(
            cls.bag_code.like('BAG%')
        ).order_by(cls.bag_code.desc()).all()
        
        if bag_codes:
            # Encontrar el número más alto
            max_number = 0
            for bag in bag_codes:
                if bag.bag_code:
                    try:
                        # Extraer el número del código (ej: "BAG001" -> 1)
                        number = int(bag.bag_code.replace('BAG', ''))
                        max_number = max(max_number, number)
                    except (ValueError, AttributeError):
                        continue
            
            next_number = max_number + 1
        else:
            next_number = 1
        
        return f"BAG{next_number:03d}"
    
    def is_available(self):
        """Verificar si la maleta está disponible usando el campo is_occupied"""
        return not self.is_occupied
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'bag_code': self.bag_code,
            'name': self.name,
            'description': self.description,
            'bag_type': self.bag_type,
            'is_active': self.is_active,
            'current_location': self.current_location,
            'assigned_to': self.assigned_to,
            'status': self.status,
            'is_occupied': self.is_occupied,
            'responsible_person': self.responsible_person,
            'last_review_date': self.last_review_date.isoformat() if self.last_review_date else None,
            'next_review_date': self.next_review_date.isoformat() if self.next_review_date else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'is_available': self.is_available()
        }
    
    @staticmethod
    def sync_all_bags_with_location_stocks():
        """Sincroniza todas las maletas con sus respectivos LocationStock"""
        from models.location import LocationStock
        
        # Mapeo de ubicaciones a maletas (por ahora solo ubicación 4 = maleta 17)
        location_to_bag_mapping = {
            4: 17  # CAJA DE HOSPITALIZACIÓN #1 -> Maleta 17
        }
        
        for location_id, bag_id in location_to_bag_mapping.items():
            # Obtener todos los productos con stock en esta ubicación
            location_stocks = LocationStock.query.filter_by(
                location_id=location_id
            ).all()
            
            for location_stock in location_stocks:
                if location_stock.current_stock > 0:
                    # Verificar si ya existe el producto en la maleta
                    existing_item = EmergencyBagItem.query.filter_by(
                        emergency_bag_id=bag_id,
                        inventory_item_id=location_stock.inventory_item_id
                    ).first()
                    
                    if existing_item:
                        existing_item.quantity = location_stock.current_stock
                        existing_item.notes = f"Sincronizado automáticamente - Stock: {location_stock.current_stock} unidades"
                    else:
                        bag_item = EmergencyBagItem(
                            emergency_bag_id=bag_id,
                            inventory_item_id=location_stock.inventory_item_id,
                            quantity=location_stock.current_stock,
                            batch_number=_normalize_batch_upper(location_stock.batch_number),
                            required=True,
                            notes=f"Sincronizado automáticamente - Stock: {location_stock.current_stock} unidades"
                        )
                        db.session.add(bag_item)
        
        db.session.commit()
    
    def __repr__(self):
        return f'<EmergencyBag {self.name}>'

class EmergencyBagItem(db.Model):
    """
    Modelo de Item de Bolsa de Emergencia
    """
    
    __tablename__ = 'emergency_bag_items'
    
    id = db.Column(db.Integer, primary_key=True)
    emergency_bag_id = db.Column(db.Integer, db.ForeignKey('emergency_bags.id'), nullable=False)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey('inventory_items.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    # batch_number: Para consumibles = número de lote, Para equipos = número de serie
    batch_number = db.Column(db.String(50))
    manufacturer = db.Column(db.String(100), nullable=True)  # Fabricante (doble validación con lote)
    required = db.Column(db.Boolean, default=True, nullable=False)
    notes = db.Column(db.Text)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    emergency_bag = db.relationship('EmergencyBag', backref='items')
    inventory_item = db.relationship('InventoryItem', backref='emergency_bag_items')
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'emergency_bag_id': self.emergency_bag_id,
            'inventory_item_id': self.inventory_item_id,
            'quantity': self.quantity,
            'batch_number': self.batch_number,  # Lote para consumibles, número de serie para equipos
            'manufacturer': self.manufacturer,
            'required': self.required,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'inventory_item_name': self.inventory_item.name if self.inventory_item else None,
            'emergency_bag_name': self.emergency_bag.name if self.emergency_bag else None
        }

    @staticmethod
    def normalize_batch_for_compare(batch_val):
        """Normalizar lote para comparación (case-insensitive, Sin lote = None)."""
        if batch_val is None:
            return None
        s = (str(batch_val).strip() if batch_val else '').strip()
        if not s or s.lower() in ('sin lote', 'null', 'undefined', 'none'):
            return None
        return s.upper()

    @classmethod
    def filter_matching_batch_items(cls, bag_items, inventory_item_id, normalized_batch):
        """Filtrar registros de maleta por item y lote (puede haber duplicados)."""
        return [
            bi for bi in bag_items
            if bi.inventory_item_id == inventory_item_id
            and cls.normalize_batch_for_compare(bi.batch_number) == normalized_batch
        ]

    @classmethod
    def get_available_quantity_for_batch(cls, bag_items, inventory_item_id, normalized_batch):
        """Stock total disponible sumando todos los registros del mismo item/lote."""
        matching = cls.filter_matching_batch_items(bag_items, inventory_item_id, normalized_batch)
        return sum(bi.quantity for bi in matching if bi.quantity > 0)

    @classmethod
    def find_primary_bag_item_for_batch(cls, bag_items, inventory_item_id, normalized_batch):
        """Primer registro con stock (FIFO) para referencia en hospitalización."""
        matching = cls.filter_matching_batch_items(bag_items, inventory_item_id, normalized_batch)
        with_stock = sorted(
            [bi for bi in matching if bi.quantity > 0],
            key=lambda x: x.created_at or datetime.utcnow()
        )
        return with_stock[0] if with_stock else None

    @classmethod
    def deduct_quantity_for_batch(cls, bag_items, inventory_item_id, normalized_batch, quantity, note_suffix=None):
        """
        Descontar cantidad usando FIFO entre registros con stock > 0 del mismo item/lote.
        Retorna (success, primary_bag_item_id, error_message).
        """
        matching = cls.filter_matching_batch_items(bag_items, inventory_item_id, normalized_batch)
        matching_with_stock = sorted(
            [bi for bi in matching if bi.quantity > 0],
            key=lambda x: x.created_at or datetime.utcnow()
        )
        available = sum(bi.quantity for bi in matching_with_stock)
        if available < quantity:
            return False, None, f'Stock insuficiente. Disponible: {available}, Solicitado: {quantity}'

        remaining = int(quantity) if quantity == int(quantity) else quantity
        primary_id = None
        for bi in matching_with_stock:
            if remaining <= 0:
                break
            if primary_id is None:
                primary_id = bi.id
            deduct = min(bi.quantity, remaining)
            bi.quantity -= deduct
            remaining -= deduct
            if note_suffix:
                bi.notes = f"{bi.notes}\n{note_suffix}".strip() if bi.notes else note_suffix

        return True, primary_id, None

    @classmethod
    def find_existing_in_query(cls, query):
        """Buscar registro existente en maleta; preferir el que tiene stock."""
        items = query.all()
        if not items:
            return None
        with_stock = [i for i in items if i.quantity > 0]
        if with_stock:
            return sorted(with_stock, key=lambda x: x.created_at or datetime.utcnow())[0]
        return sorted(items, key=lambda x: x.id)[0]
    
    @classmethod
    def deduct_stock_for_hospitalization(cls, hospitalization_id, inventory_item_id, quantity_requested, batch_number=None, manufacturer=None):
        """
        Descontar stock de la maleta cuando se agrega a una hospitalización.
        Usa emergency_bag_items; comparación por lote y opcionalmente por fabricante (doble validación).
        """
        from models.hospitalization import Hospitalization
        from extensions import db
        from sqlalchemy import func, or_
        
        try:
            normalized_batch = None
            if batch_number and str(batch_number).strip():
                nb = str(batch_number).strip().upper()
                if nb not in ('', 'SIN_LOTE', 'SIN LOTE'):
                    normalized_batch = nb
            normalized_manufacturer = _normalize_manufacturer_upper(manufacturer) if manufacturer is not None else None
            
            hospitalization = Hospitalization.query.get(hospitalization_id)
            if not hospitalization or not hospitalization.medical_kit_id:
                return {
                    'success': False,
                    'message': 'No hay maleta asignada a esta hospitalización'
                }
            
            # Buscar items en la maleta (emergency_bag_items) - comparación case-insensitive por lote
            query = cls.query.filter(
                cls.emergency_bag_id == hospitalization.medical_kit_id,
                cls.inventory_item_id == inventory_item_id
            )
            if normalized_batch:
                query = query.filter(func.upper(cls.batch_number) == normalized_batch)
            
            bag_items = query.all()
            bag_items_with_stock = [item for item in bag_items if item.quantity > 0]
            
            if not bag_items_with_stock:
                return {
                    'success': False,
                    'message': f'El producto no está disponible en la maleta asignada'
                }
            
            # Calcular stock total disponible (solo registros con cantidad > 0)
            total_available = sum(item.quantity for item in bag_items_with_stock)
            
            if total_available < quantity_requested:
                return {
                    'success': False,
                    'message': f'Stock insuficiente. Disponible: {total_available}, Solicitado: {quantity_requested}'
                }
            
            # Aplicar descuento usando FIFO (First In, First Out)
            quantity_to_deduct = quantity_requested
            
            for bag_item in sorted(bag_items_with_stock, key=lambda x: x.created_at or datetime.utcnow()):
                if quantity_to_deduct <= 0:
                    break
                if bag_item.quantity <= 0:
                    continue
                
                if bag_item.quantity <= quantity_to_deduct:
                    # Este item se agota completamente
                    quantity_to_deduct -= bag_item.quantity
                    bag_item.quantity = 0
                    # No eliminar el registro, solo poner cantidad en 0 para mantener historial
                    bag_item.notes = f"Agotado por hospitalización {hospitalization_id} - {bag_item.notes or ''}"
                else:
                    # Este item tiene suficiente stock
                    bag_item.quantity -= quantity_to_deduct
                    quantity_to_deduct = 0
                    bag_item.notes = f"Descontado {quantity_requested} para hospitalización {hospitalization_id} - {bag_item.notes or ''}"
            
            # Crear movimiento: origen = maleta (emergency_bags.id), destino = None (hospitalización)
            from models.inventory import InventoryMovement, InventoryItem
            from flask_login import current_user
            
            bag_id = hospitalization.medical_kit_id
            inventory_item = InventoryItem.query.get(inventory_item_id)
            try:
                from routes.inventory import get_batch_metadata
                batch_metadata = get_batch_metadata(inventory_item_id, normalized_batch, location_id=None)
            except ImportError:
                q = InventoryMovement.query.filter(InventoryMovement.inventory_item_id == inventory_item_id)
                if normalized_batch:
                    q = q.filter(func.upper(InventoryMovement.batch_number) == normalized_batch)
                else:
                    q = q.filter(or_(InventoryMovement.batch_number.is_(None), InventoryMovement.batch_number == ''))
                latest_movement = q.order_by(InventoryMovement.created_at.desc()).first()
                batch_metadata = {
                    'manufacturer': latest_movement.manufacturer if latest_movement else None,
                    'expiry_date': latest_movement.expiry_date if latest_movement else None,
                    'provider': latest_movement.provider if latest_movement else None,
                    'provider_contact': latest_movement.provider_contact if latest_movement else None,
                    'unit_price': latest_movement.unit_price if latest_movement else None
                }
            transfer_movement = InventoryMovement(
                inventory_item_id=inventory_item_id,
                hospitalization_id=hospitalization_id,
                movement_type='transferencia',
                quantity=quantity_requested,
                batch_number=normalized_batch,
                manufacturer=batch_metadata.get('manufacturer'),
                expiry_date=batch_metadata.get('expiry_date'),
                provider=batch_metadata.get('provider'),
                provider_contact=batch_metadata.get('provider_contact'),
                unit_price=batch_metadata.get('unit_price') or (inventory_item.sale_price if inventory_item and inventory_item.sale_price else None),
                notes=f"[TRANSFERENCIA MALETA->HOSPITALIZACIÓN] Asignado a hospitalización {hospitalization_id}",
                movement_date=get_current_local_time(),
                created_by=current_user.id if current_user and current_user.is_authenticated else 1,
                from_location_id=None,
                to_location_id=None,
                from_emergency_bag_id=bag_id,
                to_emergency_bag_id=None
            )
            db.session.add(transfer_movement)
            db.session.commit()
            
            return {
                'success': True,
                'message': f'Stock descontado exitosamente. Cantidad restante en maleta: {total_available - quantity_requested}',
                'remaining_stock': total_available - quantity_requested
            }
            
        except Exception as e:
            db.session.rollback()
            return {
                'success': False,
                'message': f'Error al descontar stock: {str(e)}'
            }
    
    # Alejandro Duque - 02/12/2026
    @classmethod
    def deduct_stock_for_medical_attention(
        cls,
        medical_attention_id,
        inventory_item_id,
        quantity_requested,
        batch_number=None,
        manufacturer=None
    ):
        """
        Descontar existencias físicas del maletín asignado
        a una atención médica.

        Valida cantidades, lotes y fabricantes.
        Registra el movimiento y actualiza el stock general.
        No ejecuta commit: la transacción es controlada
        por el proceso que invoca esta función.
        """

        from models.medical_attention import MedicalAttention
        from models.inventory import InventoryMovement, InventoryItem
        from extensions import db
        from flask_login import current_user
        from decimal import Decimal, InvalidOperation
        from sqlalchemy import func, or_
        import logging

        logger = logging.getLogger(__name__)

        NO_BATCH_VALUES = (
            '',
            'SIN_LOTE',
            'SIN LOTE',
            'NONE',
            'NULL'
        )

        try:
            # 1. Validar cantidad solicitada
            try:
                quantity = Decimal(str(quantity_requested))

                if (
                    not quantity.is_finite()
                    or quantity <= 0
                    or quantity != quantity.to_integral_value()
                ):
                    raise ValueError()

                quantity_requested = int(quantity)

            except (InvalidOperation, ValueError, TypeError):
                return {
                    'success': False,
                    'message': (
                        'La cantidad solicitada debe ser '
                        'un número entero positivo'
                    )
                }

            # 2. Obtener atención médica
            attention = MedicalAttention.query.get(
                medical_attention_id
            )

            if not attention or not attention.emergency_bag_id:
                return {
                    'success': False,
                    'message': (
                        'No hay maleta asignada a esta atención médica'
                    )
                }

            bag_id = attention.emergency_bag_id

            # 3. Bloquear primero el producto general
            inventory_item = (
                InventoryItem.query
                .filter_by(id=inventory_item_id)
                .populate_existing()
                .with_for_update()
                .first()
            )

            if not inventory_item:
                return {
                    'success': False,
                    'message': 'El producto no existe en el inventario'
                }

            # 4. Normalizar lote y fabricante
            normalized_batch = None

            if batch_number is not None:
                nb = str(batch_number).strip().upper()

                if nb not in NO_BATCH_VALUES:
                    normalized_batch = nb

            normalized_manufacturer = (
                _normalize_manufacturer_upper(manufacturer)
                if manufacturer is not None
                else None
            )

            # 5. Buscar existencias físicas del maletín
            query = cls.query.filter(
                cls.emergency_bag_id == bag_id,
                cls.inventory_item_id == inventory_item_id,
                cls.quantity > 0
            )

            # Filtrar por lote
            if normalized_batch:
                query = query.filter(
                    func.upper(func.trim(cls.batch_number))
                    == normalized_batch
                )

            elif batch_number is not None:
                query = query.filter(
                    or_(
                        cls.batch_number.is_(None),
                        func.upper(
                            func.trim(cls.batch_number)
                        ).in_(NO_BATCH_VALUES)
                    )
                )

            # Filtrar por fabricante
            if manufacturer is not None:
                if normalized_manufacturer:
                    query = query.filter(
                        func.upper(func.trim(cls.manufacturer))
                        == normalized_manufacturer
                    )
                else:
                    query = query.filter(
                        or_(
                            cls.manufacturer.is_(None),
                            func.trim(cls.manufacturer) == ''
                        )
                    )

            # 6. Bloquear existencias del maletín
            bag_items = (
                query
                .order_by(cls.id.asc())
                .populate_existing()
                .with_for_update()
                .all()
            )

            if not bag_items:
                return {
                    'success': False,
                    'message': (
                        f'El producto "{inventory_item.name}" '
                        'no tiene existencias disponibles en la '
                        'maleta para el lote y fabricante solicitados'
                    )
                }

            # 7. Validar fabricantes disponibles
            manufacturers = {
                (item.manufacturer or '').strip().upper()
                for item in bag_items
            }

            if len(manufacturers) > 1:
                return {
                    'success': False,
                    'message': (
                        'Existen varios fabricantes disponibles. '
                        'Debe especificar el fabricante.'
                    )
                }

            # 8. Validar lotes disponibles
            available_batches = set()

            for item in bag_items:
                lot = (item.batch_number or '').strip().upper()

                if lot in NO_BATCH_VALUES:
                    lot = None

                available_batches.add(lot)

            if len(available_batches) > 1:
                return {
                    'success': False,
                    'message': (
                        'Existen varios lotes disponibles. '
                        'Debe especificar el lote.'
                    )
                }

            # Obtener lote y fabricante reales del maletín
            normalized_batch = next(iter(available_batches))

            normalized_manufacturer = (
                next(iter(manufacturers)) or None
            )

            # 9. Validar existencias disponibles
            total_available = sum(
                item.quantity for item in bag_items
            )

            if total_available < quantity_requested:
                return {
                    'success': False,
                    'message': (
                        f'Stock insuficiente. '
                        f'Disponible: {total_available}, '
                        f'Solicitado: {quantity_requested}'
                    )
                }

            # 10. Obtener stock general antes del consumo
            stock_before = inventory_item.get_current_stock()

            # 11. Obtener metadatos del lote y fabricante
            try:
                from routes.inventory import get_batch_metadata

            except ImportError:
                get_batch_metadata = None

            if get_batch_metadata is not None:
                batch_metadata = get_batch_metadata(
                    inventory_item_id,
                    normalized_batch,
                    location_id=None,
                    manufacturer=normalized_manufacturer or ''
                )

            else:
                q = InventoryMovement.query.filter(
                    InventoryMovement.inventory_item_id
                    == inventory_item_id,
                    InventoryMovement.movement_type.in_(
                        ['ingreso', 'entrada']
                    )
                )

                if normalized_batch:
                    q = q.filter(
                        func.upper(
                            func.trim(InventoryMovement.batch_number)
                        ) == normalized_batch
                    )

                else:
                    q = q.filter(
                        or_(
                            InventoryMovement.batch_number.is_(None),
                            func.upper(
                                func.trim(
                                    InventoryMovement.batch_number
                                )
                            ).in_(NO_BATCH_VALUES)
                        )
                    )

                if normalized_manufacturer:
                    q = q.filter(
                        func.upper(
                            func.trim(InventoryMovement.manufacturer)
                        ) == normalized_manufacturer
                    )

                else:
                    q = q.filter(
                        or_(
                            InventoryMovement.manufacturer.is_(None),
                            func.trim(
                                InventoryMovement.manufacturer
                            ) == ''
                        )
                    )

                latest_movement = (
                    q.order_by(
                        InventoryMovement.movement_date.desc(),
                        InventoryMovement.created_at.desc(),
                        InventoryMovement.id.desc()
                    )
                    .first()
                )

                batch_metadata = {
                    'manufacturer': (
                        latest_movement.manufacturer
                        if latest_movement else None
                    ),
                    'expiry_date': (
                        latest_movement.expiry_date
                        if latest_movement else None
                    ),
                    'provider': (
                        latest_movement.provider
                        if latest_movement else None
                    ),
                    'provider_contact': (
                        latest_movement.provider_contact
                        if latest_movement else None
                    ),
                    'unit_price': (
                        latest_movement.unit_price
                        if latest_movement else None
                    )
                }

            # 12. Descontar existencias utilizando FIFO
            quantity_to_deduct = quantity_requested

            sorted_bag_items = sorted(
                bag_items,
                key=lambda item: (
                    item.created_at or datetime.min,
                    item.id
                )
            )

            for bag_item in sorted_bag_items:

                if quantity_to_deduct <= 0:
                    break

                deducted_quantity = min(
                    bag_item.quantity,
                    quantity_to_deduct
                )

                bag_item.quantity -= deducted_quantity
                quantity_to_deduct -= deducted_quantity

                bag_item.updated_at = get_current_local_time()

                bag_item.notes = (
                    f"Descontado {deducted_quantity} "
                    f"para atención médica {medical_attention_id} "
                    f"- {bag_item.notes or ''}"
                )

                # No eliminar registros con cantidad cero.
                # Se conservan para mantener la trazabilidad.

            # Verificar que se descontó la cantidad completa
            if quantity_to_deduct != 0:
                raise ValueError(
                    'No se pudo descontar la cantidad completa'
                )

            # 13. Determinar precio unitario
            unit_price = batch_metadata.get('unit_price')

            if unit_price is None:
                unit_price = inventory_item.sale_price

            # 14. Registrar movimiento de consumo
            transfer_movement = InventoryMovement(
                inventory_item_id=inventory_item_id,
                medical_attention_id=medical_attention_id,
                movement_type='transferencia',
                quantity=quantity_requested,
                stock_before=stock_before,
                batch_number=normalized_batch,
                manufacturer=normalized_manufacturer,
                expiry_date=batch_metadata.get('expiry_date'),
                provider=batch_metadata.get('provider'),
                provider_contact=batch_metadata.get(
                    'provider_contact'
                ),
                unit_price=unit_price,
                notes=(
                    f"[TRANSFERENCIA MALETA->ATENCIÓN] "
                    f"Asignado a atención médica "
                    f"{medical_attention_id}"
                ),
                movement_date=get_current_local_time(),
                created_by=(
                    current_user.id
                    if current_user
                    and current_user.is_authenticated
                    else 1
                ),
                from_location_id=None,
                to_location_id=None,
                from_emergency_bag_id=bag_id,
                to_emergency_bag_id=None
            )

            db.session.add(transfer_movement)
            db.session.flush()

            # 15. Actualizar stock general desde existencias físicas
            InventoryMovement.update_item_stock(
                inventory_item_id
            )

            db.session.flush()

            remaining_stock = (
                total_available - quantity_requested
            )

            logger.info(
                f"Stock descontado exitosamente. "
                f"Producto: {inventory_item_id}, "
                f"Maleta: {bag_id}, "
                f"Cantidad: {quantity_requested}, "
                f"Restante: {remaining_stock}"
            )

            # Alejandro Duque - 02/12/2026
            return {
                'success': True,
                'message': (
                    'Stock descontado exitosamente. '
                    f'Cantidad restante en maleta: {remaining_stock}'
                ),
                'remaining_stock': remaining_stock,
                'movement_id': transfer_movement.id,
                'batch_number': normalized_batch,
                'manufacturer': normalized_manufacturer,
                'emergency_bag_id': bag_id
            }

        except Exception as e:
            db.session.rollback()

            logger.error(
                f"Error al descontar stock: {str(e)}",
                exc_info=True
            )

            return {
                'success': False,
                'message': f'Error al descontar stock: {str(e)}'
            }
    
    @classmethod
    def return_stock_for_hospitalization(cls, hospitalization_id, inventory_item_id, quantity_to_return, batch_number=None, manufacturer=None):
        """
        Devolver stock a la maleta cuando se elimina de una hospitalización.
        Usa emergency_bag_items; comparación por lote y opcionalmente por fabricante.
        """
        from models.hospitalization import Hospitalization
        from extensions import db
        from sqlalchemy import func
        
        try:
            normalized_batch = None
            if batch_number and str(batch_number).strip():
                nb = str(batch_number).strip().upper()
                if nb not in ('', 'SIN_LOTE', 'SIN LOTE'):
                    normalized_batch = nb
            normalized_manufacturer = _normalize_manufacturer_upper(manufacturer) if manufacturer is not None else None
            
            hospitalization = Hospitalization.query.get(hospitalization_id)
            if not hospitalization or not hospitalization.medical_kit_id:
                return {
                    'success': False,
                    'message': 'No hay maleta asignada a esta hospitalización'
                }
            
            query = cls.query.filter(
                cls.emergency_bag_id == hospitalization.medical_kit_id,
                cls.inventory_item_id == inventory_item_id
            )
            if normalized_batch:
                query = query.filter(func.upper(cls.batch_number) == normalized_batch)
            # Alejandro Duque - 01/12/2026
            if manufacturer is not None:
                if normalized_manufacturer:
                    query = query.filter(
                        func.upper(func.trim(cls.manufacturer)) == normalized_manufacturer
                    )
                else:
                    from sqlalchemy import or_

                    query = query.filter(
                        or_(
                            cls.manufacturer.is_(None),
                            func.trim(cls.manufacturer) == ''
                        )
                    )
            
            bag_items = query.all()
            
            if not bag_items:
                return {
                    'success': False,
                    'message': f'No se encontró el producto en la maleta asignada'
                }
            
            # Devolver stock usando LIFO (Last In, First Out) - devolver a los items más recientes primero
            quantity_to_return_remaining = quantity_to_return
            
            for bag_item in sorted(bag_items, key=lambda x: x.created_at, reverse=True):
                if quantity_to_return_remaining <= 0:
                    break
                
                # Calcular cuánto podemos devolver a este item
                max_returnable = quantity_to_return_remaining
                
                # Devolver el stock
                bag_item.quantity += max_returnable
                quantity_to_return_remaining -= max_returnable
                
                # Actualizar notas
                bag_item.notes = f"Devolución de {max_returnable} desde hospitalización {hospitalization_id} - {bag_item.notes or ''}"
            
            db.session.commit()
            
            return {
                'success': True,
                'message': f'Stock devuelto exitosamente. Cantidad devuelta: {quantity_to_return}',
                'returned_quantity': quantity_to_return
            }
            
        except Exception as e:
            db.session.rollback()
            return {
                'success': False,
                'message': f'Error al devolver stock: {str(e)}'
            }
    
    def __repr__(self):
        return f'<EmergencyBagItem {self.id}: {self.inventory_item.name if self.inventory_item else "Sin item"}>'

# Configurar normalización de texto
setup_text_normalization(InventoryItem)
setup_text_normalization(MedicalItem)
setup_text_normalization(EmergencyBag)