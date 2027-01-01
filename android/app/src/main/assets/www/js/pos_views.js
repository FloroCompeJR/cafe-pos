/* CafePOS floor plan, order taking, modifiers, voids, split/merge/transfer, checkout */
(function () {
  const Cafe = window.Cafe;
  const { esc, money, moneyPlain, parseMoney, centsToInput, elapsedShort, elapsedText, fmtClock, roleLabel,
    modal, toast, confirmDialog, uid, METHOD_LABELS, METHOD_ICONS, debounce } = Cafe;
  const api = Cafe.api;
  const ui = Cafe.ui = Cafe.ui || {};

  const snap = () => api.state.snapshot || { tables: [], orders: [], products: [], categories: [], modifier_groups: [], tickets: [], settings: {}, staff: [] };
  const getOrder = (id) => snap().orders.find((o) => o.id === id) || null;
  const getTable = (id) => snap().tables.find((t) => t.id === id) || null;
  const groupsById = () => { const m = {}; snap().modifier_groups.forEach((g) => { m[g.id] = g; }); return m; };
  const orderGroups = (product) => { const gm = groupsById(); return (product.modifier_group_ids || []).map((id) => gm[id]).filter(Boolean); };

  function patchOrder(order) {
    const s = api.state.snapshot;
    if (!s || !order) return;
    if (['open', 'bill_requested'].includes(order.status)) {
      const idx = s.orders.findIndex((o) => o.id === order.id);
      if (idx >= 0) s.orders[idx] = order; else s.orders.push(order);
    } else {
      s.orders = s.orders.filter((o) => o.id !== order.id);
    }
  }

  function errorText(e) {
    if (!e) return 'Something went wrong';
    if (e.code === 'conflict') return 'This bill was changed on another device — the latest version is now shown. Please check and try again.';
    return e.message || 'Something went wrong';
  }
  function handleError(e, silentToast) {
    if (e && e.offline) { toast(e.message || 'No connection to the main POS', 'error', 3500); return; }
    if (!silentToast) toast(errorText(e), e && e.code === 'conflict' ? 'warn' : 'error', 4200);
  }

  // ======================================================================
  // FLOOR PLAN
  // ======================================================================
  function floorView() {
    const s = snap();
    const tables = s.tables.slice(); // snapshot already ordered by sort_order: zones keep their configured order
    const zones = [];
    tables.forEach((t) => { if (!zones.includes(t.zone)) zones.push(t.zone); });
    const available = tables.filter((t) => t.state === 'available').length;
    const occupied = tables.filter((t) => t.state === 'occupied').length;
    const billReq = tables.filter((t) => t.state === 'bill_requested').length;
    const takeaway = s.orders.filter((o) => o.type === 'takeaway');
    const zoneFilter = ui.floorZone || 'all';
    const shownZones = zoneFilter === 'all' ? zones : zones.filter((z) => z === zoneFilter);
    const canTakeOrder = api.can('order');

    const cards = (list) => list.map((t) => {
      if (t.state === 'available') {
        return `<button class="table-card state-available" onclick="Cafe.pos.tapTable(${t.id})">
          <div class="tc-top"><span class="tc-name">${esc(t.name)}</span><span class="tc-seats">👥 ${t.seats}</span></div>
          <div class="tc-free">Available</div>
        </button>`;
      }
      const bill = t.state === 'bill_requested';
      return `<button class="table-card state-${t.state}" onclick="Cafe.pos.tapTable(${t.id})">
        <div class="tc-top"><span class="tc-name">${esc(t.name)}</span><span class="tc-seats">👥 ${t.guests}</span></div>
        <div class="tc-amount">${money(t.total_centavos)}</div>
        <div class="tc-meta">${t.item_count} item${t.item_count === 1 ? '' : 's'} · ${elapsedShort(t.opened_at)}</div>
        <div class="tc-meta">${t.pending_count ? `⏳ ${t.pending_count} to send` : '✓ sent'} · ${esc(t.server_name || '')}</div>
        <div class="tc-badge">${bill ? '🧾 Bill requested' : '● Occupied'}</div>
      </button>`;
    }).join('');

    const zoneSections = shownZones.map((z) => {
      const list = tables.filter((t) => t.zone === z);
      const free = list.filter((t) => t.state === 'available').length;
      return `<section class="zone">
        <div class="zone-head"><h3>${esc(z)}</h3><span class="zone-meta">${free} of ${list.length} free</span></div>
        <div class="table-grid">${cards(list)}</div>
      </section>`;
    }).join('') || '<div class="empty-state">No tables yet. Add tables in Admin → Tables, or ask a manager.</div>';

    return `
      <div class="floor-view">
        <div class="floor-stats">
          <div class="stat-pill"><span class="dot dot-free"></span><b>${available}</b> Available</div>
          <div class="stat-pill"><span class="dot dot-occ"></span><b>${occupied}</b> Occupied</div>
          <div class="stat-pill"><span class="dot dot-bill"></span><b>${billReq}</b> Bill requested</div>
          <div class="stat-pill"><span class="dot dot-take"></span><b>${takeaway.length}</b> Takeaway open</div>
          <div class="floor-actions">
            ${canTakeOrder ? `<button class="btn btn-primary" onclick="Cafe.pos.newTakeaway()">🥤 New takeaway order</button>` : ''}
            <button class="btn btn-ghost" onclick="Cafe.pos.refreshFloor()">⟳ Refresh</button>
          </div>
        </div>
        ${zones.length > 1 ? `<div class="cat-chips floor-filter">
          <button class="chip ${zoneFilter === 'all' ? 'active' : ''}" onclick="Cafe.pos.setZone('all')">All zones</button>
          ${zones.map((z) => `<button class="chip ${zoneFilter === z ? 'active' : ''}" onclick="Cafe.pos.setZone('${esc(z).replace(/'/g, '')}')">${esc(z)}</button>`).join('')}
        </div>` : ''}
        ${takeaway.length ? `<section class="zone takeaway-zone">
          <div class="zone-head"><h3>🥤 Takeaway / Counter</h3><span class="zone-meta">${takeaway.length} open</span></div>
          <div class="takeaway-list">
            ${takeaway.map((o) => `<button class="takeaway-card" onclick="Cafe.pos.openOrder(${o.id})">
              <div><b>${esc(o.order_no)}</b><span class="tk-meta"> · ${o.active_item_count} item${o.active_item_count === 1 ? '' : 's'} · ${elapsedShort(o.opened_at)}</span></div>
              <div class="tk-right"><b>${money(o.total_centavos)}</b><span class="status-pill st-${o.status}">${o.status === 'bill_requested' ? 'Bill requested' : 'Open'}</span></div>
            </button>`).join('')}
          </div>
        </section>` : ''}
        ${zoneSections}
      </div>`;
  }

  function tapTable(tableId) {
    const t = getTable(tableId);
    if (!t) return;
    if (t.state === 'available') openTableModal(t);
    else if (t.order_id) openOrder(t.order_id);
  }

  function openTableModal(table) {
    if (!api.can('order')) { toast('Your role cannot open tables', 'warn'); return; }
    if (!api.state.online) { toast('You are offline — opening a table needs a connection to the main POS', 'error', 3500); return; }
    const opts = Array.from({ length: Math.max(table.seats + 2, 6) }, (_, i) => i + 1).map((n) => `<option value="${n}" ${n === Math.min(table.seats, 4) ? 'selected' : ''}>${n} guest${n === 1 ? '' : 's'}</option>`).join('');
    modal.open(`
      <div class="modal-head"><h3>Open ${esc(table.name)}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <div class="table-open-info"><span class="tc-seats">👥 ${table.seats} seats</span><span class="zone-meta">${esc(table.zone)}</span></div>
        <label class="field-label" for="open-guests">How many guests?</label>
        <select id="open-guests" class="input input-lg">${opts}</select>
        <div class="inline-error" id="open-table-err"></div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" onclick="Cafe.pos.confirmOpenTable(${table.id})">Open table</button>
      </div>`);
  }

  async function confirmOpenTable(tableId) {
    const guests = parseInt(document.getElementById('open-guests').value, 10) || 1;
    try {
      const order = await api.mutate('POST', '/api/orders', { table_id: tableId, guests }, { queueable: false, label: 'Open table' });
      modal.close();
      patchOrder(order);
      openOrder(order.id);
      api.vibrate(20);
    } catch (e) {
      handleError(e);
      const el = document.getElementById('open-table-err');
      if (el) el.textContent = errorText(e);
    }
  }

  async function newTakeaway() {
    if (!api.can('order')) return;
    if (!api.state.online) { toast('You are offline — creating a new order needs a connection to the main POS', 'error', 3500); return; }
    try {
      const order = await api.mutate('POST', '/api/orders', { type: 'takeaway' }, { queueable: false, label: 'New takeaway' });
      patchOrder(order);
      openOrder(order.id);
    } catch (e) { handleError(e); }
  }
  function refreshFloor() {
    if (api.state.online) { api.reconnectNow(); toast('Refreshing…', 'info', 1200); }
    else { toast('Still offline — showing the last synced floor plan', 'warn'); }
  }
  function setZone(zone) { ui.floorZone = zone; Cafe.render(); }
  function setSearch(v) { ui.search = v; Cafe.render(); }
  function setCategory(id) { ui.categoryId = id; Cafe.render(); }

  // Customer display helpers (fire-and-forget; the server pushes to /display screens)
  function displayFollow(orderId) {
    if (!api.state.online || !orderId) return;
    api.rawRequest('POST', '/api/display/follow', { order_id: orderId }).catch(() => {});
  }
  function displayClear() {
    if (!api.state.online) return;
    api.rawRequest('POST', '/api/display/clear', {}).catch(() => {});
  }

  function openOrder(orderId) {
    ui.orderId = orderId;
    ui.tab = 'order';
    ui.cartOpen = false;
    ui.search = '';
    ui.categoryId = ui.categoryId || 'all';
    displayFollow(orderId);
    Cafe.render();
  }
  function backToFloor() {
    ui.tab = 'floor'; ui.orderId = null; ui.cartOpen = false;
    displayClear();
    Cafe.render();
  }

  // ======================================================================
  // ORDER VIEW
  // ======================================================================
  function orderHeader(order) {
    const pending = order.pending_count;
    return `
      <div class="order-head">
        <button class="btn btn-ghost btn-back" onclick="Cafe.pos.backToFloor()">← Floor</button>
        <div class="order-title">
          <h2>${order.table_name ? `Table ${esc(order.table_name)}` : 'Takeaway'} <span class="order-no">#${esc(order.order_no)}</span></h2>
          <div class="order-sub">
            <span class="status-pill st-${order.status}">${order.status === 'bill_requested' ? '🧾 Bill requested' : '● Open'}</span>
            <span>👥 ${order.guests} guest${order.guests === 1 ? '' : 's'}</span>
            <span>🧑‍🍳 ${esc(order.server_name || '—')}</span>
            <span>🕒 ${elapsedShort(order.opened_at)}</span>
            ${order.pending_count ? `<span class="warn-text">⏳ ${order.pending_count} held (not sent)</span>` : ''}
            ${order.note ? `<span class="order-note" title="${esc(order.note)}">📝 ${esc(order.note)}</span>` : ''}
          </div>
        </div>
        <div class="order-tools">
          <button class="tool-btn" onclick="Cafe.pos.openNoteModal()">📝 Note</button>
          <button class="tool-btn" onclick="Cafe.pos.openGuestsModal()">👥 Guests</button>
          <button class="tool-btn" onclick="Cafe.pos.openTransferModal()">↔️ Transfer</button>
          <button class="tool-btn" onclick="Cafe.pos.openMergeModal()">🔗 Merge</button>
          <button class="tool-btn" onclick="Cafe.pos.openSplitModal()">✂️ Split</button>
          <button class="tool-btn danger" onclick="Cafe.pos.openVoidOrderModal()">🗑 Void bill</button>
        </div>
      </div>`;
  }

  function menuPanel(order) {
    const s = snap();
    const cats = s.categories;
    const activeCat = ui.categoryId || 'all';
    const q = (ui.search || '').trim().toLowerCase();
    const products = s.products.filter((p) => {
      if (activeCat !== 'all' && p.category_id !== activeCat) return false;
      if (q && !(`${p.name} ${p.description} ${p.category_name}`.toLowerCase().includes(q))) return false;
      return true;
    });
    return `
      <div class="order-menu">
        <div class="menu-toolbar">
          <input id="product-search" class="input search-input" type="search" placeholder="🔍 Search the menu…" value="${esc(ui.search || '')}"
            oninput="Cafe.pos.setSearch(this.value)" autocomplete="off">
          <span class="menu-count">${products.length} item${products.length === 1 ? '' : 's'}</span>
        </div>
        <div class="cat-chips">
          <button class="chip ${activeCat === 'all' ? 'active' : ''}" onclick="Cafe.pos.setCategory('all')">All</button>
          ${cats.map((c) => `<button class="chip ${activeCat === c.id ? 'active' : ''}" onclick="Cafe.pos.setCategory(${c.id})">${esc(c.name)}</button>`).join('')}
        </div>
        <div class="product-grid">
          ${products.map((p) => {
            const groups = orderGroups(p);
            const required = groups.filter((g) => g.is_required).length;
            return `<button class="product-card ${p.station === 'kitchen' ? 'pc-kitchen' : ''}" onclick="Cafe.pos.tapProduct(${p.id})">
              <div class="pc-name">${esc(p.name)}</div>
              <div class="pc-desc">${esc(p.description || '')}</div>
              <div class="pc-foot"><span class="pc-price">${money(p.price_centavos)}</span>
                ${groups.length ? `<span class="pc-tag">${required ? 'Choose options' : 'Add-ons'}</span>` : ''}
              </div>
            </button>`;
          }).join('') || '<div class="empty-state">No menu items match your search.</div>'}
        </div>
      </div>`;
  }

  const STATUS_BADGE = { pending: ['held', 'Held'], fired: ['fired', 'Sent'], ready: ['ready', 'Ready'], served: ['served', 'Served'] };

  function billItemHtml(order, it) {
    const badges = [];
    if (it.comped) badges.push('<span class="mini-badge comp">COMP</span>');
    else if (it.status === 'pending') badges.push('<span class="mini-badge pending">Held</span>');
    else if (it.status === 'fired') badges.push('<span class="mini-badge fired">Sent</span>');
    else if (it.status === 'ready') badges.push('<span class="mini-badge ready">Ready</span>');
    else if (it.status === 'served') badges.push('<span class="mini-badge served">Served</span>');
    const mods = (it.modifiers || []).map((m) => esc(m.name)).join(' · ');
    let actions = '';
    if (it.status === 'pending') {
      actions = `
        <div class="qty-stepper">
          <button onclick="Cafe.pos.changeQty(${it.id}, -1)">−</button><span>${it.qty}</span><button onclick="Cafe.pos.changeQty(${it.id}, 1)">+</button>
        </div>
        <button class="mini-btn" onclick="Cafe.pos.openModifierModal(${it.product_id}, ${it.id})">✎ Edit</button>
        <button class="mini-btn danger" onclick="Cafe.pos.removeItem(${it.id})">🗑</button>`;
    } else {
      actions = `<button class="mini-btn danger" onclick="Cafe.pos.openVoidModal(${it.id})">Void / Comp</button>`;
    }
    return `
      <div class="bill-item st-${it.status} ${it.comped ? 'is-comped' : ''}">
        <div class="bi-main">
          <div class="bi-title"><span class="bi-qty">${it.qty}×</span> <b>${esc(it.name)}</b> ${badges.join(' ')}</div>
          ${mods ? `<div class="bi-mods">${mods}</div>` : ''}
          ${it.note ? `<div class="bi-note">📝 ${esc(it.note)}</div>` : ''}
          <div class="bi-sub">Seat ${it.seat}${it.ticket_no ? ` · Ticket #${String(it.ticket_no).padStart(3, '0')}` : ''}${it.added_by ? ` · by ${esc(it.added_by)}` : ''}</div>
        </div>
        <div class="bi-right">
          <div class="bi-price">${it.comped ? '<s>COMP</s>' : money(it.line_total_centavos)}</div>
          <div class="bi-actions">${actions}</div>
        </div>
      </div>`;
  }

  function billPanel(order) {
    const s = snap();
    const settings = s.settings || {};
    const items = order.items.filter((i) => i.status !== 'voided');
    const pending = order.items.filter((i) => i.status === 'pending');
    const pendingDrinks = pending.filter((i) => i.course === 'drinks' && ['bar', 'kitchen'].includes(i.station));
    const pendingFood = pending.filter((i) => i.course === 'food' && ['bar', 'kitchen'].includes(i.station));
    const cur = settings.currency || '₱';
    const paidEarlier = order.payments || [];
    const offline = !api.state.online;

    return `
      <div class="bill-panel ${ui.cartOpen ? 'open' : ''}">
        <div class="bill-panel-head">
          <div><b>Bill</b> <span class="muted">${order.items.length} item${order.items.length === 1 ? '' : 's'}</span></div>
          <button class="icon-btn cart-close" onclick="Cafe.pos.toggleCart(false)">✕</button>
        </div>
        <div class="bill-items">
          ${items.length ? items.map((it) => billItemHtml(order, it)).join('') : '<div class="empty-state small">No items yet.<br>Tap a menu item to add it.</div>'}
          ${items.some((i) => i.status === 'pending') ? '<div class="bill-divider">Held items are not sent to the bar/kitchen until you press Send.</div>' : ''}
        </div>
        <div class="bill-totals">
          <div class="tot-row"><span>Subtotal</span><span>${money(order.subtotal_centavos)}</span></div>
          ${order.discount_centavos ? `<div class="tot-row discount"><span>Discount${order.discount_type === 'percent' ? ` (${order.discount_value}%)` : ''}${order.discount_reason ? ` · ${esc(order.discount_reason)}` : ''}</span><span>−${money(order.discount_centavos)}</span></div>` : ''}
          ${order.service_centavos ? `<div class="tot-row"><span>Service charge (${order.service_rate}%)</span><span>${money(order.service_centavos)}</span></div>` : ''}
          ${order.tax_centavos ? `<div class="tot-row"><span>${order.tax_mode === 'inclusive' ? `VAT ${order.tax_rate}% (incl.)` : `Tax ${order.tax_rate}%`}</span><span>${money(order.tax_centavos)}</span></div>` : ''}
          <div class="tot-row grand"><span>TOTAL</span><span>${money(order.total_centavos)}</span></div>
          ${paidEarlier.length ? `<div class="tot-row paid"><span>Paid</span><span>−${money(order.paid_centavos)}</span></div>
            <div class="tot-row balance"><span>Balance due</span><span>${money(order.balance_centavos)}</span></div>` : ''}
        </div>
        <div class="bill-actions">
          ${offline ? '<div class="offline-note">📴 Offline — item changes are queued and sync automatically when you reconnect.</div>' : ''}
          ${pending.length && pendingDrinks.length && pendingFood.length ? `
            <div class="fire-split">
              <button class="btn btn-fire btn-sm" onclick="Cafe.pos.fire(null, 'drinks')">🔥 Fire drinks (${pendingDrinks.length})</button>
              <button class="btn btn-fire btn-sm" onclick="Cafe.pos.fire(null, 'food')">🔥 Fire food (${pendingFood.length})</button>
            </div>` : ''}
          <button class="btn btn-fire btn-block" onclick="Cafe.pos.fire(null, null)" ${pending.length ? '' : 'disabled'}>
            🔥 Send to Bar / Kitchen${pending.length ? ` (${pending.length})` : ''}
          </button>
          <div class="bill-actions-row">
            <button class="btn btn-secondary" onclick="Cafe.pos.requestBill()">🧾 ${order.status === 'bill_requested' ? 'Reprint bill' : 'Request bill'}</button>
            ${api.can('checkout')
              ? `<button class="btn btn-checkout" onclick="Cafe.pos.openCheckout()">💳 Checkout · ${money(order.balance_centavos)}</button>`
              : `<span class="no-checkout">Cashier completes payment at the main POS</span>`}
          </div>
        </div>
      </div>
      <button class="cart-fab" onclick="Cafe.pos.toggleCart(true)">
        <span>🧾 ${items.length} item${items.length === 1 ? '' : 's'}${pending.length ? ` · ${pending.length} held` : ''}</span>
        <b>${money(order.total_centavos)}</b>
      </button>`;
  }

  function orderView() {
    const order = getOrder(ui.orderId);
    if (!order) {
      return `<div class="empty-state big"><div>This bill is no longer open — it was paid, voided or merged on another device.</div>
        <button class="btn btn-primary" onclick="Cafe.pos.backToFloor()">← Back to floor</button></div>`;
    }
    return `<div class="order-view">${orderHeader(order)}
      <div class="order-layout">${menuPanel(order)}${billPanel(order)}</div></div>`;
  }

  function toggleCart(open) { ui.cartOpen = !!open; Cafe.render(); }

  // ------------------------------------------------------------ add / edit items
  function tapProduct(productId) {
    const p = snap().products.find((x) => x.id === productId);
    if (!p) return;
    const order = getOrder(ui.orderId);
    if (!order) { toast('Open a table first', 'warn'); return; }
    const groups = orderGroups(p);
    if (!groups.length) {
      quickAdd(productId, 1);
      return;
    }
    openModifierModal(productId, null);
  }

  async function quickAdd(productId, qty) {
    const order = getOrder(ui.orderId);
    if (!order) return;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/items`, {
        items: [{ product_id: productId, qty: qty || 1, modifier_ids: [], seat: 1 }], order_rev: order.rev,
      }, { label: 'Add item' });
      if (res && res.queued) { api.vibrate(15); return; }
      if (res.order) patchOrder(res.order);
      if (res.warning) toast(res.warning.message, 'warn', 4500);
      api.vibrate(15);
      Cafe.render();
    } catch (e) { handleError(e); }
  }

  // modifier modal state
  function openModifierModal(productId, itemId) {
    const order = getOrder(ui.orderId);
    const product = snap().products.find((p) => p.id === productId);
    if (!order || !product) return;
    const item = itemId ? order.items.find((i) => i.id === itemId) : null;
    ui.mod = {
      orderId: order.id, productId, itemId: itemId || null, qty: item ? item.qty : 1, seat: item ? item.seat : 1,
      note: item ? item.note : '', selected: item ? item.modifiers.map((m) => m.modifier_id) : [], error: '',
    };
    renderModifierModal();
  }

  function closeModifierModal() { ui.mod = null; modal.close(); }

  function modPrice() {
    const m = ui.mod; if (!m) return { unit: 0, total: 0 };
    const product = snap().products.find((p) => p.id === m.productId);
    if (!product) return { unit: 0, total: 0 };
    let unit = product.price_centavos;
    snap().modifier_groups.forEach((g) => g.modifiers.forEach((mo) => { if (m.selected.includes(mo.id)) unit += mo.price_delta_centavos; }));
    return { unit, total: unit * m.qty };
  }

  function renderModifierModal() {
    const m = ui.mod; if (!m) return;
    const product = snap().products.find((p) => p.id === m.productId);
    if (!product) { modal.close(); return; }
    const groups = orderGroups(product);
    const editing = !!m.itemId;
    const maxSeat = Math.max(12, (getOrder(m.orderId) || {}).guests || 1);
    const html = `
      <div class="modal-head mod-head">
        <div><h3>${esc(product.name)}</h3><div class="muted">${esc(product.category_name || '')} · base ${money(product.price_centavos)}</div></div>
        <button class="icon-btn" onclick="Cafe.pos.closeModifierModal()">✕</button>
      </div>
      <div class="modal-body mod-body">
        ${groups.map((g) => {
          const sel = g.modifiers.filter((mo) => m.selected.includes(mo.id));
          const single = g.selection_type === 'single';
          return `<div class="mod-group ${g.is_required ? 'required' : ''}">
            <div class="mod-group-head"><b>${esc(g.name)}</b> ${g.is_required ? '<span class="req">Required</span>' : '<span class="opt">Optional</span>'}
              <span class="mod-hint">${single ? 'Choose 1' : `Choose up to ${g.max_select}`}</span></div>
            <div class="mod-options">
              ${single && !g.is_required ? `<button class="mod-chip ${sel.length ? '' : 'selected'}" onclick="Cafe.pos.modToggle(${g.id}, -1)">No preference</button>` : ''}
              ${g.modifiers.map((mo) => `<button class="mod-chip ${m.selected.includes(mo.id) ? 'selected' : ''}" onclick="Cafe.pos.modToggle(${g.id}, ${mo.id})">
                ${esc(mo.name)}${mo.price_delta_centavos ? `<span class="mod-price">${mo.price_delta_centavos > 0 ? '+' : '−'}${moneyPlain(Math.abs(mo.price_delta_centavos))}</span>` : ''}</button>`).join('')}
            </div>
          </div>`;
        }).join('')}
        <div class="mod-row">
          <div class="mod-field">
            <label class="field-label">Quantity</label>
            <div class="qty-big">
              <button onclick="Cafe.pos.modQty(-1)">−</button><span>${m.qty}</span><button onclick="Cafe.pos.modQty(1)">+</button>
            </div>
          </div>
          <div class="mod-field">
            <label class="field-label" for="mod-seat">Seat</label>
            <select id="mod-seat" class="input" onchange="Cafe.pos.modSet('seat', parseInt(this.value,10))">
              ${Array.from({ length: maxSeat }, (_, i) => i + 1).map((n) => `<option value="${n}" ${n === m.seat ? 'selected' : ''}>Seat ${n}</option>`).join('')}
            </select>
          </div>
        </div>
        <label class="field-label" for="mod-note">Special note / request</label>
        <input id="mod-note" class="input" maxlength="140" placeholder="e.g. extra hot, no foam, decaf…" value="${esc(m.note)}" oninput="Cafe.pos.modSet('note', this.value)">
        <div class="note-chips">
          ${['Extra hot', 'Less ice', 'No foam', 'No whip', 'Decaf', 'Takeaway cup', 'Split in 2 cups'].map((n) => `<button class="note-chip" onclick="Cafe.pos.modAppendNote('${n}')">${n}</button>`).join('')}
        </div>
        <div class="inline-error">${esc(m.error || '')}</div>
      </div>
      <div class="modal-foot mod-foot">
        <div class="mod-total"><span>${m.qty} × ${money(modPrice().unit)}</span><b>${money(modPrice().total)}</b></div>
        <div class="mod-foot-btns">
          <button class="btn btn-ghost" onclick="Cafe.pos.closeModifierModal()">Cancel</button>
          <button class="btn btn-primary btn-lg" onclick="Cafe.pos.submitModifier()">${editing ? 'Save changes' : 'Add to bill'}</button>
        </div>
      </div>`;
    modal.replace(html, { modalClass: 'modal-mod' });
    const noteEl = document.getElementById('mod-note');
    if (noteEl && editing && !m._noteFocused) { /* keep focus stable while typing */ }
    window.__modRender = true;
  }

  // re-render only the modal body without losing the note input focus
  function refreshModifierModal(keepNoteFocus) {
    const noteEl = document.getElementById('mod-note');
    const wasFocused = keepNoteFocus || (noteEl && document.activeElement === noteEl);
    const selStart = noteEl ? noteEl.selectionStart : null;
    const selEnd = noteEl ? noteEl.selectionEnd : null;
    renderModifierModal();
    if (wasFocused) {
      const el = document.getElementById('mod-note');
      if (el) { el.focus(); if (selStart != null) { try { el.setSelectionRange(selStart, selEnd); } catch (e) { /* ignore */ } } }
    }
  }

  function modQty(delta) {
    const m = ui.mod; if (!m) return;
    m.qty = Math.max(1, Math.min(99, m.qty + delta));
    refreshModifierModal();
  }
  function modSet(field, value) {
    const m = ui.mod; if (!m) return;
    m[field] = value;
    if (field === 'note') { /* price unchanged; nothing to redraw */ }
  }
  function modAppendNote(text) {
    const m = ui.mod; if (!m) return;
    const parts = (m.note || '').split(',').map((s) => s.trim()).filter(Boolean);
    if (!parts.some((p) => p.toLowerCase() === text.toLowerCase())) parts.push(text);
    m.note = parts.join(', ').slice(0, 140);
    refreshModifierModal(true);
  }
  function modToggle(groupId, modifierId) {
    const m = ui.mod; if (!m) return;
    const gm = groupsById()[groupId];
    if (!gm) return;
    let sel = m.selected.slice();
    if (modifierId === -1) {
      sel = sel.filter((id) => !gm.modifiers.some((mo) => mo.id === id));
    } else if (gm.selection_type === 'single') {
      const wasOn = sel.includes(modifierId);
      sel = sel.filter((id) => !gm.modifiers.some((mo) => mo.id === id));
      if (!wasOn) sel.push(modifierId);
    } else {
      if (sel.includes(modifierId)) sel = sel.filter((id) => id !== modifierId);
      else {
        const count = sel.filter((id) => gm.modifiers.some((mo) => mo.id === id)).length;
        if (count >= gm.max_select) { toast(`${gm.name}: choose up to ${gm.max_select}`, 'warn', 1800); return; }
        sel.push(modifierId);
      }
    }
    m.selected = sel; m.error = '';
    refreshModifierModal();
  }

  async function submitModifier() {
    const m = ui.mod; if (!m) return;
    const order = getOrder(m.orderId);
    if (!order) { closeModifierModal(); toast('This bill is no longer open', 'warn'); return; }
    const product = snap().products.find((p) => p.id === m.productId);
    const groups = orderGroups(product);
    for (const g of groups) {
      const count = g.modifiers.filter((mo) => m.selected.includes(mo.id)).length;
      if (g.is_required && count < Math.max(1, g.min_select)) { m.error = `Please choose ${g.name}`; refreshModifierModal(); return; }
    }
    const noteEl = document.getElementById('mod-note');
    const note = (noteEl ? noteEl.value : m.note || '').trim().slice(0, 140);
    try {
      let res;
      if (m.itemId) {
        res = await api.mutate('PATCH', `/api/orders/${order.id}/items/${m.itemId}`, {
          qty: m.qty, modifier_ids: m.selected, note, seat: m.seat, order_rev: order.rev,
        }, { label: 'Edit item' });
      } else {
        res = await api.mutate('POST', `/api/orders/${order.id}/items`, {
          items: [{ product_id: m.productId, qty: m.qty, modifier_ids: m.selected, note, seat: m.seat }], order_rev: order.rev,
        }, { label: 'Add item' });
      }
      if (res && res.order) patchOrder(res.order);
      if (res && res.warning) toast(res.warning.message, 'warn', 4500);
      ui.mod = null;
      modal.close();
      api.vibrate(15);
      if (!(res && res.queued)) toast(`${m.qty}× ${product.name} ${m.itemId ? 'updated' : 'added'}`, 'success', 1500);
      Cafe.render();
    } catch (e) {
      m.error = errorText(e);
      if (e && e.status === 409 && e.code !== 'conflict') { /* e.g. item locked */ }
      if (e && e.code === 'conflict') { modal.close(); ui.mod = null; toast(errorText(e), 'warn', 4200); Cafe.render(); return; }
      refreshModifierModal();
    }
  }

  // ------------------------------------------------------------ item actions
  async function changeQty(itemId, delta) {
    const order = getOrder(ui.orderId); if (!order) return;
    const item = order.items.find((i) => i.id === itemId); if (!item) return;
    const qty = item.qty + delta;
    if (qty <= 0) { removeItem(itemId); return; }
    try {
      const res = await api.mutate('PATCH', `/api/orders/${order.id}/items/${itemId}`, { qty, order_rev: order.rev }, { label: 'Change quantity' });
      if (res && res.order) patchOrder(res.order);
      Cafe.render();
    } catch (e) { handleError(e); }
  }

  async function removeItem(itemId) {
    const order = getOrder(ui.orderId); if (!order) return;
    const item = order.items.find((i) => i.id === itemId); if (!item) return;
    const ok = await confirmDialog({ title: 'Remove item?', message: `<b>${esc(item.name)}</b>${item.note ? ` — ${esc(item.note)}` : ''} has not been sent yet and will be removed from the bill.`, okLabel: 'Remove', danger: true });
    if (!ok) return;
    try {
      const res = await api.mutate('DELETE', `/api/orders/${order.id}/items/${itemId}?order_rev=${order.rev}`, null, { label: 'Remove item' });
      if (res && res.order) patchOrder(res.order);
      Cafe.render();
    } catch (e) { handleError(e); }
  }

  // fire pending items
  async function fire(stations, course) {
    const order = getOrder(ui.orderId); if (!order) return;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/fire`, { order_rev: order.rev, stations: stations || null, course: course || null }, { label: 'Send items to bar/kitchen' });
      if (res && res.queued) return;
      if (res.order) patchOrder(res.order);
      const n = res.tickets ? res.tickets.reduce((a, t) => a + (t.item_ids ? t.item_ids.length : 0), 0) : 0;
      const failed = (res.tickets || []).filter((t) => t.print_status === 'failed');
      toast(`🔥 ${n} item${n === 1 ? '' : 's'} sent · ${res.tickets.length} ticket${res.tickets.length === 1 ? '' : 's'} printed${failed.length ? ' (printer error — check printer)' : ''}`, failed.length ? 'warn' : 'success', 2600);
      Cafe.render();
    } catch (e) { handleError(e); }
  }

  async function requestBill() {
    const order = getOrder(ui.orderId); if (!order) return;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/bill`, {}, { label: 'Request bill' });
      if (res && res.queued) return;
      if (res.order) patchOrder(res.order);
      Cafe.render();
      // On the main POS the print popup shows the bill automatically; tablets show a preview.
      if (api.isMainPos() && res.print_job) {
        toast(res.print_job.status === 'printed' ? 'Bill sent to the printer' : 'Bill queued for printing on the main POS', 'success', 1800);
        return;
      }
      modal.open(`
        <div class="modal-head"><h3>🧾 Customer bill</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body"><pre class="receipt-pre">${esc(res.bill_text || '')}</pre></div>
        <div class="modal-foot"><span class="muted">Sent to the main POS printer queue</span><button class="btn btn-primary" onclick="Cafe.modal.close()">Done</button></div>`, { modalClass: 'modal-receipt' });
    } catch (e) { handleError(e); }
  }

  // ------------------------------------------------------------ void / comp item
  function openVoidModal(itemId) {
    const order = getOrder(ui.orderId); if (!order) return;
    const item = order.items.find((i) => i.id === itemId); if (!item) return;
    const isManager = api.can('void_approve');
    ui.voidItem = { itemId, kind: 'void' };
    const reasons = ['Spilled / dropped', 'Wrong item', 'Guest changed mind', 'Burnt / remake', 'Manager treat', 'Staff meal'];
    modal.open(`
      <div class="modal-head"><h3>Void or comp item</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <div class="void-item-info"><b>${item.qty}× ${esc(item.name)}</b><span>${money(item.line_total_centavos || item.unit_price_centavos * item.qty)}</span></div>
        <div class="seg-control">
          <button id="void-kind-void" class="seg active" onclick="Cafe.pos.setVoidKind('void')">Void — remove, not charged</button>
          <button id="void-kind-comp" class="seg" onclick="Cafe.pos.setVoidKind('comp')">Comp — free, still served</button>
        </div>
        <label class="field-label" for="void-reason">Reason (required)</label>
        <input id="void-reason" class="input" maxlength="120" placeholder="Why is this item voided?" oninput="Cafe.pos.clearVoidError()">
        <div class="note-chips">${reasons.map((r) => `<button class="note-chip" onclick="Cafe.pos.setVoidReason('${r}')">${r}</button>`).join('')}</div>
        ${isManager ? '' : `<label class="field-label" for="void-pin">Manager / Admin PIN</label>
          <input id="void-pin" class="input input-pin" type="password" inputmode="numeric" maxlength="6" placeholder="Ask a manager to enter their PIN">
          <p class="pair-help">A manager or admin must approve every void or comp.</p>`}
        <div class="inline-error" id="void-error"></div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-danger" id="void-submit" onclick="Cafe.pos.submitVoid()">Confirm void</button>
      </div>`, { modalClass: 'modal-void' });
  }
  function setVoidKind(kind) {
    ui.voidItem.kind = kind;
    document.getElementById('void-kind-void').classList.toggle('active', kind === 'void');
    document.getElementById('void-kind-comp').classList.toggle('active', kind === 'comp');
    const btn = document.getElementById('void-submit');
    if (btn) { btn.textContent = kind === 'comp' ? 'Confirm comp' : 'Confirm void'; btn.className = kind === 'comp' ? 'btn btn-primary' : 'btn btn-danger'; }
  }
  function setVoidReason(text) { const el = document.getElementById('void-reason'); if (el) { el.value = text; el.focus(); } }
  function clearVoidError() { const el = document.getElementById('void-error'); if (el) el.textContent = ''; }
  async function submitVoid() {
    const order = getOrder(ui.orderId); const v = ui.voidItem; if (!order || !v) return;
    const reason = (document.getElementById('void-reason').value || '').trim();
    const pinEl = document.getElementById('void-pin');
    const errEl = document.getElementById('void-error');
    if (reason.length < 2) { errEl.textContent = 'Please enter a reason'; return; }
    const body = { kind: v.kind, reason, order_rev: order.rev };
    if (pinEl) body.manager_pin = pinEl.value.trim();
    const btn = document.getElementById('void-submit'); if (btn) btn.disabled = true;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/items/${v.itemId}/void`, body, { label: `${v.kind === 'comp' ? 'Comp' : 'Void'} item` });
      if (res && res.order) patchOrder(res.order);
      modal.close();
      if (!(res && res.queued)) toast(`${v.kind === 'comp' ? 'Item comped' : 'Item voided'} · approved by ${res.approved_by}`, 'success', 2600);
      Cafe.render();
    } catch (e) {
      if (btn) btn.disabled = false;
      errEl.textContent = e.code === 'invalid_manager_pin' ? 'Manager PIN is incorrect' : (e.code === 'manager_pin_required' ? 'Enter a manager PIN to approve' : errorText(e));
    }
  }

  // ------------------------------------------------------------ note / guests
  function openNoteModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    modal.open(`
      <div class="modal-head"><h3>Bill note</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <label class="field-label" for="order-note">Note for the whole bill (allergy, birthday, etc.)</label>
        <textarea id="order-note" class="input" rows="3" maxlength="240">${esc(order.note || '')}</textarea>
      </div>
      <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" onclick="Cafe.pos.saveNote()">Save note</button></div>`);
  }
  async function saveNote() {
    const order = getOrder(ui.orderId); if (!order) return;
    const note = (document.getElementById('order-note').value || '').trim();
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/meta`, { note }, { label: 'Bill note' });
      if (res && res.order) patchOrder(res.order);
      modal.close(); Cafe.render();
    } catch (e) { toast(errorText(e), 'error'); }
  }
  function openGuestsModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    modal.open(`
      <div class="modal-head"><h3>Number of guests</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <label class="field-label" for="order-guests">Guests on this bill</label>
        <input id="order-guests" class="input input-lg" type="number" min="0" max="99" value="${order.guests}">
      </div>
      <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" onclick="Cafe.pos.saveGuests()">Save</button></div>`);
  }
  async function saveGuests() {
    const order = getOrder(ui.orderId); if (!order) return;
    const guests = parseInt(document.getElementById('order-guests').value, 10);
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/meta`, { guests: isNaN(guests) ? 1 : guests }, { label: 'Guests' });
      if (res && res.order) patchOrder(res.order);
      modal.close(); Cafe.render();
    } catch (e) { toast(errorText(e), 'error'); }
  }

  // ------------------------------------------------------------ transfer / merge / split
  function requireOnline(action) {
    if (!api.state.online) { toast(`You're offline — ${action} needs a connection to the main POS`, 'error', 3200); return false; }
    return true;
  }

  function openTransferModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    if (!requireOnline('transferring a bill')) return;
    const free = snap().tables.filter((t) => t.state === 'available');
    modal.open(`
      <div class="modal-head"><h3>Transfer ${order.table_name ? `table ${esc(order.table_name)}` : 'takeaway bill'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <p class="confirm-text">Move this whole bill (${money(order.total_centavos)}) to another table.</p>
        ${free.length ? `<div class="pick-grid">${free.map((t) => `<button class="pick-btn" onclick="Cafe.pos.doTransfer(${t.id})"><b>${esc(t.name)}</b><small>${esc(t.zone)} · ${t.seats} seats</small></button>`).join('')}</div>` : '<div class="empty-state small">No free tables right now. Merge or split the bill instead.</div>'}
      </div>
      <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button></div>`);
  }
  async function doTransfer(tableId) {
    const order = getOrder(ui.orderId); if (!order) return;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/transfer`, { table_id: tableId, order_rev: order.rev }, { queueable: false, label: 'Transfer table' });
      if (res.order) patchOrder(res.order);
      modal.close();
      toast(`Bill moved to ${res.order.table_name}`, 'success');
      Cafe.render();
    } catch (e) {
      modal.close(); handleError(e); Cafe.render();
    }
  }

  function openMergeModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    if (!requireOnline('merging bills')) return;
    const others = snap().orders.filter((o) => o.id !== order.id);
    modal.open(`
      <div class="modal-head"><h3>Merge this bill into…</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <p class="confirm-text">All items from <b>${order.table_name ? `Table ${esc(order.table_name)}` : esc(order.order_no)}</b> (${money(order.total_centavos)}) will move to the chosen bill and this table becomes free.</p>
        ${others.length ? `<div class="pick-list">${others.map((o) => `<button class="pick-row" onclick="Cafe.pos.doMerge(${o.id})">
          <span><b>${o.table_name ? `Table ${esc(o.table_name)}` : 'Takeaway'} · #${esc(o.order_no)}</b><small>${o.active_item_count} items · ${o.guests} guests · ${elapsedShort(o.opened_at)}</small></span>
          <b>${money(o.total_centavos)}</b></button>`).join('')}</div>` : '<div class="empty-state small">There are no other open bills to merge into.</div>'}
      </div>
      <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button></div>`);
  }
  async function doMerge(targetId) {
    const order = getOrder(ui.orderId); const target = getOrder(targetId);
    if (!order || !target) return;
    ui.selfClosedOrderId = order.id;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/merge`, { target_order_id: targetId, order_rev: order.rev, target_rev: target.rev }, { queueable: false, label: 'Merge bills' });
      modal.close();
      if (res.order) patchOrder(res.order);
      ui.tab = 'order';
      ui.orderId = res.order.id;
      toast(`Merged into ${res.order.table_name ? `Table ${res.order.table_name}` : res.order.order_no}`, 'success', 2600);
      Cafe.render();
    } catch (e) { ui.selfClosedOrderId = null; modal.close(); handleError(e); Cafe.render(); }
  }

  function openSplitModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    if (!requireOnline('splitting a bill')) return;
    if (order.payments && order.payments.length) { toast('This bill already has a payment recorded, so it cannot be split.', 'warn', 3500); return; }
    const items = order.items.filter((i) => i.status !== 'voided');
    if (items.length < 2) { toast('Add at least two items before splitting the bill.', 'warn'); return; }
    const seats = [...new Set(items.map((i) => i.seat))].sort((a, b) => a - b);
    const free = snap().tables.filter((t) => t.state === 'available');
    ui.split = { selected: [] };
    modal.open(`
      <div class="modal-head"><h3>✂️ Split bill</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <p class="confirm-text">Tick the items to move to a <b>new separate bill</b>. The items left here stay on this bill.</p>
        ${seats.length > 1 ? `<div class="split-seats"><span class="field-label" style="margin:0">By seat:</span>${seats.map((s) => `<button class="note-chip" onclick="Cafe.pos.splitSelectSeat(${s})">Move all from Seat ${s}</button>`).join('')}
          <button class="note-chip" onclick="Cafe.pos.splitClear()">Clear</button></div>` : ''}
        <div class="split-list">
          ${items.map((i) => `<label class="split-row">
            <input type="checkbox" value="${i.id}" onchange="Cafe.pos.splitToggle(this)">
            <span class="split-info"><b>${i.qty}× ${esc(i.name)}</b><small>${(i.modifiers || []).map((m) => esc(m.name)).join(' · ')}${i.status === 'pending' ? ' · Held' : ''} · Seat ${i.seat}</small></span>
            <b>${i.comped ? 'COMP' : money(i.line_total_centavos)}</b></label>`).join('')}
        </div>
        <label class="field-label" for="split-target">New bill goes to</label>
        <select id="split-target" class="input">
          <option value="">🥤 New takeaway bill (no table)</option>
          ${free.map((t) => `<option value="${t.id}">Table ${esc(t.name)} · ${esc(t.zone)}</option>`).join('')}
        </select>
        <div class="inline-error" id="split-error"></div>
      </div>
      <div class="modal-foot">
        <span class="muted" id="split-count">0 items selected</span>
        <button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" onclick="Cafe.pos.submitSplit()">Move to new bill</button>
      </div>`, { modalClass: 'modal-split' });
  }
  function splitRefreshCount() {
    const boxes = Array.from(document.querySelectorAll('#modal-root .split-row input:checked'));
    const el = document.getElementById('split-count');
    if (el) el.textContent = `${boxes.length} item${boxes.length === 1 ? '' : 's'} selected`;
  }
  function splitToggle(box) { splitRefreshCount(); }
  function splitSelectSeat(seat) {
    const order = getOrder(ui.orderId); if (!order) return;
    const ids = order.items.filter((i) => i.status !== 'voided' && i.seat === seat).map((i) => i.id);
    document.querySelectorAll('#modal-root .split-row input').forEach((box) => { if (ids.includes(parseInt(box.value, 10))) box.checked = true; });
    splitRefreshCount();
  }
  function splitClear() { document.querySelectorAll('#modal-root .split-row input').forEach((box) => { box.checked = false; }); splitRefreshCount(); }
  async function submitSplit() {
    const order = getOrder(ui.orderId); if (!order) return;
    const ids = Array.from(document.querySelectorAll('#modal-root .split-row input:checked')).map((b) => parseInt(b.value, 10));
    const errEl = document.getElementById('split-error');
    if (!ids.length) { errEl.textContent = 'Select at least one item to move'; return; }
    if (ids.length >= order.items.filter((i) => i.status !== 'voided').length) { errEl.textContent = 'Leave at least one item on this bill'; return; }
    const targetVal = document.getElementById('split-target').value;
    const body = { item_ids: ids, order_rev: order.rev };
    if (targetVal) body.target_table_id = parseInt(targetVal, 10);
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/split`, body, { queueable: false, label: 'Split bill' });
      modal.close();
      if (res.order) patchOrder(res.order);
      if (res.new_order) patchOrder(res.new_order);
      toast(`✂️ New bill ${res.new_order.order_no}${res.new_order.table_name ? ` on Table ${res.new_order.table_name}` : ' (takeaway)'} · ${money(res.new_order.total_centavos)}`, 'success', 3500);
      Cafe.render();
    } catch (e) { errEl.textContent = errorText(e); if (e.code === 'conflict' || e.code === 'table_in_use') { modal.close(); handleError(e); Cafe.render(); } }
  }

  function openVoidOrderModal() {
    const order = getOrder(ui.orderId); if (!order) return;
    if (!requireOnline('voiding a bill')) return;
    if (order.payments && order.payments.length) { toast('This bill already has a payment recorded and cannot be voided.', 'warn', 3400); return; }
    const isManager = api.can('void_approve');
    modal.open(`
      <div class="modal-head"><h3>Void the whole bill?</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <p class="confirm-text">This voids <b>${order.table_name ? `Table ${esc(order.table_name)}` : esc(order.order_no)}</b> (${order.active_item_count} items, ${money(order.subtotal_centavos)}) and frees the table. This cannot be undone.</p>
        <label class="field-label" for="void-order-reason">Reason (required)</label>
        <input id="void-order-reason" class="input" maxlength="120" placeholder="e.g. guests left, entered by mistake">
        ${isManager ? '' : `<label class="field-label" for="void-order-pin">Manager / Admin PIN</label>
          <input id="void-order-pin" class="input input-pin" type="password" inputmode="numeric" maxlength="6">`}
        <div class="inline-error" id="void-order-error"></div>
      </div>
      <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-danger" id="void-order-submit" onclick="Cafe.pos.submitVoidOrder()">Void bill</button></div>`);
  }
  async function submitVoidOrder() {
    const order = getOrder(ui.orderId); if (!order) return;
    const reason = (document.getElementById('void-order-reason').value || '').trim();
    const pinEl = document.getElementById('void-order-pin');
    const errEl = document.getElementById('void-order-error');
    if (reason.length < 2) { errEl.textContent = 'Please enter a reason'; return; }
    const body = { reason };
    if (pinEl) body.manager_pin = pinEl.value.trim();
    const btn = document.getElementById('void-order-submit'); if (btn) btn.disabled = true;
    ui.selfClosedOrderId = order.id;
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/void`, body, { queueable: false, label: 'Void bill' });
      modal.close();
      if (res.order) patchOrder(res.order);
      ui.orderId = null; ui.tab = 'floor';
      toast(`Bill voided · approved by ${res.approved_by}`, 'success', 2600);
      Cafe.render();
    } catch (e) {
      ui.selfClosedOrderId = null;
      if (btn) btn.disabled = false;
      errEl.textContent = e.code === 'invalid_manager_pin' ? 'Manager PIN is incorrect' : (e.code === 'manager_pin_required' ? 'Enter a manager PIN to approve' : errorText(e));
    }
  }

  // ======================================================================
  // CHECKOUT
  // ======================================================================
  const co = () => ui.checkout;

  function openCheckout() {
    const order = getOrder(ui.orderId); if (!order) return;
    if (!api.can('checkout')) { toast('Your role cannot take payments', 'warn'); return; }
    if (!requireOnline('taking a payment')) return;
    ui.checkout = { orderId: order.id, method: 'cash', staged: [], cashInput: '', amountInput: '', refInput: '', error: '', step: 'pay', result: null, discountMode: 'percent', discountValue: '', discountReason: '' };
    displayFollow(order.id); // make sure the customer screen shows the bill being paid
    renderCheckout();
  }

  function checkoutOrder() {
    const c = co(); if (!c) return null;
    return getOrder(c.orderId);
  }

  function stagedTotal() { return (co().staged || []).reduce((a, p) => a + p.amount_centavos, 0); }

  function renderCheckout() {
    const c = co(); if (!c) return;
    if (c.step === 'done') { renderCheckoutDone(); return; }
    const order = checkoutOrder();
    if (!order) { modal.close(); ui.checkout = null; toast('This bill is no longer open', 'warn'); return; }
    const paidEarlier = order.paid_centavos || 0;
    const remaining = Math.max(0, order.total_centavos - paidEarlier - stagedTotal());
    const cur = snap().settings.currency || '₱';
    const items = order.items.filter((i) => i.status !== 'voided');

    const cashTendered = parseMoney(c.cashInput);
    const cashApplied = Math.min(cashTendered, remaining);
    const cashChange = Math.max(0, cashTendered - remaining);
    const amountEntered = c.amountInput === '' ? remaining : parseMoney(c.amountInput);

    const stagedHtml = c.staged.map((p, idx) => `
      <div class="staged-row"><span>${METHOD_ICONS[p.method]} ${METHOD_LABELS[p.method]}${p.reference ? ` · ${esc(p.reference)}` : ''}</span>
        <span>${money(p.amount_centavos)}${p.change_centavos ? ` <small class="muted">change ${money(p.change_centavos)}</small>` : ''}</span>
        <button class="icon-btn sm" onclick="Cafe.pos.coRemoveStaged(${idx})">✕</button></div>`).join('');

    const methodPanel = c.method === 'cash' ? `
      <div class="pay-cash">
        <label class="field-label" for="co-cash">Cash received</label>
        <div class="cash-input-wrap"><span>${cur}</span><input id="co-cash" class="input cash-input" inputmode="decimal" autocomplete="off" placeholder="0.00" value="${esc(c.cashInput)}"
          oninput="Cafe.pos.coInput('cashInput', this.value)"></div>
        <div class="cash-quick">
          <button class="quick-btn" onclick="Cafe.pos.coCashExact()">Exact<br><small>${money(remaining)}</small></button>
          ${[100, 200, 500, 1000].map((n) => `<button class="quick-btn" onclick="Cafe.pos.coCashSet(${n * 100})">${cur}${n}</button>`).join('')}
          <button class="quick-btn" onclick="Cafe.pos.coCashAdd(100)">+${cur}100</button>
        </div>
        <div class="cash-preview">
          <div><span>Applied to bill</span><b>${money(Math.min(cashApplied, remaining))}</b></div>
          <div><span>Change due</span><b class="change-amt">${money(cashChange)}</b></div>
        </div>
        <button class="btn btn-secondary btn-block" onclick="Cafe.pos.coAddCash()">Add cash payment</button>
      </div>` : `
      <div class="pay-other">
        <label class="field-label" for="co-amount">Amount received <small class="muted">(blank = full remaining ${money(remaining)})</small></label>
        <div class="cash-input-wrap"><span>${cur}</span><input id="co-amount" class="input cash-input" inputmode="decimal" autocomplete="off" placeholder="${centsToInput(remaining)}" value="${esc(c.amountInput)}"
          oninput="Cafe.pos.coInput('amountInput', this.value)"></div>
        <label class="field-label" for="co-ref">${c.method === 'gcash' ? 'GCash reference no.' : c.method === 'card' ? 'Card type / last 4 digits / approval' : c.method === 'ewallet' ? 'E-wallet reference no.' : 'Reference / note'}</label>
        <input id="co-ref" class="input" maxlength="80" autocomplete="off" placeholder="${c.method === 'gcash' ? 'e.g. 1234567890123' : 'Optional'}" value="${esc(c.refInput)}" oninput="Cafe.pos.coInput('refInput', this.value)">
        <button class="btn btn-secondary btn-block" onclick="Cafe.pos.coAddOther()">Add ${METHOD_LABELS[c.method]} payment${amountEntered && amountEntered !== remaining ? ` of ${money(amountEntered)}` : ''}</button>
      </div>`;

    const canComplete = remaining === 0;
    const html = `
      <div class="modal-head co-head">
        <div><h3>💳 Checkout · ${order.table_name ? `Table ${esc(order.table_name)}` : 'Takeaway'}</h3><div class="muted">#${esc(order.order_no)} · ${order.guests} guest${order.guests === 1 ? '' : 's'} · opened ${fmtClock(order.opened_at)}</div></div>
        <button class="icon-btn" onclick="Cafe.pos.closeCheckout()">✕</button>
      </div>
      <div class="co-layout">
        <div class="co-left">
          <div class="co-items">
            ${items.map((i) => `<div class="co-item ${i.comped ? 'comped' : ''}"><span>${i.qty}× ${esc(i.name)}${(i.modifiers || []).length ? `<small>${i.modifiers.map((m) => esc(m.name)).join(', ')}</small>` : ''}${i.note ? `<small>📝 ${esc(i.note)}</small>` : ''}</span><b>${i.comped ? 'COMP' : money(i.line_total_centavos)}</b></div>`).join('')}
          </div>
          <div class="co-totals">
            <div class="tot-row"><span>Subtotal</span><span>${money(order.subtotal_centavos)}</span></div>
            ${order.discount_centavos ? `<div class="tot-row discount"><span>Discount${order.discount_type === 'percent' ? ` (${order.discount_value}%)` : ''}${order.discount_reason ? ` · ${esc(order.discount_reason)}` : ''}</span><span>−${money(order.discount_centavos)}</span></div>` : ''}
            ${order.service_centavos ? `<div class="tot-row"><span>Service charge (${order.service_rate}%)</span><span>${money(order.service_centavos)}</span></div>` : ''}
            ${order.tax_centavos ? `<div class="tot-row"><span>${order.tax_mode === 'inclusive' ? `VAT ${order.tax_rate}% (incl.)` : `Tax ${order.tax_rate}%`}</span><span>${money(order.tax_centavos)}</span></div>` : ''}
            <div class="tot-row grand"><span>TOTAL</span><span>${money(order.total_centavos)}</span></div>
            ${paidEarlier ? `<div class="tot-row paid"><span>Paid earlier</span><span>−${money(paidEarlier)}</span></div>` : ''}
            ${(c.staged || []).length ? `<div class="tot-row paid"><span>Added now</span><span>−${money(stagedTotal())}</span></div>` : ''}
          </div>
          <div class="co-discount">
            <div class="co-section-title">Discount ${order.discount_type ? `<button class="link-btn" onclick="Cafe.pos.coDiscount(null)">Remove discount</button>` : ''}</div>
            <div class="co-disc-row">
              <button class="seg-sm ${c.discountMode === 'percent' ? 'active' : ''}" onclick="Cafe.pos.coDiscountMode('percent')">%</button>
              <button class="seg-sm ${c.discountMode === 'amount' ? 'active' : ''}" onclick="Cafe.pos.coDiscountMode('amount')">${cur}</button>
              ${[5, 10, 20].map((p) => `<button class="note-chip" onclick="Cafe.pos.coDiscountPreset(${p})">${p}%</button>`).join('')}
              <input id="co-disc-value" class="input input-sm" inputmode="decimal" placeholder="${c.discountMode === 'percent' ? '%' : 'Amount'}" value="${esc(c.discountValue)}" oninput="Cafe.pos.coInput('discountValue', this.value)">
              <input id="co-disc-reason" class="input input-sm" maxlength="60" placeholder="Reason (e.g. Senior, PWD, promo)" value="${esc(c.discountReason)}" oninput="Cafe.pos.coInput('discountReason', this.value)">
              <button class="btn btn-secondary btn-sm" onclick="Cafe.pos.coApplyDiscount()">Apply</button>
            </div>
          </div>
        </div>
        <div class="co-right">
          <div class="co-balance ${remaining === 0 ? 'zero' : ''}">
            <span>${remaining === 0 ? 'Fully covered' : 'Remaining balance'}</span>
            <b>${money(remaining)}</b>
          </div>
          <div class="co-methods">
            ${Object.keys(METHOD_LABELS).map((m) => `<button class="method-btn ${c.method === m ? 'active' : ''}" onclick="Cafe.pos.coMethod('${m}')">${METHOD_ICONS[m]}<span>${METHOD_LABELS[m]}</span></button>`).join('')}
          </div>
          ${remaining > 0 ? methodPanel : ''}
          ${(c.staged || []).length || paidEarlier ? `<div class="co-staged">
            ${paidEarlier ? `<div class="staged-row paid-earlier"><span>Paid earlier</span><span>${money(paidEarlier)}</span><span></span></div>` : ''}
            ${stagedHtml}
          </div>` : ''}
          <div class="inline-error">${esc(c.error || '')}</div>
          <button class="btn btn-checkout btn-block btn-lg" onclick="Cafe.pos.coComplete()" ${canComplete ? '' : 'disabled'}>
            ${canComplete ? `✅ Complete sale · ${money(order.total_centavos)}` : `Add payment of ${money(remaining)} to complete`}
          </button>
          <div class="co-links">
            <button class="link-btn" onclick="Cafe.pos.coSplit()">✂️ Split bill instead</button>
            <button class="link-btn" onclick="Cafe.pos.closeCheckout()">Cancel</button>
          </div>
        </div>
      </div>`;
    modal.replace(html, { modalClass: 'modal-checkout', dismissable: false });
    const focusId = c._focus || null;
    if (focusId) { const el = document.getElementById(focusId); if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* ignore */ } } c._focus = null; }
  }

  function coInput(field, value) {
    const c = co(); if (!c) return;
    c[field] = value;
    // Re-render the modal to refresh computed change/labels, preserving focus in the active input
    const active = document.activeElement;
    c._focus = active && active.id ? active.id : null;
    renderCheckout();
  }
  function coMethod(m) { const c = co(); if (!c) return; c.method = m; c.error = ''; c.amountInput = ''; c.refInput = ''; c._focus = m === 'cash' ? 'co-cash' : 'co-amount'; renderCheckout(); }
  function coCashExact() { const c = co(); const order = checkoutOrder(); if (!c || !order) return; const remaining = order.total_centavos - order.paid_centavos - stagedTotal(); c.cashInput = centsToInput(Math.max(0, remaining)); c._focus = 'co-cash'; renderCheckout(); }
  function coCashSet(cents) { const c = co(); if (!c) return; c.cashInput = centsToInput(cents); c._focus = 'co-cash'; renderCheckout(); }
  function coCashAdd(delta) { const c = co(); if (!c) return; c.cashInput = centsToInput(parseMoney(c.cashInput) + delta); c._focus = 'co-cash'; renderCheckout(); }
  function coAddCash() {
    const c = co(); const order = checkoutOrder(); if (!c || !order) return;
    const remaining = order.total_centavos - order.paid_centavos - stagedTotal();
    const tendered = parseMoney(c.cashInput);
    if (tendered <= 0) { c.error = 'Enter the cash received from the customer'; renderCheckout(); return; }
    const applied = Math.min(tendered, remaining);
    c.staged.push({ method: 'cash', amount_centavos: applied, tendered_centavos: tendered, change_centavos: tendered - applied, reference: '' });
    c.cashInput = ''; c.error = ''; c._focus = 'co-cash';
    renderCheckout();
  }
  function coAddOther() {
    const c = co(); const order = checkoutOrder(); if (!c || !order) return;
    const remaining = order.total_centavos - order.paid_centavos - stagedTotal();
    const amount = c.amountInput === '' ? remaining : parseMoney(c.amountInput);
    if (amount <= 0) { c.error = 'Enter the amount received'; renderCheckout(); return; }
    if (amount > remaining) { c.error = `Amount is more than the remaining balance (${money(remaining)})`; renderCheckout(); return; }
    if ((c.method === 'gcash' || c.method === 'ewallet') && !(c.refInput || '').trim()) { c.error = `Enter the ${METHOD_LABELS[c.method]} reference number`; renderCheckout(); return; }
    c.staged.push({ method: c.method, amount_centavos: amount, tendered_centavos: amount, change_centavos: 0, reference: (c.refInput || '').trim() });
    c.amountInput = ''; c.refInput = ''; c.error = ''; c._focus = 'co-amount';
    renderCheckout();
  }
  function coRemoveStaged(idx) { const c = co(); if (!c) return; c.staged.splice(idx, 1); c.error = ''; renderCheckout(); }
  function coDiscountMode(mode) { const c = co(); if (!c) return; c.discountMode = mode; renderCheckout(); }
  function coDiscountPreset(p) { const c = co(); if (!c) return; c.discountMode = 'percent'; c.discountValue = String(p); renderCheckout(); }
  async function coDiscount(clear) {
    const c = co(); const order = checkoutOrder(); if (!c || !order) return;
    let type = c.discountMode; let value = 0;
    if (clear === null) { type = null; }
    else if (type === 'percent') {
      value = Number(String(c.discountValue).replace(/[^0-9.]/g, ''));
      if (!value || !isFinite(value) || value <= 0 || value > 100) { c.error = 'Enter a discount percent between 1 and 100'; renderCheckout(); return; }
    } else {
      value = parseMoney(c.discountValue);
      if (value <= 0) { c.error = 'Enter a discount amount'; renderCheckout(); return; }
    }
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/discount`, { type, value, reason: c.discountReason || '' }, { queueable: false, label: 'Discount' });
      if (res.order) { patchOrder(res.order); c.staged = []; c.discountValue = ''; c.error = ''; }
      renderCheckout();
    } catch (e) { c.error = errorText(e); renderCheckout(); }
  }
  function coSplit() {
    closeCheckout();
    openSplitModal();
  }
  function closeCheckout() {
    ui.checkout = null;
    modal.close();
    Cafe.render();
  }

  async function coComplete() {
    const c = co(); const order = checkoutOrder(); if (!c || !order) return;
    if (c._busy) return;
    const remaining = order.total_centavos - order.paid_centavos - stagedTotal();
    if (remaining !== 0) { c.error = `Still ${money(remaining)} to pay`; renderCheckout(); return; }
    c._busy = true; c.error = '';
    const actionId = uid();
    ui.selfClosedOrderId = order.id; // suppress the "closed on another device" toast for our own sale
    try {
      const res = await api.mutate('POST', `/api/orders/${order.id}/checkout`, {
        order_rev: order.rev, payments: c.staged.map((p) => ({ method: p.method, amount_centavos: p.amount_centavos, tendered_centavos: p.tendered_centavos, reference: p.reference || '' })),
        print_receipt: true,
      }, { queueable: false, actionId, label: 'Checkout' });
      c._busy = false;
      if (res.order) patchOrder(res.order);
      c.result = res; c.step = 'done'; c.staged = [];
      ui.selfClosedOrderId = order.id;
      api.vibrate(60);
      if (api.state.online) api.refreshPrintJobs();
      renderCheckout();
    } catch (e) {
      c._busy = false;
      ui.selfClosedOrderId = null;
      if (e.code === 'conflict') {
        c.staged = []; c.error = 'This bill changed on another device while paying — the latest total is shown. Please check the new amount and take payment again.';
      } else {
        c.error = e.message || 'Checkout failed';
      }
      renderCheckout();
    }
  }

  function renderCheckoutDone() {
    const c = co(); const res = c.result || {};
    const order = res.order || {};
    const change = res.change_centavos || 0;
    const html = `
      <div class="co-done">
        <div class="done-icon">✅</div>
        <h3>Payment complete</h3>
        <div class="done-sub">${order.table_name ? `Table ${esc(order.table_name)} · ` : ''}#${esc(order.order_no)} · Receipt ${esc(res.receipt_no || '')}</div>
        ${change > 0 ? `<div class="done-change"><span>CHANGE DUE</span><b>${money(change)}</b></div>` : '<div class="done-change zero"><span>EXACT PAYMENT</span><b>—</b></div>'}
        <div class="done-paid">Total ${money(order.total_centavos)} · ${(order.payments || []).map((p) => `${METHOD_LABELS[p.method]} ${money(p.amount_centavos)}`).join(' · ')}</div>
        <pre class="receipt-pre done-receipt">${esc(res.receipt_text || '')}</pre>
        <div class="co-done-btns">
          ${api.isMainPos() ? '' : '<span class="muted">🧾 Receipt is printing at the main POS</span>'}
          <button class="btn btn-secondary" onclick="Cafe.printText(ui.checkout && ui.checkout.result ? ui.checkout.result.receipt_text : '')">🖨️ Print copy</button>
          <button class="btn btn-primary btn-lg" onclick="Cafe.pos.finishCheckout()">Done — back to floor</button>
        </div>
      </div>`;
    modal.replace(html, { modalClass: 'modal-done', dismissable: false });
  }

  function finishCheckout() {
    ui.checkout = null; ui.orderId = null; ui.tab = 'floor'; ui.cartOpen = false;
    modal.close();
    Cafe.render();
  }

  Cafe.pos = {
    patchOrder, errorText, handleError, tapTable, openTableModal, confirmOpenTable, newTakeaway, refreshFloor, setZone, setSearch, setCategory,
    openOrder, backToFloor, toggleCart, tapProduct, quickAdd, openModifierModal, closeModifierModal, modQty, modSet, modAppendNote, modToggle, submitModifier,
    changeQty, removeItem, fire, requestBill,
    openVoidModal, setVoidKind, setVoidReason, clearVoidError, submitVoid,
    openNoteModal, saveNote, openGuestsModal, saveGuests,
    openTransferModal, doTransfer, openMergeModal, doMerge, openSplitModal, splitToggle, splitSelectSeat, splitClear, submitSplit,
    openVoidOrderModal, submitVoidOrder,
    openCheckout, renderCheckout, coInput, coMethod, coCashExact, coCashSet, coCashAdd, coAddCash, coAddOther, coRemoveStaged, coDiscountMode, coDiscountPreset, coDiscount, coApplyDiscount: coDiscount, coSplit, closeCheckout, coComplete, finishCheckout,
  };
  Cafe.views = Cafe.views || {};
  Cafe.views.floor = floorView;
  Cafe.views.order = orderView;
})();
