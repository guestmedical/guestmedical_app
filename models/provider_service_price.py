from datetime import datetime
from extensions import db


class ProviderServicePrice(db.Model):
    __tablename__ = 'provider_service_prices'

    id = db.Column(db.Integer, primary_key=True)

    service_id = db.Column(
        db.Integer,
        db.ForeignKey('services.id'),
        nullable=False
    )

    service_category_id = db.Column(
        db.Integer,
        db.ForeignKey('service_categories.id'),
        nullable=False
    )

    role_id = db.Column(
        db.Integer,
        db.ForeignKey('roles.id'),
        nullable=False
    )

    nivel = db.Column(db.Integer, nullable=False, default=1)

    patient_type = db.Column(
        db.Enum('TODOS', 'NACIONAL', 'EXTRANJERO'),
        nullable=False,
        default='TODOS',
        server_default='TODOS'
    )

    price = db.Column(db.Numeric(10, 2), nullable=True)
    first_hour_price = db.Column(db.Numeric(10, 2), nullable=True)
    additional_hour_price = db.Column(db.Numeric(10, 2), nullable=True)

    initial_hours = db.Column(db.Integer, nullable=False, default=1)

    is_active = db.Column(db.Boolean, nullable=False, default=True)

    created_by = db.Column(
        db.Integer,
        db.ForeignKey('employees.id'),
        nullable=False
    )

    updated_by = db.Column(
        db.Integer,
        db.ForeignKey('employees.id'),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )

    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

    # Relaciones
    service = db.relationship('Service')
    service_category = db.relationship('ServiceCategory')
    role = db.relationship('Role')

    creator = db.relationship(
        'Employee',
        foreign_keys=[created_by]
    )

    updater = db.relationship(
        'Employee',
        foreign_keys=[updated_by]
    )

    __table_args__ = (
        db.UniqueConstraint(
            'service_id',
            'service_category_id',
            'role_id',
            'nivel',
            'patient_type',
            name='uq_provider_service_price_type'
        ),
    )