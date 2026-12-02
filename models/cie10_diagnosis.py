from datetime import datetime

from extensions import db


class CIE10Diagnosis(db.Model):
    """Catálogo local de diagnósticos CIE-10."""

    __tablename__ = 'cie10_diagnoses'

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(16), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255), nullable=False, index=True)  # descripción en español
    description_en = db.Column(db.String(255), nullable=True, index=True)
    chapter = db.Column(db.String(128))
    block = db.Column(db.String(128))
    category = db.Column(db.String(128))
    subcategory = db.Column(db.String(128))
    notes = db.Column(db.Text)
    keywords = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            'id': self.id,
            'code': self.code,
            'description': self.description,
            'description_es': self.description,
            'description_en': self.description_en,
            'chapter': self.chapter,
            'block': self.block,
            'category': self.category,
            'subcategory': self.subcategory,
            'notes': self.notes,
            'keywords': self.keywords,
            'is_active': self.is_active,
        }
