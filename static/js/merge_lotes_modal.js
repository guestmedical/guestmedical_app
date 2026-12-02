/**
 * Modal para unificar registros duplicados del mismo lote en bodega (location_stocks).
 * Requiere en el DOM: #mergeLotesModal (Bootstrap 5).
 */
(function (global) {
    'use strict';

    const API_GROUPS = (itemId) => `/inventory/movements/api/items/${itemId}/lote-duplicate-groups`;
    const API_MERGE = '/inventory/movements/api/lots/merge-bodega';

    function escapeHtml(text) {
        if (text === null || text === undefined) return '';
        const s = String(text);
        return s
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function getModalEl() {
        return document.getElementById('mergeLotesModal');
    }

    function showAlert(message, type) {
        const el = document.getElementById('mergeLotesModalAlert');
        if (!el) return;
        el.className = 'alert alert-' + (type || 'info');
        el.textContent = message;
        el.style.display = message ? 'block' : 'none';
    }

    function buildManufacturerOptions(rows) {
        const set = new Set();
        rows.forEach((r) => {
            const m = (r.manufacturer || '').trim();
            set.add(m || '');
        });
        return Array.from(set).sort();
    }

    function buildExpiryOptions(rows) {
        const set = new Set();
        rows.forEach((r) => {
            set.add(r.expiry_date || '');
        });
        return Array.from(set).sort();
    }

    function renderGroups(item, groups, bodyEl) {
        if (!groups.length) {
            bodyEl.innerHTML =
                '<p class="text-muted mb-0">No hay lotes duplicados en bodega para este producto ' +
                '(mismo número de lote en varias filas con distinto fabricante o caducidad).</p>';
            return;
        }

        let html =
            '<p class="small text-muted">Producto: <strong>' +
            escapeHtml(item.name) +
            '</strong> (' +
            escapeHtml(item.item_code || '') +
            ')</p>';
        html +=
            '<p class="small">Seleccione el <strong>registro base</strong> (se conserva su ID interno), el <strong>fabricante</strong> y la <strong>fecha de caducidad</strong> correctos. ' +
            'Al unificar, las cantidades se <strong>suman</strong> en un solo registro y se eliminan los demás. ' +
            'Si el mismo lote estaba duplicado en maletas, también se fusiona allí.</p>';

        groups.forEach((g, gi) => {
            const mfrOpts = buildManufacturerOptions(g.rows);
            const expOpts = buildExpiryOptions(g.rows);
            const defaultKeep = g.rows.reduce((best, r) => (r.current_stock > best.current_stock ? r : best), g.rows[0]);

            html += '<div class="card mb-3 border-warning merge-lote-group" data-batch="' + escapeHtml(g.batch_number) + '">';
            html += '<div class="card-header bg-warning bg-opacity-25 py-2">';
            html +=
                '<strong>Lote ' +
                escapeHtml(g.batch_number) +
                '</strong> — ' +
                g.rows.length +
                ' registros — <span class="text-success">Total unidades: ' +
                g.total_stock +
                '</span>';
            html += '</div><div class="card-body">';
            html += '<div class="table-responsive mb-3"><table class="table table-sm table-bordered mb-0">';
            html += '<thead><tr><th>ID fila</th><th>Fabricante</th><th>Caducidad</th><th>Stock</th></tr></thead><tbody>';
            g.rows.forEach((r) => {
                html += '<tr><td>' + r.location_stock_id + '</td><td>' + escapeHtml(r.manufacturer || '—') + '</td><td>' + escapeHtml(r.expiry_date || '—') + '</td><td>' + r.current_stock + '</td></tr>';
            });
            html += '</tbody></table></div>';

            html += '<div class="row g-2 align-items-end">';
            html += '<div class="col-md-4"><label class="form-label small">Registro a conservar</label>';
            html += '<select class="form-select form-select-sm merge-keep-id" data-group="' + gi + '">';
            g.rows.forEach((r) => {
                const sel = r.location_stock_id === defaultKeep.location_stock_id ? ' selected' : '';
                html +=
                    '<option value="' +
                    r.location_stock_id +
                    '"' +
                    sel +
                    '>ID ' +
                    r.location_stock_id +
                    ' (stock ' +
                    r.current_stock +
                    ')</option>';
            });
            html += '</select></div>';

            html += '<div class="col-md-4"><label class="form-label small">Fabricante definitivo</label>';
            html += '<select class="form-select form-select-sm merge-mfr" data-group="' + gi + '">';
            mfrOpts.forEach((m) => {
                html += '<option value="' + escapeHtml(m) + '">' + escapeHtml(m || '(sin fabricante)') + '</option>';
            });
            html += '</select></div>';

            html += '<div class="col-md-4"><label class="form-label small">Caducidad definitiva</label>';
            html += '<select class="form-select form-select-sm merge-exp" data-group="' + gi + '">';
            expOpts.forEach((e) => {
                html += '<option value="' + escapeHtml(e) + '">' + escapeHtml(e || '(sin fecha)') + '</option>';
            });
            html += '</select></div>';

            html += '</div>';
            html +=
                '<p class="small text-muted mt-2 mb-0 merge-preview" data-group="' +
                gi +
                '">Tras unificar, el lote <strong>' +
                escapeHtml(g.batch_number) +
                '</strong> quedará con <strong>' +
                g.total_stock +
                '</strong> unidades.</p>';
            html +=
                '<button type="button" class="btn btn-warning btn-sm mt-2 merge-lote-btn" data-group="' +
                gi +
                '"><i class="fas fa-compress-arrows-alt me-1"></i>Unificar este lote</button>';
            html += '</div></div>';
        });

        bodyEl.innerHTML = html;
        bodyEl.dataset.itemId = String(item.id);

        bodyEl.querySelectorAll('.merge-lote-btn').forEach((btn) => {
            btn.addEventListener('click', function () {
                const gi = parseInt(btn.getAttribute('data-group'), 10);
                const group = groups[gi];
                if (!group) return;
                const keepSel = bodyEl.querySelector('.merge-keep-id[data-group="' + gi + '"]');
                const mfrSel = bodyEl.querySelector('.merge-mfr[data-group="' + gi + '"]');
                const expSel = bodyEl.querySelector('.merge-exp[data-group="' + gi + '"]');
                const keepId = parseInt(keepSel.value, 10);
                const manufacturer = mfrSel.value || null;
                const expiry = expSel.value || null;
                const itemId = parseInt(bodyEl.dataset.itemId, 10);

                const sumText = group.total_stock;
                const ok = confirm(
                    'Confirme la unificación del lote ' +
                        group.batch_number +
                        ':\n\n' +
                        '— Unidades finales en bodega: ' +
                        sumText +
                        '\n' +
                        '— Fabricante: ' +
                        (manufacturer || '(sin fabricante)') +
                        '\n' +
                        '— Caducidad: ' +
                        (expiry || '(sin fecha)') +
                        '\n\n' +
                        'Se eliminarán las demás filas duplicadas en bodega y se fusionarán duplicados en maletas si los hay.'
                );
                if (!ok) return;

                btn.disabled = true;
                fetch(API_MERGE, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        inventory_item_id: itemId,
                        batch_number: group.batch_number,
                        keep_location_stock_id: keepId,
                        manufacturer: manufacturer,
                        expiry_date: expiry || null
                    })
                })
                    .then((r) => r.json().then((j) => ({ ok: r.ok, status: r.status, body: j })))
                    .then(({ ok, body }) => {
                        btn.disabled = false;
                        if (body.success) {
                            showAlert(body.message, 'success');
                            if (typeof global.onMergeLotesSuccess === 'function') {
                                global.onMergeLotesSuccess(body, itemId);
                            }
                            open(parseInt(bodyEl.dataset.itemId, 10));
                        } else {
                            showAlert(body.message || 'Error al unificar', 'danger');
                        }
                    })
                    .catch(() => {
                        btn.disabled = false;
                        showAlert('Error de red al unificar.', 'danger');
                    });
            });
        });
    }

    function open(itemId) {
        const modalEl = getModalEl();
        const bodyEl = document.getElementById('mergeLotesModalBody');
        if (!modalEl || !bodyEl) {
            console.warn('merge_lotes_modal: falta #mergeLotesModal o #mergeLotesModalBody');
            return;
        }
        showAlert('', 'info');
        bodyEl.innerHTML = '<div class="text-center py-4 text-muted"><i class="fas fa-spinner fa-spin"></i> Cargando…</div>';
        const m = bootstrap.Modal.getOrCreateInstance(modalEl);
        m.show();

        if (!itemId) {
            bodyEl.innerHTML =
                '<p class="text-muted">Use la búsqueda de producto abajo o abra esta ventana desde el mensaje de error.</p>' +
                '<div class="input-group"><input type="text" class="form-control" id="mergeLotesItemSearch" placeholder="Nombre o código…">' +
                '<button class="btn btn-primary" type="button" id="mergeLotesItemSearchBtn">Buscar</button></div>' +
                '<div id="mergeLotesSearchResults" class="list-group mt-2"></div>';
            const searchBtn = document.getElementById('mergeLotesItemSearchBtn');
            const runSearch = () => {
                const q = (document.getElementById('mergeLotesItemSearch').value || '').trim();
                const box = document.getElementById('mergeLotesSearchResults');
                if (!q) return;
                box.innerHTML = '<span class="text-muted">Buscando…</span>';
                fetch('/inventory/movements/api/items/search?q=' + encodeURIComponent(q), { cache: 'no-store' })
                    .then((r) => r.json())
                    .then((items) => {
                        box.innerHTML = '';
                        if (!items.length) {
                            box.innerHTML = '<span class="text-muted">Sin resultados</span>';
                            return;
                        }
                        items.slice(0, 20).forEach((it) => {
                            const a = document.createElement('button');
                            a.type = 'button';
                            a.className = 'list-group-item list-group-item-action';
                            a.textContent = (it.name || '') + ' (' + (it.item_code || it.id) + ')';
                            a.addEventListener('click', () => open(it.id));
                            box.appendChild(a);
                        });
                    });
            };
            if (searchBtn) searchBtn.addEventListener('click', runSearch);
            return;
        }

        fetch(API_GROUPS(itemId), { cache: 'no-store' })
            .then((r) => {
                if (!r.ok) throw new Error('HTTP ' + r.status);
                return r.json();
            })
            .then((data) => {
                renderGroups(data.item, data.groups || [], bodyEl);
            })
            .catch((e) => {
                bodyEl.innerHTML = '<p class="text-danger">No se pudieron cargar los datos: ' + escapeHtml(e.message) + '</p>';
            });
    }

    function promptAfterError(result) {
        if (!result || !result.suggest_lote_merge || !result.inventory_item_id) return false;
        const msg =
            (result.message || result.error || 'Error') +
            '\n\n¿Desea abrir el asistente para unificar lotes duplicados del mismo número en bodega?';
        if (confirm(msg)) {
            open(result.inventory_item_id);
            return true;
        }
        return false;
    }

    global.MergeLotesModal = {
        open: open,
        promptAfterError: promptAfterError
    };
})(typeof window !== 'undefined' ? window : this);
