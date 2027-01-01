/* CafePOS utilities: formatting, escaping, toasts, modal stack, dialogs */
(function () {
  const Cafe = (window.Cafe = window.Cafe || {});

  const esc = (v) =>
    String(v == null ? '' : v)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');

  const currency = () => (Cafe.state && Cafe.state.snapshot && Cafe.state.snapshot.settings && Cafe.state.snapshot.settings.currency) || '₱';

  const money = (cents, symbol) => {
    const c = Math.round(Number(cents) || 0);
    const sign = c < 0 ? '-' : '';
    const abs = Math.abs(c);
    const whole = Math.floor(abs / 100).toLocaleString('en-US');
    const frac = String(abs % 100).padStart(2, '0');
    return `${sign}${symbol == null ? currency() : symbol}${whole}.${frac}`;
  };
  const moneyPlain = (cents) => money(cents, '');

  /** Parse a peso string ("125", "125.5", "1,250.00") into integer centavos. */
  const parseMoney = (text) => {
    const cleaned = String(text == null ? '' : text).replace(/[^0-9.\-]/g, '');
    if (!cleaned || cleaned === '.' || cleaned === '-') return 0;
    const n = Number(cleaned);
    if (!isFinite(n)) return 0;
    return Math.round(n * 100);
  };
  const centsToInput = (cents) => (Math.round(Number(cents) || 0) / 100).toFixed(2);

  const pad2 = (n) => String(n).padStart(2, '0');
  const todayStr = (d) => {
    d = d || new Date();
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  };
  const addDays = (dateStr, n) => {
    const [y, m, d] = dateStr.split('-').map(Number);
    const dt = new Date(y, m - 1, d + n);
    return todayStr(dt);
  };
  const parseLocal = (s) => {
    if (!s) return null;
    const d = new Date(String(s).replace(' ', 'T'));
    return isNaN(d.getTime()) ? null : d;
  };
  const fmtClock = (s) => {
    const d = s instanceof Date ? s : parseLocal(s);
    if (!d) return '';
    let h = d.getHours();
    const ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return `${h}:${pad2(d.getMinutes())} ${ap}`;
  };
  const elapsedMinutes = (s) => {
    const d = parseLocal(s);
    if (!d) return 0;
    return Math.max(0, Math.floor((Date.now() - d.getTime()) / 60000));
  };
  const elapsedText = (s) => {
    if (!s) return '';
    const d = parseLocal(s);
    if (!d) return '';
    const mins = Math.max(0, Math.floor((Date.now() - d.getTime()) / 60000));
    if (mins < 1) return 'just now';
    if (mins < 60) return `${mins}m ago`;
    const h = Math.floor(mins / 60);
    return `${h}h ${pad2(mins % 60)}m ago`;
  };
  const elapsedShort = (s) => {
    const mins = elapsedMinutes(s);
    if (mins < 60) return `${mins}m`;
    return `${Math.floor(mins / 60)}h ${pad2(mins % 60)}m`;
  };

  const uid = () => {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'a-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  };

  const ROLE_LABELS = { admin: 'Admin', manager: 'Manager', cashier: 'Cashier', barista: 'Barista', server: 'Server', device: 'Device' };
  const roleLabel = (r) => ROLE_LABELS[r] || r;
  const ROLE_ICONS = { admin: '👑', manager: '🗝️', cashier: '💳', barista: '☕', server: '🏃' };
  const roleIcon = (r) => ROLE_ICONS[r] || '👤';

  const METHOD_LABELS = { cash: 'Cash', card: 'Card', gcash: 'GCash', ewallet: 'E-Wallet', other: 'Other' };
  const METHOD_ICONS = { cash: '💵', card: '💳', gcash: '📱', ewallet: '📲', other: '🧾' };

  // ---------------------------------------------------------------- toasts
  function toast(message, kind = 'info', ms = 2600) {
    const root = document.getElementById('toast-root');
    if (!root) return;
    const el = document.createElement('div');
    el.className = `toast toast-${kind}`;
    el.textContent = message;
    root.appendChild(el);
    requestAnimationFrame(() => el.classList.add('show'));
    setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => el.remove(), 250);
    }, ms);
  }

  // ---------------------------------------------------------------- modal stack
  const stack = [];
  function pokePrintAgent() {
    // When a dialog closes, the main POS print agent may show the next queued job.
    if (window.Cafe && Cafe.print && typeof Cafe.print.checkSoon === 'function') Cafe.print.checkSoon();
  }
  function renderModal() {
    const root = document.getElementById('modal-root');
    if (!root) return;
    if (!stack.length) {
      root.innerHTML = '';
      document.body.classList.remove('modal-open');
      return;
    }
    const top = stack[stack.length - 1];
    root.innerHTML = `<div class="modal-backdrop ${top.className || ''}" onclick="Cafe.modal.backdrop(event)">
        <div class="modal ${top.modalClass || ''}" role="dialog" aria-modal="true">${top.html}</div>
      </div>`;
    document.body.classList.add('modal-open');
  }
  const modal = {
    open(html, opts = {}) {
      stack.push({ html, className: opts.className || '', modalClass: opts.modalClass || '', dismissable: opts.dismissable !== false, onClose: opts.onClose || null });
      renderModal();
    },
    replace(html, opts = {}) {
      while (stack.length) {
        const m = stack.pop();
        if (m.onClose) m.onClose();
      }
      modal.open(html, opts);
    },
    close() {
      const top = stack.pop();
      if (top && top.onClose) top.onClose();
      renderModal();
      pokePrintAgent();
    },
    closeAll() {
      while (stack.length) {
        const m = stack.pop();
        if (m.onClose) m.onClose();
      }
      renderModal();
      pokePrintAgent();
    },
    isOpen() { return stack.length > 0; },
    top() { return stack[stack.length - 1] || null; },
    backdrop(ev) {
      if (ev.target && ev.target.classList && ev.target.classList.contains('modal-backdrop')) {
        const top = stack[stack.length - 1];
        if (top && top.dismissable) modal.close();
      }
    },
  };

  /** Promise-based confirm dialog. Resolves true / false. */
  function confirmDialog({ title = 'Please confirm', message = '', okLabel = 'Confirm', cancelLabel = 'Cancel', danger = false }) {
    return new Promise((resolve) => {
      let done = false;
      let result = false; // set BEFORE closing: modal.close() triggers onClose synchronously
      const finish = (val) => { if (done) return; done = true; resolve(val); };
      modal.open(
        `<div class="modal-head"><h3>${esc(title)}</h3></div>
         <div class="modal-body"><p class="confirm-text">${message}</p></div>
         <div class="modal-foot">
           <button class="btn btn-ghost" onclick="Cafe.modal._confirmCancel()">${esc(cancelLabel)}</button>
           <button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" onclick="Cafe.modal._confirmOk()">${esc(okLabel)}</button>
         </div>`,
        { onClose: () => finish(result) }
      );
      modal._confirmOk = () => { result = true; modal._confirmOk = modal._confirmCancel = () => {}; modal.close(); finish(true); };
      modal._confirmCancel = () => { result = false; modal._confirmOk = modal._confirmCancel = () => {}; modal.close(); finish(false); };
    });
  }

  /** Promise-based manager PIN / approval prompt. Resolves pin string or null. */
  function askPin({ title = 'Manager approval', message = '', okLabel = 'Approve', optional = false, placeholder = 'Manager PIN' } = {}) {
    return new Promise((resolve) => {
      let done = false;
      let result = null; // set BEFORE closing: modal.close() triggers onClose synchronously
      const finish = (val) => { if (done) return; done = true; resolve(val); };
      modal.open(
        `<div class="modal-head"><h3>${esc(title)}</h3></div>
         <div class="modal-body">
           <p class="confirm-text">${esc(message)}</p>
           <input id="pin-prompt-input" class="input input-pin" type="password" inputmode="numeric" maxlength="6" placeholder="${esc(placeholder)}"
             onkeydown="if(event.key==='Enter')Cafe.modal._pinOk()">
           <div class="inline-error" id="pin-prompt-err"></div>
         </div>
         <div class="modal-foot">
           <button class="btn btn-ghost" onclick="Cafe.modal._pinCancel()">Cancel</button>
           <button class="btn btn-primary" onclick="Cafe.modal._pinOk()">${esc(okLabel)}</button>
         </div>`,
        { onClose: () => finish(result) }
      );
      setTimeout(() => { const el = document.getElementById('pin-prompt-input'); if (el) el.focus(); }, 50);
      modal._pinOk = () => {
        const val = (document.getElementById('pin-prompt-input').value || '').trim();
        if (!val && !optional) { document.getElementById('pin-prompt-err').textContent = 'Enter the manager PIN'; return; }
        result = val || null;
        modal._pinOk = modal._pinCancel = () => {};
        modal.close();
        finish(result);
      };
      modal._pinCancel = () => { result = null; modal._pinOk = modal._pinCancel = () => {}; modal.close(); finish(null); };
    });
  }

  function debounce(fn, ms = 200) {
    let t;
    return function (...args) { clearTimeout(t); t = setTimeout(() => fn.apply(this, args), ms); };
  }

  // ---------------------------------------------------------------- themes (Day / Warm dim / Night)
  const THEMES = [
    { id: 'day', name: 'Day', icon: '☀️', desc: 'Bright & warm' },
    { id: 'warm', name: 'Warm dim', icon: '🕯️', desc: 'Soft evening light' },
    { id: 'night', name: 'Night', icon: '🌙', desc: 'Dark mode' },
  ];
  const THEME_KEY = 'cafepos.theme';
  function readTheme() {
    try { const t = localStorage.getItem(THEME_KEY); if (THEMES.some((x) => x.id === t)) return t; } catch (e) { /* ignore */ }
    try { if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) return 'night'; } catch (e) { /* ignore */ }
    return 'day';
  }
  function applyTheme(id) {
    const t = THEMES.some((x) => x.id === id) ? id : 'day';
    document.documentElement.setAttribute('data-theme', t);
    try { document.documentElement.style.colorScheme = t === 'night' ? 'dark' : 'light'; } catch (e) { /* ignore */ }
    return t;
  }
  let themeId = applyTheme(readTheme());
  const theme = {
    list: THEMES,
    current() { return themeId; },
    info(id) { return THEMES.find((x) => x.id === (id || themeId)) || THEMES[0]; },
    icon() { return theme.info().icon; },
    apply() { applyTheme(themeId); },
    set(id) {
      themeId = applyTheme(id);
      try { localStorage.setItem(THEME_KEY, themeId); } catch (e) { /* ignore */ }
      if (typeof Cafe.render === 'function') Cafe.render();
      return theme.info();
    },
    cycle() {
      const order = ['day', 'warm', 'night'];
      const next = order[(order.indexOf(themeId) + 1) % order.length];
      const info = theme.set(next);
      toast(`${info.icon} ${info.name} theme`, 'info', 1400);
    },
    openPicker() {
      const cards = THEMES.map((t) => `<button class="theme-card ${t.id === themeId ? 'selected' : ''}" onclick="Cafe.theme.choose('${t.id}')">
          <span class="theme-swatch theme-swatch-${t.id}"></span>
          <span class="theme-card-name">${t.icon} ${esc(t.name)}</span>
          <small>${esc(t.desc)}</small>
        </button>`).join('');
      modal.open(`<div class="modal-head"><h3>🎨 Appearance</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
        <div class="modal-body"><p class="confirm-text">Choose how CafePOS looks on this device. Saved for this tablet / PC only.</p>
          <div class="theme-grid">${cards}</div></div>
        <div class="modal-foot"><span class="muted">Tip: the top-bar ☀/🌙 button cycles Day → Warm dim → Night.</span><button class="btn btn-ghost" onclick="Cafe.modal.close()">Close</button></div>`, { modalClass: 'modal-theme' });
    },
    choose(id) { modal.close(); theme.set(id); },
  };
  Cafe.theme = theme;

  Cafe.util = {
    esc, money, moneyPlain, parseMoney, centsToInput, todayStr, addDays, parseLocal, fmtClock,
    elapsedMinutes, elapsedText, elapsedShort, uid, roleLabel, roleIcon, METHOD_LABELS, METHOD_ICONS,
    toast, modal, confirmDialog, askPin, debounce,
  };
  // Convenience globals (used by inline HTML handlers and other modules)
  Object.assign(Cafe, Cafe.util);
  Cafe.esc = esc; Cafe.money = money; Cafe.toast = toast; Cafe.confirmDialog = confirmDialog; Cafe.askPin = askPin;
  Cafe.modal = modal;
})();
