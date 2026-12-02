from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user
from extensions import db
from models.medical_attention import MedicalAttentionLaboratory
from models.medical_attention import MedicalAttention
from models.laboratory import LaboratoryExam
from datetime import datetime

medical_laboratory_bp = Blueprint('medical_laboratory', __name__, url_prefix='/medical/laboratory')

@medical_laboratory_bp.route('/api/add', methods=['POST'])
@login_required
def api_add_laboratory_exam():
    """API para agregar un examen de laboratorio a una atención médica"""
    try:
        data = request.get_json()
        medical_attention_id = data.get('medical_attention_id')
        exam_id = data.get('exam_id')
        price_type = data.get('price_type')
        unit_price = data.get('unit_price')
        quantity = data.get('quantity', 1)

        if not all([medical_attention_id, exam_id, price_type, unit_price]):
            return jsonify({'success': False, 'message': 'Faltan datos requeridos'}), 400

        # Verificar que la atención médica existe
        medical_attention = MedicalAttention.query.get(medical_attention_id)
        if not medical_attention:
            return jsonify({'success': False, 'message': 'Atención médica no encontrada'}), 404

        # Verificar que el examen existe
        exam = LaboratoryExam.query.get(exam_id)
        if not exam:
            return jsonify({'success': False, 'message': 'Examen de laboratorio no encontrado'}), 404

        # Calcular precio total
        total_price = float(unit_price) * int(quantity)

        # Crear el registro
        medical_lab = MedicalAttentionLaboratory(
            medical_attention_id=medical_attention_id,
            laboratory_exam_id=exam_id,
            price_type=price_type,
            unit_price=unit_price,
            quantity=quantity,
            total_price=total_price,
            created_by=current_user.id
        )

        db.session.add(medical_lab)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio agregado exitosamente',
            'data': medical_lab.to_dict()
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al agregar examen: {str(e)}'}), 500

@medical_laboratory_bp.route('/api/remove/<int:medical_lab_id>', methods=['DELETE'])
@login_required
def api_remove_laboratory_exam(medical_lab_id):
    """API para remover un examen de laboratorio de una atención médica"""
    try:
        from utils.realtime_updates import json_response_no_cache
        
        medical_lab = MedicalAttentionLaboratory.query.get_or_404(medical_lab_id)
        
        # Verificar que pertenece al usuario actual o tiene permisos administrativos
        can_modify = (
            medical_lab.created_by == current_user.id or
            current_user.has_role('admin') or
            current_user.has_role('general')
        )
        
        if not can_modify:
            return json_response_no_cache({'success': False, 'message': 'No autorizado'}, 403)

        db.session.delete(medical_lab)
        db.session.commit()

        return json_response_no_cache({
            'success': True,
            'message': 'Examen de laboratorio removido exitosamente'
        })

    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        db.session.rollback()
        return json_response_no_cache({'success': False, 'message': f'Error al remover examen: {str(e)}'}, 500)

@medical_laboratory_bp.route('/api/update/<int:medical_lab_id>', methods=['PUT'])
@login_required
def api_update_laboratory_exam(medical_lab_id):
    """API para actualizar un examen de laboratorio"""
    try:
        medical_lab = MedicalAttentionLaboratory.query.get_or_404(medical_lab_id)
        
        # Verificar que pertenece al usuario actual o tiene permisos administrativos


        # Permitir modificación si:
        # 1. El usuario actual creó el examen, O
        # 2. El usuario actual tiene rol de admin o general
        can_modify = (
            medical_lab.created_by == current_user.id or
            current_user.has_role('admin') or
            current_user.has_role('general')
        )
        
        if not can_modify:
            return jsonify({'success': False, 'message': 'No autorizado'}), 403

        data = request.get_json()
        quantity = data.get('quantity')
        unit_price = data.get('unit_price')
        discount_percentage = data.get('discount_percentage')

        if quantity is not None:
            medical_lab.quantity = int(quantity)
        
        if unit_price is not None:
            medical_lab.unit_price = float(unit_price)
        
        # Manejar descuentos
        if discount_percentage is not None:
            from decimal import Decimal
            medical_lab.discount_percentage = Decimal(str(discount_percentage))
        
        # Recalcular precio total con descuento
        from decimal import Decimal
        subtotal = Decimal(str(medical_lab.unit_price or 0)) * Decimal(str(medical_lab.quantity or 1))
        discount_pct = medical_lab.discount_percentage or Decimal('0')
        discount_amount = subtotal * (discount_pct / Decimal('100'))
        medical_lab.discount_amount = discount_amount
        medical_lab.total_price = subtotal - discount_amount

        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Examen de laboratorio actualizado exitosamente',
            'data': medical_lab.to_dict()
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al actualizar examen: {str(e)}'}), 500

@medical_laboratory_bp.route('/api/attention/<int:medical_attention_id>', methods=['GET'])
@login_required
def api_get_attention_laboratories(medical_attention_id):
    """API para obtener todos los exámenes de laboratorio de una atención médica"""
    try:
        from sqlalchemy.orm import joinedload
        from utils.realtime_updates import json_response_no_cache
        
        medical_attention = MedicalAttention.query.get_or_404(medical_attention_id)
        
        # Cargar con joinedload para evitar lazy loading
        laboratories = MedicalAttentionLaboratory.query.options(
            joinedload(MedicalAttentionLaboratory.laboratory_exam)
        ).filter_by(
            medical_attention_id=medical_attention_id
        ).all()

        # Asegurar que los datos incluyan el nombre correcto
        data = []
        for lab in laboratories:
            lab_dict = lab.to_dict()
            # Asegurar que el nombre esté presente
            if not lab_dict.get('laboratory_exam_name') and lab.laboratory_exam:
                lab_dict['laboratory_exam_name'] = lab.laboratory_exam.name_es or lab.laboratory_exam.exam_code or 'N/A'
            # Agregar también examId para compatibilidad con frontend
            lab_dict['examId'] = lab.laboratory_exam_id
            lab_dict['examName'] = lab_dict.get('laboratory_exam_name', 'N/A')
            data.append(lab_dict)

        return json_response_no_cache({
            'success': True,
            'data': data
        })

    except Exception as e:
        from utils.realtime_updates import json_response_no_cache
        return json_response_no_cache({'success': False, 'message': f'Error al obtener exámenes: {str(e)}'}, 500)

@medical_laboratory_bp.route('/api/clear/<int:medical_attention_id>', methods=['DELETE'])
@login_required
def api_clear_attention_laboratories(medical_attention_id):
    """API para limpiar todos los exámenes de laboratorio de una atención médica"""
    try:
        medical_attention = MedicalAttention.query.get_or_404(medical_attention_id)
        
        # Eliminar todos los exámenes de laboratorio de esta atención
        MedicalAttentionLaboratory.query.filter_by(medical_attention_id=medical_attention_id).delete()
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Exámenes de laboratorio limpiados exitosamente'
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al limpiar exámenes: {str(e)}'}), 500
