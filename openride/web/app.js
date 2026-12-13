import { World, groupKit, setImageryKind } from './world.js';
import { StreetView } from './street.js';
import { RideSound } from './sound.js';
import { initRace } from './race.js';
import { initPacers } from './pacer.js';
import { initTraining } from './training.js';
import { mountLookEditor, kitLook, normalizeLook } from './look.js';
import { mountRiderPreview } from './rider.js';
import { initBuilder } from './builder.js';
import { initWorkoutEditor } from './workout-editor.js';
import { initCompanionSettings } from './companion-settings.js';
import { initBackupSettings } from './backup-settings.js';
import { initMotivation } from './motivation.js';
import { initRideAssist } from './ride-assist.js';
import { ZONE_COLORS, zoneOf, zoneColor, configureZones, powerZone, powerZoneColor, zonesBlock, zoneStrip, zonesEditorHtml, bindZonesEditor, readZonesEditor } from './zones.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const fmtTime = (s) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };
const fmtDur = (s) => s >= 3600 ? fmtTime(s) : fmtMin(s);
const fmtMin = (s) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// touch-only devices (tablets) start on the light "tablet" preset; Silk is the Fire tablets' browser
const touchOnly = matchMedia('(pointer: coarse)').matches && !matchMedia('(pointer: fine)').matches;
const quality = localStorage.getItem('openride.quality') || (touchOnly || /Silk\//.test(navigator.userAgent) ? 'tablet' : 'medium');
// localStorage['openride.maxfps'] caps the frame rate (e.g. 30 on a laptop on battery)
const world = new World($('#view'), quality, Number(localStorage.getItem('openride.maxfps')) || 0);
// the control bar wraps onto more rows on tablets: the HUD's profile sits above whatever it takes
new ResizeObserver(() => {
  const h = $('.controls').offsetHeight;
  if (h) document.documentElement.style.setProperty('--controls-h', `${h}px`);
}).observe($('.controls'));
if (world.noGL) { $('#no3d').classList.remove('hidden'); console.warn('openride: no WebGL, 3D view off:', world.noGL); }
// Your look (Rider tab) lives in settings.json. Until the settings load, and to migrate them
// there once, use the two jersey colours this browser used to keep.
const oldKit = () => [localStorage.getItem('openride.kit1'), localStorage.getItem('openride.kit2')];
const applyLook = (look) => world.rider.userData.setLook(look);
applyLook(kitLook(...oldKit()));
let lookEditor = null;
const street = new StreetView($('#street'));
const sound = new RideSound();
const rideAssist = initRideAssist({ sound, esc });   // dropout warnings, auto-pause, workout cues
const app = {
  routes: [], workouts: [], settings: {}, devices: [],
  routeId: null, workoutId: null, route: null, riding: false, last: null, ftp: 200,
};

function toast(msg, ms = 3500) {
  const t = $('#toast'); t.textContent = msg; t.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('show'), ms);
}

// ------------------------------------------------------------ websocket --
let ws;
const outbox = [];   // commands sent while (re)connecting are delivered once the socket is open
function connectWs() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onopen = () => { connectWs.lost = false; while (outbox.length && ws.readyState === 1) ws.send(outbox.shift()); };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = () => {
    if (app.riding && !connectWs.lost) toast('Lost the connection to openride: reconnecting…', 6000);
    connectWs.lost = true;
    setTimeout(connectWs, 1500);
  };
}
function send(cmd) {
  const msg = JSON.stringify(cmd);
  if (ws && ws.readyState === 1) ws.send(msg);
  else outbox.push(msg);
}

function onMessage(m) {
  switch (m.type) {
    case 'state':
      app.last = m; app.stateAt = performance.now();
      if (app.riding) {
        world.setState(m);
        if (m.race && race.active) race.onView(m.race, m); else world.setGroup(m.group);
        pacers.onState(m);
        motivation.onState(m);
        updateHud(m);
      }
      break;
    case 'race': if (app.spectating) race.onView(m); break;   // watching a race: no session
    case 'session': if (m.pacer_errors && m.pacer_errors.length) toast(m.pacer_errors.join(' · '), 6000); break;
    case 'group': app.group = m; renderGroup(); break;
    case 'live': renderLive(m); if (app.riding) noSession(); break;
    case 'devices': app.devices = m.devices; app.ant = m.ant; renderDevices(); break;
    case 'scan': renderScan(m); break;
    case 'control': onControl(m); break;
    case 'finished': showSummary(m); break;
    case 'uploaded': toast(m.message, m.error ? 7000 : 3000); break;
    case 'error': toast(m.message); break;
    case 'race_said': if (!m.ok) toast(m.message || 'Message not sent'); break;
  }
}

// ----------------------------------------------------------------- tabs --
$$('nav button').forEach(b => b.onclick = () => {
  $$('nav button').forEach(x => x.classList.toggle('active', x === b));
  $$('.tab').forEach(t => t.classList.toggle('hidden', t.id !== 'tab-' + b.dataset.tab));
  // the Ride bar (route, workout, Ride) belongs to the tabs where a ride is set up
  $('#menu > footer').classList.toggle('hidden', !RIDE_TABS.has(b.dataset.tab));
  if (b.dataset.tab === 'activities') loadActivities();
  if (b.dataset.tab === 'events') race.loadEvents();
  if (b.dataset.tab === 'progress') training.open();
  if (b.dataset.tab === 'settings') motivation.open();
  if (b.dataset.tab === 'workouts') training.refreshToday();
});
const RIDE_TABS = new Set(['routes', 'workouts', 'group']);

// --------------------------------------------------------------- routes --
async function loadRoutes() {
  app.routes = await (await fetch('/api/routes')).json();
  renderRoutes();
}

function drawProfile(canvas, pts, opts = {}) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 200, H = canvas.clientHeight || 54;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  if (!pts || pts.length < 2) return;
  const eles = pts.map(p => p[2]);
  const lo = Math.min(...eles), hi = Math.max(...eles), span = Math.max(30, hi - lo);
  const pad = opts.pad ?? 2, top = opts.top ?? 4;
  const x = (i) => pad + (W - 2 * pad) * i / (pts.length - 1);
  const y = (e) => H - pad - (H - top - pad) * (e - lo) / span;
  // grade-coloured fill
  const D = opts.dist, n = pts.length;
  const k = D ? Math.max(1, Math.round(50 / Math.max(1, D[n - 1] / n))) : 1;  // grade over ~100 m
  for (let i = 1; i < n; i++) {
    const a = Math.max(0, i - k), b = Math.min(n - 1, i + k);
    const gr = D && D[b] > D[a] ? (eles[b] - eles[a]) / (D[b] - D[a]) * 100 : 0;
    g.fillStyle = !opts.dist ? 'rgba(255,106,19,.55)' : gr > 8 ? '#d7263d' : gr > 5 ? '#f46036' : gr > 2 ? '#f6ae2d' : gr > -2 ? '#7bc96f' : '#4ea8de';
    g.beginPath(); g.moveTo(x(i - 1), H); g.lineTo(x(i - 1), y(eles[i - 1])); g.lineTo(x(i), y(eles[i])); g.lineTo(x(i), H); g.fill();
  }
  g.strokeStyle = 'rgba(255,255,255,.8)'; g.lineWidth = 1.2; g.beginPath();
  pts.forEach((p, i) => i ? g.lineTo(x(i), y(p[2])) : g.moveTo(x(i), y(p[2]))); g.stroke();
  return { x, y, lo, hi, W, H };
}

function renderRoutes() {
  const el = $('#route-list');
  if (!app.routes.length) { el.innerHTML = '<p class="hint">No routes yet — import a GPX file to get started.</p>'; return; }
  // grouped by country (from the route's start), countries A to Z, unknown ones last
  // race and group copies of other openrides' roads (r.copy) go in their own group, last
  const COPIES = 'Race and group copies';
  const groups = new Map();
  for (const r of app.routes) {
    const k = r.copy ? COPIES : r.country || 'Other';
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(r);
  }
  const names = [...groups.keys()].sort((a, b) => (a === COPIES) - (b === COPIES) || (a === 'Other') - (b === 'Other') || a.localeCompare(b));
  const card = (r) => `
    <div class="card ${r.id === app.routeId ? 'selected' : ''}" data-id="${r.id}">
      <button class="del" title="Delete">✕</button>
      <h3>${esc(r.name)}${r.copy ? ` <span class="copy-tag" title="Downloaded to ride the same road as a race or group ride">${esc(r.copy)}</span>` : ''}</h3>
      <div class="meta">${r.region ? esc(r.region) + ' · ' : ''}${(r.distance_m / 1000).toFixed(1)} km · ${Math.round(r.ascent_m)} m ↑${r.loop ? ' · loop' : ''}</div>
      <canvas></canvas>
    </div>`;
  el.innerHTML = names.map(k => `
    <section class="area">
      <h2>${esc(k)} <span class="count">${groups.get(k).length}</span>${k === COPIES
        ? ' <button id="btn-remove-copies" title="Delete these copies (not your own routes, nor a race you joined that is still to come)">Remove copies</button>' : ''}</h2>
      <div class="cards">${groups.get(k).map(card).join('')}</div>
    </section>`).join('');
  const rm = $('#btn-remove-copies');
  if (rm) rm.onclick = async () => {
    if (!confirm('Remove the race and group copies of routes? Your own routes are kept, and so is the road of a race you joined that is still to come.')) return;
    const res = await (await fetch('/api/routes/remove-copies', { method: 'POST' })).json();
    const n = (res.removed || []).length;
    if ((res.removed || []).includes(app.routeId)) app.routeId = null;
    toast(`Removed ${n} route ${n === 1 ? 'copy' : 'copies'}`);
    loadRoutes(); updateSelection();
  };
  $$('#route-list .card').forEach((c) => {
    const r = app.routes.find(x => x.id === c.dataset.id);
    drawProfile(c.querySelector('canvas'), r.preview);
    c.onclick = () => selectRoute(c.dataset.id);
    c.querySelector('.del').onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`Delete route "${r.name}"?`)) return;
      await fetch(`/api/routes/${c.dataset.id}`, { method: 'DELETE' });
      if (app.routeId === c.dataset.id) app.routeId = null;
      loadRoutes(); updateSelection();
    };
  });
}

async function selectRoute(id) {
  app.routeId = id;
  renderRoutes(); updateSelection();
  const res = await fetch(`/api/routes/${id}`).catch(() => null);
  if (app.routeId !== id) return;   // another route was picked meanwhile
  if (!res || !res.ok) {            // deleted from another tab or device, or the server is away
    if (res && res.status === 404) { toast('That route no longer exists'); app.routeId = null; app.route = null; loadRoutes(); }
    else toast('Could not load the route');
    updateSelection();
    return;
  }
  const r = await res.json();
  if (app.routeId !== id) return;
  app.route = r;
  updateSelection();   // now with the route's climbs
  world.setRoute(r);
  world.setPreview(true);
  // buildings, guardrails, bridges, road widths: cached after the first download (which can take a while)
  fetch(`/api/routes/${id}/scenery`).then(x => x.ok ? x.json() : null).then(sc => {
    if (sc && sc.version && world.routeId === id) {
      world.setScenery(sc);
      const at = $('#attrib');
      if (!at.textContent.includes('OpenStreetMap')) at.textContent += ' · Buildings and roads © OpenStreetMap contributors';
    }
  }).catch(() => {});
}

// Out and back: the route, then the same road reversed (same as route.out_and_back on the server).
function outAndBack(r) {
  const pts = r.points, L = pts[pts.length - 1][3];
  const back = pts.slice(0, -1).reverse().map(p => [p[0], p[1], p[2], Math.round((2 * L - p[3]) * 10) / 10]);
  return { ...r, id: r.id + ':oab', points: pts.concat(back), distance_m: 2 * L, turnaround_m: L, out_and_back: true };
}
const outBackBox = $('#out-and-back');
outBackBox.checked = localStorage.getItem('openride.outAndBack') === '1';
outBackBox.onchange = () => { localStorage.setItem('openride.outAndBack', outBackBox.checked ? '1' : '0'); updateSelection(); };

// Ghost: race an earlier ride on the same route (and direction). The choice "best" or "none"
// is remembered; a specific ride is picked for this ride only.
const ghostSel = $('#ghost');
ghostSel.onchange = () => localStorage.setItem('openride.ghost', ghostSel.value ? 'best' : 'none');
let ghostReq = 0;
async function refreshGhosts(routeId, back) {
  const n = ++ghostReq;
  let list = [];
  if (routeId) {
    try { list = await (await fetch(`/api/ghosts?route_id=${encodeURIComponent(routeId)}&out_and_back=${back ? 1 : 0}`)).json(); }
    catch { list = []; }
  }
  if (n !== ghostReq) return;   // a newer selection won
  const want = localStorage.getItem('openride.ghost') !== 'none';
  ghostSel.innerHTML = '<option value="">No ghost</option>' + list.map((c, i) =>
    `<option value="${esc(c.id)}">${i === 0 && c.finished ? 'Best: ' : ''}${esc(c.label)}${c.finished ? '' : ` (${(c.distance_m / 1000).toFixed(1)} km)`}</option>`).join('');
  ghostSel.value = want && list.length ? list[0].id : '';
  $('.ghost-pick').classList.toggle('hidden', !list.length);
}

function updateSelection() {
  const r = app.routes.find(x => x.id === app.routeId), w = app.workouts.find(x => x.id === app.workoutId);
  const canReturn = !!r && !r.loop;
  $('.oab').classList.toggle('off', !canReturn);
  const back = canReturn && outBackBox.checked;
  const climbs = app.route && r && app.route.id === r.id ? app.route.climbs || [] : [];
  const climbText = climbs.length === 1 ? ` · ${climbs[0].category} climb ${(climbs[0].length_m / 1000).toFixed(1)} km @ ${climbs[0].avg_grade}%`
    : climbs.length ? ` · ${climbs.length} climbs` : '';
  $('#selection').innerHTML = r
    ? `<b>${esc(r.name)}</b> · ${(r.distance_m * (back ? 2 : 1) / 1000).toFixed(1)} km${back ? ' (up and back down)' : ''}${climbText}${w ? ` · workout <b>${esc(w.name)}</b>` : ' · free ride'}`
    : 'Pick a route' + (w ? ` for workout <b>${esc(w.name)}</b>` : '');
  $('#btn-ride').disabled = !r;
  refreshGhosts(r && r.id, back);
}

async function uploadFiles(files) {
  for (const f of files) {
    const isZwo = /\.(zwo|erg|mrc|fit)$/i.test(f.name);   // workouts; anything else is a route
    const fd = new FormData(); fd.append('file', f, f.name);
    toast(`Importing ${f.name}…${isZwo ? '' : ' (fetching terrain elevation)'}`, 20000);
    // one file failing (too large, not a route, server error) must not stop the others
    let r, j;
    try {
      r = await fetch(isZwo ? '/api/workouts' : '/api/routes', { method: 'POST', body: fd });
      j = await r.json().catch(() => ({ error: r.status === 413 ? 'file too large' : `${r.status} ${r.statusText}` }));
    } catch { r = { ok: false }; j = { error: 'no answer from openride' }; }
    if (!r.ok) { toast(`${f.name}: ${j.error || 'could not be imported'}`, 6000); await new Promise(ok => setTimeout(ok, 1500)); continue; }
    if (isZwo) { toast(`Workout imported: ${j.added.map(a => a.name).join(', ')}`); await loadWorkouts(); }
    else { toast(`Route imported: ${j.name} — ${(j.distance_m / 1000).toFixed(1)} km, ${Math.round(j.ascent_m)} m climbing`); await loadRoutes(); selectRoute(j.id); }
  }
}
$('#route-file').onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ''; };
$('#workout-file').onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ''; };
let dragDepth = 0;
window.addEventListener('dragenter', (e) => { e.preventDefault(); dragDepth++; $('#drop').classList.remove('hidden'); });
window.addEventListener('dragleave', () => { if (--dragDepth <= 0) $('#drop').classList.add('hidden'); });
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => {
  e.preventDefault(); dragDepth = 0; $('#drop').classList.add('hidden');
  if (!app.riding) uploadFiles([...e.dataTransfer.files]);
});

// ------------------------------------------------------------- workouts --
async function loadWorkouts() {
  app.workouts = await (await fetch('/api/workouts')).json();
  renderWorkouts();
}

function drawWorkout(canvas, segments, progress = null) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 200, H = canvas.clientHeight || 54;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  const total = segments.reduce((a, s) => a + s.duration, 0);
  const maxP = Math.max(1.3, ...segments.map(s => Math.max(s.start, s.end)));
  let t = 0;
  for (const s of segments) {
    const x0 = t / total * W, x1 = (t + s.duration) / total * W;
    if (s.kind === 'free') {
      g.fillStyle = 'rgba(136,146,166,.5)'; g.fillRect(x0, H * 0.55, x1 - x0, H * 0.45);
    } else {
      const steps = s.kind === 'ramp' ? 12 : 1;
      for (let k = 0; k < steps; k++) {
        const f = s.start + (s.end - s.start) * (k + 0.5) / steps;
        const a = x0 + (x1 - x0) * k / steps, b = x0 + (x1 - x0) * (k + 1) / steps;
        g.fillStyle = zoneColor(f);
        const h = H * f / maxP;
        g.fillRect(a, H - h, b - a + 0.5, h);
      }
    }
    t += s.duration;
  }
  if (progress != null) {
    g.fillStyle = 'rgba(0,0,0,.45)'; g.fillRect(0, 0, progress / total * W, H);
    g.fillStyle = '#fff'; g.fillRect(progress / total * W - 1, 0, 2, H);
  }
}

const WORKOUT_CATEGORIES = ['Recovery', 'Endurance', 'Tempo', 'Sweet spot', 'Threshold', 'VO2 max', 'Anaerobic',
  'Sprint', 'Climbing', 'Technique', 'Test'];
const catRank = (w) => { const i = WORKOUT_CATEGORIES.indexOf(w.category); return i < 0 ? WORKOUT_CATEGORIES.length : i; };

function renderWorkoutFilter() {
  const present = new Set(app.workouts.map(w => w.builtin ? w.category : 'Mine'));
  const cats = ['All', ...WORKOUT_CATEGORIES.filter(c => present.has(c)), ...(present.has('Mine') ? ['Mine'] : [])];
  if (!cats.includes(app.workoutCat)) app.workoutCat = 'All';   // e.g. your last own workout was deleted
  $('#workout-filter').innerHTML = cats.map(c => `<button class="chip ${c === app.workoutCat ? 'on' : ''}" data-cat="${esc(c)}">${c === 'Mine' ? 'My workouts' : esc(c)}</button>`).join('');
  $$('#workout-filter .chip').forEach(b => b.onclick = () => { app.workoutCat = b.dataset.cat; renderWorkouts(); });
}

function renderWorkouts() {
  renderWorkoutFilter();
  const el = $('#workout-list');
  const cat = app.workoutCat;
  const shown = app.workouts
    .filter(w => cat === 'All' || (cat === 'Mine' ? !w.builtin : w.builtin && w.category === cat))
    .sort((a, b) => (!!a.builtin - !!b.builtin) || catRank(a) - catRank(b) || a.duration_s - b.duration_s);
  el.innerHTML = `<div class="card ${!app.workoutId ? 'selected' : ''}" data-id=""><h3>Free ride</h3><div class="meta">Trainer follows the route gradient</div></div>` +
    shown.map(w => `
    <div class="card ${w.id === app.workoutId ? 'selected' : ''}" data-id="${w.id}">
      ${w.builtin ? '' : '<button class="del" title="Delete">✕</button>'}
      <h3>${esc(w.name)}</h3>
      <div class="meta">${Math.round(w.duration_s / 60)} min${w.tss != null ? ` · TSS ${w.tss}` : ''}${w.category ? ` · ${esc(w.category)}` : ''}${w.builtin ? '' : w.source === 'editor' ? ' · mine' : ' · imported'}</div>
      <canvas></canvas>
      <div class="desc">${esc(w.description)}</div>
      <div class="wk-acts">${w.builtin ? '' : '<button data-wact="edit">Edit</button>'}<button data-wact="dup">Duplicate</button></div>
    </div>`).join('');
  $$('#workout-list .card').forEach(c => {
    const w = app.workouts.find(x => x.id === c.dataset.id);
    if (w) drawWorkout(c.querySelector('canvas'), w.segments);
    c.onclick = () => { app.workoutId = c.dataset.id || null; renderWorkouts(); updateSelection(); };
    c.querySelectorAll('[data-wact]').forEach(b => b.onclick = (e) => {
      e.stopPropagation();
      workoutEditor.open(w.id, { duplicate: b.dataset.wact === 'dup' });
    });
    const del = c.querySelector('.del');
    if (del) del.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`Delete workout "${w.name}"?`)) return;
      await fetch(`/api/workouts/${w.id}`, { method: 'DELETE' });
      if (app.workoutId === w.id) app.workoutId = null;
      loadWorkouts(); updateSelection();
    };
  });
}

const workoutEditor = initWorkoutEditor({ app, toast, drawWorkout, zoneColor, esc, categories: WORKOUT_CATEGORIES, loadWorkouts,
  updateSelection: () => updateSelection() });
$('#btn-new-workout').onclick = () => workoutEditor.open();

$('#btn-import-zwift').onclick = async () => {
  const j = await (await fetch('/api/workouts/import-zwift', { method: 'POST' })).json();
  if (!j.results.length) toast('No new .zwo files found in Documents/Zwift/Workouts. You can also drop .zwo files here.', 6000);
  else toast(`Imported ${j.imported} workout(s) from your Zwift folder`);
  loadWorkouts();
};

// -------------------------------------------------------------- devices --
const ROLES = [['trainer', 'Smart trainer', 'FTMS trainers: Zwift Hub, Wahoo KICKR, Tacx, Elite, Saris…'],
  ['hr', 'Heart rate', 'Any Bluetooth HR strap or watch broadcasting HR'],
  ['power', 'Power meter', 'Optional: overrides trainer power'],
  ['cadence', 'Speed / cadence', ''],
  ['controls', 'Controller', 'Zwift Ride, Zwift Play or Zwift Click buttons: shift, pause, ERG…'],
  ['controls2', 'Second controller', '']];

function renderDevices() {
  const by = Object.fromEntries(app.devices.map(d => [d.role, d]));
  $('#dev-slots').innerHTML = ROLES.filter(([role]) => (role !== 'controls2' && role !== 'cadence') || by[role]).map(([role, title, hint]) => {
    const d = by[role];
    const ctrl = role.startsWith('controls');
    const extra = d && ctrl ? [d.battery != null ? `battery ${d.battery}%` : '', d.firmware ? `fw ${esc(d.firmware)}` : ''].filter(Boolean).join(' · ') : '';
    return `<div class="slot"><h4>${title}</h4>
      <div class="st ${d ? d.state : ''}">${d ? `${esc(d.name)} — ${d.state}${d.error ? ': ' + esc(d.error) : ''}${role === 'trainer' && d.state === 'connected' ? (d.controllable ? ' (controllable)' : ' (read-only)') : ''}${extra ? ' · ' + extra : ''}` : esc(hint)}</div>
      ${ctrl && d ? `<div class="hint last-button" data-role="${role}">${app.lastButton ? esc(app.lastButton) : 'Press a button to test it'}</div>` : ''}
      ${d ? `<button data-act="disconnect" data-role="${role}">Disconnect</button> <button data-act="forget" data-role="${role}">Forget</button>`
    : role === 'trainer' || role === 'hr' ? `<button data-act="sim" data-role="${role}">Use simulator</button>` : ''}
    </div>`;
  }).join('');
  $$('#dev-slots button').forEach(b => b.onclick = () => {
    const role = b.dataset.role;
    if (b.dataset.act === 'sim') send({ cmd: 'connect', role, address: 'sim' });
    else send({ cmd: b.dataset.act, role });
  });
  const tr = by.trainer;
  $('#dev-dot').classList.toggle('ok', !!tr && tr.state === 'connected');
  $('#sim-box').classList.toggle('hidden', !(tr && tr.kind === 'sim'));
  if (tr && tr.kind === 'sim' && tr.effort != null) {   // the simulated rider's effort level
    $('#eff-val').textContent = `${Math.round(tr.effort * 100)}%`;
    $('#eff-val').title = `Simulated rider effort: about ${Math.round((tr.ftp || 200) * 0.72 * tr.effort)} W on the flat, more on climbs (100% = 72% of FTP)`;
  }
  renderDevstat();
  const ant = app.ant || {};   // the ANT+ USB stick
  $('#ant-status').textContent = ant.state === 'ready' ? `ANT+ stick: ${ant.channels_used}/${ant.channels} channels in use`
    : ant.message || '';
}
// the HUD's device line: each device's state (the live numbers are the HUD's big ones)
function renderDevstat() {
  const tr = app.devices.find(d => d.role === 'trainer');
  $('#devstat').textContent = [tr ? '' : 'trainer: not connected', ...app.devices.map(d => `${d.role}: ${d.state}`)].filter(Boolean).join(' · ');
}

$('#btn-scan').onclick = () => {
  $('#btn-scan').disabled = true; $('#scan-hint').textContent = 'Scanning…';
  send({ cmd: 'scan', timeout: 8 });
};

function renderScan(m) {
  $('#btn-scan').disabled = false;
  $('#scan-hint').textContent = [m.error, m.ant].filter(Boolean).join(' · ')
    || (m.devices.length ? 'Pick a role for each device.' : 'Nothing found. Wake the trainer by pedalling and make sure Zwift/other apps are closed.');
  $('#scan-list').innerHTML = m.devices.map(d => `
    <div class="card"><h3>${esc(d.name)}</h3><div class="meta">${esc(d.kinds.join(', '))} · ${d.ant ? 'ANT+' : `${d.rssi} dBm`}</div>
      <div class="row">${(d.kinds.includes('trainer') || d.kinds.includes('zwift') || d.kinds.includes('power') ? ['trainer'] : [])
    .concat(d.kinds.includes('power') ? ['power'] : []).concat(d.kinds.includes('hr') ? ['hr'] : [])
    .concat(d.kinds.includes('cadence') ? ['cadence'] : []).concat(d.kinds.includes('controls') ? ['controls'] : [])
    .map(role => `<button data-role="${role}" data-addr="${esc(d.address)}" data-name="${esc(d.name)}">Use as ${role === 'controls' ? 'controller' : role}</button>`).join('')}</div></div>`).join('');
  $$('#scan-list button').forEach(b => b.onclick = () => {
    send({ cmd: 'connect', role: b.dataset.role, address: b.dataset.addr, name: b.dataset.name });
    toast(`Connecting ${b.dataset.name}…`);
  });
}

// A handlebar button was pressed. The server already applied gears, pause, ERG
// and intensity; camera and street view are ours.
function onControl(m) {
  app.lastButton = `${m.button} → ${m.action || 'not mapped'}${m.message ? ' (' + m.message + ')' : ''}`;
  $$('.last-button').forEach(el => el.textContent = app.lastButton);
  if (!app.riding) return;
  if (m.action === 'camera') world.cycleCamera();
  else if (m.action === 'street') toggleStreet();
  if (m.message && !m.action?.startsWith('gear')) toast(m.message, 1500);   // gear is on the HUD already
}

function renderLive(m) {
  // Shown on the devices tab so pairing can be verified before riding.
  const tr = app.devices.find(d => d.role === 'trainer');
  if (!$('#tab-devices').classList.contains('hidden') && app.devices.length) {
    $('#scan-hint').dataset.live = `${Math.round(m.power)} W · ${Math.round(m.cadence)} rpm · ${m.hr ? Math.round(m.hr) + ' bpm' : '-- bpm'}`;
    const slots = $$('#dev-slots .slot .st.connected');
    if (slots.length && tr) slots[0].title = $('#scan-hint').dataset.live;
  }
}

// ------------------------------------------------------------- settings --
// number fields: [name, label, 'number', step, [lowest, highest] accepted]
const FIELDS = [
  ['rider_weight_kg', 'Rider weight (kg)', 'number', 0.1, [20, 250]], ['bike_weight_kg', 'Bike weight (kg)', 'number', 0.1, [1, 40]],
  ['ftp_w', 'FTP (W)', 'number', 1, [30, 2000]], ['trainer_difficulty', 'Trainer difficulty (0–1, share of real grade)', 'number', 0.05, [0, 1]],
  ['max_trainer_grade', 'Max grade sent to trainer (%)', 'number', 0.5, [-40, 40]], ['min_trainer_grade', 'Min grade sent to trainer (%)', 'number', 0.5, [-40, 40]],
  ['cda_m2', 'CdA (m²)', 'number', 0.01, [0.05, 2]], ['crr', 'Rolling resistance Crr', 'number', 0.0005, [0, 0.1]],
  ['erg_ease', 'ERG: ease the target when cadence drops (no stall)', 'check'],
  ['erg_low_cadence_rpm', 'ERG: low cadence below (rpm)', 'number', 1, [0, 150]],
  ['erg_ramp_s', 'ERG: ramp back to the target over (s)', 'number', 0.5, [0, 120]],
  ['erg_step_ramp_s', 'ERG: spread workout step-ups over (s, 0 = at once)', 'number', 0.5, [0, 120]],
  ['physical_chainring', 'Real gear for virtual shifting: chainring (teeth)', 'number', 1, [10, 80]],
  ['physical_cog', 'Real gear for virtual shifting: cog (teeth)', 'number', 1, [8, 60]],
  ['virtual_shifting', 'Virtual shifting on the trainer', 'select', ['equivalent_grade', 'scaled']],
  ['power_source', 'Recorded power (with a power meter)', 'select', ['auto', 'power', 'trainer']],
  ['elevation_source', 'Route elevation', 'select', ['auto', 'gpx', 'dem']],
  ['imagery_provider', 'Aerial imagery on the terrain', 'select', ['esri', 'bing']],
  ['cesium_ion_token', 'Cesium ion access token (for Bing imagery)', 'text'],
  ['street_provider', 'Street-level photos', 'select', ['off', 'mapillary', 'google']],
  ['mapillary_token', 'Mapillary client token', 'text'],
  ['google_maps_key', 'Google Maps API key (Street View)', 'text'],
  ['strava_client_id', 'Strava API client ID', 'text'], ['strava_client_secret', 'Strava API client secret', 'text'],
  ['intervals_api_key', 'intervals.icu API key', 'text'],
  ['auto_upload_strava', 'Upload every ride to Strava', 'check'],
  ['auto_upload_intervals', 'Upload every ride to intervals.icu', 'check'],
  ['scenery_from_osm', 'Buildings, guardrails, bridges and road widths (OpenStreetMap)', 'check'],
  ['accounts_url', 'openride accounts address (empty: no online account)', 'url'],
  ['auto_pause', 'Auto-pause: stop the ride clock when you stop pedalling (never in races or group rides)', 'check'],
  ['auto_pause_s', 'Auto-pause after stopped for (s)', 'number', 0.5],
  ['dropout_warn_s', 'Warn when a sensor sends nothing for (s)', 'number', 1],
  ['training_enabled', 'Training & progress: Progress tab, FTP estimates and training plans', 'check'],
  ['motivation_enabled', 'Goals & achievements: weekly / monthly goals, achievements and the looks they unlock', 'check'],
];

async function loadSettings() {
  app.settings = await (await fetch('/api/settings')).json();
  if (!app.settings.look || !Object.keys(app.settings.look).length) {
    app.settings = await (await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ look: kitLook(...oldKit()) }) })).json();
    localStorage.removeItem('openride.kit1'); localStorage.removeItem('openride.kit2');
  }
  app.look = normalizeLook(app.settings.look);
  applyLook(app.look);
  app.ftp = app.settings.ftp_w;
  configureZones(app.settings);
  street.configure(app.settings);
  $('#settings-form').innerHTML = FIELDS.map(([k, label, type, step]) => type === 'check'
    ? `<label class="check"><input name="${k}" type="checkbox" ${app.settings[k] ? 'checked' : ''}> ${label}</label>`
    : type === 'select'
    ? `<label>${label}<select name="${k}">${step.map(o => `<option ${app.settings[k] === o ? 'selected' : ''}>${o}</option>`).join('')}</select></label>`
    : type === 'text' ? `<label>${label}<input name="${k}" type="password" autocomplete="off" value="${esc(app.settings[k])}"></label>`
    : type === 'url' ? `<label>${label}<input name="${k}" type="url" autocomplete="off" placeholder="https://accounts.example.org" value="${esc(app.settings[k] || '')}"></label>`
    : `<label>${label}<input name="${k}" type="number" step="${step}" value="${app.settings[k]}"></label>`).join('') +
    zonesEditorHtml(app.settings) +
    `<p class="hint full">Difficulty 0.5 means a 10% climb feels like 5% on the trainer (like Zwift's default). Virtual gears (+/−): 24 gears with the same ratios as Zwift's virtual shifting
     (0.75 to 5.49). Leave the chain in one real gear and enter it under "Real gear for virtual shifting"; gear 12 then feels like 36×15.
     Virtual shifting <b>equivalent_grade</b> sends the whole force of the virtual gear as one grade, so harder gears feel harder on every trainer;
     <b>scaled</b> is the old model (grade, rolling resistance and air drag scaled by the gear; many trainers ignore the last two).
     Difficulty only scales the route's grade, never the gear.
     "Route elevation" applies to newly imported routes: auto uses the file's elevation if present, otherwise terrain data.</p>
    <p class="hint full">ERG at low cadence: when your cadence stays under the threshold for 2 s (or falls fast while the watts fall short),
     openride lowers the ERG target so the trainer stops dragging your legs down, then ramps back to the full target once you spin up.
     Stop pedalling and the resistance is released. Rides record when ERG was eased.</p>
    <p class="hint full">Aerial imagery: <b>esri</b> needs nothing. <b>bing</b> needs a free Cesium ion access token
     (ion.cesium.com → Access Tokens; non-commercial use) and is often sharper, but some places were photographed
     in low sun with long shadows. Changing it reloads the page.</p>
    <p class="hint full">Street-level photos follow you along the route next to the 3D view. Mapillary is open and free
     (token from mapillary.com/dashboard/developers). Google uses your own Maps JavaScript API key; Google bills
     Street View loads beyond its free monthly quota. Coverage on remote roads varies.</p>
     <div id="ra-settings" class="full"></div>
     <div id="look-editor" class="full"></div>
     <label>Graphics quality<select id="quality">${['tablet', 'low', 'medium', 'high'].map(q => `<option ${q === quality ? 'selected' : ''}>${q}</option>`).join('')}</select></label>
     <p class="hint full">Graphics: <b>tablet</b> for Amazon Fire and other budget tablets, <b>low</b> for older laptops (no shadows, smaller area, fewer trees), <b>medium</b> for recent
     integrated graphics, <b>high</b> for gaming GPUs / Apple M-series (sharper imagery, larger shadows). Changing it reloads the page.</p>
     <div class="full uploads"><b>Strava</b> <span id="strava-state" class="hint">…</span> <span id="strava-btns"></span></div>
     <p class="hint full">Uploads: for Strava, create your own API application at strava.com/settings/api (any name and website;
     callback domain <code>localhost</code>), paste its client ID and secret above, save, then press Connect. For intervals.icu,
     copy the API key from intervals.icu → Settings → Developer. Rides are uploaded as TCX with power, cadence, HR and climbs.</p>
     <div class="full uploads"><b>openride account</b> <span id="acct-state" class="hint">…</span> <span id="acct-btns"></span></div>
     <p class="hint full">An openride account lets race servers that use openride accounts know it is you. Enter the accounts
     address above, save, then press Sign in: your browser opens the accounts site to approve this openride. openride keeps
     only an app token for it on this computer; Sign out revokes it.</p>
     <div class="full"><button class="primary" type="submit">Save</button></div>`;
  bindZonesEditor($('#settings-form'));
  if (lookEditor) lookEditor.dispose();
  lookEditor = mountLookEditor($('#look-editor'), app.look, (l) => { app.look = l; applyLook(l); }, touchOnly ? null : mountRiderPreview);
  rideAssist.mountSettings($('#ra-settings'));
  refreshStrava();
  refreshAccount();
  training.configure(app.settings);
  motivation.attachEditor(lookEditor); motivation.configure(app.settings);
}
$('#settings-form').onsubmit = async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target).entries());
  for (const [k, , type] of FIELDS) if (type === 'check') data[k] = e.target.elements[k].checked;
  for (const [k, label, type, , range] of FIELDS) {   // an empty or impossible number is refused here, with a reason
    if (type !== 'number' || !range) continue;
    const v = Number(data[k]);
    if (String(data[k]).trim() === '' || !isFinite(v) || v < range[0] || v > range[1]) {
      toast(`${label}: enter a number from ${range[0]} to ${range[1]}`, 6000);
      e.target.elements[k].focus();
      return;
    }
  }
  const q = $('#quality').value;
  if (q !== quality) { localStorage.setItem('openride.quality', q); }
  const before = [app.settings.imagery_provider, app.settings.cesium_ion_token];
  data.look = app.look;
  const z = readZonesEditor();
  $('#zones-err').textContent = z.error || '';
  if (z.error) { toast(z.error, 6000); return; }
  Object.assign(data, z);
  let r;
  try { r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }); }
  catch { toast('Not saved: no answer from openride', 6000); return; }
  const saved = await r.json().catch(() => ({}));
  if (!r.ok) {    // the server refused something: say what, and keep the form as typed
    const why = saved.error || saved.message || `${r.status} ${r.statusText}`;
    $('#zones-err').textContent = saved.error || '';
    toast(`Not saved: ${why}`, 8000);
    return;
  }
  app.settings = saved;
  app.ftp = app.settings.ftp_w;
  configureZones(app.settings);
  street.configure(app.settings);
  toast('Saved');
  training.configure(app.settings);
  if (app.settings.look) { app.look = normalizeLook(app.settings.look); applyLook(app.look); }   // locked choices are not taken on
  motivation.configure(app.settings);
  const imageryChanged = before[0] !== app.settings.imagery_provider || before[1] !== app.settings.cesium_ion_token;
  if (q !== quality || imageryChanged) setTimeout(() => location.reload(), 400);
};

// ----------------------------------------------------------- activities --
async function deleteActivities(ids) {
  if (!ids.length || !confirm(ids.length === 1 ? 'Delete this ride? This cannot be undone.' : `Delete ${ids.length} rides? This cannot be undone.`)) return false;
  let failed = 0;
  for (const id of ids) {
    try { if (!(await fetch(`/api/activities/${id}`, { method: 'DELETE' })).ok) failed++; } catch { failed++; }
  }
  if (failed) toast(`Could not delete ${failed} ride${failed > 1 ? 's' : ''}`);
  loadActivities();
  updateSelection();   // a deleted ride is no longer offered as a ghost
  return failed < ids.length;
}

async function loadActivities() {
  const list = await (await fetch('/api/activities')).json();
  $('#activity-list').innerHTML = list.length ? `<div class="row"><button id="act-del-sel" class="danger" disabled>Delete selected</button></div>
    <table class="acts"><tr><th><input type="checkbox" id="act-all" title="Select all"></th><th>Date</th><th>Route / workout</th><th>Distance</th><th>Time</th><th>Avg W</th><th>NP</th><th>TSS</th><th>Avg HR</th><th>Zones</th><th></th></tr>${list.map(a => `
    <tr data-id="${a.id}"><td class="pick"><input type="checkbox" data-id="${a.id}"></td><td>${new Date(a.start * 1000).toLocaleString()}</td><td>${esc(a.route_name)}${a.workout ? `<br><small class="hint">${esc(a.workout)}</small>` : ''}</td>
    <td>${(a.distance_m / 1000).toFixed(1)} km</td><td>${fmtTime(a.elapsed_s)}</td><td>${a.avg_power}</td><td>${a.np ?? '--'}</td><td>${a.tss ?? '--'}</td><td>${a.avg_hr || '--'}</td><td>${zoneStrip(a.zones?.power?.s)}</td>
    <td><a href="/api/activities/${a.id}.tcx" onclick="event.stopPropagation()">TCX</a> <button class="del-row" data-id="${a.id}" title="Delete ride">✕</button></td></tr>`).join('')}</table>
    <p class="hint">Click a ride for charts and interval details. Upload the TCX to Strava, intervals.icu, TrainingPeaks or Garmin Connect (workout intervals become laps).</p>` : '<p class="hint">No rides yet.</p>';
  $$('#activity-list tr[data-id]').forEach(tr => tr.onclick = () => showActivity(tr.dataset.id));
  const boxes = $$('#activity-list td.pick input');
  const picked = () => boxes.filter(b => b.checked).map(b => b.dataset.id);
  const sync = () => { const n = picked().length; $('#act-del-sel').disabled = !n; $('#act-del-sel').textContent = n ? `Delete selected (${n})` : 'Delete selected'; };
  boxes.forEach(b => { b.onclick = (e) => e.stopPropagation(); b.onchange = sync; });
  $$('#activity-list td.pick').forEach(td => td.onclick = (e) => e.stopPropagation());
  if ($('#act-all')) $('#act-all').onchange = (e) => { boxes.forEach(b => b.checked = e.target.checked); sync(); };
  if ($('#act-del-sel')) $('#act-del-sel').onclick = () => deleteActivities(picked());
  $$('#activity-list .del-row').forEach(b => b.onclick = (e) => { e.stopPropagation(); deleteActivities([b.dataset.id]); });
}

function intervalTable(iv) {
  if (!iv || !iv.length) return '';
  return `<h3>Intervals</h3><div class="ivwrap"><table class="iv"><tr><th>#</th><th>Segment</th><th>Time</th><th>Target</th><th>Avg W</th><th>%</th><th>Max W</th><th>Avg HR</th><th>Cad</th></tr>
    ${iv.map(x => `<tr><td>${x.index + 1}</td><td>${esc(x.label)}</td><td>${fmtMin(x.duration_s)}${x.duration_s < x.planned_s - 2 ? ` <small class="hint">/ ${fmtMin(x.planned_s)}</small>` : ''}</td>
    <td>${x.target_w != null ? x.target_w + ' W' : 'free'}</td><td>${x.avg_power}</td>
    <td class="${x.compliance == null ? '' : Math.abs(x.compliance - 100) <= 5 ? 'good' : Math.abs(x.compliance - 100) <= 12 ? 'meh' : 'bad'}">${x.compliance != null ? x.compliance + '%' : ''}</td>
    <td>${x.max_power}</td><td>${x.avg_hr || '--'}</td><td>${x.avg_cadence || '--'}</td></tr>`).join('')}</table></div>`;
}

// ------------------------------------------------------------- uploads --
async function refreshStrava() {
  const st = await (await fetch('/api/strava')).json();
  const s = $('#strava-state'), b = $('#strava-btns'); if (!s) return;
  s.textContent = st.connected ? `connected${st.athlete ? ` as ${st.athlete}` : ''}` : st.configured ? 'not connected' : 'add your API client ID and secret, then Save';
  b.innerHTML = st.connected ? '<button type="button" id="strava-off">Disconnect</button>'
    : st.configured ? '<a class="upload primary" href="/api/strava/connect">Connect Strava</a>' : '';
  if (st.connected) $('#strava-off').onclick = async () => { await fetch('/api/strava', { method: 'DELETE' }); refreshStrava(); };
}

// the openride accounts sign-in (the token itself never reaches the page)
async function refreshAccount() {
  const st = await (await fetch('/api/account')).json();
  const s = $('#acct-state'), b = $('#acct-btns'); if (!s) return;
  s.textContent = st.signed_in ? `Signed in as ${st.name || st.id}` : st.configured ? 'not signed in' : 'add the accounts address, then Save';
  b.innerHTML = st.signed_in ? '<button type="button" id="acct-off">Sign out</button>'
    : st.configured ? '<a class="upload primary" href="/api/account/connect">Sign in</a>' : '';
  if (st.signed_in) $('#acct-off').onclick = async () => { await fetch('/api/account', { method: 'DELETE' }); refreshAccount(); };
}

const SERVICES = { strava: 'Strava', intervals: 'intervals.icu' };
function uploadButtons(id, s) {
  const up = s.uploads || {};
  return Object.entries(SERVICES).map(([k, label]) => up[k]
    ? `<a class="upload" href="${esc(up[k].url)}" target="_blank" rel="noopener">${label} ↗</a>`
    : `<button type="button" data-upload="${k}" data-id="${esc(id)}">Upload to ${label}</button>`).join(' ');
}
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-upload]'); if (!b) return;
  const service = b.dataset.upload, label = SERVICES[service];
  b.disabled = true; b.textContent = `Uploading to ${label}…`;
  const r = await fetch(`/api/activities/${b.dataset.id}/upload`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ service }) });
  const res = await r.json().catch(() => ({ error: 'no answer' }));
  if (!r.ok) { toast(res.error || 'Upload failed', 6000); b.disabled = false; b.textContent = `Upload to ${label}`; return; }
  toast(res.duplicate ? `Already on ${label}` : `Uploaded to ${label}`);
  b.outerHTML = `<a class="upload" href="${esc(res.url)}" target="_blank" rel="noopener">${label} ↗</a>`;
});

function segmentTable(segs) {
  if (!segs || !segs.length) return '';
  return `<h3>Climbs</h3><div class="ivwrap"><table class="iv"><tr><th>Climb</th><th></th><th>Length</th><th>Time</th><th>Best before</th><th>Avg W</th><th>VAM</th><th>Avg HR</th></tr>
    ${segs.map(x => `<tr><td>${esc(x.name)}</td><td><small class="hint">${esc(x.category)}</small></td>
    <td>${(x.length_m / 1000).toFixed(1)} km @ ${x.avg_grade}%</td>
    <td class="${x.pr ? 'pr' : ''}">${fmtDur(x.time_s)}${x.pr ? (x.pb_s != null ? ' 🏆 PR' : ' · first time') : ''}</td>
    <td>${x.pb_s != null ? `${fmtDur(x.pb_s)} <small class="hint">(${x.time_s <= x.pb_s ? '−' : '+'}${fmtDur(Math.abs(x.time_s - x.pb_s))})</small>` : '--'}</td>
    <td>${x.avg_power}</td><td>${x.vam} m/h</td><td>${x.avg_hr || '--'}</td></tr>`).join('')}</table></div>`;
}

function fmtGap(s) {
  const a = Math.abs(Math.round(s));
  return `${s > 0.5 ? '+' : s < -0.5 ? '−' : '±'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`;
}

// Climb panel on the HUD: the climb you're on (distance to the top, time, vs your best)
// or the next one coming up.
function updateClimbPanel(c) {
  const el = $('#climb-panel');
  el.classList.toggle('hidden', !c);
  if (!c) return;
  const head = `<div class="cname"><span>${esc(c.name)}${c.count > 1 ? ` <small class="hint">${c.index}/${c.count}</small>` : ''}</span><span class="cat">${esc(c.category)}</span></div>
    <div>${(c.length_m / 1000).toFixed(1)} km @ ${c.avg_grade}%</div>`;
  if (c.phase === 'next') {
    el.innerHTML = `${head}<div>starts in <b>${c.in_m < 1000 ? `${c.in_m} m` : `${(c.in_m / 1000).toFixed(1)} km`}</b>${c.pb_s != null ? ` · best ${fmtDur(c.pb_s)}` : ''}</div>`;
    return;
  }
  const done = Math.max(0, Math.min(1, 1 - c.to_top_m / c.length_m));
  el.innerHTML = `${head}<div class="bar"><i style="width:${(done * 100).toFixed(1)}%"></i></div>
    <div><span class="big">${c.to_top_m < 1000 ? `${c.to_top_m} m` : `${(c.to_top_m / 1000).toFixed(1)} km`}</span> to the top</div>
    <div>${fmtDur(c.time_s)}${c.pb_s != null ? ` · best ${fmtDur(c.pb_s)}` : ''}
    ${c.vs_pb_s != null ? ` · <b class="${c.vs_pb_s > 0.5 ? 'behind' : 'ahead'}">${fmtGap(c.vs_pb_s)}</b>` : ''}</div>`;
}

function statsGrid(s) {
  return `<div class="stats">
      <div>Distance<b>${((s.distance_m || 0) / 1000).toFixed(2)} km</b></div><div>Time<b>${fmtTime(s.elapsed_s || 0)}</b></div>
      <div>Avg power<b>${s.avg_power || 0} W</b></div><div>Normalized power<b>${s.np ?? '--'} W</b></div>
      <div>Max power<b>${s.max_power || 0} W</b></div><div>TSS / IF<b>${s.tss ?? '--'} / ${s.if ?? '--'}</b></div>
      <div>Avg / max HR<b>${s.avg_hr || '--'} / ${s.max_hr || '--'} bpm</b></div><div>Avg cadence<b>${s.avg_cadence || '--'} rpm</b></div>
      <div>Climbed<b>${s.climbed_m || 0} m</b></div><div>Energy<b>${s.kj || 0} kJ</b></div>
    </div>`;
}

function drawActivityChart(canvas, samples, edges = null) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  if (samples.length < 2) return;
  const n = samples.length, x = (i) => 40 + (W - 80) * i / (n - 1);
  const eles = samples.map(s => s.ele), lo = Math.min(...eles), hi = Math.max(...eles);
  g.fillStyle = 'rgba(255,255,255,.08)'; g.beginPath(); g.moveTo(x(0), H);
  samples.forEach((s, i) => g.lineTo(x(i), H - 10 - (H - 30) * (s.ele - lo) / Math.max(20, hi - lo)));
  g.lineTo(x(n - 1), H); g.fill();
  const maxP = Math.max(100, ...samples.map(s => Math.max(s.power, s.target || 0))) * 1.1;
  const yp = (p) => H - 10 - (H - 30) * p / maxP;
  // byZone: the power line takes the colour of the zone it is in (edges in W from the ride)
  const line = (key, color, smoothN = 1, byZone = null) => {
    g.strokeStyle = color; g.lineWidth = 1.4; g.beginPath();
    let started = false, prev = null;
    for (let i = 0; i < n; i++) {
      let v = 0, c = 0;
      for (let k = Math.max(0, i - smoothN + 1); k <= i; k++) { const sv = samples[k][key]; if (sv != null) { v += sv; c++; } }
      if (!c) { started = false; prev = null; continue; }
      const Y = key === 'hr' ? H - 10 - (H - 30) * (v / c - 40) / 170
        : key === 'gear' ? H - 10 - (H - 30) * (v / c - 1) / 23 : yp(v / c);
      if (byZone) {
        if (prev) { g.beginPath(); g.strokeStyle = byZone(v / c); g.moveTo(prev[0], prev[1]); g.lineTo(x(i), Y); g.stroke(); }
        prev = [x(i), Y]; continue;
      }
      if (!started) { g.moveTo(x(i), Y); started = true; } else g.lineTo(x(i), Y);
    }
    if (!byZone) g.stroke();
  };
  if (samples.some(s => s.target != null)) { g.setLineDash([4, 3]); line('target', '#ffd166'); g.setLineDash([]); }
  const gears = samples.some(s => s.gear != null);   // rides recorded before gears were kept have none
  if (gears) line('gear', '#7fb3ff', 1);
  line('power', '#ff6a13', 3, edges ? (p) => ZONE_COLORS[Math.min(zoneOf(p, edges), ZONE_COLORS.length - 1)] : powerZoneColor);
  line('hr', '#e74c3c', 1);
  g.fillStyle = 'rgba(255,255,255,.6)'; g.font = '11px system-ui';
  g.fillText(`${Math.round(maxP / 1.1)} W`, 2, yp(maxP / 1.1) + 4); g.fillText('0', 2, H - 8);
  g.fillText(`0:00`, 40, H - 1); g.fillText(fmtTime(samples[n - 1].el ?? n), W - 80, H - 1);
  g.fillStyle = 'rgba(255,255,255,.6)'; g.fillText('power (zones)', W - 255, 14); g.fillStyle = '#ffd166'; g.fillText('■ target', W - 170, 14);
  if (gears) { g.fillStyle = '#7fb3ff'; g.fillText('■ gear', W - 300, 14); }
  g.fillStyle = '#e74c3c'; g.fillText('■ HR', W - 110, 14); g.fillStyle = 'rgba(255,255,255,.4)'; g.fillText('■ elevation', W - 70, 14);
}

async function showActivity(id) {
  const a = await (await fetch(`/api/activities/${id}`)).json();
  const s = a.summary;
  const m = $('#summary');
  m.classList.remove('hidden');
  m.innerHTML = `<div class="box wide"><h2>${esc(s.route_name)}</h2>
    <div class="hint">${new Date(s.start * 1000).toLocaleString()}${s.workout ? ` · workout <b>${esc(s.workout)}</b>${s.workout_scale && s.workout_scale !== 1 ? ` at ${Math.round(s.workout_scale * 100)}%` : ''}` : ''} · FTP ${s.ftp ?? '--'} W</div>
    ${statsGrid(s)}
    ${rideAssist.summaryBlock(s)}
    <canvas id="act-chart" style="width:100%;height:180px"></canvas>
    ${zonesBlock(s)}
    ${segmentTable(s.segments)}
    ${intervalTable(a.intervals)}
    <div class="row"><a class="upload primary" href="/api/activities/${id}.tcx">Download TCX</a><a class="upload" href="/api/activities/${id}.json">Download JSON</a> ${uploadButtons(id, s)}
    <span class="sep" style="flex:1"></span><button id="act-del" class="danger">Delete</button><button id="act-close">Close</button></div></div>`;
  drawActivityChart($('#act-chart'), a.samples, s.zones?.power?.edges);
  $('#act-close').onclick = () => m.classList.add('hidden');
  $('#act-del').onclick = async () => { if (await deleteActivities([id])) m.classList.add('hidden'); };
}

// ------------------------------------------------------------------ ride --
$('#btn-ride').onclick = () => startRide();

async function startRide() {
  if (!app.routeId) return;
  if (!app.route || app.route.id !== app.routeId) await selectRoute(app.routeId);
  if (!app.route || app.route.id !== app.routeId) return;   // it could not be loaded (selectRoute said why)
  const back = outBackBox.checked && !app.route.loop;
  const ghostId = $('.ghost-pick').classList.contains('hidden') ? '' : ghostSel.value;
  const tr = app.devices.find(d => d.role === 'trainer');
  if (!tr || tr.state !== 'connected') toast('No trainer connected: power and speed stay at 0. Connect one (or the simulator) on the Devices tab.', 8000);
  send({ cmd: 'start_route', route_id: app.routeId, workout_id: app.workoutId, out_and_back: back, ghost_id: ghostId || null,
         pacers: pacers.forStart() });
  world.setGhost(!!ghostId);
  $('#m-ghost-box').classList.toggle('hidden', !ghostId);
  enterHud(back ? outAndBack(app.route) : app.route, { workout: app.workouts.find(w => w.id === app.workoutId)
    || (app.extraWorkout && app.extraWorkout.id === app.workoutId ? app.extraWorkout : null) });
}

// The HUD over the 3D view: riding (a session on the server), or watching a race (spectator:
// no session, no trainer controls). racing: a competition (race.js drives the race panels).
function enterHud(rideRoute, { workout = null, spectator = false, racing = false } = {}) {
  app.rideRoute = rideRoute;
  world.setTurnaround(rideRoute.out_and_back ? rideRoute.turnaround_m : null);
  sound.start(); sound.lastGear = null;   // the Ride click is the gesture browsers want before audio
  $('#btn-sound').classList.toggle('off', !sound.enabled);
  app.riding = !spectator; app.spectating = spectator; app.racing = racing;
  app.endSent = false; app.rideOpenedAt = performance.now();
  app.last = null;   // the previous ride's final state must not drive this one
  app.wk = workout;
  renderDevstat();
  $('#menu').classList.add('hidden'); $('#hud').classList.remove('hidden');
  $('#hud').classList.toggle('spectating', spectator);
  $('#workout-panel').classList.toggle('hidden', !app.wk);
  $('#street').classList.toggle('hidden', !street.enabled || spectator);
  if (racing) { world.setGhost(false); $('#m-ghost-box').classList.add('hidden'); }
  pacers.enter(racing || spectator);
  rideAssist.enter({ racing, workout });
  world.setPreview(false);
  world.dist = 0; world.targetDist = 0;
  setTimeout(drawHudProfile, 50);
}

// Back from the HUD (or the ride summary) to the menu.
function leaveHud() {
  $('#summary').classList.add('hidden'); $('#hud').classList.add('hidden'); $('#menu').classList.remove('hidden');
  $('#hud').classList.remove('spectating');
  if (race.active) race.leave();
  app.riding = app.spectating = app.racing = false; app.autoStarted = false;
  sound.update(0, 0, false);
  loadActivities();
  app.rideRoute = null; world.setTurnaround(null); world.setGhost(false); world.setGroup([]); world.setRace(null);
  pacers.leave();
  $('#group-panel').classList.add('hidden');
  world.setPreview(true);
  // today's plan workout ("Ride it") is for that one ride: the next Ride is what the menu shows
  if (app.extraWorkout && app.workoutId === app.extraWorkout.id) { app.workoutId = null; renderWorkouts(); }
  app.extraWorkout = null;
  updateSelection();   // this ride is now a ghost you can race
}

// Returns at(d) -> [x, y] on the canvas, for marks on top (the race draws its riders).
function drawHudProfile(pos) {
  const r = app.rideRoute || app.route; if (!r) return null;
  const c = $('#profile');
  const step = Math.max(1, Math.floor(r.points.length / 900));
  const pts = r.points.filter((_, i) => i % step === 0);
  const info = drawProfile(c, pts, { dist: pts.map(p => p[3]), pad: 8, top: 18 });
  if (pos != null && info) {
    const g = c.getContext('2d');
    const i = Math.min(pts.length - 1, Math.round(pos / r.distance_m * (pts.length - 1)));
    const X = info.x(i), Y = info.y(pts[i][2]);
    g.fillStyle = 'rgba(0,0,0,.35)'; g.fillRect(X, 0, info.W - X, info.H);
    g.fillStyle = '#fff'; g.beginPath(); g.arc(X, Y, 5, 0, 7); g.fill();
    g.font = '12px system-ui'; g.fillText(`${Math.round(pts[i][2])} m`, Math.min(info.W - 50, X + 8), Math.max(14, Y - 8));
  }
  // labels
  const g = c.getContext('2d'); g.fillStyle = 'rgba(255,255,255,.7)'; g.font = '11px system-ui';
  g.fillText(`${Math.round(Math.min(...r.points.map(p => p[2])))}–${Math.round(Math.max(...r.points.map(p => p[2])))} m`, 10, 13);
  // climbs: a bracket along the top with the category
  if (info && r.climbs) {
    const xd = (d) => info.x(Math.min(pts.length - 1, Math.max(0, Math.round(d / r.distance_m * (pts.length - 1)))));
    for (const cl of r.climbs) {
      const a = xd(cl.start_m), b = xd(cl.end_m);
      g.fillStyle = 'rgba(215,38,61,.85)'; g.fillRect(a, 16, Math.max(2, b - a), 3);
      g.fillStyle = 'rgba(255,255,255,.85)';
      const label = `${cl.category} · ${(cl.length_m / 1000).toFixed(1)} km @ ${cl.avg_grade}%`;
      if (b - a > g.measureText(label).width + 8) g.fillText(label, a + 4, 30);
    }
  }
  if (!info) return null;
  return (d) => {
    const i = Math.min(pts.length - 1, Math.max(0, Math.round(d / r.distance_m * (pts.length - 1))));
    return [info.x(i), info.y(pts[i][2])];
  };
}

// The map position at `d` metres along the ride route (minimap coordinates).
function mapPoint(r, C, d) {
  const P = r.points;
  if (r.loop) d = ((d % r.distance_m) + r.distance_m) % r.distance_m;
  let lo = 0, hi = P.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (P[m][3] <= d) lo = m; else hi = m; }
  const seg = P[hi][3] - P[lo][3], f = seg > 0 ? Math.max(0, Math.min(1, (d - P[lo][3]) / seg)) : 0;
  return [C.pts[lo][0] + (C.pts[hi][0] - C.pts[lo][0]) * f, C.pts[lo][1] + (C.pts[hi][1] - C.pts[lo][1]) * f];
}

// s: {distance, lat?, lon?}; dots (a race): [{d, color, big}]
function drawMinimap(s, dots = null) {
  const r = app.rideRoute || app.route; if (!r) return;
  const c = $('#minimap'), dpr = window.devicePixelRatio || 1;
  c.width = 220 * dpr; c.height = 220 * dpr;
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  if (!drawMinimap.cache || drawMinimap.cache.id !== r.id) {
    const lat0 = r.points[0][0], k = Math.cos(lat0 * Math.PI / 180);
    const xy = r.points.map(p => [p[1] * k, -p[0]]);
    const xs = xy.map(p => p[0]), ys = xy.map(p => p[1]);
    const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
    const sc = 190 / Math.max(maxx - minx, maxy - miny);
    const ox = 110 - (minx + maxx) / 2 * sc, oy = 110 - (miny + maxy) / 2 * sc;
    drawMinimap.cache = { id: r.id, pts: xy.map(([x, y]) => [x * sc + ox, y * sc + oy]), k, sc, ox, oy };
  }
  const C = drawMinimap.cache;
  g.lineWidth = 3; g.strokeStyle = 'rgba(255,255,255,.35)'; g.beginPath();
  C.pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
  const done = Math.floor(s.distance / r.distance_m * (C.pts.length - 1));
  g.strokeStyle = '#ff6a13'; g.beginPath();
  C.pts.slice(0, done + 1).forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
  for (const dt of dots || []) {
    const [x, y] = mapPoint(r, C, dt.d);
    g.fillStyle = dt.color; g.beginPath(); g.arc(x, y, dt.big ? 4.5 : 2.5, 0, 7); g.fill();
  }
  const [px, py] = s.lat != null ? [s.lon * C.k * C.sc + C.ox, -s.lat * C.sc + C.oy] : mapPoint(r, C, s.distance);
  g.fillStyle = '#fff'; g.beginPath(); g.arc(px, py, 5, 0, 7); g.fill();
  g.strokeStyle = '#ff6a13'; g.lineWidth = 2; g.stroke();
}

// the HUD hint while ERG is eased (s.erg_eased.why: low | stopped | ramp | step)
const ERG_HINT = { low: 'Cadence low: easing ERG', stopped: 'Spin up', ramp: 'ERG back to' };
function updateErgHint(e) {
  const el = $('#erg-hint'), text = e && ERG_HINT[e.why];
  el.className = `rider-only ${text ? e.why : 'hidden'}`;
  if (!text) return;
  el.textContent = e.why === 'ramp' ? `${text} ${e.target_w} W` : `${text} · ${e.cmd_w} / ${e.target_w} W`;
}

let lastProfileDraw = 0;
function updateHud(s) {
  $('#m-power').textContent = s.power;
  const z = powerZone(s.power);   // the zone, in its colour, beside the W/kg (same colours as the charts)
  $('#m-wkg').innerHTML = `<i class="zsw" style="background:${powerZoneColor(s.power)}"></i>Z${z + 1} · ${s.wkg.toFixed(1)} W/kg`;
  $('#m-hr').textContent = s.hr || '--';
  $('#m-cad').textContent = s.cadence;
  $('#m-speed').textContent = s.speed_kmh.toFixed(1);
  $('#m-dist').textContent = (s.distance / 1000).toFixed(2);
  $('#m-remain').textContent = `${Math.max(0, (s.route_length - s.distance) / 1000).toFixed(1)} km to go`;
  $('#m-time').textContent = fmtTime(s.clock ?? s.elapsed);   // stops while auto-paused
  $('#m-avg').textContent = `avg ${s.avg_power} W · ${s.climbed} m ↑`;
  const ge = $('#m-grade'); ge.textContent = s.grade.toFixed(1);
  ge.className = s.grade > 1 ? 'up' : s.grade < -1 ? 'down' : '';
  $('#m-tgrade').textContent = s.mode === 'erg' || (s.workout && s.workout.erg && !s.workout.done && s.workout.kind !== 'free')
    ? (s.erg_eased ? `ERG ${s.erg_eased.cmd_w} W` : 'ERG') : `trainer ${s.trainer_grade.toFixed(1)}%`;
  updateErgHint(s.erg_eased);
  $('#gear').textContent = `Gear ${s.gear}`;
  // the ratio, then what it does to your legs: at the same cadence, speed × gear_factor and
  // watts × gear_effort (air drag makes that grow faster than the ratio)
  $('#gear').title = `Virtual gear ${s.gear} of ${s.gears}: ratio ${s.gear_ratio.toFixed(2)}, ${s.gear_factor.toFixed(2)}× your real gear`
    + (s.gear_effort != null ? ` · at this cadence and grade ${s.gear_effort.toFixed(1)}× the watts (${s.gear_effort >= 1 ? 'harder' : 'easier'})` : '');
  updateClimbPanel(s.climb);
  updateGroupPanel(s);
  sound.update(s.speed_kmh / 3.6, s.cadence, s.state === 'riding');
  sound.shift(s.gear);
  if (s.ghost) {
    const g = s.ghost, el = $('#m-ghost');
    if (g.gap_s == null) { el.textContent = 'done'; el.className = 'ahead'; $('#m-ghost-sub').textContent = 'ghost beaten · ride on'; }
    else {
      const a = Math.abs(Math.round(g.gap_s));
      el.textContent = `${g.gap_s > 0.5 ? '+' : g.gap_s < -0.5 ? '−' : '±'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`;
      el.className = g.gap_s > 0.5 ? 'behind' : 'ahead';
      const m = Math.round(g.distance - s.distance);
      $('#m-ghost-sub').textContent = `ghost ${Math.abs(m) < 1000 ? `${Math.abs(m)} m` : `${(Math.abs(m) / 1000).toFixed(1)} km`} ${m >= 0 ? 'ahead' : 'behind'}`;
    }
  }
  const labels = { ready: 'Ready — pedal or press Start', riding: 'Riding', paused: 'Paused', finished: 'Finished' };
  $('#ride-state').textContent = s.auto_pause && s.auto_pause.paused && s.state === 'riding' ? 'Auto-paused' : labels[s.state] || s.state;
  rideAssist.onState(s);
  $('#btn-go').innerHTML = s.state === 'riding' ? 'Pause <kbd>Space</kbd>' : (s.state === 'ready' ? 'Start' : 'Resume') + ' <kbd>Space</kbd>';
  $('#erg-box').classList.toggle('hidden', s.mode !== 'erg' || !!s.workout);
  $('#erg-w').textContent = `${Math.round(s.erg_watts)} W`;
  $('#btn-erg').classList.toggle('primary', s.mode === 'erg');
  if (s.state === 'finished' && !app.endSent) sendEnd();
  // auto-start when the rider starts pedalling
  // auto-start when the rider starts pedalling, once the terrain around them has loaded
  // (or after 30 s on a slow connection); Start / Space always starts immediately
  // (never in a race: that starts on the race clock)
  if (s.state === 'ready' && s.power > 30 && !app.autoStarted && !app.racing &&
      (world.loading === 0 || performance.now() - app.rideOpenedAt > 30000)) { app.autoStarted = true; send({ cmd: 'resume' }); }
  street.update(s.lat, s.lon, s.heading);
  const now = performance.now();
  if (app.racing) race.afterHud(s);    // the race draws the profile and map, with every rider
  else if (now - lastProfileDraw > 1000) {
    lastProfileDraw = now;
    const r = app.rideRoute || app.route;
    // a loop is ridden lap after lap: the profile and map show where you are on this lap
    const lapD = r && r.loop && r.distance_m > 0 ? s.distance % r.distance_m : s.distance;
    pacers.drawOnProfile($('#profile'), drawHudProfile(lapD), r && r.loop ? r.distance_m : 0);
    drawMinimap({ ...s, distance: lapD }, pacers.dots());
  }
  const w = s.workout;
  if (w && app.wk) {
    $('#wk-label').textContent = w.done ? 'Workout complete 🎉' : (w.label || (w.kind === 'free' ? 'Free ride' : 'Steady'));
    $('#wk-target').textContent = w.done ? '' : w.target_w != null ? `${w.target_w} W` : 'ride by feel';
    $('#wk-left').textContent = w.done ? '' : fmtMin(w.remaining);
    $('#wk-next').textContent = w.next ? `Next: ${w.next.label || w.next.kind} ${w.next.target_w != null ? w.next.target_w + ' W' : ''} for ${fmtMin(w.next.duration)}${w.cadence ? ` · cadence ${w.cadence} rpm` : ''}` : '';
    $('#wk-scale').textContent = `${Math.round(w.scale * 100)}%`;
    $('#wk-erg').textContent = w.erg ? 'on' : 'off';
    drawWorkout($('#wk-chart'), app.wk.segments.map(sg => ({ ...sg, start: sg.start * w.scale, end: sg.end * w.scale })), w.t);
  }
}

// Riding, but the server has had no ride for a while (it restarted, or the ride ended there):
// leave the HUD instead of showing frozen numbers. (A race's rider has a session from joining.)
function noSession() {
  const since = Math.max(app.stateAt || 0, app.rideOpenedAt || 0);
  if (app.racing || performance.now() - since < 6000) return;
  toast('This ride is no longer running in openride (was it restarted?). Back to the menu.', 8000);
  leaveHud();
}

// End ride: the HUD closes on the server's 'finished'. If that never comes (the server failed
// to end the ride), offer the way out instead of leaving the rider stuck.
function sendEnd() {
  app.endSent = true;
  send({ cmd: 'end' });
  clearTimeout(sendEnd.t);
  const ride = app.rideOpenedAt;
  sendEnd.t = setTimeout(() => {
    if (!app.riding || app.rideOpenedAt !== ride) return;
    if (confirm('openride did not end this ride (the ride may not be saved). Go back to the menu anyway?')) leaveHud();
    else app.endSent = false;
  }, 15000);   // saving a long ride takes a few seconds on a slow computer
}

function togglePause() {
  sound.start();
  const st = app.last?.state;
  if (app.racing && st === 'ready') return;   // the race clock starts the ride
  if (st === 'riding') send({ cmd: 'pause' }); else { app.autoStarted = true; send({ cmd: 'resume' }); }
}
$('#btn-go').onclick = togglePause;
$('#btn-end').onclick = () => {
  const msg = app.racing && app.last?.state !== 'finished' ? 'Abandon the race (you will be DNF) and save the ride?' : 'End this ride and save it?';
  if (confirm(msg)) sendEnd();
};
$('#btn-up').onclick = () => send({ cmd: 'shift', delta: 1 });
$('#btn-down').onclick = () => send({ cmd: 'shift', delta: -1 });
$('#btn-cam').onclick = () => world.cycleCamera();
$('#btn-erg').onclick = () => toggleErg();
$('#erg-plus').onclick = () => send({ cmd: 'mode', watts: (app.last?.erg_watts || 150) + 10 });
$('#erg-minus').onclick = () => send({ cmd: 'mode', watts: (app.last?.erg_watts || 150) - 10 });
$('#eff-plus').onclick = () => send({ cmd: 'effort', delta: 0.1 });
$('#eff-minus').onclick = () => send({ cmd: 'effort', delta: -0.1 });
function toggleStreet() {
  if (!street.enabled) { toast('Choose Mapillary or Google under Rider → Street-level photos'); return; }
  $('#street').classList.toggle('hidden');
}
$('#btn-street').onclick = toggleStreet;
function toggleSound() {
  const on = sound.toggle();
  $('#btn-sound').classList.toggle('off', !on);
  toast(on ? 'Sound on' : 'Sound off', 1200);
}
$('#btn-sound').onclick = toggleSound;
function toggleErg() {
  const s = app.last; if (!s) return;
  const ergOn = s.workout ? s.workout.erg : s.mode === 'erg';
  send({ cmd: 'mode', mode: ergOn ? 'sim' : 'erg' });
}

// on-screen versions of the keyboard shortcuts, for touch screens
$('#wk-minus').onclick = () => send({ cmd: 'intensity', delta: -0.05 });
$('#wk-plus').onclick = () => send({ cmd: 'intensity', delta: 0.05 });
$('#wk-skip').onclick = () => send({ cmd: 'skip' });
$('#wk-ergb').onclick = () => toggleErg();
$('#street').addEventListener('click', (e) => {
  if (!$('#street').classList.contains('google')) $('#street').classList.toggle('big');   // Street View handles its own taps
});

// Dialogs (.modal): Escape closes the topmost one (with its own close button, so whatever
// closing does still happens), Tab stays inside it, and focus moves into it when it opens.
const openModal = () => $$('.modal:not(.hidden)').pop() || null;
const CLOSERS = '#sum-close, #act-close, #res-close, #er-close, #su-no, #cl-close, [data-act=cancel], [data-act=done]';
const typing = (el) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName) || el.isContentEditable;
window.addEventListener('keydown', (e) => {
  const m = openModal(); if (!m) return;
  if (e.key === 'Escape') {
    if (m.id === 'workout-editor') return;    // the editor asks before throwing changes away
    e.preventDefault(); e.stopImmediatePropagation();
    const c = m.querySelector(CLOSERS);
    if (c) c.click(); else m.classList.add('hidden');
  } else if (e.key === 'Tab') {
    const f = [...m.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
      .filter(x => !x.disabled && x.offsetParent !== null);
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (i < 0 || (e.shiftKey && i === 0) || (!e.shiftKey && i === f.length - 1)) {
      e.preventDefault(); f[e.shiftKey ? f.length - 1 : 0].focus();
    }
  }
}, true);   // capture: before the ride and race keys
new MutationObserver((recs) => {
  for (const r of recs) {
    const m = r.target;
    if (m.classList.contains('modal') && !m.classList.contains('hidden') && !m.contains(document.activeElement)) {
      // a field to fill in, else the way out (never Delete by accident)
      const f = m.querySelector('input:not([type=hidden]):not([type=checkbox]), select, textarea') || m.querySelector(CLOSERS) || m.querySelector('button');
      if (f) f.focus({ preventScroll: true });
    }
  }
}).observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'], childList: false });

window.addEventListener('keydown', (e) => {
  // keys typed into a form field, or used in a dialog, don't ride the bike
  if (!app.riding || typing(e.target) || openModal()) return;
  const k = e.key.toLowerCase();
  if (k === ' ') { e.preventDefault(); togglePause(); }
  else if (k === 'arrowup' || k === '+' || k === '=') send({ cmd: 'shift', delta: 1 });
  else if (k === 'arrowdown' || k === '-') send({ cmd: 'shift', delta: -1 });
  else if (k === 'c') world.cycleCamera();
  else if (k === 'e') toggleErg();
  else if (k === '[') send({ cmd: 'intensity', delta: -0.05 });
  else if (k === ']') send({ cmd: 'intensity', delta: 0.05 });
  else if (k === 's') send({ cmd: 'skip' });
  else if (k === 'l') world.lane = -world.lane;
  else if (k === 'v') toggleStreet();
  else if (k === 'f') $('#street').classList.toggle('big');
  else if (k === 'm') toggleSound();
  sound.start(); rideAssist.cues.prime();   // any key counts as the user gesture audio needs
});

function showSummary(m) {
  const s = m.summary || {};
  if (app.spectating) return;   // not ours
  if (!app.riding && $('#hud').classList.contains('hidden')) return;   // no ride on this page
  clearTimeout(sendEnd.t);
  app.riding = false; app.autoStarted = false;
  sound.update(0, 0, false);
  $('#hud').classList.add('hidden');
  $('#summary').classList.remove('hidden');
  $('#summary').innerHTML = `<div class="box wide"><h2>${s.race ? 'Race complete' : 'Ride complete'}</h2><div>${esc(s.route_name)}${s.workout ? ` · ${esc(s.workout)}` : ''}</div>
    ${race.summaryBlock(s)}
    ${pacers.summaryBlock(s)}
    ${training.summaryBlock(s, m.activity_id)}
    ${motivation.summaryBlock(s, m.activity_id)}
    ${statsGrid(s)}
    ${rideAssist.summaryBlock(s)}
    ${zonesBlock(s)}
    ${segmentTable(s.segments)}
    ${intervalTable(m.intervals)}
    <div class="row">${m.activity_id ? `<span class="hint">Saved.</span><a class="primary upload" href="/api/activities/${m.activity_id}.tcx">Download TCX</a> <button id="sum-detail">Charts</button> ${uploadButtons(m.activity_id, s)}` : '<p class="hint">Nothing was recorded.</p>'}
    <button id="sum-close">Back to menu</button></div></div>`;
  const backToMenu = leaveHud;
  // the charts open over the menu, so closing them doesn't leave an empty screen
  if (m.activity_id) $('#sum-detail').onclick = () => { backToMenu(); showActivity(m.activity_id); };
  $('#sum-close').onclick = backToMenu;
}

// ----------------------------------------------------------- group ride --
// Riders on other computers who joined the same host; the server sends who is where.
const fmtGapM = (m) => Math.abs(m) < 1000 ? `${m > 0 ? '+' : m < 0 ? '−' : ''}${Math.abs(Math.round(m))} m` : `${m > 0 ? '+' : '−'}${(Math.abs(m) / 1000).toFixed(1)} km`;
const myKit = () => (app.look ? app.look.jersey.colors[0] : '#ff6a13');
const kitDot = (id, look) => `<i style="background:${app.group && id === app.group.rider_id ? myKit() : look ? normalizeLook(look).jersey.colors[0] : groupKit(id)[0]}"></i>`;

function updateGroupPanel(s) {
  const el = $('#group-panel'), g = s.group || [];
  el.classList.toggle('hidden', !g.length);
  if (!g.length) return;
  const rows = g.map(r => ({ ...r, me: false }));
  rows.push({ id: 'me', name: (app.group && app.group.name) || 'You', gap_m: 0, wkg: s.wkg, me: true });
  rows.sort((a, b) => b.gap_m - a.gap_m);
  // the riders nearest you, at most seven rows
  const i = rows.findIndex(r => r.me), from = Math.max(0, Math.min(i - 3, rows.length - 7));
  const draft = s.draft >= 3 ? `<div class="draft" title="Air drag saved by riding behind others">Sheltered: −${s.draft}% air drag</div>` : '';
  el.innerHTML = draft + rows.slice(from, from + 7).map(r => `<div class="gr${r.me ? ' me' : ''}">
    ${r.me ? `<i style="background:${myKit()}"></i>` : kitDot(r.id, r.look)}
    <span class="n">${esc(r.name)}${motivation.badge(r.me ? app.look : r.look)}</span>
    <span class="g ${r.gap_m > 0 ? 'ahead' : r.gap_m < 0 ? 'behind' : ''}">${r.me ? '' : fmtGapM(r.gap_m)}</span>
    <span class="w">${(r.wkg || 0).toFixed(1)} W/kg</span></div>`).join('');
}

async function refreshGroup() {
  try { app.group = await (await fetch('/api/group')).json(); } catch { return; }
  $('#g-name').value = app.group.name || '';
  if (!$('#g-addr').value) $('#g-addr').value = app.group.join_host || '';
  if (!$('#g-relay').value) $('#g-relay').value = app.group.relay || '';
  renderGroup();
}

function renderGroup() {
  const g = app.group; if (!g) return;
  const others = g.riders.filter(r => r.id !== g.rider_id);
  $('#group-count').textContent = others.length ? String(others.length) : '';
  const online = g.joined && g.joined.online_code;
  $('#g-host').innerHTML = online
    ? `<h3>Your online ride</h3><p>Other riders join with the relay <b>${esc(g.joined.host.replace(/^https?:\/\//, ''))}</b>
       and the code <span class="big-code">${esc(online)}</span></p>`
    : g.hosting
    ? `<h3>You are hosting</h3><p>Other riders join with <b>${g.addresses.map(esc).join('</b> or <b>') || "this computer's address"}</b>
       and the code <span class="big-code">${esc(g.code)}</span></p>`
    : g.joined ? '' : '<p class="hint">To host a group ride on your network, start openride with <code>openride serve --lan</code>.</p>';
  $('#g-online').classList.toggle('hidden', !!g.joined);
  $('#g-host').classList.toggle('hidden', !$('#g-host').innerHTML);
  const j = g.joined;
  $('#g-leave').classList.toggle('hidden', !j);
  $('#g-status').textContent = !j ? '' : j.status === 'connected' ? `Joined ${j.host}` :
    j.status === 'connecting' ? `Connecting to ${j.host}…` : `${j.host}: ${j.error || j.status}`;
  const el = $('#g-riders');
  if (!g.riders.length) { el.innerHTML = '<p class="hint">Nobody here yet.</p>'; return; }
  el.innerHTML = g.riders.map(r => {
    const me = r.id === g.rider_id;
    const where = r.route_id && r.state !== 'menu'
      ? `${esc(r.route_name)} · ${(r.distance / 1000).toFixed(1)} km · ${r.power} W${r.state === 'paused' ? ' · paused' : ''}`
      : 'in the menu';
    const join = !me && r.route_id && r.state !== 'menu' && r.state !== 'finished'
      ? `<button data-ride-with="${esc(r.id)}">Ride with ${esc(r.name)}</button>` : '';
    return `<div class="gr">${kitDot(r.id, r.look)}<span class="n">${esc(r.name)}${motivation.badge(me ? app.look : r.look)}${me ? ' (you)' : ''}</span><span class="s">${where}</span>${join}</div>`;
  }).join('');
}

$('#g-riders').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-ride-with]'); if (!b) return;
  const r = app.group.riders.find(x => x.id === b.dataset.rideWith); if (!r) return;
  b.disabled = true;
  const res = await fetch('/api/group/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ route_id: r.route_id, route_hash: r.route_hash || null }) });
  b.disabled = false;
  const meta = await res.json().catch(() => ({}));
  if (!res.ok) { toast(meta.error || 'Could not get that route'); return; }
  await loadRoutes();
  outBackBox.checked = r.out_and_back;
  await selectRoute(meta.id || r.route_id);   // ours, or a group copy of their road
  toast(`${r.route_name} selected: press Ride to join ${r.name}`, 5000);
});
$('#g-name').onchange = async () => {
  await fetch('/api/group/name', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: $('#g-name').value }) });
  refreshGroup();
};
$('#g-join').onclick = async () => {
  const res = await fetch('/api/group/join', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ host: $('#g-addr').value, code: $('#g-code').value, name: $('#g-name').value }) });
  const j = await res.json();
  if (!res.ok) { toast(j.error || 'Could not join'); return; }
  app.group = j; renderGroup();
};
$('#g-start-online').onclick = async () => {
  const res = await fetch('/api/group/online', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ relay: $('#g-relay').value, name: $('#g-name').value }) });
  const j = await res.json();
  if (!res.ok) { toast(j.error || 'Could not start the ride'); return; }
  app.group = j; renderGroup();
};
$('#g-leave').onclick = async () => { app.group = await (await fetch('/api/group', { method: 'DELETE' })).json(); renderGroup(); };

// ------------------------------------------------------------------ boot --
{ // back from Strava's sign-in page
  const st = new URLSearchParams(location.search).get('strava');
  if (st) {
    toast({ connected: 'Strava connected', denied: 'Strava access was not granted', noscope: 'Strava: allow "upload activities" to connect',
      failed: 'Strava sign-in failed; check the client ID and secret' }[st] || st, 6000);
    history.replaceState(null, '', '/');
  }
  const ac = new URLSearchParams(location.search).get('account');      // back from the accounts site
  if (ac) {
    toast({ connected: 'Signed in to your openride account', denied: 'Sign-in was cancelled',
      failed: 'Signing in failed: check the accounts address and try again' }[ac] || ac, 6000);
    history.replaceState(null, '', '/');
  }
}
world.onProgress = (n) => $('#loading').classList.toggle('hidden', n === 0);
const tileInfo = fetch('/api/tiles').then(r => r.json()).then(t => {
  setImageryKind(t.imagery?.kind, Number(t.imagery?.max_zoom));
  $('#attrib').textContent = Object.values(t).map(s => s.attribution).join(' · ');
}).catch(() => {});
const pacers = initPacers({ world, send, toast, app });
const training = initTraining({ app, toast, esc, fmtTime, startRide, showActivity, drawWorkout });
const motivation = initMotivation({ app, toast, esc });   // goals & achievements
const race = initRace({ world, send, toast, app, enterHud, leaveHud, drawHudProfile, drawMinimap, loadRoutes, selectRoute,
  outAndBack, fmtTime });
const builder = initBuilder({ toast, loadRoutes, selectRoute, app });   // Build a route, Import from link, Famous climbs
const companion = initCompanionSettings({ toast });   // Rider tab → Phone companion (pairing, phones)
const backups = initBackupSettings({ toast });        // Rider tab → Backup & restore
// handy for debugging from the console; openride.mockRace() watches a fake race on the selected route
window.openride = { world, app, sound, rideAssist, race, pacers, builder, workoutEditor, motivation, companion, backups, mockRace: (o) => race.mockRace(o) };
connectWs();
await Promise.all([loadRoutes(), loadWorkouts(), loadSettings(), refreshGroup(), tileInfo]);
updateSelection();
if (app.routes.length) selectRoute(app.routes[0].id);
race.resume();   // reloaded during a race
