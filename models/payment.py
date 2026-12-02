"""
Modelo de Gestión de Pagos para GUESTMEDICAL
Gestiona pagos a prestadores de servicio basados en atenciones médicas
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class PaymentOrder(TextNormalizationMixin, db.Model):
    """
    Modelo de Orden de Pago para prestadores de servicio
    """
    
    __tablename__ = 'payment_orders'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    payment_month = db.Column(db.Integer, nullable=False)  # 1-12 (enero-diciembre)
    payment_year = db.Column(db.Integer, nullable=False)
    
    # Información del pago
    total_amount = db.Column(db.Numeric(10, 2), default=0.0)
    attentions_count = db.Column(db.Integer, default=0)
    total_hours = db.Column(db.Numeric(5, 2), default=0.0)  # Total de horas trabajadas
    
    # Estado del pago: pendiente, calculado, aprobado, pagado, cerrado
    status = db.Column(db.String(20), default='pendiente', nullable=False)
    
    # Fechas importantes
    calculated_at = db.Column(db.DateTime, nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    paid_at = db.Column(db.DateTime, nullable=True)
    closed_at = db.Column(db.DateTime, nullable=True)
    
    # Notas y observaciones
    notes = db.Column(db.Text, nullable=True)
    payment_method = db.Column(db.String(50), nullable=True)  # transferencia, efectivo, cheque
    payment_reference = db.Column(db.String(100), nullable=True)  # número de transferencia, etc.
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    paid_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    
    # Relaciones
    employee = db.relationship('Employee', foreign_keys=[employee_id], backref='payment_orders')
    creator = db.relationship('Employee', foreign_keys=[created_by], backref='created_payment_orders')
    approver = db.relationship('Employee', foreign_keys=[approved_by], backref='approved_payment_orders')
    payer = db.relationship('Employee', foreign_keys=[paid_by], backref='paid_payment_orders')
    payment_details = db.relationship('PaymentDetail', backref='payment_order', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor de la orden de pago"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def get_status_display(self):
        """Obtener descripción del estado"""
        status_map = {
            'pendiente': 'Pendiente',
            'calculado': 'Calculado',
            'aprobado': 'Aprobado',
            'pagado': 'Pagado',
            'cerrado': 'Cerrado'
        }
        return status_map.get(self.status, self.status.title())
    
    def get_month_display(self):
        """Obtener nombre del mes"""
        months = [
            '', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
            'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
        ]
        return months[self.payment_month] if 1 <= self.payment_month <= 12 else f'Mes {self.payment_month}'
    
    def get_period_display(self):
        """Obtener período completo (Mes Año)"""
        return f"{self.get_month_display()} {self.payment_year}"
    
    def can_be_edited(self):
        """Verificar si la orden puede ser editada"""
        return (self.status or '').upper() in [
            'PENDIENTE',
            'CALCULADO'
        ]
    
    def can_be_approved(self):
        """Verificar si la orden puede ser aprobada"""
        return (self.status or '').upper() == 'CALCULADO'

    def can_be_paid(self):
        """Verificar si la orden puede ser marcada como pagada"""
        return (self.status or '').upper() == 'APROBADO'

    def can_be_closed(self):
        """Verificar si la orden puede ser cerrada"""
        return (self.status or '').upper() == 'PAGADO'
    
    def calculate_total(self):
        """Calcular total de la orden incluyendo rubros."""

        from decimal import Decimal

        total = Decimal('0.00')
        hours = 0.0
        count = 0

        for detail in self.payment_details:
            total += detail.net_amount

            if detail.duration_hours:
                hours += float(detail.duration_hours)

            count += 1

        self.total_amount = total
        self.total_hours = hours
        self.attentions_count = count

        return total
    
    def mark_as_calculated(self, user_id):
        """Marcar como calculado"""
        self.status = 'calculado'
        self.calculated_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()
        db.session.commit()
    
    def mark_as_approved(self, user_id):
        """Marcar como aprobado"""
        self.status = 'aprobado'
        self.approved_at = datetime.utcnow()
        self.approved_by = user_id
        self.updated_at = datetime.utcnow()
        db.session.commit()
    
    def mark_as_paid(self, user_id, payment_method=None, payment_reference=None):
        """Marcar como pagado"""
        self.status = 'pagado'
        self.paid_at = datetime.utcnow()
        self.paid_by = user_id
        if payment_method:
            self.payment_method = payment_method
        if payment_reference:
            self.payment_reference = payment_reference
        self.updated_at = datetime.utcnow()
        db.session.commit()
    
    def mark_as_closed(self, user_id):
        """Marcar como cerrado"""
        self.status = 'cerrado'
        self.closed_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()
        db.session.commit()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'employee_id': self.employee_id,
            'employee_name': self.employee.get_full_name() if self.employee else None,
            'payment_month': self.payment_month,
            'payment_year': self.payment_year,
            'period_display': self.get_period_display(),
            'total_amount': float(self.total_amount) if self.total_amount else 0.0,
            'attentions_count': self.attentions_count,
            'total_hours': float(self.total_hours) if self.total_hours else 0.0,
            'status': self.status,
            'status_display': self.get_status_display(),
            'calculated_at': self.calculated_at.isoformat() if self.calculated_at else None,
            'approved_at': self.approved_at.isoformat() if self.approved_at else None,
            'paid_at': self.paid_at.isoformat() if self.paid_at else None,
            'closed_at': self.closed_at.isoformat() if self.closed_at else None,
            'notes': self.notes,
            'payment_method': self.payment_method,
            'payment_reference': self.payment_reference,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'approved_by': self.approved_by,
            'paid_by': self.paid_by,
            'creator_name': self.creator.get_full_name() if self.creator else None,
            'approver_name': self.approver.get_full_name() if self.approver else None,
            'payer_name': self.payer.get_full_name() if self.payer else None,
            'can_be_edited': self.can_be_edited(),
            'can_be_approved': self.can_be_approved(),
            'can_be_paid': self.can_be_paid(),
            'can_be_closed': self.can_be_closed()
        }
    
    def __repr__(self):
        return f'<PaymentOrder {self.id}: {self.employee.get_full_name() if self.employee else "Sin empleado"} - {self.get_period_display()}>'

class PaymentDetail(TextNormalizationMixin, db.Model):
    """
    Modelo de Detalle de Pago (cada atención médica en la orden)
    """
    
    __tablename__ = 'payment_details'
    
    id = db.Column(db.Integer, primary_key=True)
    payment_order_id = db.Column(db.Integer, db.ForeignKey('payment_orders.id'), nullable=False)
    medical_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=False)
    
    # Información de la atención
    attention_date = db.Column(db.Date, nullable=False)
    attention_code = db.Column(db.String(20), nullable=False)
    patient_name = db.Column(db.String(200), nullable=False)
    
    # Tiempo trabajado
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=True)
    duration_hours = db.Column(db.Numeric(5, 2), nullable=True)
    
    # Monto del pago
    amount = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    
    # Información adicional
    services_count = db.Column(db.Integer, default=0)
    location = db.Column(db.String(100), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    # Relaciones
    medical_attention = db.relationship('MedicalAttention', backref='payment_details')
    creator = db.relationship('Employee', backref='created_payment_details')
    
    def __init__(self, **kwargs):
        """Constructor del detalle de pago"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Calcular duración si no se proporciona
        if self.start_time and self.end_time and self.duration_minutes is None:
            self.calculate_duration()
        
        # Aplicar normalización de texto
        self.normalize_text_fields()

    @property
    def total_discounts(self):
        return sum(
            adjustment.amount
            for adjustment in self.adjustments.filter_by(
                is_active=True,
                adjustment_type='DESCUENTO'
            ).all()
        )

    @property
    def total_additions(self):
        return sum(
            adjustment.amount
            for adjustment in self.adjustments.filter_by(
                is_active=True,
                adjustment_type='ADICIONAL'
            ).all()
        )

    @property
    def net_amount(self):
        return (
            (self.amount or 0)
            + self.total_additions
            - self.total_discounts
        )

    
    def calculate_duration(self):
        """Calcular la duración de la atención"""
        if self.start_time and self.end_time:
            # Manejar diferencias entre datetime offset-aware y offset-naive
            start_dt = self.start_time
            end_dt = self.end_time
            
            # Si uno tiene timezone y el otro no, convertir ambos a naive
            if start_dt.tzinfo is not None and end_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=None)
            elif start_dt.tzinfo is None and end_dt.tzinfo is not None:
                end_dt = end_dt.replace(tzinfo=None)
            
            # Calcular la diferencia en minutos
            duration = end_dt - start_dt
            self.duration_minutes = int(duration.total_seconds() / 60)
            self.duration_hours = round(self.duration_minutes / 60.0, 2)
    
    def get_duration_display(self):
        """Obtener duración formateada"""
        if self.duration_hours:
            hours = int(self.duration_hours)
            minutes = int((self.duration_hours - hours) * 60)
            if hours > 0:
                return f"{hours}h {minutes}m" if minutes > 0 else f"{hours}h"
            else:
                return f"{minutes}m"
        elif self.duration_minutes:
            hours = self.duration_minutes // 60
            minutes = self.duration_minutes % 60
            if hours > 0:
                return f"{hours}h {minutes}m" if minutes > 0 else f"{hours}h"
            else:
                return f"{minutes}m"
        return "N/A"
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'payment_order_id': self.payment_order_id,
            'medical_attention_id': self.medical_attention_id,
            'attention_date': self.attention_date.isoformat() if self.attention_date else None,
            'attention_code': self.attention_code,
            'patient_name': self.patient_name,
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'end_time': self.end_time.isoformat() if self.end_time else None,
            'duration_minutes': self.duration_minutes,
            'duration_hours': float(self.duration_hours) if self.duration_hours else 0.0,
            'duration_display': self.get_duration_display(),
            'amount': float(self.amount) if self.amount else 0.0,
            'services_count': self.services_count,
            'location': self.location,
            'notes': self.notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
            'creator_name': self.creator.get_full_name() if self.creator else None
        }
    
    def __repr__(self):
        return f'<PaymentDetail {self.id}: {self.attention_code} - ${self.amount}>'


class PaymentDetailAdjustment(db.Model):
    """Rubros adicionales y descuentos de una atención."""

    __tablename__ = 'payment_detail_adjustments'

    id = db.Column(db.Integer, primary_key=True)

    payment_detail_id = db.Column(
        db.Integer,
        db.ForeignKey('payment_details.id', ondelete='RESTRICT'),
        nullable=False
    )

    adjustment_type = db.Column(
        db.Enum('DESCUENTO', 'ADICIONAL'),
        nullable=False
    )

    concept = db.Column(db.String(255), nullable=False)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    notes = db.Column(db.Text, nullable=True)

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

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
    payment_detail = db.relationship(
        'PaymentDetail',
        backref=db.backref('adjustments', lazy='dynamic')
    )

    creator = db.relationship(
        'Employee',
        foreign_keys=[created_by]
    )

    updater = db.relationship(
        'Employee',
        foreign_keys=[updated_by]
    )

    @property
    def signed_amount(self):
        if self.adjustment_type == 'DESCUENTO':
            return -self.amount

        return self.amount

# Configurar normalización de texto
setup_text_normalization(PaymentOrder)
setup_text_normalization(PaymentDetail)
