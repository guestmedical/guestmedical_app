"""
Utilidades para normalización de texto en la aplicación médica GMA
Normaliza campos de texto a mayúsculas para consistencia en la base de datos
"""

from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.ext.declarative import declared_attr

class TextNormalizationMixin:
    """
    Mixin para normalizar automáticamente campos de texto a mayúsculas
    antes de guardar en la base de datos
    """
    
    # Lista de campos que deben normalizarse a mayúsculas
    UPPERCASE_FIELDS = []
    
    # Lista de campos que NO deben normalizarse (emails, códigos, etc.)
    PRESERVE_CASE_FIELDS = ['email', 'username', 'patient_code', 'attention_code', 
                           'prescription_code', 'hospitalization_code', 'item_code',
                           'identification', 'insurance_number', 'account_number',
                           'phone', 'emergency_contact_phone', 'billing_phone',
                           'billing_identification', 'code', 'patient_code']
    
    @classmethod
    def get_uppercase_fields(cls):
        """Obtener campos que deben normalizarse a mayúsculas"""
        if not cls.UPPERCASE_FIELDS:
            # Auto-detect campos de texto que no están en PRESERVE_CASE_FIELDS
            text_fields = []
            for column_name, column in cls.__table__.columns.items():
                if (isinstance(column.type, str) and 'String' in str(column.type) or
                    hasattr(column.type, '__class__') and 'String' in column.type.__class__.__name__):
                    if column_name not in cls.PRESERVE_CASE_FIELDS:
                        text_fields.append(column_name)
            return text_fields
        return cls.UPPERCASE_FIELDS
    
    def normalize_text_fields(self):
        """Normalizar campos de texto a mayúsculas"""
        uppercase_fields = self.get_uppercase_fields()
        
        for field_name in uppercase_fields:
            if hasattr(self, field_name):
                value = getattr(self, field_name)
                if value and isinstance(value, str):
                    # Normalizar a mayúsculas, pero preservar espacios y caracteres especiales
                    normalized_value = value.upper().strip()
                    setattr(self, field_name, normalized_value)
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.normalize_text_fields()

def setup_text_normalization(model_class):
    """
    Configurar normalización automática para un modelo
    Se ejecuta antes de cada inserción o actualización
    """
    
    @event.listens_for(model_class, 'before_insert')
    def normalize_before_insert(mapper, connection, target):
        target.normalize_text_fields()
    
    @event.listens_for(model_class, 'before_update')
    def normalize_before_update(mapper, connection, target):
        target.normalize_text_fields()

def normalize_string(value):
    """
    Función utilitaria para normalizar una cadena a mayúsculas
    """
    if value and isinstance(value, str):
        return value.upper().strip()
    return value

def normalize_dict(data, exclude_fields=None):
    """
    Normalizar un diccionario de datos, excluyendo campos específicos
    """
    if exclude_fields is None:
        exclude_fields = ['email', 'username', 'phone', 'code', 'identification']
    
    normalized_data = {}
    for key, value in data.items():
        if key in exclude_fields:
            normalized_data[key] = value
        else:
            normalized_data[key] = normalize_string(value)
    
    return normalized_data
