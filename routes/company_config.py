"""
Rutas de Configuración de Empresa
Gestión de datos de la empresa y representantes por módulo
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from extensions import db
from models.company import Company, ModuleRepresentative
from models.employee import Employee
from datetime import datetime

company_config_bp = Blueprint('company_config', __name__, url_prefix='/admin/company')

@company_config_bp.before_request
def require_admin():
    """Verificar que el usuario sea administrador"""
    if not current_user.is_authenticated or not current_user.has_permission('admin'):
        flash('Acceso denegado. Se requieren permisos de administrador.', 'error')
        return redirect(url_for('main.dashboard'))

@company_config_bp.route('/')
@login_required
def index():
    """Página principal de configuración de empresa"""
    company = Company.query.filter_by(is_active=True).first()
    representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
    
    return render_template('admin/company_config/index.html', 
                         company=company, 
                         representatives=representatives)

@company_config_bp.route('/company', methods=['GET', 'POST'])
@login_required
def company_settings():
    """Configuración de datos de la empresa"""
    company = Company.query.filter_by(is_active=True).first()
    
    if request.method == 'POST':
        try:
            if company:
                # Actualizar empresa existente
                company.business_name = request.form.get('business_name', '').strip()
                company.ruc = request.form.get('ruc', '').strip()
                company.address = request.form.get('address', '').strip()
                company.phone = request.form.get('phone', '').strip()
                company.email = request.form.get('email', '').strip()
                company.website = request.form.get('website', '').strip()
                company.legal_representative = request.form.get('legal_representative', '').strip()
                company.legal_representative_dni = request.form.get('legal_representative_dni', '').strip()
                company.legal_representative_position = request.form.get('legal_representative_position', '').strip()
                company.report_footer_text = request.form.get('report_footer_text', '').strip()
                company.updated_at = datetime.utcnow()
                
                flash('Configuración de empresa actualizada exitosamente', 'success')
            else:
                # Crear nueva empresa
                company = Company(
                    business_name=request.form.get('business_name', '').strip(),
                    ruc=request.form.get('ruc', '').strip(),
                    address=request.form.get('address', '').strip(),
                    phone=request.form.get('phone', '').strip(),
                    email=request.form.get('email', '').strip(),
                    website=request.form.get('website', '').strip(),
                    legal_representative=request.form.get('legal_representative', '').strip(),
                    legal_representative_dni=request.form.get('legal_representative_dni', '').strip(),
                    legal_representative_position=request.form.get('legal_representative_position', '').strip(),
                    report_footer_text=request.form.get('report_footer_text', '').strip(),
                    created_by=current_user.id
                )
                db.session.add(company)
                flash('Configuración de empresa creada exitosamente', 'success')
            
            db.session.commit()
            return redirect(url_for('company_config.company_settings'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar la configuración: {str(e)}', 'error')
            return redirect(url_for('company_config.company_settings'))
    
    return render_template('admin/company_config/company_settings.html', company=company)

@company_config_bp.route('/representatives')
@login_required
def representatives():
    """Lista de representantes por módulo"""
    representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
    return render_template('admin/company_config/representatives.html', representatives=representatives)

@company_config_bp.route('/representatives/new', methods=['GET', 'POST'])
@login_required
def new_representative():
    """Crear nuevo representante de módulo"""
    if request.method == 'POST':
        try:
            representative = ModuleRepresentative(
                module_name=request.form.get('module_name', '').strip(),
                module_code=request.form.get('module_code', '').strip(),
                module_description=request.form.get('module_description', '').strip(),
                representative_name=request.form.get('representative_name', '').strip(),
                representative_position=request.form.get('representative_position', '').strip(),
                representative_dni=request.form.get('representative_dni', '').strip(),
                representative_phone=request.form.get('representative_phone', '').strip(),
                representative_email=request.form.get('representative_email', '').strip(),
                can_sign_documents=bool(request.form.get('can_sign_documents')),
                created_by=current_user.id
            )
            
            db.session.add(representative)
            db.session.commit()
            
            flash('Representante creado exitosamente', 'success')
            return redirect(url_for('company_config.representatives'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al crear el representante: {str(e)}', 'error')
    
    return render_template('admin/company_config/new_representative.html')

@company_config_bp.route('/representatives/<int:rep_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_representative(rep_id):
    """Editar representante de módulo"""
    representative = ModuleRepresentative.query.get_or_404(rep_id)
    
    if request.method == 'POST':
        try:
            representative.module_name = request.form.get('module_name', '').strip()
            representative.module_code = request.form.get('module_code', '').strip()
            representative.module_description = request.form.get('module_description', '').strip()
            representative.representative_name = request.form.get('representative_name', '').strip()
            representative.representative_position = request.form.get('representative_position', '').strip()
            representative.representative_dni = request.form.get('representative_dni', '').strip()
            representative.representative_phone = request.form.get('representative_phone', '').strip()
            representative.representative_email = request.form.get('representative_email', '').strip()
            representative.can_sign_documents = bool(request.form.get('can_sign_documents'))
            representative.updated_at = datetime.utcnow()
            
            db.session.commit()
            flash('Representante actualizado exitosamente', 'success')
            return redirect(url_for('company_config.representatives'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar el representante: {str(e)}', 'error')
    
    return render_template('admin/company_config/edit_representative.html', representative=representative)

@company_config_bp.route('/representatives/<int:rep_id>/delete', methods=['POST'])
@login_required
def delete_representative(rep_id):
    """Eliminar representante de módulo (soft delete)"""
    try:
        representative = ModuleRepresentative.query.get_or_404(rep_id)
        representative.is_active = False
        representative.updated_at = datetime.utcnow()
        
        db.session.commit()
        flash('Representante eliminado exitosamente', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar el representante: {str(e)}', 'error')
    
    return redirect(url_for('company_config.representatives'))

@company_config_bp.route('/api/company-data')
@login_required
def get_company_data():
    """API para obtener datos de la empresa (para reportes)"""
    company = Company.query.filter_by(is_active=True).first()
    if company:
        return jsonify(company.to_dict())
    return jsonify({}), 404

@company_config_bp.route('/api/representative/<module_code>')
@login_required
def get_representative_by_module(module_code):
    """API para obtener representante por módulo (para reportes)"""
    representative = ModuleRepresentative.query.filter_by(
        module_code=module_code, 
        is_active=True
    ).first()
    
    if representative:
        return jsonify(representative.to_dict())
    return jsonify({}), 404

@company_config_bp.route('/api/representatives')
@login_required
def get_all_representatives():
    """API para obtener todos los representantes activos"""
    representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
    return jsonify([rep.to_dict() for rep in representatives])

