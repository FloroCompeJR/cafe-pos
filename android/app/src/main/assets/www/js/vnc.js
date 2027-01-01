/* CafePOS — Remote Screen (VNC over LAN) page.
 * Asks for an Admin/Manager PIN, exchanges it for a short-lived session token and
 * connects noVNC (vendored at /vendor/novnc) through CafePOS's WebSocket→TCP proxy.
 */
(function () {
  const $ = (id) => document.getElementById(id);
  const login = $('vnc-login');
  const screenEl = $('vnc-screen');
  const statusEl = $('vnc-status');
  const errEl = $('vnc-err');
  const msgEl = $('vnc-msg');
  const btnDisconnect = $('vnc-disconnect');
  const btnReconnect = $('vnc-reconnect');
  const btnFullscreen = $('vnc-fullscreen');
  let rfb = null;
  let connecting = false;
  let lastSession = null;
  let msgTimer = null;

  function setStatus(text, cls) {
    statusEl.textContent = text;
    statusEl.className = 'v-status' + (cls ? ' ' + cls : '');
  }
  function showMsg(text, ms) {
    msgEl.textContent = text;
    msgEl.style.display = text ? 'block' : 'none';
    clearTimeout(msgTimer);
    if (text && ms) msgTimer = setTimeout(() => { msgEl.style.display = 'none'; }, ms);
  }
  function showLogin(error) {
    login.classList.remove('hidden');
    btnDisconnect.classList.add('hidden');
    btnFullscreen.classList.add('hidden');
    if (error) errEl.textContent = error;
    setTimeout(() => { try { $('vnc-pin').focus(); } catch (e) { /* ignore */ } }, 50);
  }
  function hideLogin() {
    login.classList.add('hidden');
    btnDisconnect.classList.remove('hidden');
    btnFullscreen.classList.remove('hidden');
    btnReconnect.classList.add('hidden');
  }
  function teardown() {
    if (rfb) {
      const old = rfb;
      rfb = null;
      try { old.removeEventListener('disconnect', onRfbDisconnect); old.disconnect(); } catch (e) { /* ignore */ }
    }
  }
  function onRfbDisconnect(ev) {
    rfb = null; // already disconnected — just forget it (calling disconnect() again logs errors)
    setStatus('Disconnected', 'err');
    const clean = ev && ev.detail && ev.detail.clean;
    showLogin(clean ? '' : 'The connection to the remote screen ended. Check that the VNC server is running on the main POS PC and enabled in CafePOS, then try again.');
  }

  async function connect(pin, vncPassword, reuseSession) {
    if (connecting) return;
    connecting = true;
    errEl.textContent = '';
    $('vnc-submit').disabled = true;
    btnReconnect.disabled = true;
    setStatus('Connecting…');
    try {
      let session = reuseSession && lastSession;
      if (!session) {
        const headers = { 'Content-Type': 'application/json' };
        // reuse a signed-in POS device token when present (main POS browser), otherwise PIN only
        try { const conn = JSON.parse(localStorage.getItem('cafepos.conn') || 'null'); if (conn && conn.deviceToken) headers['X-Device-Token'] = conn.deviceToken; } catch (e) { /* ignore */ }
        const resp = await fetch('/api/remote/session', { method: 'POST', headers, body: JSON.stringify({ pin: pin || undefined }) });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.message || 'Could not start a remote session');
        session = data;
        lastSession = session;
      }
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${proto}//${location.host}${session.ws_path}`;
      const mod = await import('/vendor/novnc/core/rfb.js');
      const RFB = mod.default;
      if (!RFB) throw new Error('Remote screen library failed to load');
      teardown();
      hideLogin();
      setStatus('Connecting to VNC server…');
      const r = new RFB(screenEl, wsUrl, { credentials: { password: vncPassword || '' } });
      rfb = r;
      r.scaleViewport = true;
      r.clipViewport = false;
      r.resizeSession = false;
      r.focusOnClick = true;
      r.addEventListener('connect', () => { setStatus('Connected · ' + (session.host || 'VNC') + ':' + (session.port || ''), 'ok'); showMsg('Connected — you are viewing the main POS screen', 2500); });
      r.addEventListener('disconnect', onRfbDisconnect);
      r.addEventListener('securityfailure', (e) => { showMsg('VNC authentication failed' + (e && e.detail && e.detail.reason ? ': ' + e.detail.reason : ''), 4000); });
      r.addEventListener('credentialsrequired', () => {
        const pw = window.prompt ? window.prompt('VNC password required:') : '';
        if (pw !== null) { try { r.sendCredentials({ password: pw || '' }); } catch (e) { /* ignore */ } }
      });
    } catch (e) {
      teardown();
      setStatus('Disconnected', 'err');
      showLogin(e.message || 'Could not connect');
    } finally {
      connecting = false;
      $('vnc-submit').disabled = false;
      btnReconnect.disabled = false;
    }
  }

  $('vnc-form').addEventListener('submit', (ev) => {
    ev.preventDefault();
    lastSession = null;
    connect($('vnc-pin').value.trim(), $('vnc-pass').value, false);
  });
  btnDisconnect.addEventListener('click', () => {
    teardown();
    setStatus('Disconnected');
    lastSession = null;
    showLogin('');
  });
  btnReconnect.addEventListener('click', () => {
    if (lastSession) connect('', $('vnc-pass').value, true);
    else showLogin('');
  });
  btnFullscreen.addEventListener('click', () => {
    const el = document.documentElement;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (el.requestFullscreen) el.requestFullscreen().catch(() => {});
  });
})();
