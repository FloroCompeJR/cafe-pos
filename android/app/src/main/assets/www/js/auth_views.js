/* CafePOS pairing (tablet setup) and PIN login screens */
(function () {
  const Cafe = window.Cafe;
  const { esc, modal, toast, confirmDialog, roleLabel, roleIcon } = Cafe;
  const api = Cafe.api;

  const pair = { step: 'server', base: '', info: null, discovered: null, searching: false, busy: false, error: '', hint: '' };
  const login = { pin: '', error: '', busy: false, staffId: null };

  // ======================================================================
  // Pairing view (tablet / browser companion)
  // ======================================================================
  function normalizeBase(text) {
    let t = String(text || '').trim();
    if (!t) return '';
    if (!/^https?:\/\//i.test(t)) t = 'http://' + t;
    t = t.replace(/\/+$/, '');
    try {
      const u = new URL(t);
      if (!u.port && u.protocol === 'http:') { u.port = '8090'; t = u.toString().replace(/\/+$/, ''); }
    } catch (e) { /* leave as typed; probe will fail */ }
    return t.replace(/\/+$/, '');
  }

  function pairingView() {
    const isNative = !!api.state.native;
    const canLocal = !api.isFileOrigin();
    let body = '';
    if (pair.step === 'code' && pair.info) {
      body = `
        <div class="pair-card">
          <div class="pair-found">
            <div class="pair-found-icon">✅</div>
            <div>
              <div class="pair-found-name">${esc(pair.info.shop_name || pair.info.app)}</div>
              <div class="pair-muted">CafePOS ${esc(pair.info.version)} · ${esc(pair.base)}</div>
            </div>
            <button class="btn btn-ghost btn-sm" onclick="Cafe.auth.backToServer()">Change</button>
          </div>
          <label class="field-label" for="pair-code">Pairing code <span class="pair-muted">(shown on the main POS)</span></label>
          <input id="pair-code" class="input input-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="••••••"
            value="${esc(pair.code || '')}" oninput="this.value=this.value.replace(/\\D/g,'').slice(0,6)">
          <label class="field-label" for="pair-name">Name this device</label>
          <input id="pair-name" class="input" maxlength="40" placeholder="e.g. Tablet-1" value="${esc(pair.name || '')}">
          <p class="pair-help">On the main POS: <b>Admin → Devices → New pairing code</b>. Codes expire after 10 minutes and work once.</p>
          <div class="inline-error">${esc(pair.error)}</div>
          <button class="btn btn-primary btn-lg btn-block" onclick="Cafe.auth.submitPair()" ${pair.busy ? 'disabled' : ''}>${pair.busy ? 'Pairing…' : 'Pair this device'}</button>
        </div>`;
    } else {
      let discoveredHtml = '';
      if (pair.discovered !== null) {
        if (pair.searching) {
          discoveredHtml = `<div class="pair-search"><span class="spinner"></span> Searching for the main POS on your Wi-Fi…</div>`;
        } else if (!pair.discovered.length) {
          discoveredHtml = `<div class="pair-empty">No server found automatically. Make sure this tablet is on the <b>same Wi-Fi</b> as the main POS PC, the PC's Wi-Fi is set to <b>Private</b>, and CafePOS is running there. You can also type the PC's address below.</div>`;
        } else {
          discoveredHtml = pair.discovered.map((s, i) => `
            <button class="pair-server" onclick="Cafe.auth.pickServer(${i})">
              <span class="pair-server-icon">☕</span>
              <span class="pair-server-info">
                <b>${esc(s.name || 'CafePOS')}</b>
                <small>${esc(s.host)}:${esc(s.port)} · v${esc(s.version || '')}</small>
              </span>
              <span class="pair-server-go">Connect →</span>
            </button>`).join('');
        }
      }
      body = `
        <div class="pair-card">
          <div class="pair-step">Step 1 · Find the main POS</div>
          ${isNative ? `
            <button class="btn btn-primary btn-lg btn-block" onclick="Cafe.auth.discover()" ${pair.searching ? 'disabled' : ''}>
              ${pair.searching ? 'Searching…' : '🔍 Find main POS on Wi-Fi'}
            </button>
            ${discoveredHtml}
            <div class="pair-or"><span>or enter the address manually</span></div>` : `
            ${discoveredHtml}
            <div class="pair-muted" style="margin-bottom:8px">Enter the address of the main POS computer shown on its screen, e.g. <b>192.168.1.20:8090</b>.</div>`}
          <label class="field-label" for="pair-base">Main POS address</label>
          <div class="pair-row">
            <input id="pair-base" class="input" inputmode="url" autocapitalize="off" autocorrect="off" placeholder="192.168.1.20:8090" value="${esc(pair.base)}"
              onkeydown="if(event.key==='Enter')Cafe.auth.connectManual()">
            <button class="btn btn-secondary" onclick="Cafe.auth.connectManual()">Connect</button>
          </div>
          <div class="inline-error">${esc(pair.error)}</div>
          ${canLocal ? `<div class="pair-or"><span>on the main POS computer?</span></div>
            <button class="btn btn-ghost btn-block" onclick="Cafe.auth.mainLocal()">🖥️ This PC is the main POS</button>` : ''}
        </div>`;
    }
    return `
      <div class="auth-screen">
        <button class="auth-theme-btn" onclick="Cafe.theme.openPicker()" title="Appearance">${Cafe.theme.icon()} Theme</button>
        <div class="auth-brand">
          <div class="auth-logo">☕</div>
          <h1>CafePOS</h1>
          <p class="auth-tagline">Coffee shop point of sale</p>
        </div>
        <div class="pair-wrap">
          <h2 class="pair-title">Connect this device</h2>
          <p class="pair-sub">This tablet connects to the main POS computer over your shop's local Wi-Fi. No internet needed.</p>
          ${body}
          <p class="pair-foot">Device: ${esc(api.nativeDeviceName() || (isNative ? 'Android tablet' : 'Web browser'))}</p>
          <p class="pair-foot pair-credit">${Cafe.about ? Cafe.about.creditHtml() : ''}</p>
        </div>
      </div>`;
  }

  function rerenderPair() {
    const app = document.getElementById('app');
    if (app) { app.innerHTML = pairingView(); Cafe.app.restoreFocus && Cafe.app.restoreFocus(); }
  }

  async function discover() {
    if (pair.searching) return;
    pair.searching = true; pair.discovered = []; pair.error = '';
    rerenderPair();
    // nativeDiscover blocks up to ~3s; let the UI paint the spinner first
    setTimeout(() => {
      const found = api.nativeDiscover() || [];
      pair.discovered = found;
      pair.searching = false;
      rerenderPair();
    }, 60);
  }

  function pickServer(index) {
    const s = pair.discovered[index];
    if (!s) return;
    const base = normalizeBase(`${s.host}:${s.port || 8090}`);
    pair.base = base;
    connectTo(base);
  }

  async function connectManual() {
    const el = document.getElementById('pair-base');
    const base = normalizeBase(el ? el.value : pair.base);
    if (!base) { pair.error = 'Enter the address shown on the main POS screen.'; rerenderPair(); return; }
    pair.base = base;
    await connectTo(base);
  }

  async function connectTo(base) {
    pair.error = ''; pair.busy = true;
    rerenderPair();
    try {
      const info = await api.probe(base);
      pair.info = info; pair.step = 'code'; pair.error = '';
      pair.name = api.nativeDeviceName() || 'Tablet';
      pair.code = '';
    } catch (e) {
      pair.error = `Could not reach a CafePOS server at ${base}. Check the address and that this device is on the same Wi-Fi.`;
      pair.step = 'server';
    } finally {
      pair.busy = false;
      rerenderPair();
      if (pair.step === 'code') { const el = document.getElementById('pair-code'); if (el) el.focus(); }
    }
  }

  function backToServer() {
    pair.step = 'server'; pair.error = ''; pair.info = null;
    rerenderPair();
  }

  async function submitPair() {
    if (pair.busy) return;
    const codeEl = document.getElementById('pair-code');
    const nameEl = document.getElementById('pair-name');
    const code = (codeEl ? codeEl.value : '').replace(/\D/g, '');
    const name = (nameEl ? nameEl.value : pair.name || '').trim();
    if (code.length !== 6) { pair.error = 'Enter the 6-digit pairing code from the main POS.'; rerenderPair(); return; }
    pair.busy = true; pair.error = ''; pair.code = code; pair.name = name;
    rerenderPair();
    try {
      await api.pairWithCode({ base: pair.base, code, name: name || undefined, model: api.nativeDeviceName(), appVersion: api.nativeAppVersion() || '1.1.0' });
      pair.step = 'server'; pair.info = null; pair.discovered = null; pair.busy = false; pair.error = '';
      toast('Device paired! Ask a staff member to sign in with their PIN.', 'success', 3500);
      Cafe.app.onConnected();
    } catch (e) {
      pair.busy = false;
      pair.error = e.message || 'Pairing failed';
      rerenderPair();
    }
  }

  async function mainLocal() {
    try {
      await api.connectLocal();
      Cafe.app.onConnected();
    } catch (e) {
      pair.error = e.message || 'Could not connect as the main POS.';
      rerenderPair();
    }
  }

  // ======================================================================
  // PIN login view
  // ======================================================================
  function loginView() {
    const st = api.state;
    const snap = st.snapshot;
    const shopName = (snap && snap.settings && snap.settings.shop_name) || (pair.info && pair.info.shop_name) || 'CafePOS';
    const conn = st.conn || {};
    const staffList = st.directory || (snap && snap.staff) || [];
    const isMain = conn.deviceKind === 'main_pos';
    const dots = Array.from({ length: 6 }, (_, i) => `<span class="pin-dot ${i < login.pin.length ? 'filled' : ''}"></span>`).join('');
    const chips = staffList.map((s) => `
      <button class="staff-chip ${login.staffId === s.id ? 'selected' : ''}" onclick="Cafe.auth.selectStaff(${s.id})">
        <span class="staff-chip-icon">${roleIcon(s.role)}</span>
        <span class="staff-chip-name">${esc(s.name)}</span>
        <span class="staff-chip-role">${esc(roleLabel(s.role))}</span>
      </button>`).join('');
    const keys = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'C', '0', '⌫'];
    return `
      <div class="auth-screen login-screen">
        <button class="auth-theme-btn" onclick="Cafe.theme.openPicker()" title="Appearance">${Cafe.theme.icon()} Theme</button>
        <div class="auth-brand">
          <div class="auth-logo">☕</div>
          <h1>${esc(shopName)}</h1>
          <p class="auth-tagline">${esc(st.snapshot && st.snapshot.settings ? (st.snapshot.settings.shop_address || '') : '')}</p>
          <div class="login-device">
            <span class="device-chip">${isMain ? '🖥️' : conn.deviceKind === 'kds' ? '📺' : '📱'} ${esc(conn.deviceName || 'Device')}</span>
            <span class="conn-dot ${st.online ? 'on' : 'off'}"></span><span>${st.online ? 'Connected' : 'Offline — sign in once connected'}</span>
          </div>
          ${st.queue.length ? `<div class="login-queue">⏳ ${st.queue.length} queued action${st.queue.length > 1 ? 's' : ''} waiting to sync</div>` : ''}
        </div>
        <div class="login-card">
          <h2 class="login-title">Staff sign in</h2>
          <p class="login-sub">Tap your name, then enter your PIN</p>
          <div class="staff-chips">${chips || '<span class="pair-muted">No active staff yet</span>'}</div>
          <div class="pin-display ${login.error ? 'shake' : ''}">${dots}</div>
          <div class="login-error">${esc(login.error)}</div>
          <div class="pin-pad">
            ${keys.map((k) => k === '⌫'
              ? `<button class="pin-key pin-key-fn" onclick="Cafe.auth.loginBackspace()">⌫</button>`
              : k === 'C'
                ? `<button class="pin-key pin-key-fn" onclick="Cafe.auth.loginClear()">Clear</button>`
                : `<button class="pin-key" onclick="Cafe.auth.loginKey('${k}')">${k}</button>`).join('')}
          </div>
          <button class="btn btn-primary btn-lg btn-block login-submit" onclick="Cafe.auth.loginSubmit()" ${login.busy ? 'disabled' : ''}>
            ${login.busy ? 'Signing in…' : 'Sign in'}
          </button>
          <div class="login-links">
            ${!isMain ? `<button class="link-btn" onclick="Cafe.auth.unpair()">Switch device / re-pair</button>` : ''}
            <button class="link-btn" onclick="Cafe.auth.refreshLogin()">Refresh</button>
          </div>
          <p class="login-hint">Demo PINs · Admin 1234 · Manager 2468 · Cashier 1111 · Barista 2222 · Server 3333</p>
          <p class="login-credit">${Cafe.about ? Cafe.about.creditHtml() : ''}</p>
        </div>
      </div>`;
  }

  function rerenderLogin() {
    const app = document.getElementById('app');
    if (app) { app.innerHTML = loginView(); Cafe.app.setLoginKeyHandler && Cafe.app.setLoginKeyHandler(); }
  }

  function selectStaff(id) {
    login.staffId = login.staffId === id ? null : id;
    rerenderLogin();
  }
  function loginKey(d) {
    if (login.busy) return;
    if (login.pin.length >= 6) return;
    login.pin += d;
    login.error = '';
    api.vibrate(10);
    rerenderLogin();
  }
  function loginBackspace() { login.pin = login.pin.slice(0, -1); login.error = ''; rerenderLogin(); }
  function loginClear() { login.pin = ''; login.error = ''; rerenderLogin(); }

  async function loginSubmit() {
    if (login.busy) return;
    if (login.pin.length < 4) { login.error = 'PIN must be at least 4 digits'; rerenderLogin(); return; }
    login.busy = true; login.error = '';
    rerenderLogin();
    try {
      await api.login(login.pin);
      login.pin = ''; login.busy = false; login.staffId = null;
      api.vibrate(30);
      Cafe.app.onSignedIn();
    } catch (e) {
      login.busy = false; login.pin = ''; login.error = e.message || 'Incorrect PIN';
      api.vibrate(120);
      rerenderLogin();
    }
  }

  async function unpair() {
    const ok = await confirmDialog({
      title: 'Switch device?', message: 'This forgets the connection to the current main POS and returns to the pairing screen. Staff must sign in again afterwards.',
      okLabel: 'Unpair this device', danger: true,
    });
    if (!ok) return;
    api.clearConn();
    Cafe.app.showPairing();
  }

  async function refreshLogin() {
    try {
      const resp = await api.rawRequest('GET', '/api/auth/directory');
      if (resp.ok && resp.data) api.state.directory = resp.data.staff;
    } catch (e) { /* offline: keep cached list */ }
    rerenderLogin();
  }

  Cafe.auth = {
    pair, login, normalizeBase, discover, pickServer, connectManual, connectTo, backToServer, submitPair, mainLocal,
    selectStaff, loginKey, loginBackspace, loginClear, loginSubmit, unpair, refreshLogin, rerenderPair, rerenderLogin,
  };
  Cafe.views = Cafe.views || {};
  Cafe.views.pairing = pairingView;
  Cafe.views.login = loginView;
})();
