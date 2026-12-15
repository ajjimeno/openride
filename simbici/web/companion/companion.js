// simbici phone companion: pairs with simbici on the computer (same Wi-Fi), then shows the
// ride and sends the rider's taps over one WebSocket (about one update a second).
// Its language is the phone's (i18n.js, "Automatic"); the files come from /companion/. Its units
// are the rider's setting (sent with every update; "auto" follows the phone's locale).
import '../storage-rename.js';    // first: old settings keys copied before anything reads them
import { t, fmt, errorText, onLanguageChange, setUnits, unitsPreference } from '../i18n.js';
import { ClimbMilestones, badge } from '../climb-milestones.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const fmtTime = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`; };
const fmtGap = (m) => `${m > 0 ? '+' : m < 0 ? '−' : ''}${fmt.distanceAuto(Math.abs(Math.round(m)))}`;

const milestones = new ClimbMilestones();   // the climb milestones the computer shows, here too
const st = { ws: null, last: null, route: null, routeFor: null, backoff: 1000, tab: 'ride', gearShown: null, gearHold: 0,
  skipArmed: 0, connected: false, retry: null, paired: false };
window.companion = st;      // for the browser smoke test

function toast(msg, ms = 1800) {
  const el = $('#toast'); el.textContent = msg; el.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.remove('show'), ms);
}

// A short tap you can feel: the vibration API (Android), or the iOS 18+ switch-control tick.
function haptic() {
  if (navigator.userActivation && !navigator.userActivation.hasBeenActive) return;   // browsers refuse before a real tap
  if (navigator.vibrate) { try { navigator.vibrate(12); return; } catch (e) { /* not allowed */ } }
  if (/iPhone|iPad/.test(navigator.userAgent)) $('#haptic').click();
}

// ---------------------------------------------------------------- pairing --
// Paired before? (The token itself is an HttpOnly cookie the page can't read.) Without this
// flag the page shows the pairing screen straight away instead of probing with a request.
const PAIRED = 'simbici.companion.paired';
function deviceName() {
  const ua = navigator.userAgent;
  const dev = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad' : /Android/.test(ua) ? 'Android' : /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : 'Phone';
  const br = /EdgA?\//.test(ua) ? 'Edge' : /Firefox|FxiOS/.test(ua) ? 'Firefox' : /CriOS|Chrome/.test(ua) ? 'Chrome' : /Safari/.test(ua) ? 'Safari' : '';
  return br ? `${dev} (${br})` : dev;
}

async function pair(code) {
  $('#pair-msg').textContent = t('companion.pair.pairing');
  let r;
  try {
    r = await fetch('api/pair', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: String(code).trim(), name: deviceName() }) });
  } catch (e) { $('#pair-msg').textContent = t('companion.pair.unreachable'); return false; }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) { $('#pair-msg').textContent = errorText(body, t('companion.pair.failed', { status: r.status })); return false; }
  $('#pair-msg').textContent = '';
  localStorage.setItem(PAIRED, '1');
  toast(t('companion.pair.paired', { name: body.device.name }));
  return true;
}

function showPair(msg = '') {
  st.paired = false;
  localStorage.removeItem(PAIRED);
  $('#main').classList.add('hidden');
  $('#pair').classList.remove('hidden');
  $('#pair-msg').textContent = msg;
}

$('#pair-form').onsubmit = async (e) => {
  e.preventDefault();
  const code = $('#pair-code').value.replace(/\D/g, '');
  if (code.length !== 6) { $('#pair-msg').textContent = t('companion.pair.six_digits'); return; }
  if (await pair(code)) start();
};

async function whoami() {
  try {
    const r = await fetch('api/me', { cache: 'no-store' });
    if (r.status === 401) return null;
    return r.ok ? await r.json() : undefined;
  } catch (e) { return undefined; }     // unreachable: not an answer
}

// -------------------------------------------------------------- websocket --
function connect() {
  clearTimeout(st.retry);
  if (st.ws && st.ws.readyState <= 1) return;
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/companion/ws`);
  st.ws = ws;
  ws.onopen = () => { st.connected = true; st.backoff = 1000; $('#conn').classList.add('on'); };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = async (e) => {
    if (st.ws !== ws) return;
    st.connected = false; $('#conn').classList.remove('on');
    if (e.code === 4401) { showPair(t('companion.pair.removed')); return; }
    const me = await whoami();
    if (me === null) { showPair(t('companion.pair.again')); return; }
    st.retry = setTimeout(connect, st.backoff);
    st.backoff = Math.min(st.backoff * 2, 8000);
  };
}

function send(cmd) {
  if (st.ws && st.ws.readyState === 1) { st.ws.send(JSON.stringify(cmd)); return true; }
  toast(t('companion.reconnecting'));
  connect();
  return false;
}

function onMessage(m) {
  if (m.type === 'state' || m.type === 'idle') {
    st.last = m;
    if (m.units && m.units !== unitsPreference()) setUnits(m.units);   // re-renders through onLanguageChange
    render(m);
    climbMilestones(m);
  }
  else if (m.type === 'ack') {
    if (!m.ok) toast(m.message || t('companion.not_done'));
    else if (m.cmd !== 'shift' && m.message) toast(m.message);
  }
}

// Climb milestones: each 10 % (or 25 %) of a categorised climb and its top, as a toast.
const fmtGapS = (x) => { const a = Math.abs(Math.round(x));
  return `${x > 0.5 ? '+' : x < -0.5 ? '−' : '±'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`; };
function climbMilestones(m) {
  if (m.type !== 'state' || m.route_id !== st.climbRoute || m.state === 'ready') { milestones.reset(); st.climbRoute = m.route_id; }
  if (m.type !== 'state' || !m.climb_milestones || m.climb_milestones === 'off') return;
  milestones.setStep(m.climb_milestones_every);
  for (const ev of milestones.update({ climb: m.climb, distance: m.distance, elapsed: m.elapsed })) {
    const b = badge(ev, { t, fmt, dur: fmtTime, gap: fmtGapS });
    toast(b.gap ? `${b.text} ${b.gap}` : b.text, ev.kind === 'top' ? 4000 : 2600);
    haptic();
  }
}

// ----------------------------------------------------------------- render --
const SENSORS = new Set(['power', 'cadence', 'hr', 'trainer']);
const sensorName = (k) => (SENSORS.has(k) ? t(`assist.sensor.${k}`) : k);
function render(s) {
  const riding = s.type === 'state';
  $('#idle').classList.toggle('hidden', riding);
  $('#title').textContent = riding ? s.route_name : 'simbici';
  $$('.controls button').forEach(b => { b.disabled = !riding || s.state === 'finished'; });
  if (!riding) {
    for (const id of ['#m-power', '#m-hr', '#m-cad', '#m-speed', '#m-grade', '#m-time', '#m-dist', '#m-gear']) $(id).textContent = '--';
    $('#workout').classList.add('hidden'); $('#b-skip').classList.add('hidden');
    drawScreen(null);
    return;
  }
  $('#m-power').textContent = s.power;
  $('#m-hr').textContent = s.hr || '--';
  $('#m-cad').textContent = s.cadence;
  $('#m-speed').textContent = fmt.value('speed', s.speed_kmh || 0, 1);
  const g = $('#m-grade'); g.textContent = fmt.num(s.grade || 0, 1); g.className = s.grade > 1 ? 'up' : s.grade < -1 ? 'down' : '';
  $('#m-time').textContent = fmtTime(s.clock ?? s.elapsed);   // the ride clock stops while auto-paused
  // auto-paused, or a sensor that stopped reporting: next to the route name
  const lost = (s.dropouts || []).map(d => sensorName(d.sensor));
  $('#title').textContent = s.route_name + (s.auto_pause && s.auto_pause.paused ? ` · ${t('companion.auto_paused')}` : '')
    + (lost.length ? ` · ${t('companion.no_signal', { sensors: lost.join(', ') })}` : '');
  $('#m-dist').textContent = fmt.value('distance', s.distance, 2);
  // the gear we just asked for stays shown until the computer confirms it (no flicker back)
  if (performance.now() > st.gearHold || s.gear === st.gearShown) { st.gearShown = s.gear; $('#m-gear').textContent = s.gear; }
  $('#b-pause').textContent = t(s.state === 'riding' ? 'companion.pause' : s.state === 'ready' ? 'companion.start' : 'companion.resume');
  $('#b-pause').classList.toggle('primary', s.state !== 'riding');
  const w = s.workout;
  const wkOn = !!w && !w.done;
  $('#workout').classList.toggle('hidden', !w);
  if (w) {
    $('#wk-label').textContent = w.done ? t('companion.workout.complete')
      : (w.label || t(w.kind === 'free' ? 'companion.workout.free' : w.kind === 'ramp' ? 'companion.workout.ramp' : 'companion.workout.steady'));
    $('#wk-step').textContent = w.done ? '' : t('companion.workout.step', { n: w.index + 1 });
    $('#wk-target').textContent = w.done ? '' : w.target_w != null ? `${w.target_w} W` : t('companion.workout.by_feel');
    $('#wk-left').textContent = w.done ? '' : fmtTime(w.remaining);
    $('#wk-next').textContent = w.next ? t('companion.workout.next', { label: w.next.label || w.next.kind,
      target: w.next.target_w != null ? ` ${w.next.target_w} W` : '', time: fmtTime(w.next.duration) }) : '';
  }
  $('#b-skip').classList.toggle('hidden', !wkOn);
  // the +/- pair: workout intensity, the ERG target, or nothing until ERG is on
  const ergOn = w ? w.erg : s.mode === 'erg';
  $('#b-erg').textContent = w ? `${Math.round((w.scale || 1) * 100)}% · ${t(ergOn ? 'companion.erg_on' : 'companion.erg_off')}`
    : ergOn ? `ERG ${Math.round(s.erg_watts)} W` : t('companion.erg_off');
  const adjOk = !!w || ergOn;
  $('#b-minus').disabled = $('#b-plus').disabled = !adjOk || s.state === 'finished';
  if (st.tab === 'screen') drawScreen(s);
}

// ------------------------------------------------------------ second screen --
function canvas2d(c) {
  const dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  return [g, W, H];
}

async function loadRoute(s) {
  const key = `${s.route_id}:${s.route_length}`;
  if (st.routeFor === key) return;
  st.routeFor = key;
  try {
    const r = await fetch('api/route', { cache: 'no-store' });
    st.route = r.ok ? await r.json() : null;
  } catch (e) { st.route = null; st.routeFor = null; }
  if (st.tab === 'screen' && st.last) drawScreen(st.last);
}

function where(r, d) {      // index into the route's points at distance d (wraps on loops)
  const P = r.points;
  if (r.loop) d = ((d % r.distance_m) + r.distance_m) % r.distance_m;
  let lo = 0, hi = P.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (P[m][3] <= d) lo = m; else hi = m; }
  const seg = P[hi][3] - P[lo][3], f = seg > 0 ? Math.max(0, Math.min(1, (d - P[lo][3]) / seg)) : 0;
  return [lo, hi, f];
}

// metres to the finish; lap after lap until the rider stops (no ride_length): to the end of this lap
function toGo(s) {
  if (s.ride_length != null) return Math.max(0, s.ride_length - s.distance);
  if (s.ride_length === null && s.route_length > 0) return s.route_length - (s.distance % s.route_length);
  return Math.max(0, s.route_length - s.distance);
}

function drawProfile(s, dots) {
  const [g, W, H] = canvas2d($('#profile'));
  const r = st.route; if (!r || !s) { $('#pr-label').textContent = ''; return; }
  const P = r.points, eles = P.map(p => p[2]);
  const lo = Math.min(...eles), hi = Math.max(...eles), span = Math.max(20, hi - lo);
  const x = (d) => 4 + d / r.distance_m * (W - 8), y = (e) => H - 6 - (e - lo) / span * (H - 26);
  g.beginPath(); g.moveTo(x(0), H);
  P.forEach(p => g.lineTo(x(p[3]), y(p[2])));
  g.lineTo(x(r.distance_m), H); g.closePath();
  g.fillStyle = 'rgba(255,106,19,.35)'; g.fill();
  g.strokeStyle = '#ff6a13'; g.lineWidth = 1.5; g.beginPath();
  P.forEach((p, i) => i ? g.lineTo(x(p[3]), y(p[2])) : g.moveTo(x(p[3]), y(p[2]))); g.stroke();
  for (const cl of r.climbs || []) {
    g.fillStyle = 'rgba(215,38,61,.9)'; g.fillRect(x(cl.start_m), 2, Math.max(2, x(cl.end_m) - x(cl.start_m)), 3);
  }
  const at = (d) => { const [a, b, f] = where(r, d); return [x(P[a][3] + (P[b][3] - P[a][3]) * f), y(P[a][2] + (P[b][2] - P[a][2]) * f)]; };
  for (const dt of dots) { const [X, Y] = at(dt.d); g.fillStyle = dt.color || '#9aa6b4'; g.beginPath(); g.arc(X, Y, 3, 0, 7); g.fill(); }
  const d = r.loop ? s.distance % r.distance_m : Math.min(s.distance, r.distance_m);
  const [X, Y] = at(d);
  g.fillStyle = 'rgba(0,0,0,.35)'; g.fillRect(X, 0, W - X, H);
  g.fillStyle = '#fff'; g.beginPath(); g.arc(X, Y, 5, 0, 7); g.fill();
  $('#pr-label').textContent = t('companion.screen.profile_label', { lo: fmt.value('height', lo), hi: fmt.elevation(hi),
    dist: fmt.distance(toGo(s)) });
}

function drawMap(s, dots) {
  const [g, W, H] = canvas2d($('#minimap'));
  const r = st.route; if (!r || !s) return;
  const P = r.points, k = Math.cos(P[0][0] * Math.PI / 180);
  const xs = P.map(p => p[1] * k), ys = P.map(p => -p[0]);
  const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
  const sc = Math.min((W - 20) / Math.max(1e-9, maxx - minx), (H - 20) / Math.max(1e-9, maxy - miny));
  const ox = W / 2 - (minx + maxx) / 2 * sc, oy = H / 2 - (miny + maxy) / 2 * sc;
  const pt = (i) => [xs[i] * sc + ox, ys[i] * sc + oy];
  const at = (d) => { const [a, b, f] = where(r, d); const A = pt(a), B = pt(b); return [A[0] + (B[0] - A[0]) * f, A[1] + (B[1] - A[1]) * f]; };
  g.lineWidth = 4; g.lineJoin = 'round'; g.strokeStyle = 'rgba(255,255,255,.3)'; g.beginPath();
  P.forEach((_, i) => { const [X, Y] = pt(i); i ? g.lineTo(X, Y) : g.moveTo(X, Y); }); g.stroke();
  const [done] = where(r, s.distance);
  g.strokeStyle = '#ff6a13'; g.beginPath();
  for (let i = 0; i <= done; i++) { const [X, Y] = pt(i); i ? g.lineTo(X, Y) : g.moveTo(X, Y); }
  g.stroke();
  for (const dt of dots) { const [X, Y] = at(dt.d); g.fillStyle = dt.color || '#9aa6b4'; g.beginPath(); g.arc(X, Y, 3.5, 0, 7); g.fill(); }
  const [X, Y] = s.lat != null ? [s.lon * k * sc + ox, -s.lat * sc + oy] : at(s.distance);
  g.fillStyle = '#fff'; g.beginPath(); g.arc(X, Y, 6, 0, 7); g.fill();
  g.strokeStyle = '#ff6a13'; g.lineWidth = 2.5; g.stroke();
}

const PHASES = { waiting: 'companion.race.phase.waiting', racing: 'companion.race.phase.racing', finished: 'companion.race.phase.finished' };
const tPhase = (p) => (PHASES[p] ? t(PHASES[p]) : p);

function drawStandings(s) {
  const ol = $('#standings'); ol.textContent = '';
  const row = (pos, name, right, { me = false, color = null } = {}) => {
    const li = document.createElement('li'); if (me) li.className = 'me';
    const p = document.createElement('span'); p.className = 'pos'; p.textContent = pos ?? '';
    const sw = document.createElement('i'); sw.className = 'sw'; if (color) sw.style.background = color;
    const n = document.createElement('span'); n.className = 'name'; n.textContent = name;
    const g = document.createElement('span'); g.textContent = right;
    li.append(p, sw, n, g); ol.append(li);
  };
  if (s && s.race) {
    const R = s.race;
    const phase = R.phase === 'waiting' && R.countdown_s > 0 ? t('companion.race.starts_in', { time: fmtTime(R.countdown_s) })
      : tPhase(R.phase);
    $('#st-title').textContent = `${R.name || t('companion.race.race')} · ${phase}`;
    let prev = null;
    for (const r of R.riders) {
      if (prev != null && r.pos != null && prev != null && r.pos > prev + 1) row('', '…', '');
      row(r.pos ? `${r.pos}.` : '', r.me ? t('companion.race.you_name', { name: r.name }) : r.name,
        r.me ? t('companion.race.of_riders', { count: R.of }) : fmtGap(r.gap_m), { me: r.me, color: r.color });
      prev = r.pos;
    }
  } else if (s && s.group && s.group.length) {
    $('#st-title').textContent = t('companion.screen.group');
    const rows = [...s.group.map(r => ({ ...r, me: false })), { name: t('companion.screen.you'), gap_m: 0, me: true }].sort((a, b) => b.gap_m - a.gap_m);
    rows.forEach((r, i) => row(`${i + 1}.`, r.name, r.me ? (s.wkg != null ? `${fmt.num(s.wkg, 1)} W/kg` : '') : fmtGap(r.gap_m), { me: r.me }));
  } else {
    $('#st-title').textContent = t('companion.screen.riders');
    const li = document.createElement('li'); li.className = 'empty';
    li.textContent = s ? t('companion.screen.alone') : t('companion.screen.no_ride');
    ol.append(li);
  }
}

function drawScreen(s) {
  if (s && s.type === 'state') loadRoute(s);
  const dots = !s ? [] : s.race ? s.race.riders.filter(r => !r.me).map(r => ({ d: r.d, color: r.color }))
    : (s.group || []).map(r => ({ d: r.d, color: '#4fc3f7' }));
  drawProfile(s && s.type === 'state' ? s : null, dots);
  drawMap(s && s.type === 'state' ? s : null, dots);
  drawStandings(s && s.type === 'state' ? s : null);
}

// --------------------------------------------------------------- controls --
function shift(delta) {
  const s = st.last; if (!s || s.type !== 'state') return;
  haptic();
  if (!send({ cmd: 'shift', delta })) return;
  const want = Math.max(1, Math.min(s.gears || 24, (st.gearShown ?? s.gear) + delta));
  st.gearShown = want; st.gearHold = performance.now() + 1500;
  $('#m-gear').textContent = want;
  const box = $('.gear'); box.classList.add('bump'); setTimeout(() => box.classList.remove('bump'), 250);
}
$('#b-up').onclick = () => shift(1);
$('#b-down').onclick = () => shift(-1);
$('#b-plus').onclick = () => { haptic(); send({ cmd: 'adjust', delta: 1 }); };
$('#b-minus').onclick = () => { haptic(); send({ cmd: 'adjust', delta: -1 }); };
$('#b-erg').onclick = () => send({ cmd: 'erg' });
$('#b-pause').onclick = () => { haptic(); send({ cmd: st.last && st.last.state === 'riding' ? 'pause' : 'resume' }); };
$('#b-lap').onclick = () => { haptic(); send({ cmd: 'lap' }); };
$('#b-skip').onclick = () => {     // two taps, like the handlebar button: no skipping by accident
  const b = $('#b-skip');
  // one timer: an older one must not show the button unarmed while it still is
  clearTimeout(st.skipTimer);
  const disarm = () => { st.skipArmed = 0; b.classList.remove('armed'); b.textContent = t('companion.skip'); };
  if (!st.skipArmed || performance.now() - st.skipArmed > 3000) {
    st.skipArmed = performance.now(); b.classList.add('armed'); b.textContent = t('companion.skip_again');
    st.skipTimer = setTimeout(disarm, 3000);
    return;
  }
  disarm();
  send({ cmd: 'skip' });
};
$('#b-end').onclick = () => {
  $('#confirm-text').textContent = t(st.last && st.last.race ? 'companion.confirm.leave_race' : 'companion.confirm.end');
  $('#confirm').classList.remove('hidden');
};
$('#confirm-no').onclick = () => $('#confirm').classList.add('hidden');
$('#confirm-yes').onclick = () => { $('#confirm').classList.add('hidden'); send({ cmd: 'end', confirm: true }); };

$$('nav button').forEach(b => b.onclick = () => {
  st.tab = b.dataset.tab;
  $$('nav button').forEach(x => x.classList.toggle('active', x === b));
  $('#tab-ride').classList.toggle('hidden', st.tab !== 'ride');
  $('#tab-screen').classList.toggle('hidden', st.tab !== 'screen');
  if (st.tab === 'screen') drawScreen(st.last);
});
window.addEventListener('resize', () => { if (st.tab === 'screen') drawScreen(st.last); });

// ------------------------------------------------------------- keep awake --
// The Wake Lock API needs a secure page (https or localhost); over plain http on the local
// network most browsers hide it, so the rider gets a hint instead.
let lock = null;
async function keepAwake() {
  if (!('wakeLock' in navigator)) {
    if (!localStorage.getItem('simbici.companion.awakeHint')) {
      const b = $('#banner');
      b.textContent = t('companion.awake_hint');
      b.classList.remove('hidden');
      b.onclick = () => { b.classList.add('hidden'); localStorage.setItem('simbici.companion.awakeHint', '1'); };
    }
    return;
  }
  if (lock && !lock.released) return;
  try { lock = await navigator.wakeLock.request('screen'); } catch (e) { /* needs a tap first, or battery saver */ }
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible' || !st.paired) return;
  keepAwake();
  if (!st.ws || st.ws.readyState > 1) { st.backoff = 1000; connect(); }
});
document.addEventListener('pointerdown', () => { if (st.paired) keepAwake(); }, { passive: true });

// ------------------------------------------------------------------- boot --
onLanguageChange(() => { if (st.last) render(st.last); });

function start() {
  st.paired = true;
  $('#pair').classList.add('hidden');
  $('#main').classList.remove('hidden');
  keepAwake();
  connect();
}

async function boot() {
  const m = location.hash.match(/pair=(\d{6})/);
  if (m) {
    history.replaceState(null, '', location.pathname);     // the code is spent: not in the history
    if (await pair(m[1])) { start(); return; }
    if (localStorage.getItem(PAIRED) && await whoami()) { start(); return; }   // an old QR code scanned again
    showPair($('#pair-msg').textContent);
    return;
  }
  if (localStorage.getItem(PAIRED)) start();       // the socket tells if the phone was removed meanwhile
  else showPair();
}
boot();
