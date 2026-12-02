/**
 * Sistema de reservas temporales de inventario para atenciones médicas
 */

// Variables globales para reservas
var selectedInventoryReservations = selectedInventoryReservations || [];
var currentSelectedItem = currentSelectedItem || null;
var currentBatches = currentBatches || [];
var inventorySearchTimeout = inventorySearchTimeout || null;

// Funciones para el nuevo sistema de reservas de inventario

function openInventoryModal() {
    // Verificar si Bootstrap está disponible
    if (typeof bootstrap === 'undefined') {
        alert('Error: Bootstrap no está cargado. Recarga la página.');
        return;
    }
    
    const modalElement = document.getElementById('inventoryModal');
    if (!modalElement) {
        return;
    }
    const modal = new bootstrap.Modal(modalElement);
    modal.show();
    
    // Limpiar búsqueda anterior
    $('#inventorySearch').val('');
    $('#inventoryItemsList').html(`
        <div class="text-center text-muted py-3">
            <i class="fas fa-search"></i> Ingresa un término de búsqueda para encontrar medicamentos
        </div>
    `);
    
    // Configurar búsqueda en tiempo real
    $('#inventorySearch').off('input').on('input', function() {
        const query = $(this).val().trim();
        // Limpiar timeout anterior
        if (inventorySearchTimeout) {
            clearTimeout(inventorySearchTimeout);
        }
        
        if (query.length < 2) {
            $('#inventoryItemsList').html(`
                <div class="text-center text-muted py-3">
                    <i class="fas fa-search"></i> Ingresa al menos 2 caracteres para buscar
                </div>
            `);
            return;
        }
        
        // Búsqueda con debounce de 300ms
        inventorySearchTimeout = setTimeout(() => {
            searchInventoryItems();
        }, 300);
    });
}

function searchInventoryItems() {
    const searchTerm = $('#inventorySearch').val().trim();
    if (!searchTerm || searchTerm.length < 2) {
        $('#inventoryItemsList').html(`
            <div class="text-center text-muted py-3">
                <i class="fas fa-search"></i> Ingresa al menos 2 caracteres para buscar
            </div>
        `);
        return;
    }
    
    $('#inventoryItemsList').html(`
        <div class="text-center py-3">
            <i class="fas fa-spinner fa-spin"></i> Buscando medicamentos...
        </div>
    `);
    
    const url = `/inventory/reservations/api/items/search?q=${encodeURIComponent(searchTerm)}`;
    $.get(url, function(data) {
        displayInventoryItems(data.items);
    }).fail(function(xhr, status, error) {

        $('#inventoryItemsList').html(`
            <div class="alert alert-danger">
                <i class="fas fa-exclamation-triangle"></i> Error al buscar medicamentos: ${error}
            </div>
        `);
    });
}

function displayInventoryItems(items) {
    if (items.length === 0) {
        $('#inventoryItemsList').html(`
            <div class="text-center text-muted py-3">
                <i class="fas fa-search"></i> No se encontraron medicamentos
            </div>
        `);
        return;
    }
    
    let html = '<div class="list-group">';
    items.forEach(function(item) {
        html += `
            <div class="list-group-item list-group-item-action" 
                 onclick="selectInventoryItem(${item.id}, '${item.name.replace(/'/g, "\\'")}', ${item.available_stock}, '${item.unit_measure}')">
                <div class="d-flex justify-content-between align-items-start">
                    <div>
                        <h6 class="mb-1">${item.name}</h6>
                        <p class="mb-1 text-muted">${item.description || 'Sin descripción'}</p>
                        <small class="text-muted">Código: ${item.item_code}</small>
                    </div>
                    <div class="text-end">
                        <div class="mb-1">
                            <span class="badge bg-info">Stock: ${item.available_stock} ${item.unit_measure}</span>
                        </div>
                        <div>
                            <span class="badge bg-success">$${item.sale_price.toFixed(2)}</span>
                        </div>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    $('#inventoryItemsList').html(html);
}

function selectInventoryItem(itemId, itemName, availableStock, unitMeasure) {
    currentSelectedItem = {
        id: itemId,
        name: itemName,
        available_stock: availableStock,
        unit_measure: unitMeasure
    };
    
    // Limpiar lotes anteriores
    currentBatches = [];
    
    $('#selectedItemName').text(itemName);
    $('#availableStock').text(availableStock);
    $('#unitMeasureText').text(unitMeasure);
    $('#unitMeasure').text(unitMeasure);
    $('#totalQuantity').val(0);
    $('#batchSummaryText').text('Selecciona cantidades en los lotes disponibles');
    
    // Cerrar modal de búsqueda y abrir modal de lotes
    const searchModal = bootstrap.Modal.getInstance(document.getElementById('inventoryModal'));
    searchModal.hide();
    
    const batchModal = new bootstrap.Modal(document.getElementById('batchSelectionModal'));
    batchModal.show();
    
    // Cargar lotes del item
    loadItemBatches(itemId);
}

function loadItemBatches(itemId) {
    $('#batchesContainer').html(`
        <div class="text-center text-muted py-3">
            <i class="fas fa-spinner fa-spin"></i> Cargando lotes disponibles...
        </div>
    `);
    
    $.get(`/inventory/reservations/api/items/${itemId}/batches`, function(data) {
        displayBatches(data.batches);
    }).fail(function() {
        $('#batchesContainer').html(`
            <div class="text-center text-danger py-3">
                <i class="fas fa-exclamation-triangle"></i> Error al cargar lotes
            </div>
        `);
    });
}

function displayBatches(batches) {
    if (batches.length === 0) {
        $('#batchesContainer').html(`
            <div class="text-center text-muted py-3">
                <i class="fas fa-boxes"></i> No hay lotes disponibles para este medicamento
            </div>
        `);
        return;
    }
    
    currentBatches = batches;
    
    let html = `
        <table class="table table-sm table-bordered">
            <thead class="table-light">
                <tr>
                    <th>Lote</th>
                    <th>Fabricante</th>
                    <th>Vencimiento</th>
                    <th>Disponible</th>
                    <th>Cantidad a Reservar</th>
                </tr>
            </thead>
            <tbody>
    `;
    
    batches.forEach((batch, index) => {
        const isExpired = batch.is_expired;
        const daysToExpiry = batch.days_to_expiry;
        let expiryText = 'N/A';
        let rowClass = '';
        
        if (batch.expiry_date) {
            const expiryDate = new Date(batch.expiry_date);
            expiryText = expiryDate.toLocaleDateString('es-ES');
            
            if (isExpired) {
                rowClass = 'table-danger';
                expiryText += ' <span class="badge bg-danger">Vencido</span>';
            } else if (daysToExpiry <= 30) {
                rowClass = 'table-warning';
                expiryText += ` <span class="badge bg-warning">${daysToExpiry} días</span>`;
            }
        }
        
        html += `
            <tr class="${rowClass}">
                <td><strong>${batch.batch_number}</strong></td>
                <td>${batch.manufacturer}</td>
                <td>${expiryText}</td>
                <td>${batch.available_quantity} ${currentSelectedItem.unit_measure}</td>
                <td>
                    <input type="number" 
                           class="form-control form-control-sm batch-quantity" 
                           data-batch="${batch.batch_number}"
                           data-available="${batch.available_quantity}"
                           min="0" 
                           max="${batch.available_quantity}"
                           onchange="updateBatchDistribution()"
                           oninput="validateBatchQuantity(this)"
                           style="width: 100px;">
                    <div class="invalid-feedback" id="feedback-${batch.batch_number}">
                        Máximo ${batch.available_quantity} unidades disponibles
                    </div>
                </td>
            </tr>
        `;
    });
    
    html += '</tbody></table>';
    $('#batchesContainer').html(html);
    updateBatchDistribution();
}

function validateBatchQuantity(input) {
    const quantity = parseInt(input.value) || 0;
    const available = parseInt(input.dataset.available) || 0;
    const feedback = document.getElementById(`feedback-${input.dataset.batch}`);
    
    if (quantity > available) {
        input.classList.add('is-invalid');
        if (feedback) {
            feedback.style.display = 'block';
        }
    } else {
        input.classList.remove('is-invalid');
        if (feedback) {
            feedback.style.display = 'none';
        }
    }
    
    // Actualizar distribución después de validar
    updateBatchDistribution();
}

function updateBatchDistribution() {
    const batchInputs = document.querySelectorAll('.batch-quantity');
    let totalAllocated = 0;
    let validReservations = 0;
    let hasErrors = false;
    let errorMessages = [];
    
    batchInputs.forEach(input => {
        const allocated = parseInt(input.value) || 0;
        const available = parseInt(input.dataset.available) || 0;
        
        // Validar que no exceda el stock disponible
        if (allocated > available) {
            hasErrors = true;
            input.classList.add('is-invalid');
            errorMessages.push(`Lote ${input.dataset.batch}: máximo ${available} unidades`);
        } else {
            input.classList.remove('is-invalid');
        }
        
        totalAllocated += allocated;
        if (allocated > 0) {
            validReservations++;
        }
    });
    
    // Actualizar la cantidad total automáticamente
    $('#totalQuantity').val(totalAllocated);
    
    if (hasErrors) {
        $('#batchSummaryText').html(`
            <span class="text-danger">
                <i class="fas fa-exclamation-triangle"></i> 
                Error: ${errorMessages.join(', ')}
            </span>
        `);
        $('#confirmReservationBtn').prop('disabled', true);
    } else if (totalAllocated === 0) {
        $('#batchSummaryText').text('Selecciona cantidades en los lotes disponibles');
        $('#confirmReservationBtn').prop('disabled', true);
    } else if (validReservations > 0) {
        $('#batchSummaryText').text(`Total seleccionado: ${totalAllocated} unidades en ${validReservations} lote(s)`);
        $('#confirmReservationBtn').prop('disabled', false);
    } else {
        $('#batchSummaryText').text(`Total seleccionado: ${totalAllocated} unidades`);
        $('#confirmReservationBtn').prop('disabled', false);
    }
}

function confirmReservation() {
    const batchInputs = document.querySelectorAll('.batch-quantity');
    const reservations = [];
    let totalQuantity = 0;
    let hasErrors = false;
    let errorMessages = [];
    
    // Validar todas las cantidades antes de confirmar
    batchInputs.forEach(input => {
        const quantity = parseInt(input.value) || 0;
        const available = parseInt(input.dataset.available) || 0;
        
        if (quantity > 0) {
            if (quantity > available) {
                hasErrors = true;
                errorMessages.push(`Lote ${input.dataset.batch}: máximo ${available} unidades`);
            } else {
                const batch = currentBatches.find(b => b.batch_number === input.dataset.batch);
                reservations.push({
                    batch_number: input.dataset.batch,
                    quantity: quantity,
                    batch_info: batch
                });
                totalQuantity += quantity;
            }
        }
    });
    
    if (hasErrors) {
        alert(`Error en las cantidades seleccionadas:\n${errorMessages.join('\n')}`);
        return;
    }
    
    if (reservations.length === 0) {
        alert('Debe seleccionar al menos un lote');
        return;
    }
    // Agregar a la lista de reservas seleccionadas
    selectedInventoryReservations.push({
        item: currentSelectedItem,
        reservations: reservations,
        total_quantity: totalQuantity
    });
    
    // Cerrar modal y actualizar display
    const batchModal = bootstrap.Modal.getInstance(document.getElementById('batchSelectionModal'));
    batchModal.hide();
    
    updateInventoryReservationsDisplay();
}

function updateInventoryReservationsDisplay() {
    if (selectedInventoryReservations.length === 0) {
        $('#selected_inventory').html('<span class="text-muted">No hay medicamentos reservados</span>');
        return;
    }
    
    let html = '';
    selectedInventoryReservations.forEach((reservation, index) => {
        html += `
            <div class="border rounded p-3 mb-2">
                <div class="d-flex justify-content-between align-items-start">
                    <div>
                        <h6 class="mb-1">${reservation.item.name}</h6>
                        <small class="text-muted">Cantidad total: ${reservation.total_quantity} ${reservation.item.unit_measure}</small>
                        <div class="mt-1">
                            ${reservation.reservations.map(r => 
                                `<span class="badge bg-info me-1">Lote: ${r.batch_number} (${r.quantity})</span>`
                            ).join('')}
                        </div>
                    </div>
                    <button class="btn btn-sm btn-outline-danger" onclick="removeInventoryReservation(${index})">
                        <i class="fas fa-trash"></i>
                    </button>
                </div>
            </div>
        `;
    });
    
    $('#selected_inventory').html(html);
    
    // Actualizar campo oculto con datos del inventario
    const inventoryData = getInventoryDataForForm();
    $('#selected_inventory_data').val(JSON.stringify(inventoryData));
}

function removeInventoryReservation(index) {
    selectedInventoryReservations.splice(index, 1);
    updateInventoryReservationsDisplay();
}

function clearInventoryReservations() {
    if (selectedInventoryReservations.length > 0) {
        if (confirm('¿Está seguro de que desea limpiar todas las reservas de inventario?')) {
            selectedInventoryReservations = [];
            updateInventoryReservationsDisplay();
        }
    }
}

// Función para obtener datos de reservas para envío
function getInventoryReservationsData() {
    return selectedInventoryReservations.map(reservation => ({
        item_id: reservation.item.id,
        item_name: reservation.item.name,
        total_quantity: reservation.total_quantity,
        unit_measure: reservation.item.unit_measure,
        reservations: reservation.reservations.map(r => ({
            batch_number: r.batch_number,
            quantity: r.quantity,
            batch_info: r.batch_info
        }))
    }));
}

// Función para obtener datos en formato compatible con el sistema actual
function getInventoryDataForForm() {
    return selectedInventoryReservations.map(reservation => ({
        id: reservation.item.id,
        quantity: reservation.total_quantity,
        price: reservation.item.sale_price || 0
    }));
}
