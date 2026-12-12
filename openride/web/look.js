// The rider's look: one small JSON object (stored in settings.json as `look`, and shared in
// group rides). normalizeLook() fills in defaults and drops anything unknown; it mirrors
// clean_look() in openride/look.py, which validates the same object on the Python side.
//
// {
//   jersey: { pattern: 'panels', colors: ['#ff6a13', '#1d3557', '#ffffff'], number: 0, name: '' },
//   shorts: 'black',                                  // black | matched | bib
//   helmet: { color: '#f4f4f4', shape: 'road' },      // road | aero
//   glasses: 'dark',                                  // dark | mirror | gold | clear | none
//   socks: { color: '#f1f1f1', height: 'mid' },       // low | mid | high
//   shoes: '#f5f5f5',
//   skin: 'medium', ponytail: false,                  // skin: see SKIN_TONES
//   body: { height: 1.78, build: 'regular' },         // metres 1.50-2.05; slim | regular | strong
//   bike: { frame: '#d11f2f', wheels: 'deep', tape: '#111111' },   // wheels: shallow | deep | disc
// }

export const PATTERNS = ['plain', 'sash', 'hoops', 'chevron', 'panels', 'gradient'];
export const SHORTS = ['black', 'matched', 'bib'];
export const HELMETS = ['road', 'aero'];
export const GLASSES = ['dark', 'mirror', 'gold', 'clear', 'none'];
export const SOCKS = ['low', 'mid', 'high'];
export const BUILDS = ['slim', 'regular', 'strong'];
export const WHEELS = ['shallow', 'deep', 'disc'];
export const SKIN_TONES = { light: '#f1c9a8', fair: '#e2ae8a', medium: '#d39a76', tan: '#b07a52', brown: '#8a5a3a', dark: '#5a3a26' };
export const HEIGHT_MIN = 1.5, HEIGHT_MAX = 2.05;

export const DEFAULT_LOOK = Object.freeze({
  jersey: { pattern: 'panels', colors: ['#ff6a13', '#1d3557', '#ffffff'], number: 0, name: '' },
  shorts: 'black',
  helmet: { color: '#f4f4f4', shape: 'road' },
  glasses: 'dark',
  socks: { color: '#f1f1f1', height: 'mid' },
  shoes: '#f5f5f5',
  skin: 'medium',
  ponytail: false,
  body: { height: 1.78, build: 'regular' },
  bike: { frame: '#d11f2f', wheels: 'deep', tape: '#111111' },
});

const HEX = /^#[0-9a-f]{6}$/;
const col = (v, d) => (typeof v === 'string' && HEX.test(v.toLowerCase()) ? v.toLowerCase() : d);
const pick = (v, list, d) => (list.includes(v) ? v : d);
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});

// A complete, valid look from anything (missing or bad values take the defaults).
export function normalizeLook(l) {
  const L = obj(l), D = DEFAULT_LOOK;
  const j = obj(L.jersey), h = obj(L.helmet), s = obj(L.socks), b = obj(L.body), k = obj(L.bike);
  const colors = Array.isArray(j.colors) ? j.colors : [];
  let height = Number(b.height);
  if (!isFinite(height)) height = D.body.height;
  const number = Math.round(Math.min(999, Math.max(0, Number(j.number) || 0)));
  return {
    jersey: {
      pattern: pick(j.pattern, PATTERNS, D.jersey.pattern),
      colors: [0, 1, 2].map(i => col(colors[i], D.jersey.colors[i])),
      number,
      name: String(j.name || '').toUpperCase().replace(/[^A-Z0-9 .'-]/g, '').slice(0, 12),
    },
    shorts: pick(L.shorts, SHORTS, D.shorts),
    helmet: { color: col(h.color, D.helmet.color), shape: pick(h.shape, HELMETS, D.helmet.shape) },
    glasses: pick(L.glasses, GLASSES, D.glasses),
    socks: { color: col(s.color, D.socks.color), height: pick(s.height, SOCKS, D.socks.height) },
    shoes: col(L.shoes, D.shoes),
    skin: pick(L.skin, Object.keys(SKIN_TONES), D.skin),
    ponytail: L.ponytail === true,
    body: { height: Math.round(Math.min(HEIGHT_MAX, Math.max(HEIGHT_MIN, height)) * 100) / 100, build: pick(b.build, BUILDS, D.body.build) },
    bike: { frame: col(k.frame, D.bike.frame), wheels: pick(k.wheels, WHEELS, D.bike.wheels), tape: col(k.tape, D.bike.tape) },
  };
}

// The old two jersey colours (setKit) as a look.
export function kitLook(primary, secondary, base = DEFAULT_LOOK) {
  const l = normalizeLook(base);
  l.jersey.colors = [col(primary, l.jersey.colors[0]), col(secondary, l.jersey.colors[1]), l.jersey.colors[2]];
  return l;
}

// ------------------------------------------------------------------ editor --
// A compact "Your look" form for the Rider tab. Inputs carry no `name`, so they stay out of
// the settings form's own fields; onChange gets the whole normalised look on every edit.
const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const opts = (list, v) => list.map(o => `<option ${o === v ? 'selected' : ''}>${o}</option>`).join('');

export function mountLookEditor(el, look, onChange, makePreview) {
  let L = normalizeLook(look);
  el.classList.add('look-editor');
  el.innerHTML = `<b>Your look</b>
    <div class="look-grid">
      <label>Jersey<select data-k="jersey.pattern">${opts(PATTERNS, L.jersey.pattern)}</select></label>
      <label>Colours<span class="row">${[0, 1, 2].map(i => `<input type="color" data-k="jersey.colors.${i}" value="${L.jersey.colors[i]}">`).join('')}</span></label>
      <label>Number<input type="number" min="0" max="999" data-k="jersey.number" value="${L.jersey.number || ''}" placeholder="none"></label>
      <label>Name on back<input type="text" maxlength="12" data-k="jersey.name" value="${esc(L.jersey.name)}"></label>
      <label>Shorts<select data-k="shorts">${opts(SHORTS, L.shorts)}</select></label>
      <label>Helmet<span class="row"><select data-k="helmet.shape">${opts(HELMETS, L.helmet.shape)}</select><input type="color" data-k="helmet.color" value="${L.helmet.color}"></span></label>
      <label>Glasses<select data-k="glasses">${opts(GLASSES, L.glasses)}</select></label>
      <label>Socks<span class="row"><select data-k="socks.height">${opts(SOCKS, L.socks.height)}</select><input type="color" data-k="socks.color" value="${L.socks.color}"></span></label>
      <label>Shoes<input type="color" data-k="shoes" value="${L.shoes}"></label>
      <label>Skin<select data-k="skin">${opts(Object.keys(SKIN_TONES), L.skin)}</select></label>
      <label class="check"><input type="checkbox" data-k="ponytail" ${L.ponytail ? 'checked' : ''}> Ponytail</label>
      <label>Height (m)<input type="number" min="${HEIGHT_MIN}" max="${HEIGHT_MAX}" step="0.01" data-k="body.height" value="${L.body.height}"></label>
      <label>Build<select data-k="body.build">${opts(BUILDS, L.body.build)}</select></label>
      <label>Frame<input type="color" data-k="bike.frame" value="${L.bike.frame}"></label>
      <label>Wheels<select data-k="bike.wheels">${opts(WHEELS, L.bike.wheels)}</select></label>
      <label>Bar tape<input type="color" data-k="bike.tape" value="${L.bike.tape}"></label>
    </div>
    <div class="look-preview"></div>`;
  const read = () => {
    const raw = JSON.parse(JSON.stringify(L));
    for (const inp of el.querySelectorAll('[data-k]')) {
      const path = inp.dataset.k.split('.');
      let o = raw;
      for (const p of path.slice(0, -1)) o = o[p];
      const last = path[path.length - 1];
      o[last] = inp.type === 'checkbox' ? inp.checked : inp.type === 'number' ? Number(inp.value) : inp.value;
    }
    return normalizeLook(raw);
  };
  let preview = null;
  if (makePreview) preview = makePreview(el.querySelector('.look-preview'), L);
  el.addEventListener('input', () => { L = read(); if (preview) preview.setLook(L); onChange(L); });
  el.addEventListener('change', () => { L = read(); if (preview) preview.setLook(L); onChange(L); });
  return { get: () => L, dispose: () => preview && preview.dispose() };
}
