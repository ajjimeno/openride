// Rider tab → Phone companion: turn it on, pair a phone with a QR code, list and remove phones.
// The phone page itself is openride/web/companion/ (served by its own LAN listener).
import qrcode from './vendor/qrcode.js';

const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ago = (t) => { if (!t) return 'never'; const s = Date.now() / 1000 - t; return s < 90 ? 'just now' : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`; };

export function initCompanionSettings({ toast }) {
  const box = document.querySelector('#companion-panel');
  const state = { status: null, timer: null, busy: false };
  if (!box) return state;

  async function api(method, path = '', body) {
    const r = await fetch('/api/companion' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(out.error || `${r.status}`);
    return out;
  }

  function qrSvg(text) {
    const q = qrcode(0, 'M'); q.addData(text); q.make();
    return q.createSvgTag({ cellSize: 5, margin: 15, scalable: true });
  }

  function render() {
    const s = state.status; if (!s) return;
    const p = s.pairing;
    const url = s.urls[0];
    box.innerHTML = `<h3>Phone companion</h3>
      <p class="hint">Use your phone as a remote and second screen while you ride: gears, ERG and workout intensity,
        pause, laps, and your numbers, the elevation profile, the map and the race around you.
        <b>It uses your local network only</b>: the phone talks straight to this computer over your Wi-Fi, nothing goes through
        the internet or any cloud service. The connection is plain HTTP on that network, so only turn it on at home or on
        a network you trust.</p>
      <div class="cp-row">
        <button id="cp-toggle" class="${s.enabled ? '' : 'primary'}">${s.enabled ? 'Turn off' : 'Turn on'}</button>
        <span class="hint">${s.enabled ? (s.listening ? `On · phones on your Wi-Fi can open <code>${esc(url || `port ${s.port}`)}</code>` : 'On, but not listening') : 'Off · openride is only reachable from this computer'}</span>
        ${s.listening ? `<button id="cp-pair" class="primary">${p ? 'New code' : 'Pair a phone'}</button>` : ''}
      </div>
      ${s.error ? `<p class="cp-error">${esc(s.error)}</p>` : ''}
      ${s.listening && !s.urls.length ? '<p class="cp-error">No local network found: connect this computer to Wi-Fi or Ethernet.</p>' : ''}
      ${p && p.urls.length ? `<div class="cp-pairing">
          <div class="cp-qr">${qrSvg(p.urls[0])}</div>
          <div><p>Scan with the phone's camera, or open <code>${esc(url)}</code> on the phone and enter</p>
            <div class="cp-code" id="cp-code">${esc(p.code)}</div>
            <p class="hint">The code works once and expires in <span id="cp-left">${p.expires_in}</span> s.
              Phone and computer must be on the same Wi-Fi. <button id="cp-cancel">Cancel</button></p></div>
        </div>` : ''}
      ${s.devices.length ? `<table class="cp-devices"><tr><th>Paired phones</th><th>Paired</th><th>Last seen</th><th></th></tr>
        ${s.devices.map(d => `<tr><td><i class="cp-dot ${d.connected ? 'on' : ''}"></i>${esc(d.name)}</td>
          <td>${d.created ? new Date(d.created * 1000).toLocaleDateString() : ''}</td><td>${d.connected ? 'connected' : ago(d.last_seen)}</td>
          <td><button data-revoke="${esc(d.id)}">Remove</button></td></tr>`).join('')}</table>` : ''}
      <p class="hint">Removing a phone signs it out at once. If the phone can't connect: both on the same Wi-Fi (not a guest
        network), and allow openride / Python when macOS or Windows asks about incoming connections.</p>`;
    const on = (sel, fn) => { const el = box.querySelector(sel); if (el) el.onclick = fn; };
    on('#cp-toggle', () => act(() => api('PUT', '', { enabled: !s.enabled })));
    on('#cp-pair', () => act(() => api('POST', '/pairing')));
    on('#cp-cancel', () => act(() => api('DELETE', '/pairing')));
    box.querySelectorAll('[data-revoke]').forEach(b => b.onclick = () => {
      const d = s.devices.find(x => x.id === b.dataset.revoke);
      if (confirm(`Remove ${d ? d.name : 'this phone'}? It has to be paired again to use it.`)) act(() => api('DELETE', `/devices/${b.dataset.revoke}`));
    });
  }

  async function act(fn) {
    if (state.busy) return;
    state.busy = true;
    try { const before = state.status; state.status = await fn(); announce(before, state.status); render(); }
    catch (e) { toast(`Phone companion: ${e.message}`, 5000); }
    finally { state.busy = false; schedule(); }
  }

  function announce(before, now) {
    if (!before || !now) return;
    const old = new Set(before.devices.map(d => d.id));
    for (const d of now.devices) if (!old.has(d.id)) toast(`Paired: ${d.name}`);
  }

  async function refresh() {
    try { const before = state.status; state.status = await api('GET'); announce(before, state.status); render(); }
    catch (e) { /* the server restarted: try again on the next tick */ }
  }

  // Poll while the Rider tab is open (pairing in progress, phones connecting), never otherwise.
  function schedule() {
    clearTimeout(state.timer);
    const visible = !document.querySelector('#tab-settings')?.classList.contains('hidden');
    if (!visible || !state.status || !state.status.enabled) return;
    state.timer = setTimeout(async () => { await refresh(); schedule(); }, state.status.pairing ? 1000 : 4000);
  }

  document.querySelector('nav button[data-tab=settings]')?.addEventListener('click', () => refresh().then(schedule));
  refresh();
  state.refresh = refresh;
  return state;
}
