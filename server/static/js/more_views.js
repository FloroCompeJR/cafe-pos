/* CafePOS kitchen display, reports, admin (menu/tables/staff/devices/shop/audit), printer agent & dialogs */
(function () {
  const Cafe = window.Cafe;
  const { esc, money, moneyPlain, parseMoney, centsToInput, elapsedShort, elapsedMinutes, fmtClock, roleLabel, roleIcon,
    modal, toast, confirmDialog, todayStr, addDays, METHOD_LABELS } = Cafe;
  const api = Cafe.api;
  const ui = Cafe.ui = Cafe.ui || {};
  const snap = () => api.state.snapshot || { tables: [], orders: [], products: [], categories: [], modifier_groups: [], tickets: [], settings: {}, staff: [] };

  // ======================================================================
  // KDS — kitchen / bar display
  // ======================================================================
  function kdsView() {
    const s = snap();
    const all = s.tickets || [];
    const filter = ui.kdsStation || 'all';
    const tickets = all.filter((t) => filter === 'all' || t.station === filter).sort((a, b) => (a.created_at || '').localeCompare(b.created_at || '') || a.id - b.id);
    const barCount = all.filter((t) => t.station === 'bar').length;
    const kitchenCount = all.filter((t) => t.station === 'kitchen').length;
    const card = (t) => {
      const mins = elapsedMinutes(t.created_at);
      const tone = mins >= 10 ? 'late' : mins >= 5 ? 'warn' : 'ok';
      return `<div class="kds-card station-${t.station} kds-${t.state}">
        <div class="kds-head">
          <div><b class="kds-ticket">Ticket #${String(t.ticket_no).padStart(3, '0')}</b><span class="kds-station">${t.station === 'bar' ? '☕ Bar' : '🍳 Kitchen'}</span></div>
          <span class="kds-time ${tone}">⏱ ${elapsedShort(t.created_at)}</span>
        </div>
        <div class="kds-where">${t.table_name ? `Table ${esc(t.table_name)}` : '🥤 Takeaway'} · #${esc(t.order_no)}${t.server_name ? ` · ${esc(t.server_name)}` : ''}</div>
        <div class="kds-items">
          ${t.items.map((it) => `<div class="kds-item st-${it.status} ${it.comped ? 'is-comped' : ''}">
            <div class="kds-item-top"><span class="kds-qty">${it.qty}×</span><b>${esc(it.name)}</b>
              ${it.comped ? '<span class="mini-badge comp">COMP</span>' : ''}${it.status === 'ready' ? '<span class="mini-badge ready">Ready</span>' : ''}</div>
            ${(it.modifiers || []).length ? `<div class="kds-mods">${it.modifiers.map((m) => `<span class="kds-mod">${esc(m.name)}</span>`).join('')}</div>` : ''}
            ${it.note ? `<div class="kds-note">📝 ${esc(it.note)}</div>` : ''}
            <div class="kds-item-foot">
              <small>Seat ${it.seat}${it.fired_at ? ` · fired ${fmtClock(it.fired_at)}` : ''}</small>
              <span class="kds-item-btns">
                ${it.status === 'fired' ? `<button class="mini-btn" onclick="Cafe.kds.itemStatus(${it.order_id}, ${it.id}, 'ready')">Mark ready</button>` : ''}
                ${it.status === 'ready' ? `<button class="mini-btn" onclick="Cafe.kds.itemStatus(${it.order_id}, ${it.id}, 'served')">Mark served</button>` : ''}
              </span>
            </div>
          </div>`).join('')}
        </div>
        <div class="kds-foot">
          ${t.state === 'new' ? `<button class="btn btn-primary btn-block" onclick="Cafe.kds.ticketStatus(${t.id}, 'ready')">✓ All items ready</button>` : ''}
          ${t.state === 'partial' ? `<button class="btn btn-primary btn-block" onclick="Cafe.kds.ticketStatus(${t.id}, 'ready')">✓ Mark remaining ready</button>
            <button class="btn btn-ready btn-block" onclick="Cafe.kds.ticketStatus(${t.id}, 'served')">✓ All served</button>` : ''}
          ${t.state === 'ready' ? `<button class="btn btn-ready btn-block" onclick="Cafe.kds.ticketStatus(${t.id}, 'served')">✓ All served</button>` : ''}
          <button class="mini-btn" onclick="Cafe.kds.reprint(${t.id})">🖨 Reprint ticket</button>
        </div>
      </div>`;
    };
    return `
      <div class="kds-view">
        <div class="kds-toolbar">
          <div class="kds-filter">
            <button class="chip ${filter === 'all' ? 'active' : ''}" onclick="Cafe.kds.setStation('all')">All tickets <span class="chip-count">${all.length}</span></button>
            <button class="chip ${filter === 'bar' ? 'active' : ''}" onclick="Cafe.kds.setStation('bar')">☕ Bar <span class="chip-count">${barCount}</span></button>
            <button class="chip ${filter === 'kitchen' ? 'active' : ''}" onclick="Cafe.kds.setStation('kitchen')">🍳 Kitchen <span class="chip-count">${kitchenCount}</span></button>
          </div>
          <div class="kds-note-top">${api.state.online ? 'Tickets update automatically as orders are sent and prepared.' : '📴 Offline — showing the last synced tickets.'}</div>
        </div>
        ${tickets.length ? `<div class="kds-grid">${tickets.map(card).join('')}</div>`
          : '<div class="empty-state big"><div>🎉 All caught up — no active tickets.</div><div class="muted">New orders sent from the floor or tablets appear here instantly.</div></div>'}
      </div>`;
  }

  const kds = {
    setStation(st) { ui.kdsStation = st; Cafe.render(); },
    async ticketStatus(ticketId, status) {
      try {
        const res = await api.mutate('POST', `/api/tickets/${ticketId}/status`, { status }, { label: `Ticket ${status}` });
        if (!res.queued) { api.vibrate(20); toast(status === 'ready' ? 'Ticket marked ready — server notified via the floor screen' : 'Ticket served', 'success', 1800); }
        Cafe.render();
      } catch (e) { Cafe.pos.handleError(e); }
    },
    async itemStatus(orderId, itemId, status) {
      try {
        const res = await api.mutate('POST', `/api/orders/${orderId}/items/${itemId}/status`, { status }, { label: `Item ${status}` });
        if (!res.queued) toast(status === 'ready' ? 'Item ready' : 'Item served', 'success', 1400);
        Cafe.render();
      } catch (e) { Cafe.pos.handleError(e); }
    },
    async reprint(ticketId) {
      try {
        const res = await api.mutate('POST', `/api/tickets/${ticketId}/reprint`, {}, { queueable: false, label: 'Reprint ticket' });
        toast(res.print_job && res.print_job.status === 'printed' ? 'Ticket sent to printer' : 'Reprint queued at the main POS printer', 'success', 2200);
      } catch (e) { Cafe.pos.handleError(e); }
    },
  };

  // ======================================================================
  // Printer agent (main POS browser)
  // ======================================================================
  const print = { activeJobId: null, dismissed: {}, checking: false };
  function printLabel(kind, station) {
    if (kind === 'receipt') return 'Receipt';
    if (kind === 'bill') return 'Customer bill';
    return station === 'kitchen' ? 'Kitchen ticket' : 'Bar ticket';
  }
  function checkPrintQueue(force) {
    const st = api.state;
    if (!api.isMainPos() || !st.online || !st.staff) return;
    if (print.activeJobId) return;
    if (modal.isOpen() && !force) return;
    if (print.checking) return;
    const jobs = (st.pendingPrintJobs || []).filter((j) => !print.dismissed[j.id]);
    if (!jobs.length) return;
    const job = jobs[0];
    print.checking = true;
    api.fetchPrintJob(job.id).then((full) => {
      print.checking = false;
      if (full.status !== 'pending') { print.dismissed[full.id] = true; return; }
      // Another dialog (checkout, modifier, bill…) opened while the job was loading — wait for it.
      if (modal.isOpen() && !force) return;
      print.activeJobId = full.id;
      modal.open(`
        <div class="modal-head"><h3>🖨️ Print ${esc(printLabel(full.kind, full.station))}</h3><button class="icon-btn" onclick="Cafe.print.skip()">✕</button></div>
        <div class="modal-body print-modal-body">
          <div class="print-hint">Printer is set to <b>browser / fallback</b>. Check the preview, then press Print to open the system print dialog (choose your receipt printer and 80mm/58mm paper).</div>
          <div class="paper-preview"><pre class="receipt-pre">${esc(full.payload_text)}</pre></div>
        </div>
        <div class="modal-foot print-foot">
          <span class="muted">${esc(full.created_by || '')} · ${fmtClock(full.created_at)} · Job #${full.id}</span>
          <button class="btn btn-ghost" onclick="Cafe.print.skip()">Skip</button>
          <button class="btn btn-secondary" onclick="Cafe.print.fail()">Mark failed</button>
          <button class="btn btn-primary btn-lg" onclick="Cafe.print.doPrint()">🖨️ Print</button>
        </div>`, { modalClass: 'modal-print', dismissable: false, onClose: () => { print.activeJobId = null; setTimeout(() => checkPrintQueue(), 300); } });
    }).catch(() => { print.checking = false; print.dismissed[job.id] = true; });
  }
  async function finishPrintJob(status, error) {
    const id = print.activeJobId;
    try { if (id) await api.markPrintJob(id, status, error); } catch (e) { /* job may already be handled */ }
    print.activeJobId = null;
    modal.close(); // onClose schedules next job
  }
  const printAgent = {
    check: checkPrintQueue,
    checkSoon() { clearTimeout(print._soon); print._soon = setTimeout(() => checkPrintQueue(), 280); },
    async doPrint() {
      const id = print.activeJobId; if (!id) return;
      let job;
      try { job = await api.fetchPrintJob(id); } catch (e) { toast('Could not load print job', 'error'); return; }
      const root = document.getElementById('print-root');
      root.textContent = job.payload_text;
      let printed = true;
      try { window.print(); } catch (e) { printed = false; }
      if (printed) { await finishPrintJob('printed'); }
      else { toast('Browser print failed — use Mark failed or try again', 'error'); }
    },
    skip() { finishPrintJob('skipped', 'Skipped at main POS'); },
    fail() { finishPrintJob('failed', 'Marked failed at main POS'); },
  };

  // ======================================================================
  // Conflicting queued actions dialog
  // ======================================================================
  function showConflicts(conflicts) {
    if (!conflicts || !conflicts.length) return;
    modal.open(`
      <div class="modal-head"><h3>⚠️ Sync conflicts</h3></div>
      <div class="modal-body">
        <p class="confirm-text">These actions were made while a tablet was offline and could not be applied exactly. The screens have been refreshed with the latest bills — please review and redo anything that is missing.</p>
        <div class="conflict-list">
          ${conflicts.map((c) => `<div class="conflict-row"><b>${esc(c.label)}${c.order_no ? ` · #${esc(c.order_no)}` : ''}</b><span>${esc(c.message)}</span></div>`).join('')}
        </div>
      </div>
      <div class="modal-foot"><button class="btn btn-primary" onclick="Cafe.modal.close()">OK — I'll review the bills</button></div>`, { modalClass: 'modal-conflict' });
  }

  // ======================================================================
  // REPORTS
  // ======================================================================
  ui.reports = ui.reports || { date: todayStr(), data: null, daily: [], sales: [], loading: false, error: '', loadedKey: '', live: false };

  function ensureReports(force) {
    const r = ui.reports;
    const key = r.date + (r.live ? '|live' : '');
    if (!force && (r.loading || r.loadedKey === key)) return;
    r.loading = true; r.error = '';
    const from = addDays(r.date, -6);
    Promise.all([
      api.rawRequest('GET', `/api/reports/x?date=${encodeURIComponent(r.date)}${r.live ? '&live=1' : ''}`),
      api.rawRequest('GET', `/api/reports/daily?from=${from}&to=${encodeURIComponent(r.date)}`),
      api.rawRequest('GET', `/api/reports/sales?date=${encodeURIComponent(r.date)}`),
    ]).then(([x, daily, sales]) => {
      r.loading = false;
      if (!x.ok) { r.error = (x.data && x.data.message) || 'Could not load the report'; r.loadedKey = key; Cafe.render(); return; }
      r.data = x.data;
      r.daily = (daily.ok && daily.data.days) || [];
      r.sales = (sales.ok && sales.data.sales) || [];
      r.loadedKey = key;
      Cafe.render();
    }).catch(() => { r.loading = false; r.error = 'No connection to the main POS'; Cafe.render(); });
  }

  function pct(part, whole) { return whole ? Math.round((part / whole) * 100) : 0; }

  function reportsView() {
    const r = ui.reports;
    ensureReports(false);
    const cur = snap().settings.currency || '₱';
    const head = `
      <div class="reports-head">
        <div class="reports-title"><h2>Reports</h2><span class="muted">X / Z readings, sales and exports</span></div>
        <div class="reports-controls">
          <label class="field-inline">Date <input type="date" class="input input-sm" value="${esc(r.date)}" max="${todayStr()}" onchange="Cafe.reports.setDate(this.value)"></label>
          <button class="btn btn-ghost btn-sm" onclick="Cafe.reports.refresh()">⟳ Refresh</button>
          <button class="btn btn-secondary btn-sm" onclick="Cafe.reports.printReport()">🖨️ Print Z</button>
          <button class="btn btn-primary btn-sm" onclick="Cafe.reports.closeDay()">🔒 Close day (Z)</button>
        </div>
      </div>`;
    if (r.loading && !r.data) return `<div class="reports-view">${head}<div class="empty-state big">Loading report…</div></div>`;
    if (r.error) return `<div class="reports-view">${head}<div class="empty-state big">${esc(r.error)}</div></div>`;
    const d = r.data; if (!d) return `<div class="reports-view">${head}</div>`;
    const s = d.summary;
    const stat = (label, value, cls) => `<div class="rep-stat ${cls || ''}"><span>${label}</span><b>${value}</b></div>`;
    const maxHour = Math.max(1, ...d.sales_by_hour.map((h) => h.sales_centavos));
    const hoursBars = d.sales_by_hour.map((h) => `
      <div class="bar-col" title="${String(h.hour).padStart(2, '0')}:00 · ${h.orders} orders · ${money(h.sales_centavos)}">
        <div class="bar" style="height:${Math.max(2, Math.round((h.sales_centavos / maxHour) * 100))}%"></div>
        <small>${String(h.hour).padStart(2, '0')}</small>
      </div>`).join('');

    return `
      <div class="reports-view">
        ${head}
        ${d.archived
          ? `<div class="z-banner">🔒 Z-report closed ${esc(fmtClock(d.closed_at))} by ${esc(d.closed_by)} · archived snapshot for ${esc(d.date)} <button class="link-btn" onclick="Cafe.reports.showLive()">Show live X-reading</button></div>`
          : `<div class="z-banner live">🟢 Live X-reading for ${esc(d.date)} — not yet closed${d.open_orders.count ? ` · ${d.open_orders.count} open bill(s) worth ${money(d.open_orders.total_centavos)} not included` : ''}${r.live ? ' <button class="link-btn" onclick="Cafe.reports.showArchived()">Show archived Z-report</button>' : ''}</div>`}
        <div class="rep-stats">
          ${stat('Net sales', money(s.net_sales_centavos), 'primary')}
          ${stat('Orders', s.orders_count)}
          ${stat('Avg ticket', money(s.avg_ticket_centavos))}
          ${stat('Gross sales', money(s.gross_sales_centavos))}
          ${stat('Discounts', money(s.discounts_centavos))}
          ${stat('Service charge', money(s.service_charge_centavos))}
          ${stat('Tax / VAT', money(s.tax_centavos))}
          ${stat('Collected', money(s.collected_centavos))}
          ${stat('Void items', `${s.void_items_count} · ${money(s.void_items_value_centavos)}`, s.void_items_count ? 'warn' : '')}
          ${stat('Comp items', `${s.comp_items_count} · ${money(s.comp_items_value_centavos)}`, s.comp_items_count ? 'warn' : '')}
          ${stat('Voided bills', `${s.voided_orders_count} · ${money(s.voided_orders_value_centavos)}`, s.voided_orders_count ? 'warn' : '')}
          ${stat('Guests', s.guests)}
        </div>

        <div class="rep-grid">
          <section class="rep-card">
            <h3>💳 Payment breakdown</h3>
            <table class="rep-table"><thead><tr><th>Method</th><th>Txns</th><th class="num">Amount</th><th class="num">Share</th></tr></thead><tbody>
              ${d.payments.map((p) => `<tr><td>${esc(p.label)}</td><td>${p.count}</td><td class="num">${money(p.amount_centavos)}</td><td class="num">${pct(p.amount_centavos, s.collected_centavos)}%</td></tr>`).join('')}
            </tbody></table>
          </section>
          <section class="rep-card">
            <h3>🥤 Order types</h3>
            <table class="rep-table"><thead><tr><th>Type</th><th>Orders</th><th class="num">Sales</th><th class="num">Share</th></tr></thead><tbody>
              ${['dine_in', 'takeaway'].map((k) => `<tr><td>${k === 'dine_in' ? 'Dine-in' : 'Takeaway'}</td><td>${d.order_types[k].orders}</td><td class="num">${money(d.order_types[k].sales_centavos)}</td><td class="num">${pct(d.order_types[k].sales_centavos, s.net_sales_centavos)}%</td></tr>`).join('')}
            </tbody></table>
            <h3 style="margin-top:16px">🕒 Sales by hour</h3>
            <div class="hour-bars">${hoursBars}</div>
          </section>
          <section class="rep-card span-2">
            <h3>🏆 Top-selling drinks & items</h3>
            ${d.top_items.length ? `<table class="rep-table"><thead><tr><th>#</th><th>Item</th><th>Category</th><th class="num">Qty</th><th class="num">Sales</th></tr></thead><tbody>
              ${d.top_items.slice(0, 15).map((t, i) => `<tr><td>${i + 1}</td><td>${esc(t.name)}</td><td>${esc(t.category)}</td><td class="num">${t.qty}</td><td class="num">${money(t.sales_centavos)}</td></tr>`).join('')}
            </tbody></table>` : '<div class="empty-state small">No paid items for this date yet.</div>'}
          </section>
          <section class="rep-card">
            <h3>✨ Top modifiers</h3>
            ${d.top_modifiers.length ? `<table class="rep-table"><thead><tr><th>Modifier</th><th>Group</th><th class="num">Qty</th><th class="num">Extra</th></tr></thead><tbody>
              ${d.top_modifiers.slice(0, 12).map((m) => `<tr><td>${esc(m.name)}</td><td>${esc(m.group)}</td><td class="num">${m.qty}</td><td class="num">${money(m.revenue_centavos)}</td></tr>`).join('')}
            </tbody></table>` : '<div class="empty-state small">No modifiers sold yet.</div>'}
          </section>
          <section class="rep-card">
            <h3>📊 Sales by category</h3>
            ${d.categories.length ? `<table class="rep-table"><thead><tr><th>Category</th><th class="num">Qty</th><th class="num">Sales</th></tr></thead><tbody>
              ${d.categories.map((c) => `<tr><td>${esc(c.category)}</td><td class="num">${c.qty}</td><td class="num">${money(c.sales_centavos)}</td></tr>`).join('')}
            </tbody></table>` : '<div class="empty-state small">Nothing sold yet.</div>'}
          </section>
          <section class="rep-card span-2">
            <h3>🚫 Void / comp log</h3>
            ${d.void_log.length ? `<table class="rep-table"><thead><tr><th>Time</th><th>By</th><th>Action</th><th>Item</th><th class="num">Value</th><th>Reason</th></tr></thead><tbody>
              ${d.void_log.map((v) => `<tr><td>${esc(fmtClock(v.at))}</td><td>${esc(v.actor)} <small class="muted">(${esc(roleLabel(v.role))})</small></td><td>${v.action === 'order_voided' ? 'Bill voided' : v.action === 'item_comped' ? 'Comp' : 'Void'}</td><td>${esc(v.detail.item || v.detail.order_no || '')}</td><td class="num">${money(v.detail.value_centavos || v.detail.subtotal_centavos || 0)}</td><td>${esc(v.detail.reason || '')}${v.detail.approved_by && v.detail.approved_by !== v.actor ? ` <small class="muted">· approved by ${esc(v.detail.approved_by)}</small>` : ''}</td></tr>`).join('')}
            </tbody></table>` : '<div class="empty-state small">No voids or comps on this date. 🎉</div>'}
          </section>
          <section class="rep-card span-2">
            <h3>📤 Exports</h3>
            <div class="export-row">
              <button class="btn btn-secondary btn-sm" onclick="Cafe.reports.export('json','z')">⬇ Report JSON</button>
              <button class="btn btn-secondary btn-sm" onclick="Cafe.reports.export('csv','z')">⬇ Report CSV</button>
              <button class="btn btn-secondary btn-sm" onclick="Cafe.reports.export('csv','sales')">⬇ Sales CSV</button>
              <button class="btn btn-secondary btn-sm" onclick="Cafe.reports.export('csv','items')">⬇ Item sales CSV</button>
            </div>
          </section>
        </div>

        <div class="rep-grid">
          <section class="rep-card span-2">
            <h3>📅 Last 7 days</h3>
            <table class="rep-table"><thead><tr><th>Date</th><th class="num">Orders</th><th class="num">Net sales</th><th class="num">Discounts</th><th class="num">Tax</th><th>Z-report</th><th></th></tr></thead><tbody>
              ${(r.daily || []).map((day) => `<tr><td>${esc(day.date)}</td><td class="num">${day.orders}</td><td class="num">${money(day.net_sales_centavos)}</td><td class="num">${money(day.discounts_centavos)}</td><td class="num">${money(day.tax_centavos)}</td><td>${day.z_closed ? `🔒 Closed ${esc(fmtClock(day.z_closed_at))}` : '<span class="muted">Open</span>'}</td><td><button class="mini-btn" onclick="Cafe.reports.setDate('${day.date}')">View</button></td></tr>`).join('') || '<tr><td colspan="7" class="muted">No sales in the last 7 days.</td></tr>'}
            </tbody></table>
          </section>
          <section class="rep-card span-2">
            <h3>🧾 Bills on ${esc(d.date)}</h3>
            ${(r.sales || []).length ? `<table class="rep-table"><thead><tr><th>Time</th><th>Receipt / Bill</th><th>Where</th><th class="num">Total</th><th>Paid with</th><th>Status</th><th></th></tr></thead><tbody>
              ${r.sales.map((o) => `<tr><td>${esc(fmtClock(o.closed_at || o.opened_at))}</td><td>${esc(o.receipt_no || o.order_no)}</td><td>${o.table_name ? `Table ${esc(o.table_name)}` : 'Takeaway'}</td><td class="num">${money(o.total_centavos)}</td><td>${Object.entries(o.payments_summary || {}).map(([m, a]) => `${esc(METHOD_LABELS[m] || m)} ${money(a)}`).join(' · ') || '—'}</td><td><span class="status-pill st-${o.status}">${o.status}</span></td><td>${o.status === 'closed' ? `<button class="mini-btn" onclick="Cafe.reports.viewReceipt(${o.id})">View receipt</button>` : ''}</td></tr>`).join('')}
            </tbody></table>` : '<div class="empty-state small">No closed or voided bills on this date.</div>'}
          </section>
        </div>
      </div>`;
  }

  function downloadBlob(filename, blob) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename; document.body.appendChild(a); a.click();
    setTimeout(() => { a.remove(); URL.revokeObjectURL(url); }, 500);
  }

  function reportText(d) {
    const s = d.summary; const W = 42;
    const line = (l, r) => String(l).padEnd(W - String(r).length) + String(r);
    const rows = [];
    rows.push('Z-READING / SALES REPORT'.padStart(31));
    rows.push((d.shop.shop_name || '').padStart(31));
    rows.push(`Date: ${d.date}`);
    rows.push(`Generated: ${d.generated_at}`);
    rows.push('-'.repeat(W));
    rows.push(line('Orders', s.orders_count));
    rows.push(line('Guests', s.guests));
    rows.push(line('Gross sales', moneyPlain(s.gross_sales_centavos)));
    rows.push(line('Discounts', '-' + moneyPlain(s.discounts_centavos)));
    rows.push(line('Service charge', moneyPlain(s.service_charge_centavos)));
    rows.push(line('Tax / VAT', moneyPlain(s.tax_centavos)));
    rows.push(line('NET SALES', moneyPlain(s.net_sales_centavos)));
    rows.push(line('Avg ticket', moneyPlain(s.avg_ticket_centavos)));
    rows.push('-'.repeat(W));
    rows.push('PAYMENTS');
    d.payments.filter((p) => p.amount_centavos).forEach((p) => rows.push(line(`  ${p.label} (${p.count})`, moneyPlain(p.amount_centavos))));
    rows.push(line('  Collected', moneyPlain(s.collected_centavos)));
    rows.push('-'.repeat(W));
    rows.push(`Voids: ${s.void_items_count} item(s), ${moneyPlain(s.void_items_value_centavos)}`);
    rows.push(`Comps: ${s.comp_items_count} item(s), ${moneyPlain(s.comp_items_value_centavos)}`);
    rows.push(`Voided bills: ${s.voided_orders_count}`);
    rows.push('-'.repeat(W));
    rows.push('TOP ITEMS');
    d.top_items.slice(0, 10).forEach((t) => rows.push(line(`  ${t.qty} x ${t.name}`, moneyPlain(t.sales_centavos))));
    rows.push('-'.repeat(W));
    rows.push('TOP MODIFIERS');
    d.top_modifiers.slice(0, 8).forEach((m) => rows.push(line(`  ${m.qty} x ${m.name}`, moneyPlain(m.revenue_centavos))));
    rows.push('-'.repeat(W));
    rows.push(`Printed by: ${(api.state.staff && api.state.staff.staff.name) || ''}`);
    rows.push(' '.repeat(10) + 'END OF REPORT');
    return rows.join('\n') + '\n';
  }

  const reports = {
    ensure: ensureReports,
    setDate(date) { if (!date) return; ui.reports.date = date; ui.reports.live = false; ui.reports.loadedKey = ''; ui.reports.data = null; ui.reports.loading = false; Cafe.render(); },
    refresh() { ui.reports.loadedKey = ''; ui.reports.data = null; ui.reports.loading = false; ensureReports(true); Cafe.render(); },
    showLive() { ui.reports.live = true; ui.reports.loadedKey = ''; ui.reports.data = null; ui.reports.loading = false; ensureReports(true); Cafe.render(); },
    showArchived() { ui.reports.live = false; ui.reports.loadedKey = ''; ui.reports.data = null; ui.reports.loading = false; ensureReports(true); Cafe.render(); },
    async export(format, type) {
      const date = ui.reports.date;
      try {
        const headers = {};
        if (api.state.conn && api.state.conn.deviceToken) headers['X-Device-Token'] = api.state.conn.deviceToken;
        if (api.state.staff && api.state.staff.token) headers['X-Staff-Token'] = api.state.staff.token;
        const resp = await fetch(api.apiUrl(`/api/reports/export?date=${date}&format=${format}&type=${type}`), { headers });
        if (!resp.ok) { let msg = 'Export failed'; try { msg = (await resp.json()).message || msg; } catch (e) { /* ignore */ } throw new Error(msg); }
        const blob = await resp.blob();
        const cd = resp.headers.get('Content-Disposition') || '';
        const m = cd.match(/filename="?([^"]+)"?/);
        downloadBlob(m ? m[1] : `cafepos_${type}_${date}.${format}`, blob);
        toast('Download ready', 'success', 1600);
      } catch (e) { toast(e.message || 'Export failed', 'error'); }
    },
    async closeDay() {
      const d = ui.reports.data; if (!d) return;
      const warn = d.open_orders.count ? `<br><br>⚠️ <b>${d.open_orders.count} bill(s)</b> worth ${money(d.open_orders.total_centavos)} are still open and will <b>not</b> be included in this Z-report.` : '';
      const ok = await confirmDialog({
        title: `Close day (Z-report) for ${d.date}?`,
        message: `This archives the Z-reading: <b>${d.summary.orders_count} orders</b>, net sales <b>${money(d.summary.net_sales_centavos)}</b>.${warn}<br><br>You can still record more sales after closing, but the archived Z snapshot will not change.`,
        okLabel: 'Close day & archive Z', danger: true,
      });
      if (!ok) return;
      try {
        const resp = await api.rawRequest('POST', '/api/reports/z', { date: d.date });
        if (!resp.ok) throw new Error((resp.data && resp.data.message) || 'Close day failed');
        toast(`Z-report archived for ${d.date}`, 'success', 2600);
        ui.reports.live = false;
        reports.refresh();
      } catch (e) { toast(e.message, 'error'); }
    },
    printReport() {
      const d = ui.reports.data; if (!d) return;
      Cafe.printText(reportText(d));
    },
    async viewReceipt(orderId) {
      try {
        const resp = await api.rawRequest('GET', `/api/orders/${orderId}/receipt`);
        if (!resp.ok) throw new Error((resp.data && resp.data.message) || 'Receipt not found');
        modal.open(`
          <div class="modal-head"><h3>🧾 ${esc(resp.data.receipt_no || 'Receipt')}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
          <div class="modal-body"><pre class="receipt-pre">${esc(resp.data.receipt_text || '')}</pre></div>
          <div class="modal-foot"><button class="btn btn-secondary" onclick="Cafe.printText(${JSON.stringify(resp.data.receipt_text || '')})">🖨️ Print copy</button>
            <button class="btn btn-primary" onclick="Cafe.modal.close()">Close</button></div>`, { modalClass: 'modal-receipt' });
      } catch (e) { toast(e.message, 'error'); }
    },
  };

  // ======================================================================
  // ADMIN
  // ======================================================================
  ui.admin = ui.admin || { tab: 'menu', loadedTab: null, loading: false, menu: null, tables: null, staff: null, devices: null, settings: null, audit: null, menuView: 'products', error: '' };

  function adminTabs() {
    const tabs = [];
    if (api.can('menu')) tabs.push(['menu', '🍽️ Menu & modifiers']);
    if (api.can('tables')) tabs.push(['tables', '🪑 Tables']);
    if (api.can('staff')) tabs.push(['staff', '👥 Staff']);
    if (api.can('devices')) tabs.push(['devices', '📱 Devices & pairing']);
    if (api.can('settings')) tabs.push(['shop', '🏪 Shop & printers']);
    if (api.can('settings')) tabs.push(['remote', '📺 Display & remote']);
    if (api.can('settings')) tabs.push(['backup', '💾 Backup']);
    if (api.can('settings')) tabs.push(['updates', '🔄 Updates']);
    if (api.can('settings')) tabs.push(['telegram', '🔔 Telegram']);
    if (api.can('reports')) tabs.push(['audit', '📜 Audit log']);
    return tabs;
  }

  async function loadAdminTab(force) {
    const a = ui.admin; const tab = a.tab;
    if (!force && (a.loading || a.loadedTab === tab)) return;
    a.loading = true; a.error = '';
    try {
      if (tab === 'menu') {
        const r = await api.rawRequest('GET', '/api/admin/menu');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.menu = r.data;
      } else if (tab === 'tables') {
        const r = await api.rawRequest('GET', '/api/admin/tables');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.tables = r.data.tables;
      } else if (tab === 'staff') {
        const r = await api.rawRequest('GET', '/api/admin/staff');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.staff = r.data.staff;
      } else if (tab === 'devices') {
        const r = await api.rawRequest('GET', '/api/devices');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.devices = r.data.devices;
      } else if (tab === 'shop') {
        const r = await api.rawRequest('GET', '/api/admin/settings');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.settings = r.data;
      } else if (tab === 'audit') {
        const r = await api.rawRequest('GET', '/api/audit?limit=200');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.audit = r.data.entries;
      } else if (tab === 'remote') {
        const [s, info] = await Promise.all([api.rawRequest('GET', '/api/admin/settings'), api.rawRequest('GET', '/api/info')]);
        if (!s.ok) throw new Error((s.data && s.data.message) || 'Could not load');
        a.settings = s.data; a.info = info.ok ? info.data : null;
      } else if (tab === 'backup') {
        const r = await api.rawRequest('GET', '/api/admin/backups');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.backups = r.data;
      } else if (tab === 'updates') {
        const [chk, st] = await Promise.all([api.rawRequest('GET', '/api/updates/check'), api.rawRequest('GET', '/api/updates/status')]);
        if (!chk.ok) throw new Error((chk.data && chk.data.message) || 'Could not check for updates');
        a.update = chk.data; a.updateStatus = st.ok ? st.data : null;
      } else if (tab === 'telegram') {
        const r = await api.rawRequest('GET', '/api/admin/notifications');
        if (!r.ok) throw new Error((r.data && r.data.message) || 'Could not load');
        a.telegram = r.data;
      } else {
        a.loading = false; return;
      }
      a.loadedTab = tab;
    } catch (e) {
      a.error = e.message || 'No connection to the main POS';
      a.loadedTab = tab;
    } finally {
      a.loading = false;
      Cafe.render();
    }
  }

  async function adminReload() {
    const a = ui.admin; a.loadedTab = null; a.loading = false;
    loadAdminTab(true);
    try {
      const resp = await api.rawRequest('GET', '/api/state');
      if (resp.ok && resp.data) { api.state.snapshot = resp.data; Cafe.render(); }
    } catch (e) { /* ignore */ }
  }

  function adminView() {
    const a = ui.admin;
    const tabs = adminTabs();
    if (!tabs.some(([k]) => k === a.tab)) a.tab = tabs.length ? tabs[0][0] : 'menu';
    loadAdminTab(false);
    let body = '';
    const loaded = { menu: a.menu, tables: a.tables, staff: a.staff, devices: a.devices, shop: a.settings, remote: a.settings, backup: a.backups, updates: a.update, telegram: a.telegram, audit: a.audit }[a.tab];
    if (a.loading && !loaded) {
      body = '<div class="empty-state big">Loading…</div>';
    } else if (a.error) {
      body = `<div class="empty-state big">${esc(a.error)}</div>`;
    } else if (a.tab === 'menu') body = adminMenuHtml(a.menu);
    else if (a.tab === 'tables') body = adminTablesHtml(a.tables || []);
    else if (a.tab === 'staff') body = adminStaffHtml(a.staff || []);
    else if (a.tab === 'devices') body = adminDevicesHtml(a.devices || []);
    else if (a.tab === 'shop') body = adminShopHtml(a.settings);
    else if (a.tab === 'remote') body = adminRemoteHtml(a.settings, a.info);
    else if (a.tab === 'backup') body = adminBackupHtml(a.backups);
    else if (a.tab === 'updates') body = adminUpdatesHtml(a.update, a.updateStatus);
    else if (a.tab === 'telegram') body = adminTelegramHtml(a.telegram);
    else if (a.tab === 'audit') body = adminAuditHtml(a.audit || []);
    return `
      <div class="admin-view">
        <div class="admin-tabs">${tabs.map(([k, label]) => `<button class="chip ${a.tab === k ? 'active' : ''}" onclick="Cafe.admin.setTab('${k}')">${label}</button>`).join('')}</div>
        ${body}
        <div class="admin-footer">${Cafe.about ? Cafe.about.footerHtml() : ''}</div>
      </div>`;
  }

  // ------------------------------------------------- new admin tabs: remote / backup / updates / telegram
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  }

  async function authDownload(path, fallbackName) {
    try {
      const headers = {};
      if (api.state.conn && api.state.conn.deviceToken) headers['X-Device-Token'] = api.state.conn.deviceToken;
      if (api.state.staff && api.state.staff.token) headers['X-Staff-Token'] = api.state.staff.token;
      const resp = await fetch(api.apiUrl(path), { headers });
      if (!resp.ok) {
        let msg = `Download failed (${resp.status})`;
        try { msg = (await resp.json()).message || msg; } catch (e) { /* ignore */ }
        throw new Error(msg);
      }
      const blob = await resp.blob();
      const cd = resp.headers.get('Content-Disposition') || '';
      const m = cd.match(/filename="?([^"]+)"?/);
      downloadBlob(m ? m[1] : (fallbackName || 'download.bin'), blob);
      return true;
    } catch (e) { toast(e.message || 'Download failed', 'error', 3500); return false; }
  }

  function displayLink(settings, info) {
    const st = settings || {};
    const path = (st.display && st.display.url_path) || '/display';
    let base = '';
    if (info && Array.isArray(info.lan_urls)) {
      base = info.lan_urls.find((u) => !/127\.0\.0\.1|localhost/.test(u)) || info.lan_urls[0] || '';
    }
    if (!base) base = location.origin;
    return base.replace(/\/+$/, '') + path;
  }

  function adminRemoteHtml(s, info) {
    if (!s) return '';
    const d = s.display || {}; const v = s.vnc || {};
    const link = displayLink(s, info);
    return `
      <div class="rep-grid">
        <section class="rep-card span-2">
          <h3>📺 Customer display (second screen)</h3>
          <p class="admin-note" style="margin-top:0">Show customers their order live on a second monitor, TV or tablet browser. When staff open a bill or start checkout, the bill (items, modifiers, running total) appears automatically; after payment it shows a thank-you screen with the change due.</p>
          <label class="check-row" style="margin-top:8px"><input type="checkbox" id="set-customer_display_enabled" ${d.enabled ? 'checked' : ''}> Enable customer display</label>
          <div class="display-url-box">
            <code id="disp-url">${esc(link)}</code>
            <button class="btn btn-secondary btn-sm" type="button" onclick="Cafe.admin.copyDisplayUrl()">📋 Copy link</button>
            <a class="btn btn-ghost btn-sm" href="${esc(d.url_path || '/display')}" target="_blank" rel="noopener">Open on this device</a>
            ${d.enabled ? `<button class="btn btn-ghost btn-sm" type="button" onclick="Cafe.admin.rotateDisplayKey()">🔄 New link</button>` : ''}
          </div>
          <div class="settings-grid" style="margin-top:6px">
            <div class="span-2"><label class="field-label" for="set-display_welcome_text">Welcome screen text (when idle)</label><input class="input" id="set-display_welcome_text" maxlength="200" value="${esc(d.welcome_text || '')}"></div>
            <div class="span-2"><label class="field-label" for="set-display_thankyou_text">Thank-you text (after payment)</label><input class="input" id="set-display_thankyou_text" maxlength="200" value="${esc(d.thankyou_text || '')}"></div>
            <div><label class="field-label" for="set-display_thanks_seconds">Thank-you screen duration (seconds)</label><input class="input" id="set-display_thanks_seconds" type="number" min="3" max="120" value="${d.thanks_seconds || 15}"></div>
          </div>
          <div class="admin-toolbar" style="margin-top:12px"><button class="btn btn-primary" type="button" onclick="Cafe.admin.saveDisplaySettings()">💾 Save customer display</button></div>
          <p class="admin-note">Tip: on the display device open the link in fullscreen (F11). The link contains a secret key — anyone on the shop Wi-Fi with the link sees only the current bill; use “New link” to revoke it.</p>
        </section>

        <section class="rep-card span-2">
          <h3>🖥️ Remote screen (VNC over LAN)</h3>
          <p class="admin-note" style="margin-top:0">Control this main POS computer from any browser on the shop Wi-Fi. CafePOS connects to a VNC server running on this PC (for example <b>TightVNC</b> or <b>UltraVNC</b> on Windows, set to allow loopback connections, default port 5900; or macOS Screen Sharing). Only an <b>Admin</b> or <b>Manager</b> PIN can open the remote screen at <code>/vnc</code>.</p>
          <label class="check-row" style="margin-top:8px"><input type="checkbox" id="set-vnc_enabled" ${v.enabled ? 'checked' : ''}> Enable remote screen (VNC) access</label>
          <div class="settings-grid" style="margin-top:6px">
            <div><label class="field-label" for="set-vnc_host">VNC server host</label><input class="input" id="set-vnc_host" maxlength="120" value="${esc(v.host || '127.0.0.1')}" placeholder="127.0.0.1"></div>
            <div><label class="field-label" for="set-vnc_port">VNC port</label><input class="input" id="set-vnc_port" type="number" min="1" max="65535" value="${v.port || 5900}"></div>
          </div>
          <div class="admin-toolbar" style="margin-top:12px">
            <button class="btn btn-primary" type="button" onclick="Cafe.admin.saveVncSettings()">💾 Save remote screen settings</button>
            <button class="btn btn-secondary" type="button" onclick="Cafe.admin.testVnc()">🔌 Test VNC connection</button>
            <a class="btn btn-ghost" href="/vnc" target="_blank" rel="noopener">Open remote screen page →</a>
          </div>
          <div id="vnc-test-result" class="admin-note" style="margin-top:4px"></div>
        </section>
      </div>`;
  }

  function adminBackupHtml(b) {
    if (!b) return '';
    const rows = (b.backups || []).map((x) => `<tr>
        <td><b>${esc(x.name)}</b></td><td>${esc(x.created_at || '')}</td><td class="num">${fmtBytes(x.size_bytes)}</td>
        <td class="row-actions"><button class="mini-btn" type="button" onclick="Cafe.admin.downloadBackup('${esc(x.name)}')">⬇ Download</button></td></tr>`).join('');
    return `
      <div class="rep-grid">
        <section class="rep-card span-2">
          <h3>💾 Automatic database backup</h3>
          <p class="admin-note" style="margin-top:0">CafePOS makes a consistent snapshot of the database on a schedule (safe while the shop is open). Old backups are pruned automatically. Backups live in <code>${esc(b.dir || '')}</code> — download a copy regularly to a USB drive or cloud folder to protect against disk failure.</p>
          <label class="check-row" style="margin-top:8px"><input type="checkbox" id="set-backup_enabled" ${b.enabled ? 'checked' : ''}> Automatic backups enabled</label>
          <div class="settings-grid" style="margin-top:6px">
            <div><label class="field-label" for="set-backup_interval_minutes">Backup every (minutes)</label><input class="input" id="set-backup_interval_minutes" type="number" min="1" max="1440" value="${b.interval_minutes}"></div>
            <div><label class="field-label" for="set-backup_keep">Keep newest backups</label><input class="input" id="set-backup_keep" type="number" min="1" max="100" value="${b.keep}"></div>
          </div>
          <div class="admin-toolbar" style="margin-top:12px">
            <button class="btn btn-primary" type="button" onclick="Cafe.admin.saveBackupSettings()">💾 Save backup settings</button>
            <button class="btn btn-secondary" type="button" onclick="Cafe.admin.backupNow()">💾 Back up now</button>
          </div>
          <div class="admin-note">Last backup: ${b.last_backup_at ? `<b>${esc(b.last_backup_at)}</b> (${esc(b.last_backup_file || '')})` : '<b>never yet</b>'} · ${(b.backups || []).length} backup(s) stored</div>
        </section>
        <section class="rep-card span-2">
          <h3>📦 Stored backups</h3>
          ${rows ? `<div class="table-wrap"><table class="admin-table"><thead><tr><th>File</th><th>Created</th><th class="num">Size</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : '<div class="empty-state small">No backups yet — press “Back up now” or wait for the automatic schedule.</div>'}
          <p class="admin-note">To restore: stop CafePOS, copy the chosen backup file over <code>cafepos.db</code> in the data folder (remove <code>cafepos.db-wal</code> / <code>-shm</code> if present), then start CafePOS again.</p>
        </section>
      </div>`;
  }

  function adminUpdatesHtml(up, st) {
    up = up || {}; st = st || {};
    const current = up.current || (st && st.current) || '';
    const dl = st.download || {};
    const canInstall = !!st.can_auto_install;
    let statusCard = '';
    if (up.error) {
      statusCard = `<div class="update-card err"><b>⚠️ ${esc(up.error)}</b><div class="muted">Check the internet connection on the main POS and that the repository name is correct (currently ${esc(up.repo || '')}). You can still download updates manually from GitHub.</div></div>`;
    } else if (up.latest) {
      const avail = !!up.update_available;
      statusCard = `<div class="update-card ${avail ? 'avail' : 'ok'}">
          <div class="update-card-head"><div><b>${avail ? `🎉 Update available: v${esc(up.latest)}` : `✅ You're up to date (v${esc(up.current)})`}</b>
            <div class="muted">Latest release checked ${esc(up.checked_at || '')}${up.cached ? ' (cached)' : ''} · published ${esc((up.published_at || '').slice(0, 10))}</div></div>
            ${up.html_url ? `<a class="btn btn-ghost btn-sm" href="${esc(up.html_url)}" target="_blank" rel="noopener">Open on GitHub ↗</a>` : ''}</div>
          ${avail && up.notes ? `<pre class="update-notes">${esc(up.notes)}</pre>` : ''}
          ${avail ? `<div class="admin-toolbar" style="margin-top:10px">
              ${canInstall ? `<button class="btn btn-primary" type="button" onclick="Cafe.admin.installUpdate()">⬇️ Download &amp; install v${esc(up.latest)}</button>` : `<span class="muted">Automatic install works in the packaged Windows app (CafePOS.exe). Here you can download the release files:</span>`}
            </div>` : ''}
          ${(up.assets || []).length ? `<div class="table-wrap" style="margin-top:10px"><table class="admin-table"><thead><tr><th>Release file</th><th class="num">Size</th><th></th></tr></thead><tbody>
              ${up.assets.map((a) => `<tr><td><b>${esc(a.name)}</b></td><td class="num">${fmtBytes(a.size)}</td><td class="row-actions"><button class="mini-btn" type="button" onclick="Cafe.admin.downloadUpdate('${esc(a.name)}')">⬇ Download</button></td></tr>`).join('')}
            </tbody></table></div>` : ''}
        </div>`;
    }
    if (dl.status && dl.status !== 'idle') {
      const cls = dl.status === 'error' ? 'err' : dl.status === 'done' ? 'ok' : '';
      statusCard += `<div class="update-card ${cls}"><b>${dl.status === 'done' ? `✅ Downloaded ${esc(dl.asset)} (${fmtBytes(dl.done_bytes)})` : dl.status === 'error' ? `❌ Download failed: ${esc(dl.error || '')}` : `⏳ Downloading ${esc(dl.asset)}… ${fmtBytes(dl.done_bytes)} / ${fmtBytes(dl.total_bytes)}`}</b>
        <div class="muted">Files are saved in the data folder under <code>updates/</code>.</div></div>`;
    }
    if (Cafe.ui && ui.admin && ui.admin.updateMsg) {
      statusCard += `<div class="update-card ok"><b>🔄 ${esc(ui.admin.updateMsg)}</b><div class="muted">This page will reconnect automatically once the new version is running.</div></div>`;
    }
    return `
      <div class="rep-grid">
        <section class="rep-card span-2">
          <h3>🔄 Push updates from GitHub</h3>
          <p class="admin-note" style="margin-top:0">CafePOS checks the GitHub Releases of <b>${esc(up.repo || '')}</b> for a newer version. If one is available, the packaged Windows app can download it, close, swap its program files and restart — your database, menu and settings are kept. Tablets: install the new <code>CafePOS-Tablet-vX.Y.Z.apk</code> from the same release page.</p>
          <div class="update-version-row">
            <span class="pill info">Current version v${esc(current)}</span>
            <button class="btn btn-secondary btn-sm" type="button" onclick="Cafe.admin.checkUpdates(true)">⟳ Check for updates now</button>
            ${up.repo ? `<a class="btn btn-ghost btn-sm" href="https://github.com/${esc(up.repo)}/releases" target="_blank" rel="noopener">All releases on GitHub ↗</a>` : ''}
          </div>
          ${statusCard || '<div class="empty-state small">Press “Check for updates now” to look for a new version.</div>'}
        </section>
      </div>`;
  }

  function adminTelegramHtml(data) {
    if (!data) return '';
    const t = data.telegram || {}; const queue = data.queue || [];
    const rows = queue.map((q) => `<tr>
        <td><small>${esc((q.created_at || '').slice(5, 16))}</small></td>
        <td><span class="pill ${q.kind === 'sale' ? 'ok' : q.kind === 'void' ? 'warn' : 'info'}">${esc(q.kind)}</span></td>
        <td><span class="pill ${q.status === 'sent' ? 'ok' : q.status === 'failed' ? 'warn' : 'off'}">${esc(q.status)}</span>${q.attempts ? ` <small class="muted">×${q.attempts}</small>` : ''}</td>
        <td><small>${esc((q.text || '').replace(/\n/g, ' · ').slice(0, 140))}${q.last_error ? `<br><span class="tg-error">${esc(q.last_error)}</span>` : ''}</small></td></tr>`).join('');
    return `
      <div class="rep-grid">
        <section class="rep-card span-2">
          <h3>🔔 Telegram bot notifications</h3>
          <p class="admin-note" style="margin-top:0">Get a Telegram message for every <b>new order</b>, every <b>completed sale</b> and every <b>void/comp</b> — on your phone, wherever you are. Messages are queued offline and sent automatically with retries when the internet is available.
          <br>Setup: in Telegram talk to <b>@BotFather</b> → <code>/newbot</code> → copy the bot token. Send any message to your new bot (or add it to a group), then find your numeric <b>chat id</b> (e.g. via @userinfobot or <code>getUpdates</code>). Paste both below and press “Send test message”.</p>
          <label class="check-row" style="margin-top:8px"><input type="checkbox" id="tg-enabled" ${t.enabled ? 'checked' : ''}> Enable Telegram notifications</label>
          <div class="settings-grid" style="margin-top:6px">
            <div><label class="field-label" for="tg-token">Bot token ${t.has_token ? `<small class="muted">(saved ${esc(t.token_hint || '')} — leave blank to keep)</small>` : ''}</label>
              <input class="input" id="tg-token" type="password" autocomplete="off" placeholder="${t.has_token ? '•••••••• (saved — type to replace)' : '123456789:AA…'}">
            </div>
            <div><label class="field-label" for="tg-chat">Chat ID <small class="muted">(user, group or channel e.g. -1001234567890)</small></label><input class="input" id="tg-chat" maxlength="64" value="${esc(t.chat_id || '')}" placeholder="-1001234567890"></div>
          </div>
          <div class="tg-events">
            <label class="check-row"><input type="checkbox" id="tg-on_order" ${t.on_order ? 'checked' : ''}> 🧾 New order opened</label>
            <label class="check-row"><input type="checkbox" id="tg-on_sale" ${t.on_sale ? 'checked' : ''}> ✅ Sale completed (with items, total, payment, change)</label>
            <label class="check-row"><input type="checkbox" id="tg-on_void" ${t.on_void ? 'checked' : ''}> ⚠️ Void / comp item or voided bill</label>
          </div>
          <details class="tg-advanced"><summary>Advanced: Telegram API base URL</summary>
            <label class="field-label" for="tg-api">API base (default https://api.telegram.org)</label>
            <input class="input" id="tg-api" value="${esc(t.api_base || 'https://api.telegram.org')}">
          </details>
          <div class="admin-toolbar" style="margin-top:12px">
            <button class="btn btn-primary" type="button" onclick="Cafe.admin.saveTelegram()">💾 Save Telegram settings</button>
            <button class="btn btn-secondary" type="button" onclick="Cafe.admin.testTelegram()">📨 Send test message</button>
            ${t.has_token ? `<button class="btn btn-ghost" type="button" onclick="Cafe.admin.clearTelegramToken()">Remove token</button>` : ''}
          </div>
        </section>
        <section class="rep-card span-2">
          <h3>📨 Recent notifications</h3>
          ${rows ? `<div class="table-wrap"><table class="admin-table"><thead><tr><th>When</th><th>Type</th><th>Status</th><th>Message</th></tr></thead><tbody>${rows}</tbody></table></div>` : '<div class="empty-state small">Nothing queued yet. New orders and sales will show up here as soon as notifications are enabled.</div>'}
        </section>
      </div>`;
  }

  // ---------------------------------------------------------------- menu admin
  function adminMenuHtml(menu) {
    if (!menu) return '';
    const a = ui.admin; const view = a.menuView || 'products';
    const catName = {}; menu.categories.forEach((c) => { catName[c.id] = c.name; });
    const groupName = {}; menu.modifier_groups.forEach((g) => { groupName[g.id] = g.name; });
    let inner = '';
    if (view === 'products') {
      inner = `
        <div class="admin-toolbar"><button class="btn btn-primary btn-sm" onclick="Cafe.admin.productModal()">＋ New product</button>
          <span class="muted">${menu.products.filter((p) => p.is_active).length} active of ${menu.products.length} products</span></div>
        <div class="table-wrap"><table class="admin-table">
          <thead><tr><th>Product</th><th>Category</th><th class="num">Price</th><th>Station</th><th>Modifier groups</th><th>Status</th><th></th></tr></thead>
          <tbody>${menu.products.map((p) => `<tr class="${p.is_active ? '' : 'row-dim'}">
            <td><b>${esc(p.name)}</b>${p.description ? `<small>${esc(p.description)}</small>` : ''}</td>
            <td>${esc(catName[p.category_id] || '—')}</td>
            <td class="num">${money(p.price_centavos)}</td>
            <td>${p.station === 'kitchen' ? '🍳 Kitchen' : p.station === 'none' ? '—' : '☕ Bar'}</td>
            <td><small>${(p.modifier_group_ids || []).map((g) => esc(groupName[g] || '?')).join(', ') || '—'}</small></td>
            <td>${p.is_active ? '<span class="pill ok">Active</span>' : '<span class="pill off">Hidden</span>'}</td>
            <td class="row-actions"><button class="mini-btn" onclick="Cafe.admin.productModal(${p.id})">Edit</button>${p.is_active
              ? `<button class="mini-btn danger" onclick="Cafe.admin.deleteProduct(${p.id})">Hide</button>`
              : `<button class="mini-btn" onclick="Cafe.admin.restoreProduct(${p.id})">Restore</button>`}</td>
          </tr>`).join('')}</tbody></table></div>`;
    } else if (view === 'categories') {
      inner = `
        <div class="admin-toolbar"><button class="btn btn-primary btn-sm" onclick="Cafe.admin.categoryModal()">＋ New category</button></div>
        <div class="table-wrap"><table class="admin-table">
          <thead><tr><th>Category</th><th>Station</th><th class="num">Order</th><th>Status</th><th></th></tr></thead>
          <tbody>${menu.categories.map((c) => `<tr class="${c.is_active ? '' : 'row-dim'}"><td><b>${esc(c.name)}</b></td><td>${c.station === 'kitchen' ? '🍳 Kitchen' : c.station === 'none' ? '— none' : '☕ Bar'}</td><td class="num">${c.sort_order}</td><td>${c.is_active ? '<span class="pill ok">Active</span>' : '<span class="pill off">Hidden</span>'}</td>
            <td class="row-actions"><button class="mini-btn" onclick="Cafe.admin.categoryModal(${c.id})">Edit</button><button class="mini-btn danger" onclick="Cafe.admin.deleteCategory(${c.id})">Delete</button></td></tr>`).join('')}</tbody></table></div>`;
    } else {
      inner = `
        <div class="admin-toolbar"><button class="btn btn-primary btn-sm" onclick="Cafe.admin.groupModal()">＋ New modifier group</button>
          <span class="muted">Modifier groups are attached to products (Size, Milk, Syrups…)</span></div>
        <div class="mg-cards">${menu.modifier_groups.map((g) => `<div class="mg-card ${g.is_active ? '' : 'row-dim'}">
          <div class="mg-head"><div><b>${esc(g.name)}</b> <span class="pill ${g.is_required ? 'warn' : 'off'}">${g.selection_type === 'single' ? 'Single' : 'Multi'} · ${g.is_required ? 'Required' : 'Optional'}${g.selection_type === 'multi' ? ` · max ${g.max_select}` : ''}</span>${g.is_active ? '' : ' <span class="pill off">Hidden</span>'}</div>
            <div class="row-actions"><button class="mini-btn" onclick="Cafe.admin.groupModal(${g.id})">Edit</button><button class="mini-btn danger" onclick="Cafe.admin.deleteGroup(${g.id})">Delete</button></div></div>
          <div class="mg-mods">${g.modifiers.map((m) => `<span class="mg-mod ${m.is_active ? '' : 'off'}">${esc(m.name)}${m.price_delta_centavos ? ` <b>${m.price_delta_centavos > 0 ? '+' : '−'}${moneyPlain(Math.abs(m.price_delta_centavos))}</b>` : ''}</span>`).join('') || '<span class="muted">No options yet</span>'}</div>
        </div>`).join('')}</div>`;
    }
    return `
      <div class="sub-tabs">
        <button class="chip ${view === 'products' ? 'active' : ''}" onclick="Cafe.admin.setMenuView('products')">Products</button>
        <button class="chip ${view === 'categories' ? 'active' : ''}" onclick="Cafe.admin.setMenuView('categories')">Categories</button>
        <button class="chip ${view === 'groups' ? 'active' : ''}" onclick="Cafe.admin.setMenuView('groups')">Modifier groups</button>
      </div>${inner}`;
  }

  function adminTablesHtml(tables) {
    return `
      <div class="admin-toolbar"><button class="btn btn-primary btn-sm" onclick="Cafe.admin.tableModal()">＋ New table</button><span class="muted">${tables.length} tables · drag-free ordering uses "Order" number</span></div>
      <div class="table-wrap"><table class="admin-table">
        <thead><tr><th>Table</th><th>Zone</th><th class="num">Seats</th><th class="num">Order</th><th>Status</th><th></th></tr></thead>
        <tbody>${tables.map((t) => `<tr class="${t.is_active ? '' : 'row-dim'}"><td><b>${esc(t.name)}</b></td><td>${esc(t.zone)}</td><td class="num">${t.seats}</td><td class="num">${t.sort_order}</td>
          <td>${!t.is_active ? '<span class="pill off">Inactive</span>' : t.active_order_id ? '<span class="pill warn">Occupied</span>' : '<span class="pill ok">Available</span>'}</td>
          <td class="row-actions"><button class="mini-btn" onclick="Cafe.admin.tableModal(${t.id})">Edit</button><button class="mini-btn danger" onclick="Cafe.admin.deleteTable(${t.id})">Delete</button></td></tr>`).join('')}</tbody></table></div>`;
  }

  function adminStaffHtml(staff) {
    return `
      <div class="admin-toolbar"><button class="btn btn-primary btn-sm" onclick="Cafe.admin.staffModal()">＋ New staff</button><span class="muted">Each person signs in with a unique 4–6 digit PIN</span></div>
      <div class="table-wrap"><table class="admin-table">
        <thead><tr><th>Name</th><th>Role</th><th>Status</th><th></th></tr></thead>
        <tbody>${staff.map((s) => `<tr class="${s.is_active ? '' : 'row-dim'}"><td>${roleIcon(s.role)} <b>${esc(s.name)}</b></td><td>${esc(roleLabel(s.role))}${s.role === 'barista' ? ' <small class="muted">(KDS only)</small>' : ''}</td><td>${s.is_active ? '<span class="pill ok">Active</span>' : '<span class="pill off">Inactive</span>'}</td>
          <td class="row-actions"><button class="mini-btn" onclick="Cafe.admin.staffModal(${s.id})">Edit</button><button class="mini-btn danger" onclick="Cafe.admin.deleteStaff(${s.id})">Delete</button></td></tr>`).join('')}</tbody></table></div>
      <p class="admin-note">Roles: <b>Admin/Manager</b> — everything incl. reports, voids, menu, settings. <b>Cashier</b> — take orders, discounts, payments & receipts. <b>Server</b> — open tables and send orders, no payments. <b>Barista</b> — kitchen/bar display only.</p>`;
  }

  function adminDevicesHtml(devices) {
    const pending = devices.filter((d) => !d.is_paired && !d.revoked && d.pairing_code);
    const rows = devices.map((d) => `<tr class="${d.revoked ? 'row-dim' : ''}">
        <td><b>${esc(d.name)}</b>${d.kind === 'main_pos' ? ' <span class="pill info">Host</span>' : ''}<small>${esc(d.model || '')}${d.app_version ? ` · v${esc(d.app_version)}` : ''}</small></td>
        <td>${d.kind === 'kds' ? '📺 KDS display' : d.kind === 'main_pos' ? '🖥️ Main POS' : '📱 Order tablet'}</td>
        <td>${d.revoked ? '<span class="pill off">Revoked</span>' : !d.is_paired ? '<span class="pill warn">Waiting for code</span>' : d.online ? '<span class="pill ok"><span class="conn-dot on"></span> Online</span>' : '<span class="pill off">Offline</span>'}</td>
        <td><small>${d.last_seen_at ? esc(elapsedShort(d.last_seen_at)) + ' ago' : 'never'}${d.last_ip ? ` · ${esc(d.last_ip)}` : ''}</small></td>
        <td class="row-actions">
          <button class="mini-btn" onclick="Cafe.admin.renameDevice(${d.id})">Rename</button>
          ${d.kind !== 'main_pos' && d.is_paired && !d.revoked ? `<button class="mini-btn danger" onclick="Cafe.admin.revokeDevice(${d.id})">Revoke</button>` : ''}
          ${d.kind !== 'main_pos' ? `<button class="mini-btn danger" onclick="Cafe.admin.deleteDevice(${d.id})">Delete</button>` : ''}
        </td></tr>`).join('');
    return `
      <div class="device-pair-grid">
        <div class="rep-card">
          <h3>➕ Add a tablet</h3>
          <p class="admin-note" style="margin-top:0">Generate a one-time code here, then on the tablet open CafePOS → <b>Pair this device</b> → enter the code. The tablet is found automatically on the same Wi-Fi, or type this PC's address shown on the server window.</p>
          <div class="pair-form">
            <div><label class="field-label" for="new-device-name">Device name <small class="muted">(optional — auto Tablet-N)</small></label>
              <input id="new-device-name" class="input" maxlength="40" placeholder="e.g. Tablet-1 or Patio"></div>
            <div><label class="field-label" for="new-device-kind">Device type</label>
              <select id="new-device-kind" class="input"><option value="tablet">📱 Order tablet</option><option value="kds">📺 KDS display (bar/kitchen screen)</option></select></div>
            <button class="btn btn-primary" onclick="Cafe.admin.generateCode()">Generate pairing code</button>
          </div>
          ${pending.length ? `<div class="pending-codes">${pending.map((d) => `<div class="pending-code"><div><span>Pairing code for <b>${esc(d.name)}</b></span><b class="big-code">${esc(d.pairing_code)}</b></div><small>Expires ${esc(fmtClock(d.pairing_expires_at))} · one-time use</small></div>`).join('')}</div>` : ''}
        </div>
        <div class="rep-card">
          <h3>📶 How tablets connect</h3>
          <ol class="admin-steps">
            <li>Both the PC and tablets must be on the <b>same Wi-Fi / router</b>.</li>
            <li>On the Windows PC allow CafePOS through the firewall (Private networks) the first time it starts.</li>
            <li>On the tablet, the app searches for the main POS using UDP broadcast on port <b>47800</b>.</li>
            <li>If auto-discovery is blocked by the router, type the PC's address, e.g. <b>http://192.168.x.x:8090</b>.</li>
            <li>Each paired tablet keeps working for order taking while Wi-Fi is down: actions are queued and synced when it reconnects.</li>
          </ol>
        </div>
      </div>
      <div class="table-wrap"><table class="admin-table">
        <thead><tr><th>Device</th><th>Type</th><th>Status</th><th>Last seen</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function adminShopHtml(s) {
    if (!s) return '';
    const p = s.printers;
    const printerCard = (station, label) => `
      <div class="printer-card">
        <div class="printer-head"><h4>${esc(label)}</h4><button class="btn btn-ghost btn-sm" onclick="Cafe.admin.testPrint('${station}')">🖨️ Test print</button></div>
        <div class="printer-grid">
          <div><label class="field-label">Mode</label>
            <select class="input" id="pr-mode-${station}">
              <option value="browser" ${p[station].mode === 'browser' ? 'selected' : ''}>Browser preview (fallback)</option>
              <option value="network" ${p[station].mode === 'network' ? 'selected' : ''}>Network thermal printer (TCP 9100)</option>
              <option value="windows" ${p[station].mode === 'windows' ? 'selected' : ''}>Windows printer queue (USB)</option>
              <option value="off" ${p[station].mode === 'off' ? 'selected' : ''}>Off</option>
            </select></div>
          <div><label class="field-label">Paper width (chars)</label><input class="input" id="pr-width-${station}" type="number" min="24" max="64" value="${p[station].width}"></div>
          <div><label class="field-label">Printer IP / host</label><input class="input" id="pr-host-${station}" placeholder="192.168.1.50" value="${esc(p[station].host)}"></div>
          <div><label class="field-label">Port</label><input class="input" id="pr-port-${station}" type="number" value="${p[station].port}"></div>
          <div class="span-2"><label class="field-label">Windows printer name <small class="muted">(USB queue, e.g. "POS-80")</small></label><input class="input" id="pr-name-${station}" value="${esc(p[station].printer_name)}"></div>
        </div>
      </div>`;
    return `
      <div class="rep-grid">
        <section class="rep-card span-2">
          <h3>🏪 Shop details</h3>
          <div class="settings-grid">
            <div><label class="field-label">Shop name</label><input class="input" id="set-shop_name" value="${esc(s.shop_name)}"></div>
            <div><label class="field-label">Phone</label><input class="input" id="set-shop_phone" value="${esc(s.shop_phone)}"></div>
            <div class="span-2"><label class="field-label">Address</label><input class="input" id="set-shop_address" value="${esc(s.shop_address)}"></div>
            <div><label class="field-label">TIN</label><input class="input" id="set-shop_tin" value="${esc(s.shop_tin)}"></div>
            <div><label class="field-label">Currency symbol</label><input class="input" id="set-currency" maxlength="4" value="${esc(s.currency)}"></div>
            <div class="span-2"><label class="field-label">Receipt header note</label><input class="input" id="set-receipt_header" value="${esc(s.receipt_header)}"></div>
            <div class="span-2"><label class="field-label">Receipt footer</label><input class="input" id="set-receipt_footer" value="${esc(s.receipt_footer)}"></div>
            <div class="span-2"><label class="field-label">Customer bill footer</label><input class="input" id="set-bill_footer" value="${esc(s.bill_footer)}"></div>
          </div>
          <h3 style="margin-top:18px">🧾 Tax & service charge <small class="muted" style="font-weight:400">— applies to new bills only</small></h3>
          <div class="settings-grid">
            <div><label class="field-label">Tax mode</label>
              <select class="input" id="set-tax_mode">
                <option value="inclusive" ${s.tax_mode === 'inclusive' ? 'selected' : ''}>Inclusive — menu prices already include tax</option>
                <option value="exclusive" ${s.tax_mode === 'exclusive' ? 'selected' : ''}>Exclusive — add tax on top</option>
                <option value="none" ${s.tax_mode === 'none' ? 'selected' : ''}>No tax</option>
              </select></div>
            <div><label class="field-label">Tax / VAT rate (%)</label><input class="input" id="set-tax_rate" type="number" min="0" max="100" step="0.01" value="${s.tax_rate}"></div>
            <div><label class="field-label">Service charge (%)</label><input class="input" id="set-service_charge_rate" type="number" min="0" max="100" step="0.01" value="${s.service_charge_rate}"></div>
          </div>
          <div class="admin-toolbar" style="margin-top:14px"><button class="btn btn-primary" onclick="Cafe.admin.saveShop()">💾 Save shop, tax & printer settings</button></div>
        </section>
        <section class="rep-card span-2">
          <h3>🖨️ Printers</h3>
          <p class="admin-note" style="margin-top:0">The main POS prints directly for <b>Network</b> (raw ESC/POS over TCP) and <b>Windows queue</b> modes. In <b>Browser preview</b> mode jobs appear in a print popup on the main POS for the system print dialog (PDF / any printer fallback).</p>
          <div class="printer-cards">
            ${printerCard('receipt', '🧾 Receipt & customer bill printer')}
            ${printerCard('bar', '☕ Bar ticket printer')}
            ${printerCard('kitchen', '🍳 Kitchen ticket printer')}
          </div>
        </section>
      </div>`;
  }

  function adminAuditHtml(entries) {
    if (!entries.length) return '<div class="empty-state big">No audit entries yet.</div>';
    return `<div class="table-wrap"><table class="admin-table">
      <thead><tr><th>When</th><th>Who</th><th>Device</th><th>Action</th><th>Details</th></tr></thead>
      <tbody>${entries.map((e) => `<tr><td>${esc(e.at)}</td><td>${esc(e.actor)} <small class="muted">${esc(roleLabel(e.role))}</small></td><td>${esc(e.device || '—')}</td><td><span class="pill ${/void|comp|conflict/.test(e.action) ? 'warn' : 'off'}">${esc(e.action)}</span></td><td><small>${esc(JSON.stringify(e.detail || {}))}</small></td></tr>`).join('')}</tbody></table></div>`;
  }

  // ------------------------------------------------------------ admin actions
  function rerenderAdmin() { Cafe.render(); }
  function readVal(id) { const el = document.getElementById(id); return el ? el.value : ''; }
  function readChecked(id) { const el = document.getElementById(id); return !!(el && el.checked); }
  function adminError(msg) { const el = document.getElementById('admin-modal-error'); if (el) el.textContent = msg || ''; else if (msg) toast(msg, 'error'); }

  const admin = {
    reload: adminReload,
    setTab(tab) { ui.admin.tab = tab; ui.admin.error = ''; ui.admin.updateMsg = ''; Cafe.render(); },
    setMenuView(v) { ui.admin.menuView = v; rerenderAdmin(); },

    // ---- customer display + remote screen (VNC)
    async saveDisplaySettings() {
      const body = {
        customer_display_enabled: readChecked('set-customer_display_enabled'),
        display_welcome_text: readVal('set-display_welcome_text'),
        display_thankyou_text: readVal('set-display_thankyou_text'),
        display_thanks_seconds: parseInt(readVal('set-display_thanks_seconds'), 10) || 15,
      };
      try {
        const res = await admin.apiCall('PUT', '/api/admin/settings', body);
        ui.admin.settings = res; ui.admin.loadedTab = ui.admin.tab;
        toast('Customer display settings saved', 'success', 1800);
        Cafe.render();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
    copyDisplayUrl() {
      const el = document.getElementById('disp-url');
      const text = el ? el.textContent : '';
      if (!text) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => toast('Display link copied to clipboard', 'success', 1600)).catch(() => toast(text, 'info', 4500));
      } else { toast(text, 'info', 4500); }
    },
    async rotateDisplayKey() {
      const ok = await confirmDialog({ title: 'Generate a new display link?', message: 'The current customer display link stops working immediately. Update the browser/tablet showing the customer display with the new link.', okLabel: 'Generate new link', danger: true });
      if (!ok) return;
      try {
        await admin.apiCall('POST', '/api/admin/display/rotate-key', {});
        toast('New display link generated', 'success', 1800);
        ui.admin.loadedTab = null;
        await adminReload();
      } catch (e) { toast(e.message, 'error'); }
    },
    async saveVncSettings() {
      const body = { vnc_enabled: readChecked('set-vnc_enabled'), vnc_host: readVal('set-vnc_host').trim(), vnc_port: parseInt(readVal('set-vnc_port'), 10) || 5900 };
      try {
        const res = await admin.apiCall('PUT', '/api/admin/settings', body);
        ui.admin.settings = res; ui.admin.loadedTab = ui.admin.tab;
        toast('Remote screen settings saved', 'success', 1800);
        Cafe.render();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
    async testVnc() {
      const el = document.getElementById('vnc-test-result');
      try {
        const res = await admin.apiCall('POST', '/api/remote/test', { host: readVal('set-vnc_host').trim(), port: parseInt(readVal('set-vnc_port'), 10) || 5900 });
        if (el) el.innerHTML = res.ok
          ? `✅ A VNC server answered at <b>${esc(res.host)}:${res.port}</b>. Save settings, then open the remote screen page.`
          : `❌ Could not reach <b>${esc(res.host)}:${res.port}</b> — ${esc(res.error || 'connection refused')}. Make sure the VNC server is running and allows loopback/LAN connections.`;
        toast(res.ok ? 'VNC server reachable' : 'VNC server not reachable', res.ok ? 'success' : 'error', 2200);
      } catch (e) { toast(e.message, 'error', 3500); }
    },

    // ---- backups
    async saveBackupSettings() {
      const body = { backup_enabled: readChecked('set-backup_enabled'), backup_interval_minutes: parseInt(readVal('set-backup_interval_minutes'), 10) || 60, backup_keep: parseInt(readVal('set-backup_keep'), 10) || 14 };
      try {
        await admin.apiCall('PUT', '/api/admin/settings', body);
        toast('Backup settings saved', 'success', 1800);
        ui.admin.loadedTab = null;
        await adminReload();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
    async backupNow() {
      try {
        const res = await admin.apiCall('POST', '/api/admin/backups', {});
        ui.admin.backups = res; ui.admin.loadedTab = 'backup';
        toast(`Backup created: ${res.created.name} (${fmtBytes(res.created.size_bytes)})`, 'success', 2600);
        Cafe.render();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
    async downloadBackup(name) {
      await authDownload(`/api/admin/backups/${encodeURIComponent(name)}`, name);
    },

    // ---- updates
    async checkUpdates(force) {
      toast('Checking GitHub for updates…', 'info', 1500);
      try {
        const [chk, st] = await Promise.all([
          admin.apiCall('GET', `/api/updates/check?force=${force ? 1 : 0}`),
          admin.apiCall('GET', '/api/updates/status'),
        ]);
        ui.admin.update = chk; ui.admin.updateStatus = st; ui.admin.loadedTab = 'updates'; ui.admin.error = '';
        if (chk.error) toast(chk.error, 'error', 4200);
        else if (chk.update_available) toast(`Update available: v${chk.latest}`, 'success', 2600);
        else toast(`You're on the latest version (v${chk.current})`, 'success', 2200);
      } catch (e) { toast(e.message, 'error', 3500); }
      Cafe.render();
    },
    async downloadUpdate(assetName) {
      try {
        toast(`Downloading ${assetName || 'update'}…`, 'info', 2200);
        const res = await admin.apiCall('POST', '/api/updates/download', assetName ? { asset_name: assetName } : {});
        toast(`Downloaded ${res.asset} (${fmtBytes(res.size_bytes)}) to the updates folder`, 'success', 3200);
        try { ui.admin.updateStatus = await admin.apiCall('GET', '/api/updates/status'); } catch (e) { /* ignore */ }
      } catch (e) { toast(e.message, 'error', 4500); }
      ui.admin.loadedTab = 'updates';
      Cafe.render();
    },
    async installUpdate() {
      const up = ui.admin.update || {};
      const ok = await confirmDialog({
        title: `Install CafePOS v${up.latest || ''}?`,
        message: 'CafePOS will download the update, close itself, replace the program files and start again. Your database, menu and settings are <b>not touched</b>. Tablets are updated separately with the new APK from the release page.',
        okLabel: 'Download & install',
      });
      if (!ok) return;
      try {
        toast('Starting update…', 'info', 2200);
        const res = await admin.apiCall('POST', '/api/updates/install', {});
        ui.admin.updateMsg = res.message || 'Update is being installed — CafePOS will restart in a few seconds.';
        ui.admin.loadedTab = 'updates';
        Cafe.render();
      } catch (e) { toast(e.message, 'error', 5000); }
    },

    // ---- Telegram
    async saveTelegram() {
      const body = {
        telegram_enabled: readChecked('tg-enabled'),
        telegram_chat_id: readVal('tg-chat').trim(),
        telegram_api_base: readVal('tg-api').trim() || 'https://api.telegram.org',
        telegram_on_order: readChecked('tg-on_order'),
        telegram_on_sale: readChecked('tg-on_sale'),
        telegram_on_void: readChecked('tg-on_void'),
      };
      const tok = readVal('tg-token').trim();
      if (tok) body.telegram_bot_token = tok;
      try {
        await admin.apiCall('PUT', '/api/admin/settings', body);
        toast('Telegram settings saved', 'success', 1800);
        ui.admin.loadedTab = null;
        await adminReload();
      } catch (e) { toast(e.message, 'error', 4200); }
    },
    async testTelegram() {
      try {
        toast('Sending test message…', 'info', 1600);
        const res = await admin.apiCall('POST', '/api/admin/notifications/test', {});
        if (res.ok) toast('Test message sent — check your Telegram', 'success', 2800);
        else toast(`Telegram error: ${res.error || 'unknown error'}`, 'error', 4800);
        ui.admin.loadedTab = null;
        await adminReload();
      } catch (e) { toast(e.message, 'error', 4500); }
    },
    async clearTelegramToken() {
      const ok = await confirmDialog({ title: 'Remove the saved bot token?', message: 'Telegram notifications stop working until you paste a bot token again.', okLabel: 'Remove token', danger: true });
      if (!ok) return;
      try {
        await admin.apiCall('PUT', '/api/admin/settings', { telegram_clear_token: true });
        toast('Telegram bot token removed', 'success', 1800);
        ui.admin.loadedTab = null;
        await adminReload();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
    async apiCall(method, path, body, opts = {}) {
      const resp = await api.rawRequest(method, path, body);
      if (!resp.ok) {
        const err = new Error((resp.data && resp.data.message) || `Failed (${resp.status})`);
        err.code = resp.data && resp.data.error; err.status = resp.status;
        throw err;
      }
      return resp.data;
    },

    // ---- menu: products
    productModal(productId) {
      const menu = ui.admin.menu; if (!menu) return;
      const p = productId ? menu.products.find((x) => x.id === productId) : null;
      const cats = menu.categories;
      modal.open(`
        <div class="modal-head"><h3>${p ? 'Edit product' : 'New product'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body form-grid">
          <div class="span-2"><label class="field-label">Name</label><input class="input" id="pf-name" maxlength="80" value="${esc(p ? p.name : '')}"></div>
          <div><label class="field-label">Category</label><select class="input" id="pf-cat"><option value="">— None —</option>${cats.map((c) => `<option value="${c.id}" ${p && p.category_id === c.id ? 'selected' : ''}>${esc(c.name)}${c.is_active ? '' : ' (hidden)'}</option>`).join('')}</select></div>
          <div><label class="field-label">Price (${esc(snap().settings.currency || '₱')})</label><input class="input" id="pf-price" inputmode="decimal" value="${p ? centsToInput(p.price_centavos) : ''}" placeholder="0.00"></div>
          <div><label class="field-label">Prep station</label><select class="input" id="pf-station">${[['bar', '☕ Bar'], ['kitchen', '🍳 Kitchen'], ['none', '— No ticket']].map(([v, l]) => `<option value="${v}" ${(p ? p.station : 'bar') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
          <div><label class="field-label">Sort order</label><input class="input" id="pf-sort" type="number" value="${p ? p.sort_order : 0}"></div>
          <div class="span-2"><label class="field-label">Description</label><input class="input" id="pf-desc" maxlength="240" value="${esc(p ? p.description : '')}"></div>
          <div class="span-2"><label class="check-row"><input type="checkbox" id="pf-active" ${!p || p.is_active ? 'checked' : ''}> Visible on the menu (active)</label></div>
          <div class="span-2"><label class="field-label">Modifier groups offered for this product</label>
            <div class="check-grid">${menu.modifier_groups.map((g) => `<label class="check-row"><input type="checkbox" class="pf-group" value="${g.id}" ${p && (p.modifier_group_ids || []).includes(g.id) ? 'checked' : ''}> ${esc(g.name)} <small class="muted">${g.is_required ? 'required' : 'optional'}</small>${g.is_active ? '' : ' <small class="muted">(hidden)</small>'}</label>`).join('')}</div></div>
          <div class="inline-error span-2" id="admin-modal-error"></div>
        </div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveProduct(${p ? p.id : 0})">Save product</button></div>`, { modalClass: 'modal-wide' });
      setTimeout(() => { const el = document.getElementById('pf-name'); if (el) el.focus(); }, 50);
    },
    async saveProduct(productId) {
      const name = readVal('pf-name').trim();
      if (!name) { adminError('Product name is required'); return; }
      const catVal = readVal('pf-cat');
      const body = {
        name, category_id: catVal ? parseInt(catVal, 10) : null, price_centavos: parseMoney(readVal('pf-price')),
        station: readVal('pf-station'), description: readVal('pf-desc'), sort_order: parseInt(readVal('pf-sort'), 10) || 0,
        is_active: readChecked('pf-active'),
        modifier_group_ids: Array.from(document.querySelectorAll('#modal-root .pf-group:checked')).map((b) => parseInt(b.value, 10)),
      };
      try {
        if (productId) await admin.apiCall('PATCH', `/api/admin/products/${productId}`, body);
        else await admin.apiCall('POST', '/api/admin/products', body);
        modal.close(); toast('Product saved', 'success', 1600); await adminReload();
      } catch (e) { adminError(e.message); }
    },
    async deleteProduct(id) {
      const p = (ui.admin.menu.products || []).find((x) => x.id === id);
      const ok = await confirmDialog({ title: 'Hide product?', message: `“${esc(p ? p.name : '')}” will be hidden from the order screens. Past sales are kept and you can restore it here anytime.`, okLabel: 'Hide product', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/admin/products/${id}`); toast('Product hidden from the menu', 'success', 1600); await adminReload(); } catch (e) { toast(e.message, 'error'); }
    },
    async restoreProduct(id) {
      try { await admin.apiCall('PATCH', `/api/admin/products/${id}`, { is_active: true }); toast('Product restored to the menu', 'success', 1600); await adminReload(); } catch (e) { toast(e.message, 'error'); }
    },

    // ---- menu: categories
    categoryModal(categoryId) {
      const c = categoryId ? (ui.admin.menu.categories || []).find((x) => x.id === categoryId) : null;
      modal.open(`
        <div class="modal-head"><h3>${c ? 'Edit category' : 'New category'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body form-grid">
          <div class="span-2"><label class="field-label">Name</label><input class="input" id="cf-name" maxlength="80" value="${esc(c ? c.name : '')}"></div>
          <div><label class="field-label">Prep station</label><select class="input" id="cf-station">${[['bar', '☕ Bar'], ['kitchen', '🍳 Kitchen'], ['none', '— None']].map(([v, l]) => `<option value="${v}" ${(c ? c.station : 'bar') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
          <div><label class="field-label">Sort order</label><input class="input" id="cf-sort" type="number" value="${c ? c.sort_order : 0}"></div>
          <div class="span-2"><label class="check-row"><input type="checkbox" id="cf-active" ${!c || c.is_active ? 'checked' : ''}> Active</label></div>
          <div class="inline-error span-2" id="admin-modal-error"></div>
        </div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveCategory(${c ? c.id : 0})">Save category</button></div>`);
    },
    async saveCategory(categoryId) {
      const name = readVal('cf-name').trim();
      if (!name) { adminError('Category name is required'); return; }
      const body = { name, station: readVal('cf-station'), sort_order: parseInt(readVal('cf-sort'), 10) || 0, is_active: readChecked('cf-active') };
      try {
        if (categoryId) await admin.apiCall('PATCH', `/api/admin/categories/${categoryId}`, body); else await admin.apiCall('POST', '/api/admin/categories', body);
        modal.close(); toast('Category saved', 'success', 1500); await adminReload();
      } catch (e) { adminError(e.message); }
    },
    async deleteCategory(id) {
      const c = (ui.admin.menu.categories || []).find((x) => x.id === id);
      const ok = await confirmDialog({ title: 'Delete category?', message: `“${esc(c ? c.name : '')}” will be hidden (or deleted if empty). Products in it stay in the database.`, okLabel: 'Delete', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/admin/categories/${id}`); await adminReload(); toast('Category removed', 'success', 1500); } catch (e) { toast(e.message, 'error'); }
    },

    // ---- menu: modifier groups
    groupModal(groupId) {
      const g = groupId ? (ui.admin.menu.modifier_groups || []).find((x) => x.id === groupId) : null;
      const mods = g ? g.modifiers : [{}];
      modal.open(`
        <div class="modal-head"><h3>${g ? 'Edit modifier group' : 'New modifier group'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body form-grid">
          <div class="span-2"><label class="field-label">Group name (shown on the order screen)</label><input class="input" id="gf-name" maxlength="60" value="${esc(g ? g.name : '')}" placeholder="e.g. Size, Milk, Syrups"></div>
          <div><label class="field-label">Selection type</label><select class="input" id="gf-type"><option value="single" ${!g || g.selection_type === 'single' ? 'selected' : ''}>Single — pick one</option><option value="multi" ${g && g.selection_type === 'multi' ? 'selected' : ''}>Multi — pick several</option></select></div>
          <div><label class="field-label">Maximum choices (multi only)</label><input class="input" id="gf-max" type="number" min="1" max="20" value="${g && g.selection_type === 'multi' ? g.max_select : 1}"></div>
          <div><label class="check-row"><input type="checkbox" id="gf-required" ${g && g.is_required ? 'checked' : ''}> Required — staff must choose</label></div>
          <div><label class="check-row"><input type="checkbox" id="gf-active" ${!g || g.is_active ? 'checked' : ''}> Active</label></div>
          <div class="span-2"><label class="field-label">Options <small class="muted">(price change in ${esc(snap().settings.currency || '₱')}; leave 0 for free)</small></label>
            <div id="gf-mods">${mods.map((m) => modRow(m)).join('')}</div>
            <button class="btn btn-ghost btn-sm" onclick="Cafe.admin.addModRow()">＋ Add option</button></div>
          <div class="inline-error span-2" id="admin-modal-error"></div>
        </div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveGroup(${g ? g.id : 0})">Save group</button></div>`, { modalClass: 'modal-wide' });
    },
    addModRow() {
      const wrap = document.getElementById('gf-mods'); if (!wrap) return;
      const div = document.createElement('div'); div.className = 'gf-row'; div.innerHTML = modRowInner({});
      wrap.appendChild(div);
    },
    async saveGroup(groupId) {
      const name = readVal('gf-name').trim();
      if (!name) { adminError('Group name is required'); return; }
      const type = readVal('gf-type');
      const rows = Array.from(document.querySelectorAll('#gf-mods .gf-row'));
      const modifiers = rows.map((row) => ({
        id: row.dataset.id ? parseInt(row.dataset.id, 10) : undefined,
        name: row.querySelector('.gf-m-name').value.trim(),
        price_delta_centavos: parseMoney(row.querySelector('.gf-m-delta').value),
        is_active: row.querySelector('.gf-m-active') ? row.querySelector('.gf-m-active').checked : true,
      })).filter((m) => m.name);
      if (!modifiers.length) { adminError('Add at least one option'); return; }
      const isRequired = readChecked('gf-required');
      const body = {
        name, selection_type: type, is_required: isRequired,
        max_select: type === 'multi' ? Math.max(1, parseInt(readVal('gf-max'), 10) || 1) : 1,
        min_select: type === 'multi' ? (isRequired ? 1 : 0) : (isRequired ? 1 : 0),
        is_active: readChecked('gf-active'), modifiers,
      };
      if (type === 'multi' && isRequired) body.min_select = 1;
      try {
        if (groupId) await admin.apiCall('PATCH', `/api/admin/modifier-groups/${groupId}`, body); else await admin.apiCall('POST', '/api/admin/modifier-groups', body);
        modal.close(); toast('Modifier group saved', 'success', 1600); await adminReload();
      } catch (e) { adminError(e.message); }
    },
    async deleteGroup(id) {
      const g = (ui.admin.menu.modifier_groups || []).find((x) => x.id === id);
      const ok = await confirmDialog({ title: 'Delete modifier group?', message: `“${esc(g ? g.name : '')}” will be hidden if it is used by products, or deleted otherwise.`, okLabel: 'Delete', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/admin/modifier-groups/${id}`); await adminReload(); toast('Modifier group removed', 'success', 1500); } catch (e) { toast(e.message, 'error'); }
    },

    // ---- tables
    tableModal(tableId) {
      const t = tableId ? (ui.admin.tables || []).find((x) => x.id === tableId) : null;
      const zones = ['Indoor', 'Window', 'Patio', 'Al fresco', 'Bar', 'Private room'];
      modal.open(`
        <div class="modal-head"><h3>${t ? 'Edit table' : 'New table'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body form-grid">
          <div><label class="field-label">Table name</label><input class="input" id="tf-name" maxlength="30" value="${esc(t ? t.name : '')}" placeholder="e.g. T7"></div>
          <div><label class="field-label">Zone / area</label><input class="input" id="tf-zone" maxlength="30" list="zone-list" value="${esc(t ? t.zone : 'Indoor')}"><datalist id="zone-list">${zones.map((z) => `<option value="${z}">`).join('')}</datalist></div>
          <div><label class="field-label">Seats</label><input class="input" id="tf-seats" type="number" min="1" max="50" value="${t ? t.seats : 4}"></div>
          <div><label class="field-label">Sort order</label><input class="input" id="tf-sort" type="number" value="${t ? t.sort_order : 0}"></div>
          <div class="span-2"><label class="check-row"><input type="checkbox" id="tf-active" ${!t || t.is_active ? 'checked' : ''}> Show on the floor plan</label></div>
          <div class="inline-error span-2" id="admin-modal-error"></div>
        </div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveTable(${t ? t.id : 0})">Save table</button></div>`);
    },
    async saveTable(tableId) {
      const name = readVal('tf-name').trim();
      if (!name) { adminError('Table name is required'); return; }
      const body = { name, zone: readVal('tf-zone').trim() || 'Indoor', seats: parseInt(readVal('tf-seats'), 10) || 4, sort_order: parseInt(readVal('tf-sort'), 10) || 0, is_active: readChecked('tf-active') };
      try {
        if (tableId) await admin.apiCall('PATCH', `/api/admin/tables/${tableId}`, body); else await admin.apiCall('POST', '/api/admin/tables', body);
        modal.close(); toast('Table saved', 'success', 1500); await adminReload();
      } catch (e) { adminError(e.message); }
    },
    async deleteTable(id) {
      const t = (ui.admin.tables || []).find((x) => x.id === id);
      const ok = await confirmDialog({ title: 'Delete table?', message: `“${esc(t ? t.name : '')}” will be removed or hidden if it has past bills.`, okLabel: 'Delete', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/admin/tables/${id}`); await adminReload(); toast('Table removed', 'success', 1500); } catch (e) { adminError(e.message); await confirmDialog({ title: 'Cannot delete table', message: esc(e.message), okLabel: 'OK', cancelLabel: 'Close' }); adminReload(); }
    },

    // ---- staff
    staffModal(staffId) {
      const s = staffId ? (ui.admin.staff || []).find((x) => x.id === staffId) : null;
      const roles = [['admin', 'Admin — everything'], ['manager', 'Manager — everything, approves voids'], ['cashier', 'Cashier — orders, discounts, payments'], ['server', 'Server — open tables & take orders'], ['barista', 'Barista — KDS only']];
      modal.open(`
        <div class="modal-head"><h3>${s ? 'Edit staff' : 'New staff'}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body form-grid">
          <div><label class="field-label">Name</label><input class="input" id="sf-name" maxlength="40" value="${esc(s ? s.name : '')}"></div>
          <div><label class="field-label">Role</label><select class="input" id="sf-role">${roles.map(([v, l]) => `<option value="${v}" ${(s ? s.role : 'cashier') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
          <div class="span-2"><label class="field-label">${s ? 'New PIN (leave blank to keep the current PIN)' : 'PIN (4–6 digits)'}</label><input class="input input-pin" id="sf-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password"></div>
          <div class="span-2"><label class="check-row"><input type="checkbox" id="sf-active" ${!s || s.is_active ? 'checked' : ''}> Active — can sign in</label></div>
          <div class="inline-error span-2" id="admin-modal-error"></div>
        </div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveStaff(${s ? s.id : 0})">Save staff</button></div>`);
    },
    async saveStaff(staffId) {
      const name = readVal('sf-name').trim();
      const pin = readVal('sf-pin').trim();
      if (name.length < 2) { adminError('Name is required'); return; }
      if (!staffId && !/^\d{4,6}$/.test(pin)) { adminError('PIN must be 4 to 6 digits'); return; }
      if (pin && !/^\d{4,6}$/.test(pin)) { adminError('PIN must be 4 to 6 digits'); return; }
      const body = { name, role: readVal('sf-role'), is_active: readChecked('sf-active') };
      if (pin) body.pin = pin;
      try {
        if (staffId) await admin.apiCall('PATCH', `/api/admin/staff/${staffId}`, body); else await admin.apiCall('POST', '/api/admin/staff', body);
        modal.close(); toast('Staff saved', 'success', 1500); await adminReload();
      } catch (e) { adminError(e.message); }
    },
    async deleteStaff(id) {
      const s = (ui.admin.staff || []).find((x) => x.id === id);
      const ok = await confirmDialog({ title: 'Delete staff member?', message: `${esc(s ? s.name : '')} will no longer be able to sign in. If you just want to disable them temporarily, uncheck “Active” instead.`, okLabel: 'Delete', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/admin/staff/${id}`); await adminReload(); toast('Staff deleted', 'success', 1500); } catch (e) { await confirmDialog({ title: 'Cannot delete staff', message: esc(e.message), okLabel: 'OK', cancelLabel: 'Close' }); }
    },

    // ---- devices
    async generateCode() {
      const name = readVal('new-device-name').trim();
      const kind = readVal('new-device-kind') || 'tablet';
      try {
        await admin.apiCall('POST', '/api/devices/pairing-code', name ? { name, kind } : { kind });
        ui.admin.loadedTab = null;
        toast('Pairing code generated — valid for 10 minutes', 'success', 2200);
        await adminReload();
      } catch (e) { toast(e.message, 'error'); }
    },
    renameDevice(id) {
      const d = (ui.admin.devices || []).find((x) => x.id === id); if (!d) return;
      modal.open(`
        <div class="modal-head"><h3>Rename device</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body"><label class="field-label">Device name</label><input class="input" id="df-name" maxlength="40" value="${esc(d.name)}"><div class="inline-error" id="admin-modal-error"></div></div>
        <div class="modal-foot"><button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button><button class="btn btn-primary" onclick="Cafe.admin.saveRenameDevice(${id})">Save name</button></div>`);
    },
    async saveRenameDevice(id) {
      const name = readVal('df-name').trim();
      if (!name) { adminError('Name is required'); return; }
      try { await admin.apiCall('PATCH', `/api/devices/${id}`, { name }); modal.close(); toast('Device renamed', 'success', 1500); await adminReload(); } catch (e) { adminError(e.message); }
    },
    async revokeDevice(id) {
      const ok = await confirmDialog({ title: 'Revoke this device?', message: 'The tablet is signed out immediately and its token stops working. You will need to pair it again with a new code before it can take orders.', okLabel: 'Revoke device', danger: true });
      if (!ok) return;
      try { await admin.apiCall('PATCH', `/api/devices/${id}`, { revoked: true }); toast('Device revoked', 'success', 1800); await adminReload(); } catch (e) { toast(e.message, 'error'); }
    },
    async deleteDevice(id) {
      const ok = await confirmDialog({ title: 'Delete this device?', message: 'It disappears from the device list. If it is still paired, its token immediately stops working.', okLabel: 'Delete', danger: true });
      if (!ok) return;
      try { await admin.apiCall('DELETE', `/api/devices/${id}`); toast('Device deleted', 'success', 1500); await adminReload(); } catch (e) { toast(e.message, 'error'); }
    },

    // ---- shop & printers
    async saveShop() {
      const num = (id) => parseFloat(readVal(id));
      const printers = {};
      ['receipt', 'bar', 'kitchen'].forEach((st) => {
        printers[st] = {
          mode: readVal(`pr-mode-${st}`), width: parseInt(readVal(`pr-width-${st}`), 10) || 42,
          host: readVal(`pr-host-${st}`).trim(), port: parseInt(readVal(`pr-port-${st}`), 10) || 9100,
          printer_name: readVal(`pr-name-${st}`).trim(),
        };
      });
      const body = {
        shop_name: readVal('set-shop_name'), shop_phone: readVal('set-shop_phone'), shop_address: readVal('set-shop_address'),
        shop_tin: readVal('set-shop_tin'), currency: readVal('set-currency') || '₱', receipt_header: readVal('set-receipt_header'),
        receipt_footer: readVal('set-receipt_footer'), bill_footer: readVal('set-bill_footer'),
        tax_mode: readVal('set-tax_mode'), tax_rate: num('set-tax_rate'), service_charge_rate: num('set-service_charge_rate'), printers,
      };
      if (!body.shop_name.trim()) { toast('Shop name is required', 'error'); return; }
      if (isNaN(body.tax_rate) || isNaN(body.service_charge_rate)) { toast('Tax and service charge must be numbers', 'error'); return; }
      try {
        await admin.apiCall('PUT', '/api/admin/settings', body);
        toast('Settings saved', 'success', 1800);
        await adminReload();
      } catch (e) { toast(e.message, 'error', 4000); }
    },
    async testPrint(station) {
      try {
        const res = await admin.apiCall('POST', '/api/print/test', { station });
        if (res.status === 'printed') toast('Test page sent to the printer', 'success', 2200);
        else if (res.status === 'failed') toast(`Printer error: ${res.error || 'could not print'}`, 'error', 4000);
        else toast('Test page queued in the main POS print preview', 'success', 2200);
        if (api.isMainPos()) api.refreshPrintJobs();
      } catch (e) { toast(e.message, 'error', 3500); }
    },
  };

  function modRow(m) {
    return `<div class="gf-row" data-id="${m.id || ''}">${modRowInner(m)}</div>`;
  }
  function modRowInner(m) {
    return `<input class="input gf-m-name" maxlength="50" placeholder="Option name (e.g. Oat Milk)" value="${esc(m.name || '')}">
      <div class="price-input"><span>${esc(snap().settings.currency || '₱')}</span><input class="input gf-m-delta" inputmode="decimal" placeholder="0.00" value="${m.price_delta_centavos != null ? centsToInput(m.price_delta_centavos) : ''}"></div>
      <label class="check-row gf-m-active-wrap"><input type="checkbox" class="gf-m-active" ${m.is_active === false ? '' : 'checked'}> Active</label>
      <button class="mini-btn danger" onclick="this.closest('.gf-row').remove()" title="Remove option">✕</button>`;
  }

  Cafe.kds = kds;
  Cafe.print = printAgent;
  Cafe.showConflicts = showConflicts;
  Cafe.reports = reports;
  Cafe.admin = admin;
  Cafe.views = Cafe.views || {};
  Cafe.views.kds = kdsView;
  Cafe.views.reports = reportsView;
  Cafe.views.admin = adminView;
})();
