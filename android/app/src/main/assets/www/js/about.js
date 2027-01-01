/* CafePOS — About screen: developer credits, version, legal notice, open-source licenses.
 * Data comes from the public /api/about endpoint (server/about.py); a cached copy +
 * built-in fallback keep it working offline.
 */
(function () {
  const Cafe = window.Cafe;
  const { esc, modal } = Cafe;
  const api = Cafe.api;
  const CACHE_KEY = 'cafepos.about';

  const FALLBACK = {
    app: 'CafePOS',
    tagline: 'Coffee Shop POS',
    version: '',
    developer: {
      name: 'Floro Compe Jr.',
      email: 'orolfcompe@gmail.com',
      github: 'FloroCompeJR',
      github_url: 'https://github.com/FloroCompeJR',
    },
    copyright: '© 2027 Floro Compe Jr. All rights reserved.',
    license: 'Proprietary — All rights reserved',
    legal: [
      'Unauthorized copying, changing, distribution or resale of this software is prohibited without written permission.',
      'This software is provided "as is" without warranty of any kind.',
    ],
    licenses: [],
  };

  let cache = null;

  function readCache() {
    if (cache) return cache;
    try {
      const raw = localStorage.getItem(CACHE_KEY);
      if (raw) cache = JSON.parse(raw);
    } catch (e) { /* ignore */ }
    return cache;
  }

  function remember(data) {
    if (!data || typeof data !== 'object') return;
    cache = data;
    try { localStorage.setItem(CACHE_KEY, JSON.stringify(data)); } catch (e) { /* ignore */ }
    if (api.state) api.state.about = data;
  }

  function data() {
    return (api.state && api.state.about) || readCache() || FALLBACK;
  }

  async function load() {
    try {
      const r = await api.rawRequest('GET', '/api/about');
      if (r.ok && r.data) { remember(r.data); return r.data; }
    } catch (e) { /* offline — keep cache/fallback */ }
    return null;
  }

  /** Small credit line used on the login / pairing screens. */
  function creditHtml() {
    const d = data();
    const ver = d.version ? ` · v${esc(d.version)}` : '';
    return `${esc(d.copyright || '')}${ver} · <button class="link-btn about-link" type="button" onclick="Cafe.about.open()">About</button>`;
  }

  /** Footer line for the Admin screen. */
  function footerHtml() {
    const d = data();
    const dv = d.developer || {};
    return `CafePOS${d.version ? ' v' + esc(d.version) : ''} · ${esc(d.copyright || '')} · Developed by ${esc(dv.name || '')} ·
      <button class="link-btn" type="button" onclick="Cafe.about.open()">About, legal &amp; licenses</button>`;
  }

  async function open() {
    if (!(api.state && api.state.about)) await load();
    renderAbout(data());
  }

  function renderAbout(d) {
    const dv = d.developer || {};
    const legal = Array.isArray(d.legal) ? d.legal : [];
    modal.replace(`
      <div class="modal-head"><h3>ℹ️ About</h3><button class="icon-btn" type="button" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body about-body">
        <div class="about-hero">
          <div class="about-logo">☕</div>
          <div class="about-app">${esc(d.tagline || 'Coffee Shop POS')}</div>
          <div class="about-version">Version ${esc(d.version || '—')}</div>
        </div>
        <div class="about-grid">
          <div class="about-row"><span>Developed by</span><b>${esc(dv.name || '')}</b></div>
          <div class="about-row"><span>Email</span><b><a href="mailto:${esc(dv.email || '')}">${esc(dv.email || '')}</a></b></div>
          <div class="about-row"><span>GitHub</span><b><a href="${esc(dv.github_url || '#')}" target="_blank" rel="noopener">github.com/${esc(dv.github || '')}</a></b></div>
        </div>
        <div class="about-legal">
          <div class="about-legal-title"><span>── Legal ──</span></div>
          <p class="about-copy">${esc(d.copyright || '')}</p>
          ${legal.map((line) => `<p>${esc(line)}</p>`).join('')}
          <p class="about-license-line">Software license: ${esc(d.license || 'Proprietary — All rights reserved')}</p>
        </div>
        <p class="about-meta">CafePOS runs on the shop's local network — your data stays on your own computer.</p>
      </div>
      <div class="modal-foot about-foot">
        <button class="btn btn-ghost" type="button" onclick="Cafe.about.licenses()">📄 Open-source licenses</button>
        <button class="btn btn-primary" type="button" onclick="Cafe.modal.close()">Close</button>
      </div>`, { modalClass: 'modal-about' });
  }

  function licenses() {
    const d = data();
    const dv = d.developer || {};
    const list = Array.isArray(d.licenses) ? d.licenses : [];
    modal.replace(`
      <div class="modal-head"><h3>📄 Open-source licenses</h3><button class="icon-btn" type="button" onclick="Cafe.modal.close()">✕</button></div>
      <div class="modal-body about-body">
        <p class="confirm-text">CafePOS is built with these third-party components. Their licenses apply to those components only; the CafePOS application itself is proprietary software developed by <b>${esc(dv.name || '')}</b></p>
        ${list.length ? `<div class="license-list">
          ${list.map((l) => `<div class="license-row">
            <div class="license-info"><b>${esc(l.component)}</b><small>${esc(l.use || '')}</small></div>
            <span class="pill info">${esc(l.license)}</span>
            ${l.url ? `<a class="link-btn" href="${esc(l.url)}" target="_blank" rel="noopener">Website ↗</a>` : ''}
          </div>`).join('')}
        </div>` : '<div class="empty-state small">License list is not available offline yet — open About once while connected to the main POS.</div>'}
        <p class="admin-note">noVNC is licensed under the Mozilla Public License 2.0 — the full text is bundled at <code>vendor/novnc/LICENSE.txt</code>. See <code>THIRD_PARTY_LICENSES.md</code> in the source repository for more details.</p>
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" type="button" onclick="Cafe.about.open()">← Back to About</button>
        <button class="btn btn-primary" type="button" onclick="Cafe.modal.close()">Close</button>
      </div>`, { modalClass: 'modal-about' });
  }

  Cafe.about = { open, load, remember, data, creditHtml, footerHtml, licenses, FALLBACK };
})();
