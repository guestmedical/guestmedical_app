"""
Modelo de Configuración de Empresa
Gestión de datos de la empresa y representantes por módulo
"""

from extensions import db
from datetime import datetime

class Company(db.Model):
    """Configuración de datos de la empresa"""
    __tablename__ = 'company'
    
    id = db.Column(db.Integer, primary_key=True)
    
    # Datos básicos de la empresa
    business_name = db.Column(db.String(200), nullable=False, comment='Razón social')
    ruc = db.Column(db.String(20), unique=True, nullable=False, comment='RUC de la empresa')
    
    # Información de contacto
    address = db.Column(db.Text, nullable=False, comment='Dirección principal')
    phone = db.Column(db.String(20), nullable=False, comment='Teléfono principal')
    email = db.Column(db.String(100), nullable=False, comment='Email principal')
    website = db.Column(db.String(100), comment='Sitio web')
    
    # Información legal
    legal_representative = db.Column(db.String(200), nullable=False, comment='Nombre del representante legal')
    legal_representative_dni = db.Column(db.String(20), comment='DNI del representante legal')
    legal_representative_position = db.Column(db.String(100), comment='Cargo del representante legal')
    
    # Configuración de reportes
    logo_path = db.Column(db.String(500), comment='Ruta del logo de la empresa')
    report_footer_text = db.Column(db.Text, comment='Texto del pie de página para reportes')
    
    # Metadatos
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __repr__(self):
        return f'<Company {self.business_name}>'
    
    def to_dict(self):
        """Convertir a diccionario para serialización"""
        return {
            'id': self.id,
            'business_name': self.business_name,
            'ruc': self.ruc,
            'address': self.address,
            'phone': self.phone,
            'email': self.email,
            'website': self.website,
            'legal_representative': self.legal_representative,
            'legal_representative_dni': self.legal_representative_dni,
            'legal_representative_position': self.legal_representative_position,
            'logo_path': self.logo_path,
            'report_footer_text': self.report_footer_text,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }


class ModuleRepresentative(db.Model):
    """Representantes por módulo del sistema"""
    __tablename__ = 'module_representatives'
    
    id = db.Column(db.Integer, primary_key=True)
    
    # Información del módulo
    module_name = db.Column(db.String(100), nullable=False, comment='Nombre del módulo')
    module_code = db.Column(db.String(50), unique=True, nullable=False, comment='Código único del módulo')
    module_description = db.Column(db.Text, comment='Descripción del módulo')
    
    # Información del representante
    representative_name = db.Column(db.String(200), nullable=False, comment='Nombre del representante')
    representative_position = db.Column(db.String(100), nullable=False, comment='Cargo del representante')
    representative_dni = db.Column(db.String(20), comment='DNI del representante')
    representative_phone = db.Column(db.String(20), comment='Teléfono del representante')
    representative_email = db.Column(db.String(100), comment='Email del representante')
    
    # Configuración de firma
    signature_path = db.Column(db.String(500), comment='Ruta de la firma digitalizada')
    can_sign_documents = db.Column(db.Boolean, default=True, nullable=False, comment='Puede firmar documentos')
    
    # Metadatos
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    
    def __repr__(self):
        return f'<ModuleRepresentative {self.module_name} - {self.representative_name}>'
    
    def to_dict(self):
        """Convertir a diccionario para serialización"""
        return {
            'id': self.id,
            'module_name': self.module_name,
            'module_code': self.module_code,
            'module_description': self.module_description,
            'representative_name': self.representative_name,
            'representative_position': self.representative_position,
            'representative_dni': self.representative_dni,
            'representative_phone': self.representative_phone,
            'representative_email': self.representative_email,
            'signature_path': self.signature_path,
            'can_sign_documents': self.can_sign_documents,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

