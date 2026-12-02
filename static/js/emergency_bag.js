// ---------------- emergency_bag.js ----------------

// Variables globales
let selectedProducts = [];

// Helpers
const $  = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const hasValue = (v) => v !== null && v !== undefined && String(v).trim() !== "";

// Previene submit del form al pulsar Enter en los campos del buscador
function preventEnterSubmitIn(el, callback) {
  if (!el) return;
  el.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      if (typeof callback === 'function') callback();
    }
  });
}

// ===== Funciones de búsqueda y render =====

function testSearch() {
  searchProducts(); // reusa la misma lógica
}

function searchProducts() {
  const searchTermEl = $('#searchProduct');
  const categoryEl   = $('#categoryFilter');
  const searchBtn    = $('#searchBtn');
  const searchBox    = $('#productSearch');

  if (!searchTermEl || !categoryEl || !searchBox) {
    return;
  }

  const searchTerm = searchTermEl.value.trim();
  const category   = categoryEl.value;

  if (!hasValue(searchTerm) && !hasValue(category)) {
    alert('Ingresa un término de búsqueda o selecciona una categoría');
    return;
  }

  // Loading
  const originalText = searchBtn ? searchBtn.innerHTML : '';
  if (searchBtn) {
    searchBtn.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Buscando...';
    searchBtn.disabled = true;
  }

  // Endpoint correcto (inyectado desde el template con url_for)
  const endpoint = searchBox.dataset.searchEndpoint || '/inventory/emergency-bags/search-items';

  // Construir URL con params
  const params = new URLSearchParams();
  if (hasValue(searchTerm)) params.set('search', searchTerm);
  if (hasValue(category))   params.set('category', category);
  params.set('limit', '20');

  const url = `${endpoint}?${params.toString()}`;
  fetch(url, {
    method: 'GET',
    headers: { 'Accept': 'application/json' },
    credentials: 'include'
  })
    .then(r => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then(data => {
      const products = Array.isArray(data) ? data : (data.items || []);
      displaySearchResults(products);
    })
    .catch(err => {
      alert('Error al buscar productos');
    })
    .finally(() => {
      if (searchBtn) {
        searchBtn.innerHTML = originalText;
        searchBtn.disabled = false;
      }
    });
}

function displaySearchResults(products) {
  const resultsDiv   = $('#searchResults');
  const productsList = $('#productsList');

  if (!resultsDiv || !productsList) return;

  if (!Array.isArray(products) || products.length === 0) {
    productsList.innerHTML = '<div class="text-muted text-center py-3">No se encontraron productos</div>';
    resultsDiv.style.display = 'block';
    return;
  }

  let html = '';
  products.forEach(product => {
    // Backend devuelve: id, item_code, name, description, current_stock, unit, category_name
    const pid   = product.id;
    const code  = product.item_code || 'S/C';
    const name  = product.name || 'Sin nombre';
    const desc  = product.description || 'Sin descripción';
    const unit  = product.unit || '';
    const stock = hasValue(product.current_stock) ? product.current_stock : 'N/D';
    const cat   = product.category_name || 'N/D';

    // JSON seguro para inline
    const productJson = JSON.stringify(product).replace(/"/g, '&quot;');

    html += `
      <div class="list-group-item d-flex justify-content-between align-items-center">
        <div>
          <strong>${code}</strong> - ${name}
          <br><small class="text-muted">${desc}</small>
          <br><small class="text-muted">Stock: ${stock} ${unit} | Categoría: ${cat}</small>
        </div>
        <button type="button" class="btn btn-success btn-sm" onclick="addProductToBag(${productJson})">
          <i class="fas fa-plus me-2"></i>Agregar
        </button>
      </div>
    `;
  });

  productsList.innerHTML = html;
  resultsDiv.style.display = 'block';
}

// ===== Manejo de productos seleccionados =====

function addProductToBag(product) {
  // Tu backend necesita id y quantity
  if (!hasValue(product.id)) {
    alert('No se pudo agregar: el producto no tiene ID.');
    return;
  }

  const existingIndex = selectedProducts.findIndex(p => Number(p.id) === Number(product.id));

  if (existingIndex !== -1) {
    const newQuantity = prompt(`El producto ${product.name} ya está en la maleta. Ingresa la nueva cantidad total:`, selectedProducts[existingIndex].quantity);
    if (newQuantity && !isNaN(newQuantity) && newQuantity > 0) {
      selectedProducts[existingIndex].quantity = parseInt(newQuantity, 10);
    }
  } else {
    const quantity = prompt(`Ingresa la cantidad de ${product.name} para la maleta:`, '1');
    if (quantity && !isNaN(quantity) && quantity > 0) {
      selectedProducts.push({
        id: product.id,
        item_code: product.item_code || null, // opcional para mostrar
        name: product.name || null,           // opcional para mostrar
        unit: product.unit || null,           // opcional para mostrar
        quantity: parseInt(quantity, 10)
      });
    }
  }

  updateBagProductsList();
  syncHiddenSelected();
}

function updateBagProductsList() {
  const bagProductsList = $('#bagProductsList');
  if (!bagProductsList) return;

  if (selectedProducts.length === 0) {
    bagProductsList.innerHTML = '<div class="text-muted text-center py-3">No hay productos seleccionados</div>';
    return;
  }

  let html = '';
  selectedProducts.forEach((product, index) => {
    const code = product.item_code || 'S/C';
    const name = product.name || 'Sin nombre';
    const unit = product.unit || '';
    const qty  = product.quantity || 1;

    html += `
      <div class="list-group-item d-flex justify-content-between align-items-center">
        <div>
          <strong>${code}</strong> - ${name}
          <br><small class="text-muted">Cantidad: ${qty} ${unit}</small>
        </div>
        <div class="d-flex gap-2">
          <button type="button" class="btn btn-warning btn-sm" onclick="editProductQuantity(${index})" title="Editar cantidad">
            <i class="fas fa-edit"></i>
          </button>
          <button type="button" class="btn btn-danger btn-sm" onclick="removeProductFromBag(${index})" title="Eliminar">
            <i class="fas fa-trash"></i>
          </button>
        </div>
      </div>
    `;
  });

  bagProductsList.innerHTML = html;
}

function editProductQuantity(index) {
  const product = selectedProducts[index];
  const newQuantity = prompt(`Editar cantidad de ${product.name}:`, product.quantity);

  if (newQuantity && !isNaN(newQuantity) && newQuantity > 0) {
    selectedProducts[index].quantity = parseInt(newQuantity, 10);
    updateBagProductsList();
    syncHiddenSelected();
  }
}

function removeProductFromBag(index) {
  if (confirm(`¿Estás seguro de que quieres remover ${selectedProducts[index].name} de la maleta?`)) {
    selectedProducts.splice(index, 1);
    updateBagProductsList();
    syncHiddenSelected();
  }
}

function clearSearch() {
  $('#searchProduct') && ($('#searchProduct').value = '');
  $('#categoryFilter') && ($('#categoryFilter').value = '');
  $('#productsList') && ($('#productsList').innerHTML = '');
  $('#searchResults') && ($('#searchResults').style.display = 'none');
}

function syncHiddenSelected() {
  const hidden = $('#selectedProductsData');
  if (hidden) hidden.value = JSON.stringify(selectedProducts);
}

// ===== Listeners =====

document.addEventListener('DOMContentLoaded', function() {
  const bagForm       = $('#bagForm');
  const searchBtn     = $('#searchBtn');
  const clearBtn      = $('#clearBtn');
  const testBtn       = $('#testBtn');
  const searchProduct = $('#searchProduct');
  const categorySel   = $('#categoryFilter');

  // Prevenir submit al presionar Enter en controles del buscador
  preventEnterSubmitIn(searchProduct, searchProducts);
  preventEnterSubmitIn(categorySel,  searchProducts);

  // Por si algún handler general del form intenta enviar con Enter
  if (bagForm) {
    bagForm.addEventListener('keydown', function(e) {
      const target = e.target;
      const isSearchControl = target && (target.id === 'searchProduct' || target.id === 'categoryFilter');
      if (e.key === 'Enter' && isSearchControl) {
        e.preventDefault();
        e.stopPropagation();
        searchProducts();
      }
    });
  }

  // Validación/submit del form principal
  const forms = $$('.needs-validation');
  forms.forEach((form) => {
    form.addEventListener('submit', function(event) {
      if (selectedProducts.length === 0) {
        event.preventDefault();
        alert('Debes seleccionar al menos un producto para la maleta.');
        return;
      }
      // Sincroniza hidden antes de enviar
      syncHiddenSelected();

      if (form.checkValidity() === false) {
        event.preventDefault();
        event.stopPropagation();
      }
      form.classList.add('was-validated');
    }, false);
  });

  // Eventos de UI buscador
  if (searchBtn) {
    searchBtn.addEventListener('click', function(e) {
      e.preventDefault();
      e.stopPropagation();
      searchProducts();
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener('click', function(e) {
      e.preventDefault();
      e.stopPropagation();
      clearSearch();
    });
  }
  if (testBtn) {
    testBtn.addEventListener('click', function(e) {
      e.preventDefault();
      e.stopPropagation();
      testSearch();
    });
  }

  // Buscar mientras escribe (mejora UX)
  if (searchProduct) {
    let t;
    searchProduct.addEventListener('input', function() {
      clearTimeout(t);
      t = setTimeout(searchProducts, 300);
    });
  }
});
