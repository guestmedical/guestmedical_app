"""
Generación atómica de códigos de movimiento (MOV00001, MOV00002, ...).
Usa GET_LOCK en MySQL para que dos peticiones simultáneas nunca reciban el mismo código.
Usado por ingresos, egresos manuales, egresos por aprobación de atención/hospitalización, etc.
"""

from sqlalchemy import text

# Longitud del número en movement_code (ej. 5 → MOV00001 .. MOV99999)
MOVEMENT_CODE_NUM_WIDTH = 5


def get_next_movement_codes(count):
    """
    Obtiene los siguientes `count` códigos de movimiento de forma atómica usando
    GET_LOCK en MySQL. Dos peticiones simultáneas (mismo usuario u otros) no reciben el mismo código.
    Retorna lista de strings ej. ['MOV10499', 'MOV10500'], o None si no se pudo obtener el lock
    tras intentar hasta 2 veces (evita fallar por saturación momentánea).
    """
    from extensions import db
    lock_name = 'inv_movement_code_seq'
    for attempt in range(2):
        r = db.session.execute(text("SELECT GET_LOCK(:name, 15)"), {'name': lock_name}).scalar()
        if r != 1:
            continue
        try:
            row = db.session.execute(
                text("""
                    SELECT COALESCE(MAX(CAST(SUBSTRING(movement_code, 4) AS UNSIGNED)), 0) AS m
                    FROM inventory_movements
                    WHERE movement_code LIKE 'MOV%' AND movement_code REGEXP '^MOV[0-9]+$'
                """)
            ).fetchone()
            next_num = int(row[0] or 0) + 1
            fmt = f"MOV{{:0{MOVEMENT_CODE_NUM_WIDTH}d}}"
            return [fmt.format(next_num + i) for i in range(count)]
        finally:
            db.session.execute(text("SELECT RELEASE_LOCK(:name)"), {'name': lock_name})
    return None
