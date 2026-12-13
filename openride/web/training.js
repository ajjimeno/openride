// Training & progress (optional, the training_enabled setting): the Progress tab (power curve,
// FTP estimates, fitness / fatigue / form, weekly totals, the training plan), today's plan
// workout on the Workouts tab and "how hard was it" after a plan ride. Off: nothing here shows
// and the server's /api/training endpoints answer 404.

import { zoneStrip } from './zones.js';

const COL = { all: '#e8600f', recent: '#3a8ee6', ctl: '#3a8ee6', atl: '#e0527f', tsb: '#b88a20' };
const INK = 'rgba(255,255,255,.62)', GRID = 'rgba(255,255,255,.08)';
const FEEL = [['easy', 'Easy'], ['right', 'About right'], ['hard', 'Hard']];
const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

const durLabel = (s) => s < 60 ? `${s}s` : s < 3600 ? `${s / 60}m`.replace('.5m', 'm30') : `${s / 3600}h`;
const day = (iso) => new Date(iso + 'T12:00:00');
const fmtDay = (iso) => day(iso).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
const hours = (s) => `${Math.floor(s / 3600)}:${String(Math.round(s % 3600 / 60)).padStart(2, '0')}`;

function canvasCtx(canvas) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth || 600, H = canvas.clientHeight || 220;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  g.font = '12px system-ui'; g.lineJoin = 'round'; g.lineCap = 'round';
  return { g, W, H };
}

// a readout that follows the pointer (mouse or touch) over a chart
function hover(canvas, draw) {
  const at = (e) => { const r = canvas.getBoundingClientRect(); draw(e.clientX - r.left); };
  canvas.onpointermove = at; canvas.onpointerdown = at;
  canvas.onpointerleave = () => draw(null);
}

export function initTraining({ app, toast, esc, fmtTime, startRide, showActivity, drawWorkout }) {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];
  let on = false, data = null, planView = null, unit = 'w', pmcDays = 120;
  const post = async (url, body) => {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  };

  function configure(settings) {
    on = !!settings.training_enabled;
    const nav = $('nav [data-tab=progress]');
    nav.classList.toggle('hidden', !on);
    if (!on) {
      $('#today-workout').classList.add('hidden');
      if (nav.classList.contains('active')) $('nav [data-tab=routes]').click();
      return;
    }
    refreshToday();
  }

  // ------------------------------------------------------------ Progress tab --
  async function open() {
    if (!on) return;
    const el = $('#progress-body');
    if (!data) el.innerHTML = '<p class="hint">Reading your rides…</p>';
    const [p, pl] = await Promise.all([fetch('/api/training'), fetch('/api/training/plan')]);
    if (!p.ok) { el.innerHTML = '<p class="hint">Training & progress is off.</p>'; return; }
    data = await p.json(); planView = await pl.json();
    render();
  }

  function render() {
    const d = data, now = d.now, est = d.estimate;
    const wkg = d.weight_kg ? (d.ftp / d.weight_kg).toFixed(2) : '--';
    const tsbHint = now.tsb > 5 ? 'fresh' : now.tsb < -20 ? 'tired: rest soon' : now.tsb < -10 ? 'training hard' : 'balanced';
    $('#progress-body').innerHTML = `
      <div class="tr-tiles">
        <div><span>Fitness (CTL)</span><b>${Math.round(now.ctl)}</b><em>42-day load</em></div>
        <div><span>Fatigue (ATL)</span><b>${Math.round(now.atl)}</b><em>7-day load</em></div>
        <div><span>Form (TSB)</span><b>${now.tsb > 0 ? '+' : ''}${Math.round(now.tsb)}</b><em>${tsbHint}</em></div>
        <div><span>FTP</span><b>${d.ftp} W</b><em>${wkg} W/kg</em></div>
      </div>
      ${ftpBox(est)}
      <section class="tr-sec" id="tr-plan">${planHtml()}</section>
      <section class="tr-sec"><div class="tr-head"><h3>Power curve</h3>
        <div class="chips">${['w', 'wkg'].map(u => `<button class="chip ${unit === u ? 'on' : ''}" data-unit="${u}">${u === 'w' ? 'Watts' : 'W/kg'}</button>`).join('')}</div></div>
        <canvas id="tr-curve" class="tr-chart"></canvas>
        <div class="tr-legend"><span><i style="background:${COL.all}"></i>All time</span><span><i style="background:${COL.recent}"></i>Last ${Math.round(d.curve.recent_days / 7)} weeks</span></div>
        ${curveTable()}</section>
      <section class="tr-sec"><div class="tr-head"><h3>Fitness, fatigue and form</h3>
        <div class="chips">${[[42, '6 weeks'], [120, '4 months'], [365, '1 year']].map(([n, l]) => `<button class="chip ${pmcDays === n ? 'on' : ''}" data-days="${n}">${l}</button>`).join('')}</div></div>
        <canvas id="tr-pmc" class="tr-chart"></canvas>
        <div class="tr-legend"><span><i style="background:${COL.ctl}"></i>Fitness (CTL)</span><span><i style="background:${COL.atl}"></i>Fatigue (ATL)</span>
          <span><i style="background:${COL.tsb}"></i>Form (TSB)</span><span><i style="background:rgba(255,255,255,.25)"></i>Daily TSS</span></div>
        <p class="hint">Fitness and fatigue are 42- and 7-day weighted averages of each day's training stress (TSS); form is fitness minus fatigue going into the day.</p></section>
      <section class="tr-sec"><h3>Weekly totals</h3><canvas id="tr-weeks" class="tr-chart short"></canvas>${weeksTable()}</section>
      ${weekZones()}
      ${d.ftp_history.length ? `<section class="tr-sec"><h3>FTP history</h3><table class="iv tr-table"><tr><th>Date</th><th>FTP</th><th>From</th></tr>
        ${d.ftp_history.slice().reverse().map(h => `<tr><td>${fmtDay(h.date)}</td><td>${h.from} → <b>${h.to} W</b></td><td>${esc(methodName(h.method))}</td></tr>`).join('')}</table></section>` : ''}
      <p class="hint">${d.rides} ride${d.rides === 1 ? '' : 's'} · computed in ${d.index.ms} ms${d.index.read ? ` (${d.index.read} read)` : ''}</p>`;
    drawCurve(); drawPmc(); drawWeeks();
    $$('#progress-body [data-unit]').forEach(b => b.onclick = () => { unit = b.dataset.unit; render(); });
    $$('#progress-body [data-days]').forEach(b => b.onclick = () => { pmcDays = Number(b.dataset.days); render(); });
    $$('#progress-body [data-ride]').forEach(a => a.onclick = (e) => { e.preventDefault(); showActivity(a.dataset.ride); });
    bindFtp(); bindPlan();
  }

  const methodName = (m) => ({ '20min': '95% of best 20 min', cp: 'critical power fit', test: 'FTP test', manual: 'set by hand' }[m] || m || '');
  const rideLinks = (rides) => rides.map(r => `<a href="#" data-ride="${esc(r.id)}">${fmtDay(r.date)}${r.workout ? ` ${esc(r.workout)}` : r.name ? ` ${esc(r.name)}` : ''}</a>`).join(', ');

  function ftpBox(est) {
    const s = est.suggested;
    const others = est.methods.filter(m => !s || m.method !== s.method);
    const list = others.length ? `<div class="hint">${s ? 'Other estimates' : 'Estimates from the last 6 weeks'}: ${others.map(m =>
      `${esc(m.label)} → <b>${m.ftp} W</b> (${rideLinks(m.rides)})`).join('; ')}</div>` : '';
    if (!s) {
      return `<div class="group-box tr-ftp"><b>FTP</b> <span class="hint">${est.methods.length ? 'No change to suggest.' :
        'No hard efforts in the last 6 weeks to estimate FTP from (a 20 min effort near FTP, 3–20 min efforts, or an FTP test workout).'}</span>${list}</div>`;
    }
    const up = s.ftp > est.current;
    return `<div class="group-box tr-ftp suggest"><div class="row"><span>Your rides suggest an FTP of <b class="big-num">${s.ftp} W</b>
      <span class="hint">(now ${est.current} W, ${up ? '+' : ''}${s.ftp - est.current} W)</span></span>
      <span class="sep" style="flex:1"></span><button class="primary" id="tr-ftp-ok">Use ${s.ftp} W</button><button id="tr-ftp-no">Ignore</button></div>
      <div class="hint">${esc(s.label)}, from ${rideLinks(s.rides)}. Workout targets follow FTP.</div>${list}</div>`;
  }

  function bindFtp() {
    const s = data.estimate.suggested;
    if (!s) return;
    $('#tr-ftp-ok').onclick = async () => {
      try {
        const r = await post('/api/training/ftp', { ftp: s.ftp, method: s.method, rides: s.rides.map(x => x.id) });
        app.settings = r.settings; app.ftp = r.settings.ftp_w;
        const f = document.querySelector('#settings-form [name=ftp_w]'); if (f) f.value = app.ftp;
        toast(`FTP set to ${app.ftp} W`);
        open(); refreshToday();
      } catch (e) { toast(e.message); }
    };
    $('#tr-ftp-no').onclick = async () => { await post('/api/training/ftp', { dismiss: s.ftp }); toast('Ignored: it is suggested again only if it changes'); open(); };
  }

  // ---- power curve
  const curveVal = (c) => unit === 'w' ? c.w : c.wkg;
  function curveTable() {
    const keys = [5, 60, 300, 1200, 3600], d = data.curve;
    const pick = (set, s) => set.find(c => c.s === s);
    const cell = (c) => { const v = c && curveVal(c); return v == null ? '--' : `${unit === 'w' ? v + ' W' : v.toFixed(2)}`; };
    return `<table class="iv tr-table"><tr><th></th>${keys.map(k => `<th>${durLabel(k)}</th>`).join('')}</tr>
      <tr><td>All time</td>${keys.map(k => { const c = pick(d.all, k); const id = c && (unit === 'w' ? c.id : c.wkg_id);
        return `<td>${id ? `<a href="#" data-ride="${esc(id)}">${cell(c)}</a>` : cell(c)}</td>`; }).join('')}</tr>
      <tr><td>Last 6 weeks</td>${keys.map(k => `<td>${cell(pick(d.recent, k))}</td>`).join('')}</tr></table>`;
  }

  function drawCurve() {
    const cv = $('#tr-curve');
    const { all, recent } = data.curve;
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 46, R = 12, T = 12, B = 24;
      const vals = all.map(curveVal).filter(v => v != null);
      if (!vals.length) { g.fillStyle = INK; g.fillText('No rides with power yet', L, H / 2); return; }
      const top = Math.max(...vals) * 1.08;
      const x = (s) => L + (W - L - R) * Math.log(s) / Math.log(3600), y = (v) => H - B - (H - T - B) * v / top;
      g.strokeStyle = GRID; g.fillStyle = INK; g.lineWidth = 1;
      const step = unit === 'w' ? (top > 800 ? 200 : 100) : (top > 8 ? 2 : 1);
      for (let v = 0; v < top; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); if (y(v) > T + 14) g.fillText(`${v}`, 6, y(v) + 4); }
      g.fillText(unit === 'w' ? 'W' : 'W/kg', 6, T + 4);
      for (const s of [1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600]) {
        g.beginPath(); g.moveTo(x(s), T); g.lineTo(x(s), H - B); g.stroke();
        const t = durLabel(s); g.fillText(t, Math.min(W - R - g.measureText(t).width, x(s) - g.measureText(t).width / 2), H - 6);
      }
      const line = (set, col, width = 2) => {
        g.strokeStyle = col; g.lineWidth = width; g.beginPath(); let started = false;
        for (const c of set) { const v = curveVal(c); if (v == null) continue; started ? g.lineTo(x(c.s), y(v)) : g.moveTo(x(c.s), y(v)); started = true; }
        g.stroke();
      };
      line(recent, COL.recent, 5); line(all, COL.all);   // the recent curve under, wider: seen where they coincide
      if (mx == null) return;
      let best = all[0];
      for (const c of all) if (Math.abs(x(c.s) - mx) < Math.abs(x(best.s) - mx)) best = c;
      const r = recent.find(c => c.s === best.s);
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.beginPath(); g.moveTo(x(best.s), T); g.lineTo(x(best.s), H - B); g.stroke();
      for (const [c, col] of [[best, COL.all], [r, COL.recent]]) {
        const v = c && curveVal(c); if (v == null) continue;
        g.fillStyle = col; g.strokeStyle = '#161b22'; g.lineWidth = 2; g.beginPath(); g.arc(x(c.s), y(v), 5, 0, 7); g.fill(); g.stroke();
      }
      const fmt = (c) => { const v = c && curveVal(c); return v == null ? '--' : unit === 'w' ? `${v} W` : `${v.toFixed(2)} W/kg`; };
      const lines = [durLabel(best.s), `all time ${fmt(best)}`, `6 weeks ${fmt(r)}`];
      tip(g, x(best.s), T + 4, lines, W);
    };
    paint(null); hover(cv, paint);
  }

  function tip(g, px, py, lines, W) {
    g.font = '12px system-ui';
    const w = Math.max(...lines.map(l => g.measureText(l).width)) + 14, h = lines.length * 16 + 8;
    const tx = px + 12 + w > W ? px - 12 - w : px + 12;
    g.fillStyle = 'rgba(14,17,22,.92)'; g.fillRect(tx, py, w, h);
    g.fillStyle = '#eef2f6'; lines.forEach((l, i) => { g.font = i ? '12px system-ui' : 'bold 12px system-ui'; g.fillText(l, tx + 7, py + 17 + i * 16); });
  }

  // ---- fitness / fatigue / form
  function drawPmc() {
    const cv = $('#tr-pmc'), rows = data.pmc.slice(-pmcDays);
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 40, R = 12, T = 12, B = 24;
      if (!rows.length) { g.fillStyle = INK; g.fillText('No rides yet', L, H / 2); return; }
      const hi = Math.max(30, ...rows.map(r => Math.max(r.ctl, r.atl, r.tsb))) * 1.1;
      const lo = Math.min(0, ...rows.map(r => r.tsb)) * 1.1;
      const n = rows.length, x = (i) => L + (W - L - R) * (n === 1 ? 0.5 : i / (n - 1));
      const y = (v) => T + (H - T - B) * (hi - v) / (hi - lo);
      g.lineWidth = 1; g.strokeStyle = GRID; g.fillStyle = INK;
      const step = hi - lo > 150 ? 50 : hi - lo > 60 ? 20 : 10;
      for (let v = Math.ceil(lo / step) * step; v < hi; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); g.fillText(`${v}`, 6, y(v) + 4); }
      g.strokeStyle = 'rgba(255,255,255,.3)'; g.beginPath(); g.moveTo(L, y(0)); g.lineTo(W - R, y(0)); g.stroke();
      // daily TSS: faint bars on the same TSS scale (clipped at the top)
      const bw = Math.max(1, (W - L - R) / n - 1);
      g.fillStyle = 'rgba(255,255,255,.18)';
      rows.forEach((r, i) => { if (r.tss > 0) { const top = Math.max(T, y(r.tss)); g.fillRect(x(i) - bw / 2, top, bw, y(0) - top); } });
      let lastMonth = -1;
      g.fillStyle = INK;
      rows.forEach((r, i) => {
        const dt = day(r.date);
        if (dt.getMonth() !== lastMonth && dt.getDate() <= (n > 200 ? 31 : 7)) {
          if (lastMonth !== -1 || i === 0) g.fillText(dt.toLocaleDateString(undefined, n > 60 ? { month: 'short' } : { day: 'numeric', month: 'short' }), x(i) + 2, H - 6);
          lastMonth = dt.getMonth();
        }
      });
      for (const [k, col] of [['tsb', COL.tsb], ['atl', COL.atl], ['ctl', COL.ctl]]) {
        g.strokeStyle = col; g.lineWidth = 2; g.beginPath();
        rows.forEach((r, i) => i ? g.lineTo(x(i), y(r[k])) : g.moveTo(x(i), y(r[k]))); g.stroke();
      }
      if (mx == null) return;
      const i = Math.max(0, Math.min(n - 1, Math.round((mx - L) / (W - L - R) * (n - 1))));
      const r = rows[i];
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1; g.beginPath(); g.moveTo(x(i), T); g.lineTo(x(i), H - B); g.stroke();
      for (const [k, col] of [['ctl', COL.ctl], ['atl', COL.atl], ['tsb', COL.tsb]]) {
        g.fillStyle = col; g.strokeStyle = '#161b22'; g.lineWidth = 2; g.beginPath(); g.arc(x(i), y(r[k]), 5, 0, 7); g.fill(); g.stroke();
      }
      tip(g, x(i), T + 4, [fmtDay(r.date), `fitness ${Math.round(r.ctl)}`, `fatigue ${Math.round(r.atl)}`,
        `form ${r.tsb > 0 ? '+' : ''}${Math.round(r.tsb)}`, `TSS ${Math.round(r.tss)}`], W);
    };
    paint(null); hover(cv, paint);
  }

  // ---- weekly totals
  function drawWeeks() {
    const cv = $('#tr-weeks'), wk = data.weekly;
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 40, R = 12, T = 12, B = 22;
      const top = Math.max(50, ...wk.map(w => w.tss)) * 1.15;
      const slot = (W - L - R) / wk.length, bw = Math.max(4, slot - 6);
      const y = (v) => H - B - (H - T - B) * v / top;
      g.fillStyle = INK; g.strokeStyle = GRID; g.lineWidth = 1;
      const step = top > 1000 ? 250 : top > 400 ? 100 : 50;
      for (let v = 0; v < top; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); if (y(v) > T + 14) g.fillText(`${v}`, 6, y(v) + 4); }
      g.fillText('TSS', 6, T + 4);
      wk.forEach((w, i) => {
        const x0 = L + i * slot + (slot - bw) / 2, h = y(0) - y(w.tss);
        g.fillStyle = i === wk.length - 1 ? COL.recent : COL.all;
        if (h > 0) { g.beginPath(); g.roundRect ? g.roundRect(x0, y(w.tss), bw, h, [4, 4, 0, 0]) : g.rect(x0, y(w.tss), bw, h); g.fill(); }
        if (i % (wk.length > 8 ? 2 : 1) === 0 || i === wk.length - 1) {
          g.fillStyle = INK; const t = day(w.week).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
          g.fillText(t, x0 + bw / 2 - g.measureText(t).width / 2, H - 5);
        }
      });
      if (mx == null) return;
      const i = Math.max(0, Math.min(wk.length - 1, Math.floor((mx - L) / slot))), w = wk[i];
      tip(g, L + i * slot + slot / 2, T, [`Week of ${fmtDay(w.week)}`, `${w.rides} ride${w.rides === 1 ? '' : 's'}, ${hours(w.seconds)} h`,
        `${(w.distance_m / 1000).toFixed(0)} km, ${w.climbed_m} m up`, `TSS ${w.tss}`], W);
    };
    paint(null); hover(cv, paint);
  }

  // time in power / HR zone per week (rides saved with zones; zones.js colours)
  function weekZones() {
    const wk = data.weekly.slice(-6).reverse().filter(w => (w.power_zones || []).some(x => x) || (w.hr_zones || []).some(x => x));
    if (!wk.length) return '';
    const hasHr = wk.some(w => (w.hr_zones || []).some(x => x));
    return `<section class="tr-sec"><h3>Time in zone by week</h3><table class="iv tr-table tr-zones"><tr><th>Week of</th><th>Power</th>${hasHr ? '<th>Heart rate</th>' : ''}</tr>
      ${wk.map(w => `<tr><td>${fmtDay(w.week)}</td><td>${zoneStrip(w.power_zones)}</td>${hasHr ? `<td>${zoneStrip(w.hr_zones, 'hr')}</td>` : ''}</tr>`).join('')}</table>
      <p class="hint">Hover a bar for the time in each zone. Zones are those you had when each ride was saved.</p></section>`;
  }

  function weeksTable() {
    const wk = data.weekly.slice(-6).reverse();
    return `<table class="iv tr-table"><tr><th>Week of</th><th>Rides</th><th>Time</th><th>Distance</th><th>TSS</th><th>Climbing</th></tr>
      ${wk.map(w => `<tr><td>${fmtDay(w.week)}</td><td>${w.rides}</td><td>${hours(w.seconds)}</td><td>${(w.distance_m / 1000).toFixed(1)} km</td><td>${w.tss}</td><td>${w.climbed_m} m</td></tr>`).join('')}</table>`;
  }

  // ------------------------------------------------------------------ plan --
  function planHtml() {
    const v = planView;
    if (!v) return '';
    if (!v.plan) {
      return `<h3>Training plan</h3><p class="hint">A plan schedules workouts from the library on a calendar and adapts:
        missed weeks are repeated, "how hard was it" after each ride sets the intensity, and accepting a new FTP rescales every target.</p>
        <div class="cards tr-plans">${v.templates.map((t, i) => `<div class="card ${i === 0 ? 'selected' : ''}" data-tpl="${t.id}"><h3>${esc(t.name)}</h3>
          <div class="meta">${t.weeks} weeks</div><div class="desc">${esc(t.description)}</div></div>`).join('')}</div>
        <div class="row"><label>Rides a week <select id="tr-days">${[2, 3, 4, 5, 6].map(n => `<option ${n === 4 ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
          <button class="primary" id="tr-start">Start plan today</button></div>`;
    }
    const p = v.plan, today = data ? data.today : new Date().toISOString().slice(0, 10);
    const status = p.status === 'paused' ? `paused since ${fmtDay(p.paused_on)}` : p.status === 'done' ? 'finished' : 'active';
    const weeks = p.weeks.map(w => {
      const cells = [];
      for (let k = 0; k < 7; k++) {
        const dt = day(w.start); dt.setDate(dt.getDate() + k);
        const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
        const e = p.entries.find(x => x.date === iso && x.week === w.n);
        cells.push(`<td class="${iso === today ? 'today' : ''} ${e ? 'st-' + e.status : 'rest'}"><small>${DOW[dt.getDay()]} ${dt.getDate()}</small>
          ${e ? `<b>${esc(e.name)}</b><span>${Math.round(e.duration_s / 60)} min · ${e.planned_tss}${e.swapped ? ' · swapped' : ''}${e.feel ? ` · ${e.feel}` : ''}</span>` : ''}</td>`);
      }
      return `<tr><th>W${w.n}<small>${esc(w.kind)}${w.repeat ? ' (again)' : ''}</small></th>${cells.join('')}</tr>`;
    }).join('');
    return `<div class="tr-head"><h3>${esc(p.name)}</h3><span class="hint">${status} · ${p.days_per_week} rides a week · intensity ${Math.round(p.scale * 100)}%</span>
        <span class="sep" style="flex:1"></span>
        ${p.status === 'active' ? '<button data-plan="pause">Pause</button>' : p.status === 'paused' ? '<button class="primary" data-plan="resume">Resume</button>' : ''}
        <button class="danger" data-plan="quit">${p.status === 'done' ? 'Close' : 'Quit plan'}</button></div>
      <div class="tr-cal-wrap"><table class="tr-cal">${weeks}</table></div>
      <div class="tr-legend"><span><i class="st-done"></i>done</span><span><i class="st-missed"></i>missed</span><span><i class="st-skipped"></i>skipped</span><span><i class="st-planned"></i>planned</span></div>
      <ul class="tr-log">${p.log.slice(-4).reverse().map(l => `<li><small>${fmtDay(l.date)}</small> ${esc(l.text)}</li>`).join('')}</ul>`;
  }

  function bindPlan() {
    $$('#tr-plan [data-tpl]').forEach(c => c.onclick = () => { $$('#tr-plan [data-tpl]').forEach(x => x.classList.toggle('selected', x === c)); });
    const start = $('#tr-start');
    if (start) start.onclick = async () => {
      const tpl = $('#tr-plan [data-tpl].selected').dataset.tpl;
      try { planView = await post('/api/training/plan', { template: tpl, days_per_week: Number($('#tr-days').value) }); }
      catch (e) { toast(e.message); return; }
      toast('Plan started: today\'s workout is on the Workouts tab');
      $('#tr-plan').innerHTML = planHtml(); bindPlan(); renderToday();
    };
    $$('#tr-plan [data-plan]').forEach(b => b.onclick = async () => {
      const act = b.dataset.plan;
      if (act === 'quit' && planView.plan.status !== 'done' && !confirm('Quit this plan? Your rides stay; the plan\'s calendar goes.')) return;
      try { planView = await post('/api/training/plan/action', { action: act }); } catch (e) { toast(e.message); return; }
      $('#tr-plan').innerHTML = planHtml(); bindPlan(); renderToday();
    });
  }

  // ------------------------------------------------ Workouts tab: today --
  async function refreshToday() {
    if (!on) return;
    const r = await fetch('/api/training/plan');
    if (!r.ok) return;
    planView = await r.json();
    renderToday();
  }

  function renderToday() {
    const box = $('#today-workout');
    const p = planView && planView.plan;
    if (!on || !p || p.status === 'quit') {
      box.classList.toggle('hidden', !on);
      box.innerHTML = on ? '<span class="hint">No training plan. Pick one on the <a href="#" data-goto="progress">Progress</a> tab.</span>' : '';
      bindGoto(box);
      return;
    }
    box.classList.remove('hidden');
    const tw = p.today_workout, t = p.today, nx = p.next;
    let body;
    if (p.status === 'paused') body = `<span class="hint">${esc(p.name)} is paused.</span> <a href="#" data-goto="progress">Resume it</a>`;
    else if (p.status === 'done') body = `<span class="hint">${esc(p.name)} is finished. Well ridden!</span>`;
    else if (tw) {
      const route = app.routes.find(r => r.id === app.routeId);
      body = `<div class="tw-main"><div><small>Today's workout · week ${tw.plan_week} of ${esc(p.name)}</small>
          <h3>${esc(tw.name)}</h3><div class="meta">${Math.round(tw.duration_s / 60)} min · TSS ${tw.tss}${tw.plan_scale !== 1 ? ` · at ${Math.round(tw.plan_scale * 100)}%` : ''}</div></div>
          <button class="primary big" id="tw-go" ${route ? '' : 'disabled'}>Ride it${route ? ` on ${esc(route.name)}` : ''}</button></div>
        <canvas></canvas><div class="hint">${esc(tw.description || '')}${route ? '' : ' Import a route first.'}</div>`;
    } else if (t && t.status === 'done') body = `<span>Today's workout <b>${esc(t.name)}</b> is done ✓</span>${nx ? ` <span class="hint">Next: ${fmtDay(nx.date)}, ${esc(nx.name)}</span>` : ''}`;
    else body = `<span>Rest day.</span>${nx ? ` <span class="hint">Next: ${fmtDay(nx.date)}, <b>${esc(nx.name)}</b> (${Math.round(nx.duration_s / 60)} min)</span>` : ''}`;
    box.innerHTML = body;
    if (tw) {
      drawWorkout(box.querySelector('canvas'), tw.segments);
      $('#tw-go').onclick = () => {
        app.extraWorkout = tw; app.workoutId = tw.id;
        startRide();
      };
    }
    bindGoto(box);
  }

  function bindGoto(box) {
    box.querySelectorAll('[data-goto]').forEach(a => a.onclick = (e) => { e.preventDefault(); $(`nav [data-tab=${a.dataset.goto}]`).click(); });
  }

  // ------------------------------------------- after a ride: how hard was it --
  function summaryBlock(s, aid) {
    if (!on || !aid || !String(s.workout_id || '').startsWith('plan-')) return '';
    return `<div class="group-box tr-feel" data-aid="${esc(aid)}"><b>How hard was it?</b> <span class="hint">Your plan adapts the next workouts.</span>
      <div class="row">${FEEL.map(([k, l]) => `<button data-feel="${k}">${l}</button>`).join('')}</div></div>`;
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest('.tr-feel [data-feel]');
    if (!b) return;
    const box = b.closest('.tr-feel');
    box.querySelectorAll('button').forEach(x => { x.disabled = true; x.classList.toggle('primary', x === b); });
    try {
      const r = await post('/api/training/feedback', { activity_id: box.dataset.aid, feel: b.dataset.feel });
      box.querySelector('.hint').textContent = `Thanks: next workouts at ${Math.round(r.scale * 100)}% intensity.`;
      refreshToday();
    } catch (err) { toast(err.message); box.querySelectorAll('button').forEach(x => x.disabled = false); }
  });

  return { configure, open, refreshToday, summaryBlock, get on() { return on; } };
}
