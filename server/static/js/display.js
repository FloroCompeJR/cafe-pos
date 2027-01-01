/* CafePOS — customer-facing display page (/display?key=...)
 * Connects to /ws/display (WebSocket) and falls back to polling /api/display/state.
 * Shows: welcome screen (idle) → live bill being taken (items, modifiers, totals) →
 * thank-you screen with change due after checkout.
 */
(function () {
  const root = document.getElementById('display');
  const params = new URLSearchParams(location.search);
  const key = params.get('key') || '';
  let state = null;
  let ws = null;
  let connected = false;
  let lastRender = '';
  let thanksUntil = 0;
  let thanksKey = '';
  let thanksTimer = null;
  let pollTimer = null;
  let retryTimer = null;

  const esc = (v) => String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const pad = (n) => String(n).padStart(2, '0');
  function money(cents, symbol) {
    const c = Math.round(Number(cents) || 0);
    const sign = c < 0 ? '-' : '';
    const a = Math.abs(c);
    return `${sign}${symbol == null ? (state && state.currency) || '₱' : symbol}${Math.floor(a / 100).toLocaleString('en-US')}.${pad(a % 100)}`;
  }
  const fmtTime = (s) => { const d = new Date(String(s || '').replace(' ', 'T')); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); };

  function errorView(icon, title, message) {
    root.innerHTML = `<div class="d-error"><div class="d-error-icon">${icon}</div><h2>${esc(title)}</h2><p>${esc(message)}</p></div>`;
  }

  function statusBadge() {
    return `<span class="d-status"><span class="d-dot ${connected ? '' : 'off'}"></span>${connected ? 'Live' : 'Reconnecting…'}</span>`;
  }

  function head() {
    return `<div class="d-head">
      <div class="d-brand"><span class="d-brand-icon">☕</span>
        <div><div class="d-brand-name">${esc(state.shop_name || 'CafePOS')}</div>${state.shop_address ? `<div class="d-brand-addr">${esc(state.shop_address)}</div>` : ''}</div>
      </div>${statusBadge()}
    </div>`;
  }

  function idleView() {
    return `${head()}
      <div class="d-welcome">
        <div class="d-welcome-logo">☕</div>
        <h1>${esc(state.shop_name || 'CafePOS')}</h1>
        <p>${esc(state.welcome_text || 'Welcome!')}</p>
        <small>Your order and total will appear here as we take it.</small>
      </div>`;
  }

  function billView(order) {
    const items = order.items || [];
    const rows = items.map((it) => {
      const mods = (it.modifiers || []).map((m) => `<span class="d-mod">${esc(m)}</span>`).join('');
      return `<div class="d-item ${it.comped ? 'comped' : ''}">
        <div class="d-item-main">
          <div class="d-item-name"><span class="d-item-qty">${it.qty}×</span>${esc(it.name)}</div>
          ${mods ? `<div class="d-item-mods">${mods}</div>` : ''}
          ${it.note ? `<div class="d-item-note">📝 ${esc(it.note)}</div>` : ''}
        </div>
        <div class="d-item-price">${it.comped ? 'FREE' : money(it.line_total_centavos)}</div>
      </div>`;
    }).join('');
    const where = order.table_name ? `Table ${esc(order.table_name)}` : 'Takeaway';
    return `${head()}
      <div class="d-bill">
        <div class="d-bill-main">
          <div class="d-where"><h2>${where}</h2><span>${order.guests || 1} guest${order.guests === 1 ? '' : 's'} · #${esc(order.order_no)}</span></div>
          <div class="d-items" id="d-items">${rows || '<div class="d-empty">Your items will appear here…</div>'}</div>
        </div>
        <div class="d-summary">
          <div class="d-sum-row"><span>Subtotal</span><b>${money(order.subtotal_centavos)}</b></div>
          ${order.discount_centavos ? `<div class="d-sum-row disc"><span>Discount${order.discount_type === 'percent' ? ` (${order.discount_value}%)` : ''}</span><b>−${money(order.discount_centavos)}</b></div>` : ''}
          ${order.service_centavos ? `<div class="d-sum-row"><span>Service charge</span><b>${money(order.service_centavos)}</b></div>` : ''}
          ${order.tax_centavos ? `<div class="d-sum-row"><span>${order.tax_mode === 'inclusive' ? 'VAT (included)' : 'Tax'}</span><b>${money(order.tax_centavos)}</b></div>` : ''}
          <div class="d-sum-total"><span>TOTAL</span><b>${money(order.total_centavos)}</b></div>
          <div class="d-sum-note">${order.status === 'bill_requested' ? 'Your bill is ready — please settle at the counter. Thank you!' : 'Prices in Philippine Peso. Your barista is preparing your order.'}</div>
        </div>
      </div>`;
  }

  function thanksView(t) {
    const left = Math.max(0, Math.ceil((thanksUntil - Date.now()) / 1000));
    return `${head()}
      <div class="d-thanks">
        <div class="d-check">✓</div>
        <h1>Thank you!</h1>
        <p class="d-thanks-text">${esc(state.thankyou_text || 'Please come again.')}</p>
        <div class="d-change ${t.change_centavos ? '' : 'zero'}">
          <span>${t.change_centavos ? 'CHANGE DUE' : 'PAID IN FULL'}</span>
          <b>${t.change_centavos ? money(t.change_centavos) : money(t.total_centavos)}</b>
        </div>
        <div class="d-thanks-meta">Total ${money(t.total_centavos)} · Receipt ${esc(t.receipt_no || '')}${t.table_name ? ` · Table ${esc(t.table_name)}` : ''}${left ? ` · back to welcome in ${left}s` : ''}</div>
      </div>`;
  }

  function render() {
    if (!state) return;
    let html;
    if (state.mode === 'bill' && state.order) {
      html = billView(state.order);
    } else if (state.mode === 'thankyou' && state.thanks && (!thanksUntil || Date.now() < thanksUntil)) {
      html = thanksView(state.thanks);
    } else {
      html = idleView();
    }
    const sig = html.replace(/back to welcome in \d+s/, 'back to welcome in Xs');
    if (sig === lastRender) return;
    const itemsEl = document.getElementById('d-items');
    const keepScroll = itemsEl ? itemsEl.scrollTop : 0;
    const atBottom = itemsEl ? itemsEl.scrollHeight - itemsEl.clientHeight - itemsEl.scrollTop < 40 : true;
    lastRender = sig;
    root.innerHTML = html;
    const newItems = document.getElementById('d-items');
    if (newItems) newItems.scrollTop = atBottom ? newItems.scrollHeight : keepScroll;
  }

  function setState(next) {
    if (!next) return;
    state = next;
    document.title = `${state.shop_name || 'CafePOS'} — Customer Display`;
    if (state.mode === 'thankyou' && state.thanks) {
      const sig = JSON.stringify(state.thanks);
      if (sig !== thanksKey) {
        thanksKey = sig;
        thanksUntil = Date.now() + Math.max(3, Number(state.thanks_seconds) || 15) * 1000;
      }
    } else {
      thanksKey = '';
      thanksUntil = 0;
    }
    connected = true;
    render();
    clearInterval(thanksTimer);
    if (state.mode === 'thankyou') {
      thanksTimer = setInterval(() => { if (Date.now() >= thanksUntil) { clearInterval(thanksTimer); render(); } else { render(); } }, 500);
    }
  }

  async function handleHttpError(resp) {
    let data = null;
    try { data = await resp.json(); } catch (e) { /* ignore */ }
    if (resp.status === 403) {
      const code = data && data.error;
      if (code === 'display_disabled') errorView('📺', 'Customer display is off', 'Ask staff to enable the customer display in CafePOS → Admin → Display & remote.');
      else errorView('🔒', 'Display link not valid', 'This display link is missing or has been changed. Ask staff to copy the current link from CafePOS → Admin → Display & remote.');
      return true;
    }
    return false;
  }

  async function poll() {
    try {
      const resp = await fetch(`api/display/state?key=${encodeURIComponent(key)}`, { cache: 'no-store' });
      if (!resp.ok) { if (await handleHttpError(resp)) return; throw new Error('HTTP ' + resp.status); }
      connected = true;
      setState(await resp.json());
    } catch (e) {
      // keep showing the last state, but show reconnecting badge
      if (state) { connected = false; lastRender = ''; render(); }
    }
  }

  function connect() {
    if (!key) { poll(); return; }
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    try { ws = new WebSocket(`${proto}//${location.host}/ws/display?key=${encodeURIComponent(key)}`); }
    catch (e) { scheduleReconnect(); return; }
    ws.onopen = () => { connected = true; if (state) { lastRender = ''; render(); } };
    ws.onmessage = (ev) => {
      let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === 'display' && msg.state) setState(msg.state);
    };
    ws.onclose = () => {
      ws = null; connected = false;
      if (state) { lastRender = ''; render(); }
      scheduleReconnect();
    };
    ws.onerror = () => { /* onclose follows */ };
  }
  function scheduleReconnect() {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(async () => {
      // if the key is no longer valid, polling shows the friendly error instead of retrying forever
      try {
        const resp = await fetch(`api/display/state?key=${encodeURIComponent(key)}`, { cache: 'no-store' });
        if (!resp.ok) { if (await handleHttpError(resp)) return; }
      } catch (e) { /* server still down */ }
      connect();
    }, 2000);
  }

  // Heartbeat + fallback polling while the WebSocket is down
  setInterval(() => { if (ws && ws.readyState === 1) { try { ws.send(JSON.stringify({ type: 'ping' })); } catch (e) { /* ignore */ } } }, 15000);
  pollTimer = setInterval(() => { if (!ws || ws.readyState !== 1) poll(); }, 4000);

  poll().then(() => { if (key) connect(); });
})();
