"""
Modelo de Usuario para GUESTMEDICAL
Gestiona usuarios del sistema (unificado con Employee)
"""

from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class User(UserMixin, TextNormalizationMixin, db.Model):
    """
    Modelo de Usuario del sistema (unificado con Employee)
    """
    
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    first_name = db.Column(db.String(50), nullable=False)
    last_name = db.Column(db.String(50), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.Text)
    role = db.Column(db.String(20))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'))
    last_login = db.Column(db.DateTime)
    
    # Estado del personal médico
    medical_status = db.Column(db.String(20), default='disponible', nullable=False)  # disponible, ocupado
    active_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=True)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def __init__(self, **kwargs):
        """Constructor del usuario"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def set_password(self, password):
        """Establecer contraseña hasheada"""
        # Usar hash simple que no sea afectado por conversión a mayúsculas
        import hashlib
        self.password_hash = hashlib.sha256(password.encode()).hexdigest()
    
    def check_password(self, password):
        """Verificar contraseña"""
        # Usar hash simple que no sea afectado por conversión a mayúsculas
        import hashlib
        password_hash = hashlib.sha256(password.encode()).hexdigest()
        return password_hash.upper() == self.password_hash.upper()
    
    def has_role(self, role_name):
        """Verificar si el usuario tiene un rol específico"""
        # Obtener el rol del usuario
        if self.role_id:
            from models.role import Role
            role_obj = Role.query.get(self.role_id)
            if role_obj:
                return role_obj.name.upper() == role_name.upper()
        return False
    
    def has_permission(self, module_name, permission_type='view'):
        """Verificar si el usuario tiene un permiso específico"""
        # Obtener el rol del usuario
        if self.role_id:
            from models.role import Role
            role_obj = Role.query.get(self.role_id)
            if role_obj:
                return role_obj.has_permission(module_name, permission_type)
        return False
    
    def is_medical_staff(self):
        """Verificar si el usuario es personal médico"""
        medical_roles = ['doctor', 'enfermero', 'medico', 'nurse', 'nurse_practitioner']
        
        # Verificar primero desde el objeto Role si está disponible
        if self.role_id:
            from models.role import Role
            role_obj = Role.query.get(self.role_id)
            if role_obj and role_obj.name:
                return role_obj.name.lower() in medical_roles
        
        # Verificar desde el campo role (string) como respaldo
        if self.role:
            return self.role.lower() in medical_roles
        
        return False
    
    def is_available(self):
        """Verificar si el usuario está disponible para nuevas atenciones"""
        return self.medical_status == 'disponible' if self.medical_status else True
    
    def set_busy(self, attention_id):
        """Marcar usuario como ocupado con una atención específica"""
        self.medical_status = 'ocupado'
        self.active_attention_id = attention_id
        db.session.commit()
    
    def set_available(self):
        """Marcar usuario como disponible"""
        self.medical_status = 'disponible'
        self.active_attention_id = None
        db.session.commit()
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'username': self.username,
            'email': self.email,
            'first_name': self.first_name,
            'last_name': self.last_name,
            'full_name': f"{self.first_name} {self.last_name}".strip(),
            'phone': self.phone,
            'address': self.address,
            'role': self.role,
            'is_active': self.is_active,
            'is_verified': self.is_verified,
            'role_id': self.role_id,
            'medical_status': self.medical_status,
            'active_attention_id': self.active_attention_id,
            'is_medical_staff': self.is_medical_staff(),
            'is_available': self.is_available(),
            'last_login': self.last_login.isoformat() if self.last_login else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<User {self.username}>'

# Configurar normalización de texto
setup_text_normalization(User)