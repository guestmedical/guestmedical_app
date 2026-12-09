# Alejandro Duque - 08/12/2026

import json

from flask import request, has_request_context
from flask_login import current_user
from extensions import db
from models.audit_log import AuditLog


def register_audit(
    module,
    table_name,
    record_id,
    action,
    description=None,
    old_values=None,
    new_values=None
):
    """Registrar una operación en la auditoría general."""

    if not current_user.is_authenticated:
        raise PermissionError(
            'Se requiere un usuario autenticado para registrar auditoría.'
        )

    if record_id is None:
        raise ValueError(
            'El identificador del registro es obligatorio.'
        )

    audit = AuditLog(
        module=module.strip().upper(),
        table_name=table_name.strip(),
        record_id=str(record_id),
        action=action.strip().upper(),
        description=description,
        old_values=(
            json.loads(json.dumps(old_values, default=str))
            if old_values is not None else None
        ),
        new_values=(
            json.loads(json.dumps(new_values, default=str))
            if new_values is not None else None
        ),
        created_by=current_user.id,
        ip_address=(
            request.remote_addr
            if has_request_context() else None
        )
    )

    db.session.add(audit)

    return audit