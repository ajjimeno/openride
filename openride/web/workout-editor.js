// Workout editor: build a structured workout from blocks, preview it, save it as a .zwo.
// The model is the server's (openride/workout_editor.py): powers are FTP fractions, durations
// seconds. Values the rider doesn't touch go back to the server exactly as they came, so
// load → save keeps everything the .zwo parser understands. The server validates again.

const TYPES = {
  warmup: { label: 'Warm-up', ramp: true, def: { duration: 600, power_low: 0.45, power_high: 0.75 } },
  steady: { label: 'Steady', def: { duration: 300, power: 0.75 } },
  ramp: { label: 'Ramp', ramp: true, def: { duration: 300, power_low: 0.6, power_high: 0.9 } },
  intervals: { label: 'Intervals', def: { repeat: 5, on_duration: 180, on_power: 1.05, off_duration: 120, off_power: 0.5 } },
  cooldown: { label: 'Cool-down', ramp: true, def: { duration: 300, power_low: 0.65, power_high: 0.4 } },
  free: { label: 'Free ride', def: { duration: 600 } },
  max: { label: 'Max effort', def: { duration: 30 } },
};
const LIMITS = { name: 80, author: 80, description: 4000, tag: 40, blocks: 500, segments: 2000, blockS: 6 * 3600,
  totalS: 12 * 3600, repeat: 100, power: 3, cadMin: 30, cadMax: 200 };
const CTRL = /[\x00-\x1f\x7f]/, CTRL_ML = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/;

const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const fmtS = (s) => s >= 3600 ? `${Math.floor(s / 3600)} h` : s >= 60 ? `${Math.floor(s / 60)} min` : `${Math.floor(s)} s`;
export function fmtDur(s) {
  if (!isNum(s)) return '';
  const r = Math.round(s), h = Math.floor(r / 3600), m = Math.floor(r % 3600 / 60), sec = String(r % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}
// "m:ss", "h:mm:ss", "90s", "5m", "1h30m", or a plain number of minutes
export function parseDur(t) {
  t = String(t).trim().toLowerCase().replace(/\s+/g, '');
  if (!t) return NaN;
  if (/^\d+(\.\d+)?$/.test(t)) return Math.round(Number(t) * 60);
  if (/^\d+(:\d{1,2}){1,2}$/.test(t)) {
    const p = t.split(':').map(Number);
    if (p.slice(1).some(x => x > 59)) return NaN;
    return p.reduce((a, x) => a * 60 + x, 0);
  }
  const m = t.match(/^(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?:in)?)?(?:(\d+(?:\.\d+)?)s(?:ec)?)?$/);
  if (!m || !(m[1] || m[2] || m[3])) return NaN;
  return Math.round((Number(m[1] || 0) * 3600) + Number(m[2] || 0) * 60 + Number(m[3] || 0));
}
const pct = (f) => isNum(f) ? String(Math.round(f * 10000) / 100) : '';

// The segments a block list plays, as the server's parser makes them (for the chart and TSS).
export function segmentsOf(blocks) {
  const out = [];
  blocks.forEach((b, bi) => {
    const T = TYPES[b.type]; if (!T) return;
    if (b.type === 'intervals') {
      const n = isNum(b.repeat) ? Math.max(0, Math.floor(b.repeat)) : 0;
      for (let k = 0; k < n; k++) {
        out.push({ kind: 'steady', duration: b.on_duration, start: b.on_power, end: b.on_power, label: `Interval ${k + 1}/${n}`, block: bi });
        out.push({ kind: 'steady', duration: b.off_duration, start: b.off_power, end: b.off_power,
          label: b.off_power < b.on_power ? 'Recover' : `Surge ${k + 1}/${n}`, block: bi });
      }
    } else if (b.type === 'free' || b.type === 'max') {
      out.push({ kind: 'free', duration: b.duration, start: 0, end: 0, label: T.label, block: bi });
    } else if (T.ramp) {
      out.push({ kind: 'ramp', duration: b.duration, start: b.power_low, end: b.power_high, label: T.label, block: bi });
    } else {
      out.push({ kind: 'steady', duration: b.duration, start: b.power, end: b.power, label: '', block: bi });
    }
  });
  return out.filter(s => isNum(s.duration) && s.duration > 0 && (s.kind === 'free' || (isNum(s.start) && isNum(s.end))));
}

// Same estimate as workout.estimate_tss: free ride counts as 75% FTP, max efforts as FTP.
export function stress(segs) {
  let total = 0, dur = 0;
  for (const s of segs) {
    const i2 = s.kind === 'free' ? (s.label === 'Max effort' ? 1 : 0.75 ** 2) : (s.start * s.start + s.start * s.end + s.end * s.end) / 3;
    total += s.duration * i2; dur += s.duration;
  }
  return { duration: dur, tss: Math.round(total / 3600 * 100), if: dur ? Math.sqrt(total / dur) : 0 };
}

// Mirrors workout_editor.validate (messages too); the server has the last word.
export function validate(m) {
  const errs = [], err = (field, message) => errs.push({ field, message });
  const cap = (k) => k[0].toUpperCase() + k.slice(1);
  for (const [k, lim, ml] of [['name', LIMITS.name], ['author', LIMITS.author], ['description', LIMITS.description, true]]) {
    const v = (m[k] || '').trim();
    if (v.length > lim) err(k, `${cap(k)} is too long (at most ${lim} characters)`);
    if ((ml ? CTRL_ML : CTRL).test(v)) err(k, `${cap(k)} contains control characters`);
  }
  if (!(m.name || '').trim()) err('name', 'Give the workout a name');
  if ((m.tags || []).some(t => t.length > LIMITS.tag)) err('tags', `Tags must be text of at most ${LIMITS.tag} characters`);
  if (!m.blocks.length) { err('blocks', 'Add at least one block'); return errs; }
  if (m.blocks.length > LIMITS.blocks) { err('blocks', `Too many blocks (at most ${LIMITS.blocks})`); return errs; }
  let total = 0, nseg = 0;
  m.blocks.forEach((b, i) => {
    const w = `blocks.${i}`, what = `Block ${i + 1} (${TYPES[b.type].label})`;
    const dur = (k, lo, label) => { if (!isNum(b[k]) || b[k] < lo || b[k] > LIMITS.blockS) err(`${w}.${k}`, `${what}: ${label} must be between ${lo ? fmtS(lo) : '0 s'} and ${fmtS(LIMITS.blockS)}`); };
    const pw = (k, label) => { if (!isNum(b[k]) || b[k] < 0 || b[k] > LIMITS.power) err(`${w}.${k}`, `${what}: ${label} must be between 0 and ${LIMITS.power * 100}% FTP`); };
    const cad = (k, label) => { const v = b[k]; if (v != null && v !== 0 && (!isNum(v) || v < LIMITS.cadMin || v > LIMITS.cadMax)) err(`${w}.${k}`, `${what}: ${label} must be ${LIMITS.cadMin}–${LIMITS.cadMax} rpm, or empty`); };
    if (b.type === 'intervals') {
      if (!Number.isInteger(b.repeat) || b.repeat < 1 || b.repeat > LIMITS.repeat) err(`${w}.repeat`, `${what}: repeats must be a whole number from 1 to ${LIMITS.repeat}`);
      dur('on_duration', 1, 'on time'); pw('on_power', 'on power'); dur('off_duration', 0, 'off time'); pw('off_power', 'off power');
      cad('cadence', 'on cadence'); cad('cadence_resting', 'off cadence');
      const r = Number.isInteger(b.repeat) ? b.repeat : 1;
      total += r * ((b.on_duration || 0) + (b.off_duration || 0)); nseg += 2 * r;
    } else {
      dur('duration', 1, 'duration');
      if (TYPES[b.type].ramp) { pw('power_low', 'start power'); pw('power_high', 'end power'); }
      else if (b.type === 'steady') pw('power', 'power');
      cad('cadence', 'cadence');
      total += b.duration || 0; nseg += 1;
    }
  });
  if (total > LIMITS.totalS) err('blocks', `The workout is too long (${fmtS(total)}; at most ${fmtS(LIMITS.totalS)})`);
  if (nseg > LIMITS.segments) err('blocks', `Too many intervals (${nseg} segments; at most ${LIMITS.segments})`);
  return errs;
}

function newBlock(type, from = null) {
  const b = { type, ...structuredClone(TYPES[type].def), cadence: null };
  if (type === 'intervals') b.cadence_resting = null;
  if (from) {   // changing a block's type keeps what still makes sense
    const d = from.type === 'intervals' ? from.on_duration : from.duration;
    const p = from.power ?? from.on_power ?? from.power_high;
    if (isNum(d)) { if (type === 'intervals') b.on_duration = d; else b.duration = d; }
    if (isNum(p)) {
      if (type === 'steady') b.power = p;
      else if (type === 'intervals') b.on_power = p;
      else if (TYPES[type].ramp) b.power_high = type === 'cooldown' ? b.power_high : p;
    }
    b.cadence = from.cadence ?? null;
  }
  return b;
}

export function initWorkoutEditor({ app, toast, drawWorkout, zoneColor, esc, categories, loadWorkouts, updateSelection }) {
  const dlg = document.createElement('div');
  dlg.id = 'workout-editor'; dlg.className = 'modal hidden';
  dlg.setAttribute('role', 'dialog'); dlg.setAttribute('aria-modal', 'true'); dlg.setAttribute('aria-labelledby', 'we-title');
  document.body.appendChild(dlg);

  let m = null, id = null, extraTags = [], copied = false, saved = '', sel = -1, showErrs = false, busy = false;
  const q = (s) => dlg.querySelector(s);
  const ftp = () => app.ftp || 200;
  const watts = (f) => isNum(f) ? `${Math.round(f * ftp())} W` : '';
  const snapshot = () => JSON.stringify(m);

  async function open(wid = null, { duplicate = false } = {}) {
    id = null; sel = -1; showErrs = false; copied = !!wid;
    if (wid) {
      const r = await fetch(`/api/workouts/${encodeURIComponent(wid)}/edit`);
      if (!r.ok) { toast('Could not open that workout'); return; }
      const j = await r.json();
      m = { name: j.name, description: j.description, author: j.author, tags: j.tags, blocks: j.blocks };
      if (duplicate || j.builtin) m.name = copyName(j.name);
      else { id = j.id; copied = false; }
    } else {
      m = { name: '', description: '', author: '', tags: [], blocks: [newBlock('warmup'), newBlock('steady'), newBlock('cooldown')] };
    }
    extraTags = m.tags.slice(1);   // the category is the first tag; any others are kept as they are
    saved = wid && !id ? '' : snapshot();   // a duplicate is unsaved from the start
    dlg.classList.remove('hidden');   // visible first: the chart sizes itself to the dialog
    render();
    q('#we-name').focus();
    if (!id && wid) q('#we-name').select();
  }

  function copyName(name) {
    const taken = new Set(app.workouts.filter(w => !w.builtin).map(w => w.name.toLowerCase()));
    const base = `${name} (copy`.slice(0, LIMITS.name - 4);
    for (let k = 1; ; k++) {
      const n = k === 1 ? `${base})` : `${base} ${k})`;
      if (!taken.has(n.toLowerCase())) return n;
    }
  }

  function close(force = false) {
    if (!force && snapshot() !== saved && !confirm('Discard the changes to this workout?')) return;
    dlg.classList.add('hidden'); dlg.innerHTML = ''; m = null;
  }

  // ---------------------------------------------------------------- render --
  function render() {
    const cat = m.tags[0] || '';
    dlg.innerHTML = `<div class="box wide we-box">
      <h2 id="we-title">${id ? 'Edit workout' : copied ? 'Duplicate workout' : 'New workout'}</h2>
      <div class="we-meta form">
        <label class="we-wide">Name<input id="we-name" maxlength="${LIMITS.name}" value="${esc(m.name)}" autocomplete="off" required></label>
        <label>Category<input id="we-cat" maxlength="${LIMITS.tag}" list="we-cats" value="${esc(cat)}" autocomplete="off" placeholder="optional"></label>
        <label>Author<input id="we-author" maxlength="${LIMITS.author}" value="${esc(m.author)}" placeholder="optional"></label>
        <label class="we-full">Description<textarea id="we-desc" rows="2" maxlength="${LIMITS.description}" placeholder="What the session is for, how to ride it">${esc(m.description)}</textarea></label>
        <datalist id="we-cats">${categories.map(c => `<option value="${esc(c)}">`).join('')}</datalist>
      </div>
      <div class="we-preview"><canvas id="we-chart" aria-label="Workout profile"></canvas><div id="we-sum" class="we-sum" aria-live="polite"></div></div>
      <div class="we-add" role="group" aria-label="Add a block">${Object.entries(TYPES).map(([t, T]) =>
        `<button data-add="${t}" title="Add a ${T.label.toLowerCase()} block${sel >= 0 ? ' after the selected one' : ''}">+ ${T.label}</button>`).join('')}</div>
      <ol id="we-blocks" class="we-blocks" aria-label="Blocks"></ol>
      <p class="hint we-keys">Durations as m:ss (or 5m, 30s, 1h). Drag ⠿ or Alt+↑/↓ to reorder · Ctrl+S saves · Esc closes. Watts for your FTP of ${ftp()} W.</p>
      <ul id="we-errs" class="we-errs" aria-live="polite"></ul>
      <div class="we-foot"><button data-act="export" data-fmt="zwo" title="Download this workout as a .zwo file">Export .zwo</button>
        <button data-act="export" data-fmt="erg" title="Download as .erg (watts at your FTP)">.erg</button>
        <button data-act="export" data-fmt="mrc" title="Download as .mrc (% of FTP)">.mrc</button>
        <span class="sep"></span><button data-act="cancel">Cancel</button><button class="primary" data-act="save">${id ? 'Save' : 'Save workout'}</button></div></div>`;
    renderBlocks();
    refresh();
  }

  function field(b, i, f, label, kind) {
    const v = b[f], aria = `Block ${i + 1} ${label}`;
    if (kind === 'dur') return `<label class="we-f"><span>${label}</span><input data-f="${f}" data-k="dur" class="we-dur" value="${fmtDur(v)}"
      placeholder="m:ss" autocomplete="off" aria-label="${aria}"></label>`;
    if (kind === 'pct') return `<label class="we-f"><span>${label}</span><span class="we-pct"><input data-f="${f}" data-k="pct" type="number"
      inputmode="decimal" min="0" max="300" step="any" value="${pct(v)}" aria-label="${aria} (% FTP)"><i>%</i></span><small data-w="${f}">${watts(v)}</small></label>`;
    if (kind === 'cad') return `<label class="we-f we-cad"><span>${label}</span><input data-f="${f}" data-k="cad" type="number" inputmode="numeric"
      min="30" max="200" step="1" placeholder="any" value="${v ?? ''}" aria-label="${aria} (rpm, optional)"></label>`;
    return `<label class="we-f we-rep"><span>${label}</span><input data-f="${f}" data-k="int" type="number" inputmode="numeric" min="1" max="100"
      step="1" value="${v ?? ''}" aria-label="${aria}"></label>`;
  }

  function rowHtml(b, i) {
    const T = TYPES[b.type], n = m.blocks.length;
    let f = '';
    if (b.type === 'intervals') {
      f = field(b, i, 'repeat', 'Repeats', 'int') + field(b, i, 'on_duration', 'On', 'dur') + field(b, i, 'on_power', 'On power', 'pct')
        + field(b, i, 'off_duration', 'Off', 'dur') + field(b, i, 'off_power', 'Off power', 'pct')
        + field(b, i, 'cadence', 'On rpm', 'cad') + field(b, i, 'cadence_resting', 'Off rpm', 'cad');
    } else {
      f = field(b, i, 'duration', 'Duration', 'dur');
      if (T.ramp) f += field(b, i, 'power_low', 'From', 'pct') + field(b, i, 'power_high', 'To', 'pct');
      else if (b.type === 'steady') f += field(b, i, 'power', 'Power', 'pct');
      else f += `<span class="we-f we-note">${b.type === 'free' ? 'Trainer follows the road (no ERG)' : 'All out, no ERG'}</span>`;
      f += field(b, i, 'cadence', 'Cadence', 'cad');
    }
    const types = Object.entries(TYPES).map(([t, x]) => `<option value="${t}"${t === b.type ? ' selected' : ''}>${x.label}</option>`).join('');
    return `<li class="we-block${i === sel ? ' sel' : ''}" data-i="${i}">
      <span class="we-handle" title="Drag to reorder" aria-hidden="true">⠿</span><i class="we-sw"></i>
      <div class="we-main"><div class="we-head"><select data-f="type" aria-label="Block ${i + 1} type">${types}</select><span class="we-tot"></span></div>
        <div class="we-fields">${f}</div><div class="we-err" role="alert"></div></div>
      <div class="we-tools">
        <button data-act="up" title="Move up (Alt+↑)" aria-label="Move block ${i + 1} up"${i === 0 ? ' disabled' : ''}>↑</button>
        <button data-act="down" title="Move down (Alt+↓)" aria-label="Move block ${i + 1} down"${i === n - 1 ? ' disabled' : ''}>↓</button>
        <button data-act="dup" title="Duplicate" aria-label="Duplicate block ${i + 1}">⧉</button>
        <button data-act="del" title="Remove" aria-label="Remove block ${i + 1}">✕</button></div></li>`;
  }

  function renderBlocks(focus = null) {
    const ol = q('#we-blocks');
    ol.innerHTML = m.blocks.length ? m.blocks.map(rowHtml).join('') : '<li class="hint we-empty">No blocks yet: add one above.</li>';
    if (focus) {
      const el = ol.querySelector(`.we-block[data-i="${focus.i}"] ${focus.sel}`) || ol.querySelector(`.we-block[data-i="${focus.i}"] select`);
      el?.focus();
    }
  }

  // live parts: chart, totals, watts, block totals, error messages
  function refresh() {
    const segs = segmentsOf(m.blocks), s = stress(segs);
    const canvas = q('#we-chart');
    if (segs.length) {
      drawWorkout(canvas, segs);
      if (sel >= 0) {   // outline the selected block
        const g = canvas.getContext('2d'), W = canvas.clientWidth, H = canvas.clientHeight;
        let t = 0, a = null, b = 0;
        for (const x of segs) { if (x.block === sel) { a ??= t; b = t + x.duration; } t += x.duration; }
        if (a != null) { g.strokeStyle = '#fff'; g.lineWidth = 2; g.strokeRect(a / t * W + 1, 1, (b - a) / t * W - 2, H - 2); }
      }
    } else canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    q('#we-sum').innerHTML = `<span><b>${fmtDur(s.duration) || '0:00'}</b> total</span><span><b>${s.tss}</b> TSS</span>
      <span><b>${s.if.toFixed(2)}</b> IF</span><span><b>${m.blocks.length}</b> block${m.blocks.length === 1 ? '' : 's'}</span><span class="hint">est. at FTP ${ftp()} W</span>`;
    dlg.querySelectorAll('.we-block').forEach(row => {
      const b = m.blocks[Number(row.dataset.i)];
      row.querySelectorAll('[data-w]').forEach(el => { el.textContent = watts(b[el.dataset.w]); });
      const bs = segmentsOf([b]);
      row.querySelector('.we-tot').textContent = bs.length ? fmtDur(bs.reduce((a, x) => a + x.duration, 0)) : '';
      const f = b.power ?? b.on_power ?? (TYPES[b.type].ramp ? Math.max(b.power_low, b.power_high) : null);
      row.querySelector('.we-sw').style.background = zoneColor(isNum(f) ? f : null);
    });
    showErrors(validate(m));
  }

  function showErrors(errs) {
    dlg.querySelectorAll('.invalid').forEach(el => el.classList.remove('invalid'));
    dlg.querySelectorAll('.we-err').forEach(el => { el.textContent = ''; });
    for (const e of errs) {   // field highlights always; messages once the rider tried to save or left the field
      const p = e.field.split('.');
      if (p[0] === 'blocks' && p.length > 1) {
        const row = q(`.we-block[data-i="${p[1]}"]`);
        if (!row) continue;
        const inp = p[2] && row.querySelector(`[data-f="${p[2]}"]`);
        if (inp) inp.classList.add('invalid');
        const box = row.querySelector('.we-err');
        const msg = e.message.replace(/^Block \d+ \([^)]*\): (.)/, (_, c) => c.toUpperCase());
        if (showErrs || (inp && inp.dataset.touched)) box.textContent = box.textContent ? `${box.textContent} · ${msg}` : msg;
      } else {
        ({ name: q('#we-name'), author: q('#we-author'), description: q('#we-desc'), tags: q('#we-cat') })[p[0]]?.classList.add('invalid');
      }
    }
    q('#we-errs').innerHTML = showErrs ? errs.map(e => `<li>${esc(e.message)}</li>`).join('') : '';
  }

  // ---------------------------------------------------------------- editing --
  function readMeta() {
    m.name = q('#we-name').value; m.author = q('#we-author').value; m.description = q('#we-desc').value;
    const cat = q('#we-cat').value.trim();
    m.tags = cat ? [cat, ...extraTags] : [...extraTags];
  }

  function readField(inp) {
    const row = inp.closest('.we-block'); if (!row) return;
    const b = m.blocks[Number(row.dataset.i)], f = inp.dataset.f, v = inp.value.trim();
    const k = inp.dataset.k;
    if (k === 'dur') b[f] = parseDur(v);
    else if (k === 'pct') b[f] = v === '' ? NaN : Number(v) / 100;
    else if (k === 'cad') b[f] = v === '' ? null : Number(v);
    else if (k === 'int') b[f] = v === '' ? NaN : Number(v);
  }

  function setSel(i) {
    if (i === sel) return;
    sel = i;
    dlg.querySelectorAll('.we-block').forEach(r => r.classList.toggle('sel', Number(r.dataset.i) === sel));
    refresh();
  }

  function move(i, j, focusSel) {
    if (j < 0 || j >= m.blocks.length || i === j) return;
    const [b] = m.blocks.splice(i, 1); m.blocks.splice(j, 0, b);
    sel = j; renderBlocks({ i: j, sel: focusSel }); refresh();
  }

  function structural(act, i) {
    if (act === 'up') move(i, i - 1, '[data-act=up]:not([disabled])');
    else if (act === 'down') move(i, i + 1, '[data-act=down]:not([disabled])');
    else if (act === 'dup') {
      m.blocks.splice(i + 1, 0, structuredClone(m.blocks[i])); sel = i + 1;
      renderBlocks({ i: i + 1, sel: '[data-act=dup]' }); refresh();
    } else if (act === 'del') {
      m.blocks.splice(i, 1); sel = Math.min(i, m.blocks.length - 1);
      renderBlocks(sel >= 0 ? { i: sel, sel: '[data-act=del]' } : null); refresh();
      if (sel < 0) q('[data-add=steady]').focus();
    }
  }

  dlg.addEventListener('input', (e) => {
    const t = e.target;
    if (t.closest('.we-meta')) readMeta(); else readField(t);
    refresh();
  });
  dlg.addEventListener('change', (e) => {
    const t = e.target;
    if (t.dataset.f === 'type') {
      const i = Number(t.closest('.we-block').dataset.i);
      m.blocks[i] = newBlock(t.value, m.blocks[i]);
      renderBlocks({ i, sel: 'select' }); refresh();
      return;
    }
    if (t.dataset.f) t.dataset.touched = '1';
    if (t.dataset.k === 'dur') {   // tidy what was typed: "5" -> "5:00"
      const v = parseDur(t.value);
      if (isNum(v)) t.value = fmtDur(v);
    }
    refresh();
  });
  dlg.addEventListener('focusin', (e) => {
    const row = e.target.closest('.we-block');
    if (row) setSel(Number(row.dataset.i));
  });
  dlg.addEventListener('click', async (e) => {
    const btn = e.target.closest('button');
    if (!btn) {   // a tap on a block selects it (new blocks go after it)
      const row = e.target.closest('.we-block');
      if (row) setSel(Number(row.dataset.i));
      return;
    }
    if (btn.dataset.add) {
      const at = sel >= 0 ? sel + 1 : m.blocks.length;
      m.blocks.splice(at, 0, newBlock(btn.dataset.add)); sel = at;
      renderBlocks({ i: at, sel: 'input' }); refresh();
      q(`.we-block[data-i="${at}"]`)?.scrollIntoView({ block: 'nearest' });
      return;
    }
    const act = btn.dataset.act, row = btn.closest('.we-block');
    if (row) structural(act, Number(row.dataset.i));
    else if (act === 'cancel') close();
    else if (act === 'save') save();
    else if (act === 'export') exportAs(btn.dataset.fmt || 'zwo');
  });
  dlg.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); close(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
    const row = e.target.closest('.we-block');
    if (row && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
      e.preventDefault();
      const i = Number(row.dataset.i), f = e.target.dataset.f;
      move(i, i + (e.key === 'ArrowUp' ? -1 : 1), f ? `[data-f="${f}"]` : 'select');
    }
  });
  // click / tap the chart to jump to that block
  dlg.addEventListener('pointerdown', (e) => {
    if (e.target.id !== 'we-chart') return;
    const segs = segmentsOf(m.blocks), total = segs.reduce((a, s) => a + s.duration, 0);
    const r = e.target.getBoundingClientRect(), t = (e.clientX - r.left) / r.width * total;
    let acc = 0;
    for (const s of segs) {
      acc += s.duration;
      if (t < acc) {
        const row = q(`.we-block[data-i="${s.block}"]`);
        row?.scrollIntoView({ block: 'nearest' }); row?.querySelector('select').focus();
        break;
      }
    }
  });

  // drag to reorder: pointer events, so it works with a finger on a tablet too
  let drag = null;
  dlg.addEventListener('pointerdown', (e) => {
    const h = e.target.closest('.we-handle'); if (!h) return;
    e.preventDefault();
    const row = h.closest('.we-block');
    drag = { row, from: Number(row.dataset.i) };
    row.classList.add('dragging');
    h.setPointerCapture(e.pointerId);
  });
  dlg.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const ol = q('#we-blocks');
    const others = [...ol.querySelectorAll('.we-block')].filter(r => r !== drag.row);
    const before = others.find(r => { const b = r.getBoundingClientRect(); return e.clientY < b.top + b.height / 2; });
    if (before) { if (drag.row.nextSibling !== before) ol.insertBefore(drag.row, before); }
    else if (ol.lastElementChild !== drag.row) ol.appendChild(drag.row);
  });
  const endDrag = () => {
    if (!drag) return;
    const to = [...q('#we-blocks').querySelectorAll('.we-block')].indexOf(drag.row), from = drag.from;
    drag.row.classList.remove('dragging'); drag = null;
    if (to !== from && to >= 0) move(from, to, 'select');
    else { renderBlocks(); refresh(); }
  };
  dlg.addEventListener('pointerup', endDrag);
  dlg.addEventListener('pointercancel', endDrag);
  addEventListener('resize', () => { if (m) refresh(); });

  // ---------------------------------------------------------------- save --
  function payload() {
    readMeta();
    return { name: m.name.trim(), description: m.description.trim(), author: m.author.trim(), tags: m.tags, blocks: m.blocks };
  }

  function checkOrShow() {
    const errs = validate(m);
    showErrs = errs.length > 0;
    showErrors(errs);
    if (errs.length) {
      const f = errs[0].field.split('.');
      const el = f[0] === 'blocks' && f[1] ? q(`.we-block[data-i="${f[1]}"] ${f[2] ? `[data-f="${f[2]}"]` : 'select'}`)
        : ({ name: q('#we-name'), author: q('#we-author'), description: q('#we-desc'), tags: q('#we-cat') })[f[0]];
      (el || q('#we-errs')).focus?.();
      el?.scrollIntoView?.({ block: 'nearest' });
    }
    return !errs.length;
  }

  async function save() {
    if (busy) return;
    const body = payload();
    if (!checkOrShow()) return;
    busy = true;
    try {
      const r = await fetch(id ? `/api/workouts/${encodeURIComponent(id)}` : '/api/workouts', {
        method: id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const j = await r.json().catch(() => ({ error: `Save failed (${r.status})` }));
      if (!r.ok) {
        showErrs = true;
        showErrors(j.errors || [{ field: '', message: j.error || `Save failed (${r.status})` }]);
        return;
      }
      toast(`Workout saved: ${j.name}`);
      saved = snapshot();
      close(true);
      app.workoutId = j.id; app.workoutCat = 'Mine';
      await loadWorkouts(); updateSelection();
      document.querySelector(`#workout-list .card[data-id="${j.id}"]`)?.scrollIntoView({ block: 'nearest' });
    } finally { busy = false; }
  }

  async function exportAs(fmt) {
    const body = payload();
    if (!checkOrShow()) return;
    const r = await fetch(`/api/workouts/${fmt}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      showErrs = true; showErrors(j.errors || [{ field: '', message: j.error || 'Export failed' }]);
      return;
    }
    const name = (r.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || `workout.${fmt}`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await r.blob()); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  return { open, close: () => close(true), get model() { return m; }, get id() { return id; } };
}
