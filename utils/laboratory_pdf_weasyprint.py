#!/usr/bin/env python3
"""
Generador de PDFs profesionales para laboratorio usando WeasyPrint
Permite crear diseños mucho más atractivos con HTML y CSS
"""

import os
from datetime import datetime
from io import BytesIO
from flask import current_app
from weasyprint import HTML, CSS
from weasyprint.text.fonts import FontConfiguration

from models.company import Company, ModuleRepresentative
from models.medical_attention import LaboratoryQuote, LaboratoryQuoteItem
from models.patient import Patient


class LaboratoryWeasyPrintGenerator:
    """Generador de PDFs profesionales usando WeasyPrint"""
    
    def __init__(self):
        self.font_config = FontConfiguration()
    
    def _get_company_data(self):
        """Obtener datos de la empresa"""
        try:
            return Company.query.filter_by(is_active=True).first()
        except Exception as e:
            print(f"Error obteniendo datos de empresa: {e}")
            return None
    
    def _get_representative_by_module(self, module_code):
        """Obtener representante por módulo"""
        try:
            representatives = ModuleRepresentative.query.filter_by(is_active=True).all()
            for rep in representatives:
                if rep.module_code == module_code:
                    return rep
            return None
        except Exception as e:
            print(f"Error obteniendo representante: {e}")
            return None
    
    def _generate_html_template(self, quote):
        """Generar plantilla HTML profesional"""
        company = self._get_company_data()
        representative = self._get_representative_by_module('LABORATORY')
        
        # Calcular totales
        subtotal = float(quote.total_amount) if quote.total_amount else 0.0
        iva_rate = 0.15  # 15% IVA
        iva_amount = subtotal * iva_rate
        total = subtotal + iva_amount
        
        # Información de la empresa
        company_name = company.business_name if company else "GUEST MEDICAL"
        company_ruc = company.ruc if company else "1234567890001"
        company_address = company.address if company else "Guayaquil, Ecuador"
        company_phone = company.phone if company else "(04) 123-4567"
        company_email = company.email if company else "info@guestmedical.com"
        
        # Información del paciente
        patient_name = f"{quote.patient.first_name} {quote.patient.last_name}" if quote.patient else "Sin información"
        patient_doc = quote.patient.identification if quote.patient else "No registrado"
        patient_phone = quote.patient.phone if quote.patient else "No registrado"
        patient_email = quote.patient.email if quote.patient else "No registrado"
        
        # Información del representante
        rep_name = representative.representative_name if representative else "Por asignar"
        rep_position = representative.representative_position if representative else "Representante de Laboratorio"
        rep_phone = representative.representative_phone if representative else "Por asignar"
        rep_email = representative.representative_email if representative else "Por asignar"
        
        html_template = f"""
        <!DOCTYPE html>
        <html lang="es">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>Cotización de Laboratorio</title>
            <style>
                {self._get_css_styles()}
            </style>
        </head>
        <body>
            <div class="container">
                <!-- Header -->
                <header class="header">
                    <h1 class="main-title">COTIZACIÓN DE LABORATORIO</h1>
                    <div class="company-info">
                        <h2 class="company-name">{company_name}</h2>
                        <p class="company-details">
                            <strong>RUC:</strong> {company_ruc}<br>
                            <strong>Dirección:</strong> {company_address}<br>
                            <strong>Teléfono:</strong> {company_phone} | <strong>Email:</strong> {company_email}
                        </p>
                    </div>
                </header>
                
                <!-- Quote Information -->
                <section class="section">
                    <h3 class="section-title">INFORMACIÓN DE LA COTIZACIÓN</h3>
                    <div class="info-grid">
                        <div class="info-item">
                            <span class="label">Código de Cotización:</span>
                            <span class="value">{quote.quote_code or f'COT-{quote.id:06d}'}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Fecha de Emisión:</span>
                            <span class="value">{quote.created_at.strftime('%d/%m/%Y %H:%M')}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Estado:</span>
                            <span class="value">{quote.status.title() if quote.status else 'Pendiente'}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Vigencia:</span>
                            <span class="value">30 días desde la emisión</span>
                        </div>
                    </div>
                </section>
                
                <!-- Patient Information -->
                <section class="section">
                    <h3 class="section-title">INFORMACIÓN DEL PACIENTE</h3>
                    <div class="info-grid">
                        <div class="info-item">
                            <span class="label">Nombre Completo:</span>
                            <span class="value">{patient_name}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Documento de Identidad:</span>
                            <span class="value">{patient_doc}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Teléfono:</span>
                            <span class="value">{patient_phone}</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Correo Electrónico:</span>
                            <span class="value">{patient_email}</span>
                        </div>
                    </div>
                </section>
                
                <!-- Exams Table -->
                <section class="section">
                    <h3 class="section-title">DETALLE DE EXÁMENES SOLICITADOS</h3>
                    <table class="exams-table">
                        <thead>
                            <tr>
                                <th>Item</th>
                                <th>Descripción del Examen</th>
                                <th>Código</th>
                                <th>Precio Unit.</th>
                                <th>Cantidad</th>
                                <th>Subtotal</th>
                            </tr>
                        </thead>
                        <tbody>
                            {self._generate_exams_rows(quote)}
                        </tbody>
                    </table>
                </section>
                
                <!-- Financial Summary -->
                <section class="section">
                    <h3 class="section-title">RESUMEN FINANCIERO</h3>
                    <div class="summary-table">
                        <div class="summary-row">
                            <span class="summary-label">Subtotal:</span>
                            <span class="summary-value">${subtotal:.2f}</span>
                        </div>
                        <div class="summary-row">
                            <span class="summary-label">IVA (15%):</span>
                            <span class="summary-value">${iva_amount:.2f}</span>
                        </div>
                        <div class="summary-row total-row">
                            <span class="summary-label">TOTAL A PAGAR:</span>
                            <span class="summary-value">${total:.2f}</span>
                        </div>
                    </div>
                </section>
                
                <!-- Delivery Conditions -->
                <section class="section">
                    <h3 class="section-title">CONDICIONES DE ENTREGA</h3>
                    <div class="info-grid">
                        <div class="info-item">
                            <span class="label">Tiempo de entrega:</span>
                            <span class="value">24-48 horas hábiles</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Formato de entrega:</span>
                            <span class="value">Digital (PDF)</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Vigencia de la cotización:</span>
                            <span class="value">30 días desde la emisión</span>
                        </div>
                        <div class="info-item">
                            <span class="label">Método de pago:</span>
                            <span class="value">Transferencia bancaria o efectivo</span>
                        </div>
                    </div>
                </section>
                
                <!-- Important Notes -->
                <section class="section">
                    <h3 class="section-title">NOTAS IMPORTANTES</h3>
                    <div class="notes">
                        <ul>
                            <li>Esta cotización es válida por 30 días desde la fecha de emisión.</li>
                            <li>Los precios están sujetos a cambios sin previo aviso.</li>
                            <li>Para la realización de exámenes se requiere presentar este documento.</li>
                            <li>Los resultados se entregarán en formato digital.</li>
                            <li>Para consultas o aclaraciones contactar al representante del laboratorio.</li>
                        </ul>
                    </div>
                </section>
                
                <!-- Footer -->
                <footer class="footer">
                    <p class="generation-date">
                        Documento generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M')}
                    </p>
                </footer>
            </div>
        </body>
        </html>
        """
        
        return html_template
    
    def _generate_exams_rows(self, quote):
        """Generar filas de la tabla de exámenes"""
        rows = ""
        if quote.quote_items:
            for i, item in enumerate(quote.quote_items, 1):
                exam_code = item.laboratory_exam.exam_code if item.laboratory_exam else '-'
                exam_name = item.item_name or item.exam_name or 'Examen'
                
                # Truncar nombre si es muy largo
                if len(exam_name) > 30:
                    exam_name = exam_name[:27] + '...'
                
                unit_price = item.unit_price if item.unit_price else 0.00
                total_price = item.total_price if item.total_price else 0.00
                
                rows += f"""
                <tr>
                    <td>{i}</td>
                    <td>{exam_name}</td>
                    <td>{exam_code}</td>
                    <td class="text-right">${unit_price:.2f}</td>
                    <td class="text-center">{item.quantity}</td>
                    <td class="text-right">${total_price:.2f}</td>
                </tr>
                """
        else:
            rows = """
            <tr>
                <td colspan="6" class="text-center">No hay exámenes en esta cotización</td>
            </tr>
            """
        
        return rows
    
    def _get_css_styles(self):
        """Obtener estilos CSS profesionales"""
        return """
        @page {
            size: A4;
            margin: 1cm;
        }
        
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Arial', sans-serif;
            font-size: 12px;
            line-height: 1.4;
            color: #333;
            background: white;
        }
        
        .container {
            max-width: 100%;
            margin: 0 auto;
        }
        
        .header {
            text-align: center;
            margin-bottom: 30px;
            padding-bottom: 20px;
            border-bottom: 3px solid #2c5aa0;
        }
        
        .main-title {
            font-size: 24px;
            font-weight: bold;
            color: #2c5aa0;
            margin-bottom: 20px;
            text-transform: uppercase;
            letter-spacing: 1px;
        }
        
        .company-name {
            font-size: 18px;
            font-weight: bold;
            color: #333;
            margin-bottom: 10px;
        }
        
        .company-details {
            font-size: 11px;
            color: #666;
            line-height: 1.6;
        }
        
        .section {
            margin-bottom: 25px;
            page-break-inside: avoid;
        }
        
        .section-title {
            font-size: 14px;
            font-weight: bold;
            color: #2c5aa0;
            margin-bottom: 15px;
            padding: 8px 12px;
            background: #f8f9fa;
            border-left: 4px solid #2c5aa0;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }
        
        .info-grid {
            display: table;
            width: 100%;
            border-collapse: collapse;
        }
        
        .info-item {
            display: table-row;
        }
        
        .info-item .label {
            display: table-cell;
            width: 40%;
            padding: 8px 12px;
            font-weight: bold;
            background: #f5f5f5;
            border: 1px solid #ddd;
            vertical-align: top;
        }
        
        .info-item .value {
            display: table-cell;
            padding: 8px 12px;
            border: 1px solid #ddd;
            vertical-align: top;
        }
        
        .exams-table {
            width: 100%;
            border-collapse: collapse;
            margin-top: 10px;
        }
        
        .exams-table th {
            background: #2c5aa0;
            color: white;
            padding: 10px 8px;
            font-weight: bold;
            text-align: center;
            font-size: 11px;
        }
        
        .exams-table td {
            padding: 8px;
            border: 1px solid #ddd;
            font-size: 11px;
        }
        
        .exams-table tbody tr:nth-child(even) {
            background: #f9f9f9;
        }
        
        .exams-table tbody tr:hover {
            background: #f0f8ff;
        }
        
        .text-right {
            text-align: right;
        }
        
        .text-center {
            text-align: center;
        }
        
        .summary-table {
            width: 100%;
            max-width: 400px;
            margin-left: auto;
        }
        
        .summary-row {
            display: flex;
            justify-content: space-between;
            padding: 8px 12px;
            border: 1px solid #ddd;
            margin-bottom: 2px;
        }
        
        .summary-row.total-row {
            background: #e8f5e8;
            font-weight: bold;
            font-size: 14px;
            color: #2d5a2d;
            border: 2px solid #4caf50;
        }
        
        .summary-label {
            font-weight: bold;
        }
        
        .summary-value {
            font-weight: bold;
        }
        
        .notes {
            background: #fff9e6;
            padding: 15px;
            border-left: 4px solid #ff9800;
            border-radius: 4px;
        }
        
        .notes ul {
            margin-left: 20px;
        }
        
        .notes li {
            margin-bottom: 5px;
            color: #666;
        }
        
        .footer {
            margin-top: 40px;
            padding-top: 20px;
            border-top: 1px solid #ddd;
            text-align: center;
        }
        
        .generation-date {
            font-size: 10px;
            color: #999;
            font-style: italic;
        }
        
        /* Responsive adjustments */
        @media print {
            .section {
                page-break-inside: avoid;
            }
            
            .exams-table {
                page-break-inside: auto;
            }
            
            .exams-table tr {
                page-break-inside: avoid;
                page-break-after: auto;
            }
        }
        """
    
    def generate_quote_pdf(self, quote_id):
        """Generar PDF de cotización usando WeasyPrint"""
        try:
            from flask import current_app
            
            if not current_app:
                raise RuntimeError("No hay contexto de aplicación Flask activo")
            
            # Obtener la cotización
            quote = LaboratoryQuote.query.get(quote_id)
            if not quote:
                raise ValueError(f"Cotización con ID {quote_id} no encontrada")
            
            # Generar HTML
            html_content = self._generate_html_template(quote)
            
            # Crear PDF con WeasyPrint
            html_doc = HTML(string=html_content)
            css_doc = CSS(string=self._get_css_styles(), font_config=self.font_config)
            
            # Generar PDF en memoria
            pdf_bytes = html_doc.write_pdf(stylesheets=[css_doc], font_config=self.font_config)
            
            return pdf_bytes
            
        except Exception as e:
            print(f"Error generando PDF con WeasyPrint: {e}")
            raise e
    
    def generate_quote_pdf_file(self, quote_id, filename=None):
        """Generar archivo PDF usando WeasyPrint"""
        try:
            if not filename:
                filename = f"cotizacion_laboratorio_{quote_id}.pdf"
            
            # Generar PDF
            pdf_content = self.generate_quote_pdf(quote_id)
            
            # Guardar archivo
            with open(filename, 'wb') as f:
                f.write(pdf_content)
            
            return filename
            
        except Exception as e:
            print(f"Error generando archivo PDF: {e}")
            raise e


# Funciones de conveniencia
def generate_laboratory_quote_pdf_weasyprint(quote_id):
    """Generar PDF de cotización usando WeasyPrint"""
    generator = LaboratoryWeasyPrintGenerator()
    return generator.generate_quote_pdf(quote_id)


def generate_laboratory_quote_pdf_file_weasyprint(quote_id, filename=None):
    """Generar archivo PDF usando WeasyPrint"""
    generator = LaboratoryWeasyPrintGenerator()
    return generator.generate_quote_pdf_file(quote_id, filename)
