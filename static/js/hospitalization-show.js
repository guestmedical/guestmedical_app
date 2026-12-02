// Archivo JavaScript para gestión de hospitalización
// Variables globales
let selectedMedication = null;
let selectedService = null;
let selectedEquipment = null;
let selectedLaboratory = null;
let hasActiveJourney = false;

console.log('=== CARGANDO JAVASCRIPT EXTERNO ===');
console.log('Variables disponibles:', {
    hospitalizationId: typeof hospitalizationId !== 'undefined' ? hospitalizationId : 'NO DEFINIDA',
    currentUserId: typeof currentUserId !== 'undefined' ? currentUserId : 'NO DEFINIDA',
    isAdmin: typeof isAdmin !== 'undefined' ? isAdmin : 'NO DEFINIDA'
});

// Función para verificar el estado de la jornada
async function checkJourneyStatus() {
    console.log('=== EJECUTANDO checkJourneyStatus ===');
    try {
        const response = await fetch(`/hospitalization/api/check-journey-status?hospitalization_id=${hospitalizationId}`);
        const data = await response.json();
        
        if (data.success) {
            hasActiveJourney = data.has_active_journey;
            updateJourneyUI(data.has_active_journey, data.journey, data.can_start_journey, data.availability_message);
            updateServiceButtons(data.has_active_journey);
        } else {
            console.log('Error al verificar estado de jornada:', data.message);
        }
    } catch (error) {
        console.log('Error en checkJourneyStatus:', error);
    }
}

// Función para actualizar la UI de jornada
function updateJourneyUI(hasJourney, journeyData, canStartJourney = true, availabilityMessage = '') {
    console.log('=== EJECUTANDO updateJourneyUI ===');
    const toggleBtn = document.getElementById('journeyToggleBtn');
    
    if (toggleBtn) {
        if (hasJourney) {
            toggleBtn.innerHTML = '<i class="fas fa-stop me-1"></i> Finalizar Turno';
            toggleBtn.className = 'btn btn-warning btn-sm';
        } else {
            toggleBtn.innerHTML = '<i class="fas fa-play me-1"></i> Iniciar Turno';
            toggleBtn.className = 'btn btn-success btn-sm';
        }
        
        toggleBtn.style.display = 'inline-block';
        toggleBtn.disabled = !canStartJourney;
        
        if (!canStartJourney && availabilityMessage) {
            toggleBtn.title = availabilityMessage;
        }
    }
}

// Función para actualizar botones de servicio
function updateServiceButtons(hasJourney) {
    console.log('=== EJECUTANDO updateServiceButtons ===');
    const serviceButtons = document.querySelectorAll('[onclick*="loadServices"], [onclick*="loadMedications"], [onclick*="loadEquipment"], [onclick*="loadLaboratory"], [onclick*="loadTransports"]');
    
    serviceButtons.forEach(btn => {
        btn.disabled = !hasJourney;
        if (!hasJourney) {
            btn.title = 'Debe iniciar un turno para agregar elementos';
        }
    });
}

// Función para alternar jornada
async function toggleJourney() {
    console.log('=== EJECUTANDO toggleJourney ===');
    const toggleBtn = document.getElementById('journeyToggleBtn');
    
    if (toggleBtn && toggleBtn.disabled) {
        return;
    }
    
    if (hasActiveJourney) {
        await finishJourney();
    } else {
        await startJourney();
    }
}

// Función para iniciar jornada
async function startJourney() {
    console.log('=== EJECUTANDO startJourney ===');
    try {
        const response = await fetch('/hospitalization/api/start-shift', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                hospitalization_id: hospitalizationId
            })
        });
        
        const data = await response.json();
        
        if (data.success) {
            hasActiveJourney = true;
            updateJourneyUI(true);
            updateServiceButtons(true);
            alert('Turno iniciado exitosamente');
        } else {
            alert('Error al iniciar turno: ' + data.message);
        }
    } catch (error) {
        console.log('Error al iniciar turno:', error);
        alert('Error al iniciar turno');
    }
}

// Función para finalizar jornada
async function finishJourney() {
    console.log('=== EJECUTANDO finishJourney ===');
    try {
        const response = await fetch('/hospitalization/api/end-shift', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                hospitalization_id: hospitalizationId,
                notes: ''
            })
        });
        
        const data = await response.json();
        
        if (data.success) {
            hasActiveJourney = false;
            updateJourneyUI(false);
            updateServiceButtons(false);
            alert('Turno finalizado exitosamente');
        } else {
            alert('Error al finalizar turno: ' + data.message);
        }
    } catch (error) {
        console.log('Error al finalizar turno:', error);
        alert('Error al finalizar turno');
    }
}

// Función para cargar turnos
function loadShifts() {
    console.log('=== EJECUTANDO loadShifts ===');
    const container = document.getElementById('shiftsContainer');
    if (!container) {
        console.log('No se encontró el contenedor de turnos');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando turnos...</div>';
    
    fetch(`/hospitalization/api/shifts?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayShifts(data.shifts);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los turnos</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar turnos:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar turnos</div>';
        });
}

// Función para mostrar turnos
function displayShifts(shifts) {
    const container = document.getElementById('shiftsContainer');
    if (!container) return;
    
    if (shifts.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay turnos registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    shifts.forEach(shift => {
        const statusClass = shift.shift_status === 'active' ? 'success' : 'secondary';
        const statusText = shift.shift_status === 'active' ? 'Activo' : 'Finalizado';
        
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${shift.role || 'N/A'}</h6>
                        <small class="text-muted">${shift.employee_name || 'N/A'}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-${statusClass}">${statusText}</span>
                        <small class="text-muted d-block">${shift.shift_start || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Función para cargar servicios
function loadServices() {
    console.log('=== EJECUTANDO loadServices ===');
    const container = document.getElementById('servicesContainer');
    if (!container) {
        console.log('No se encontró el contenedor de servicios');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando servicios...</div>';
    
    fetch(`/hospitalization/api/services?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayServices(data.services);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los servicios</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar servicios:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar servicios</div>';
        });
}

// Función para mostrar servicios
function displayServices(services) {
    const container = document.getElementById('servicesContainer');
    if (!container) return;
    
    if (services.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay servicios registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    services.forEach(service => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${service.service_name || 'N/A'}</h6>
                        <small class="text-muted">${service.description || ''}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-primary">$${service.price || '0'}</span>
                        <small class="text-muted d-block">${service.created_at || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Función para cargar medicamentos
function loadMedications() {
    console.log('=== EJECUTANDO loadMedications ===');
    const container = document.getElementById('medicationsContainer');
    if (!container) {
        console.log('No se encontró el contenedor de medicamentos');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando medicamentos...</div>';
    
    fetch(`/hospitalization/api/medications?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayMedications(data.medications);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los medicamentos</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar medicamentos:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar medicamentos</div>';
        });
}

// Función para mostrar medicamentos
function displayMedications(medications) {
    const container = document.getElementById('medicationsContainer');
    if (!container) return;
    
    if (medications.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay medicamentos registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    medications.forEach(medication => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${medication.medication_name || 'N/A'}</h6>
                        <small class="text-muted">${medication.description || ''}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-primary">$${medication.price || '0'}</span>
                        <small class="text-muted d-block">${medication.created_at || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Función para cargar equipos
function loadEquipment() {
    console.log('=== EJECUTANDO loadEquipment ===');
    const container = document.getElementById('equipmentContainer');
    if (!container) {
        console.log('No se encontró el contenedor de equipos');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando equipos...</div>';
    
    fetch(`/hospitalization/api/equipment?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayEquipment(data.equipment);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los equipos</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar equipos:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar equipos</div>';
        });
}

// Función para mostrar equipos
function displayEquipment(equipment) {
    const container = document.getElementById('equipmentContainer');
    if (!container) return;
    
    if (equipment.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay equipos registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    equipment.forEach(item => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${item.equipment_name || 'N/A'}</h6>
                        <small class="text-muted">${item.description || ''}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-primary">$${item.price || '0'}</span>
                        <small class="text-muted d-block">${item.created_at || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Función para cargar laboratorio
function loadLaboratory() {
    console.log('=== EJECUTANDO loadLaboratory ===');
    const container = document.getElementById('laboratoryContainer');
    if (!container) {
        console.log('No se encontró el contenedor de laboratorio');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando laboratorio...</div>';
    
    fetch(`/hospitalization/api/laboratory?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayLaboratory(data.laboratory);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los exámenes</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar laboratorio:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar laboratorio</div>';
        });
}

// Función para mostrar laboratorio
function displayLaboratory(laboratory) {
    const container = document.getElementById('laboratoryContainer');
    if (!container) return;
    
    if (laboratory.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay exámenes registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    laboratory.forEach(exam => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${exam.exam_name || 'N/A'}</h6>
                        <small class="text-muted">${exam.description || ''}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-primary">$${exam.price || '0'}</span>
                        <small class="text-muted d-block">${exam.created_at || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Función para cargar transportes
function loadTransports() {
    console.log('=== EJECUTANDO loadTransports ===');
    const container = document.getElementById('transportsContainer');
    if (!container) {
        console.log('No se encontró el contenedor de transportes');
        return;
    }
    
    container.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando transportes...</div>';
    
    fetch(`/hospitalization/api/transports?hospitalization_id=${hospitalizationId}`)
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                displayTransports(data.transports);
            } else {
                container.innerHTML = '<div class="text-center text-muted py-3">No se pudieron cargar los transportes</div>';
            }
        })
        .catch(error => {
            console.log('Error al cargar transportes:', error);
            container.innerHTML = '<div class="text-center text-danger py-3">Error al cargar transportes</div>';
        });
}

// Función para mostrar transportes
function displayTransports(transports) {
    const container = document.getElementById('transportsContainer');
    if (!container) return;
    
    if (transports.length === 0) {
        container.innerHTML = '<div class="text-center text-muted py-3">No hay transportes registrados</div>';
        return;
    }
    
    let html = '<div class="list-group">';
    transports.forEach(transport => {
        html += `
            <div class="list-group-item">
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <h6 class="mb-1">${transport.transport_type || 'N/A'}</h6>
                        <small class="text-muted">${transport.description || ''}</small>
                    </div>
                    <div class="text-end">
                        <span class="badge bg-primary">$${transport.price || '0'}</span>
                        <small class="text-muted d-block">${transport.created_at || 'N/A'}</small>
                    </div>
                </div>
            </div>
        `;
    });
    html += '</div>';
    
    container.innerHTML = html;
}

// Inicialización cuando se carga el DOM
document.addEventListener('DOMContentLoaded', function() {
    console.log('=== INICIALIZANDO PÁGINA DE HOSPITALIZACIÓN ===');
    
    // Verificar variables
    if (typeof hospitalizationId === 'undefined') {
        console.error('hospitalizationId no está definida');
        return;
    }
    
    if (typeof currentUserId === 'undefined') {
        console.error('currentUserId no está definida');
        return;
    }
    
    console.log('Variables verificadas correctamente');
    
    // Inicializar funciones
    checkJourneyStatus();
    loadShifts();
    
    // Cargar datos con delays escalonados
    setTimeout(() => {
        loadServices();
        loadMedications();
    }, 200);
    
    setTimeout(() => {
        loadEquipment();
        loadLaboratory();
    }, 400);
    
    setTimeout(() => {
        loadTransports();
    }, 600);
    
    console.log('=== INICIALIZACIÓN COMPLETADA ===');
});

console.log('=== JAVASCRIPT EXTERNO CARGADO ===');