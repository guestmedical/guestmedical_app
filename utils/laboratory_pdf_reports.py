"""
Generador de Reportes PDF para Laboratorio
Genera reportes específicos del módulo de laboratorio
"""

from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, BaseDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, PageBreak, Frame, PageTemplate
from reportlab.platypus.flowables import HRFlowable
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from io import BytesIO
import os
from datetime import datetime
from flask import current_app
from models.company import Company, ModuleRepresentative
from models.medical_attention import LaboratoryQuote, LaboratoryQuoteItem
from models.patient import Patient
from models.employee import Employee


class LaboratoryPDFGenerator:
    """Generador de reportes PDF específicos para laboratorio"""
    
    def __init__(self):
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()
        self.company_data = None
        self.representatives = None
    
    def _setup_custom_styles(self):
        """Configurar estilos personalizados para los reportes"""
        # Estilo para títulos principales
        self.styles.add(ParagraphStyle(
            name='CustomTitle',
            parent=self.styles['Title'],
            fontSize=20,
            spaceAfter=25,
            alignment=TA_CENTER,
            textColor=colors.darkblue,
            fontName='Helvetica-Bold'
        ))
        
        # Estilo para subtítulos
        self.styles.add(ParagraphStyle(
            name='CustomHeading1',
            parent=self.styles['Heading1'],
            fontSize=14,
            spaceAfter=12,
            textColor=colors.darkblue
        ))
        
        # Estilo para encabezados de sección
        self.styles.add(ParagraphStyle(
            name='SectionHeader',
            parent=self.styles['Heading2'],
            fontSize=12,
            spaceAfter=10,
            textColor=colors.darkblue,
            fontName='Helvetica-Bold',
            spaceBefore=10
        ))
        
        # Estilo para información de empresa
        self.styles.add(ParagraphStyle(
            name='CompanyInfo',
            parent=self.styles['Normal'],
            fontSize=10,
            alignment=TA_LEFT,
            textColor=colors.darkblue
        ))
        
        # Estilo para información del cliente
        self.styles.add(ParagraphStyle(
            name='ClientInfo',
            parent=self.styles['Normal'],
            fontSize=10,
            alignment=TA_LEFT,
            textColor=colors.black
        ))
        # Estilo PatientInfo (igual que proforma de atención)
        self.styles.add(ParagraphStyle(
            name='PatientInfo',
            parent=self.styles['Normal'],
            fontSize=10,
            spaceAfter=6,
            alignment=TA_LEFT
        ))
        # Estilo título proforma (igual que /medical/attention/.../proforma)
        self.styles.add(ParagraphStyle(
            name='ProformaTitle',
            parent=self.styles['CustomTitle'],
            fontSize=20,
            textColor=colors.HexColor('#1e3a8a'),
            spaceAfter=20
        ))
        # CustomSubtitle para secciones (igual que proforma)
        self.styles.add(ParagraphStyle(
            name='CustomSubtitle',
            parent=self.styles['Heading2'],
            fontSize=14,
            spaceAfter=12,
            alignment=TA_LEFT,
            textColor=colors.darkblue
        ))
    
    def _get_company_data(self):
        """Obtener datos de la empresa como dict (para footer igual que proforma)"""
        if self.company_data is None:
            try:
                company = Company.query.filter_by(is_active=True).first()
                self.company_data = company.to_dict() if company else {}
            except Exception as e:
                if current_app:
                    current_app.logger.error(f"Error obteniendo datos de empresa: {e}")
                self.company_data = {}
        return self.company_data
    
    def _get_representatives(self):
        """Obtener representantes de módulos"""
        if self.representatives is None:
            try:
                self.representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
            except Exception as e:
                print(f"Error obteniendo representantes: {e}")
                self.representatives = []
        return self.representatives
    
    def _get_representative_by_module(self, module_code):
        """Obtener representante específico de un módulo"""
        representatives = self._get_representatives()
        for rep in representatives:
            if rep.module_code == module_code:
                return rep
        return None
    
    def _create_title_and_info_table(self, story, quote):
        """Título y tabla de datos en dos columnas (diseño idéntico a proforma de atención)"""
        # Título (igual que proforma)
        title_style = self.styles['ProformaTitle']
        story.append(Paragraph("COTIZACIÓN DE LABORATORIO", title_style))
        story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#1e3a8a')))
        story.append(Spacer(1, 12))
        
        # Tabla dos columnas: Datos de la cotización | Datos del paciente (igual que proforma)
        patient = quote.patient
        quote_code = quote.quote_code or f"COT-{quote.id:06d}"
        fecha_emision = quote.created_at.strftime('%d/%m/%Y') if quote.created_at else 'N/A'
        estado = quote.status.title() if quote.status else 'Pendiente'
        patient_name = f"{patient.first_name} {patient.last_name}" if patient else 'N/A'
        patient_id = patient.identification if patient else 'N/A'
        patient_phone = patient.phone if patient else 'N/A'
        patient_email = patient.email if patient else 'N/A'
        patient_address = patient.address if patient else 'N/A'
        patient_age = f"{patient.age} años" if patient and getattr(patient, 'age', None) is not None else 'N/A'
        
        combined_data = [
            [Paragraph('<b><font color="white">DATOS DE LA COTIZACIÓN</font></b>', self.styles['Normal']),
             Paragraph('<b><font color="white">DATOS DEL PACIENTE</font></b>', self.styles['Normal'])],
            [Paragraph(f'<b>Código:</b> {quote_code}', self.styles['PatientInfo']),
             Paragraph(f'<b>Paciente:</b> {patient_name}', self.styles['PatientInfo'])],
            [Paragraph(f'<b>Fecha:</b> {fecha_emision}', self.styles['PatientInfo']),
             Paragraph(f'<b>Identificación:</b> {patient_id}', self.styles['PatientInfo'])],
            [Paragraph(f'<b>Estado:</b> {estado}', self.styles['PatientInfo']),
             Paragraph(f'<b>Teléfono:</b> {patient_phone}', self.styles['PatientInfo'])],
            [Paragraph(f'<b>Vigencia:</b> 30 días', self.styles['PatientInfo']),
             Paragraph(f'<b>Email:</b> {patient_email}', self.styles['PatientInfo'])],
            [Paragraph('', self.styles['PatientInfo']),
             Paragraph(f'<b>Dirección:</b> {patient_address}', self.styles['PatientInfo'])],
            [Paragraph('', self.styles['PatientInfo']),
             Paragraph(f'<b>Edad:</b> {patient_age}', self.styles['PatientInfo'])]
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
    
    
    def _create_items_and_totals(self, story, quote, items_data, subtotal_general):
        """Tabla de ítems, totales, resumen y nota (diseño idéntico a proforma de atención)"""
        # Sección detalle (mismo texto que proforma)
        story.append(Paragraph("DETALLE DE SERVICIOS Y PRODUCTOS", self.styles['CustomSubtitle']))
        story.append(Spacer(1, 8))
        
        if len(items_data) == 1:
            items_data.append(['', 'Sin exámenes en esta cotización', '', '', '', '$0.00'])
        
        col_widths = [0.5*inch, 3*inch, 0.7*inch, 0.9*inch, 0.7*inch, 1*inch]
        items_table = Table(items_data, colWidths=col_widths)
        table_style = [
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
        ]
        items_table.setStyle(TableStyle(table_style))
        story.append(items_table)
        story.append(Spacer(1, 10))
        
        # Totales (mismo formato que proforma: 15% IVA)
        iva_rate = 0.15
        iva_amount = subtotal_general * iva_rate
        total_with_iva = subtotal_general + iva_amount
        totals_data = [
            ['', '', '', '', 'SUBTOTAL:', f"${subtotal_general:.2f}"],
            ['', '', '', '', f'IVA ({int(iva_rate*100)}%):', f"${iva_amount:.2f}"],
            ['', '', '', '', 'TOTAL:', f"${total_with_iva:.2f}"]
        ]
        totals_table = Table(totals_data, colWidths=col_widths)
        totals_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ALIGN', (0, 0), (4, -1), 'LEFT'),
            ('ALIGN', (5, 0), (5, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5)
        ]))
        story.append(totals_table)
        story.append(Spacer(1, 10))
        
        # Resumen por rubro (igual que proforma)
        story.append(Paragraph("<b>RESUMEN POR RUBRO</b>", self.styles['Normal']))
        story.append(Spacer(1, 3))
        summary_data = [
            ['Rubro', 'Subtotal'],
            ['Exámenes de laboratorio', f"${subtotal_general:.2f}"]
        ]
        summary_table = Table(summary_data, colWidths=[2*inch, 1.5*inch])
        summary_style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a8a')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 9),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8)
        ]
        summary_table.setStyle(TableStyle(summary_style))
        story.append(summary_table)
        story.append(Spacer(1, 10))
        
        # Nota (igual que proforma)
        note_style = ParagraphStyle(
            name='Note',
            parent=self.styles['Normal'],
            fontSize=8,
            textColor=colors.grey,
            alignment=TA_CENTER
        )
        story.append(Paragraph("Este documento es una cotización y no constituye una factura oficial.", note_style))
        story.append(Paragraph(f"Documento generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M')}", note_style))
    
    def generate_quote_pdf(self, quote_id):
        """Generar PDF de cotización de laboratorio (diseño idéntico a proforma de atención)"""
        try:
            from flask import current_app

            if not current_app:
                raise RuntimeError("No hay contexto de aplicación Flask activo")

            quote = LaboratoryQuote.query.get(quote_id)
            if not quote:
                raise ValueError(f"Cotización con ID {quote_id} no encontrada")

            buffer = BytesIO()

            # BaseDocTemplate con footer en cada página (igual que proforma)
            class ProformaDoc(BaseDocTemplate):
                def __init__(self, buffer, pdf_generator):
                    BaseDocTemplate.__init__(self, buffer,
                        rightMargin=0.5*inch, leftMargin=0.5*inch,
                        topMargin=0.5*inch, bottomMargin=2*inch)
                    self.pdf_generator = pdf_generator
                    frame = Frame(
                        self.leftMargin, self.bottomMargin,
                        self.width, self.height, id='normal'
                    )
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

            # Título y tabla dos columnas (Datos cotización | Datos paciente)
            self._create_title_and_info_table(story, quote)

            # Construir items_data igual que proforma: [#, Descripción, Cantidad, Precio Unit., Descuento, Subtotal]
            items_data = [['#', 'Descripción', 'Cantidad', 'Precio Unit.', 'Descuento', 'Subtotal']]
            subtotal_general = 0
            for i, item in enumerate(quote.quote_items or [], 1):
                exam_name = (item.item_name or item.exam_name or 'Examen')
                if getattr(item, 'laboratory_exam', None):
                    exam_name = item.laboratory_exam.name_es or item.laboratory_exam.name_en or exam_name
                descripcion = f"Laboratorio: {exam_name}"
                price = float(item.unit_price) if item.unit_price else 0
                quantity = int(item.quantity) if item.quantity else 1
                discount_pct = float(item.discount_percentage) if getattr(item, 'discount_percentage', None) else 0
                sub = price * quantity
                if discount_pct > 0:
                    sub = sub * (1 - discount_pct / 100)
                subtotal_general += sub
                discount_text = f"{discount_pct:.1f}%" if discount_pct > 0 else "-"
                items_data.append([
                    str(i),
                    Paragraph(descripcion, self.styles['Normal']),
                    str(quantity),
                    f"${price:.2f}",
                    discount_text,
                    f"${sub:.2f}"
                ])

            # Tabla de ítems, totales, resumen y nota
            self._create_items_and_totals(story, quote, items_data, subtotal_general)

            doc.build(story)
            pdf_content = buffer.getvalue()
            buffer.close()
            return pdf_content

        except Exception as e:
            if current_app:
                current_app.logger.error(f"Error generando PDF de cotización: {e}")
            raise e
    
    def generate_quote_pdf_file(self, quote_id, filename=None):
        """Generar archivo PDF de cotización"""
        try:
            pdf_content = self.generate_quote_pdf(quote_id)
            
            if not filename:
                quote = LaboratoryQuote.query.get(quote_id)
                quote_code = quote.quote_code if quote and quote.quote_code else f"COT-{quote_id:06d}"
                filename = f"cotizacion_laboratorio_{quote_code}.pdf"
            
            # Guardar archivo
            with open(filename, 'wb') as f:
                f.write(pdf_content)
            
            return filename
            
        except Exception as e:
            print(f"Error generando archivo PDF: {e}")
            raise e


# Función de conveniencia para usar desde las rutas
def generate_laboratory_quote_pdf(quote_id):
    """Función de conveniencia para generar PDF de cotización"""
    generator = LaboratoryPDFGenerator()
    return generator.generate_quote_pdf(quote_id)


def generate_laboratory_quote_pdf_file(quote_id, filename=None):
    """Función de conveniencia para generar archivo PDF de cotización"""
    generator = LaboratoryPDFGenerator()
    return generator.generate_quote_pdf_file(quote_id, filename)
