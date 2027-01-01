/* CafePOS API layer: connection config, HTTP, offline action queue, WebSocket realtime sync */
(function () {
  const Cafe = window.Cafe;
  const { uid, toast } = Cafe;

  const LS = { conn: 'cafepos.conn', staff: 'cafepos.staff', queue: 'cafepos.queue', snapshot: 'cafepos.snapshot', prefs: 'cafepos.prefs' };

  function load(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (e) { return fallback; }
  }
  function save(key, value) {
    try {
      if (value == null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value));
    } catch (e) { /* storage full or private mode — ignore */ }
  }
  function saveSnapshotSoon(snapshot) {
    state.cachedAt = snapshot.cachedAt || Date.now();
    clearTimeout(saveSnapshotSoon._t);
    saveSnapshotSoon._t = setTimeout(() => save(LS.snapshot, snapshot), 250);
  }

  const cachedSnapshot = load(LS.snapshot, null);
  const state = {
    snapshot: cachedSnapshot && cachedSnapshot.snapshot ? cachedSnapshot.snapshot : cachedSnapshot,
    cachedAt: cachedSnapshot && cachedSnapshot.cachedAt || null,
    rev: 0,
    online: false,
    wsState: 'offline', // offline | connecting | online
    conn: load(LS.conn, null),         // { baseUrl, deviceToken, deviceId, deviceName, deviceKind, pairedAt }
    staff: load(LS.staff, null),       // { token, staff:{id,name,role}, permissions:[], expiresAt }
    queue: load(LS.queue, []),         // pending offline actions
    pendingPrintJobs: [],              // summary list from server (main POS only)
    printing: { activeJobId: null, dismissed: {} },
    lastHelloAt: null,
    lastMessageAt: 0,
    native: window.CafeNative || null,
    lastMutationAt: 0,
  };
  state.rev = state.snapshot ? state.snapshot.rev || 0 : 0;

  // ------------------------------------------------------------ tiny event bus
  const listeners = {};
  function on(event, fn) { (listeners[event] = listeners[event] || []).push(fn); return () => off(event, fn); }
  function off(event, fn) { listeners[event] = (listeners[event] || []).filter((f) => f !== fn); }
  function emit(event, payload) {
    (listeners[event] || []).slice().forEach((fn) => { try { fn(payload); } catch (e) { console.error('listener error', event, e); } });
    (listeners['*'] || []).slice().forEach((fn) => { try { fn(event, payload); } catch (e) { /* ignore */ } });
  }

  function baseUrl() {
    const b = state.conn && state.conn.baseUrl;
    if (b) return String(b).replace(/\/+$/, '');
    return ''; // same origin (served by the server)
  }
  function apiUrl(path) {
    if (/^https?:\/\//i.test(path)) return path;
    return baseUrl() + path;
  }
  function isFileOrigin() { return location.protocol === 'file:'; }
  function isStandaloneNative() { return !!state.native; }

  // ------------------------------------------------------------------- HTTP
  async function rawRequest(method, path, body, extra = {}) {
    const headers = { Accept: 'application/json', ...(extra.headers || {}) };
    if (state.conn && state.conn.deviceToken) headers['X-Device-Token'] = state.conn.deviceToken;
    if (state.staff && state.staff.token) headers['X-Staff-Token'] = state.staff.token;
    const init = { method, headers, cache: 'no-store' };
    if (body !== undefined && body !== null && method !== 'GET' && method !== 'HEAD') {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    let resp;
    try {
      resp = await fetch(apiUrl(path), init);
    } catch (e) {
      const err = new Error('no_connection');
      err.network = true;
      throw err;
    }
    let data = null;
    const text = await resp.text();
    if (text) { try { data = JSON.parse(text); } catch (e) { data = { raw: text }; } }
    return { status: resp.status, ok: resp.ok, data };
  }

  let authFixing = false;
  async function handleAuthFailure() {
    if (authFixing) return;
    authFixing = true;
    try {
      // First assume the staff session expired: drop it, keep the paired device and re-login.
      if (state.staff) {
        state.staff = null;
        save(LS.staff, null);
        emit('auth');
        emit('status');
        toast('Your session expired — please sign in again', 'warn');
        if (state.conn) reconnectNow();
        return;
      }
      // No staff session and still unauthorized → the device token is no longer valid.
      const wasPaired = !!state.conn;
      state.conn = null;
      save(LS.conn, null);
      state.snapshot = null;
      save(LS.snapshot, null);
      emit('auth');
      emit('status');
      emit('deviceLost');
      if (wasPaired) toast('This device is no longer paired. Ask the main POS for a new pairing code.', 'error', 5000);
    } finally {
      setTimeout(() => { authFixing = false; }, 500);
    }
  }

  async function request(method, path, body, opts = {}) {
    const resp = await rawRequest(method, path, body, opts);
    if (resp.status === 401 && opts.auth !== false && !opts.noAuthHandling) {
      handleAuthFailure();
    }
    return resp;
  }

  // --------------------------------------------------------- offline queue
  function persistQueue() { save(LS.queue, state.queue); emit('queue', state.queue); }
  function enqueue(action, opts = {}) {
    if (state.queue.some((q) => q.action_id === action.action_id)) return;
    state.queue.push(action);
    persistQueue();
    if (!opts.silent) toast(`Offline — saved "${action.label || action.path}" — it will sync when the connection returns`, 'warn', 3200);
  }
  function removeFromQueue(actionId) {
    state.queue = state.queue.filter((q) => q.action_id !== actionId);
    persistQueue();
  }

  /**
   * Perform a mutating request with idempotency + offline queueing.
   * opts: { label, queueable=true, actionId }
   */
  async function mutate(method, path, body, opts = {}) {
    const actionId = opts.actionId || uid();
    let url = path;
    let payload = body;
    if (method === 'DELETE') {
      url += (url.includes('?') ? '&' : '?') + 'action_id=' + encodeURIComponent(actionId);
    } else {
      payload = { ...(body || {}), action_id: actionId };
    }
    const action = { action_id: actionId, method, path: url, body: payload, label: opts.label || '', ts: Date.now() };

    if (opts.queueable !== false && !state.online) {
      enqueue(action);
      return { queued: true, offline: true };
    }
    let resp;
    try {
      resp = await rawRequest(method, url, payload);
    } catch (e) {
      if (opts.queueable !== false) {
        enqueue(action);
        return { queued: true, offline: true };
      }
      const err = new Error('No connection to the main POS');
      err.offline = true;
      throw err;
    }
    if (resp.status === 401) { handleAuthFailure(); }
    if (!resp.ok) {
      const data = resp.data || {};
      const err = new Error(data.message || `Request failed (${resp.status})`);
      err.status = resp.status;
      err.code = data.error || 'error';
      err.data = data;
      throw err;
    }
    state.lastMutationAt = Date.now();
    return resp.data;
  }

  // Replay queued offline actions in order. 2xx → remove; 409/4xx → drop & warn.
  let replaying = false;
  async function replayQueue() {
    if (replaying || !state.queue.length || !state.online) return;
    replaying = true;
    emit('replay', { active: true });
    const conflicts = [];
    let okCount = 0;
    for (const item of [...state.queue]) {
      if (!state.online || !state.queue.some((q) => q.action_id === item.action_id)) break;
      let resp;
      try {
        resp = await rawRequest(item.method, item.path, item.body);
      } catch (e) {
        break; // still offline — keep this and everything after it
      }
      if (resp.status === 401) { break; }
      if (resp.status >= 200 && resp.status < 300) {
        removeFromQueue(item.action_id);
        okCount++;
        continue;
      }
      removeFromQueue(item.action_id);
      const d = resp.data || {};
      conflicts.push({
        label: item.label || item.path,
        status: resp.status,
        code: d.error || '',
        message: d.message || `Action failed (${resp.status})`,
        order_no: d.order && d.order.order_no,
        order_id: d.order && d.order.id,
      });
      if (resp.status >= 500) break;
    }
    replaying = false;
    emit('replay', { active: false });
    if (okCount) toast(`${okCount} queued action${okCount > 1 ? 's were' : ' was'} synced to the main POS`, 'success', 3500);
    if (conflicts.length) {
      state.lastConflicts = conflicts;
      emit('conflicts', conflicts);
    }
  }

  // ----------------------------------------------------------------- WebSocket
  let ws = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let pingTimer = null;
  let heartbeatTimer = null;
  let manualClose = false;

  function wsUrl() {
    const base = baseUrl() || location.origin;
    const u = new URL(base);
    u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:';
    u.pathname = '/ws';
    u.search = '';
    if (state.conn && state.conn.deviceToken) u.searchParams.set('device_token', state.conn.deviceToken);
    if (state.staff && state.staff.token) u.searchParams.set('staff_token', state.staff.token);
    return u.toString();
  }

  function setWsState(v) {
    if (state.wsState === v) return;
    state.wsState = v;
    emit('status');
  }

  function closeWS() {
    manualClose = true;
    clearTimeout(reconnectTimer);
    if (ws) { try { ws.onclose = null; ws.close(); } catch (e) { /* ignore */ } ws = null; }
  }

  function scheduleReconnect(delay) {
    clearTimeout(reconnectTimer);
    const wait = delay != null ? delay : reconnectDelay;
    reconnectTimer = setTimeout(() => { connectWS(); }, wait);
    reconnectDelay = Math.min(5000, Math.max(1000, reconnectDelay * 1.6));
  }

  function connectWS() {
    if (!state.conn || !state.conn.deviceToken) return;
    if (isFileOrigin() && !state.conn.baseUrl) return;
    closeWS();
    manualClose = false;
    clearTimeout(reconnectTimer);
    setWsState('connecting');
    let socket;
    try { socket = new WebSocket(wsUrl()); } catch (e) { setWsState('offline'); scheduleReconnect(); return; }
    ws = socket;
    socket.onopen = () => {
      reconnectDelay = 1000;
      state.lastMessageAt = Date.now();
      // app-level ping so NAT / Wi-Fi idle timeouts don't silently kill the socket
      clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (ws === socket && socket.readyState === WebSocket.OPEN) {
          try { socket.send(JSON.stringify({ type: 'ping' })); } catch (e) { /* ignore */ }
        }
      }, 15000);
    };
    socket.onmessage = (ev) => {
      state.lastMessageAt = Date.now();
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      handleWsMessage(msg);
    };
    socket.onclose = (ev) => {
      if (ws === socket) ws = null;
      clearInterval(pingTimer);
      if (manualClose) return;
      const wasOnline = state.online;
      state.online = false;
      setWsState('offline');
      emit('status');
      if (ev.code === 4401) {
        handleAuthFailure();
        return;
      }
      if (wasOnline || ev.code !== 1000) scheduleReconnect();
    };
    socket.onerror = () => { /* onclose follows */ };
  }

  function reconnectNow() {
    reconnectDelay = 1000;
    if (!state.conn || !state.conn.deviceToken) return;
    if (isFileOrigin() && !state.conn.baseUrl) return;
    connectWS();
  }

  function handleWsMessage(msg) {
    if (msg.type === 'hello') {
      state.online = true;
      state.wsState = 'online';
      state.lastHelloAt = new Date();
      if (msg.snapshot) {
        state.snapshot = msg.snapshot;
        state.rev = msg.snapshot.rev || 0;
        saveSnapshotSoon({ snapshot: msg.snapshot, cachedAt: Date.now() });
      }
      emit('hello', msg);
      emit('state', { reason: 'hello', rev: state.rev, snapshot: state.snapshot });
      emit('status');
      if (isMainPos()) refreshPrintJobs();
      replayQueue();
    } else if (msg.type === 'state') {
      state.online = true;
      state.snapshot = msg.snapshot;
      state.rev = msg.rev;
      saveSnapshotSoon({ snapshot: msg.snapshot, cachedAt: Date.now() });
      emit('state', msg);
    } else if (msg.type === 'print_jobs') {
      state.pendingPrintJobs = msg.jobs || [];
      emit('print_jobs', state.pendingPrintJobs);
      if (isMainPos() && state.pendingPrintJobs.length) refreshPrintJobs();
    } else if (msg.type === 'ping') {
      // server heartbeat — send a pong so it knows we're alive
      if (ws && ws.readyState === WebSocket.OPEN) { try { ws.send(JSON.stringify({ type: 'pong' })); } catch (e) { /* ignore */ } }
    }
  }

  // Watchdog: if nothing arrived for 45s while "online", force a reconnect.
  heartbeatTimer = setInterval(() => {
    if (state.wsState === 'online' && state.lastMessageAt && Date.now() - state.lastMessageAt > 45000) {
      if (ws) { try { ws.close(); } catch (e) { /* ignore */ } }
    }
  }, 10000);

  // ------------------------------------------------------------- print jobs
  async function refreshPrintJobs() {
    if (!isMainPos() || !state.online) return;
    try {
      const resp = await rawRequest('GET', '/api/print/jobs?status=pending&limit=50');
      if (resp.ok && resp.data && Array.isArray(resp.data.jobs)) {
        state.pendingPrintJobs = resp.data.jobs;
        emit('print_jobs', state.pendingPrintJobs);
      }
    } catch (e) { /* ignore */ }
  }
  async function fetchPrintJob(jobId) {
    const resp = await rawRequest('GET', `/api/print/jobs/${jobId}`);
    if (!resp.ok) throw new Error((resp.data && resp.data.message) || 'Print job not found');
    return resp.data;
  }
  async function markPrintJob(jobId, status, error) {
    const resp = await rawRequest('POST', `/api/print/jobs/${jobId}`, { status, error: error || '' });
    if (!resp.ok) throw new Error((resp.data && resp.data.message) || 'Could not update print job');
    state.pendingPrintJobs = state.pendingPrintJobs.filter((j) => j.id !== jobId);
    emit('print_jobs', state.pendingPrintJobs);
    return resp.data;
  }

  // ------------------------------------------------------------------ session
  function isMainPos() { return !!(state.conn && state.conn.deviceKind === 'main_pos'); }
  function setConn(conn) {
    state.conn = conn;
    save(LS.conn, conn);
    emit('status');
  }
  function clearConn() {
    closeWS();
    state.conn = null;
    state.staff = null;
    save(LS.conn, null);
    save(LS.staff, null);
    emit('auth');
    emit('status');
  }
  function setStaff(session) {
    state.staff = session;
    save(LS.staff, session);
    emit('auth');
    emit('status');
  }
  function can(perm) {
    return !!(state.staff && Array.isArray(state.staff.permissions) && state.staff.permissions.includes(perm));
  }

  async function login(pin) {
    const body = { pin };
    if (state.conn && state.conn.deviceId) body.device_id = state.conn.deviceId;
    const resp = await rawRequest('POST', '/api/auth/login', body);
    if (!resp.ok) {
      const err = new Error((resp.data && resp.data.message) || 'Sign in failed');
      err.code = resp.data && resp.data.error;
      throw err;
    }
    const d = resp.data;
    const session = {
      token: d.staff_token, staff: d.staff, expiresAt: d.expires_at,
      permissions: derivePermissions(d.staff.role),
    };
    setStaff(session);
    reconnectNow();
    return d;
  }
  function derivePermissions(role) {
    const all = ['order', 'checkout', 'void_approve', 'kds', 'menu', 'tables', 'staff', 'devices', 'settings', 'reports', 'printers', 'discount'];
    if (role === 'admin' || role === 'manager') return all;
    if (role === 'cashier') return ['order', 'checkout', 'kds', 'discount'];
    if (role === 'barista') return ['kds'];
    if (role === 'server') return ['order', 'kds'];
    return [];
  }
  async function logout() {
    try { await rawRequest('POST', '/api/auth/logout', {}); } catch (e) { /* ignore */ }
    state.staff = null;
    save(LS.staff, null);
    emit('auth');
    emit('status');
    reconnectNow(); // stay connected as a device for the PIN screen / KDS
    return true;
  }

  // ------------------------------------------------------------ main POS local
  async function connectLocal() {
    if (isFileOrigin()) throw new Error('Local main POS is only available when opened from the server (http://127.0.0.1:8090)');
    const resp = await rawRequest('POST', '/api/devices/local', {});
    if (!resp.ok) {
      const err = new Error((resp.data && resp.data.message) || 'This computer is not the main POS');
      err.status = resp.status;
      throw err;
    }
    const d = resp.data;
    const conn = {
      baseUrl: '', deviceToken: d.device_token, deviceId: d.device.id, deviceName: d.device.name,
      deviceKind: d.device.kind, pairedAt: new Date().toISOString(),
    };
    setConn(conn);
    return d;
  }

  // ------------------------------------------------------- tablet pairing flow
  async function probe(base) {
    const url = String(base || '').replace(/\/+$/, '');
    const resp = await fetch(url + '/api/info', { cache: 'no-store' });
    if (!resp.ok) throw new Error('Server answered with ' + resp.status);
    return resp.json();
  }
  async function pairWithCode({ base, code, name, model, appVersion }) {
    const url = String(base || '').replace(/\/+$/, '');
    const resp = await fetch(url + '/api/devices/pair', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, name: name || undefined, model: model || '', app_version: appVersion || '1.0.0' }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.message || 'Pairing failed');
      err.code = data.error;
      throw err;
    }
    const conn = {
      baseUrl: url, deviceToken: data.device_token, deviceId: data.device.id, deviceName: data.device.name,
      deviceKind: data.device.kind, pairedAt: new Date().toISOString(),
    };
    state.staff = null;
    save(LS.staff, null);
    setConn(conn);
    return { conn, server: data.server };
  }

  /** Discover servers via the Android native UDP bridge (if available). */
  function nativeDiscover() {
    const bridge = state.native;
    if (!bridge || typeof bridge.discover !== 'function') return null;
    try {
      const raw = bridge.discover();
      const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
      return parsed && Array.isArray(parsed.servers) ? parsed.servers : [];
    } catch (e) { return []; }
  }
  function nativeDeviceName() {
    try { return state.native && state.native.getDeviceName ? state.native.getDeviceName() : ''; } catch (e) { return ''; }
  }
  function nativeAppVersion() {
    try { return state.native && state.native.getAppVersion ? state.native.getAppVersion() : ''; } catch (e) { return ''; }
  }
  function vibrate(ms) {
    try { if (state.native && state.native.vibrate) state.native.vibrate(ms || 30); else if (navigator.vibrate) navigator.vibrate(ms || 30); } catch (e) { /* ignore */ }
  }

  // --------------------------------------------------------------- lifecycle
  window.addEventListener('online', () => { reconnectNow(); });
  window.addEventListener('offline', () => {
    // The OS/browser already knows Wi-Fi dropped — reflect it immediately instead of
    // waiting for the WebSocket to time out; the socket close handler will retry.
    state.online = false;
    state.wsState = 'offline';
    emit('status');
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && state.conn && state.wsState !== 'online') reconnectNow();
  });

  Cafe.state = state;
  Cafe.bus = { on, off, emit };
  Cafe.api = {
    state, on, off, emit, rawRequest, request, mutate, enqueue, replayQueue, removeFromQueue,
    connectWS, closeWS, reconnectNow, refreshPrintJobs, fetchPrintJob, markPrintJob,
    login, logout, can, setConn, clearConn, setStaff, connectLocal, probe, pairWithCode,
    nativeDiscover, nativeDeviceName, nativeAppVersion, vibrate, baseUrl, apiUrl, isMainPos, isFileOrigin,
    save, load, LS,
  };
  // short aliases
  Cafe.on = on; Cafe.off = off; Cafe.emit = emit;
})();
