"""
Rutas de Reportes PDF para GUESTMEDICAL
Genera reportes dinámicos sin almacenar archivos
"""

from flask import Blueprint, request, jsonify, Response, current_app, render_template
from flask_login import login_required, current_user
from models.medical_attention import MedicalAttention
from models.patient import Patient
from models.inventory import InventoryItem
from utils.pdf_reports import pdf_generator
from extensions import db
from datetime import datetime, date, timedelta
from sqlalchemy import and_, or_

reports_bp = Blueprint('reports', __name__, url_prefix='/reports')

@reports_bp.route('/', methods=['GET'])
@login_required
def index():
    """
    Página principal de reportes
    
    Returns:
        HTML template
    """
    return render_template('reports/index.html')

@reports_bp.route('/api/medical-attention/<int:attention_id>', methods=['GET'])
@login_required
def generate_medical_attention_report(attention_id):
    """
    Generar reporte PDF de atención médica
    
    Args:
        attention_id: ID de la atención médica
        
    Returns:
        PDF response
    """
    try:
        # Buscar la atención médica
        medical_attention = MedicalAttention.query.get_or_404(attention_id)
        
        # Verificar permisos (opcional: verificar que el usuario tenga acceso)
        # if not current_user.has_permission('view_medical_attention'):
        #     return jsonify({'error': 'No tienes permisos para ver este reporte'}), 403
        
        # Generar PDF
        pdf_buffer = pdf_generator.generate_medical_attention_report(medical_attention)
        
        # Crear respuesta
        response = Response(
            pdf_buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="atencion_medica_{medical_attention.attention_code}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        current_app.logger.error(f"Error generando reporte de atención médica: {str(e)}")
        return jsonify({'error': 'Error generando el reporte'}), 500

@reports_bp.route('/api/inventory/stock', methods=['GET'])
@login_required
def generate_inventory_stock_report():
    """
    Generar reporte PDF de stock de inventario
    
    Query Parameters:
        - category_id: ID de categoría (opcional)
        - low_stock_only: true/false para mostrar solo items con stock bajo
        - out_of_stock_only: true/false para mostrar solo items sin stock
        
    Returns:
        PDF response
    """
    try:
        # Obtener parámetros de consulta
        category_id = request.args.get('category_id', type=int)
        low_stock_only = request.args.get('low_stock_only', 'false').lower() == 'true'
        out_of_stock_only = request.args.get('out_of_stock_only', 'false').lower() == 'true'
        
        # Construir consulta base
        query = InventoryItem.query.filter(InventoryItem.is_active == True)
        
        # Aplicar filtros
        if category_id:
            query = query.filter(InventoryItem.category_id == category_id)
        
        if low_stock_only:
            # Items con stock menor o igual al mínimo
            query = query.filter(InventoryItem.current_stock <= InventoryItem.minimum_stock)
        
        if out_of_stock_only:
            # Items sin stock
            query = query.filter(InventoryItem.current_stock == 0)
        
        # Ordenar por nombre
        inventory_items = query.order_by(InventoryItem.name).all()
        
        # Determinar tipo de reporte
        report_type = "stock"
        if low_stock_only:
            report_type = "low_stock"
        elif out_of_stock_only:
            report_type = "expired"  # Usar el mismo estilo para items sin stock
        
        # Generar PDF
        pdf_buffer = pdf_generator.generate_inventory_report(inventory_items, report_type)
        
        # Crear respuesta
        filename = f"inventario_stock_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        if low_stock_only:
            filename = f"inventario_stock_bajo_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        elif out_of_stock_only:
            filename = f"inventario_sin_stock_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        
        response = Response(
            pdf_buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="{filename}"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        current_app.logger.error(f"Error generando reporte de inventario: {str(e)}")
        return jsonify({'error': 'Error generando el reporte de inventario'}), 500

@reports_bp.route('/api/patients/list', methods=['GET'])
@login_required
def generate_patients_list_report():
    """
    Generar reporte PDF de lista de pacientes
    
    Query Parameters:
        - status: Estado del paciente (opcional)
        - created_from: Fecha de creación desde (YYYY-MM-DD)
        - created_to: Fecha de creación hasta (YYYY-MM-DD)
        
    Returns:
        PDF response
    """
    try:
        # Obtener parámetros de consulta
        status = request.args.get('status')
        created_from = request.args.get('created_from')
        created_to = request.args.get('created_to')
        
        # Construir consulta base
        query = Patient.query.filter(Patient.is_active == True)
        
        # Aplicar filtros
        if status:
            query = query.filter(Patient.status == status)
        
        if created_from:
            try:
                from_date = datetime.strptime(created_from, '%Y-%m-%d').date()
                query = query.filter(Patient.created_at >= from_date)
            except ValueError:
                return jsonify({'error': 'Formato de fecha inválido para created_from'}), 400
        
        if created_to:
            try:
                to_date = datetime.strptime(created_to, '%Y-%m-%d').date()
                query = query.filter(Patient.created_at <= to_date)
            except ValueError:
                return jsonify({'error': 'Formato de fecha inválido para created_to'}), 400
        
        # Obtener pacientes
        patients = query.order_by(Patient.last_name, Patient.first_name).all()
        
        # Generar PDF usando el generador de inventario como base
        # (Podríamos crear un generador específico para pacientes)
        pdf_buffer = pdf_generator.generate_patients_report(patients)
        
        # Crear respuesta
        response = Response(
            pdf_buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="lista_pacientes_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        current_app.logger.error(f"Error generando reporte de pacientes: {str(e)}")
        return jsonify({'error': 'Error generando el reporte de pacientes'}), 500

@reports_bp.route('/api/medical-attentions/summary', methods=['GET'])
@login_required
def generate_medical_attentions_summary_report():
    """
    Generar reporte PDF de resumen de atenciones médicas
    
    Query Parameters:
        - date_from: Fecha desde (YYYY-MM-DD)
        - date_to: Fecha hasta (YYYY-MM-DD)
        - status: Estado de la atención (opcional)
        - doctor_id: ID del doctor (opcional)
        
    Returns:
        PDF response
    """
    try:
        # Obtener parámetros de consulta
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        status = request.args.get('status')
        doctor_id = request.args.get('doctor_id', type=int)
        
        # Construir consulta base
        query = MedicalAttention.query
        
        # Aplicar filtros de fecha
        if date_from:
            try:
                from_date = datetime.strptime(date_from, '%Y-%m-%d')
                query = query.filter(MedicalAttention.start_datetime >= from_date)
            except ValueError:
                return jsonify({'error': 'Formato de fecha inválido para date_from'}), 400
        
        if date_to:
            try:
                to_date = datetime.strptime(date_to, '%Y-%m-%d')
                # Agregar 23:59:59 para incluir todo el día
                to_date = to_date.replace(hour=23, minute=59, second=59)
                query = query.filter(MedicalAttention.start_datetime <= to_date)
            except ValueError:
                return jsonify({'error': 'Formato de fecha inválido para date_to'}), 400
        
        # Aplicar otros filtros
        if status:
            query = query.filter(MedicalAttention.status == status)
        
        if doctor_id:
            query = query.filter(MedicalAttention.doctor_id == doctor_id)
        
        # Obtener atenciones
        medical_attentions = query.order_by(MedicalAttention.start_datetime.desc()).all()
        
        # Generar PDF
        pdf_buffer = pdf_generator.generate_medical_attentions_summary_report(medical_attentions)
        
        # Crear respuesta
        response = Response(
            pdf_buffer.getvalue(),
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'inline; filename="resumen_atenciones_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf"',
                'Content-Type': 'application/pdf'
            }
        )
        
        return response
        
    except Exception as e:
        current_app.logger.error(f"Error generando reporte de resumen de atenciones: {str(e)}")
        return jsonify({'error': 'Error generando el reporte de resumen'}), 500

@reports_bp.route('/api/available-reports', methods=['GET'])
@login_required
def get_available_reports():
    """
    Obtener lista de reportes disponibles
    
    Returns:
        JSON con lista de reportes disponibles
    """
    try:
        reports = [
            {
                'id': 'medical_attention',
                'name': 'Reporte de Atención Médica',
                'description': 'Reporte detallado de una atención médica específica',
                'endpoint': '/api/reports/medical-attention/{attention_id}',
                'parameters': ['attention_id']
            },
            {
                'id': 'inventory_stock',
                'name': 'Reporte de Inventario - Stock',
                'description': 'Reporte de stock de inventario con filtros opcionales',
                'endpoint': '/api/reports/inventory/stock',
                'parameters': ['category_id', 'low_stock_only', 'out_of_stock_only']
            },
            {
                'id': 'patients_list',
                'name': 'Lista de Pacientes',
                'description': 'Reporte de lista de pacientes con filtros',
                'endpoint': '/api/reports/patients/list',
                'parameters': ['status', 'created_from', 'created_to']
            },
            {
                'id': 'medical_attentions_summary',
                'name': 'Resumen de Atenciones Médicas',
                'description': 'Reporte de resumen de atenciones médicas por período',
                'endpoint': '/api/reports/medical-attentions/summary',
                'parameters': ['date_from', 'date_to', 'status', 'doctor_id']
            }
        ]
        
        return jsonify({
            'success': True,
            'reports': reports
        })
        
    except Exception as e:
        current_app.logger.error(f"Error obteniendo reportes disponibles: {str(e)}")
        return jsonify({'error': 'Error obteniendo reportes disponibles'}), 500
