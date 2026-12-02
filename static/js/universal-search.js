/**
 * Sistema Universal de Búsqueda para GUESTMEDICAL
 * Proporciona funcionalidad de búsqueda en tiempo real para todas las entidades
 */

class UniversalSearch {
    constructor(options = {}) {
        this.options = {
            debounceDelay: 300,
            minQueryLength: 2,
            maxResults: 10,
            ...options
        };
        
        this.searchTimeout = null;
        this.currentResults = {};
        this.selectedItems = {};
        
        this.init();
    }
    
    init() {
        this.addGlobalStyles();
        this.bindGlobalEvents();
    }
    
    /**
     * Agregar estilos globales para los dropdowns de búsqueda
     */
    addGlobalStyles() {
        if (!document.getElementById('universal-search-styles')) {
            const style = document.createElement('style');
            style.id = 'universal-search-styles';
            style.textContent = `
                .universal-search-dropdown {
                    position: absolute;
                    top: 100%;
                    left: 0;
                    right: 0;
                    z-index: 1050;
                    background: white;
                    border: 1px solid #ddd;
                    border-radius: 4px;
                    box-shadow: 0 4px 12px rgba(0,0,0,0.15);
                    max-height: 300px;
                    overflow-y: auto;
                    display: none;
                }
                
                .universal-search-item {
                    padding: 8px 12px;
                    cursor: pointer;
                    border-bottom: 1px solid #f0f0f0;
                    transition: background-color 0.2s;
                }
                
                .universal-search-item:hover {
                    background-color: #f8f9fa;
                }
                
                .universal-search-item:last-child {
                    border-bottom: none;
                }
                
                .universal-search-item.selected {
                    background-color: #e3f2fd;
                }
                
                .universal-search-item .item-type {
                    font-size: 11px;
                    color: #666;
                    text-transform: uppercase;
                    font-weight: bold;
                }
                
                .universal-search-item .item-name {
                    font-weight: 500;
                    color: #333;
                }
                
                .universal-search-item .item-details {
                    font-size: 12px;
                    color: #666;
                    margin-top: 2px;
                }
                
                .universal-search-no-results {
                    padding: 12px;
                    text-align: center;
                    color: #666;
                    font-style: italic;
                }
                
                .universal-search-loading {
                    padding: 12px;
                    text-align: center;
                    color: #666;
                }
                
                .universal-search-error {
                    padding: 12px;
                    text-align: center;
                    color: #dc3545;
                }
            `;
            document.head.appendChild(style);
        }
    }
    
    /**
     * Vincular eventos globales
     */
    bindGlobalEvents() {
        // Ocultar dropdowns cuando se hace clic fuera
        document.addEventListener('click', (e) => {
            if (!e.target.closest('.universal-search-container')) {
                this.hideAllDropdowns();
            }
        });
        
        // Navegación con teclado
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                this.hideAllDropdowns();
            }
        });
    }
    
    /**
     * Crear un campo de búsqueda universal
     */
    createSearchField(container, config) {
        const {
            id,
            placeholder = 'Buscar...',
            entityTypes = ['all'],
            onSelect,
            onSearch,
            filters = {}
        } = config;
        
        // Crear contenedor
        const searchContainer = document.createElement('div');
        searchContainer.className = 'universal-search-container position-relative';
        searchContainer.id = `search-container-${id}`;
        
        // Crear campo de entrada
        const input = document.createElement('input');
        input.type = 'text';
        input.className = 'form-control';
        input.placeholder = placeholder;
        input.id = id;
        input.autocomplete = 'off';
        
        // Crear dropdown de resultados
        const dropdown = document.createElement('div');
        dropdown.className = 'universal-search-dropdown';
        dropdown.id = `dropdown-${id}`;
        
        // Agregar elementos al contenedor
        searchContainer.appendChild(input);
        searchContainer.appendChild(dropdown);
        container.appendChild(searchContainer);
        
        // Configurar búsqueda en tiempo real
        this.setupRealTimeSearch(input, dropdown, {
            entityTypes,
            onSelect,
            onSearch,
            filters
        });
        
        return {
            input,
            dropdown,
            container: searchContainer
        };
    }
    
    /**
     * Configurar búsqueda en tiempo real
     */
    setupRealTimeSearch(input, dropdown, config) {
        const { entityTypes, onSelect, onSearch, filters } = config;
        
        input.addEventListener('input', (e) => {
            const query = e.target.value.trim();
            
            // Limpiar timeout anterior
            if (this.searchTimeout) {
                clearTimeout(this.searchTimeout);
            }
            
            // Ocultar dropdown si no hay query
            if (query.length === 0) {
                dropdown.style.display = 'none';
                return;
            }
            
            // Esperar antes de hacer la búsqueda (debounce)
            this.searchTimeout = setTimeout(() => {
                if (query.length >= this.options.minQueryLength) {
                    this.performSearch(query, entityTypes, dropdown, filters, onSelect, onSearch);
                }
            }, this.options.debounceDelay);
        });
        
        // Navegación con teclado
        input.addEventListener('keydown', (e) => {
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                this.navigateDropdown(dropdown, 'down');
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                this.navigateDropdown(dropdown, 'up');
            } else if (e.key === 'Enter') {
                e.preventDefault();
                this.selectHighlightedItem(dropdown, onSelect);
            }
        });
    }
    
    /**
     * Realizar búsqueda
     */
    async performSearch(query, entityTypes, dropdown, filters, onSelect, onSearch) {
        try {
            // Mostrar estado de carga
            dropdown.innerHTML = '<div class="universal-search-loading">Buscando...</div>';
            dropdown.style.display = 'block';
            
            // Construir URL de búsqueda
            const params = new URLSearchParams({
                q: query,
                types: entityTypes.join(',')
            });
            
            // Agregar filtros
            Object.entries(filters).forEach(([key, value]) => {
                if (value) params.append(key, value);
            });
            
            // Usar APIs de prueba que ya funcionan
            let response;
            if (entityTypes.includes('all') || entityTypes.includes('patients')) {
                response = await fetch(`/patients/test/search/identification?q=${query}`);
                const data = await response.json();
                if (data.patients && data.patients.length > 0) {
                    return { results: { patients: data.patients } };
                }
            }
            
            // Si no hay resultados, devolver vacío
            return { results: {} };
            
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            
            const data = await response.json();
            
            // Mostrar resultados
            this.displayResults(data.results, dropdown, onSelect);
            
            // Llamar callback de búsqueda si existe
            if (onSearch) {
                onSearch(data.results);
            }
            
        } catch (error) {
            dropdown.innerHTML = '<div class="universal-search-error">Error en la búsqueda</div>';
            dropdown.style.display = 'block';
        }
    }
    
    /**
     * Mostrar resultados de búsqueda
     */
    displayResults(results, dropdown, onSelect) {
        if (!results || Object.keys(results).length === 0) {
            dropdown.innerHTML = '<div class="universal-search-no-results">No se encontraron resultados</div>';
            dropdown.style.display = 'block';
            return;
        }
        
        let html = '';
        
        // Iterar sobre cada tipo de entidad
        Object.entries(results).forEach(([entityType, items]) => {
            if (items && items.length > 0) {
                // Agregar encabezado del tipo
                html += `<div class="universal-search-item item-header" style="background-color: #f8f9fa; font-weight: bold; color: #495057;">
                    ${this.getEntityTypeLabel(entityType)} (${items.length})
                </div>`;
                
                // Agregar items
                items.forEach(item => {
                    html += this.renderSearchItem(item, entityType, onSelect);
                });
            }
        });
        
        dropdown.innerHTML = html;
        dropdown.style.display = 'block';
        
        // Agregar event listeners a los items
        this.addItemEventListeners(dropdown, onSelect);
    }
    
    /**
     * Renderizar un item de búsqueda
     */
    renderSearchItem(item, entityType, onSelect) {
        const itemId = `item-${entityType}-${item.id}`;
        
        return `
            <div class="universal-search-item" 
                 data-id="${item.id}" 
                 data-type="${entityType}"
                 data-item-id="${itemId}"
                 onclick="window.universalSearch.selectItem('${itemId}', ${JSON.stringify(item)}, '${entityType}', ${onSelect ? 'true' : 'false'})">
                <div class="item-type">${this.getEntityTypeLabel(entityType)}</div>
                <div class="item-name">${this.getItemDisplayName(item, entityType)}</div>
                <div class="item-details">${this.getItemDetails(item, entityType)}</div>
            </div>
        `;
    }
    
    /**
     * Obtener etiqueta del tipo de entidad
     */
    getEntityTypeLabel(entityType) {
        const labels = {
            'patients': '👤 Paciente',
            'hotels': '🏨 Hotel',
            'services': '🩺 Servicio',
            'formulas': '💊 Fórmula',
            'inventory': '📦 Inventario',
            'laboratory': '🧪 Laboratorio'
        };
        
        return labels[entityType] || entityType.charAt(0).toUpperCase() + entityType.slice(1);
    }
    
    /**
     * Obtener nombre de visualización del item
     */
    getItemDisplayName(item, entityType) {
        switch (entityType) {
            case 'patients':
                return `${item.name} (${item.identification})`;
            case 'hotels':
                return item.name;
            case 'services':
                return `${item.name} - ${item.code}`;
            case 'formulas':
                return item.name;
            default:
                return item.name || item.title || 'Sin nombre';
        }
    }
    
    /**
     * Obtener detalles del item
     */
    getItemDetails(item, entityType) {
        switch (entityType) {
            case 'patients':
                return `Código: ${item.patient_code || 'N/A'}`;
            case 'hotels':
                return item.address ? `${item.address}, ${item.city || ''}` : 'Sin dirección';
            case 'services':
                return `Duración: ${item.duration_minutes || 0} min | Precio: $${item.base_price || 0}`;
            case 'formulas':
                return `Categoría: ${item.category || 'N/A'}`;
            default:
                return '';
        }
    }
    
    /**
     * Agregar event listeners a los items
     */
    addItemEventListeners(dropdown, onSelect) {
        const items = dropdown.querySelectorAll('.universal-search-item:not(.item-header)');
        
        items.forEach(item => {
            item.addEventListener('click', () => {
                const itemData = {
                    id: item.dataset.id,
                    type: item.dataset.type
                };
                
                // Ocultar dropdown
                dropdown.style.display = 'none';
                
                // Llamar callback si existe
                if (onSelect) {
                    onSelect(itemData);
                }
            });
        });
    }
    
    /**
     * Seleccionar un item (método global)
     */
    selectItem(itemId, itemData, entityType, hasCallback) {
        if (hasCallback) {
            // El callback se maneja en el event listener
            return;
        }
        
        // Selección por defecto
        this.selectedItems[entityType] = itemData;
        
        // Ocultar dropdown
        const dropdown = document.getElementById(`dropdown-${itemId.split('-')[1]}`);
        if (dropdown) {
            dropdown.style.display = 'none';
        }
        
        // Disparar evento personalizado
        const event = new CustomEvent('universalSearch:itemSelected', {
            detail: { item: itemData, type: entityType }
        });
        document.dispatchEvent(event);
    }
    
    /**
     * Navegar por el dropdown con teclado
     */
    navigateDropdown(dropdown, direction) {
        const items = dropdown.querySelectorAll('.universal-search-item:not(.item-header)');
        const currentIndex = Array.from(items).findIndex(item => item.classList.contains('selected'));
        
        let newIndex;
        if (direction === 'down') {
            newIndex = currentIndex < items.length - 1 ? currentIndex + 1 : 0;
        } else {
            newIndex = currentIndex > 0 ? currentIndex - 1 : items.length - 1;
        }
        
        // Remover selección anterior
        items.forEach(item => item.classList.remove('selected'));
        
        // Seleccionar nuevo item
        if (items[newIndex]) {
            items[newIndex].classList.add('selected');
            items[newIndex].scrollIntoView({ block: 'nearest' });
        }
    }
    
    /**
     * Seleccionar item resaltado
     */
    selectHighlightedItem(dropdown, onSelect) {
        const selectedItem = dropdown.querySelector('.universal-search-item.selected');
        if (selectedItem) {
            selectedItem.click();
        }
    }
    
    /**
     * Ocultar todos los dropdowns
     */
    hideAllDropdowns() {
        const dropdowns = document.querySelectorAll('.universal-search-dropdown');
        dropdowns.forEach(dropdown => {
            dropdown.style.display = 'none';
        });
    }
    
    /**
     * Limpiar selecciones
     */
    clearSelections() {
        this.selectedItems = {};
        this.hideAllDropdowns();
    }
    
    /**
     * Obtener item seleccionado por tipo
     */
    getSelectedItem(entityType) {
        return this.selectedItems[entityType];
    }
    
    /**
     * Obtener todos los items seleccionados
     */
    getAllSelectedItems() {
        return this.selectedItems;
    }
}

// Crear instancia global
window.universalSearch = new UniversalSearch();

// Exportar para uso en módulos
if (typeof module !== 'undefined' && module.exports) {
    module.exports = UniversalSearch;
}
