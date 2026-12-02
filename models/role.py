"""
Modelo de Roles y Permisos para GUESTMEDICAL
Gestiona roles de usuario y permisos del sistema
"""

from datetime import datetime
from extensions import db
from utils.text_normalization import TextNormalizationMixin, setup_text_normalization

class Role(TextNormalizationMixin, db.Model):
    """
    Modelo de Rol del sistema
    """
    
    __tablename__ = 'roles'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relaciones
    permissions = db.relationship('RolePermission', backref='role', lazy='dynamic', cascade='all, delete-orphan')
    
    def __init__(self, **kwargs):
        """Constructor del rol"""
        # Asignar campos
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
        
        # Aplicar normalización de texto
        self.normalize_text_fields()
    
    def has_permission(self, module_name, permission_type='view'):
        """Verificar si el rol tiene un permiso específico"""
        for perm in self.permissions:
            if perm.module_name == module_name and perm.is_active:
                if permission_type == 'view':
                    return perm.can_view
                elif permission_type == 'create':
                    return perm.can_create
                elif permission_type == 'update' or permission_type == 'edit':
                    return perm.can_update
                elif permission_type == 'delete':
                    return perm.can_delete
        return False
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'is_active': self.is_active,
            'permissions_count': self.permissions.count(),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<Role {self.name}>'

class RolePermission(db.Model):
    """
    Modelo de Permiso de Rol
    """
    
    __tablename__ = 'role_permissions'
    
    id = db.Column(db.Integer, primary_key=True)
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'), nullable=False)
    module_name = db.Column(db.String(50), nullable=False)
    can_view = db.Column(db.Boolean, default=True)
    can_create = db.Column(db.Boolean, default=False)
    can_update = db.Column(db.Boolean, default=False)
    can_delete = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    
    # Campos de auditoría
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        """Convertir a diccionario para API"""
        return {
            'id': self.id,
            'role_id': self.role_id,
            'module_name': self.module_name,
            'can_view': self.can_view,
            'can_create': self.can_create,
            'can_update': self.can_update,
            'can_delete': self.can_delete,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<RolePermission {self.role.name} - {self.module_name}>'

# Configurar normalización de texto
setup_text_normalization(Role)