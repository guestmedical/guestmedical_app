"""
Utilidades para el manejo de inventario con sistema de ubicaciones
Gestiona transferencias entre bodega, maletas y cajas
"""

from extensions import db
from models.inventory import InventoryItem, InventoryMovement
from models.location import Location, LocationStock
from datetime import datetime

class InventoryManager:
    """Gestor de inventario con sistema de ubicaciones"""
    
    @staticmethod
    def get_stock_in_location(inventory_item_id, location_id):
        """Obtener el stock de un item en una ubicación específica"""
        stock = LocationStock.query.filter_by(
            inventory_item_id=inventory_item_id,
            location_id=location_id
        ).first()
        
        return stock.current_stock if stock else 0
    
    @staticmethod
    def get_available_stock_in_location(inventory_item_id, location_id):
        """Obtener el stock disponible (sin reservas) de un item en una ubicación"""
        # Por ahora es igual al stock actual, pero se puede expandir para manejar reservas
        return InventoryManager.get_stock_in_location(inventory_item_id, location_id)
    
    @staticmethod
    def transfer_stock(inventory_item_id, from_location_id, to_location_id, quantity, created_by, notes=None):
        """
        Transferir stock entre ubicaciones
        
        Args:
            inventory_item_id: ID del item de inventario
            from_location_id: ID de la ubicación origen
            to_location_id: ID de la ubicación destino
            quantity: Cantidad a transferir
            created_by: ID del empleado que hace la transferencia
            notes: Notas adicionales
            
        Returns:
            bool: True si la transferencia fue exitosa, False si no hay stock suficiente
        """
        
        # Verificar que hay stock suficiente en la ubicación origen
        available_stock = InventoryManager.get_available_stock_in_location(inventory_item_id, from_location_id)
        if available_stock < quantity:
            return False
        
        # Verificar que las ubicaciones existen y son válidas
        from_location = Location.query.get(from_location_id)
        to_location = Location.query.get(to_location_id)
        
        if not from_location or not to_location:
            return False
        
        # Verificar que la ubicación destino puede recibir transferencias
        if not to_location.can_receive_transfers():
            return False
        
        try:
            # Crear el movimiento de inventario
            movement = InventoryMovement(
                movement_code=InventoryManager._generate_movement_code(),
                inventory_item_id=inventory_item_id,
                movement_type='transferencia',
                quantity=quantity,
                from_location_id=from_location_id,
                to_location_id=to_location_id,
                notes=notes or f"Transferencia de {from_location.name} a {to_location.name}",
                created_by=created_by
            )
            db.session.add(movement)
            
            # Actualizar stock en ubicación origen
            from_stock = LocationStock.query.filter_by(
                location_id=from_location_id,
                inventory_item_id=inventory_item_id
            ).first()
            
            if from_stock:
                from_stock.current_stock -= quantity
                if from_stock.current_stock < 0:
                    from_stock.current_stock = 0
            
            # Actualizar o crear stock en ubicación destino
            to_stock = LocationStock.query.filter_by(
                location_id=to_location_id,
                inventory_item_id=inventory_item_id
            ).first()
            
            if to_stock:
                to_stock.current_stock += quantity
            else:
                # Crear nuevo registro de stock para la ubicación destino
                to_stock = LocationStock(
                    location_id=to_location_id,
                    inventory_item_id=inventory_item_id,
                    current_stock=quantity,
                    minimum_stock=0,
                    maximum_stock=1000
                )
                db.session.add(to_stock)
            
            db.session.commit()
            return True
            
        except Exception as e:
            db.session.rollback()
            print(f"Error en transferencia: {str(e)}")
            return False
    
    @staticmethod
    def consume_stock_from_location(inventory_item_id, location_id, quantity, medical_attention_id=None, hospitalization_id=None, created_by=None, notes=None):
        """
        Consumir stock de una ubicación específica (para atenciones médicas o hospitalizaciones)
        
        Args:
            inventory_item_id: ID del item de inventario
            location_id: ID de la ubicación
            quantity: Cantidad a consumir
            medical_attention_id: ID de la atención médica (opcional)
            hospitalization_id: ID de la hospitalización (opcional)
            created_by: ID del empleado
            notes: Notas adicionales
            
        Returns:
            bool: True si el consumo fue exitoso, False si no hay stock suficiente
        """
        
        # Verificar que hay stock suficiente
        available_stock = InventoryManager.get_available_stock_in_location(inventory_item_id, location_id)
        if available_stock < quantity:
            return False
        
        # Verificar que la ubicación puede consumir inventario
        location = Location.query.get(location_id)
        if not location or not location.can_consume_inventory():
            return False
        
        try:
            # Crear el movimiento de inventario
            movement = InventoryMovement(
                movement_code=InventoryManager._generate_movement_code(),
                inventory_item_id=inventory_item_id,
                medical_attention_id=medical_attention_id,
                hospitalization_id=hospitalization_id,
                movement_type='salida',
                quantity=quantity,
                from_location_id=location_id,
                notes=notes or f"Consumo desde {location.name}",
                created_by=created_by
            )
            db.session.add(movement)
            
            # Actualizar stock en la ubicación
            stock = LocationStock.query.filter_by(
                location_id=location_id,
                inventory_item_id=inventory_item_id
            ).first()
            
            if stock:
                stock.current_stock -= quantity
                if stock.current_stock < 0:
                    stock.current_stock = 0
            
            db.session.commit()
            return True
            
        except Exception as e:
            db.session.rollback()
            print(f"Error en consumo: {str(e)}")
            return False
    
    @staticmethod
    def add_stock_to_warehouse(inventory_item_id, quantity, unit_price=None, batch_number=None, 
                              expiry_date=None, provider=None, created_by=None, notes=None):
        """
        Agregar stock a la bodega (entrada de inventario)
        
        Args:
            inventory_item_id: ID del item de inventario
            quantity: Cantidad a agregar
            unit_price: Precio unitario
            batch_number: Número de lote
            expiry_date: Fecha de vencimiento
            provider: Proveedor
            created_by: ID del empleado
            notes: Notas adicionales
            
        Returns:
            bool: True si la entrada fue exitosa
        """
        
        # Buscar la bodega principal
        warehouse = Location.query.filter_by(location_type='bodega').first()
        if not warehouse:
            return False
        
        try:
            # Crear el movimiento de inventario
            movement = InventoryMovement(
                movement_code=InventoryManager._generate_movement_code(),
                inventory_item_id=inventory_item_id,
                movement_type='entrada',
                quantity=quantity,
                unit_price=unit_price,
                batch_number=batch_number,
                expiry_date=expiry_date,
                provider=provider,
                to_location_id=warehouse.id,
                notes=notes or f"Entrada a bodega",
                created_by=created_by
            )
            db.session.add(movement)
            
            # Actualizar o crear stock en la bodega
            stock = LocationStock.query.filter_by(
                location_id=warehouse.id,
                inventory_item_id=inventory_item_id
            ).first()
            
            if stock:
                stock.current_stock += quantity
            else:
                # Crear nuevo registro de stock para la bodega
                stock = LocationStock(
                    location_id=warehouse.id,
                    inventory_item_id=inventory_item_id,
                    current_stock=quantity,
                    minimum_stock=0,
                    maximum_stock=1000
                )
                db.session.add(stock)
            
            db.session.commit()
            return True
            
        except Exception as e:
            db.session.rollback()
            print(f"Error en entrada de stock: {str(e)}")
            return False
    
    @staticmethod
    def get_items_available_in_location(location_id, search_term=None):
        """
        Obtener items disponibles en una ubicación específica
        
        Args:
            location_id: ID de la ubicación
            search_term: Término de búsqueda (opcional)
            
        Returns:
            Query con los items disponibles
        """
        
        query = db.session.query(InventoryItem, LocationStock).join(
            LocationStock, 
            InventoryItem.id == LocationStock.inventory_item_id
        ).filter(
            LocationStock.location_id == location_id,
            LocationStock.current_stock > 0,
            InventoryItem.is_active == True
        )
        
        if search_term:
            query = query.filter(
                db.or_(
                    InventoryItem.name.contains(search_term),
                    InventoryItem.description.contains(search_term),
                    InventoryItem.item_code.contains(search_term)
                )
            )
        
        return query.order_by(InventoryItem.name)
    
    @staticmethod
    def get_locations_for_transfer(inventory_item_id):
        """
        Obtener ubicaciones que tienen stock de un item específico y pueden hacer transferencias
        
        Args:
            inventory_item_id: ID del item de inventario
            
        Returns:
            Lista de ubicaciones con stock disponible
        """
        
        return db.session.query(Location, LocationStock).join(
            LocationStock,
            Location.id == LocationStock.location_id
        ).filter(
            LocationStock.inventory_item_id == inventory_item_id,
            LocationStock.current_stock > 0,
            Location.can_receive_transfers() == True,
            Location.is_active == True
        ).all()
    
    @staticmethod
    def _generate_movement_code():
        """Generar código único para movimientos de inventario"""
        import random
        import string
        
        timestamp = datetime.now().strftime("%m%d%H%M")
        random_suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=3))
        return f"MOV{timestamp}{random_suffix}"
    
    @staticmethod
    def get_stock_summary_by_location():
        """
        Obtener resumen de stock por ubicación
        
        Returns:
            Lista de diccionarios con resumen por ubicación
        """
        
        summary = []
        
        locations = Location.query.filter_by(is_active=True).all()
        
        for location in locations:
            total_items = LocationStock.query.filter_by(location_id=location.id).count()
            items_with_stock = LocationStock.query.filter(
                LocationStock.location_id == location.id,
                LocationStock.current_stock > 0
            ).count()
            
            low_stock_items = db.session.query(LocationStock).join(
                InventoryItem, LocationStock.inventory_item_id == InventoryItem.id
            ).filter(
                LocationStock.location_id == location.id,
                LocationStock.current_stock <= LocationStock.minimum_stock,
                InventoryItem.is_active == True
            ).count()
            
            summary.append({
                'location': location,
                'total_items': total_items,
                'items_with_stock': items_with_stock,
                'low_stock_items': low_stock_items,
                'status': 'low_stock' if low_stock_items > 0 else 'normal'
            })
        
        return summary
