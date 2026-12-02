"""
Modelo de Empleado para GUESTMEDICAL
Gestiona empleados del sistema (unificado con User)
"""

from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from flask import session
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Employee(UserMixin, TextNormalizationMixin, db.Model):
    """
    Modelo de Empleado del sistema (unificado con User)
    """
    
    __tablename__ = 'employees'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False, index=True)
    email = db.Column(db.String(100), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    first_name = db.Column(db.String(50), nullable=False)
    last_name = db.Column(db.String(50), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.String(200))
    # position = db.Column(db.String(100))  # Comentado: no existe en DB
    # department = db.Column(db.String(100))  # Comentado: no existe en DB
    # hire_date = db.Column(db.Date)  # Comentado: no existe en DB
    # salary = db.Column(db.Numeric(10, 2))  # Comentado: no existe en DB
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # is_admin = db.Column(db.Boolean, default=False, nullable=False)  # Comentado: no existe en DB
    last_login = db.Column(db.DateTime)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Campos adicionales de la tabla real
    identification = db.Column(db.String(20), unique=True, nullable=False)
    status = db.Column(db.String(20))
    employee_type = db.Column(db.String(20), nullable=False)
    bank_name = db.Column(db.String(100))
    account_type = db.Column(db.String(20))
    account_number = db.Column(db.String(50))
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'), nullable=False)
    # Alejandro Duque - 30/11/2026
    # Nivel del prestador de servicio
    nivel = db.Column(db.Integer, nullable=False, default=1)
    operational_role_id = db.Column(db.Integer, db.ForeignKey('roles.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('employees.id'))
    is_verified = db.Column(db.Boolean, default=False)
    # role = db.Column(db.String(20))  # Comentado: conflicto con propiedad role
    
    # Estado del personal médico
    medical_status = db.Column(db.String(20), default='disponible', nullable=False)  # disponible, ocupado
    active_attention_id = db.Column(db.Integer, db.ForeignKey('medical_attentions.id'), nullable=True)
    
    # Relaciones
    role_obj = db.relationship('Role', foreign_keys=[role_id], backref='employees')
    operational_role_obj = db.relationship('Role', foreign_keys=[operational_role_id], backref='employees_operational')
    
    def __init__(self, **kwargs):
        """Constructor del empleado"""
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
        """
        Verificar si el empleado tiene un rol específico.
        Considera el modo activo (administrativo u operativo) desde la sesión.
        Si está en modo operativo y tiene operational_role_id, verifica ese rol.
        """
        # Verificar modo activo desde la sesión (por defecto: administrativo)
        current_mode = session.get('user_mode', 'administrative')
        
        # Si está en modo operativo y tiene rol operativo configurado
        if current_mode == 'operational' and self.operational_role_obj:
            return self.operational_role_obj.name.upper() == role_name.upper()
        
        # Modo administrativo: verifica el rol principal
        if self.role_obj:
            return self.role_obj.name.upper() == role_name.upper()
        return False
    
    def get_active_role_obj(self):
        """
        Obtiene el objeto Role activo según el modo actual (administrativo u operativo).
        Retorna el rol operativo si está en modo operativo, sino el rol principal.
        """
        current_mode = session.get('user_mode', 'administrative')
        if current_mode == 'operational' and self.operational_role_obj:
            return self.operational_role_obj
        return self.role_obj
    
    def get_active_role_id(self):
        """
        Obtiene el ID del rol activo según el modo actual (administrativo u operativo).
        Retorna el operational_role_id si está en modo operativo, sino el role_id principal.
        """
        current_mode = session.get('user_mode', 'administrative')
        if current_mode == 'operational' and self.operational_role_id:
            return self.operational_role_id
        return self.role_id
    
    def has_active_role_in(self, role_ids):
        """
        Verifica si el role_id activo está en la lista de IDs proporcionada.
        Útil para reemplazar validaciones como 'current_user.role_id in [1, 3, 4, 5]'
        """
        active_role_id = self.get_active_role_id()
        if isinstance(role_ids, (list, tuple)):
            return active_role_id in role_ids
        return active_role_id == role_ids
    
    def can_switch_to_operational(self):
        """Verifica si el empleado puede cambiar a modo operativo"""
        return self.operational_role_id is not None
    
    def has_only_operational_profile(self):
        """
        True si el usuario tiene un solo perfil y es operativo (enfermero o doctor).
        Estos usuarios deben ver siempre la vista operativa (show_inline), no la de administrador.
        Los que tienen perfil doble (ej. dir. enfermería + enfermera) tienen operational_role_id
        y siguen la lógica de user_mode.
        """
        if self.operational_role_id is not None:
            return False  # Tiene perfil doble
        if not self.role_obj:
            return False
        role_name = self.role_obj.name.lower()
        operational_only_roles = ['enfermero', 'doctor', 'medico', 'nurse', 'nurse_practitioner']
        return role_name in operational_only_roles
    
    def has_permission(self, module_name, permission_type='view'):
        """
        Verificar si el empleado tiene un permiso específico.
        Considera el modo activo: en modo operativo usa el rol operativo, sino el principal.
        """
        active_role_obj = self.get_active_role_obj()
        if active_role_obj:
            return active_role_obj.has_permission(module_name, permission_type)
        return False
    
    def is_medical_staff(self):
        """
        Verificar si el empleado es personal médico.
        Considera el modo activo: si está en modo operativo, verifica el rol operativo.
        """
        current_mode = session.get('user_mode', 'administrative')
        active_role_obj = self.get_active_role_obj()
        
        if not active_role_obj:
            return False
        
        medical_roles = ['doctor', 'enfermero', 'medico', 'nurse', 'nurse_practitioner', 'dir. medico', 'dir. enfermería']
        role_name = active_role_obj.name.lower()
        
        # Si está en modo operativo, solo considerar roles operativos
        if current_mode == 'operational':
            return role_name in ['doctor', 'enfermero']
        
        # Modo administrativo: considerar todos los roles médicos
        return role_name in medical_roles
    
    def is_available(self):
        """Verificar si el empleado está disponible para nuevas atenciones"""
        return self.medical_status == 'disponible' if self.medical_status else True
    
    def set_busy(self):
        """Marcar empleado como ocupado"""
        self.medical_status = 'ocupado'
        db.session.commit()
    
    def set_available(self):
        """Marcar empleado como disponible"""
        self.medical_status = 'disponible'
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
            'identification': self.identification,
            'status': self.status,
            'employee_type': self.employee_type,
            'bank_name': self.bank_name,
            'account_type': self.account_type,
            'account_number': self.account_number,
            'role_id': self.role_id,
            'role_name': self.role_obj.name if self.role_obj else None,
            'operational_role_id': self.operational_role_id,
            'operational_role_name': self.operational_role_obj.name if self.operational_role_obj else None,
            'is_active': self.is_active,
            'is_verified': self.is_verified,
            'medical_status': self.medical_status,
            'active_attention_id': self.active_attention_id,
            'is_medical_staff': self.is_medical_staff(),
            'is_available': self.is_available(),
            'last_login': self.last_login.isoformat() if self.last_login else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def get_full_name(self):
        """Obtener nombre completo del empleado"""
        return f"{self.first_name} {self.last_name}".strip()
    
    def get_role_name(self):
        """
        Obtener nombre del rol activo del empleado según el modo actual.
        """
        active_role_obj = self.get_active_role_obj()
        if active_role_obj:
            return active_role_obj.name
        return "Usuario"
    
    @property
    def role(self):
        """Propiedad para compatibilidad con templates - retorna el rol real del empleado"""
        if self.role_obj:
            return self.role_obj
        else:
            # Fallback si no hay relación
            class MockRole:
                def __init__(self, name="Usuario"):
                    self.name = name
            return MockRole("Usuario")
    
    def __repr__(self):
        return f'<Employee {self.username}: {self.first_name} {self.last_name}>'

# Configurar normalización de texto
setup_text_normalization(Employee)