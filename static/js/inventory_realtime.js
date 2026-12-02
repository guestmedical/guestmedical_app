/**
 * Actualizaciones en tiempo real para módulo de inventario
 * Maneja actualización automática de lotes, stock y movimientos
 */

(function() {
    'use strict';
    
    // Configuración
    const CONFIG = {
        POLLING_INTERVAL: 30000, // 30 segundos (menos frecuente para evitar flasheo)
        UPDATE_DELAY: 2000, // Delay después de detectar cambio (aumentado)
        BATCH_UPDATE_DELAY: 300 // Delay entre actualizaciones de items
    };
    
    // Estado global
    const state = {
        itemBatchesMap: new Map(),
        refreshInterval: null,
        isUserInteracting: false,
        lastInteractionTime: Date.now(),
        pollingPaused: false,
        updateQueue: []
    };
    
    /**
     * Fetch sin caché para asegurar datos frescos
     */
    function fetchNoCache(url, options = {}) {
        const fetchFn = (window.realtimeUpdates && window.realtimeUpdates.fetchNoCache) || fetch;
        const defaultOptions = {
            cache: 'no-store',
            headers: {
                'Cache-Control': 'no-cache',
                'Pragma': 'no-cache',
                ...(options.headers || {})
            }
        };
        
        return fetchFn(url, { ...defaultOptions, ...options });
    }
    
    /**
     * Recargar lotes de un item específico
     */
    function refreshItemBatches(itemId, counter, preserveQuantities = false) {
        const batchesContainer = document.getElementById(`batches-${counter}`);
        if (!batchesContainer) {
            console.warn(`⚠️ No se encontró contenedor batches-${counter} para item ${itemId}`);
            return;
        }
        
        console.log(`🔄 Refrescando lotes para item ${itemId}, counter ${counter}, preservar: ${preserveQuantities}`);
        
        // Guardar cantidades si se solicita preservar
        let savedQuantities = {};
        if (preserveQuantities) {
            const existingInputs = batchesContainer.querySelectorAll('.batch-quantity');
            existingInputs.forEach(input => {
                const batchNumber = input.dataset.batch;
                const manufacturer = input.dataset.manufacturer || '';
                const quantity = parseInt(input.value) || 0;
                if (quantity > 0) {
                    const key = batchNumber + '|' + manufacturer;
                    savedQuantities[key] = quantity;
                }
            });
        }
        
        // Solo mostrar loading si no hay datos previos
        if (!preserveQuantities || Object.keys(savedQuantities).length === 0) {
            batchesContainer.innerHTML = '<div class="text-center text-muted py-3"><i class="fas fa-spinner fa-spin"></i> Cargando lotes...</div>';
        }
        
        // Hacer fetch sin caché con timestamp para forzar actualización
        const url = `/inventory/movements/api/items/${itemId}/batches?_t=${Date.now()}`;
        console.log(`📡 Fetching lotes para item ${itemId}: ${url}`);
        
        fetchNoCache(url)
            .then(response => {
                if (!response.ok) {
                    throw new Error(`HTTP error! status: ${response.status}`);
                }
                return response.json();
            })
            .then(data => {
                if (!data || !data.batches) {
                    throw new Error('Respuesta inválida del servidor');
                }
                
                console.log(`✅ Lotes recibidos para item ${itemId}:`, data.batches.length, 'lotes');
                console.log('📦 Lotes:', data.batches.map(b => ({ 
                    batch: b.batch_number || 'SIN_LOTE', 
                    disponible: b.available_quantity 
                })));
                
                // Actualizar stock mostrado
                if (data.item && data.item.current_stock !== undefined) {
                    updateItemStockDisplay(counter, data.item);
                }
                
                // Renderizar lotes
                renderBatchesTable(batchesContainer, data.batches, data.item, counter, savedQuantities);
                
                console.log(`✅ Lotes actualizados para item ${itemId}`);
            })
            .catch(error => {
                console.error('❌ Error al cargar lotes:', error);
                batchesContainer.innerHTML = `<div class="text-center text-danger py-3">
                    <i class="fas fa-exclamation-triangle"></i> Error al cargar lotes: ${error.message}
                    <br><button class="btn btn-sm btn-primary mt-2" onclick="window.inventoryRealtime.refreshItemBatches(${itemId}, ${counter}, true)">Reintentar</button>
                </div>`;
            });
    }
    
    /**
     * Actualizar display del stock del item
     */
    function updateItemStockDisplay(counter, item) {
        const stockInput = document.querySelector(`#item-${counter} .item-total-quantity`);
        const stockDisplay = document.querySelector(`#item-${counter} .col-md-6:last-child input[readonly]`);
        const stockText = document.querySelector(`#item-${counter} .form-text`);
        
        if (stockInput) {
            stockInput.setAttribute('max', item.current_stock);
        }
        
        if (stockDisplay) {
            stockDisplay.value = `${item.current_stock} ${item.unit_measure}`;
        }
        
        if (stockText) {
            stockText.textContent = `Calculado automáticamente según los lotes seleccionados. Stock disponible: ${item.current_stock} ${item.unit_measure}`;
        }
    }
    
    /**
     * Renderizar tabla de lotes (sin flasheo - solo actualiza si hay cambios)
     */
    function renderBatchesTable(container, batches, item, counter, savedQuantities = {}) {
        if (batches.length === 0) {
            // Solo actualizar si el contenido es diferente
            const currentContent = container.innerHTML.trim();
            const newContent = '<div class="text-center text-muted py-3">No hay lotes disponibles para este item</div>';
            if (currentContent !== newContent) {
                container.innerHTML = newContent;
            }
            return;
        }
        
        // Verificar si hay cambios antes de actualizar (para evitar flasheo)
        const existingTable = container.querySelector('table');
        let needsUpdate = true;
        
        if (existingTable) {
            // Verificar si los lotes cambiaron (con o sin preservar cantidades)
            const existingBatches = existingTable.querySelectorAll('tbody tr');
            const existingBatchNumbers = Array.from(existingBatches).map(tr => {
                const input = tr.querySelector('.batch-quantity');
                return input ? input.dataset.batch : null;
            }).filter(Boolean);
            
            const newBatchNumbers = batches.map(b => b.batch_number || 'SIN_LOTE');
            
            // Comparar si los lotes disponibles cambiaron
            const batchesChanged = existingBatchNumbers.length !== newBatchNumbers.length ||
                !existingBatchNumbers.every(bn => newBatchNumbers.includes(bn)) ||
                batches.some(b => {
                    const batchNum = b.batch_number || 'SIN_LOTE';
                    const existingRow = Array.from(existingBatches).find(tr => {
                        const input = tr.querySelector('.batch-quantity');
                        return input && input.dataset.batch === batchNum;
                    });
                    if (existingRow) {
                        const availableCell = existingRow.cells[3];
                        if (availableCell) {
                            const currentAvailable = parseFloat(availableCell.textContent.trim().split(' ')[0]);
                            return currentAvailable !== b.available_quantity;
                        }
                    }
                    return true; // Nuevo lote, necesita actualización
                });
            
            if (!batchesChanged) {
                needsUpdate = false;
                console.log('ℹ️ No hay cambios en los lotes, evitando actualización para prevenir flasheo');
            }
        }
        
        if (!needsUpdate) {
            return; // No actualizar si no hay cambios
        }
        
        let batchesHtml = '<div class="table-responsive"><table class="table table-sm table-bordered">';
        batchesHtml += '<thead class="table-light"><tr><th>Lote</th><th>Fabricante</th><th>Vencimiento</th><th>Disponible</th><th>Cantidad a Egresar</th></tr></thead><tbody>';
        
        batches.forEach(batch => {
            const isExpired = batch.is_expired;
            const daysToExpiry = batch.days_to_expiry;
            let expiryText = 'N/A';
            let rowClass = '';
            const batchNumber = batch.batch_number || 'SIN_LOTE';
            const displayBatchNumber = batch.batch_number ? batch.batch_number : '<span class="text-muted fst-italic">Sin lote</span>';
            const manufacturer = batch.manufacturer || '';
            let expiryText = 'N/A';
            let rowClass = '';
            
            if (batch.expiry_date) {
                const expiryDate = new Date(batch.expiry_date);
                expiryText = expiryDate.toLocaleDateString('es-ES');
                
                if (isExpired) {
                    rowClass = 'table-danger';
                    expiryText += ' <span class="badge bg-danger">Vencido</span>';
                } else if (daysToExpiry && daysToExpiry <= 30) {
                    rowClass = 'table-warning';
                    expiryText += ` <span class="badge bg-warning">${daysToExpiry} días</span>`;
                }
            }
            
            // Restaurar cantidad guardada si existe (clave lote+fabricante para mismo lote distinto fabricante)
            let initialValue = 0;
            const batchKey = batchNumber + '|' + (batch.manufacturer || '');
            if (savedQuantities[batchKey] !== undefined) {
                const savedQty = savedQuantities[batchKey];
                if (savedQty <= batch.available_quantity) {
                    initialValue = savedQty;
                } else {
                    initialValue = batch.available_quantity;
                    console.warn(`Cantidad guardada (${savedQty}) excede el disponible (${batch.available_quantity}) para lote ${batchNumber}`);
                }
            } else if (savedQuantities[batchNumber] !== undefined) {
                const savedQty = savedQuantities[batchNumber];
                if (savedQty <= batch.available_quantity) {
                    initialValue = savedQty;
                }
            }
            
            batchesHtml += `
                <tr class="${rowClass}">
                    <td><strong>${displayBatchNumber}</strong></td>
                    <td>${batch.manufacturer || 'N/A'}</td>
                    <td>${expiryText}</td>
                    <td>${batch.available_quantity} ${item.unit_measure}</td>
                    <td>
                        <input type="number" 
                               class="form-control form-control-sm batch-quantity" 
                               data-batch="${batchNumber}"
                               data-manufacturer="${manufacturer}"
                               data-available="${batch.available_quantity}"
                               value="${initialValue}"
                               min="0" 
                               max="${batch.available_quantity}"
                               onchange="validateAndUpdateBatchQuantity(this, ${counter})"
                               oninput="validateBatchQuantityInput(this)"
                               style="width: 100px;">
                    </td>
                </tr>
            `;
        });
        
        batchesHtml += '</tbody></table></div>';
        container.innerHTML = batchesHtml;
        
        // Actualizar resumen si se preservaron cantidades
        if (Object.keys(savedQuantities).length > 0) {
            if (typeof updateTotalQuantityFromBatches === 'function') {
                updateTotalQuantityFromBatches(counter);
            }
        }
    }
    
    /**
     * Recargar todos los lotes de items agregados
     */
    function refreshAllItemBatches(force = false) {
        if (!force && (state.isUserInteracting || state.pollingPaused)) {
            return;
        }
        
        const itemCards = document.querySelectorAll('#itemsContainer .card');
        if (itemCards.length === 0) {
            console.log('ℹ️ No hay items para actualizar');
            return;
        }
        
        console.log(`🔄 Actualizando lotes de ${itemCards.length} item(s)${force ? ' (forzado)' : ''}`);
        
        itemCards.forEach((card, index) => {
            const itemId = card.querySelector('input[name*="[item_id]"]').value;
            const cardId = card.id;
            const counter = parseInt(cardId.replace('item-', ''));
            
            if (!isNaN(counter) && itemId) {
                setTimeout(() => {
                    if (force || (!state.isUserInteracting && !state.pollingPaused)) {
                        console.log(`🔄 Actualizando item ${itemId}, counter ${counter}`);
                        refreshItemBatches(parseInt(itemId), counter, true);
                    } else {
                        console.log(`⏸️ Saltando actualización de item ${itemId} (usuario interactuando)`);
                    }
                }, index * CONFIG.BATCH_UPDATE_DELAY);
            }
        });
    }
    
    /**
     * Manejar cambio de inventario
     */
    function handleInventoryChange(itemId) {
        console.log('🔄 ========== CAMBIO DETECTADO ==========');
        console.log('🔄 Item ID:', itemId);
        console.log('🔄 Timestamp:', new Date().toISOString());
        
        const wasPaused = state.pollingPaused;
        state.pollingPaused = true;
        
        // Función para actualizar el item específico
        function updateSpecificItem() {
            if (!itemId) {
                console.log('⚠️ No hay itemId, actualizando todos');
                refreshAllItemBatches(true);
                return;
            }
            
            const itemCards = document.querySelectorAll('#itemsContainer .card');
            console.log(`🔍 Buscando item ${itemId} en ${itemCards.length} card(s)`);
            
            let found = false;
            
            itemCards.forEach((card, index) => {
                const cardItemId = card.querySelector('input[name*="[item_id]"]');
                if (!cardItemId) {
                    console.log(`⚠️ Card ${index} no tiene input de item_id`);
                    return;
                }
                
                const cardItemIdValue = cardItemId.value;
                console.log(`🔍 Card ${index}: item_id = ${cardItemIdValue}, buscando ${itemId}`);
                
                if (parseInt(cardItemIdValue) === parseInt(itemId)) {
                    const cardId = card.id;
                    const counter = parseInt(cardId.replace('item-', ''));
                    if (!isNaN(counter)) {
                        found = true;
                        console.log(`✅ Item encontrado! Actualizando inmediatamente item ${itemId}, counter ${counter}`);
                        // Actualizar inmediatamente sin delay
                        refreshItemBatches(parseInt(itemId), counter, true);
                    } else {
                        console.log(`⚠️ No se pudo extraer counter del cardId: ${cardId}`);
                    }
                }
            });
            
            if (!found) {
                console.log(`⚠️ Item ${itemId} NO encontrado en el formulario, actualizando todos los items`);
                // Si no se encuentra el item específico, actualizar todos
                refreshAllItemBatches(true);
            }
        }
        
        // Actualizar inmediatamente
        console.log('🔄 Ejecutando actualización inmediata...');
        updateSpecificItem();
        
        // Luego actualizar todos los items después de un delay para asegurar que el servidor procesó
        setTimeout(() => {
            console.log('🔄 Actualizando todos los items después del cambio (segunda pasada - 1.5s)');
            refreshAllItemBatches(true);
        }, 1500);
        
        // Una tercera actualización después de más tiempo para estar seguros
        setTimeout(() => {
            console.log('🔄 Actualizando todos los items después del cambio (tercera pasada - 3s)');
            refreshAllItemBatches(true);
        }, 3000);
        
        // Una cuarta actualización después de aún más tiempo
        setTimeout(() => {
            console.log('🔄 Actualizando todos los items después del cambio (cuarta pasada - 5s)');
            refreshAllItemBatches(true);
            
            // Reanudar polling después de más tiempo
            setTimeout(() => {
                state.pollingPaused = wasPaused;
                console.log('✅ Polling reanudado');
            }, 2000);
        }, 5000);
    }
    
    /**
     * Iniciar polling periódico
     */
    function startPeriodicRefresh() {
        if (state.refreshInterval) {
            clearInterval(state.refreshInterval);
        }
        
        state.refreshInterval = setInterval(() => {
            if (state.pollingPaused || state.isUserInteracting) {
                return;
            }
            
            const timeSinceLastInteraction = Date.now() - state.lastInteractionTime;
            if (timeSinceLastInteraction < 5000) {
                return;
            }
            
            if (document.hidden) {
                return;
            }
            
            const itemCards = document.querySelectorAll('#itemsContainer .card');
            if (itemCards.length > 0) {
                // Solo hacer logging en modo debug (no en producción para evitar ruido)
                if (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') {
                    console.log('🔄 Actualización periódica de lotes...');
                }
                refreshAllItemBatches();
            }
        }, CONFIG.POLLING_INTERVAL);
    }
    
    /**
     * Inicializar sistema de actualizaciones
     */
    function init() {
        console.log('🚀 Inicializando sistema de actualizaciones en tiempo real...');
        
        // Escuchar eventos de storage (otras pestañas)
        window.addEventListener('storage', function(e) {
            if (e.key === 'inventory_movement_created' && e.newValue) {
                try {
                    const data = JSON.parse(e.newValue);
                    console.log('📢 Evento de storage detectado:', data);
                    if (data.item_id) {
                        handleInventoryChange(data.item_id);
                    }
                } catch (error) {
                    console.error('❌ Error al procesar evento de storage:', error);
                }
            }
        });
        
        // Escuchar eventos personalizados (misma pestaña)
        window.addEventListener('inventoryMovementCreated', function(e) {
            if (e.detail && e.detail.item_id) {
                console.log('📢 Evento personalizado detectado:', e.detail);
                handleInventoryChange(e.detail.item_id);
            }
        });
        
        // Detectar interacción del usuario
        document.addEventListener('input', function() {
            state.isUserInteracting = true;
            state.lastInteractionTime = Date.now();
            setTimeout(() => {
                state.isUserInteracting = false;
            }, 2000);
        });
        
        document.addEventListener('change', function() {
            state.isUserInteracting = true;
            state.lastInteractionTime = Date.now();
            setTimeout(() => {
                state.isUserInteracting = false;
            }, 2000);
        });
        
        // Pausar polling cuando el usuario está escribiendo
        document.addEventListener('focusin', function(e) {
            if (e.target.classList.contains('batch-quantity') || e.target.classList.contains('item-total-quantity')) {
                state.pollingPaused = true;
            }
        });
        
        document.addEventListener('focusout', function(e) {
            if (e.target.classList.contains('batch-quantity') || e.target.classList.contains('item-total-quantity')) {
                setTimeout(() => {
                    state.pollingPaused = false;
                }, 1000);
            }
        });
        
        // Actualizar cuando la pestaña vuelve a estar visible
        document.addEventListener('visibilitychange', function() {
            if (!document.hidden) {
                const timeSinceLastInteraction = Date.now() - state.lastInteractionTime;
                if (timeSinceLastInteraction > 5000) {
                    console.log('Pestaña visible, recargando lotes...');
                    setTimeout(() => {
                        refreshAllItemBatches(true);
                    }, 500);
                }
            }
        });
        
        // Iniciar polling
        startPeriodicRefresh();
        
        // Actualizar al cargar si hay items (con múltiples intentos para asegurar)
        function checkAndUpdateOnLoad() {
            const itemCards = document.querySelectorAll('#itemsContainer .card');
            if (itemCards.length > 0) {
                console.log('📦 Página cargada con items, actualizando lotes...');
                refreshAllItemBatches(true);
                return true;
            }
            return false;
        }
        
        // Intentar inmediatamente
        if (!checkAndUpdateOnLoad()) {
            // Si no hay items, intentar después de 1 segundo
            setTimeout(() => {
                checkAndUpdateOnLoad();
            }, 1000);
        }
        
        // También intentar después de 2 segundos por si acaso
        setTimeout(() => {
            checkAndUpdateOnLoad();
        }, 2000);
        
        // Limpiar al salir
        window.addEventListener('beforeunload', function() {
            if (state.refreshInterval) {
                clearInterval(state.refreshInterval);
            }
        });
    }
    
    // Exportar funciones globales
    window.inventoryRealtime = {
        refreshItemBatches,
        refreshAllItemBatches,
        handleInventoryChange,
        startPeriodicRefresh,
        init,
        renderBatchesTable, // Exportar para uso en template
        state: state // Exponer estado para acceso externo si es necesario
    };
    
    // Auto-inicializar cuando el DOM esté listo
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function() {
            console.log('🚀 Inicializando módulo inventory_realtime...');
            init();
        });
    } else {
        console.log('🚀 DOM ya listo, inicializando módulo inventory_realtime...');
        init();
    }
    
    // También inicializar después de un pequeño delay para asegurar que todo esté cargado
    setTimeout(function() {
        if (!window.inventoryRealtime || !window.inventoryRealtime.state || !window.inventoryRealtime.state.refreshInterval) {
            console.log('🔄 Reinicializando módulo inventory_realtime...');
            init();
        }
    }, 2000);
})();






