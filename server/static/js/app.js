/* CafePOS app shell: boot, routing, top bar, realtime wiring, print fallback */
(function () {
  const Cafe = window.Cafe;
  const api = Cafe.api;
  const st = api.state;
  const { esc, money, fmtClock, elapsedShort, roleLabel, roleIcon, modal, toast, confirmDialog } = Cafe;
  const ui = Cafe.ui = Cafe.ui || {};

  let clockTimer = null;
  let tickTimer = null;
  let toastQueueMsg = '';

  const snap = () => st.snapshot || { settings: {}, tables: [], orders: [], tickets: [] };
  const getOrder = (id) => (snap().orders || []).find((o) => o.id === id) || null;

  function canManage() { return api.can('menu') || api.can('tables') || api.can('staff') || api.can('devices') || api.can('settings') || api.can('reports'); }
  function tabsForUser() {
    const tabs = [];
    if (!st.staff) return tabs;
    if (api.can('order') || api.can('checkout') || api.can('kds')) tabs.push(['floor', '🪑 Floor']);
    if (api.can('kds')) tabs.push(['kds', '👨‍🍳 Bar / Kitchen']);
    if (api.can('reports')) tabs.push(['reports', '📊 Reports']);
    if (canManage()) tabs.push(['admin', '⚙️ Admin']);
    return tabs;
  }
  function defaultTab(tabs) {
    const mode = new URLSearchParams(location.search).get('mode') || '';
    const preferred = mode === 'kds' || (st.conn && st.conn.deviceKind === 'kds') ? 'kds' : (mode === 'reports' ? 'reports' : 'floor');
    if (tabs.some((t) => t[0] === preferred)) return preferred;
    return tabs.length ? tabs[0][0] : 'floor';
  }

  // ------------------------------------------------------------- top bar
  function topbarHtml(tabs) {
    const s = snap();
    const shopName = (s.settings && s.settings.shop_name) || 'CafePOS';
    const conn = st.conn || {};
    const online = st.online;
    const queueN = st.queue.length;
    const pendingPrint = (st.pendingPrintJobs || []).length;
    const clock = new Date();
    const stateCls = online ? 'on' : (st.wsState === 'connecting' ? 'connecting' : 'off');
    const stateLabel = online ? 'Online' : (st.wsState === 'connecting' ? 'Connecting…' : 'Offline');
    return `
      <header class="topbar">
        <div class="brand">
          <span class="brand-logo">☕</span>
          <div class="brand-text"><div class="brand-name">${esc(shopName)}</div>
            <div class="brand-sub">${esc(conn.deviceName || 'Device')}${conn.deviceKind === 'main_pos' ? ' · Main POS' : conn.deviceKind === 'kds' ? ' · KDS display' : ' · Order tablet'}</div></div>
        </div>
        <nav class="nav">
          ${tabs.map(([key, label]) => `<button class="nav-btn ${(ui.tab === key || (key === 'floor' && ui.tab === 'order')) ? 'active' : ''}" onclick="Cafe.app.go('${key}')">${label}${key === 'kds' && (s.tickets || []).length ? ` <span class="nav-count">${s.tickets.length}</span>` : ''}</button>`).join('')}
        </nav>
        <div class="top-right">
          <span class="conn-badge ${stateCls}" title="${online ? 'Connected to the main POS' : 'Not connected — actions will be queued'}"><span class="conn-dot"></span>${stateLabel}</span>
          ${queueN ? `<span class="queue-badge" title="Actions waiting to sync">⏳ ${queueN} queued</span>` : ''}
          ${api.isMainPos() && pendingPrint ? `<button class="print-badge" onclick="Cafe.print.check(true)" title="Pending print jobs">🖨️ ${pendingPrint}</button>` : ''}
          <button class="theme-btn" onclick="Cafe.theme.cycle()" title="Theme: Day → Warm dim → Night (right-click for all options)" oncontextmenu="event.preventDefault(); Cafe.theme.openPicker()">${Cafe.theme.icon()}</button>
          <span class="clock" id="top-clock">${fmtClock(clock)}</span>
          <button class="staff-chip-top" onclick="Cafe.app.openStaffMenu()">
            <span class="staff-chip-top-icon">${roleIcon(st.staff.role)}</span>
            <span class="staff-chip-top-text"><b>${esc(st.staff.name)}</b><small>${esc(roleLabel(st.staff.role))}</small></span>
          </button>
        </div>
      </header>`;
  }

  function offlineBanner() {
    if (st.online) return '';
    let cached = '';
    if (st.cachedAt) {
      const mins = Math.max(0, Math.floor((Date.now() - st.cachedAt) / 60000));
      cached = ' · last synced ' + (mins < 1 ? 'just now' : mins < 60 ? `${mins}m ago` : `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, '0')}m ago`);
    }
    return `<div class="offline-banner">
      <span>📴 <b>Offline</b>${st.queue.length ? ` — <b>${st.queue.length}</b> action${st.queue.length > 1 ? 's' : ''} queued, will sync automatically when the connection returns` : ' — showing the last synced floor plan'}${cached}</span>
      <button class="btn btn-ghost btn-sm" onclick="Cafe.api.reconnectNow()">Retry now</button>
    </div>`;
  }

  // ------------------------------------------------------------- render
  function captureFocus() {
    const el = document.activeElement;
    if (el && el.id === 'product-search') return { id: el.id, start: el.selectionStart, end: el.selectionEnd };
    return null;
  }
  function restoreFocus(f) {
    if (!f) return;
    const el = document.getElementById(f.id);
    if (el) { el.focus(); try { el.setSelectionRange(f.start, f.end); } catch (e) { /* ignore */ } }
  }
  function appViewHtml(tabs) {
    if (!st.snapshot) {
      return `<div class="main"><div class="empty-state big"><span class="spinner"></span><div>Connecting to the shop…</div>
        ${st.wsState === 'offline' ? '<div class="muted">No connection yet. Check Wi-Fi and that the main POS is running.</div><button class="btn btn-primary" onclick="Cafe.api.reconnectNow()">Retry</button>' : ''}</div></div>`;
    }
    if (ui.tab === 'order') return `<main class="main order-main">${Cafe.views.order()}</main>`;
    if (ui.tab === 'kds') return `<main class="main">${Cafe.views.kds()}</main>`;
    if (ui.tab === 'reports') return `<main class="main">${Cafe.views.reports()}</main>`;
    if (ui.tab === 'admin') return `<main class="main">${Cafe.views.admin()}</main>`;
    return `<main class="main">${Cafe.views.floor()}</main>`;
  }

  function render() {
    const root = document.getElementById('app');
    if (!root) return;
    document.body.classList.toggle('has-offline', !!(st.conn && st.staff && !st.online));
    if (!st.conn) { root.innerHTML = Cafe.views.pairing(); return; }
    if (!st.staff) { root.innerHTML = Cafe.views.login(); return; }
    const tabs = tabsForUser();
    const validTab = ui.tab === 'order' || tabs.some((t) => t[0] === ui.tab);
    if (!ui.tab || !validTab) ui.tab = defaultTab(tabs);
    if (ui.tab === 'order' && st.snapshot && !getOrder(ui.orderId)) {
      ui.tab = 'floor'; ui.orderId = null; ui.cartOpen = false;
    }
    const focus = captureFocus();
    root.innerHTML = topbarHtml(tabs) + offlineBanner() + appViewHtml(tabs);
    restoreFocus(focus);
  }
  Cafe.render = render;
  Cafe.app = Cafe.app || {};

  // ------------------------------------------------------------- navigation
  Cafe.app.go = function (tab) {
    if (ui.tab === 'order' && tab !== 'order' && ui.orderId) { ui.orderId = null; ui.cartOpen = false; }
    ui.tab = tab;
    if (tab !== 'kds') { /* keep filter */ }
    if (tab === 'reports') { /* ensureReports runs inside view */ }
    window.scrollTo(0, 0);
    render();
  };

  Cafe.app.openStaffMenu = function () {
    const s = st.staff; const conn = st.conn || {};
    modal.open(`
      <div class="modal-head"><h3>${roleIcon(s.role)} ${esc(s.name)}</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <div class="staff-menu-info">
          <div><span>Role</span><b>${esc(roleLabel(s.role))}</b></div>
          <div><span>Device</span><b>${esc(conn.deviceName || '—')} ${conn.deviceKind === 'main_pos' ? '(Main POS host)' : ''}</b></div>
          <div><span>Connection</span><b>${st.online ? '🟢 Online' : '🔴 Offline'}${st.online ? '' : ` · ${st.queue.length} queued`}</b></div>
          <div><span>Session ends</span><b>${esc(fmtClock(s.expiresAt || ''))}</b></div>
        </div>
        <div class="staff-menu-tools">
          <button class="btn btn-ghost" onclick="Cafe.modal.close(); Cafe.sounds.open()">🔔 Sounds &amp; tones</button>
          <button class="btn btn-ghost" onclick="Cafe.modal.close(); Cafe.theme.openPicker()">🎨 Appearance &amp; theme</button>
          <a class="btn btn-ghost" href="/display" target="_blank" rel="noopener" onclick="Cafe.modal.close()">📺 Customer display</a>
          <button class="btn btn-ghost" onclick="Cafe.modal.close(); Cafe.about.open()">ℹ️ About CafePOS</button>
        </div>
        <p class="pair-help">Hand the device to another staff member by locking it — they sign in with their own PIN.</p>
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" onclick="Cafe.app.lock()">🔒 Lock / switch user</button>
      </div>`);
  };

  Cafe.app.lock = async function () {
    modal.close();
    await api.logout();
    ui.tab = null; ui.orderId = null; ui.cartOpen = false; ui.kdsStation = 'all';
    render();
  };

  // ------------------------------------------------------------- boot / views
  Cafe.app.showPairing = function () {
    if (!api.isFileOrigin() && !Cafe.auth.pair.base) Cafe.auth.pair.base = location.origin;
    render();
  };

  async function loadDirectory() {
    try {
      const resp = await api.rawRequest('GET', '/api/auth/directory');
      if (resp.ok && resp.data) st.directory = resp.data.staff;
    } catch (e) { /* offline: fall back to snapshot staff list */ }
    if (Cafe.about && typeof Cafe.about.load === 'function') { try { await Cafe.about.load(); } catch (e) { /* ignore */ } }
  }

  async function startSession() {
    if (!st.conn) { Cafe.app.showPairing(); return; }
    render();
    api.connectWS();
    await loadDirectory();
    if (!st.staff) render();
  }

  Cafe.app.onConnected = async function () {
    ui.tab = null; ui.orderId = null;
    await startSession();
  };
  Cafe.app.onSignedIn = function () {
    ui.tab = defaultTab(tabsForUser());
    window.scrollTo(0, 0);
    render();
  };

  // ------------------------------------------------------------- print helpers
  Cafe.printText = function (text) {
    if (!text) return;
    const root = document.getElementById('print-root');
    if (!root) return;
    root.textContent = text;
    setTimeout(() => {
      try { window.print(); } catch (e) { toast('Printing is not available on this device', 'error'); }
    }, 80);
  };

  // ------------------------------------------------------------- keyboard
  document.addEventListener('keydown', (e) => {
    if (modal.isOpen()) return;
    if (!st.conn) return;
    if (!st.staff) {
      // PIN login keypad support on hardware keyboards
      if (/^[0-9]$/.test(e.key)) { Cafe.auth.loginKey(e.key); e.preventDefault(); }
      else if (e.key === 'Backspace') { Cafe.auth.loginBackspace(); e.preventDefault(); }
      else if (e.key === 'Enter') { Cafe.auth.loginSubmit(); e.preventDefault(); }
      else if (e.key === 'Escape') { Cafe.auth.loginClear(); }
      return;
    }
    if (ui.tab === 'order' && e.key === '/' && document.activeElement && document.activeElement.id !== 'product-search') {
      const el = document.getElementById('product-search');
      if (el) { el.focus(); e.preventDefault(); }
    }
  });

  // ------------------------------------------------------------- realtime wiring
  function playEventSound(reason) {
    try {
      if (!Cafe.sounds) return;
      if (reason === 'order.fired') Cafe.sounds.play('ticket');
      else if (reason === 'ticket.status' || reason === 'order.item_status') Cafe.sounds.play('ready');
      else if (reason === 'order.closed') Cafe.sounds.play('sale');
      else if (reason === 'order.bill_requested') Cafe.sounds.play('bill');
      else if (reason === 'order.item_voided' || reason === 'order.voided') Cafe.sounds.play('void');
    } catch (e) { /* sound must never break the UI */ }
  }

  api.on('state', (msg) => {
    if (msg && msg.reason && msg.reason !== 'hello') {
      playEventSound(msg.reason);
      if (ui.tab === 'order' && ui.orderId && st.snapshot && !getOrder(ui.orderId)) {
        const selfClosed = ui.selfClosedOrderId === ui.orderId;
        ui.selfClosedOrderId = null;
        if (!selfClosed) toast('This bill was closed or merged on another device', 'info', 2400);
        ui.orderId = null; ui.tab = 'floor'; ui.cartOpen = false;
      }
    }
    render();
  });
  api.on('hello', () => { render(); });
  api.on('status', () => { render(); });
  api.on('auth', () => { if (!st.staff) { ui.tab = null; ui.orderId = null; } render(); });
  api.on('queue', () => { render(); });
  api.on('print_jobs', () => { render(); setTimeout(() => Cafe.print.check(), 250); });
  api.on('conflicts', (conflicts) => { Cafe.showConflicts(conflicts); });

  function bindPrintRefresh() {
    // Main POS periodically checks for pending print jobs (covers reconnects/missed events)
    setInterval(() => {
      if (!st.staff || !api.isMainPos()) return;
      if (st.online) api.refreshPrintJobs();
      Cafe.print.check();
    }, 1800);
  }

  async function boot() {
    Cafe.CafeNativePresent = !!st.native;
    if (!st.conn) {
      if (!api.isFileOrigin()) {
        try { await api.connectLocal(); } catch (e) { /* not the host PC — tablet/browser pairing */ }
      }
      if (!st.conn) {
        Cafe.auth.pair.base = api.isFileOrigin() ? '' : location.origin;
        render();
        return;
      }
    }
    await startSession();

    clockTimer = setInterval(() => {
      const el = document.getElementById('top-clock');
      if (el) el.textContent = fmtClock(new Date());
    }, 1000);
    // refresh relative times every 20s on time-sensitive views when no modal is open
    tickTimer = setInterval(() => {
      if (!st.staff || modal.isOpen() || document.hidden) return;
      if (ui.tab === 'floor' || ui.tab === 'kds' || ui.tab === 'order') render();
    }, 20000);
    bindPrintRefresh();
    // unlock audio/vibrate no-op; keep screen awake on tablets where supported
    try { if (navigator.wakeLock && navigator.wakeLock.request) navigator.wakeLock.request('screen').catch(() => {}); } catch (e) { /* ignore */ }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
