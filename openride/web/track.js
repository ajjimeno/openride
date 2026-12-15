// Track mode (openride/track/): the Track tab (events, gear, options, the track bike, your
// bests), the ride on the velodrome (its HUD panel, cues and keys) and its results in the ride
// summary. The 3D velodrome is track-view.js; the pure helpers are track-logic.js.
//
// Keys on the track: ← / → down / up the track (the black line is the bottom), A attack (the
// derny's gain-a-lap drill), C camera (chase, trackside, infield, stands).
//
// Bunch races (scratch, elimination, tempo, points, keirin) against computer riders: the
// options in the tab, the standings panel on the ride (points, laps gained or lost, who is
// out, laps to go, the bell and the sprints), the result in the summary, your record per race.
import { t, fmt, fromUnit, unitInput, onLanguageChange } from './i18n.js';
import { TrackView } from './track-view.js';
import { makeTrack, gearInfo, fmtRaceTime, fmtDelta, cueOf, newCues, mapPoints, trackS, lapText,
  RACES, raceBanner, standingsRows, lapsText } from './track-logic.js';

const SOLO = ['f200', '500', 'kilo', 'ip3000', 'ip4000', 'hour', 'derny', 'free'];
const EVENTS = [...SOLO, ...RACES];
const isRace = (e) => RACES.includes(e);
const TIMED_BY_DISTANCE = new Set(['f200', '500', 'kilo', 'ip3000', 'ip4000']);
const metres = (m, digits = 0) => t('track.unit.m', { m: fmt.num(m, digits) });
// a session clock with no event clock (free rides, the derny): 5:07, 1:02:03
const hms = (sec) => { const a = Math.max(0, Math.floor(sec || 0)), h = Math.floor(a / 3600), m = Math.floor(a % 3600 / 60), s = String(a % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`; };

export function initTrack({ world, send, toast, app, enterHud, esc, hudScale }) {
  const $ = (s) => document.querySelector(s);
  const body = $('#track-body');
  let info = null, track = null, view = null;
  let riding = false, lastCue = 0, cueTimer = null, lastBeep = null;
  const pick = { event: 'kilo', gears: {}, options: {}, vsPb: true };

  // ----------------------------------------------------------- the tab ---
  // keepPick: after a ride, only the bests are new (what the rider picked meanwhile stays)
  async function load(keepPick = false) {
    try {
      const r = await fetch('/api/track');
      if (!r.ok) throw new Error(String(r.status));
      info = await r.json();
    } catch {
      body.innerHTML = `<p class="hint">${t('track.load_failed')}</p>`;
      return false;
    }
    track = makeTrack(info.geometry);
    if (keepPick && pick.gears[pick.event]) return true;
    const st = info.settings || {};
    pick.event = EVENTS.includes(st.event) ? st.event : pick.event;
    for (const e of EVENTS) {
      const g = (st.gears || {})[e] || info.gears.defaults[e];
      pick.gears[e] = [g.chainring, g.sprocket];
      const base = e === 'derny' ? info.derny_defaults : isRace(e) && info.races ? info.races.defaults[e] : null;
      pick.options[e] = { ...(base || {}), ...((st.options || {})[e] || {}) };
    }
    if (typeof (st.options?.[pick.event] || {}).vs_pb === 'boolean') pick.vsPb = st.options[pick.event].vs_pb;
    return true;
  }

  function ensureView() {
    if (!view && info && world.renderer) {
      view = new TrackView(world, info.geometry, { look: world.rider.userData.getLook() });
    }
    return view;
  }

  // where the chosen event starts (for the preview): the server's marks, as events.py says
  function startS(e) {
    const m = info.geometry.marks;
    if (e === 'f200') return ((m['200m'] - (pick.options.f200.windup_laps || 2.5) * 250) % 250 + 250) % 250;
    if (e === 'ip3000' || e === 'ip4000') return m.pursuit_home;
    if (e === 'derny') return m.pursuit_back;     // a free ride starts rolling over the finish line
    if (e === 'keirin') return ((m.finish - 5.5 * 250) % 250 + 250) % 250;
    return m.finish;
  }

  async function open() {
    if (!info && !(await load())) return;
    render();
    if (!riding && ensureView()) { previewKit(); view.setPreview(true, startS(pick.event)); setView(true); }
  }

  // the track bike and kit for the chosen event and gear (track-kit.js), on the rider in 3D
  const gearOf = (e) => ({ chainring: pick.gears[e][0], sprocket: pick.gears[e][1] });
  function previewKit() {
    if (!view || riding) return;
    view.setLook(world.rider.userData.getLook());
    view.setEvent(pick.event, gearOf(pick.event));
  }

  function close() {
    if (!riding && view && world.override === view) setView(false);
  }

  // the velodrome instead of the route's world (menu preview or a ride)
  function setView(on) {
    world.setOverride(on ? view : null);
    document.body.classList.toggle('on-track', !!on);
  }

  // The tab follows the menu's own tabs: the velodrome shows behind the menu while it is open.
  document.querySelectorAll('nav button[data-tab]').forEach(b => b.addEventListener('click', () => {
    if (b.dataset.tab === 'track') open(); else close();
  }));

  const pbText = (key) => {
    const pb = info.pbs && info.pbs[key];
    if (!pb) return '';
    return key.startsWith('hour') ? metres(pb.distance_m) : fmtRaceTime(pb.time_s);
  };
  const keyOf = (e) => e === 'hour' ? `hour-${pick.options.hour.minutes || 60}` : e;

  function gearRow(e) {
    const [c, s] = pick.gears[e];
    const g = gearInfo(c, s, info.gears.wheel_m);
    const opts = (list, v) => list.map(x => `<option value="${x}"${x === v ? ' selected' : ''}>${x}</option>`).join('');
    return `<div class="tk-gear"><label>${t('track.gear.label')}
        <select id="tk-ring" title="${esc(t('track.gear.chainring'))}">${opts(info.gears.chainrings, c)}</select> ×
        <select id="tk-cog" title="${esc(t('track.gear.sprocket'))}">${opts(info.gears.sprockets, s)}</select></label>
      <span class="hint">${t('track.gear.info', { dev: fmt.num(g.development, 2), inches: fmt.num(g.inches, 1) })}
        · ${[100, 120, 140].map(rpm => t('track.gear.at', { rpm, speed: fmt.speed(g.kmhAt(rpm), 1) })).join(' · ')}</span></div>`;
  }

  function optionsRow(e) {
    const o = pick.options[e] || {};
    const sel = (id, list, v, fmtv = (x) => x) => `<select id="${id}">${list.map(x => `<option value="${x}"${Number(x) === Number(v) ? ' selected' : ''}>${esc(fmtv(x))}</option>`).join('')}</select>`;
    if (e === 'f200') {
      return `<label>${t('track.opt.windup')} ${sel('tk-windup', info.windups, o.windup_laps ?? 2.5, (x) => t('track.opt.laps_n', { n: fmt.dec(x, 1) }))}</label>`;
    }
    if (e === 'hour') {
      return `<label>${t('track.opt.duration')} ${sel('tk-minutes', info.hour_minutes, o.minutes ?? 60, (x) => t('track.opt.minutes_n', { n: x }))}</label>`;
    }
    const minutesChips = (cur) => `<div class="chips tk-mins">${info.session_minutes.map(x => `<button type="button" class="chip${Number(cur || 0) === x ? ' on' : ''}" data-min="${x}">${x ? t('track.opt.minutes_n', { n: x }) : t('track.opt.until_stop')}</button>`).join('')}</div>`;
    const workoutSel = (id, cur) => `<select id="${id}"><option value="">${t('track.free.no_workout')}</option>${(app.workouts || []).map(w => `<option value="${esc(w.id)}"${w.id === cur ? ' selected' : ''}>${esc(w.name)}</option>`).join('')}</select>`;
    if (isRace(e)) return raceOptions(e, o, sel);
    if (e === 'free') {
      return `<div class="tk-derny"><label class="full">${t('track.opt.duration')} ${minutesChips(o.minutes)}</label>
        <label>${t('track.free.workout')} ${workoutSel('tk-f-wk', o.workout_id)}</label>
        <label class="check"><input type="checkbox" id="tk-f-erg"${o.erg !== false ? ' checked' : ''}> ${t('track.free.erg')}</label>
        <p class="hint full">${t('track.free.hint')}</p></div>`;
    }
    if (e !== 'derny') return '';
    const sp = (k) => unitInput('speed', o[k], 1);
    const target = o.target || 'speed';
    const num = (id, v, min, max, step = 1) => `<input id="${id}" type="number" min="${min}" max="${max}" step="${step}" value="${esc(v)}">`;
    const unit = fmt.unit('speed');
    const z2 = Math.round(info.zone2_pct / 100 * info.ftp_w);
    const byPower = target === 'power' ? `
      <label>${t('track.derny.power')} <select id="tk-d-pmode"><option value="z2"${!o.ftp_pct ? ' selected' : ''}>${t('track.derny.zone2', { w: z2 })}</option>
        <option value="pct"${o.ftp_pct ? ' selected' : ''}>${t('track.derny.pct_ftp')}</option></select>
        ${o.ftp_pct ? `${num('tk-d-pct', o.ftp_pct, 30, 150)} % (${Math.round(o.ftp_pct / 100 * info.ftp_w)} W)` : ''}</label>` : '';
    const byWorkout = target === 'workout' ? `<label>${t('track.free.workout')} ${workoutSel('tk-d-wk', o.workout_id)}</label>` : '';
    const bySpeed = target === 'speed' ? `
      <label>${t('track.derny.start')} ${num('tk-d-start', sp('start_kmh'), 10, 90, 0.5)} ${unit}</label>
      <label>${t('track.derny.step')} ${num('tk-d-step', unitInput('speed', o.step_kmh, 1), 0, 10, 0.5)} ${unit}
        ${t('track.derny.every')} ${num('tk-d-steplaps', o.step_laps, 0, 50)} ${t('track.derny.laps')}</label>
      <label>${t('track.derny.max')} ${num('tk-d-max', sp('max_kmh'), 10, 90, 0.5)} ${unit}</label>` : `
      <label class="check"><input type="checkbox" id="tk-d-cruise"${o.cruise ? ' checked' : ''}> ${t('track.derny.cruise')}</label>
      <p class="hint full">${t(target === 'workout' ? 'track.derny.workout_hint' : 'track.derny.power_hint')}</p>`;
    return `<div class="tk-derny">
      <label>${t('track.derny.pace_by')} <select id="tk-d-target">${['speed', 'power', 'workout'].map(x => `<option value="${x}"${x === target ? ' selected' : ''}>${t(`track.derny.by_${x}`)}</option>`).join('')}</select></label>
      ${byPower}${byWorkout}${bySpeed}
      <label>${t('track.derny.sprint')} ${num('tk-d-sprint', o.sprint_laps, 0, 100)} ${t('track.derny.laps')}</label>
      <label>${t('track.derny.length')} ${num('tk-d-laps', o.laps, 0, 1000)} ${t('track.derny.laps')}
        ${t('track.derny.or')} ${num('tk-d-min', o.minutes, 0, 300)} ${t('track.derny.minutes')}</label>
      <div class="full">${minutesChips(o.laps ? -1 : o.minutes)}</div>
      <label>${t('track.derny.gain')} <select id="tk-d-gain">${['off', 'half', 'full'].map(g => `<option value="${g}"${o.gain === g ? ' selected' : ''}>${t(`track.derny.gain_${g}`)}</option>`).join('')}</select></label>
      <p class="hint full">${t('track.derny.hint')}</p></div>`;
  }

  // a bunch race: how many bots and how strong, the laps, and the race's own options
  function raceOptions(e, o, sel) {
    const R = info.races, n = (lo, hi, step = 1) => { const a = []; for (let x = lo; x <= hi; x += step) a.push(x); return a; };
    const maxBots = e === 'keirin' ? 8 : R.bots[1];
    const bots = Math.min(maxBots, o.bots ?? 10);
    const strength = o.strength ?? 95;
    const laps = e === 'elimination' ? (o.every || 2) * bots : e === 'keirin' ? 5.5 : (o.laps ?? R.defaults[e].laps);
    const lapList = R.laps[e] ? [...new Set([...R.laps[e], laps])].sort((a, b) => a - b) : null;
    const rows = [
      `<label>${t('track.race.bots')} ${sel('tk-r-bots', n(R.bots[0], maxBots), bots)}</label>`,
      `<label>${t('track.race.strength')} ${sel('tk-r-strength', n(60, 130, 5), strength, (x) => t('track.race.strength_n', { pct: x, w: Math.round(x / 100 * info.ftp_w) }))}</label>`,
    ];
    if (lapList) rows.push(`<label>${t('track.race.laps')} ${sel('tk-r-laps', lapList, laps, (x) => t('track.opt.laps_n', { n: x }))}
      <span class="hint">${fmt.distance(laps * 250, 2)}</span></label>`);
    if (e === 'elimination') rows.push(`<label>${t('track.race.every')} ${sel('tk-r-every', [1, 2, 3], o.every || 2, (x) => t('track.opt.laps_n', { n: x }))}</label>
      <span class="hint">${t('track.race.elim_laps', { n: laps, d: fmt.distance(laps * 250, 2) })}</span>`);
    if (e === 'points') rows.push(`<label>${t('track.race.sprint_every')} ${sel('tk-r-sprint', [5, 10], o.sprint_every || 10, (x) => t('track.opt.laps_n', { n: x }))}</label>`);
    return `<div class="tk-derny">${rows.join('')}<p class="hint full">${t(`track.race.hint.${e}`)}</p></div>`;
  }

  function raceStats() {
    const st = info.race_stats || {};
    const rows = RACES.filter(e => st[e]);
    if (!rows.length) return `<p class="hint">${t('track.race.stats_none')}</p>`;
    return `<table class="iv tk-pbs"><tr><th>${t('track.pb.event')}</th><th>${t('track.race.raced')}</th><th>${t('track.race.wins')}</th><th>${t('track.race.podiums')}</th><th>${t('track.race.best')}</th><th>${t('track.pb.date')}</th></tr>
      ${rows.map(e => { const x = st[e]; return `<tr><td>${esc(t(`track.event.${e}`))}</td><td>${x.races}</td><td><b>${x.wins}</b></td><td>${x.podiums}</td>
        <td>${x.best ? t('track.race.place_n', { n: x.best }) : '--'}</td><td>${x.last ? fmt.date(x.last * 1000) : '--'}</td></tr>`; }).join('')}</table>`;
  }

  function bikeForm() {
    const b = (info.settings && info.settings.bike) || info.bike_defaults;
    const f = (k, step) => `<label>${t(`track.bike.${k}`)} <input id="tk-b-${k}" type="number" step="${step}" min="${info.bike_ranges[k][0]}" max="${info.bike_ranges[k][1]}" value="${b[k]}"></label>`;
    return `<details class="tk-bike"><summary>${t('track.bike.title')}</summary>
      <div class="form">${f('cda', 0.005)}${f('crr', 0.0001)}${f('inertia', 0.05)}${f('bike_kg', 0.1)}
      <p class="hint full">${t('track.bike.hint')}</p>
      <div class="full row"><button type="button" id="tk-b-save">${t('common.save')}</button></div></div></details>`;
  }

  function pbTable() {
    const rows = EVENTS.filter(e => e !== 'derny').flatMap(e => e === 'hour'
      ? info.hour_minutes.map(m => [`hour-${m}`, `${t('track.event.hour')} (${t('track.opt.minutes_n', { n: m })})`])
      : [[e, t(`track.event.${e}`)]]).filter(([k]) => info.pbs && info.pbs[k]);
    if (!rows.length) return `<p class="hint">${t('track.pb.none')}</p>`;
    return `<table class="iv tk-pbs"><tr><th>${t('track.pb.event')}</th><th>${t('track.pb.best')}</th><th>${t('track.pb.speed')}</th><th>${t('track.gear.label')}</th><th>${t('track.pb.date')}</th></tr>
      ${rows.map(([k, label]) => { const p = info.pbs[k]; return `<tr><td>${esc(label)}</td><td><b>${pbText(k)}</b></td><td>${fmt.speed(p.avg_kmh || 0, 2)}</td>
        <td>${p.gear ? `${p.gear.chainring}×${p.gear.sprocket}` : '--'}</td><td>${p.start ? fmt.date(p.start * 1000) : '--'}</td></tr>`; }).join('')}</table>`;
  }

  function render() {
    if (!info) return;
    const e = pick.event;
    const chip = (x) => `<button type="button" data-ev="${x}" class="chip${x === e ? ' on' : ''}">${t(`track.event.${x}`)}</button>`;
    body.innerHTML = `<div class="chips tk-events">${SOLO.map(chip).join('')}</div>
      <div class="chips tk-events tk-races"><span class="hint">${t('track.race.title')}</span>${RACES.map(chip).join('')}</div>
      <div class="group-box tk-setup">
        <h3>${t(`track.event.${e}`)}${pbText(keyOf(e)) ? ` <small class="hint">${t('track.pb.yours', { best: pbText(keyOf(e)) })}</small>` : ''}</h3>
        <p class="hint">${t(`track.desc.${e}`)}</p>
        ${gearRow(e)}
        <p class="hint">${t('track.kit_hint')}</p>
        <div class="tk-opts">${optionsRow(e)}</div>
        ${e !== 'derny' && !isRace(e) ? `<label class="check"><input type="checkbox" id="tk-vspb"${pick.vsPb ? ' checked' : ''}> ${t('track.vs_pb')}</label>` : ''}
        <div class="row"><button type="button" id="tk-go" class="primary big">${t('track.ride')}</button>
          <span class="hint">${t('track.keys')}</span></div>
      </div>
      ${bikeForm()}
      <h3>${t('track.pb.title')}</h3>${pbTable()}
      <h3>${t('track.race.stats')}</h3>${raceStats()}`;
    body.querySelectorAll('[data-ev]').forEach(b => b.onclick = () => {
      readForm(); pick.event = b.dataset.ev; render();
      if (view && !riding) view.setPreview(true, startS(pick.event));
    });
    $('#tk-ring').onchange = $('#tk-cog').onchange = () => { readForm(); render(); };
    for (const id of ['#tk-windup', '#tk-minutes']) if ($(id)) $(id).onchange = () => { readForm(); render(); if (view && !riding) view.setPreview(true, startS(pick.event)); };
    body.querySelectorAll('[data-min]').forEach(b => b.onclick = () => {
      readForm();
      const o = pick.options[pick.event];
      o.minutes = Number(b.dataset.min);
      if (pick.event === 'derny') o.laps = 0;
      render();
    });
    for (const id of ['#tk-d-target', '#tk-d-pmode', '#tk-r-bots', '#tk-r-strength', '#tk-r-laps', '#tk-r-every', '#tk-r-sprint']) if ($(id)) $(id).onchange = () => { readForm(); render(); };
    $('#tk-go').onclick = start;
    $('#tk-b-save').onclick = saveBike;
    previewKit();
  }

  function readForm() {
    const e = pick.event;
    if (!$('#tk-ring')) return;
    pick.gears[e] = [Number($('#tk-ring').value), Number($('#tk-cog').value)];
    const o = pick.options[e] = { ...(pick.options[e] || {}) };
    if ($('#tk-windup')) o.windup_laps = Number($('#tk-windup').value);
    if ($('#tk-minutes')) o.minutes = Number($('#tk-minutes').value);
    if ($('#tk-vspb')) pick.vsPb = $('#tk-vspb').checked;
    if (isRace(e)) {
      const n = (id) => ($(id) ? Number($(id).value) : undefined);
      for (const [k, id] of [['bots', '#tk-r-bots'], ['strength', '#tk-r-strength'], ['laps', '#tk-r-laps'], ['every', '#tk-r-every'], ['sprint_every', '#tk-r-sprint']]) {
        const v = n(id); if (v != null && Number.isFinite(v)) o[k] = v;
      }
    }
    if (e === 'free') {
      o.workout_id = $('#tk-f-wk').value;
      o.erg = $('#tk-f-erg').checked;
    }
    if (e === 'derny') {
      const n = (id) => Number($(id).value);
      const kmh = (id, keep) => { if (!$(id)) return keep; const v = fromUnit('speed', Number($(id).value)); return Number.isFinite(v) ? Math.round(v * 10) / 10 : keep; };
      Object.assign(o, { start_kmh: kmh('#tk-d-start', o.start_kmh), step_kmh: kmh('#tk-d-step', o.step_kmh),
        step_laps: $('#tk-d-steplaps') ? n('#tk-d-steplaps') : o.step_laps,
        max_kmh: kmh('#tk-d-max', o.max_kmh), sprint_laps: n('#tk-d-sprint'), laps: n('#tk-d-laps'), minutes: n('#tk-d-min'), gain: $('#tk-d-gain').value });
      o.target = $('#tk-d-target').value;
      if ($('#tk-d-pmode')) o.ftp_pct = $('#tk-d-pmode').value === 'z2' ? 0 : ($('#tk-d-pct') ? n('#tk-d-pct') : 70);
      if ($('#tk-d-wk')) o.workout_id = $('#tk-d-wk').value;
      if ($('#tk-d-cruise')) o.cruise = $('#tk-d-cruise').checked;
      if (o.laps) o.minutes = 0;
    }
  }

  async function saveBike() {
    const data = {};
    for (const k of Object.keys(info.bike_defaults)) data[k] = Number($(`#tk-b-${k}`).value);
    try {
      const r = await fetch('/api/track/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
      if (!r.ok) throw new Error(String(r.status));
      info.settings = await r.json();
      toast(t('common.saved'));
      readForm(); render();
    } catch { toast(t('track.bike.not_saved')); }
  }

  // -------------------------------------------------------- the ride ---
  // the route the HUD's helpers expect (app.js drawHudProfile / drawMinimap): the black line
  function rideRoute(e) {
    const g = info.geometry, k = 111320;
    return { id: `track-${e}`, name: t(`track.event.${e}`), loop: true, distance_m: g.length, climbs: [],
      points: g.points.map((p, i) => [p[1] / k, p[0] / k, 0, i * g.step]) };
  }

  function start() {
    readForm();
    const e = pick.event;
    const tr = app.devices.find(d => d.role === 'trainer');
    if (!tr || tr.state !== 'connected') toast(t('ride.no_trainer'), 8000);
    const o = pick.options[e] || {};
    const msg = { cmd: 'start_track', event: e, gear: pick.gears[e], options: o, vs_pb: pick.vsPb };
    // a workout: the free ride's (ERG or by feel), or the one the derny follows (ERG off)
    let wid = null;
    if (e === 'free' && o.workout_id) { wid = o.workout_id; msg.workout_id = wid; msg.erg = o.erg !== false; }
    if (e === 'derny') {
      msg.derny = o;
      if (o.target === 'workout' && o.workout_id) wid = o.workout_id;
      else if (o.target === 'workout') { toast(t('track.derny.pick_workout')); return; }
    }
    send(msg);
    riding = true; lastCue = 0; lastBeep = null; lastBell = false;
    world.setGhost(false);
    enterHud(rideRoute(e), { workout: wid ? (app.workouts || []).find(w => w.id === wid) || null : null });
    $('#hud').classList.add('track');
    $('#hud').classList.toggle('derny-wk', !!wid && e === 'derny');
    $('#hud').classList.toggle('tk-free', e === 'free');
    $('#hud').classList.toggle('tk-race', isRace(e));
    $('#m-ghost-box').classList.add('hidden');
    mountPanel();
    if (ensureView()) {
      view.setLook(world.rider.userData.getLook());
      view.setEvent(e, gearOf(e));
      view.setPreview(false);
      view.me.pos = null;
      setView(true);
    }
  }

  function mountPanel() {
    let p = $('#track-panel');
    if (!p) {
      p = document.createElement('div'); p.id = 'track-panel';
      $('#left-col').prepend(p);
      const cue = document.createElement('div'); cue.id = 'track-cue'; cue.className = 'hidden';
      $('#hud').appendChild(cue);
    }
    p.classList.remove('hidden');
    p.innerHTML = `<div class="tk-head"><b id="tk-ev"></b><span id="tk-gear" class="hint"></span></div>
      <div class="tk-clock" id="tk-clock">--</div>
      <div class="tk-phase" id="tk-phase"></div>
      <div class="tk-grid">
        <div><small>${t('track.hud.lap')}</small><b id="tk-lap">--</b></div>
        <div><small>${t('track.hud.to_go')}</small><b id="tk-togo">--</b></div>
        <div><small>${t('track.hud.lap_time')}</small><b id="tk-laptime">--</b></div>
        <div><small>${t('track.hud.last_lap')}</small><b id="tk-last">--</b></div>
        <div><small>${t('track.hud.vs_pb')}</small><b id="tk-vspb">--</b></div>
        <div><small>${t('track.hud.cadence')}</small><b id="tk-cad">--</b></div>
      </div>
      <div id="tk-derny" class="hidden"></div>
      <div id="tk-race" class="hidden"></div>
      <div id="tk-splits"></div>
      <canvas id="tk-map" width="220" height="120"></canvas>
      <div class="tk-lane"><button type="button" id="tk-down" title="${esc(t('track.hud.down_title'))}">◀</button>
        <span id="tk-lane"></span><button type="button" id="tk-up" title="${esc(t('track.hud.up_title'))}">▶</button>
        <button type="button" id="tk-attack" class="hidden">${t('track.hud.attack')} <kbd>A</kbd></button></div>`;
    $('#tk-down').onclick = () => send({ cmd: 'track', op: 'lane', delta: -0.5 });
    $('#tk-up').onclick = () => send({ cmd: 'track', op: 'lane', delta: 0.5 });
    $('#tk-attack').onclick = () => send({ cmd: 'track', op: 'attack' });
  }

  function showCue(text, big = false, ms = 1600) {
    const el = $('#track-cue'); if (!el) return;
    el.textContent = text;
    el.className = big ? 'big' : '';
    void el.offsetWidth; el.classList.add('show');
    clearTimeout(cueTimer);
    cueTimer = setTimeout(() => el.classList.add('hidden'), ms);
  }

  // countdown beeps: short on 3, 2, 1, long on the gate (only with Sound on)
  function beep(long) {
    const ctx = window.openride && window.openride.sound && window.openride.sound.ctx;
    if (!ctx || ctx.state !== 'running') return;
    const o = ctx.createOscillator(), g = ctx.createGain(), now = ctx.currentTime;
    o.frequency.value = long ? 1320 : 880; o.type = 'sine';
    g.gain.setValueAtTime(0.0001, now); g.gain.exponentialRampToValueAtTime(0.25, now + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, now + (long ? 0.6 : 0.15));
    o.connect(g).connect(ctx.destination); o.start(now); o.stop(now + (long ? 0.65 : 0.2));
  }

  function phaseText(tr) {
    if (tr.race) return tr.countdown != null ? t('track.race.on_the_line', { slot: tr.race.me.slot }) : '';
    switch (tr.phase) {
      case 'countdown': return t('track.phase.countdown');
      case 'windup': {
        const left = Math.max(0, (tr.to_go_m ?? 0) - (tr.timed_to_go_m ?? 0));
        return t('track.phase.windup', { laps: fmt.dec(left / 250, 1) });
      }
      case 'timed': return tr.time_left_s != null ? t('track.phase.hour', { left: hms(tr.time_left_s) }) : t('track.phase.timed');
      case 'done': return t('track.phase.done');
      default: return tr.derny ? t(`track.derny.mode.${tr.derny.mode}`) : '';
    }
  }

  function onState(m) {
    if (!riding || !m.track) return;
    const tr = m.track;
    if (view) view.setState(m);
    const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
    set('#tk-ev', t(`track.event.${tr.event}`));
    set('#tk-gear', `${tr.gear.chainring}×${tr.gear.sprocket} · ${t('track.gear.dev', { dev: fmt.num(tr.gear.development_m, 2) })}`);
    // the big clock: the countdown, the event clock, or the session's own
    const clock = tr.countdown != null ? String(Math.ceil(tr.countdown)) : tr.clock != null ? fmtRaceTime(tr.clock, tr.phase === 'done' ? 3 : 1)
      : hms(m.clock ?? m.elapsed);
    set('#tk-clock', clock);
    set('#tk-phase', phaseText(tr));
    set('#tk-lap', lapText(tr));
    // to go: time (the hour, a derny session in minutes), laps (the derny), else metres
    set('#tk-togo', tr.time_left_s != null ? hms(tr.time_left_s)
      : tr.derny ? (tr.laps_to_go != null ? t('track.hud.laps_n', { n: tr.laps_to_go }) : '--')
      : tr.to_go_m != null ? metres(tr.phase === 'timed' ? tr.timed_to_go_m : tr.to_go_m) : '--');
    set('#tk-laptime', fmtRaceTime(tr.lap_time, 1));
    raceHud(tr);
    set('#tk-last', tr.last_lap != null ? fmtRaceTime(tr.last_lap, 2) : '--');
    const vs = $('#tk-vspb');
    if (vs && tr.race) {          // a race: your place in it instead of the gap to your best
      const mine = (tr.race.standings || []).find(r => r.me);
      vs.textContent = mine ? t('track.race.place_of', { n: mine.place, of: tr.race.standings.length }) : '--';
      vs.className = '';
      vs.previousElementSibling.textContent = t('track.race.place');
    } else if (vs) {
      if (tr.vs_pb != null) { vs.textContent = fmtDelta(tr.vs_pb); vs.className = tr.vs_pb > 0.005 ? 'behind' : 'ahead'; }
      else if (tr.pb_ahead_m != null && tr.event === 'hour') { vs.textContent = `${tr.pb_ahead_m >= 0 ? '+' : '−'}${metres(Math.abs(tr.pb_ahead_m))}`; vs.className = tr.pb_ahead_m >= 0 ? 'ahead' : 'behind'; }
      else { vs.textContent = '--'; vs.className = ''; }
    }
    set('#tk-cad', tr.erg ? `${m.cadence} rpm · ${t('track.hud.erg')}` : `${tr.cadence_gear} rpm`);
    set('#tk-lane', tr.lane < 0.1 ? t('track.hud.black_line') : t('track.hud.lane', { m: fmt.num(tr.lane, 1) }));
    // the splits, newest last, with the gap to your best at each
    const sp = $('#tk-splits');
    if (sp) sp.innerHTML = (tr.splits || []).slice(-4).map(x => `<div><span>${metres(x.m)}</span><b>${fmtRaceTime(x.t, 3)}</b>
      <span>${fmtRaceTime(x.lap_s, 3)}</span><i class="${x.vs_pb == null ? '' : x.vs_pb > 0 ? 'behind' : 'ahead'}">${x.vs_pb == null ? '' : fmtDelta(x.vs_pb, 3)}</i></div>`).join('');
    // the derny
    const d = tr.derny, dp = $('#tk-derny');
    if (dp) {
      dp.classList.toggle('hidden', !d);
      if (d) {
        const gap = d.gap_m;
        dp.innerHTML = `<div><small>${t('track.derny.gap')}</small><b class="${gap > 4 ? 'behind' : ''}">${gap < -0.5 ? t('track.derny.ahead') : metres(Math.max(0, gap), 1)}</b></div>
          <div><small>${t('track.derny.shelter')}</small><b>${tr.shelter}%</b></div>
          <div><small>${t('track.derny.pace')}</small><b>${fmt.speed(d.target_kmh, 1)}</b></div>
          ${d.power ? `<div class="full hint">${t('track.derny.power_now', { w: d.power.target_w ?? '--' })}${d.power.cruise && d.power.avg_w != null ? ' · ' + t('track.derny.you_avg', { w: d.power.avg_w }) : ''}${d.power.next ? ' · ' + t('track.derny.next_in', { s: Math.ceil(d.power.next.in_s), w: d.power.next.target_w }) : ''}</div>` : ''}
          <div class="full hint">${[d.next_step != null ? t('track.derny.next_step', { n: d.next_step }) : '',
            d.next_sprint != null ? (d.next_sprint === 0 ? t('track.derny.sprint_lap') : t('track.derny.next_sprint', { n: d.next_sprint })) : ''].filter(Boolean).join(' · ')}</div>
          ${d.sprint ? `<div class="full tk-sprint">${t('track.cue.sprint')} · ${metres(d.sprint.to_go_m)}</div>` : ''}
          ${d.attack ? `<div class="full tk-gain"><span>${t('track.derny.gained', { m: fmt.num(Math.max(0, d.attack.gained_m), 0), of: fmt.num(d.attack.target_m, 0) })}</span>
            <div class="bar"><i style="width:${Math.max(0, Math.min(100, d.attack.gained_m / d.attack.target_m * 100)).toFixed(1)}%"></i></div></div>` : ''}`;
      }
      const atk = $('#tk-attack');
      if (atk) atk.classList.toggle('hidden', !(d && d.gain !== 'off' && (d.mode === 'pace' || d.mode === 'pickup')));
    }
    // cues: the gate, splits, the sprint, a lap gained
    for (const c of newCues(tr.cues, lastCue)) {
      lastCue = c.n;
      const q = cueOf(c);
      if (q) showCue(t(q.key, q.params), q.big);
      else if (c.kind === 'split' && c.vs_pb != null) showCue(`${fmtRaceTime(c.t, 3)} ${fmtDelta(c.vs_pb, 3)}`, false, 2200);
    }
    if (tr.countdown != null) {
      const n = Math.ceil(tr.countdown);
      if (n !== lastBeep && n <= 3 && n >= 1) { lastBeep = n; beep(false); showCue(String(n), true, 900); }
    } else if (lastBeep != null && lastBeep !== 0 && tr.phase === 'timed') { lastBeep = 0; beep(true); }
    drawMap(tr);
  }

  function drawMap(tr) {
    const c = $('#tk-map'); if (!c || !track) return;
    const sc = hudScale(), W = Math.round(220 * sc), H = Math.round(120 * sc), dpr = window.devicePixelRatio || 1;
    if (c.width !== W * dpr) { c.width = W * dpr; c.height = H * dpr; c.style.width = `${W}px`; c.style.height = `${H}px`; }
    const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    if (!drawMap.cache || drawMap.cache.W !== W) drawMap.cache = { W, ...mapPoints(track, W, H, 10 * sc) };
    const M = drawMap.cache;
    g.lineWidth = 7 * sc; g.strokeStyle = 'rgba(214,170,110,.55)'; g.beginPath();
    M.pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.closePath(); g.stroke();
    const dot = (s, colour, r) => { const p = track.surface(s, 0.2), [x, y] = M.xy(p[0], p[1]); g.fillStyle = colour; g.beginPath(); g.arc(x, y, r * sc, 0, 7); g.fill(); };
    // the finish and 200 m lines
    for (const [k, col] of [['finish', '#fff'], ['200m', '#ddd']]) {
      const s = track.marks[k]; if (s == null) continue;
      const a = track.surface(s, -0.5), b = track.surface(s, 7.5), [x1, y1] = M.xy(a[0], a[1]), [x2, y2] = M.xy(b[0], b[1]);
      g.strokeStyle = col; g.lineWidth = 1.5 * sc; g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke();
    }
    if (tr.ghost_pos != null) dot(trackS(tr.start_s, tr.ghost_pos), 'rgba(143,216,255,.9)', 3.5);
    for (const r of (tr.race && tr.race.riders) || []) if (!r.out) dot(trackS(tr.start_s, r.pos), (r.kit && r.kit[0]) || '#999', 3);
    if (tr.race && tr.race.derny) dot(trackS(tr.start_s, tr.race.derny.pos), '#d62828', 4);
    if (tr.derny) {
      dot(trackS(tr.start_s, tr.derny.pos), '#d62828', 4);
      if (tr.derny.bunch_pos != null) dot(trackS(tr.start_s, tr.derny.bunch_pos), '#ff8c1a', 4);
    }
    dot(tr.s, '#fff', 5);
  }

  function leave() {
    if (!riding) return;
    riding = false;
    $('#hud').classList.remove('track', 'derny-wk', 'tk-free', 'tk-race');
    const p = $('#track-panel'); if (p) p.classList.add('hidden');
    // back in the menu: the velodrome stays behind the Track tab, else the route comes back
    const onTab = !$('#tab-track').classList.contains('hidden');
    if (view && onTab) { view.setPreview(true, startS(pick.event)); setView(true); }
    else setView(false);
    if (onTab) load(true).then(ok => ok && render());     // new bests
  }

  // keys on the track (app.js handles Space, C, M...; arrows up/down would shift: no gears here)
  window.addEventListener('keydown', (e) => {
    if (!riding || !app.riding) return;
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
    const k = e.key.toLowerCase();
    if (k === 'arrowleft') send({ cmd: 'track', op: 'lane', delta: -0.5 });
    else if (k === 'arrowright') send({ cmd: 'track', op: 'lane', delta: 0.5 });
    else if (k === 'a') send({ cmd: 'track', op: 'attack' });
  });

  // ------------------------------------------------- the race panel ---
  let lastBell = false;
  function raceHud(tr) {
    const el = $('#tk-race'), race = tr.race;
    if (!el) return;
    el.classList.toggle('hidden', !race);
    if (!race) return;
    const b = raceBanner(race);
    if (b && b.bell && !lastBell) { beep(true); showCue(t('track.cue.bell'), true, 1800); }
    lastBell = !!(b && b.bell);
    const showPts = race.kind === 'points' || race.kind === 'tempo';
    const showLaps = race.kind !== 'keirin' && race.kind !== 'elimination';
    const rows = standingsRows(race.standings, 8).map(r => `<tr class="${r.me ? 'me' : ''}${r.gap ? ' gap' : ''}${r.status === 'out' ? ' out' : ''}">
      <td>${r.place}</td><td>${esc(r.me ? t('track.race.you') : r.name)}</td>
      ${showPts ? `<td><b>${r.points}</b></td>` : ''}${showLaps ? `<td>${lapsText(r.laps)}</td>` : ''}
      <td>${r.status === 'out' ? t('track.race.status.out') : r.status === 'rel' ? t('track.race.status.rel') : r.status === 'fin' ? '🏁' : ''}</td></tr>`).join('');
    const bunch = race.on_bunch ? `<div class="full tk-gain"><span>${t('track.race.on_bunch', { m: fmt.num(Math.max(0, race.on_bunch.gained_m), 0), left: fmt.num(Math.max(0, race.on_bunch.to_catch_m), 0) })}</span>
      <div class="bar"><i style="width:${Math.max(0, Math.min(100, race.on_bunch.gained_m / 250 * 100)).toFixed(1)}%"></i></div></div>` : '';
    const last = race.last_sprint && race.last_sprint[0];
    el.innerHTML = `<div class="tk-banner${b && b.bell ? ' bell' : ''}${b && b.sprint ? ' sprint' : ''}">${b ? t(b.key, b.params) : ''}</div>
      ${bunch}
      <table class="tk-standings"><tr><th>#</th><th></th>${showPts ? `<th>${t('track.race.pts')}</th>` : ''}${showLaps ? `<th>${t('track.race.laps_col')}</th>` : ''}<th></th></tr>${rows}</table>
      ${race.eliminated && race.eliminated.length ? `<div class="hint">${t('track.race.out_list', { names: race.eliminated.slice(-6).map(esc).join(', ') })}</div>` : ''}
      ${last && race.kind === 'points' ? `<div class="hint">${t('track.race.last_sprint', { n: last.line, names: last.names.map(esc).join(', ') })}</div>` : ''}`;
  }

  function raceSummary(r) {
    const showPts = r.kind === 'points' || r.kind === 'tempo';
    const status = (x) => x.status === 'out' ? t('track.race.out_at', { n: x.out_at }) : x.status === 'rel' ? t('track.race.status.rel')
      : x.status === 'dnf' ? t('track.race.status.dnf') : '';
    let out = `<div class="tk-big">${r.status === 'dnf' ? t('track.race.status.dnf') : t('track.race.place_of', { n: r.place, of: r.of })}${r.place === 1 && r.status !== 'dnf' ? ' <span class="pr">🏆</span>' : ''}</div>
      <table class="iv"><tr><th>#</th><th>${t('track.race.rider')}</th>${showPts ? `<th>${t('track.race.pts')}</th>` : ''}<th>${t('track.race.laps_col')}</th><th></th></tr>
      ${r.results.map(x => `<tr class="${x.me ? 'me' : ''}"><td>${x.place}</td><td>${esc(x.me ? t('track.race.you') : x.name)}</td>${showPts ? `<td>${x.points}</td>` : ''}
        <td>${lapsText(x.laps)}</td><td>${status(x)}</td></tr>`).join('')}</table>`;
    if (r.sprints && r.sprints.length && r.kind === 'points') {
      out += `<h3>${t('track.race.sprints')}</h3><table class="iv">${r.sprints.map(x => `<tr><td>${t('track.hud.lap')} ${x.line}</td><td>${x.names.map(esc).join(', ')}</td></tr>`).join('')}</table>`;
    }
    return out;
  }

  // ------------------------------------------------------ the summary ---
  function summaryBlock(s) {
    const tr = s && s.activity_type === 'track' ? s.track : null;
    if (!tr) return '';
    if (tr.race) {
      return `<div class="tk-result"><h3>${t(`track.event.${tr.event}`)} <small class="hint">${t('track.race.field', { n: tr.race.of, count: tr.race.of })} · ${esc(tr.gear ? `${tr.gear.chainring}×${tr.gear.sprocket}` : '')}</small></h3>
        ${raceSummary(tr.race)}</div>`;
    }
    const r = tr.result;
    const g = tr.gear ? `${tr.gear.chainring}×${tr.gear.sprocket} (${t('track.gear.dev', { dev: fmt.num(tr.gear.development_m, 2) })})` : '';
    let out = `<div class="tk-result"><h3>${t(`track.event.${tr.event}`)}${tr.options && tr.options.minutes && tr.event === 'hour' ? ` · ${t('track.opt.minutes_n', { n: tr.options.minutes })}` : ''} <small class="hint">${esc(g)}</small></h3>`;
    if (r) {
      const main = tr.key.startsWith('hour') ? metres(r.distance_m) : fmtRaceTime(r.time_s);
      const before = tr.pb_before ? (tr.key.startsWith('hour') ? metres(tr.pb_before.distance_m) : fmtRaceTime(tr.pb_before.time_s)) : null;
      out += `<div class="tk-big">${main}${tr.pb ? ` <span class="pr">🏆 ${before ? t('track.pb.new') : t('track.pb.first')}</span>` : ''}</div>
        <div class="stats"><div>${t('track.result.avg_speed')}<b>${fmt.speed(r.avg_kmh, 2)}</b></div><div>${t('track.result.max_power')}<b>${r.max_power} W</b></div>
        <div>${t('track.result.avg_power')}<b>${r.avg_power} W</b></div><div>${t('track.result.max_speed')}<b>${fmt.speed(tr.max_kmh || 0, 1)}</b></div>
        ${before ? `<div>${t('track.result.best_before')}<b>${before}</b></div>` : ''}</div>`;
      if (r.splits && r.splits.length > 1) {
        out += `<table class="iv"><tr><th>${t('track.result.at')}</th><th>${t('track.result.time')}</th><th>${t('track.result.split')}</th><th>${t('track.result.vs_pb')}</th></tr>
          ${r.splits.map(x => `<tr><td>${metres(x.m)}</td><td>${fmtRaceTime(x.t)}</td><td>${fmtRaceTime(x.lap_s)}</td>
          <td class="${x.vs_pb == null ? '' : x.vs_pb > 0 ? 'bad' : 'good'}">${x.vs_pb == null ? '--' : fmtDelta(x.vs_pb, 3)}</td></tr>`).join('')}</table>`;
      }
    } else if (TIMED_BY_DISTANCE.has(tr.event) || tr.event === 'hour') {
      out += `<p class="hint">${t('track.result.unfinished')}</p>`;
    }
    const dn = tr.derny;
    if (dn) {
      out += `<div class="stats"><div>${t('track.result.laps')}<b>${(tr.laps || []).length}</b></div><div>${t('track.result.max_speed')}<b>${fmt.speed(tr.max_kmh || 0, 1)}</b></div></div>`;
      if (dn.sprints && dn.sprints.length) {
        out += `<h3>${t('track.result.sprints')}</h3><table class="iv"><tr><th>${t('track.hud.lap')}</th><th>${t('track.result.time')}</th><th>${t('track.pb.speed')}</th></tr>
          ${dn.sprints.map(x => `<tr><td>${x.lap}</td><td>${fmtRaceTime(x.time_s)}</td><td>${fmt.speed(x.kmh, 2)}</td></tr>`).join('')}</table>`;
      }
      if (dn.gains && dn.gains.length) {
        out += `<h3>${t('track.result.gains')}</h3><table class="iv"><tr><th>${t('track.result.target')}</th><th>${t('track.result.time')}</th><th></th></tr>
          ${dn.gains.map(x => `<tr><td>${metres(x.target_m)}</td><td>${fmtRaceTime(x.time_s, 1)}</td><td class="${x.ok ? 'good' : 'bad'}">${x.ok ? t('track.result.gained') : t('track.result.missed')}</td></tr>`).join('')}</table>`;
      }
    } else if (tr.laps && tr.laps.length > 1 && !(r && r.splits && r.splits.length > 1)) {
      out += `<p class="hint">${t('track.result.lap_times')}: ${tr.laps.map(x => fmtRaceTime(x, 2)).join(' · ')}</p>`;
    }
    return out + '</div>';
  }

  onLanguageChange(() => { if (info) render(); });

  return {
    open, leave, onState, summaryBlock,
    get riding() { return riding; },
    get view() { return view; },
  };
}
