/**
 * Utilidades para actualizaciones en tiempo real
 * Funciones reutilizables para actualizar listas sin recargar la página
 */

// Configuración global para fetch requests (evitar caché)
const fetchConfig = {
    cache: 'no-store',
    headers: {
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache'
    }
};

/**
 * Hacer fetch con configuración de no-cache
 * Agrega automáticamente timestamp a la URL para evitar caché
 */
function fetchNoCache(url, options = {}) {
    // Agregar timestamp a la URL para evitar caché (excepto si ya tiene parámetros de timestamp)
    let finalUrl = url;
    if (!url.includes('_t=') && !url.includes('timestamp=')) {
        const separator = url.includes('?') ? '&' : '?';
        finalUrl = `${url}${separator}_t=${Date.now()}`;
    }
    
    const defaultOptions = {
        ...fetchConfig,
        ...options,
        headers: {
            'Cache-Control': 'no-cache, no-store, must-revalidate',
            'Pragma': 'no-cache',
            'Expires': '0',
            ...(options.headers || {})
        }
    };
    return fetch(finalUrl, defaultOptions);
}

// Exportar a window para uso global
window.fetchNoCache = fetchNoCache;
window.realtimeUpdates = window.realtimeUpdates || {};
window.realtimeUpdates.fetchNoCache = fetchNoCache;

/**
 * Actualizar lista de items existentes después de agregar uno nuevo
 * @param {Object} newItem - El nuevo item agregado
 * @param {string} containerSelector - Selector del contenedor donde se muestran los items
 * @param {Function} renderFunction - Función que renderiza un item
 * @param {Array} existingItems - Array de items existentes (se actualiza)
 */
function addItemToExistingList(newItem, containerSelector, renderFunction, existingItems) {
    if (!newItem || !containerSelector) return;
    
    // Agregar a la lista local
    if (existingItems && Array.isArray(existingItems)) {
        const existingIndex = existingItems.findIndex(item => 
            item.id === newItem.id || 
            (item.inventory_item_id && newItem.inventory_item_id && item.inventory_item_id === newItem.inventory_item_id)
        );
        
        if (existingIndex >= 0) {
            // Actualizar item existente
            existingItems[existingIndex] = { ...existingItems[existingIndex], ...newItem };
        } else {
            // Agregar nuevo item
            existingItems.push(newItem);
        }
    }
    
    // Actualizar visualización
    if (renderFunction && typeof renderFunction === 'function') {
        renderFunction();
    } else {
        // Renderizado genérico
        updateGenericList(containerSelector, existingItems || [newItem]);
    }
}

/**
 * Actualizar lista genérica de items
 */
function updateGenericList(containerSelector, items) {
    const container = document.querySelector(containerSelector);
    if (!container) return;
    
    // Si hay una función de renderizado específica, usarla
    if (window.renderListItems && typeof window.renderListItems === 'function') {
        container.innerHTML = window.renderListItems(items);
    } else {
        // Renderizado básico
        container.innerHTML = items.map(item => {
            return `<div class="border rounded p-2 mb-2">
                <strong>${item.name || 'Item'}</strong>
                <span class="badge bg-primary ms-2">${item.quantity || 1}</span>
            </div>`;
        }).join('');
    }
}

/**
 * Remover item de lista existente
 */
function removeItemFromExistingList(itemId, containerSelector, existingItems, renderFunction) {
    if (!itemId || !containerSelector) return;
    
    // Remover de la lista local
    if (existingItems && Array.isArray(existingItems)) {
        const index = existingItems.findIndex(item => 
            item.id === itemId || 
            (item.inventory_item_id && item.inventory_item_id === itemId)
        );
        
        if (index >= 0) {
            existingItems.splice(index, 1);
        }
    }
    
    // Actualizar visualización
    if (renderFunction && typeof renderFunction === 'function') {
        renderFunction();
    } else {
        // Remover del DOM
        const itemElement = document.querySelector(`${containerSelector} [data-item-id="${itemId}"]`);
        if (itemElement) {
            itemElement.remove();
        }
    }
}

/**
 * Actualizar stock en tiempo real después de cambios
 */
function updateStockDisplay(itemId, newStock, stockSelector = null) {
    if (!itemId) return;
    
    // Buscar todos los elementos que muestran stock de este item
    const selectors = stockSelector ? [stockSelector] : [
        `[data-product-id="${itemId}"] .badge`,
        `[data-item-id="${itemId}"] .stock-badge`,
        `#stock_${itemId}`,
        `.stock_${itemId}`
    ];
    
    selectors.forEach(selector => {
        const elements = document.querySelectorAll(selector);
        elements.forEach(el => {
            if (el.textContent && !isNaN(parseInt(el.textContent))) {
                el.textContent = newStock;
                // Actualizar clase según stock
                if (newStock > 0) {
                    el.className = el.className.replace(/bg-\w+/, 'bg-success');
                } else {
                    el.className = el.className.replace(/bg-\w+/, 'bg-danger');
                }
            }
        });
    });
}

/**
 * Forzar recarga de datos desde el servidor (sin recargar toda la página)
 */
async function refreshDataFromServer(url, updateFunction) {
    try {
        const response = await fetchNoCache(url);
        const data = await response.json();
        
        if (data.success && updateFunction && typeof updateFunction === 'function') {
            updateFunction(data);
        }
        
        return data;
    } catch (error) {
        console.error('Error al refrescar datos:', error);
        return null;
    }
}

// Exportar funciones para uso global
window.realtimeUpdates = {
    fetchNoCache,
    addItemToExistingList,
    removeItemFromExistingList,
    updateStockDisplay,
    refreshDataFromServer,
    updateGenericList
};
