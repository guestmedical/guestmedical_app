"""
Rutas de Gestión de Pagos para GUESTMEDICAL
Gestiona pagos a prestadores de servicio
"""

from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash
from flask_login import login_required, current_user
from datetime import datetime, date
from sqlalchemy import and_, or_, func, extract, text
from extensions import db

from models.payment import PaymentOrder, PaymentDetail
from models.employee import Employee
from models.medical_attention import MedicalAttention, MedicalAttentionService


from models.payment import PaymentDetailAdjustment
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from models.service_category import ServiceCategory
from types import SimpleNamespace
# Alejandro Duque - 30/11/2026
from models.provider_service_price import ProviderServicePrice

# Crear Blueprint
payments_bp = Blueprint('payments', __name__, url_prefix='/admin/payments')

def check_admin_permissions():
    """Verificar si el usuario tiene permisos de administrador"""
    if not current_user.has_role('admin') and not current_user.has_role('general'):
        flash('No tienes permisos para acceder a esta sección', 'error')
        return redirect(url_for('main.dashboard'))
    return None

@payments_bp.route('/')
@login_required
def index():
    """Lista de prestadores de servicio para gestión de pagos"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        # Obtener funcionarios prestadores de servicio
        external_employees = Employee.query.filter_by(
            employee_type='PRESTADOR',
            is_active=True
        ).order_by(Employee.first_name, Employee.last_name).all()
        
        # Obtener estadísticas de pagos por empleado
        employee_stats = []
        for employee in external_employees:
            # Contar órdenes de pago por estado
            orders_stats = db.session.query(
                PaymentOrder.status,
                func.count(PaymentOrder.id).label('count'),
                func.sum(PaymentOrder.total_amount).label('total')
            ).filter_by(employee_id=employee.id).group_by(PaymentOrder.status).all()
            
            stats = {
                'pendiente': 0,
                'calculado': 0,
                'aprobado': 0,
                'pagado': 0,
                'cerrado': 0,
                'total_amount': 0
            }
            
            for stat in orders_stats:
                stats[stat.status] = stat.count
                if stat.total:
                    stats['total_amount'] += float(stat.total)
            
            # Obtener última orden de pago
            last_order = PaymentOrder.query.filter_by(employee_id=employee.id)\
                .order_by(PaymentOrder.created_at.desc()).first()
            
            employee_stats.append({
                'employee': employee,
                'stats': stats,
                'last_order': last_order
            })
        
        return render_template('admin/payments/index.html', 
                             employee_stats=employee_stats)
    
    except Exception as e:
        flash(f'Error al cargar la lista de funcionarios: {str(e)}', 'error')
        return render_template('admin/payments/index.html', employee_stats=[])

@payments_bp.route('/employee/<int:employee_id>')
@login_required
def employee_payments(employee_id):
    """Gestión de pagos para un funcionario específico"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        employee = Employee.query.get_or_404(employee_id)
        
        if employee.employee_type != 'PRESTADOR':
            flash('Este funcionario no es prestador de servicio', 'error')
            return redirect(url_for('payments.index'))
        
        # Obtener órdenes de pago del empleado
        payment_orders = PaymentOrder.query.filter_by(employee_id=employee_id)\
            .order_by(PaymentOrder.payment_year.desc(), PaymentOrder.payment_month.desc()).all()
        
        # Obtener años disponibles para selector
        available_years = db.session.query(
            extract('year', MedicalAttention.start_datetime).label('year')
        ).filter_by(doctor_id=employee_id).distinct().order_by(text('year desc')).all()
        
        years = [int(year[0]) for year in available_years]
        if not years:
            years = [datetime.now().year]
        
        return render_template('admin/payments/employee_payments.html',
                             employee=employee,
                             payment_orders=payment_orders,
                             available_years=years)
    
    except Exception as e:
        flash(f'Error al cargar los pagos del funcionario: {str(e)}', 'error')
        return redirect(url_for('payments.index'))

def get_provider_service_price(
    service_id,
    service_category_id,
    role_id,
    nivel,
    patient_type
):
    query = ProviderServicePrice.query.filter_by(
        service_id=service_id,
        service_category_id=service_category_id,
        role_id=role_id,
        nivel=nivel,
        is_active=True
    )

    # Buscar tarifa específica del tipo de paciente
    if patient_type in ('NACIONAL', 'EXTRANJERO'):
        tariff = query.filter_by(
            patient_type=patient_type
        ).first()

        if tariff is not None:
            return tariff

    # Buscar tarifa aplicable a todos los pacientes
    return query.filter_by(
        patient_type='TODOS'
    ).first()

def calculate_provider_service_amount(service_item, tariff):
    if tariff is None:
        return None

    # Servicio con tarifa por horas
    if tariff.first_hour_price is not None:

        if not service_item.hora_inicio or not service_item.hora_fin:
            return None

        total_seconds = (
            service_item.hora_fin - service_item.hora_inicio
        ).total_seconds()

        if total_seconds <= 0:
            return None

        if tariff.additional_hour_price is None:
            return None

        total_hours = Decimal(str(total_seconds)) / Decimal('3600')
        initial_hours = Decimal(str(tariff.initial_hours))

        # Horas correspondientes a la tarifa inicial
        first_hours = min(total_hours, initial_hours)

        # Horas correspondientes a la tarifa adicional
        additional_hours = max(
            total_hours - initial_hours,
            Decimal('0')
        )

        amount = (
            first_hours * tariff.first_hour_price
            + additional_hours * tariff.additional_hour_price
        )

    # Servicio con tarifa fija
    elif tariff.price is not None:

        amount = tariff.price * Decimal(str(service_item.quantity))

    else:
        return None

    return amount.quantize(
        Decimal('0.01'),
        rounding=ROUND_HALF_UP
    )

def resolve_provider_service_tariff(attention, service_item, employee):

    # Verificar que el servicio pertenece al prestador
    if service_item.session_user_id != employee.id:
        return None

    # Obtener categoría de la atención
    category = ServiceCategory.query.filter_by(
        name=attention.location_category
    ).first()

    if category is None:
        return None

    # Obtener rol y nivel del prestador
    role_id = employee.operational_role_id or employee.role_id
    nivel = employee.nivel

    # Identificar tipo de paciente
    patient_type = None

    if attention.patient:
        if attention.patient.is_foreigner is True:
            patient_type = 'EXTRANJERO'

        elif attention.patient.is_foreigner is False:
            patient_type = 'NACIONAL'

    # Buscar tarifa correspondiente
    return get_provider_service_price(
        service_id=service_item.service_id,
        service_category_id=category.id,
        role_id=role_id,
        nivel=nivel,
        patient_type=patient_type
    )

def get_provider_payment_tariff(attention, service_item, employee):

    # Verificar que el servicio pertenece al prestador
    if service_item.session_user_id != employee.id:
        return None, 'NO_AUTORIZADO'

    # Verificar si existe información histórica
    has_historical_tariff = any(
        value is not None for value in (
            service_item.provider_service_price_id,
            service_item.provider_price,
            service_item.provider_first_hour_price,
            service_item.provider_additional_hour_price,
            service_item.provider_initial_hours
        )
    )

    if has_historical_tariff:

        tariff = SimpleNamespace(
            price=service_item.provider_price,
            first_hour_price=service_item.provider_first_hour_price,
            additional_hour_price=service_item.provider_additional_hour_price,
            initial_hours=service_item.provider_initial_hours
        )

        # Validar que la tarifa histórica esté completa
        if tariff.first_hour_price is not None:
            if (
                tariff.additional_hour_price is None
                or tariff.initial_hours is None
                or tariff.initial_hours <= 0
            ):
                return None, 'HISTORICA_INCOMPLETA'

        elif tariff.price is None:
            return None, 'HISTORICA_INCOMPLETA'

        return tariff, 'HISTORICA'

    # Consultar tarifario vigente para servicios antiguos
    tariff = resolve_provider_service_tariff(
        attention,
        service_item,
        employee
    )

    if tariff is not None:
        return tariff, 'VIGENTE'

    return None, 'SIN_TARIFA'


@payments_bp.route('/create/<int:employee_id>')
@login_required
def create_payment_order(employee_id):
    """Crear nueva orden de pago para un funcionario"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        employee = Employee.query.get_or_404(employee_id)
        
        if employee.employee_type != 'PRESTADOR':
            flash('Este funcionario no es prestador de servicio', 'error')
            return redirect(url_for('payments.index'))
        
        # Obtener año y mes de los parámetros
        year = request.args.get('year', datetime.now().year, type=int)
        month = request.args.get('month', datetime.now().month, type=int)
        
        # Verificar si ya existe una orden para este período
        existing_order = PaymentOrder.query.filter_by(
            employee_id=employee_id,
            payment_year=year,
            payment_month=month
        ).first()
        
        if existing_order:
            flash(f'Ya existe una orden de pago para {existing_order.get_period_display()}', 'warning')
            return redirect(url_for('payments.payment_details', order_id=existing_order.id))
        
        # Obtener atenciones médicas del período
        start_date = date(year, month, 1)
        if month == 12:
            end_date = date(year + 1, 1, 1)
        else:
            end_date = date(year, month + 1, 1)
        
        attentions = MedicalAttention.query.filter(
            and_(
                or_(
                    MedicalAttention.doctor_id == employee_id,
                    db.session.query(MedicalAttentionService.id).filter(
                        MedicalAttentionService.medical_attention_id == MedicalAttention.id,
                        MedicalAttentionService.session_user_id == employee_id
                    ).exists()
                ),
                MedicalAttention.start_datetime >= start_date,
                MedicalAttention.start_datetime < end_date,
                func.upper(MedicalAttention.status).in_([
                    'COMPLETADA',
                    'VERIFICADO',
                    'FACTURADA'
                ])
            )
        ).order_by(MedicalAttention.start_datetime).all()
        
        if not attentions:
            flash(f'No se encontraron atenciones para {employee.get_full_name()} en {PaymentOrder(employee_id=employee_id, payment_year=year, payment_month=month).get_period_display()}', 'warning')
            return redirect(url_for('payments.employee_payments', employee_id=employee_id))
        
        # Alejandro Duque - 30/11/2026
        # Cálculo de tarifas de pago a prestadores

        provider_amounts = {}

        for attention in attentions:

            employee_services = attention.attention_services.filter_by(
                session_user_id=employee.id
            ).all()

            for service_item in employee_services:

                tariff, source = get_provider_payment_tariff(
                    attention,
                    service_item,
                    employee
                )

                amount = calculate_provider_service_amount(
                    service_item,
                    tariff
                )

                provider_amounts[service_item.id] = {
                    'amount': amount,
                    'source': source,
                    'valid': amount is not None,
                    'requires_review': (
                        source != 'HISTORICA' or amount is None
                    )
                }

        return render_template(
            'admin/payments/create_payment.html',
            employee=employee,
            attentions=attentions,
            year=year,
            month=month,
            provider_amounts=provider_amounts
        )
    
    except Exception as e:
        flash(f'Error al crear la orden de pago: {str(e)}', 'error')
        return redirect(url_for('payments.employee_payments', employee_id=employee_id))

@payments_bp.route('/create/<int:employee_id>', methods=['POST'])
@login_required
def create_payment_order_post(employee_id):
    """Procesar creación de orden de pago"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        employee = Employee.query.get_or_404(employee_id)
        
        if employee.employee_type != 'PRESTADOR':
            flash('Este funcionario no es prestador de servicio', 'error')
            return redirect(url_for('payments.index'))
        
        year = request.form.get('year', type=int)
        month = request.form.get('month', type=int)
        
        # Alejandro Duque - 30/11/2026
        # Validar período de la orden
        if not year or not month or not 1 <= month <= 12 or not 1 <= year <= 9998:
            flash('El período seleccionado no es válido', 'error')
            return redirect(url_for('payments.employee_payments',employee_id=employee_id))

        start_date = datetime(year, month, 1)

        if month == 12:
            end_date = datetime(year + 1, 1, 1)
        else:
            end_date = datetime(year, month + 1, 1)
        
        # Verificar si ya existe una orden para este período
        existing_order = PaymentOrder.query.filter_by(
            employee_id=employee_id,
            payment_year=year,
            payment_month=month
        ).first()
        
        if existing_order:
            flash(f'Ya existe una orden de pago para {existing_order.get_period_display()}', 'warning')
            return redirect(url_for('payments.payment_details', order_id=existing_order.id))
        
        # Crear nueva orden de pago
        payment_order = PaymentOrder(
            employee_id=employee_id,
            payment_year=year,
            payment_month=month,
            created_by=current_user.id
        )
        
        db.session.add(payment_order)
        db.session.flush()  # Para obtener el ID
        
        # Alejandro Duque - 30/11/2026
        # Validar selección y evitar duplicados
        attention_ids = list(dict.fromkeys(
            int(value) for value in request.form.getlist('attention_ids')
        ))

        if not attention_ids:
            raise ValueError('Debe seleccionar al menos una atención')

        total_amount = Decimal('0.00')
        total_hours = 0.0
        
        # Alejandro Duque - 30/11/2026
        # Validación de atenciones y tarifas del prestador
        for attention_id in attention_ids:

            attention = MedicalAttention.query.get(attention_id)

            if not attention:
                raise ValueError(f'La atención {attention_id} no existe')

            # Validar estado de la atención
            if (attention.status or '').upper() not in (
                'COMPLETADA',
                'VERIFICADO',
                'FACTURADA'
            ):
                raise ValueError(
                    f'La atención {attention.attention_code} no está habilitada para pago'
                )

            # Validar período
            if not start_date <= attention.start_datetime < end_date:
                raise ValueError(
                    f'La atención {attention.attention_code} no pertenece al período seleccionado'
                )

            # Obtener únicamente servicios del prestador
            employee_services = attention.attention_services.filter_by(
                session_user_id=employee_id
            ).all()

            if not employee_services:
                raise ValueError(
                    f'La atención {attention.attention_code} no tiene servicios del prestador'
                )

            attention_amount = Decimal('0.00')
            service_amounts = {}

            for service_relation in employee_services:

                service_name = (
                    service_relation.service.name_es
                    if service_relation.service
                    else str(service_relation.service_id)
                )

                # Recuperar tarifa histórica o vigente
                tariff, source = get_provider_payment_tariff(
                    attention,
                    service_relation,
                    employee
                )

                # Calcular monto desde el backend
                calculated_amount = calculate_provider_service_amount(
                    service_relation,
                    tariff
                )

                if calculated_amount is None:
                    raise ValueError(
                        f'{attention.attention_code}: '
                        f'{service_name} no tiene una tarifa válida ({source})'
                    )

                # Obtener monto enviado desde el formulario
                service_amount_key = (
                    f'service_amount_{attention_id}_{service_relation.id}'
                )

                raw_amount = request.form.get(service_amount_key)

                if raw_amount is None or not raw_amount.strip():
                    raise ValueError(
                        f'No se recibió el monto de {service_name}'
                    )

                try:
                    service_amount = Decimal(raw_amount)

                    if not service_amount.is_finite() or service_amount < 0:
                        raise ValueError(
                            f'Monto inválido para {service_name}'
                        )

                    service_amount = service_amount.quantize(
                        Decimal('0.01'),
                        rounding=ROUND_HALF_UP
                    )

                except InvalidOperation:
                    raise ValueError(
                        f'Monto inválido para {service_name}'
                    )

                # Verificar que el monto coincida con el tarifario
                if service_amount != calculated_amount:
                    raise ValueError(
                        f'{attention.attention_code}: '
                        f'El monto de {service_name} no coincide con la tarifa calculada'
                    )

                service_amounts[service_relation.id] = calculated_amount
                attention_amount += calculated_amount
            # Alejandro Duque - 30/11/2026
            # Obtener notas del formulario
            notes = request.form.get(f'notes_{attention_id}', '')

            # Calcular duración real de los servicios
            total_seconds = 0

            for service in employee_services:
                if service.hora_inicio and service.hora_fin:
                    seconds = (
                        service.hora_fin - service.hora_inicio
                    ).total_seconds()

                    if seconds > 0:
                        total_seconds += seconds

            duration_hours = round(total_seconds / 3600, 2)
            duration_minutes = round(total_seconds / 60)

            services_count = len(employee_services)

            # Obtener inicio y fin del prestador
            start_time = min(
                (s.hora_inicio for s in employee_services if s.hora_inicio),
                default=None
            )

            end_time = max(
                (s.hora_fin for s in employee_services if s.hora_fin),
                default=None
            )

            if start_time is None or end_time is None:
                raise ValueError(
                    f'La atención {attention.attention_code} '
                    'no tiene horarios completos del prestador'
                )

            # Crear detalle de pago
            payment_detail = PaymentDetail(
                payment_order_id=payment_order.id,
                medical_attention_id=attention.id,
                attention_date=attention.start_datetime.date(),
                attention_code=attention.attention_code,
                patient_name=(
                    attention.patient.get_full_name()
                    if attention.patient else 'Sin paciente'
                ),
                start_time=start_time,
                end_time=end_time,
                duration_minutes=duration_minutes,
                duration_hours=duration_hours,
                amount=attention_amount,
                services_count=services_count,
                location=attention.location_name,
                notes=notes,
                created_by=current_user.id
            )

            db.session.add(payment_detail)

            total_amount += attention_amount
            total_hours += duration_hours
        
        # Alejandro Duque - 30/11/2026
        # Validar monto total de la orden
        if total_amount <= 0:
            raise ValueError(
                'El monto total de la orden debe ser mayor a cero'
            )

        # Actualizar totales de la orden
        payment_order.total_amount = total_amount
        payment_order.total_hours = total_hours
        payment_order.attentions_count = len(attention_ids)
        payment_order.status = 'calculado'
        payment_order.calculated_at = datetime.utcnow()
        
        db.session.commit()
        
        flash(f'Orden de pago creada exitosamente para {employee.get_full_name()} - {payment_order.get_period_display()}', 'success')
        return redirect(url_for('payments.payment_details', order_id=payment_order.id))
    
    except Exception as e:
        db.session.rollback()
        flash(f'Error al crear la orden de pago: {str(e)}', 'error')
        return redirect(url_for('payments.employee_payments', employee_id=employee_id))

@payments_bp.route('/order/<int:order_id>')
@login_required
def payment_details(order_id):
    """Detalles de una orden de pago"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        payment_order = PaymentOrder.query.get_or_404(order_id)
        
        # Obtener detalles de la orden
        payment_details = PaymentDetail.query.filter_by(payment_order_id=order_id)\
            .order_by(PaymentDetail.attention_date.desc()).all()
        
        return render_template('admin/payments/payment_details.html',
                             payment_order=payment_order,
                             payment_details=payment_details)
    
    except Exception as e:
        flash(f'Error al cargar los detalles de la orden: {str(e)}', 'error')
        return redirect(url_for('payments.index'))

@payments_bp.route('/detail/<int:detail_id>/adjustment/add', methods=['POST'])
@login_required
def add_payment_adjustment(detail_id):

    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check

    detail = PaymentDetail.query.get_or_404(detail_id)

    order = PaymentOrder.query.filter_by(
        id=detail.payment_order_id
    ).with_for_update().first_or_404()

    try:
        if not order.can_be_edited():
            raise ValueError(
                'Esta orden de pago no permite modificaciones.'
            )

        adjustment_type = request.form.get(
            'adjustment_type', ''
        ).strip().upper()

        concept = request.form.get('concept', '').strip()
        notes = request.form.get('notes', '').strip()

        if adjustment_type not in ['DESCUENTO', 'ADICIONAL']:
            raise ValueError('Tipo de rubro inválido.')

        if not concept or len(concept) > 255:
            raise ValueError('Ingrese un concepto válido.')

        try:
            amount = Decimal(request.form.get('amount', '0'))

            if not amount.is_finite():
                raise ValueError('Ingrese un valor válido.')

            amount = amount.quantize(Decimal('0.01'))

        except InvalidOperation:
            raise ValueError('Ingrese un valor válido.')

        if amount <= 0 or amount > Decimal('99999999.99'):
            raise ValueError('El monto del rubro no es válido.')

        if adjustment_type == 'DESCUENTO':
            if amount > detail.net_amount:
                raise ValueError(
                    'El descuento no puede superar el monto disponible.'
                )

        adjustment = PaymentDetailAdjustment(
            payment_detail_id=detail.id,
            adjustment_type=adjustment_type,
            concept=concept,
            amount=amount,
            notes=notes or None,
            is_active=True,
            created_by=current_user.id
        )

        db.session.add(adjustment)
        db.session.flush()

        # Recalcular el total de la orden
        order.calculate_total()

        if order.total_amount > Decimal('99999999.99'):
            raise ValueError('El total supera el monto permitido.')

        db.session.commit()

        flash('Rubro agregado correctamente.', 'success')

    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'error')

    except Exception:
        db.session.rollback()
        flash('Error al registrar el rubro.', 'error')

    return redirect(
        url_for('payments.payment_details', order_id=order.id)
    )

@payments_bp.route('/adjustment/<int:adjustment_id>/cancel', methods=['POST'])
@login_required
def cancel_payment_adjustment(adjustment_id):

    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check

    adjustment = PaymentDetailAdjustment.query.get_or_404(
        adjustment_id
    )

    detail = adjustment.payment_detail

    order = PaymentOrder.query.filter_by(
        id=detail.payment_order_id
    ).with_for_update().first_or_404()

    try:
        db.session.refresh(adjustment)

        if not order.can_be_edited():
            raise ValueError(
                'Esta orden no permite modificaciones.'
            )

        if not adjustment.is_active:
            raise ValueError(
                'Este rubro ya se encuentra anulado.'
            )

        adjustment.is_active = False
        adjustment.updated_by = current_user.id
        adjustment.updated_at = datetime.utcnow()

        db.session.flush()

        if detail.net_amount < 0:
            raise ValueError(
                'La anulación dejaría un monto negativo.'
            )

        order.calculate_total()

        if order.total_amount > Decimal('99999999.99'):
            raise ValueError(
                'El total supera el monto permitido.'
            )

        db.session.commit()

        flash('Rubro anulado correctamente.', 'success')

    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'error')

    except Exception:
        db.session.rollback()
        flash('Error al anular el rubro.', 'error')

    return redirect(
        url_for('payments.payment_details', order_id=order.id)
    )

@payments_bp.route('/adjustment/<int:adjustment_id>/edit', methods=['POST'])
@login_required
def edit_payment_adjustment(adjustment_id):

    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check

    adjustment = PaymentDetailAdjustment.query.get_or_404(
        adjustment_id
    )

    detail = adjustment.payment_detail

    order = PaymentOrder.query.filter_by(
        id=detail.payment_order_id
    ).with_for_update().first_or_404()

    try:
        db.session.refresh(adjustment)

        if not order.can_be_edited():
            raise ValueError(
                'Esta orden no permite modificaciones.'
            )

        if not adjustment.is_active:
            raise ValueError(
                'No se puede editar un rubro anulado.'
            )

        adjustment_type = request.form.get(
            'adjustment_type', ''
        ).strip().upper()

        concept = request.form.get('concept', '').strip()
        notes = request.form.get('notes', '').strip()

        if adjustment_type not in ['DESCUENTO', 'ADICIONAL']:
            raise ValueError('Tipo de rubro inválido.')

        if not concept or len(concept) > 255:
            raise ValueError('Ingrese un concepto válido.')

        try:
            amount = Decimal(request.form.get('amount', '0'))

            if not amount.is_finite():
                raise ValueError('Ingrese un valor válido.')

            amount = amount.quantize(Decimal('0.01'))

        except InvalidOperation:
            raise ValueError('Ingrese un valor válido.')

        if amount <= 0 or amount > Decimal('99999999.99'):
            raise ValueError('El monto del rubro no es válido.')

        # Actualizar el rubro existente
        adjustment.adjustment_type = adjustment_type
        adjustment.concept = concept
        adjustment.amount = amount
        adjustment.notes = notes or None
        adjustment.updated_by = current_user.id
        adjustment.updated_at = datetime.utcnow()

        db.session.flush()

        if detail.net_amount < 0:
            raise ValueError(
                'La modificación dejaría un monto negativo.'
            )

        order.calculate_total()

        if order.total_amount > Decimal('99999999.99'):
            raise ValueError(
                'El total supera el monto permitido.'
            )

        db.session.commit()

        flash('Rubro modificado correctamente.', 'success')

    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'error')

    except Exception:
        db.session.rollback()
        flash('Error al modificar el rubro.', 'error')

    return redirect(
        url_for('payments.payment_details', order_id=order.id)
    )


@payments_bp.route('/order/<int:order_id>/approve', methods=['POST'])
@login_required
def approve_payment(order_id):
    """Aprobar una orden de pago."""

    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check

    try:
        payment_order = PaymentOrder.query.filter_by(
            id=order_id
        ).with_for_update().first_or_404()

        if not payment_order.can_be_approved():
            raise ValueError(
                'Esta orden no puede ser aprobada en su estado actual.'
            )

        # Verificar que existan atenciones
        details = payment_order.payment_details.all()

        if not details:
            raise ValueError(
                'La orden no contiene atenciones.'
            )

        # Validar los montos individuales
        for detail in details:
            if detail.net_amount < 0:
                raise ValueError(
                    f'La atención {detail.attention_code} tiene un monto negativo.'
                )

        # Recalcular los totales antes de aprobar
        payment_order.calculate_total()

        if payment_order.total_amount <= 0:
            raise ValueError(
                'El monto total de la orden debe ser mayor a cero.'
            )

        if payment_order.total_amount > Decimal('99999999.99'):
            raise ValueError(
                'El total supera el monto permitido.'
            )

        # Aprobar la orden
        payment_order.mark_as_approved(current_user.id)

        flash(
            f'Orden de pago aprobada para {payment_order.employee.get_full_name()}',
            'success'
        )

    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'error')

    except Exception as e:
        db.session.rollback()
        flash(f'Error al aprobar la orden: {str(e)}', 'error')

    return redirect(
        url_for('payments.payment_details', order_id=order_id)
    )

@payments_bp.route('/order/<int:order_id>/mark_paid', methods=['POST'])
@login_required
def mark_payment_paid(order_id):
    """Marcar orden como pagada"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        payment_order = PaymentOrder.query.get_or_404(order_id)
        
        if not payment_order.can_be_paid():
            flash('Esta orden no puede ser marcada como pagada en su estado actual', 'error')
            return redirect(url_for('payments.payment_details', order_id=order_id))
        
        payment_method = request.form.get('payment_method', '')
        payment_reference = request.form.get('payment_reference', '')
        
        payment_order.mark_as_paid(current_user.id, payment_method, payment_reference)
        
        flash(f'Orden de pago marcada como pagada para {payment_order.employee.get_full_name()}', 'success')
        return redirect(url_for('payments.payment_details', order_id=order_id))
    
    except Exception as e:
        flash(f'Error al marcar como pagada: {str(e)}', 'error')
        return redirect(url_for('payments.payment_details', order_id=order_id))

@payments_bp.route('/order/<int:order_id>/close', methods=['POST'])
@login_required
def close_payment(order_id):
    """Cerrar una orden de pago"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        payment_order = PaymentOrder.query.get_or_404(order_id)
        
        if not payment_order.can_be_closed():
            flash('Esta orden no puede ser cerrada en su estado actual', 'error')
            return redirect(url_for('payments.payment_details', order_id=order_id))
        
        payment_order.mark_as_closed(current_user.id)
        
        flash(f'Orden de pago cerrada para {payment_order.employee.get_full_name()}', 'success')
        return redirect(url_for('payments.payment_details', order_id=order_id))
    
    except Exception as e:
        flash(f'Error al cerrar la orden: {str(e)}', 'error')
        return redirect(url_for('payments.payment_details', order_id=order_id))

@payments_bp.route('/api/attentions/<int:employee_id>')
@login_required
def api_employee_attentions(employee_id):
    """API para obtener atenciones de un empleado por período"""
    permission_check = check_admin_permissions()
    if permission_check:
        return permission_check
    
    try:
        year = request.args.get('year', datetime.now().year, type=int)
        month = request.args.get('month', datetime.now().month, type=int)
        
        # Obtener atenciones del período
        start_date = date(year, month, 1)
        if month == 12:
            end_date = date(year + 1, 1, 1)
        else:
            end_date = date(year, month + 1, 1)
        
        attentions = MedicalAttention.query.filter(
            and_(
                MedicalAttention.doctor_id == employee_id,
                MedicalAttention.start_datetime >= start_date,
                MedicalAttention.start_datetime < end_date,
                MedicalAttention.status.in_(['completada', 'verificado', 'facturada'])
            )
        ).order_by(MedicalAttention.start_datetime).all()
        
        result = []
        for attention in attentions:
            duration_hours = 0.0
            if attention.start_datetime and attention.end_datetime:
                duration = attention.end_datetime - attention.start_datetime
                duration_hours = round(duration.total_seconds() / 3600.0, 2)
            
            # Obtener todos los servicios de esta atención
            services = []
            for service_relation in attention.attention_services:
                services.append({
                    'id': service_relation.id,
                    'service_name': service_relation.service.name_es if service_relation.service else 'Servicio no encontrado',
                    'quantity': service_relation.quantity,
                    'unit_price': float(service_relation.unit_price) if service_relation.unit_price else 0.0,
                    'total_price': float(service_relation.total_price) if service_relation.total_price else 0.0,
                    'status': service_relation.status,
                    'status_display': service_relation.get_status_display(),
                    'hora_inicio': service_relation.hora_inicio.isoformat() if service_relation.hora_inicio else None,
                    'hora_fin': service_relation.hora_fin.isoformat() if service_relation.hora_fin else None,
                    'observations': service_relation.observations
                })
            
            result.append({
                'id': attention.id,
                'attention_code': attention.attention_code,
                'patient_name': attention.patient.get_full_name() if attention.patient else 'Sin paciente',
                'start_datetime': attention.start_datetime.isoformat(),
                'end_datetime': attention.end_datetime.isoformat() if attention.end_datetime else None,
                'duration_hours': duration_hours,
                'services_count': attention.attention_services.count(),
                'services': services,  # Agregar todos los servicios
                'location': attention.location_name,
                'total_cost': attention.calculate_total_cost()
            })
        
        return jsonify({
            'success': True,
            'attentions': result,
            'period': f"{PaymentOrder(employee_id=employee_id, payment_year=year, payment_month=month).get_period_display()}"
        })
    
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
