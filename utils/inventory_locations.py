"""
Helper para ubicaciones de inventario: una Location por maleta (emergency_bag).
Solo usamos from_location_id y to_location_id: bodega = 1, maletas = id de la Location de esa maleta.
La tabla locations tiene una fila por maleta (creada automáticamente desde emergency_bags).
"""

from extensions import db


def get_or_create_location_for_bag(bag, created_by=1):
    """
    Obtiene o crea la Location asociada a esta maleta (EmergencyBag).
    Así en from_location_id/to_location_id usamos: bodega = 1, maletas = este location.id.
    La tabla emergency_bags no tiene location_id; buscamos/creamos por nombre.
    """
    from models.location import Location
    loc = Location.query.filter(
        Location.location_type == 'MALETA_EMERGENCIA',
        Location.name == bag.name
    ).first()
    if loc:
        return loc
    location_code = Location.get_next_location_code('maleta_emergencia')
    new_loc = Location(
        location_code=location_code,
        name=bag.name,
        location_type='MALETA_EMERGENCIA',
        is_active=True,
        created_by=created_by
    )
    db.session.add(new_loc)
    db.session.flush()
    return new_loc
