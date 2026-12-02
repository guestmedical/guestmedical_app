"""
Módulo de Generación de Reportes PDF para GUESTMEDICAL
Genera reportes dinámicos sin almacenar archivos en el servidor
"""

from io import BytesIO
from html import escape as html_escape
from datetime import datetime, date
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, BaseDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.platypus.flowables import HRFlowable
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from flask import current_app
from models.company import Company, ModuleRepresentative
import os

class PDFReportGenerator:
    """Generador de reportes PDF dinámicos"""
    
    def __init__(self):
        self.styles = getSampleStyleSheet()
        self.setup_custom_styles()
        self.company_data = None
        self.representatives = None
    
    def setup_custom_styles(self):
        """Configurar estilos personalizados para los reportes"""
        # Estilo para el título principal
        self.styles.add(ParagraphStyle(
            name='CustomTitle',
            parent=self.styles['Heading1'],
            fontSize=18,
            spaceAfter=30,
            alignment=TA_CENTER,
            textColor=colors.darkblue
        ))
        
        # Estilo para subtítulos
        self.styles.add(ParagraphStyle(
            name='CustomSubtitle',
            parent=self.styles['Heading2'],
            fontSize=14,
            spaceAfter=12,
            alignment=TA_LEFT,
            textColor=colors.darkblue
        ))
        
        # Estilo para información del paciente
        self.styles.add(ParagraphStyle(
            name='PatientInfo',
            parent=self.styles['Normal'],
            fontSize=10,
            spaceAfter=6,
            alignment=TA_LEFT
        ))
        
        # Estilo para datos de la atención
        self.styles.add(ParagraphStyle(
            name='AttentionInfo',
            parent=self.styles['Normal'],
            fontSize=9,
            spaceAfter=4,
            alignment=TA_LEFT
        ))
    
    def _get_company_data(self):
        """Obtener datos de la empresa desde la base de datos"""
        if self.company_data is not None:
            return self.company_data
            
        try:
            from extensions import db
            company = Company.query.filter_by(is_active=True).first()
            self.company_data = company.to_dict() if company else {}
            return self.company_data
        except Exception as e:
            current_app.logger.error(f"Error obteniendo datos de empresa: {str(e)}")
            self.company_data = {}
            return self.company_data
    
    def _get_representatives(self):
        """Obtener representantes por módulo desde la base de datos"""
        if self.representatives is not None:
            return self.representatives
            
        try:
            from extensions import db
            representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
            self.representatives = {rep.module_code: rep.to_dict() for rep in representatives}
            return self.representatives
        except Exception as e:
            current_app.logger.error(f"Error obteniendo representantes: {str(e)}")
            self.representatives = {}
            return self.representatives
    
    def _get_representative_by_module(self, module_code):
        """Obtener representante específico por código de módulo"""
        representatives = self._get_representatives()
        return representatives.get(module_code, {})
    
    def _create_company_header(self):
        """Crear header con datos de la empresa"""
        elements = []
        company_data = self._get_company_data()
        
        if company_data:
            # Nombre comercial de la empresa
            if company_data.get('commercial_name'):
                elements.append(Paragraph(
                    f"<b>{company_data['commercial_name']}</b>", 
                    self.styles['CustomSubtitle']
                ))
            
            # Razón social
            if company_data.get('business_name'):
                elements.append(Paragraph(
                    f"Razón Social: {company_data['business_name']}", 
                    self.styles['Normal']
                ))
            
            # RUC
            if company_data.get('ruc'):
                elements.append(Paragraph(
                    f"RUC: {company_data['ruc']}", 
                    self.styles['Normal']
                ))
            
            # Dirección
            if company_data.get('address'):
                elements.append(Paragraph(
                    f"Dirección: {company_data['address']}", 
                    self.styles['Normal']
                ))
            
            # Teléfono y email
            contact_info = []
            if company_data.get('phone'):
                contact_info.append(f"Tel: {company_data['phone']}")
            if company_data.get('email'):
                contact_info.append(f"Email: {company_data['email']}")
            
            if contact_info:
                elements.append(Paragraph(
                    " | ".join(contact_info), 
                    self.styles['Normal']
                ))
            
            elements.append(HRFlowable(width="100%", thickness=1, lineCap='round', color=colors.grey))
        else:
            # Header por defecto si no hay datos de empresa
            elements.append(Paragraph(
                "<b>GUEST MEDICAL ASSISTANCE</b>", 
                self.styles['CustomSubtitle']
            ))
            elements.append(HRFlowable(width="100%", thickness=1, lineCap='round', color=colors.grey))
        
        return elements
    
    def generate_medical_attention_report(self, medical_attention):
        """
        Generar reporte de atención médica
        
        Args:
            medical_attention: Objeto MedicalAttention
            
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=18)
        
        # Contenido del reporte
        story = []
        
        # Header con datos de la empresa
        story.extend(self._create_company_header())
        story.append(Spacer(1, 20))
        
        # Título del reporte
        story.append(Paragraph("REPORTE DE ATENCIÓN MÉDICA", self.styles['CustomTitle']))
        story.append(Spacer(1, 12))
        
        # Información de la atención
        story.append(self._create_attention_header(medical_attention))
        story.append(Spacer(1, 20))
        
        # Información del paciente
        if medical_attention.patient:
            story.extend(self._create_patient_section(medical_attention.patient))
            story.append(Spacer(1, 20))
        
        # Servicios
        if medical_attention.attention_services.count() > 0:
            story.extend(self._create_services_section(medical_attention))
            story.append(Spacer(1, 20))
        
        # Fórmulas
        if medical_attention.attention_formulas.count() > 0:
            story.extend(self._create_formulas_section(medical_attention))
            story.append(Spacer(1, 20))
        
        # Inventario utilizado
        if medical_attention.attention_inventory.count() > 0:
            story.extend(self._create_inventory_section(medical_attention))
            story.append(Spacer(1, 20))
        
        # Laboratorios
        if medical_attention.attention_laboratories.count() > 0:
            story.extend(self._create_laboratory_section(medical_attention))
            story.append(Spacer(1, 20))
        
        # Resumen de costos
        story.extend(self._create_cost_summary(medical_attention))
        story.append(Spacer(1, 20))
        
        # Diagnósticos
        if hasattr(medical_attention, 'diagnoses') and len(medical_attention.diagnoses) > 0:
            story.extend(self._create_diagnoses_section(medical_attention))
            story.append(Spacer(1, 20))
        
        # Información adicional
        story.extend(self._create_additional_info(medical_attention))
        
        # Construir PDF
        doc.build(story)
        buffer.seek(0)
        return buffer
    
    def _create_attention_header(self, medical_attention):
        """Crear encabezado con información de la atención"""
        data = [
            ['Código de Atención:', medical_attention.attention_code or 'N/A'],
            ['Fecha de Inicio:', medical_attention.start_datetime.strftime('%d/%m/%Y %H:%M') if medical_attention.start_datetime else 'N/A'],
            ['Fecha de Fin:', medical_attention.end_datetime.strftime('%d/%m/%Y %H:%M') if medical_attention.end_datetime else 'N/A'],
            ['Estado:', medical_attention.get_status_display()],
            ['Tipo de Atención:', medical_attention.attention_type or 'N/A'],
            ['Ubicación:', medical_attention.location_name or 'N/A'],
            ['Es Emergencia:', 'Sí' if medical_attention.is_emergency else 'No']
        ]
        
        if medical_attention.is_emergency and medical_attention.emergency_service:
            data.append(['Servicio de Emergencia:', medical_attention.emergency_service])
        
        table = Table(data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (1, 0), (1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        return table
    
    def _create_patient_section(self, patient):
        """Crear sección de información del paciente"""
        story = []
        story.append(Paragraph("INFORMACIÓN DEL PACIENTE", self.styles['CustomSubtitle']))
        
        data = [
            ['Código:', patient.patient_code or 'N/A'],
            ['Nombre Completo:', patient.full_name],
            ['Fecha de Nacimiento:', patient.date_of_birth.strftime('%d/%m/%Y') if patient.date_of_birth else 'N/A'],
            ['Edad:', str(patient.age) if patient.age else 'N/A'],
            ['Género:', patient.get_gender_display()],
            ['Identificación:', patient.identification or 'N/A'],
            ['Teléfono:', patient.phone or 'N/A'],
            ['Email:', patient.email or 'N/A'],
            ['Dirección:', patient.address or 'N/A'],
            ['Tipo de Sangre:', patient.blood_type or 'N/A']
        ]
        
        if patient.allergies:
            data.append(['Alergias:', patient.allergies])
        
        if patient.chronic_conditions:
            data.append(['Condiciones Crónicas:', patient.chronic_conditions])
        
        if patient.current_medications:
            data.append(['Medicamentos Actuales:', patient.current_medications])
        
        table = Table(data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.lightblue),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('BACKGROUND', (1, 0), (1, -1), colors.lightgrey),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_services_section(self, medical_attention):
        """Crear sección de servicios"""
        story = []
        story.append(Paragraph("SERVICIOS MÉDICOS", self.styles['CustomSubtitle']))
        
        # Encabezados de la tabla
        data = [['Servicio', 'Cantidad', 'Precio Unit.', 'Descuento', 'Total', 'Estado']]
        
        # Datos de servicios
        for service in medical_attention.attention_services:
            discount_percentage = float(getattr(service, 'discount_percentage', None) or 0)
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            data.append([
                service.service.name_es if service.service else 'N/A',
                str(service.quantity),
                f"${service.unit_price:.2f}" if service.unit_price else '$0.00',
                discount_text,
                f"${service.total_price:.2f}" if service.total_price else '$0.00',
                service.get_status_display()
            ])
        
        table = Table(data, colWidths=[2*inch, 0.7*inch, 0.9*inch, 0.7*inch, 0.9*inch, 0.8*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_formulas_section(self, medical_attention):
        """Crear sección de fórmulas"""
        story = []
        story.append(Paragraph("FÓRMULAS MÉDICAS", self.styles['CustomSubtitle']))
        
        data = [['Fórmula', 'Cantidad', 'Precio Unit.', 'Descuento', 'Total', 'Notas']]
        
        for formula in medical_attention.attention_formulas:
            discount_percentage = float(getattr(formula, 'discount_percentage', None) or 0)
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            data.append([
                formula.formula.name if formula.formula else 'N/A',
                str(formula.quantity),
                f"${formula.unit_price:.2f}" if formula.unit_price else '$0.00',
                discount_text,
                f"${formula.total_price:.2f}" if formula.total_price else '$0.00',
                formula.notes or 'N/A'
            ])
        
        table = Table(data, colWidths=[1.8*inch, 0.7*inch, 0.9*inch, 0.7*inch, 0.9*inch, 1.2*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkgreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.lightgreen),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_inventory_section(self, medical_attention):
        """Crear sección de inventario utilizado"""
        story = []
        story.append(Paragraph("INVENTARIO UTILIZADO", self.styles['CustomSubtitle']))
        
        data = [['Item', 'Cantidad', 'Precio Unit.', 'Descuento', 'Total', 'Notas']]
        
        for inventory in medical_attention.attention_inventory:
            discount_percentage = float(getattr(inventory, 'discount_percentage', None) or 0)
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            data.append([
                inventory.inventory_item.name if inventory.inventory_item else 'N/A',
                str(inventory.quantity),
                f"${inventory.unit_price:.2f}" if inventory.unit_price else '$0.00',
                discount_text,
                f"${inventory.total_price:.2f}" if inventory.total_price else '$0.00',
                inventory.notes or 'N/A'
            ])
        
        table = Table(data, colWidths=[1.8*inch, 0.7*inch, 0.9*inch, 0.7*inch, 0.9*inch, 1.2*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkorange),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.lightyellow),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_laboratory_section(self, medical_attention):
        """Crear sección de laboratorios"""
        story = []
        story.append(Paragraph("EXÁMENES DE LABORATORIO", self.styles['CustomSubtitle']))
        
        data = [['Examen', 'Cantidad', 'Precio Unit.', 'Descuento', 'Total', 'Tipo Precio']]
        
        for lab in medical_attention.attention_laboratories:
            discount_percentage = float(getattr(lab, 'discount_percentage', None) or 0)
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            data.append([
                lab.laboratory_exam.name_es if lab.laboratory_exam else 'N/A',
                str(lab.quantity),
                f"${lab.unit_price:.2f}" if lab.unit_price else '$0.00',
                discount_text,
                f"${lab.total_price:.2f}" if lab.total_price else '$0.00',
                lab.price_type or 'N/A'
            ])
        
        table = Table(data, colWidths=[1.8*inch, 0.7*inch, 0.9*inch, 0.7*inch, 0.9*inch, 1.2*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.purple),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.lavender),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_cost_summary(self, medical_attention):
        """Crear resumen de costos"""
        story = []
        story.append(Paragraph("RESUMEN DE COSTOS", self.styles['CustomSubtitle']))
        
        # Calcular totales
        services_total = sum(float(s.total_price or 0) for s in medical_attention.attention_services)
        formulas_total = sum(float(f.total_price or 0) for f in medical_attention.attention_formulas)
        inventory_total = sum(float(i.total_price or 0) for i in medical_attention.attention_inventory)
        laboratory_total = sum(float(l.total_price or 0) for l in medical_attention.attention_laboratories)
        
        total_cost = services_total + formulas_total + inventory_total + laboratory_total
        
        data = [
            ['Servicios Médicos:', f"${services_total:.2f}"],
            ['Fórmulas:', f"${formulas_total:.2f}"],
            ['Inventario:', f"${inventory_total:.2f}"],
            ['Laboratorios:', f"${laboratory_total:.2f}"],
            ['', ''],
            ['TOTAL GENERAL:', f"${total_cost:.2f}"]
        ]
        
        table = Table(data, colWidths=[3*inch, 1.5*inch])
        table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (0, -2), 'Helvetica'),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_diagnoses_section(self, medical_attention):
        """Crear sección de diagnósticos"""
        story = []
        story.append(Paragraph("DIAGNÓSTICOS", self.styles['CustomSubtitle']))
        
        data = [['Tipo', 'Código', 'Descripción', 'Severidad', 'Estado']]
        
        for diagnosis in medical_attention.diagnoses:
            data.append([
                diagnosis.get_type_display(),
                diagnosis.diagnosis_code or 'N/A',
                diagnosis.diagnosis_description[:50] + '...' if len(diagnosis.diagnosis_description) > 50 else diagnosis.diagnosis_description,
                diagnosis.get_severity_display() or 'N/A',
                diagnosis.get_status_display()
            ])
        
        table = Table(data, colWidths=[1*inch, 1*inch, 2.5*inch, 1*inch, 1*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkred),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.lightcoral),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def _create_additional_info(self, medical_attention):
        """Crear información adicional"""
        story = []
        story.append(Paragraph("INFORMACIÓN ADICIONAL", self.styles['CustomSubtitle']))
        
        data = [
            ['Creado por:', f"Usuario ID: {medical_attention.created_by}"],
            ['Fecha de Creación:', medical_attention.created_at.strftime('%d/%m/%Y %H:%M') if medical_attention.created_at else 'N/A'],
            ['Última Actualización:', medical_attention.updated_at.strftime('%d/%m/%Y %H:%M') if medical_attention.updated_at else 'N/A'],
            ['Duración (minutos):', str(medical_attention.duration_minutes) if medical_attention.duration_minutes else 'N/A']
        ]
        
        # Agregar información del representante del módulo
        representative = self._get_representative_by_module('MEDICAL_ATTENTION')
        if representative and representative.get('can_sign_documents'):
            data.extend([
                ['', ''],
                ['Representante Médico:', representative.get('representative_name', 'N/A')],
                ['Cargo:', representative.get('representative_position', 'N/A')]
            ])
        
        table = Table(data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('BACKGROUND', (1, 0), (1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        return story
    
    def generate_inventory_report(self, inventory_items, report_type="stock"):
        """
        Generar reporte de inventario
        
        Args:
            inventory_items: Lista de items de inventario
            report_type: Tipo de reporte (stock, low_stock, expired)
            
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=18)
        
        story = []
        
        # Título según tipo de reporte
        title_map = {
            "stock": "REPORTE DE INVENTARIO - STOCK GENERAL",
            "low_stock": "REPORTE DE INVENTARIO - STOCK BAJO",
            "expired": "REPORTE DE INVENTARIO - PRODUCTOS VENCIDOS"
        }
        
        story.append(Paragraph(title_map.get(report_type, "REPORTE DE INVENTARIO"), self.styles['CustomTitle']))
        story.append(Spacer(1, 12))
        
        # Información del reporte
        story.append(Paragraph(f"Fecha de generación: {datetime.now().strftime('%d/%m/%Y %H:%M')}", self.styles['Normal']))
        story.append(Spacer(1, 20))
        
        # Tabla de inventario
        data = [['Código', 'Nombre', 'Stock Actual', 'Stock Mín.', 'Precio', 'Estado']]
        
        for item in inventory_items:
            status = "Bajo Stock" if item.is_low_stock() else "Normal"
            if item.is_out_of_stock():
                status = "Sin Stock"
            
            data.append([
                item.item_code or 'N/A',
                item.name,
                str(item.get_current_stock()),
                str(item.minimum_stock),
                f"${item.sale_price:.2f}" if item.sale_price else '$0.00',
                status
            ])
        
        table = Table(data, colWidths=[1*inch, 2.5*inch, 0.8*inch, 0.8*inch, 1*inch, 1*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        
        # Resumen
        story.append(Spacer(1, 20))
        total_items = len(inventory_items)
        low_stock_items = sum(1 for item in inventory_items if item.is_low_stock())
        out_of_stock_items = sum(1 for item in inventory_items if item.is_out_of_stock())
        
        summary_data = [
            ['Total de Items:', str(total_items)],
            ['Items con Stock Bajo:', str(low_stock_items)],
            ['Items Sin Stock:', str(out_of_stock_items)]
        ]
        
        summary_table = Table(summary_data, colWidths=[2*inch, 1*inch])
        summary_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 0), (-1, -1), colors.lightblue),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(summary_table)
        
        doc.build(story)
        buffer.seek(0)
        return buffer
    
    def generate_patients_report(self, patients):
        """
        Generar reporte de lista de pacientes
        
        Args:
            patients: Lista de pacientes
            
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=18)
        
        story = []
        
        # Título
        story.append(Paragraph("LISTA DE PACIENTES", self.styles['CustomTitle']))
        story.append(Spacer(1, 12))
        
        # Información del reporte
        story.append(Paragraph(f"Fecha de generación: {datetime.now().strftime('%d/%m/%Y %H:%M')}", self.styles['Normal']))
        story.append(Spacer(1, 20))
        
        # Tabla de pacientes
        data = [['Código', 'Nombre Completo', 'Edad', 'Género', 'Teléfono', 'Email', 'Estado']]
        
        for patient in patients:
            data.append([
                patient.patient_code or 'N/A',
                patient.full_name,
                str(patient.age) if patient.age else 'N/A',
                patient.get_gender_display(),
                patient.phone or 'N/A',
                patient.email or 'N/A',
                patient.status or 'Activo'
            ])
        
        table = Table(data, colWidths=[1*inch, 2*inch, 0.6*inch, 0.8*inch, 1.2*inch, 1.5*inch, 0.8*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        
        # Resumen
        story.append(Spacer(1, 20))
        total_patients = len(patients)
        
        summary_data = [
            ['Total de Pacientes:', str(total_patients)],
            ['Pacientes Activos:', str(sum(1 for p in patients if p.is_active))],
            ['Pacientes Inactivos:', str(sum(1 for p in patients if not p.is_active))]
        ]
        
        summary_table = Table(summary_data, colWidths=[2*inch, 1*inch])
        summary_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 0), (-1, -1), colors.lightblue),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(summary_table)
        
        doc.build(story)
        buffer.seek(0)
        return buffer
    
    def generate_medical_attentions_summary_report(self, medical_attentions):
        """
        Generar reporte de resumen de atenciones médicas
        
        Args:
            medical_attentions: Lista de atenciones médicas
            
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=18)
        
        story = []
        
        # Título
        story.append(Paragraph("RESUMEN DE ATENCIONES MÉDICAS", self.styles['CustomTitle']))
        story.append(Spacer(1, 12))
        
        # Información del reporte
        story.append(Paragraph(f"Fecha de generación: {datetime.now().strftime('%d/%m/%Y %H:%M')}", self.styles['Normal']))
        story.append(Spacer(1, 20))
        
        # Tabla de atenciones
        data = [['Código', 'Paciente', 'Doctor', 'Fecha', 'Estado', 'Costo Total']]
        
        for attention in medical_attentions:
            patient_name = attention.patient.full_name if attention.patient else 'N/A'
            doctor_name = f"{attention.doctor.first_name} {attention.doctor.last_name}" if attention.doctor else 'N/A'
            start_date = attention.start_datetime.strftime('%d/%m/%Y %H:%M') if attention.start_datetime else 'N/A'
            total_cost = attention.calculate_total_cost()
            
            data.append([
                attention.attention_code or 'N/A',
                patient_name,
                doctor_name,
                start_date,
                attention.get_status_display(),
                f"${total_cost:.2f}"
            ])
        
        table = Table(data, colWidths=[1*inch, 2*inch, 1.5*inch, 1.2*inch, 1*inch, 1*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkgreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.lightgreen),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(table)
        
        # Resumen estadístico
        story.append(Spacer(1, 20))
        total_attentions = len(medical_attentions)
        total_cost = sum(attention.calculate_total_cost() for attention in medical_attentions)
        
        # Contar por estado
        status_counts = {}
        for attention in medical_attentions:
            status = attention.get_status_display()
            status_counts[status] = status_counts.get(status, 0) + 1
        
        summary_data = [
            ['Total de Atenciones:', str(total_attentions)],
            ['Costo Total:', f"${total_cost:.2f}"],
            ['Costo Promedio:', f"${total_cost/total_attentions:.2f}" if total_attentions > 0 else '$0.00']
        ]
        
        # Agregar conteos por estado
        for status, count in status_counts.items():
            summary_data.append([f'Atenciones {status}:', str(count)])
        
        summary_table = Table(summary_data, colWidths=[2*inch, 1.5*inch])
        summary_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 0), (-1, -1), colors.lightblue),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(summary_table)
        
        doc.build(story)
        buffer.seek(0)
        return buffer
    
    def generate_proforma_pdf(self, medical_attention):
        """
        Generar Proforma/Prefactura en PDF - Versión simplificada y robusta
        
        Args:
            medical_attention: Objeto MedicalAttention
            
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        
        # Asegurar que ParagraphStyle esté disponible en el scope local
        from reportlab.lib.styles import ParagraphStyle
        
        # Usar BaseDocTemplate con footer fijo en todas las páginas
        from reportlab.platypus import Frame, PageTemplate
        
        class ProformaDoc(BaseDocTemplate):
            def __init__(self, buffer, pdf_generator):
                BaseDocTemplate.__init__(self, buffer, 
                    rightMargin=0.5*inch, leftMargin=0.5*inch, 
                    topMargin=0.5*inch, bottomMargin=2*inch)  # Más espacio para footer cómodo
                self.pdf_generator = pdf_generator

                # ✅ Crear un marco (Frame) que delimite el área de contenido
                frame = Frame(
                    self.leftMargin,
                    self.bottomMargin,
                    self.width,
                    self.height,  # Área completa del contenido
                    id='normal'
                )

                # ✅ Crear y agregar el PageTemplate con el frame
                template = PageTemplate(id='proforma', frames=[frame])
                self.addPageTemplates([template])
                
            def afterPage(self):
                """Dibujar footer después de cada página"""
                self.canv.saveState()
                company_data = self.pdf_generator._get_company_data() or {}
                
                # Footer completo y estético
                footer_y = 0.7*inch  # Más espacio para footer
                
                # Línea azul
                self.canv.setStrokeColor(colors.HexColor('#1e3a8a'))
                self.canv.setLineWidth(1)
                self.canv.line(0.5*inch, footer_y, 7.5*inch, footer_y)

                # Información empresa organizada en múltiples líneas
                y_pos = footer_y - 0.15*inch  # Más espacio entre líneas
                
                # Línea 1: Nombre de la empresa (centrado)
                business_name = company_data.get('business_name') or company_data.get('commercial_name') or ''
                if business_name:
                    self.canv.setFont('Helvetica-Bold', 10)
                    self.canv.setFillColor(colors.HexColor('#1e3a8a'))
                    # Centrar texto: (ancho_página / 2) - (ancho_texto / 2)
                    text_width = self.canv.stringWidth(str(business_name), 'Helvetica-Bold', 10)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)  # Página menos márgenes
                    self.canv.drawString(x_center, y_pos, str(business_name))
                    y_pos -= 0.14*inch
                
                # Línea 2: RUC (centrado)
                if company_data.get('ruc'):
                    self.canv.setFont('Helvetica', 7)
                    self.canv.setFillColor(colors.grey)
                    ruc_text = f"RUC: {company_data['ruc']}"
                    text_width = self.canv.stringWidth(ruc_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, ruc_text)
                    y_pos -= 0.12*inch
                
                # Línea 3: Dirección (centrado)
                if company_data.get('address'):
                    address_text = str(company_data.get('address', ''))
                    text_width = self.canv.stringWidth(address_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, address_text)
                    y_pos -= 0.12*inch
                
                # Línea 4: Teléfono, Email y Website (centrado)
                contact_info = []
                if company_data.get('phone'):
                    contact_info.append(f"Tel: {company_data['phone']}")
                if company_data.get('email'):
                    contact_info.append(f"Email: {company_data['email']}")
                if company_data.get('website'):
                    contact_info.append(f"Web: {company_data['website']}")
                
                if contact_info:
                    contact_text = " | ".join(contact_info)
                    text_width = self.canv.stringWidth(contact_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, contact_text)
                
                self.canv.restoreState()
        
        doc = ProformaDoc(buffer, self)
        story = []
        
        # Título del documento (sin header de empresa arriba)
        title_style = ParagraphStyle(
            name='ProformaTitle',
            parent=self.styles['CustomTitle'],
            fontSize=20,
            textColor=colors.HexColor('#1e3a8a'),
            spaceAfter=20
        )
        story.append(Paragraph("PROFORMA / PREFACTURA", title_style))
        story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#1e3a8a')))
        story.append(Spacer(1, 12))
        
        # Información combinada de atención y paciente en dos columnas
        try:
            patient = medical_attention.patient
            attention_date = medical_attention.start_datetime.strftime('%d/%m/%Y') if medical_attention.start_datetime else 'N/A'
            doctor_name = f"Dr. {medical_attention.doctor.first_name} {medical_attention.doctor.last_name}" if medical_attention.doctor else 'N/A'
            
            # Obtener nombre del hotel
            hotel_name = medical_attention.location_name or 'N/A'
            
            # Crear tabla con dos columnas: Atención (izquierda) y Paciente (derecha)
            combined_data = [
                # Encabezados de columnas
                [Paragraph('<b><font color="white">DATOS DE LA ATENCIÓN</font></b>', self.styles['Normal']), 
                 Paragraph('<b><font color="white">DATOS DEL PACIENTE</font></b>', self.styles['Normal'])],
                # Fila 1
                [Paragraph(f'<b>Código:</b> {medical_attention.attention_code or "N/A"}', self.styles['PatientInfo']),
                 Paragraph(f'<b>Paciente:</b> {patient.full_name if patient else "N/A"}', self.styles['PatientInfo'])],
                # Fila 2
                [Paragraph(f'<b>Fecha:</b> {attention_date}', self.styles['PatientInfo']),
                 Paragraph(f'<b>Identificación:</b> {patient.identification if patient else "N/A"}', self.styles['PatientInfo'])],
                # Fila 3
                [Paragraph(f'<b>Doctor:</b> {doctor_name}', self.styles['PatientInfo']),
                 Paragraph(f'<b>Teléfono:</b> {patient.phone if patient and patient.phone else "N/A"}', self.styles['PatientInfo'])],
                # Fila 4
                [Paragraph(f'<b>Hotel:</b> {hotel_name}', self.styles['PatientInfo']),
                 Paragraph(f'<b>Email:</b> {patient.email if patient and patient.email else "N/A"}', self.styles['PatientInfo'])],
                # Fila 5
                [Paragraph('', self.styles['PatientInfo']),
                 Paragraph(f'<b>Dirección:</b> {patient.address if patient and patient.address else "N/A"}', self.styles['PatientInfo'])],
                # Fila 6 (sin Estado, solo edad)
                [Paragraph('', self.styles['PatientInfo']),
                 Paragraph(f'<b>Edad:</b> {patient.age if patient and hasattr(patient, "age") and patient.age else "N/A"} años', self.styles['PatientInfo'])]
            ]
            
            combined_table = Table(combined_data, colWidths=[3.25*inch, 3.25*inch])
            
            # Estilos ULTRA simplificados - solo header
            table_style = [
                ('BACKGROUND', (0, 0), (1, 0), colors.HexColor('#1e3a8a')),
                ('TEXTCOLOR', (0, 0), (1, 0), colors.whitesmoke),
                ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (1, 0), 10)
            ]
            
            # Aplicar estilos solo si la tabla tiene datos suficientes
            combined_table.setStyle(TableStyle(table_style))
            story.append(combined_table)
        except Exception as e:
            current_app.logger.error(f"Error creando tabla de datos: {str(e)}")
            # Si hay error, agregar datos simples en lugar de la tabla
            story.append(Paragraph(f"Código: {medical_attention.attention_code or 'N/A'}", self.styles['Normal']))
            story.append(Paragraph(f"Fecha: {attention_date}", self.styles['Normal']))
        story.append(Spacer(1, 20))
        
        # Detalle de servicios y productos
        story.append(Paragraph("DETALLE DE SERVICIOS Y PRODUCTOS", self.styles['CustomSubtitle']))
        story.append(Spacer(1, 8))
        
        current_app.logger.info("=" * 80)
        current_app.logger.info("INICIANDO CONSTRUCCIÓN DE TABLA DE ITEMS PARA PROFORMA")
        current_app.logger.info(f"Atención ID: {medical_attention.id}, Código: {medical_attention.attention_code}")
        current_app.logger.info("=" * 80)
        
        # USAR EXACTAMENTE LAS MISMAS RELACIONES QUE USA EL TEMPLATE
        # Esto asegura que obtengamos exactamente los mismos items que se muestran en la web
        
        # Servicios - usar relación lazy directamente (como en el template)
        services_list = list(medical_attention.attention_services.all()) if hasattr(medical_attention.attention_services, 'all') else list(medical_attention.attention_services)
        current_app.logger.info(f"[VALIDACIÓN] Servicios encontrados (relación lazy): {len(services_list)}")
        for s in services_list:
            current_app.logger.info(f"  - Servicio ID: {s.id}, Service ID: {s.service_id}, Precio: {s.unit_price or s.total_price}")
        
        # Inventario - usar relación lazy directamente (como en el template)
        inventory_list = list(medical_attention.attention_inventory.all()) if hasattr(medical_attention.attention_inventory, 'all') else list(medical_attention.attention_inventory)
        current_app.logger.info(f"[VALIDACIÓN] Items de inventario encontrados (relación lazy): {len(inventory_list)}")
        for inv in inventory_list:
            current_app.logger.info(f"  - Inventario ID: {inv.id}, Item ID: {inv.inventory_item_id}, Cantidad: {inv.quantity}, Precio: {inv.unit_price}")
        
        # Fórmulas - usar relación lazy directamente (como en el template)
        formulas_list = list(medical_attention.attention_formulas.all()) if hasattr(medical_attention.attention_formulas, 'all') else list(medical_attention.attention_formulas)
        current_app.logger.info(f"[VALIDACIÓN] Fórmulas encontradas (relación lazy): {len(formulas_list)}")
        for f in formulas_list:
            current_app.logger.info(f"  - Fórmula ID: {f.id}, Formula ID: {f.formula_id}, Cantidad: {f.quantity}")
        
        # Laboratorios - usar relación lazy directamente (como en el template que usa .all())
        labs_list = list(medical_attention.attention_laboratories.all()) if hasattr(medical_attention.attention_laboratories, 'all') else list(medical_attention.attention_laboratories)
        current_app.logger.info(f"[VALIDACIÓN] Laboratorios encontrados (relación lazy): {len(labs_list)}")
        for lab in labs_list:
            current_app.logger.info(f"  - Laboratorio ID: {lab.id}, Exam ID: {lab.laboratory_exam_id}, Cantidad: {lab.quantity}, Precio: {lab.unit_price}")
        
        # Medicamentos fuera de inventario - usar backref directamente (como en el template)
        out_items_list = list(medical_attention.out_of_inventory_items) if hasattr(medical_attention.out_of_inventory_items, '__iter__') else []
        current_app.logger.info(f"[VALIDACIÓN] Medicamentos fuera de inventario encontrados (backref): {len(out_items_list)}")
        for oi in out_items_list:
            current_app.logger.info(f"  - Out Inv ID: {oi.id}, Nombre: {oi.medication_name}, Cantidad: {oi.quantity}, Precio Unit: {oi.unit_price}, Total: {oi.total_price}, is_priced: {oi.is_priced}")
        
        # Equipos médicos del inventario - SIEMPRE cargar directamente desde la BD
        # No confiar en la lista pre-cargada porque puede no estar completa
        # NO FILTRAR por status - incluir TODOS los equipos (in_use, finished, etc.)
        from models.medical_attention import MedicalAttentionEquipment
        from sqlalchemy.orm import joinedload
        equipment_list = MedicalAttentionEquipment.query.options(
            joinedload(MedicalAttentionEquipment.inventory_item),
            joinedload(MedicalAttentionEquipment.emergency_bag_item)
        ).filter_by(medical_attention_id=medical_attention.id).all()
        
        # También verificar si hay una lista pre-cargada y comparar
        pre_loaded_list = getattr(medical_attention, '_equipment_list', [])
        if len(pre_loaded_list) != len(equipment_list):
            current_app.logger.warning(f"[ADVERTENCIA] Lista pre-cargada tiene {len(pre_loaded_list)} equipos, pero BD tiene {len(equipment_list)}. Usando datos de BD.")
        
        current_app.logger.info(f"[VALIDACIÓN] Equipos del inventario encontrados en BD: {len(equipment_list)}")
        current_app.logger.info(f"[VALIDACIÓN] Query ejecutado: MedicalAttentionEquipment.query.filter_by(medical_attention_id={medical_attention.id}).all()")
        for eq in equipment_list:
            # Calcular total_cost para asegurar que esté actualizado
            eq.calculate_total_cost()
            inventory_item_name = eq.inventory_item.name if eq.inventory_item else 'N/A'
            status = getattr(eq, 'status', 'N/A')
            current_app.logger.info(f"  - Equipo ID: {eq.id}, Item ID: {eq.inventory_item_id}, Nombre: {inventory_item_name}, Status: {status}, Costo Total: {eq.total_cost}, Horas: {eq.actual_usage_hours}, Costo/Hora: {eq.hourly_cost}, Descuento: {eq.discount_percentage or 0}%")
        
        # Equipos médicos externos - SIEMPRE cargar directamente desde la BD
        # No confiar en la lista pre-cargada porque puede no estar completa
        from models.medical_attention import MedicalAttentionExternalEquipment
        external_equipment_list = MedicalAttentionExternalEquipment.query.filter_by(medical_attention_id=medical_attention.id).all()
        
        # También verificar si hay una lista pre-cargada y comparar
        pre_loaded_external = getattr(medical_attention, '_external_equipment_list', [])
        if len(pre_loaded_external) != len(external_equipment_list):
            current_app.logger.warning(f"[ADVERTENCIA] Lista pre-cargada externa tiene {len(pre_loaded_external)} equipos, pero BD tiene {len(external_equipment_list)}. Usando datos de BD.")
        
        current_app.logger.info(f"[VALIDACIÓN] Equipos externos encontrados en BD: {len(external_equipment_list)}")
        for eq in external_equipment_list:
            current_app.logger.info(f"  - Equipo Externo ID: {eq.id}, Nombre: {eq.equipment_name}, Costo Total: {eq.total_cost}")
        
        current_app.logger.info("-" * 80)
        current_app.logger.info(f"RESUMEN TOTAL: {len(services_list)} servicios + {len(inventory_list)} inventario + {len(formulas_list)} fórmulas + {len(labs_list)} laboratorios + {len(out_items_list)} fuera de inventario + {len(equipment_list)} equipos + {len(external_equipment_list)} equipos externos = {len(services_list) + len(inventory_list) + len(formulas_list) + len(labs_list) + len(out_items_list) + len(equipment_list) + len(external_equipment_list)} items")
        current_app.logger.info("-" * 80)
        
        # Tabla de items
        # USAR EXACTAMENTE LA MISMA LÓGICA QUE EL TEMPLATE show.html
        items_data = [['#', 'Descripción', 'Cantidad', 'Precio Unit.', 'Descuento', 'Subtotal']]
        item_number = 1
        subtotal_general = 0
        taxable_subtotal = 0  # Monto sobre el que se aplicará IVA (solo servicios elegibles)
        
        # ========== SERVICIOS ==========
        # Usar exactamente la misma lógica que el template
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(services_list)} servicios")
            for service_item in services_list:
                if not service_item:
                    current_app.logger.warning(f"  - Servicio item es None, saltando")
                    continue
                
                # Cargar la relación service si no está cargada
                if not hasattr(service_item, 'service') or service_item.service is None:
                    from models.service import Service
                    service_item.service = Service.query.get(service_item.service_id)
                    if not service_item.service:
                        current_app.logger.warning(f"  - Servicio ID {service_item.service_id} no encontrado, saltando")
                        continue
                
                if service_item and service_item.service:
                    # Obtener precio - usar la misma lógica que el template
                    # El template usa service_relation.unit_price directamente
                    # Si no hay unit_price, usar base_price del servicio
                    price = service_item.unit_price
                    if price is None or price == 0:
                        price = service_item.service.base_price or 0
                    
                    quantity = service_item.quantity or 1
                    
                    # Para servicios con variable_hours, el unit_price ya es el total
                    calculation_type = (service_item.service.calculation_type or '').upper()
                    multiplier_type = (service_item.service.multiplier_type or '').upper()
                    is_variable_hours = calculation_type == 'MULTIPLIER' and multiplier_type == 'VARIABLE_HOURS'
                    
                    if is_variable_hours:
                        # Para hora variable, el unit_price ya es el precio total calculado
                        subtotal = float(price) if price else 0
                    else:
                        # Convertir ambos a float para evitar problemas con Decimal
                        subtotal = float(price) * float(quantity)
                    
                    # Aplicar descuento si existe
                    discount_percentage = float(service_item.discount_percentage) if service_item.discount_percentage else 0
                    if discount_percentage > 0:
                        discount_amount = subtotal * (discount_percentage / 100)
                        subtotal = subtotal - discount_amount
                    
                    # INCLUIR servicios incluso si tienen precio 0
                    # No filtrar por precio, incluir todos los servicios que están en la atención
                    subtotal_general += subtotal
                    
                    if calculation_type == 'MULTIPLIER' and multiplier_type == 'KM':
                        taxable_subtotal += subtotal
                    
                    service_name = service_item.service.name_es or service_item.service.name_en or 'N/A'
                    # Mostrar porcentaje de descuento
                    discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                    
                    items_data.append([
                        str(item_number),
                        Paragraph(f"Servicio: {service_name}", 
                                 self.styles['Normal']),
                        str(quantity),
                        f"${float(price):.2f}",
                        discount_text,
                        f"${subtotal:.2f}"
                    ])
                    item_number += 1
                    current_app.logger.info(f"  ✓ Agregado servicio ID {service_item.id}: {service_name}, cantidad: {quantity}, precio: ${float(price):.2f}, subtotal: ${subtotal:.2f}")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando servicios: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # ========== INVENTARIO ==========
        # Usar exactamente la misma lógica que el template
        # Template: {% if attention.attention_inventory %}{% for inventory_relation in attention.attention_inventory %}{% if not inventory_relation.notes or 'Kit:' not in inventory_relation.notes %}
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(inventory_list)} items de inventario")
            for inv_item in inventory_list:
                if not inv_item:
                    current_app.logger.warning(f"  - Inventario item es None, saltando")
                    continue
                
                # Template: {% if not inventory_relation.notes or 'Kit:' not in inventory_relation.notes %}
                if inv_item.notes and 'Kit:' in inv_item.notes:
                    current_app.logger.info(f"  - Inventario item {inv_item.id} viene de kit, saltando")
                    continue
                
                # Cargar la relación inventory_item si no está cargada
                if not hasattr(inv_item, 'inventory_item') or inv_item.inventory_item is None:
                    from models.inventory import InventoryItem
                    inv_item.inventory_item = InventoryItem.query.get(inv_item.inventory_item_id)
                    if not inv_item.inventory_item:
                        current_app.logger.warning(f"  - Inventory Item ID {inv_item.inventory_item_id} no encontrado, saltando")
                        continue
                
                if inv_item and inv_item.inventory_item:
                    # Template: data-price="{{ inventory_relation.total_price or 0 }}"
                    # Usar total_price directamente (ya tiene descuento aplicado desde el backend)
                    subtotal = float(inv_item.total_price) if inv_item.total_price else 0
                    
                    # Si no hay total_price, calcularlo (aunque debería existir)
                    if subtotal == 0:
                        price = float(inv_item.unit_price) if inv_item.unit_price else 0
                        quantity = float(inv_item.quantity) if inv_item.quantity else 1
                        base_subtotal = price * quantity
                        discount_percentage = float(inv_item.discount_percentage) if inv_item.discount_percentage else 0
                        if discount_percentage > 0:
                            discount_amount = base_subtotal * (discount_percentage / 100)
                            subtotal = base_subtotal - discount_amount
                        else:
                            subtotal = base_subtotal
                    
                    subtotal_general += subtotal
                    
                    price = float(inv_item.unit_price) if inv_item.unit_price else 0
                    quantity = inv_item.quantity or 1
                    discount_percentage = float(inv_item.discount_percentage) if inv_item.discount_percentage else 0
                    
                    # Mostrar porcentaje de descuento
                    discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                    
                    items_data.append([
                        str(item_number),
                        Paragraph(f"Medicamento: {inv_item.inventory_item.name or 'N/A'}", 
                                 self.styles['Normal']),
                        str(quantity),
                        f"${price:.2f}",
                        discount_text,
                        f"${subtotal:.2f}"
                    ])
                    item_number += 1
                    current_app.logger.info(f"  ✓ Agregado inventario: {inv_item.inventory_item.name}, cantidad: {quantity}, precio: ${price:.2f}, subtotal: ${subtotal:.2f}")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando inventario: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # Fórmulas - Usar relación lazy (igual que el template)
        current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(formulas_list)} fórmulas")
        for formula_rel in formulas_list:
            if not formula_rel:
                current_app.logger.warning(f"  - Fórmula relation es None, saltando")
                continue
            
            # Cargar la relación formula si no está cargada
            if not hasattr(formula_rel, 'formula') or formula_rel.formula is None:
                from models.formula import Formula
                formula_rel.formula = Formula.query.get(formula_rel.formula_id)
                if not formula_rel.formula:
                    current_app.logger.warning(f"  - Formula ID {formula_rel.formula_id} no encontrado, saltando")
                    continue
            
            if formula_rel and formula_rel.formula and hasattr(formula_rel.formula, 'items'):
                try:
                    # Asegurar que los items de la fórmula estén cargados
                    formula_items = list(formula_rel.formula.items) if hasattr(formula_rel.formula.items, '__iter__') else []
                    current_app.logger.info(f"  - Procesando fórmula {formula_rel.formula.name} con {len(formula_items)} items")
                    for formula_item in formula_items:
                        if not formula_item:
                            current_app.logger.warning(f"    - Formula item es None, saltando")
                            continue
                        
                        # Cargar la relación item si no está cargada
                        if not hasattr(formula_item, 'item') or formula_item.item is None:
                            from models.inventory import InventoryItem
                            formula_item.item = InventoryItem.query.get(formula_item.inventory_item_id)
                            if not formula_item.item:
                                current_app.logger.warning(f"    - Inventory Item ID {formula_item.inventory_item_id} no encontrado en fórmula, saltando")
                                continue
                        
                        if formula_item and formula_item.item:
                            price = formula_item.item.sale_price or 0
                            quantity = (formula_item.quantity or 0) * (formula_rel.quantity or 1)
                            # Convertir ambos a float para evitar problemas con Decimal
                            subtotal = float(price) * float(quantity)
                            
                            # Aplicar descuento si existe
                            discount_percentage = float(formula_rel.discount_percentage) if formula_rel.discount_percentage else 0
                            if discount_percentage > 0:
                                discount_amount = subtotal * (discount_percentage / 100)
                                subtotal = subtotal - discount_amount
                            
                            subtotal_general += subtotal
                            
                            # Mostrar porcentaje de descuento
                            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                            
                            items_data.append([
                                str(item_number),
                                Paragraph(f"Fórmula - {formula_item.item.name}", 
                                         self.styles['Normal']),
                                str(quantity),
                                f"${price:.2f}",
                                discount_text,
                                f"${subtotal:.2f}"
                            ])
                            item_number += 1
                            current_app.logger.info(f"    ✓ Agregado fórmula: {formula_item.item.name}, cantidad: {quantity}, precio: ${price:.2f}")
                except (AttributeError, TypeError, IndexError) as e:
                    # Si hay error con la fórmula, continuar con los demás items
                    current_app.logger.error(f"Error procesando fórmula: {str(e)}")
                    import traceback
                    current_app.logger.error(f"Traceback: {traceback.format_exc()}")
                    continue
        
        # Laboratorios - Usar relación lazy (igual que el template)
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(labs_list)} items de laboratorio")
            for lab_item in labs_list:
                if not lab_item:
                    current_app.logger.warning(f"  - Laboratorio item es None, saltando")
                    continue
                
                # Cargar la relación laboratory_exam si no está cargada
                if not hasattr(lab_item, 'laboratory_exam') or lab_item.laboratory_exam is None:
                    from models.laboratory import LaboratoryExam
                    lab_item.laboratory_exam = LaboratoryExam.query.get(lab_item.laboratory_exam_id)
                    if not lab_item.laboratory_exam:
                        current_app.logger.warning(f"  - Laboratory Exam ID {lab_item.laboratory_exam_id} no encontrado, saltando")
                        continue
                
                if lab_item and lab_item.laboratory_exam:
                    price = float(lab_item.unit_price) if lab_item.unit_price else 0
                    quantity = lab_item.quantity or 1
                    # Calcular subtotal base (sin descuento)
                    base_subtotal = price * quantity
                    
                    # Aplicar descuento si existe
                    discount_percentage = float(lab_item.discount_percentage) if lab_item.discount_percentage else 0
                    if discount_percentage > 0:
                        discount_amount = base_subtotal * (discount_percentage / 100)
                        subtotal = base_subtotal - discount_amount
                    else:
                        # Si no hay descuento, usar total_price si existe, sino usar base_subtotal
                        subtotal = float(lab_item.total_price) if lab_item.total_price else base_subtotal
                    
                    subtotal_general += subtotal
                    
                    # Mostrar porcentaje de descuento
                    discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                    
                    items_data.append([
                        str(item_number),
                        Paragraph(f"Laboratorio: {lab_item.laboratory_exam.name_es or 'N/A'}", 
                                 self.styles['Normal']),
                        str(quantity),
                        f"${price:.2f}",
                        discount_text,
                        f"${subtotal:.2f}"
                    ])
                    item_number += 1
                    current_app.logger.info(f"Agregado laboratorio: {lab_item.laboratory_exam.name_es or 'N/A'}, cantidad: {quantity}, precio: ${price:.2f}")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando laboratorios: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # ========== MEDICAMENTOS FUERA DE INVENTARIO ==========
        # Usar exactamente la misma lógica que el template
        # Template: {% if attention.out_of_inventory_items %}{% for medication in attention.out_of_inventory_items %}
        # Template: {% if not medication.notes or 'Kit -' not in medication.notes %} (para items no de kit)
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(out_items_list)} medicamentos fuera de inventario")
            for out_item in out_items_list:
                if not out_item:
                    current_app.logger.warning(f"  - Out of inventory item es None, saltando")
                    continue
                
                # Template: {% if not medication.notes or 'Kit -' not in medication.notes %}
                # Solo incluir items que NO vienen de kits (los de kits se muestran en otra sección)
                if out_item.notes and 'Kit -' in out_item.notes:
                    current_app.logger.info(f"  - Medicamento fuera de inventario {out_item.id} viene de kit, saltando")
                    continue
                
                # Template: data-price="{{ medication.total_price or 0 }}"
                # Usar total_price directamente (ya tiene descuento aplicado desde el backend)
                subtotal = float(out_item.total_price) if out_item.total_price else 0
                
                # Si no hay total_price, calcularlo
                if subtotal == 0:
                    price = float(out_item.unit_price) if out_item.unit_price else 0
                    quantity = float(out_item.quantity) if out_item.quantity else 1
                    base_subtotal = price * quantity
                    discount_percentage = float(out_item.discount_percentage) if out_item.discount_percentage else 0
                    if discount_percentage > 0:
                        discount_amount = base_subtotal * (discount_percentage / 100)
                        subtotal = base_subtotal - discount_amount
                    else:
                        subtotal = base_subtotal
                
                subtotal_general += subtotal
                
                price = float(out_item.unit_price) if out_item.unit_price else 0
                quantity = out_item.quantity or 1
                medication_name = out_item.medication_name or 'Medicamento sin nombre'
                discount_percentage = float(out_item.discount_percentage) if out_item.discount_percentage else 0
                
                # Mostrar porcentaje de descuento
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Medicamento: {medication_name}", 
                             self.styles['Normal']),
                    str(quantity),
                    f"${price:.2f}",
                    discount_text,
                    f"${subtotal:.2f}"
                ])
                item_number += 1
                current_app.logger.info(f"  ✓ Agregado medicamento fuera de inventario: {medication_name}, cantidad: {quantity}, precio: ${price:.2f}, subtotal: ${subtotal:.2f}")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando medicamentos fuera de inventario: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # ========== EQUIPOS MÉDICOS DEL INVENTARIO ==========
        # Usar exactamente la misma lógica que el template show.html
        # Template: {% if attention._equipment_list %}{% for equipment in attention._equipment_list %}
        # Template muestra TODOS los equipos, sin filtrar por total_cost
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(equipment_list)} equipos del inventario")
            for eq_item in equipment_list:
                if not eq_item:
                    current_app.logger.warning(f"  - Equipo item es None, saltando")
                    continue
                
                # Cargar la relación inventory_item si no está cargada
                if not hasattr(eq_item, 'inventory_item') or eq_item.inventory_item is None:
                    from models.inventory import InventoryItem
                    eq_item.inventory_item = InventoryItem.query.get(eq_item.inventory_item_id)
                    if not eq_item.inventory_item:
                        current_app.logger.warning(f"  - Inventory Item ID {eq_item.inventory_item_id} no encontrado, saltando")
                        continue
                
                # Template: data-price="{{ equipment.total_cost or 0 }}"
                # Template: <td class="row-total">{% if equipment.total_cost %}${{ "%.2f"|format(equipment.total_cost) }}{% else %}<span class="text-warning">Por asignar</span>{% endif %}</td>
                # Asegurar que total_cost esté calculado (con descuento aplicado)
                eq_item.calculate_total_cost()
                total_cost = float(eq_item.total_cost) if eq_item.total_cost else 0
                
                # Obtener valores para mostrar (igual que el template)
                # Template: {% if equipment.actual_usage_hours %}{{ "%.2f"|format(equipment.actual_usage_hours) }} hrs{% else %}1{% endif %}
                usage_hours = float(eq_item.actual_usage_hours) if eq_item.actual_usage_hours else 1
                
                # Template: {% if equipment.hourly_cost %}${{ "%.2f"|format(equipment.hourly_cost) }}/hr{% elif equipment.total_cost %}${{ "%.2f"|format(equipment.total_cost) }}{% else %}<span class="text-warning">Por asignar</span>{% endif %}
                hourly_cost = float(eq_item.hourly_cost) if eq_item.hourly_cost else 0
                
                # Si no hay hourly_cost pero hay total_cost y hours, calcularlo para mostrar
                if hourly_cost == 0 and usage_hours > 0 and total_cost > 0:
                    hourly_cost = total_cost / usage_hours
                elif hourly_cost == 0 and usage_hours == 0:
                    usage_hours = 1
                
                # SIEMPRE incluir todos los equipos en el PDF (igual que el template los muestra todos)
                # NO FILTRAR por total_cost > 0
                subtotal_general += total_cost
                
                # Template: {{ equipment.inventory_item.name if equipment.inventory_item else 'Equipo no encontrado' }}
                equipment_name = eq_item.inventory_item.name if eq_item.inventory_item else 'Equipo no encontrado'
                # Template: {% if equipment.inventory_item and equipment.inventory_item.batch_number %}Serie: {{ equipment.inventory_item.batch_number }}{% endif %}
                # NOTA: Para equipos, el batch_number está en emergency_bag_item, no en inventory_item
                # Según el modelo MedicalAttentionEquipment.to_dict(), serial_number viene de emergency_bag_item.batch_number
                serial_number = ""
                if eq_item.emergency_bag_item and eq_item.emergency_bag_item.batch_number:
                    serial_number = f" (Serie: {eq_item.emergency_bag_item.batch_number})"
                elif eq_item.inventory_item and hasattr(eq_item.inventory_item, 'batch_number') and eq_item.inventory_item.batch_number:
                    # Fallback: si inventory_item tiene batch_number (aunque no debería ser común para equipos)
                    serial_number = f" (Serie: {eq_item.inventory_item.batch_number})"
                
                discount_percentage = float(eq_item.discount_percentage) if eq_item.discount_percentage else 0
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Equipo: {equipment_name}{serial_number}", 
                             self.styles['Normal']),
                    f"{usage_hours:.2f} hrs",
                    f"${hourly_cost:.2f}/hr" if hourly_cost > 0 else "Por asignar",
                    discount_text,
                    f"${total_cost:.2f}" if total_cost > 0 else "Por asignar"
                ])
                item_number += 1
                current_app.logger.info(f"  ✓✓✓ Agregado equipo del inventario ID {eq_item.id}: {equipment_name}, horas: {usage_hours:.2f}, costo/hora: ${hourly_cost:.2f}, total: ${total_cost:.2f}, descuento: {eq_item.discount_percentage or 0}%")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando equipos del inventario: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # ========== EQUIPOS MÉDICOS EXTERNOS ==========
        # Usar exactamente la misma lógica que el template
        # Template: {% if attention._external_equipment_list %}{% for equipment in attention._external_equipment_list %}
        # Template: data-price="{{ equipment.total_cost or 0 }}"
        try:
            current_app.logger.info(f"[PROCESAMIENTO] Procesando {len(external_equipment_list)} equipos externos")
            for eq_item in external_equipment_list:
                if not eq_item:
                    current_app.logger.warning(f"  - Equipo externo item es None, saltando")
                    continue
                
                # Template: data-price="{{ equipment.total_cost or 0 }}"
                # Template: <td class="row-total" id="rowtotal_{{ equipment.id }}">{% if equipment.total_cost %}${{ "%.2f"|format(equipment.total_cost) }}{% else %}<span class="text-warning">Por asignar</span>{% endif %}</td>
                # Usar total_cost directamente (ya tiene descuento aplicado por calculate_total_cost del modelo)
                # Asegurar que esté calculado
                eq_item.calculate_total_cost()
                total_cost = float(eq_item.total_cost) if eq_item.total_cost else 0
                
                # Obtener valores para mostrar
                usage_hours = float(eq_item.actual_usage_hours) if eq_item.actual_usage_hours else 1
                hourly_cost = float(eq_item.hourly_cost) if eq_item.hourly_cost else 0
                
                # Si no hay hourly_cost pero hay total_cost y hours, calcularlo para mostrar
                if hourly_cost == 0 and usage_hours > 0 and total_cost > 0:
                    hourly_cost = total_cost / usage_hours
                elif hourly_cost == 0 and usage_hours == 0:
                    usage_hours = 1
                
                # SIEMPRE incluir todos los equipos en el PDF
                subtotal_general += total_cost
                
                equipment_name = eq_item.equipment_name or 'Equipo externo sin nombre'
                description = f" - {eq_item.description}" if eq_item.description else ""
                
                discount_percentage = float(eq_item.discount_percentage) if eq_item.discount_percentage else 0
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Equipo Externo: {equipment_name}{description}", 
                             self.styles['Normal']),
                    f"{usage_hours:.2f} hrs",
                    f"${hourly_cost:.2f}/hr" if hourly_cost > 0 else "Por asignar",
                    discount_text,
                    f"${total_cost:.2f}" if total_cost > 0 else "Por asignar"
                ])
                item_number += 1
                current_app.logger.info(f"  ✓ Agregado equipo externo ID {eq_item.id}: {equipment_name}, horas: {usage_hours:.2f}, costo/hora: ${hourly_cost:.2f}, total: ${total_cost:.2f}")
        except (AttributeError, TypeError, IndexError) as e:
            current_app.logger.error(f"Error procesando equipos externos: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # Si no hay items, agregar mensaje
        if len(items_data) == 1:
            items_data.append(['', 'Sin items a cobrar', '', '', '', '$0.00'])
        
        total_items = len(items_data) - 1  # Restar el header
        
        # Recalcular subtotal_general desde items_data para verificar que coincida
        recalculated_subtotal = 0.0
        for item in items_data[1:]:  # Saltar header
            try:
                subtotal_str = str(item[5]).replace('$', '').replace('Por asignar', '0').replace(',', '').strip()
                if subtotal_str and subtotal_str != '':
                    subtotal_value = float(subtotal_str)
                    recalculated_subtotal += subtotal_value
            except (ValueError, IndexError):
                pass
        
        # Contar items por tipo en items_data para debugging
        servicios_count = sum(1 for item in items_data[1:] if 'Servicio:' in str(item[1]))
        inventario_count = sum(1 for item in items_data[1:] if 'Medicamento:' in str(item[1]))
        formulas_count = sum(1 for item in items_data[1:] if 'Fórmula -' in str(item[1]))
        laboratorios_count = sum(1 for item in items_data[1:] if 'Laboratorio:' in str(item[1]))
        medicamentos_fuera_count = sum(1 for item in items_data[1:] if 'Medicamento:' in str(item[1]) and 'Fórmula -' not in str(item[1]))
        equipos_inventario_count = sum(1 for item in items_data[1:] if 'Equipo:' in str(item[1]) and 'Externo' not in str(item[1]))
        equipos_externos_count = sum(1 for item in items_data[1:] if 'Equipo Externo:' in str(item[1]))
        
        # Calcular items esperados de fórmulas
        formulas_esperados = 0
        for f in formulas_list:
            if f.formula and hasattr(f.formula, 'items'):
                try:
                    formula_items = list(f.formula.items) if hasattr(f.formula.items, '__iter__') else []
                    formulas_esperados += len(formula_items)
                except:
                    pass
        
        # Calcular inventario esperado (sin kits)
        inventario_esperado = len([i for i in inventory_list if not (i.notes and 'Kit:' in i.notes)])
        
        # Calcular medicamentos fuera esperados (sin kits)
        medicamentos_fuera_esperado = len([i for i in out_items_list if not (i.notes and 'Kit -' in i.notes)])
        
        current_app.logger.info("=" * 80)
        current_app.logger.info(f"RESUMEN FINAL DE PROCESAMIENTO:")
        current_app.logger.info(f"  - Total de items en tabla: {total_items}")
        current_app.logger.info(f"  - Desglose por tipo:")
        current_app.logger.info(f"    * Servicios: {servicios_count} (esperados: {len(services_list)})")
        current_app.logger.info(f"    * Inventario: {inventario_count} (esperados: {inventario_esperado})")
        current_app.logger.info(f"    * Fórmulas: {formulas_count} (esperados: {formulas_esperados})")
        current_app.logger.info(f"    * Laboratorios: {laboratorios_count} (esperados: {len(labs_list)})")
        current_app.logger.info(f"    * Medicamentos fuera: {medicamentos_fuera_count} (esperados: {medicamentos_fuera_esperado})")
        current_app.logger.info(f"    * Equipos inventario: {equipos_inventario_count} (esperados: {len(equipment_list)})")
        current_app.logger.info(f"    * Equipos externos: {equipos_externos_count} (esperados: {len(external_equipment_list)})")
        current_app.logger.info(f"  - Subtotal general (suma acumulada): ${subtotal_general:.2f}")
        current_app.logger.info(f"  - Subtotal recalculado desde tabla: ${recalculated_subtotal:.2f}")
        if abs(subtotal_general - recalculated_subtotal) > 0.01:
            current_app.logger.warning(f"  ⚠️ ADVERTENCIA: Diferencia entre subtotal acumulado y recalculado: ${abs(subtotal_general - recalculated_subtotal):.2f}")
            # Usar el recalculado que es más confiable
            subtotal_general = recalculated_subtotal
        current_app.logger.info(f"Construyendo tabla de items con {len(items_data)} filas (1 header + {total_items} items)")
        current_app.logger.info("=" * 80)
        
        items_table = Table(items_data, colWidths=[0.5*inch, 3*inch, 0.7*inch, 0.9*inch, 0.7*inch, 1*inch])
        
        # Estilos con soporte para texto que se ajusta (wrap)
        table_style = [
            # Header
            ('BACKGROUND', (0, 0), (5, 0), colors.HexColor('#1e3a8a')),
            ('TEXTCOLOR', (0, 0), (5, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (5, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (5, 0), 10),
            # Ajuste vertical y horizontal para todas las celdas
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (0, 0), (0, -1), 'CENTER'),  # Columna #
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),    # Descripción
            ('ALIGN', (2, 0), (2, -1), 'CENTER'),  # Cantidad
            ('ALIGN', (3, 0), (3, -1), 'RIGHT'),   # Precio Unit.
            ('ALIGN', (4, 0), (4, -1), 'CENTER'),  # Descuento
            ('ALIGN', (5, 0), (5, -1), 'RIGHT'),   # Subtotal
            # Bordes para toda la tabla
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            # Padding para mejor legibilidad
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6)
        ]
        
        # Aplicar estilos solo si la tabla tiene datos suficientes
        try:
            items_table.setStyle(TableStyle(table_style))
        except:
            # Si falla, simplemente no aplicar estilos
            pass
        story.append(items_table)
        story.append(Spacer(1, 10))  # Menos espacio después de la tabla de items
        
        current_app.logger.info("Construyendo tabla de totales")
        
        # Totales
        iva_rate = 0.15  # 15% IVA
        iva_amount = taxable_subtotal * iva_rate
        total_with_iva = subtotal_general + iva_amount
        
        totals_data = [
            ['', '', '', '', 'SUBTOTAL:', f"${subtotal_general:.2f}"],
            ['', '', '', '', f'IVA ({int(iva_rate*100)}%):', f"${iva_amount:.2f}"],
            ['', '', '', '', 'TOTAL:', f"${total_with_iva:.2f}"]
        ]
        
        # Tabla de totales simplificada para evitar errores
        totals_table = Table(totals_data, colWidths=[0.5*inch, 3*inch, 0.7*inch, 0.9*inch, 0.7*inch, 1*inch])
        
        # Estilos para la tabla de totales con bordes
        totals_style = [
            ('ALIGN', (4, 0), (-1, -1), 'RIGHT'),
            ('FONTNAME', (4, 0), (4, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (4, 0), (-1, 1), 10),
            ('FONTSIZE', (4, 2), (-1, 2), 12),
            # Bordes
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5)
        ]
        
        try:
            totals_table.setStyle(TableStyle(totals_style))
        except:
            pass
        story.append(totals_table)
        story.append(Spacer(1, 10))
        
        # Resumen por rubro
        story.append(Paragraph("<b>RESUMEN POR RUBRO</b>", self.styles['Normal']))
        story.append(Spacer(1, 3))
        
        # Calcular subtotales por tipo
        subtotal_servicios = 0
        subtotal_medicamentos = 0
        subtotal_laboratorios = 0
        
        # Recalcular subtotales desde items_data
        for item in items_data[1:]:  # Saltar header
            descripcion = str(item[1])
            precio_str = str(item[5]).replace('$', '').replace(',', '')
            try:
                precio = float(precio_str)
            except:
                precio = 0
                
            if 'Servicio:' in descripcion:
                subtotal_servicios += precio
            elif 'Medicamento:' in descripcion or 'Fórmula -' in descripcion:
                subtotal_medicamentos += precio
            elif 'Laboratorio:' in descripcion:
                subtotal_laboratorios += precio
        
        # Crear tabla de resumen con header
        summary_data = [
            ['Rubro', 'Subtotal'],  # Header
            ['Servicios', f"${subtotal_servicios:.2f}"],
            ['Medicamentos', f"${subtotal_medicamentos:.2f}"],
            ['Laboratorios', f"${subtotal_laboratorios:.2f}"]
        ]
        
        summary_table = Table(summary_data, colWidths=[2*inch, 1.5*inch])
        summary_style = [
            # Header estilo similar a otras tablas
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a8a')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            # Contenido
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 9),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),  # Precios a la derecha
            # Bordes
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            # Padding
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8)
        ]
        
        try:
            summary_table.setStyle(TableStyle(summary_style))
            story.append(summary_table)
        except:
            pass
        
        story.append(Spacer(1, 10))
        
        # Nota importante
        note_style = ParagraphStyle(
            name='Note',
            parent=self.styles['Normal'],
            fontSize=8,
            textColor=colors.grey,
            alignment=TA_CENTER
        )
        story.append(Paragraph("Este documento es una proforma y no constituye una factura oficial.", note_style))
        story.append(Paragraph(f"Documento generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M')}", note_style))
        
        # Construir PDF
        try:
            # Log para debugging
            current_app.logger.info(f"Construyendo PDF para atención {medical_attention.attention_code}")
            current_app.logger.info(f"Número de elementos en story: {len(story)}")
            
            # Construir el PDF
            doc.build(story)
            buffer.seek(0)
            current_app.logger.info("PDF construido exitosamente")
            return buffer
        except IndexError as e:
            current_app.logger.error(f"Error IndexError (list index out of range) en PDF: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback completo:\n{traceback.format_exc()}")
            # Intentar crear un PDF simplificado
            try:
                current_app.logger.info("Intentando crear PDF simplificado de respaldo...")
                buffer_error = BytesIO()
                doc_simple = SimpleDocTemplate(buffer_error, pagesize=letter)
                story_simple = [
                    Paragraph("PROFORMA / PREFACTURA", self.styles['CustomTitle']),
                    Spacer(1, 20),
                    Paragraph(f"Código: {medical_attention.attention_code}", self.styles['Normal']),
                    Paragraph(f"Error al generar PDF detallado: {str(e)}", self.styles['Normal'])
                ]
                doc_simple.build(story_simple)
                buffer_error.seek(0)
                return buffer_error
            except Exception as e2:
                current_app.logger.error(f"Error al crear PDF de respaldo: {str(e2)}")
                raise e
        except Exception as e:
            current_app.logger.error(f"Error construyendo PDF en doc.build: {str(e)}")
            import traceback
            current_app.logger.error(f"Traceback completo:\n{traceback.format_exc()}")
            raise e

    def generate_hospitalization_proforma_pdf(
        self,
        hospitalization,
        services,
        inventory_items,
        equipment_items=None,
        transport_items=None,
        laboratory_items=None,
        waste_items=None,
        external_medication_items=None,
        *,
        document_title=None,
        detail_heading=None,
        prefix_flowables=None,
        footer_note=None,
        hide_pricing=False,
    ):
        """
        Generar Proforma/Prefactura en PDF para Hospitalización con el mismo estilo que atenciones.
        
        Args:
            hospitalization: Objeto Hospitalization con patient cargado
            services: lista de HospitalizationService (con relación service cargada)
            inventory_items: lista de HospitalizationInventory (con relación inventory_item cargada)
            document_title, detail_heading, prefix_flowables, footer_note: opcionales (p. ej. respaldo de turno)
            hide_pricing: si True, no muestra precios ni totales (p. ej. respaldo de turno para personal)
        
        Returns:
            BytesIO: PDF en memoria
        """
        buffer = BytesIO()
        
        # Asegurar que ParagraphStyle esté disponible en el scope local
        from reportlab.lib.styles import ParagraphStyle
        
        # Reusar el mismo esqueleto de proforma de atenciones (BaseDocTemplate con footer)
        from reportlab.platypus import Frame, PageTemplate
        
        class ProformaDoc(BaseDocTemplate):
            def __init__(self, buffer, pdf_generator):
                BaseDocTemplate.__init__(self, buffer, 
                    rightMargin=0.5*inch, leftMargin=0.5*inch, 
                    topMargin=0.5*inch, bottomMargin=2*inch)
                self.pdf_generator = pdf_generator
                frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id='normal')
                template = PageTemplate(id='proforma', frames=[frame])
                self.addPageTemplates([template])
            
            def afterPage(self):
                self.canv.saveState()
                company_data = self.pdf_generator._get_company_data() or {}
                footer_y = 0.7*inch
                self.canv.setStrokeColor(colors.HexColor('#1e3a8a'))
                self.canv.setLineWidth(1)
                self.canv.line(0.5*inch, footer_y, 7.5*inch, footer_y)
                y_pos = footer_y - 0.15*inch
                business_name = company_data.get('business_name') or company_data.get('commercial_name') or ''
                if business_name:
                    self.canv.setFont('Helvetica-Bold', 10)
                    self.canv.setFillColor(colors.HexColor('#1e3a8a'))
                    text_width = self.canv.stringWidth(str(business_name), 'Helvetica-Bold', 10)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, str(business_name))
                    y_pos -= 0.14*inch
                if company_data.get('ruc'):
                    self.canv.setFont('Helvetica', 7)
                    self.canv.setFillColor(colors.grey)
                    ruc_text = f"RUC: {company_data['ruc']}"
                    text_width = self.canv.stringWidth(ruc_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, ruc_text)
                    y_pos -= 0.12*inch
                if company_data.get('address'):
                    address_text = str(company_data.get('address', ''))
                    text_width = self.canv.stringWidth(address_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, address_text)
                    y_pos -= 0.12*inch
                contact_info = []
                if company_data.get('phone'):
                    contact_info.append(f"Tel: {company_data['phone']}")
                if company_data.get('email'):
                    contact_info.append(f"Email: {company_data['email']}")
                if company_data.get('website'):
                    contact_info.append(f"Web: {company_data['website']}")
                if contact_info:
                    contact_text = " | ".join(contact_info)
                    text_width = self.canv.stringWidth(contact_text, 'Helvetica', 7)
                    x_center = (8.5*inch - 1*inch) / 2 - (text_width / 2)
                    self.canv.drawString(x_center, y_pos, contact_text)
                self.canv.restoreState()
        
        doc = ProformaDoc(buffer, self)
        story = []
        
        title_style = ParagraphStyle(
            name='ProformaTitleHosp',
            parent=self.styles['CustomTitle'],
            fontSize=20,
            textColor=colors.HexColor('#1e3a8a'),
            spaceAfter=20
        )
        story.append(Paragraph(document_title or "PROFORMA / PREFACTURA", title_style))
        story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#1e3a8a')))
        story.append(Spacer(1, 12))
        
        # Cabecera con datos de hospitalización y paciente (2 columnas) – similar a atenciones
        patient = hospitalization.patient
        admission_date = hospitalization.created_at.strftime('%d/%m/%Y') if hospitalization.created_at else 'N/A'
        combined_data = [
            [Paragraph('<b><font color="white">DATOS DE LA HOSPITALIZACIÓN</font></b>', self.styles['Normal']), 
             Paragraph('<b><font color="white">DATOS DEL PACIENTE</font></b>', self.styles['Normal'])],
            [Paragraph(f'<b>Código:</b> {hospitalization.hospitalization_code or "N/A"}', self.styles['PatientInfo']),
             Paragraph(f'<b>Paciente:</b> {patient.full_name if patient and hasattr(patient, "full_name") else (patient.first_name + " " + patient.last_name) if patient else "N/A"}', self.styles['PatientInfo'])],
            [Paragraph(f'<b>Fecha ingreso:</b> {admission_date}', self.styles['PatientInfo']),
             Paragraph(f'<b>Identificación:</b> {getattr(patient, "identification", "") or getattr(patient, "billing_identification", "") or "N/A"}', self.styles['PatientInfo'])],
            [Paragraph(f'<b>Dirección:</b> {hospitalization.address or "N/A"}', self.styles['PatientInfo']),
             Paragraph(f'<b>Teléfono:</b> {getattr(patient, "phone", "N/A") or "N/A"}', self.styles['PatientInfo'])]
        ]
        combined_table = Table(combined_data, colWidths=[3.25*inch, 3.25*inch])
        combined_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (1, 0), colors.HexColor('#1e3a8a')),
            ('TEXTCOLOR', (0, 0), (1, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (1, 0), 10)
        ]))
        story.append(combined_table)
        story.append(Spacer(1, 20))
        if prefix_flowables:
            for flow in prefix_flowables:
                story.append(flow)
            story.append(Spacer(1, 12))
        
        # Detalle: igual estructura que atenciones
        story.append(Paragraph(detail_heading or "DETALLE DE SERVICIOS Y PRODUCTOS", self.styles['CustomSubtitle']))
        story.append(Spacer(1, 8))
        
        def _fmt_row_date(row_obj):
            dt = getattr(row_obj, 'created_at', None)
            if not dt:
                return '—'
            try:
                return dt.strftime('%d/%m/%Y %H:%M')
            except Exception:
                return '—'
        
        if hide_pricing:
            items_data = [['#', 'Descripción', 'Cantidad / unidad', 'Fecha registro']]
        else:
            items_data = [['#', 'Descripción', 'Cantidad', 'Precio Unit.', 'Descuento', 'Subtotal']]
        item_number = 1
        subtotal_general = 0.0
        subtotal_original_general = 0.0
        
        # Servicios
        for s in services:
            if not s:
                continue
            quantity = s.quantity or 1
            service_name = s.service.name_es if s.service else 'Servicio'
            if hide_pricing:
                items_data.append([
                    str(item_number),
                    Paragraph(f"Servicio: {service_name}", self.styles['Normal']),
                    str(quantity),
                    _fmt_row_date(s),
                ])
                item_number += 1
                continue
            unit_price = float(s.unit_price or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * quantity
            # Precio con descuento (total_price ya tiene el descuento aplicado)
            if s.total_price is not None:
                subtotal = float(s.total_price)
            else:
                subtotal = original_subtotal
            
            discount_percentage = float(getattr(s, 'discount_percentage', None) or 0)
            subtotal_general += subtotal
            subtotal_original_general += original_subtotal
            
            # Mostrar porcentaje de descuento
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            items_data.append([
                str(item_number),
                Paragraph(f"Servicio: {service_name}", self.styles['Normal']),
                str(quantity),
                f"${unit_price:.2f}",
                discount_text,
                f"${subtotal:.2f}"
            ])
            item_number += 1
        
        # Inventario/insumos
        for inv in inventory_items:
            if not inv:
                continue
            quantity = float(inv.quantity or 1)
            inv_name = inv.inventory_item.name if getattr(inv, 'inventory_item', None) and getattr(inv.inventory_item, 'name', None) else 'Insumo'
            if hide_pricing:
                items_data.append([
                    str(item_number),
                    Paragraph(f"Insumo: {inv_name}", self.styles['Normal']),
                    str(int(quantity)) if quantity == int(quantity) else str(quantity),
                    _fmt_row_date(inv),
                ])
                item_number += 1
                continue
            unit_price = float(inv.unit_price or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * quantity
            # Precio con descuento (total_price ya tiene el descuento aplicado)
            if inv.total_price is not None:
                subtotal = float(inv.total_price)
            else:
                subtotal = original_subtotal
            
            discount_percentage = float(getattr(inv, 'discount_percentage', None) or 0)
            subtotal_general += subtotal
            subtotal_original_general += original_subtotal
            
            # Mostrar porcentaje de descuento
            discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
            
            items_data.append([
                str(item_number),
                Paragraph(f"Insumo: {inv_name}", self.styles['Normal']),
                str(quantity),
                f"${unit_price:.2f}",
                discount_text,
                f"${subtotal:.2f}"
            ])
            item_number += 1
        # Equipos médicos (externos o registrados)
        equipment_items = equipment_items or []
        for eq in equipment_items:
            if not eq:
                continue
            # Intentar obtener nombre desde varias posibles relaciones/campos
            eq_name = (
                getattr(eq, 'equipment_name', None) or
                (getattr(getattr(eq, 'inventory_item', None), 'name', None)) or
                (getattr(getattr(eq, 'medical_equipment', None), 'name', None)) or
                'Equipo'
            )
            quantity = getattr(eq, 'quantity', None) or getattr(eq, 'usage_hours', None) or 1
            if hide_pricing:
                qty_disp = str(quantity)
                try:
                    if float(quantity) != int(float(quantity)):
                        qty_disp = str(quantity)
                    else:
                        qty_disp = str(int(float(quantity)))
                except (TypeError, ValueError):
                    pass
                items_data.append([
                    str(item_number),
                    Paragraph(f"Equipo: {eq_name}", self.styles['Normal']),
                    qty_disp,
                    _fmt_row_date(eq),
                ])
                item_number += 1
                continue
            unit_price = float(getattr(eq, 'unit_price', None) or getattr(eq, 'hourly_cost', None) or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * float(quantity or 1)
            # Precio con descuento
            total = getattr(eq, 'total_cost', None) or getattr(eq, 'total_price', None)
            if total is None:
                try:
                    total = original_subtotal
                except Exception:
                    total = float(unit_price or 0)
            else:
                total = float(total)
            
            discount_percentage = float(getattr(eq, 'discount_percentage', None) or 0)
            subtotal_general += float(total or 0)
            subtotal_original_general += original_subtotal
            
            try:
                # Mostrar porcentaje de descuento
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Equipo: {eq_name}", self.styles['Normal']),
                    str(quantity),
                    f"${unit_price:.2f}",
                    discount_text,
                    f"${total:.2f}"
                ])
                item_number += 1
            except Exception:
                continue
        
        # Transportes
        transport_items = transport_items or []
        seen_transport_ids = set()
        for tr in transport_items:
            if not tr:
                continue
            try:
                tid = getattr(tr, 'id', None)
                if tid is not None and tid in seen_transport_ids:
                    continue
                if tid is not None:
                    seen_transport_ids.add(tid)
            except Exception:
                pass
            origin = (
                getattr(tr, 'transport_origin', None)
                or getattr(tr, 'origin', None)
                or getattr(tr, 'start_location', None)
                or 'Origen'
            )
            destination = (
                getattr(tr, 'transport_destination', None)
                or getattr(tr, 'destination', None)
                or getattr(tr, 'end_location', None)
                or 'Destino'
            )
            reason = (
                getattr(tr, 'transport_reason', None)
                or getattr(tr, 'reason', None)
                or getattr(tr, 'motive', None)
                or ''
            )
            desc = f"Transporte: {origin} → {destination}"
            if reason:
                desc += f" ({reason})"
            quantity = float(getattr(tr, 'quantity', None) or 1)
            if hide_pricing:
                items_data.append([
                    str(item_number),
                    Paragraph(desc, self.styles['Normal']),
                    str(int(quantity)) if quantity == int(quantity) else str(quantity),
                    _fmt_row_date(tr),
                ])
                item_number += 1
                continue
            unit_price = float(getattr(tr, 'unit_price', None) or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * quantity
            # Precio con descuento
            total = getattr(tr, 'total_price', None)
            if total is None:
                try:
                    total = original_subtotal
                except Exception:
                    total = float(unit_price or 0)
            else:
                total = float(total)
            
            discount_percentage = float(getattr(tr, 'discount_percentage', None) or 0)
            subtotal_general += total
            subtotal_original_general += original_subtotal
            
            try:
                # Mostrar porcentaje de descuento
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(desc, self.styles['Normal']),
                    str(quantity),
                    f"${unit_price:.2f}",
                    discount_text,
                    f"${total:.2f}"
                ])
                item_number += 1
            except Exception:
                continue
        
        # Laboratorio
        laboratory_items = laboratory_items or []
        seen_laboratory_ids = set()
        for lab in laboratory_items:
            if not lab:
                continue
            try:
                lid = getattr(lab, 'id', None)
                if lid is not None and lid in seen_laboratory_ids:
                    continue
                if lid is not None:
                    seen_laboratory_ids.add(lid)
            except Exception:
                pass
            lab_name = (
                getattr(lab, 'laboratory_exam_name', None) or
                (getattr(getattr(lab, 'laboratory_exam', None), 'name_es', None)) or
                'Examen de laboratorio'
            )
            quantity = float(getattr(lab, 'quantity', None) or 1)
            if hide_pricing:
                items_data.append([
                    str(item_number),
                    Paragraph(f"Laboratorio: {lab_name}", self.styles['Normal']),
                    str(int(quantity)) if quantity == int(quantity) else str(quantity),
                    _fmt_row_date(lab),
                ])
                item_number += 1
                continue
            unit_price = float(getattr(lab, 'unit_price', None) or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * quantity
            # Precio con descuento
            total = getattr(lab, 'total_price', None)
            if total is None:
                try:
                    total = original_subtotal
                except Exception:
                    total = float(unit_price or 0)
            else:
                total = float(total)
            
            discount_percentage = float(getattr(lab, 'discount_percentage', None) or 0)
            subtotal_general += total
            subtotal_original_general += original_subtotal
            
            try:
                # Formatear subtotal con descuento si aplica
                discount_text_lab = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                if discount_percentage > 0:
                    subtotal_text = Paragraph(
                        f'<strike color="grey">${original_subtotal:.2f}</strike><br/><font color="#28a745"><b>${total:.2f}</b></font>',
                        self.styles['Normal']
                    )
                else:
                    subtotal_text = f"${total:.2f}"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Laboratorio: {lab_name}", self.styles['Normal']),
                    str(quantity),
                    f"${unit_price:.2f}",
                    discount_text_lab,
                    subtotal_text,
                ])
                item_number += 1
            except Exception:
                continue
        
        # Gestión de desechos
        waste_items = waste_items or []
        seen_waste_ids = set()
        for ws in waste_items:
            if not ws:
                continue
            try:
                wid = getattr(ws, 'id', None)
                if wid is not None and wid in seen_waste_ids:
                    continue
                if wid is not None:
                    seen_waste_ids.add(wid)
            except Exception:
                pass
            if hide_pricing:
                try:
                    infectious = float(getattr(ws, 'infectious_weight', 0) or 0)
                    sharps = float(getattr(ws, 'sharps_weight', 0) or 0)
                    glass = float(getattr(ws, 'glass_weight', 0) or 0)
                    total_weight = infectious + sharps + glass
                    desc_w = (
                        f"Desechos: {total_weight:.2f} kg "
                        f"(infecciosos {infectious:.2f}, cortopunzantes {sharps:.2f}, vidrio {glass:.2f})"
                    )
                    items_data.append([
                        str(item_number),
                        Paragraph(desc_w, self.styles['Normal']),
                        f"{total_weight:.2f} kg",
                        _fmt_row_date(ws),
                    ])
                    item_number += 1
                except Exception:
                    items_data.append([
                        str(item_number),
                        Paragraph("Desechos", self.styles['Normal']),
                        '—',
                        _fmt_row_date(ws),
                    ])
                    item_number += 1
                continue
            # Calcular total: si viene total_cost úsalo; si no, calcular por pesos (fallback 1.20/kg)
            total = getattr(ws, 'management_cost', None) or getattr(ws, 'total_cost', None)
            if total is None:
                try:
                    infectious = float(getattr(ws, 'infectious_weight', 0) or 0)
                    sharps = float(getattr(ws, 'sharps_weight', 0) or 0)
                    glass = float(getattr(ws, 'glass_weight', 0) or 0)
                    total_weight = infectious + sharps + glass
                    unit_price = 1.20  # fallback
                    original_subtotal = total_weight * unit_price
                    total = original_subtotal
                    quantity = total_weight
                    unit_price_display = unit_price
                    desc = f"Desechos: {total_weight:.2f} kg (infec:{infectious:.2f}, cortop:{sharps:.2f}, vidrio:{glass:.2f})"
                except Exception:
                    total = 0
                    original_subtotal = 0
                    quantity = 0
                    unit_price_display = 0
                    desc = "Desechos"
            else:
                total = float(total)
                # Calcular precio original desde pesos
                try:
                    infectious = float(getattr(ws, 'infectious_weight', 0) or 0)
                    sharps = float(getattr(ws, 'sharps_weight', 0) or 0)
                    glass = float(getattr(ws, 'glass_weight', 0) or 0)
                    total_weight = infectious + sharps + glass
                    unit_price_display = 1.20
                    original_subtotal = total_weight * unit_price_display
                    quantity = total_weight
                    desc = f"Desechos: {total_weight:.2f} kg (infec:{infectious:.2f}, cortop:{sharps:.2f}, vidrio:{glass:.2f})"
                except Exception:
                    original_subtotal = total
                    quantity = getattr(ws, 'quantity', None) or 1
                    unit_price_display = getattr(ws, 'unit_price', None) or (float(total) / float(quantity or 1) if quantity else 0)
                    desc = "Desechos"
            
            discount_percentage = float(getattr(ws, 'discount_percentage', None) or 0)
            subtotal_general += float(total or 0)
            subtotal_original_general += original_subtotal
            
            try:
                # Mostrar porcentaje de descuento
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(desc, self.styles['Normal']),
                    str(quantity),
                    f"${float(unit_price_display or 0):.2f}",
                    discount_text,
                    f"${total:.2f}"
                ])
                item_number += 1
            except Exception:
                continue
        # Medicamentos externos (no inventario)
        external_medication_items = external_medication_items or []
        for em in external_medication_items:
            if not em:
                continue
            med_name = getattr(em, 'medication_name', None) or getattr(em, 'name', None) or 'Medicamento externo'
            quantity = float(getattr(em, 'quantity', None) or 1)
            if hide_pricing:
                qd = str(int(quantity)) if quantity == int(quantity) else str(quantity)
                items_data.append([
                    str(item_number),
                    Paragraph(f"Medicamento (externo): {med_name}", self.styles['Normal']),
                    qd,
                    _fmt_row_date(em),
                ])
                item_number += 1
                continue
            unit_price = float(getattr(em, 'unit_price', None) or 0)
            # Precio original (sin descuento)
            original_subtotal = unit_price * quantity
            # Precio con descuento
            total = getattr(em, 'total_price', None)
            if total is None:
                try:
                    total = original_subtotal
                except Exception:
                    total = float(unit_price or 0)
            else:
                total = float(total)
            
            discount_percentage = float(getattr(em, 'discount_percentage', None) or 0)
            subtotal_general += total
            subtotal_original_general += original_subtotal
            
            try:
                # Mostrar porcentaje de descuento
                discount_text = f"{discount_percentage:.1f}%" if discount_percentage > 0 else "-"
                
                items_data.append([
                    str(item_number),
                    Paragraph(f"Medicamento (externo): {med_name}", self.styles['Normal']),
                    str(quantity),
                    f"${unit_price:.2f}",
                    discount_text,
                    f"${total:.2f}"
                ])
                item_number += 1
            except Exception:
                continue
        
        if len(items_data) == 1:
            if hide_pricing:
                items_data.append(['', 'Sin registros en este periodo', '', ''])
            else:
                items_data.append(['', 'Sin items a cobrar', '', '', '', '$0.00'])
        
        if hide_pricing:
            items_table = Table(items_data, colWidths=[0.45*inch, 3.85*inch, 1.05*inch, 1.4*inch])
            items_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (3, 0), colors.HexColor('#1e3a8a')),
                ('TEXTCOLOR', (0, 0), (3, 0), colors.whitesmoke),
                ('FONTNAME', (0, 0), (3, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (3, 0), 10),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (0, -1), 'CENTER'),
                ('ALIGN', (1, 0), (1, -1), 'LEFT'),
                ('ALIGN', (2, 0), (2, -1), 'CENTER'),
                ('ALIGN', (3, 0), (3, -1), 'CENTER'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('LEFTPADDING', (0, 0), (-1, -1), 5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6)
            ]))
        else:
            items_table = Table(items_data, colWidths=[0.5*inch, 3*inch, 0.7*inch, 0.9*inch, 0.7*inch, 1*inch])
            items_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (5, 0), colors.HexColor('#1e3a8a')),
                ('TEXTCOLOR', (0, 0), (5, 0), colors.whitesmoke),
                ('FONTNAME', (0, 0), (5, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (5, 0), 10),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (0, -1), 'CENTER'),
                ('ALIGN', (1, 0), (1, -1), 'LEFT'),
                ('ALIGN', (2, 0), (2, -1), 'CENTER'),
                ('ALIGN', (3, 0), (3, -1), 'RIGHT'),
                ('ALIGN', (4, 0), (4, -1), 'CENTER'),
                ('ALIGN', (5, 0), (5, -1), 'RIGHT'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('LEFTPADDING', (0, 0), (-1, -1), 5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6)
            ]))
        story.append(items_table)
        story.append(Spacer(1, 10))
        
        # Totales (sin IVA para hospitalización)
        if not hide_pricing:
            total_discounts = subtotal_original_general - subtotal_general
            
            totals_data = [
                ['', '', '', '', 'TOTAL:', f"${subtotal_general:.2f}"]
            ]
            
            totals_table = Table(totals_data, colWidths=[0.5*inch, 3*inch, 0.7*inch, 0.9*inch, 0.7*inch, 1*inch])
            totals_table.setStyle(TableStyle([
                ('ALIGN', (4, 0), (-1, -1), 'RIGHT'),
                ('FONTNAME', (4, 0), (4, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (4, 0), (-1, -1), 12),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('LEFTPADDING', (0, 0), (-1, -1), 5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 5)
            ]))
            story.append(totals_table)
            story.append(Spacer(1, 10))
        
        note_style = ParagraphStyle(
            name='NoteHosp',
            parent=self.styles['Normal'],
            fontSize=8,
            textColor=colors.grey,
            alignment=TA_CENTER
        )
        story.append(Paragraph(footer_note or "Este documento es una proforma y no constituye una factura oficial.", note_style))
        story.append(Paragraph(f"Documento generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M')}", note_style))
        
        # Construir
        doc.build(story)
        buffer.seek(0)
        return buffer

    def generate_hospitalization_shift_backup_pdf(
        self,
        hospitalization,
        shift_record,
        services,
        inventory_items,
        equipment_items=None,
        transport_items=None,
        laboratory_items=None,
        waste_items=None,
        external_medication_items=None,
    ):
        """PDF de respaldo de jornada: mismo layout que proforma con cabecera de turno."""
        def _fmt_dt(dt):
            if not dt:
                return 'N/A'
            try:
                return dt.strftime('%d/%m/%Y %H:%M')
            except Exception:
                return str(dt)

        emp = getattr(shift_record, 'employee', None)
        emp_name = 'N/A'
        if emp:
            emp_name = f"{getattr(emp, 'first_name', '') or ''} {getattr(emp, 'last_name', '') or ''}".strip() or 'N/A'

        obs = getattr(shift_record, 'shift_observations', None) or ''
        if len(obs) > 3500:
            obs = obs[:3497] + '...'
        obs_safe = html_escape(obs).replace('\n', '<br/>') if obs else ''

        prefix = [
            Paragraph("<b>DATOS DEL TURNO (RESPALDO)</b>", self.styles['CustomSubtitle']),
            Spacer(1, 6),
            Paragraph(f"<b>Personal:</b> {emp_name}", self.styles['Normal']),
            Paragraph(
                f"<b>Inicio:</b> {_fmt_dt(shift_record.shift_start)} &nbsp;&nbsp; "
                f"<b>Fin:</b> {_fmt_dt(shift_record.shift_end)}",
                self.styles['Normal'],
            ),
            Paragraph(f"<b>Identificador de turno:</b> {getattr(shift_record, 'id', '')}", self.styles['Normal']),
        ]
        if obs_safe:
            prefix.append(Spacer(1, 6))
            prefix.append(Paragraph(f"<b>Observaciones al cerrar:</b><br/>{obs_safe}", self.styles['Normal']))

        return self.generate_hospitalization_proforma_pdf(
            hospitalization,
            services,
            inventory_items,
            equipment_items=equipment_items,
            transport_items=transport_items,
            laboratory_items=laboratory_items,
            waste_items=waste_items,
            external_medication_items=external_medication_items,
            document_title="RESPALDO DE TURNO (JORNADA)",
            detail_heading="ACTIVIDAD REGISTRADA EN ESTE TURNO",
            prefix_flowables=prefix,
            footer_note="Respaldo informativo de la actividad registrada durante la jornada. No constituye factura ni proforma oficial.",
            hide_pricing=True,
        )

# Instancia global del generador
pdf_generator = PDFReportGenerator()
