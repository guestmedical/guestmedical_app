/**
 * JavaScript para Modal de Laboratorio en Atención Médica
 * Gestiona la creación y edición de cotizaciones de laboratorio
 */

// Variables globales
let selectedLaboratoryExams = [];
let currentSearchQuery = '';
let searchTimeout = null;

/**
 * Abre el modal de laboratorio
 */
function openLaboratoryModal() {
    // Verificar que Bootstrap esté disponible
    if (typeof bootstrap === 'undefined') {
        return;
    }
    
    const modal = new bootstrap.Modal(document.getElementById('laboratoryModal'));
    modal.show();
    
    // Limpiar búsqueda anterior
    document.getElementById('examSearchInput').value = '';
    document.getElementById('examSearchResults').innerHTML = '';
    currentSearchQuery = '';
}

/**
 * Busca exámenes de laboratorio
 */
function searchLaboratoryExams() {
    const query = document.getElementById('examSearchInput').value.trim();
    
    // Evitar búsquedas muy frecuentes
    if (searchTimeout) {
        clearTimeout(searchTimeout);
    }
    
    if (query.length < 2) {
        document.getElementById('examSearchResults').innerHTML = '';
        return;
    }
    
    searchTimeout = setTimeout(() => {
        performExamSearch(query);
    }, 300);
}

/**
 * Realiza la búsqueda de exámenes
 */
function performExamSearch(query) {
    fetch(`/laboratory/api/exams/search?q=${encodeURIComponent(query)}`)
        .then(response => response.json())
        .then(data => {
            if (data.exams) {
                displayExamSearchResults(data.exams);
            } else {
                showAlert('Error al buscar exámenes', 'error');
            }
        })
        .catch(error => {
            showAlert('Error al buscar exámenes', 'error');
        });
}

/**
 * Muestra los resultados de búsqueda de exámenes
 */
function displayExamSearchResults(exams) {
    const resultsContainer = document.getElementById('examSearchResults');
    
    if (exams.length === 0) {
        resultsContainer.innerHTML = '<div class="text-muted text-center py-3">No se encontraron exámenes</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    
    exams.forEach(exam => {
        html += `
            <div class="list-group-item list-group-item-action" onclick="selectLaboratoryExam(${exam.id}, '${exam.name}', '${exam.description}', ${exam.base_price}, ${exam.urgent_price}, ${exam.insurance_price})">
                <div class="d-flex w-100 justify-content-between">
                    <h6 class="mb-1">${exam.name}</h6>
                    <small class="text-muted">${exam.code}</small>
                </div>
                <p class="mb-1 text-muted">${exam.description}</p>
                <small>
                    <span class="badge bg-primary">Base: $${exam.base_price.toFixed(2)}</span>
                    ${exam.urgent_price > 0 ? `<span class="badge bg-warning">Urgente: $${exam.urgent_price.toFixed(2)}</span>` : ''}
                    ${exam.insurance_price > 0 ? `<span class="badge bg-success">Seguro: $${exam.insurance_price.toFixed(2)}</span>` : ''}
                </small>
            </div>
        `;
    });
    
    html += '</div>';
    resultsContainer.innerHTML = html;
}

/**
 * Selecciona un examen de laboratorio
 */
function selectLaboratoryExam(examId, name, description, basePrice, urgentPrice, insurancePrice) {
    // Verificar si ya está seleccionado
    const existingIndex = selectedLaboratoryExams.findIndex(item => item.exam_id === examId);
    if (existingIndex !== -1) {
        selectedLaboratoryExams[existingIndex].quantity += 1;
    } else {
        selectedLaboratoryExams.push({
            exam_id: examId,
            name: name,
            description: description,
            base_price: basePrice,
            urgent_price: urgentPrice,
            insurance_price: insurancePrice,
            quantity: 1,
            unit_price: basePrice, // Precio por defecto
            total_price: basePrice
        });
    }
    
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
    
    // Cerrar modal de búsqueda
    document.getElementById('examSearchInput').value = '';
    document.getElementById('examSearchResults').innerHTML = '';
}

/**
 * Actualiza la visualización de exámenes seleccionados
 */
function updateLaboratoryExamsDisplay() {
    const container = document.getElementById('selectedLaboratoryExams');
    
    if (selectedLaboratoryExams.length === 0) {
        container.innerHTML = '<div class="text-muted text-center py-3">No hay exámenes seleccionados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    
    selectedLaboratoryExams.forEach((exam, index) => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div class="flex-grow-1">
                        <h6 class="mb-1">${exam.name}</h6>
                        <p class="mb-1 text-muted small">${exam.description}</p>
                        <div class="d-flex gap-2">
                            <div class="input-group input-group-sm" style="width: 120px;">
                                <span class="input-group-text">Cant:</span>
                                <input type="number" class="form-control" value="${exam.quantity}" 
                                       min="1" max="99" 
                                       onchange="updateExamQuantity(${index}, this.value)">
                            </div>
                            <div class="input-group input-group-sm" style="width: 150px;">
                                <span class="input-group-text">Precio:</span>
                                <select class="form-select" onchange="updateExamPrice(${index}, this.value)">
                                    <option value="base" ${exam.unit_price === exam.base_price ? 'selected' : ''}>Base: $${exam.base_price.toFixed(2)}</option>
                                    ${exam.urgent_price > 0 ? `<option value="urgent" ${exam.unit_price === exam.urgent_price ? 'selected' : ''}>Urgente: $${exam.urgent_price.toFixed(2)}</option>` : ''}
                                    ${exam.insurance_price > 0 ? `<option value="insurance" ${exam.unit_price === exam.insurance_price ? 'selected' : ''}>Seguro: $${exam.insurance_price.toFixed(2)}</option>` : ''}
                                </select>
                            </div>
                            <span class="badge bg-primary">Total: $${exam.total_price.toFixed(2)}</span>
                        </div>
                    </div>
                    <button type="button" class="btn btn-sm btn-outline-danger" onclick="removeLaboratoryExam(${index})">
                        <i class="fas fa-times"></i>
                    </button>
                </div>
            </div>
        `;
    });
    
    html += '</div>';
    container.innerHTML = html;
}

/**
 * Actualiza la cantidad de un examen
 */
function updateExamQuantity(index, quantity) {
    const qty = parseInt(quantity) || 1;
    selectedLaboratoryExams[index].quantity = Math.max(1, Math.min(99, qty));
    selectedLaboratoryExams[index].total_price = selectedLaboratoryExams[index].unit_price * selectedLaboratoryExams[index].quantity;
    
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
}

/**
 * Actualiza el precio de un examen
 */
function updateExamPrice(index, priceType) {
    const exam = selectedLaboratoryExams[index];
    
    switch (priceType) {
        case 'urgent':
            exam.unit_price = exam.urgent_price;
            break;
        case 'insurance':
            exam.unit_price = exam.insurance_price;
            break;
        default:
            exam.unit_price = exam.base_price;
    }
    
    exam.total_price = exam.unit_price * exam.quantity;
    
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
}

/**
 * Elimina un examen de la selección
 */
function removeLaboratoryExam(index) {
    selectedLaboratoryExams.splice(index, 1);
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
}

/**
 * Actualiza el total de laboratorio
 */
function updateLaboratoryTotal() {
    const total = selectedLaboratoryExams.reduce((sum, exam) => sum + exam.total_price, 0);
    document.getElementById('laboratoryTotal').textContent = `$${total.toFixed(2)}`;
}

/**
 * Guarda la cotización de laboratorio
 */
function saveLaboratoryQuote() {
    if (selectedLaboratoryExams.length === 0) {
        showAlert('Debe seleccionar al menos un examen', 'warning');
        return;
    }
    
    const medicalAttentionId = document.getElementById('medical_attention_id').value;
    const patientId = document.getElementById('patient_id').value;
    const urgentDelivery = document.getElementById('urgentDelivery').checked;
    const insuranceCoverage = document.getElementById('insuranceCoverage').checked;
    
    const examItems = selectedLaboratoryExams.map(exam => ({
        exam_id: exam.exam_id,
        quantity: exam.quantity
    }));
    
    const data = {
        medical_attention_id: medicalAttentionId || null,
        patient_id: patientId,
        exam_items: examItems,
        urgent_delivery: urgentDelivery,
        insurance_coverage: insuranceCoverage
    };
    fetch('/laboratory/api/quotes/create', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify(data)
    })
    .then(response => response.json())
    .then(data => {
        if (data.success) {
            showAlert('Cotización de laboratorio creada exitosamente', 'success');
            
            // Cerrar modal
            const modal = bootstrap.Modal.getInstance(document.getElementById('laboratoryModal'));
            modal.hide();
            
            // Limpiar selección
            selectedLaboratoryExams = [];
            updateLaboratoryExamsDisplay();
            updateLaboratoryTotal();
            
            // Recargar la página para mostrar la nueva cotización
            setTimeout(() => {
                window.location.reload();
            }, 1000);
        } else {
            showAlert(data.message || 'Error al crear cotización', 'error');
        }
    })
    .catch(error => {
        showAlert('Error al crear cotización de laboratorio', 'error');
    });
}

/**
 * Limpia todos los exámenes seleccionados
 */
function clearLaboratoryExams() {
    selectedLaboratoryExams = [];
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
}

/**
 * Muestra una alerta
 */
function showAlert(message, type) {
    // Crear alerta temporal
    const alertDiv = document.createElement('div');
    alertDiv.className = `alert alert-${type === 'error' ? 'danger' : type} alert-dismissible fade show position-fixed`;
    alertDiv.style.cssText = 'top: 20px; right: 20px; z-index: 9999; min-width: 300px;';
    alertDiv.innerHTML = `
        ${message}
        <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
    `;
    
    document.body.appendChild(alertDiv);
    
    // Auto-remover después de 5 segundos
    setTimeout(() => {
        if (alertDiv.parentNode) {
            alertDiv.parentNode.removeChild(alertDiv);
        }
    }, 5000);
}

// Inicialización cuando el DOM esté listo
document.addEventListener('DOMContentLoaded', function() {
    // Configurar event listeners
    const examSearchInput = document.getElementById('examSearchInput');
    if (examSearchInput) {
        examSearchInput.addEventListener('input', searchLaboratoryExams);
    }
    
    // Inicializar display
    updateLaboratoryExamsDisplay();
    updateLaboratoryTotal();
});


