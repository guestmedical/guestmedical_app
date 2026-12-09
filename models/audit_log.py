# Alejandro Duque - 08/12/2026

from extensions import db
from sqlalchemy.dialects.mysql import BIGINT


class AuditLog(db.Model):

    __tablename__ = 'audit_logs'

    id = db.Column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True
    )

    module = db.Column(db.String(100), nullable=False)
    table_name = db.Column(db.String(100), nullable=False)
    record_id = db.Column(db.String(100), nullable=False)
    action = db.Column(db.String(30), nullable=False)

    description = db.Column(db.Text, nullable=True)

    old_values = db.Column(db.JSON, nullable=True)
    new_values = db.Column(db.JSON, nullable=True)

    created_by = db.Column(
        db.Integer,
        db.ForeignKey('employees.id', ondelete='RESTRICT'),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.current_timestamp()
    )

    ip_address = db.Column(db.String(45), nullable=True)

    employee = db.relationship(
        'Employee',
        foreign_keys=[created_by]
    )

    def __repr__(self):
        return (
            f'<AuditLog {self.id} - '
            f'{self.module} - {self.action}>'
        )