"""
Paquete de modelos para la Aplicación Médica GMA
Contiene todos los modelos de base de datos
"""

from .user import User
from .patient import Patient
from .medical_attention import MedicalAttention, MedicalAttentionService, MedicalAttentionFormula, MedicalAttentionInventory, MedicalAttentionLaboratory, LaboratoryQuote, LaboratoryQuoteItem, MedicalAttentionDiagnosis
from .inventory import InventoryItem, InventoryMovement, MedicalItem, EmergencyBag, EmergencyBagItem
from .location import Location, LocationStock
from .physical_check import PhysicalCheck, PhysicalCheckItem
from .inventory_reservation import InventoryReservation
from .formula import Formula, FormulaItem
from .role import Role, RolePermission
from .employee import Employee
from .prescription import Prescription, PrescriptionItem
from .hospitalization import Hospitalization, HospitalizationStaff, NursingShift, MedicationSupply, InventoryValidation, HospitalizationPrescription, ShiftHistory, HospitalizationExternalEquipment, HospitalizationExternalMedication, HospitalizationMedicalEquipment
from .laboratory import LaboratoryExam, LaboratoryProvider, LaboratoryProviderPrice, LaboratoryPackage
# from .medical_laboratory import MedicalLaboratory  # Comentado: conflicto con MedicalAttentionLaboratory
from .service import Service, ServicePrice
from .service_category import ServiceCategory, Hotel
from .catalog_admin import CatalogAdmin
from .staff_request import StaffRequest
from .company import Company, ModuleRepresentative
from .cie10_diagnosis import CIE10Diagnosis
from .provider_service_price import ProviderServicePrice


__all__ = [
    'User',
    'Patient', 
    'MedicalAttention',
    'MedicalAttentionService',
    'MedicalAttentionFormula',
    'MedicalAttentionInventory',
    'MedicalAttentionLaboratory',
    'MedicalAttentionDiagnosis',
    'LaboratoryQuote',
    'LaboratoryQuoteItem',
    'InventoryItem', 
    'InventoryMovement',
    'PhysicalCheck',
    'PhysicalCheckItem',
    'MedicalItem',
    'Location',
    'LocationStock',
    'EmergencyBag',
    'EmergencyBagItem',
    'InventoryReservation',
    'Formula',
    'FormulaItem',
    'Role',
    'RolePermission',
    'Employee',
    'Prescription',
    'PrescriptionItem',
    'Hospitalization',
    'HospitalizationPrescription',
    'ShiftHistory',
    'LaboratoryExam',
    'LaboratoryProvider',
    'LaboratoryProviderPrice',
    'LaboratoryPackage',
    # 'MedicalLaboratory',  # Comentado: conflicto con MedicalAttentionLaboratory
    'Service',
    'ServicePrice',
    'ServiceCategory',
    'Hotel',
    'CatalogAdmin',
    'StaffRequest',
    'Company',
    'ModuleRepresentative',
    'HospitalizationMedicalEquipment',
    'CIE10Diagnosis'
]