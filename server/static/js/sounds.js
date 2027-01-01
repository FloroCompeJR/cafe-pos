/* CafePOS — customizable notification tones (WebAudio, no sound files needed, works offline).
 * Per-device settings in localStorage: master enable, volume, and a tone per event.
 * Events: new ticket, item ready, sale completed, bill requested, void/comp.
 */
(function () {
  const Cafe = window.Cafe;
  const { esc } = Cafe;
  const KEY = 'cafepos.sounds';

  const EVENTS = [
    ['ticket', '🔥', 'New ticket sent to bar / kitchen'],
    ['ready', '✅', 'Item or ticket marked ready'],
    ['sale', '💰', 'Sale completed / paid'],
    ['bill', '🧾', 'Bill requested'],
    ['void', '⚠️', 'Item voided / comped or bill voided'],
  ];

  const TONES = {
    chime: [
      { f: 880.0, t: 0.0, d: 0.22, g: 0.5 },
      { f: 1318.5, t: 0.13, d: 0.36, g: 0.42 },
    ],
    ding: [
      { f: 1174.7, t: 0.0, d: 0.5, g: 0.5 },
      { f: 2349.3, t: 0.0, d: 0.22, g: 0.12 },
    ],
    bell: [
      { f: 1568.0, t: 0.0, d: 0.65, g: 0.45 },
      { f: 2093.0, t: 0.02, d: 0.5, g: 0.16 },
    ],
    success: [
      { f: 659.3, t: 0.0, d: 0.14, g: 0.45 },
      { f: 880.0, t: 0.11, d: 0.14, g: 0.45 },
      { f: 1046.5, t: 0.22, d: 0.38, g: 0.5 },
    ],
    alert: [
      { f: 466.2, t: 0.0, d: 0.16, g: 0.35, type: 'square' },
      { f: 349.2, t: 0.18, d: 0.28, g: 0.35, type: 'square' },
    ],
    marimba: [
      { f: 523.3, t: 0.0, d: 0.2, g: 0.5 },
      { f: 659.3, t: 0.09, d: 0.2, g: 0.42 },
      { f: 784.0, t: 0.18, d: 0.3, g: 0.42 },
    ],
    soft: [
      { f: 587.3, t: 0.0, d: 0.3, g: 0.35 },
      { f: 587.3, t: 0.2, d: 0.4, g: 0.25 },
    ],
    none: [],
  };
  const TONE_LABELS = {
    chime: 'Chime', ding: 'Ding', bell: 'Bell', success: 'Success arpeggio', alert: 'Alert buzz', marimba: 'Marimba', soft: 'Soft knock', none: 'Silent',
  };

  const DEFAULT = {
    enabled: true,
    volume: 0.7,
    events: {
      ticket: { enabled: true, tone: 'chime' },
      ready: { enabled: true, tone: 'ding' },
      sale: { enabled: true, tone: 'success' },
      bill: { enabled: true, tone: 'bell' },
      void: { enabled: false, tone: 'alert' },
    },
  };

  function load() {
    let stored = null;
    try { stored = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { stored = null; }
    const out = JSON.parse(JSON.stringify(DEFAULT));
    if (stored && typeof stored === 'object') {
      out.enabled = stored.enabled !== false;
      const v = Number(stored.volume);
      out.volume = isFinite(v) ? Math.max(0, Math.min(1, v)) : DEFAULT.volume;
      if (stored.events && typeof stored.events === 'object') {
        for (const [ev] of EVENTS) {
          const s = stored.events[ev];
          if (s && typeof s === 'object') {
            out.events[ev] = {
              enabled: s.enabled !== false,
              tone: TONES[s.tone] ? s.tone : DEFAULT.events[ev].tone,
            };
          }
        }
      }
    }
    return out;
  }
  function save(settings) {
    try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch (e) { /* ignore */ }
  }

  let audioCtx = null;
  function ensureCtx() {
    if (audioCtx) return audioCtx;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    try { audioCtx = new AC(); } catch (e) { audioCtx = null; }
    return audioCtx;
  }
  function unlock() {
    const ctx = ensureCtx();
    if (ctx && ctx.state === 'suspended') { ctx.resume().catch(() => {}); }
  }
  document.addEventListener('pointerdown', unlock, { passive: true });
  document.addEventListener('keydown', unlock, { passive: true });

  function synth(toneName, volume) {
    const notes = TONES[toneName];
    if (!notes || !notes.length) return;
    const ctx = ensureCtx();
    if (!ctx) return;
    if (ctx.state === 'suspended') { ctx.resume().catch(() => {}); }
    const master = Math.max(0, Math.min(1, Number(volume)));
    if (master <= 0) return;
    const t0 = ctx.currentTime + 0.02;
    for (const n of notes) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = n.type || 'sine';
      osc.frequency.setValueAtTime(n.f, t0 + n.t);
      if (n.slideTo) osc.frequency.exponentialRampToValueAtTime(n.slideTo, t0 + n.t + n.d);
      gain.gain.setValueAtTime(0.0001, t0 + n.t);
      gain.gain.exponentialRampToValueAtTime(Math.max(0.0001, n.g * master), t0 + n.t + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + n.t + n.d);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0 + n.t);
      osc.stop(t0 + n.t + n.d + 0.06);
    }
  }

  /** Play the tone configured for an event ("ticket", "ready", "sale", "bill", "void"). */
  function play(event) {
    try {
      const s = load();
      if (!s.enabled) return;
      const ev = s.events[event];
      if (!ev || !ev.enabled || ev.tone === 'none') return;
      // ignore the echo of our own action (the device that made the change just showed a toast)
      if (Cafe.state && Cafe.state.lastMutationAt && Date.now() - Cafe.state.lastMutationAt < 1500) return;
      synth(ev.tone, s.volume);
    } catch (e) { /* never break the UI for a sound */ }
  }

  function previewTone(toneName, volume) {
    // called from the settings modal: bypass the own-action filter
    synth(TONES[toneName] ? toneName : 'none', volume == null ? 0.7 : volume);
  }

  function previewEvent(event) {
    const s = readForm();
    const ev = s.events[event];
    if (ev && ev.enabled && ev.tone !== 'none') previewTone(ev.tone, s.volume);
  }

  function readForm() {
    const enabled = !!(document.getElementById('snd-enabled') || {}).checked;
    const volEl = document.getElementById('snd-volume');
    const volume = volEl ? Math.max(0, Math.min(1, Number(volEl.value) / 100)) : 0.7;
    const events = {};
    for (const [ev] of EVENTS) {
      const en = document.getElementById('snd-en-' + ev);
      const tn = document.getElementById('snd-tone-' + ev);
      events[ev] = { enabled: !!(en && en.checked), tone: tn && TONES[tn.value] ? tn.value : 'chime' };
    }
    return { enabled, volume, events };
  }

  function open() {
    const s = load();
    const rows = EVENTS.map(([ev, icon, label]) => {
      const cfg = s.events[ev];
      const opts = Object.keys(TONES).map((t) => `<option value="${t}" ${cfg.tone === t ? 'selected' : ''}>${esc(TONE_LABELS[t] || t)}</option>`).join('');
      return `<div class="snd-row">
        <div class="snd-row-label"><span class="snd-icon">${icon}</span><div><b>${esc(label)}</b><small class="muted">${ev === 'ticket' ? 'order sent to the bar/kitchen' : ev === 'ready' ? 'from the KDS' : ev === 'sale' ? 'after checkout' : ev === 'bill' ? 'guest asks for the bill' : 'manager approve'}</small></div></div>
        <label class="snd-check"><input type="checkbox" id="snd-en-${ev}" ${cfg.enabled ? 'checked' : ''}> On</label>
        <select class="input input-sm snd-select" id="snd-tone-${ev}" onchange="Cafe.sounds.previewEvent('${ev}')">${opts}</select>
        <button class="btn btn-ghost btn-sm" type="button" onclick="Cafe.sounds.previewEvent('${ev}')">▶ Test</button>
      </div>`;
    }).join('');
    Cafe.modal.open(`
      <div class="modal-head"><h3>🔔 Sounds &amp; notification tones</h3><button class="icon-btn" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body">
        <p class="confirm-text">Each device plays a short tone for live events. Pick a tone per event — these settings are saved on this device only.</p>
        <div class="snd-master">
          <label class="snd-check"><input type="checkbox" id="snd-enabled" ${s.enabled ? 'checked' : ''} onchange="Cafe.sounds.updateVolumeLabel()"> <b>Sounds enabled</b></label>
          <label class="snd-vol">Volume <input type="range" id="snd-volume" min="0" max="100" value="${Math.round(s.volume * 100)}" oninput="Cafe.sounds.updateVolumeLabel()"> <span id="snd-volume-label">${Math.round(s.volume * 100)}%</span></label>
        </div>
        <div class="snd-list">${rows}</div>
      </div>
      <div class="modal-foot">
        <span class="muted">Your own actions stay silent to avoid double beeps.</span>
        <button class="btn btn-ghost" type="button" onclick="Cafe.modal.close()">Cancel</button>
        <button class="btn btn-primary" type="button" onclick="Cafe.sounds.saveForm()">💾 Save tones</button>
      </div>`, { modalClass: 'modal-sounds' });
  }

  function updateVolumeLabel() {
    const el = document.getElementById('snd-volume');
    const lab = document.getElementById('snd-volume-label');
    if (el && lab) lab.textContent = el.value + '%';
  }

  function saveForm() {
    const s = readForm();
    save(s);
    Cafe.modal.close();
    Cafe.toast('Notification tones saved for this device', 'success', 1800);
    previewTone(s.events.sale.tone, s.volume);
  }

  Cafe.sounds = {
    EVENTS, TONES, TONE_LABELS, DEFAULT, load, save, play, previewEvent, previewTone, open, readForm, saveForm, updateVolumeLabel, unlock,
  };
})();
