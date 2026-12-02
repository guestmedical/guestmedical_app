/**
 * JavaScript simplificado para Modal de Laboratorio
 */

// Variables globales
let selectedLaboratoryExams = [];
let currentSearchQuery = '';
let labSearchTimeout = null;

function openLaboratoryModal() {
    // Verificar que Bootstrap esté disponible
    if (typeof bootstrap === 'undefined') {
        alert('Error: Bootstrap no está disponible');
        return;
    }
    
    try {
        const modalElement = document.getElementById('laboratoryModal');
        if (!modalElement) {
            alert('Error: Modal de laboratorio no encontrado');
            return;
        }
        
        const modal = new bootstrap.Modal(modalElement);
        modal.show();
        
        // Limpiar búsqueda anterior
        const searchInput = document.getElementById('examSearchInput');
        const searchResults = document.getElementById('examSearchResults');
        
        if (searchInput) {
            searchInput.value = '';
        }
        if (searchResults) {
            searchResults.innerHTML = '';
        }
    } catch (error) {
        alert('Error al abrir modal: ' + error.message);
    }
}

function searchLaboratoryExams() {
    const searchInput = document.getElementById('examSearchInput');
    if (!searchInput) {
        return;
    }
    
    const query = searchInput.value.trim();
    // Evitar búsquedas muy frecuentes
    if (labSearchTimeout) {
        clearTimeout(labSearchTimeout);
    }
    
    if (query.length < 2) {
        const searchResults = document.getElementById('examSearchResults');
        if (searchResults) {
            searchResults.innerHTML = '';
        }
        return;
    }
    
    labSearchTimeout = setTimeout(() => {
        performExamSearch(query);
    }, 300);
}

function performExamSearch(query) {
    // Usar fetch con credenciales para mantener la sesión
    fetch(`/laboratory/api/exams/search?q=${encodeURIComponent(query)}`, {
        method: 'GET',
        credentials: 'same-origin', // Incluir cookies de sesión
        headers: {
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest'
        }
    })
    .then(response => {
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        return response.json();
    })
    .then(data => {
        if (data.success && data.exams) {
            displayExamSearchResults(data.exams);
        } else {
            showAlert('Error al buscar exámenes: ' + (data.message || 'Error desconocido'), 'error');
        }
    })
    .catch(error => {
        showAlert('Error al buscar exámenes: ' + error.message, 'error');
    });
}

function displayExamSearchResults(exams) {
    const resultsContainer = document.getElementById('examSearchResults');
    if (!resultsContainer) {
        return;
    }
    
    if (exams.length === 0) {
        resultsContainer.innerHTML = '<div class="text-muted text-center py-3">No se encontraron exámenes</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    
    exams.forEach(exam => {
        // Validar y limpiar datos para evitar errores
        const examName = (exam.name_es || exam.name || '').replace(/'/g, "\\'");
        const examDescription = (exam.description_es || exam.description || '').replace(/'/g, "\\'");
        const examCode = exam.exam_code || exam.code || 'N/A';
        const basePrice = exam.base_price || 0;
        const urgentPrice = exam.urgent_price || 0;
        const insurancePrice = exam.insurance_price || 0;
        
        html += `
            <div class="list-group-item">
                <div class="d-flex w-100 justify-content-between align-items-start mb-2">
                    <div>
                        <h6 class="mb-1">${examName}</h6>
                        <p class="mb-1 text-muted">${examDescription}</p>
                        <small class="text-muted">Código: ${examCode}</small>
                    </div>
                </div>
                <div class="d-flex gap-2 flex-wrap">
                    <button class="btn btn-sm btn-primary" onclick="selectLaboratoryExam(${exam.id}, '${examName}', '${examDescription}', ${basePrice}, 'base')">
                        <i class="fas fa-dollar-sign"></i> Base: $${basePrice.toFixed(2)}
                    </button>
                    ${urgentPrice > 0 ? `
                    <button class="btn btn-sm btn-warning" onclick="selectLaboratoryExam(${exam.id}, '${examName}', '${examDescription}', ${urgentPrice}, 'urgent')">
                        <i class="fas fa-clock"></i> Urgente: $${urgentPrice.toFixed(2)}
                    </button>
                    ` : ''}
                    ${insurancePrice > 0 ? `
                    <button class="btn btn-sm btn-success" onclick="selectLaboratoryExam(${exam.id}, '${examName}', '${examDescription}', ${insurancePrice}, 'insurance')">
                        <i class="fas fa-shield-alt"></i> Seguro: $${insurancePrice.toFixed(2)}
                    </button>
                    ` : ''}
                </div>
            </div>
        `;
    });
    
    html += '</div>';
    resultsContainer.innerHTML = html;
}

function selectLaboratoryExam(examId, name, description, price, priceType) {

    try {
        // Obtener el ID de la atención médica (si estamos editando)
        const medicalAttentionId = getMedicalAttentionId();
        // Crear el examen seleccionado
        const selectedExam = {
            exam_id: examId,
            name: name,
            description: description,
            price: price,
            price_type: priceType,
            quantity: 1,
            total_price: price
        };
        // Guardar en la base de datos o localmente
        saveLaboratoryExamToDatabase(medicalAttentionId, selectedExam);
        
        // Limpiar búsqueda
        const searchInput = document.getElementById('examSearchInput');
        const searchResults = document.getElementById('examSearchResults');
        if (searchInput) searchInput.value = '';
        if (searchResults) searchResults.innerHTML = '';
    } catch (error) {
        showAlert(`Error al seleccionar examen: ${error.message}`, 'error');
    }
}

function getMedicalAttentionId() {

    // Intentar obtener el ID de diferentes formas
    const urlParams = new URLSearchParams(window.location.search);
    const idFromUrl = urlParams.get('id');
    if (idFromUrl) {
        return parseInt(idFromUrl);
    }
    
    // Intentar obtener del contexto de la página
    const attentionIdElement = document.querySelector('[data-attention-id]');
    if (attentionIdElement) {
        const attentionId = attentionIdElement.dataset.attentionId;
        if (attentionId === 'new') {
            return null; // Nueva atención médica
        }
        return parseInt(attentionId);
    }
    
    // Si estamos en una página de nueva atención, retornar null (se manejará al guardar)
    if (window.location.pathname.includes('/medical/new')) {
        return null;
    }
    
    // Si estamos editando, intentar obtener del formulario
    const form = document.querySelector('form[action*="edit"]');
    if (form) {
        const actionUrl = form.getAttribute('action');
        const match = actionUrl.match(/\/edit\/(\d+)/);
        if (match) {
            return parseInt(match[1]);
        }
    }
    
    // Intentar extraer ID de la URL actual
    const urlMatch = window.location.pathname.match(/\/edit\/(\d+)/);
    if (urlMatch) {
        return parseInt(urlMatch[1]);
    }
    return null;
}

function saveLaboratoryExamToDatabase(medicalAttentionId, examData) {


    if (!medicalAttentionId) {
        // Si no hay ID de atención médica, solo agregar a la lista local
        selectedLaboratoryExams.push(examData);
        updateLaboratoryExamsDisplay();
        showAlert(`Examen "${examData.name}" agregado (se guardará al crear la atención)`, 'success');
        
        // Cerrar el modal
        const modal = bootstrap.Modal.getInstance(document.getElementById('laboratoryModal'));
        if (modal) {
            modal.hide();
        }
        return;
    }
    
    // Guardar en la base de datos
    const data = {
        medical_attention_id: medicalAttentionId,
        exam_id: examData.exam_id,
        price_type: examData.price_type,
        unit_price: examData.price,
        quantity: examData.quantity
    };
    fetch('/medical/laboratory/api/add', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify(data)
    })
    .then(response => {
        return response.json();
    })
    .then(result => {
        if (result.success) {
            // Recargar la lista de exámenes desde la base de datos
            loadLaboratoryExamsFromDatabase(medicalAttentionId);
            showAlert(`Examen "${examData.name}" agregado exitosamente`, 'success');
            
            // Cerrar el modal
            const modal = bootstrap.Modal.getInstance(document.getElementById('laboratoryModal'));
            if (modal) {
                modal.hide();
            }
        } else {
            showAlert(`Error al guardar examen: ${result.message}`, 'error');
        }
    })
    .catch(error => {
        showAlert(`Error al guardar examen: ${error.message}`, 'error');
    });
}

function loadLaboratoryExamsFromDatabase(medicalAttentionId) {
    if (!medicalAttentionId) {
        return;
    }
    
    fetch(`/medical/laboratory/api/attention/${medicalAttentionId}`)
    .then(response => {
        return response.json();
    })
    .then(result => {
        if (result.success) {
            selectedLaboratoryExams = result.data;
            updateLaboratoryExamsDisplay();
        } else {
        }
    })
    .catch(error => {
    });
}

function updateLaboratoryExamsDisplay() {


    const container = document.getElementById('selectedLaboratoryExams');
    if (!container) {
        return;
    }
    
    if (selectedLaboratoryExams.length === 0) {
        container.innerHTML = '<div class="text-muted text-center py-3">No hay exámenes de laboratorio seleccionados</div>';
        return;
    }
    // Calcular total
    const total = selectedLaboratoryExams.reduce((sum, exam) => sum + parseFloat(exam.total_price || 0), 0);
    
    let html = `
        <div class="table-responsive">
            <table class="table table-sm table-bordered">
                <thead class="table-light">
                    <tr>
                        <th style="width: 40%">Examen</th>
                        <th style="width: 20%">Tipo de Tarifa</th>
                        <th style="width: 15%">Precio Unit.</th>
                        <th style="width: 15%">Cantidad</th>
                        <th style="width: 10%">Total</th>
                    </tr>
                </thead>
                <tbody>
    `;
    
    selectedLaboratoryExams.forEach((exam, index) => {
        const normalizedPriceType = normalizePriceType(exam.price_type);
        const priceTypeLabel = getPriceTypeLabel(normalizedPriceType);
        const priceTypeBadge = getPriceTypeBadge(normalizedPriceType);
        
        // Usar los campos correctos según la estructura de datos (API devuelve laboratory_exam_name)
        const examName = exam.laboratory_exam_name || exam.exam_name || exam.name_es || exam.name || 'N/A';
        const examDescription = exam.exam_description || exam.description_es || exam.description || '';
        const unitPrice = parseFloat(exam.unit_price || exam.price || 0);
        const quantity = parseInt(exam.quantity || 1);
        const totalPrice = parseFloat(exam.total_price || 0);
        
        html += `
            <tr>
                <td>
                    <div>
                        <strong>${examName}</strong>
                        <br><small class="text-muted">${examDescription}</small>
                    </div>
                </td>
                <td>
                    <span class="badge ${priceTypeBadge}">${priceTypeLabel}</span>
                </td>
                <td>$${unitPrice.toFixed(2)}</td>
                <td>
                    <div class="d-flex align-items-center gap-1">
                        <button class="btn btn-sm btn-outline-primary" onclick="updateExamQuantity(${index}, 0)" style="padding: 0.25rem 0.5rem;">-</button>
                        <span class="fw-bold">${quantity}</span>
                        <button class="btn btn-sm btn-outline-primary" onclick="updateExamQuantity(${index}, 2)" style="padding: 0.25rem 0.5rem;">+</button>
                    </div>
                </td>
                <td>$${totalPrice.toFixed(2)}</td>
            </tr>
        `;
    });
    
    html += `
                </tbody>
                <tfoot class="table-dark">
                    <tr>
                        <td colspan="4" class="text-end fw-bold">TOTAL LABORATORIO:</td>
                        <td class="fw-bold">$${total.toFixed(2)}</td>
                    </tr>
                </tfoot>
            </table>
        </div>
    `;
    
    container.innerHTML = html;
    
    // Actualizar campo oculto con datos de laboratorio
    updateLaboratoryDataForForm();
}

function updateLaboratoryDataForForm() {
    const laboratoryData = selectedLaboratoryExams.map(exam => ({
        exam_id: exam.exam_id,
        name: exam.name,
        price: exam.price,
        price_type: exam.price_type,
        quantity: exam.quantity,
        total_price: exam.total_price
    }));
    
    const laboratoryDataField = document.getElementById('selected_laboratory_data');
    if (laboratoryDataField) {
        laboratoryDataField.value = JSON.stringify(laboratoryData);
    }
}

function getPriceTypeLabel(priceType) {
    switch(priceType) {
        case 'base': return 'Base';
        case 'urgent': return 'Urgente';
        case 'insurance': return 'Seguro';
        case 'base_price': return 'Base';
        case 'urgent_price': return 'Urgente';
        case 'insurance_price': return 'Seguro';
        default: return priceType;
    }
}

function getPriceTypeBadge(priceType) {
    switch(priceType) {
        case 'base': return 'bg-primary';
        case 'urgent': return 'bg-warning';
        case 'insurance': return 'bg-success';
        case 'base_price': return 'bg-primary';
        case 'urgent_price': return 'bg-warning';
        case 'insurance_price': return 'bg-success';
        default: return 'bg-secondary';
    }
}

function normalizePriceType(priceType) {
    if (!priceType) return '';
    if (priceType === 'base_price') return 'base';
    if (priceType === 'urgent_price') return 'urgent';
    if (priceType === 'insurance_price') return 'insurance';
    return priceType;
}

function updateExamQuantity(index, newQuantity) {
    if (newQuantity <= 0) {
        removeLaboratoryExam(index);
        return;
    }
    
    const exam = selectedLaboratoryExams[index];
    exam.quantity = newQuantity;
    exam.total_price = (exam.unit_price || exam.price) * newQuantity;
    
    // Si tiene ID de base de datos, actualizar en la base de datos
    if (exam.id && exam.id > 0) {
        updateLaboratoryExamInDatabase(exam.id, exam.quantity, exam.total_price);
    }
    
    updateLaboratoryExamsDisplay();
}

function removeLaboratoryExam(index) {
    const exam = selectedLaboratoryExams[index];
    
    // Si tiene ID de base de datos, eliminar de la base de datos
    if (exam.id && exam.id > 0) {
        deleteLaboratoryExamFromDatabase(exam.id);
    }
    
    selectedLaboratoryExams.splice(index, 1);
    updateLaboratoryExamsDisplay();
}

function updateLaboratoryExamInDatabase(examId, quantity, totalPrice) {
    fetch(`/medical/laboratory/api/update/${examId}`, {
        method: 'PUT',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify({
            quantity: quantity,
            total_price: totalPrice
        })
    })
    .then(response => response.json())
    .then(result => {
        if (result.success) {
        } else {
            showAlert(`Error al actualizar examen: ${result.message}`, 'error');
        }
    })
    .catch(error => {
        showAlert(`Error al actualizar examen: ${error.message}`, 'error');
    });
}

function deleteLaboratoryExamFromDatabase(examId) {
    fetch(`/medical/laboratory/api/remove/${examId}`, {
        method: 'DELETE'
    })
    .then(response => response.json())
    .then(result => {
        if (result.success) {
        } else {
            showAlert(`Error al eliminar examen: ${result.message}`, 'error');
        }
    })
    .catch(error => {
        showAlert(`Error al eliminar examen: ${error.message}`, 'error');
    });
}

function clearLaboratoryExams() {
    const medicalAttentionId = getMedicalAttentionId();
    if (medicalAttentionId) {
        // Limpiar de la base de datos
        fetch(`/medical/laboratory/api/clear/${medicalAttentionId}`, {
            method: 'DELETE'
        })
        .then(response => response.json())
        .then(result => {
            if (result.success) {
                selectedLaboratoryExams = [];
                updateLaboratoryExamsDisplay();
                showAlert('Exámenes de laboratorio limpiados exitosamente', 'success');
            } else {
                showAlert(`Error al limpiar exámenes: ${result.message}`, 'error');
            }
        })
        .catch(error => {
            showAlert(`Error al limpiar exámenes: ${error.message}`, 'error');
        });
    } else {
        // Solo limpiar localmente
        selectedLaboratoryExams = [];
        updateLaboratoryExamsDisplay();
        showAlert('Exámenes de laboratorio limpiados', 'info');
    }
}

function getSelectedLaboratoryExams() {
    return selectedLaboratoryExams;
}

function showAlert(message, type = 'info') {
    // Crear alert temporal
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
    // Configurar evento de búsqueda
    const searchInput = document.getElementById('examSearchInput');
    if (searchInput) {
        searchInput.addEventListener('input', searchLaboratoryExams);
    } else {
    }
    
    // Cargar exámenes existentes si estamos editando una atención médica
    const medicalAttentionId = getMedicalAttentionId();
    if (medicalAttentionId) {
        loadLaboratoryExamsFromDatabase(medicalAttentionId);
    }
});


