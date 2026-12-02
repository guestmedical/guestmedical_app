# Alejandro Duque - 30/11/2026
# Gestión de tarifas históricas de prestadores

from models.provider_service_price import ProviderServicePrice
from models.service_category import ServiceCategory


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

    if patient_type in ('NACIONAL', 'EXTRANJERO'):
        tariff = query.filter_by(
            patient_type=patient_type
        ).first()

        if tariff is not None:
            return tariff

    return query.filter_by(
        patient_type='TODOS'
    ).first()


def resolve_provider_service_tariff(
    attention,
    service_item,
    employee
):
    if service_item.session_user_id != employee.id:
        return None

    category = ServiceCategory.query.filter_by(
        name=attention.location_category
    ).first()

    if category is None:
        return None

    role_id = employee.operational_role_id or employee.role_id
    nivel = employee.nivel

    patient_type = None

    if attention.patient:
        if attention.patient.is_foreigner is True:
            patient_type = 'EXTRANJERO'
        elif attention.patient.is_foreigner is False:
            patient_type = 'NACIONAL'

    return get_provider_service_price(
        service_id=service_item.service_id,
        service_category_id=category.id,
        role_id=role_id,
        nivel=nivel,
        patient_type=patient_type
    )

# Alejandro Duque - 30/11/2026

def save_provider_tariff_snapshot(attention, service_item, employee):

    # Validar que sea el prestador que ejecuta el servicio
    if service_item.session_user_id != employee.id:
        return False

    # Evitar sobrescribir información histórica
    if any(value is not None for value in (
        service_item.provider_role_id,
        service_item.provider_level,
        service_item.provider_service_price_id,
        service_item.provider_price,
        service_item.provider_first_hour_price,
        service_item.provider_additional_hour_price,
        service_item.provider_initial_hours
    )):
        return False

    # Buscar la tarifa correspondiente
    tariff = resolve_provider_service_tariff(
        attention,
        service_item,
        employee
    )

    # Guardar el rol y nivel al momento de ejecutar el servicio
    service_item.provider_role_id = (
        employee.operational_role_id or employee.role_id
    )
    service_item.provider_level = employee.nivel

    # Si no existe tarifa, dejar pendiente de revisión
    if tariff is None:
        return False

    # Guardar los valores históricos
    service_item.provider_service_price_id = tariff.id
    service_item.provider_price = tariff.price
    service_item.provider_first_hour_price = tariff.first_hour_price
    service_item.provider_additional_hour_price = tariff.additional_hour_price
    service_item.provider_initial_hours = tariff.initial_hours

    return True