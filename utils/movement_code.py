# Alejandro Duque - 03/12/2026
from sqlalchemy import text, event
from sqlalchemy.orm import Session
from extensions import db

MOVEMENT_CODE_NUM_WIDTH = 5


def get_next_movement_codes(count):
    """Generar códigos consecutivos sin confirmar transacciones."""

    if isinstance(count, bool) or not isinstance(count, int):
        raise ValueError('Cantidad de códigos inválida.')

    if count <= 0:
        return []

    # Obtener el último número registrado
    last_number = db.session.execute(
        text("""
            SELECT COALESCE(
                MAX(
                    CAST(
                        SUBSTRING(movement_code, 4)
                        AS UNSIGNED
                    )
                ),
                0
            )
            FROM inventory_movements
            WHERE movement_code REGEXP '^MOV[0-9]+$'
        """)
    ).scalar()

    # Considerar códigos reservados en la sesión actual
    reserved_number = db.session.info.get(
        'inventory_last_reserved_code',
        0
    )

    next_number = max(
        int(last_number or 0),
        reserved_number
    ) + 1

    codes = [
        f"MOV{next_number + i:0{MOVEMENT_CODE_NUM_WIDTH}d}"
        for i in range(count)
    ]

    db.session.info['inventory_last_reserved_code'] = (
        next_number + count - 1
    )

    return codes


@event.listens_for(Session, 'after_transaction_end')
def clear_inventory_reserved_codes(session, transaction):

    if transaction.parent is None:
        session.info.pop(
            'inventory_last_reserved_code',
            None
        )