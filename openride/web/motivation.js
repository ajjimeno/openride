// Goals & achievements (the motivation_enabled setting, on by default; openride/motivation.py):
// the "Goals & achievements" box on the Rider tab (goal rings, the streak, the achievement
// list), what a ride earned in its summary, a small toast when a ride crosses a milestone, the
// locks on the unlockable looks in "Your look" and name badges in group rides.
// Off: nothing here shows, the server's /api/motivation endpoints answer 404 and nothing is asked.
import { EXTRAS_HIDDEN } from './look.js';
import { badgeHtml } from './look-extras.js';

const TIER = { bronze: 'Bronze', silver: 'Silver', gold: 'Gold' };
const LABEL = { 'jersey.pattern': 'jersey pattern', 'helmet.design': 'helmet design', 'bike.finish': 'frame finish',
  'bike.wheels': 'wheels', badge: 'name badge' };
const fmtDate = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
const num = (v) => (Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : String(Math.round(v * 10) / 10));

// a progress ring (SVG), pct 0..100
function ring(pct, label, sub, size = 64) {
  const r = size / 2 - 5, c = 2 * Math.PI * r, p = Math.max(0, Math.min(100, pct));
  return `<div class="mot-ring${p >= 100 ? ' done' : ''}"><svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" class="bg"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" class="fg" stroke-dasharray="${c * p / 100} ${c}" transform="rotate(-90 ${size / 2} ${size / 2})"/>
    <text x="50%" y="52%" dominant-baseline="middle" text-anchor="middle">${Math.round(p)}%</text></svg>
    <b>${label}</b><small>${sub}</small></div>`;
}

export function initMotivation({ app, toast, esc }) {
  const $ = (s) => document.querySelector(s);
  let on = false, data = null, editor = null, editing = false;
  let live = null, fired = new Set(), arming = false;
  const send = async (method, url, body) => {
    const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  };

  // the box on the Rider tab, above the settings
  function box() {
    let el = $('#mot-box');
    if (!el) {
      el = document.createElement('section');
      el.id = 'mot-box'; el.className = 'group-box mot-box hidden';
      $('#tab-settings').prepend(el);
      el.addEventListener('click', onClick);
      el.addEventListener('submit', onSubmit);
    }
    return el;
  }

  function configure(settings) {
    on = settings.motivation_enabled !== false;
    box().classList.toggle('hidden', !on);
    if (!on) { data = null; applyLocks(); return; }
    if (!$('#tab-settings').classList.contains('hidden')) open();
  }

  async function open() {
    if (!on) return;
    try { data = await send('GET', '/api/motivation'); } catch { box().classList.add('hidden'); return; }
    render(); applyLocks();
  }

  // ---------------------------------------------------------------- Your look --
  function attachEditor(ed) { editor = ed; applyLocks(); }
  function applyLocks() {
    if (!editor || !editor.setLocks) return;
    if (!on || !data) { editor.setLocks(EXTRAS_HIDDEN); return; }
    const locks = {};
    for (const u of data.unlocks) if (!u.unlocked) (locks[u.key] ||= {})[u.value] = u.name;
    editor.setLocks(locks);
  }
  const badge = (look) => (on ? badgeHtml(look) : '');

  // ------------------------------------------------------------------ the box --
  function goalsHtml() {
    const g = data.goals, pr = data.progress, M = data.metrics;
    const period = (k, title) => {
      const p = pr[k];
      if (!p) return '';
      return `<div class="mot-period"><h4>${title} <small class="hint">${fmtDate(p.start)} – ${fmtDate(p.end)}</small></h4>
        <div class="mot-rings">${p.items.map(i => ring(i.pct, i.label, `${num(i.value)} / ${num(i.target)} ${i.unit}`)).join('')}</div></div>`;
    };
    const st = data.streak || {};
    const streak = g.week && Object.keys(g.week).length
      ? `<p class="mot-streak">Weekly goal streak: <b>${st.current || 0} week${st.current === 1 ? '' : 's'}</b>${st.best ? ` · best ${st.best}` : ''}
         · rest week this month: ${st.token_left === false ? 'used' : 'available'}
         <span class="hint" title="One missed week a month doesn't break the streak">(one rest week a month keeps the streak going)</span></p>` : '';
    const has = Object.keys(g.week).length || Object.keys(g.month).length;
    const form = editing ? `<form class="mot-goals-form form">
        ${['week', 'month'].map(per => `<fieldset><legend>${per === 'week' ? 'Each week (Monday to Sunday)' : 'Each month'}</legend>
          ${Object.entries(M).map(([k, m]) => `<label>${m.label}${m.unit ? ` (${m.unit})` : ''}<input type="number" min="0" step="any" name="${per}.${k}" value="${g[per][k] ?? ''}" placeholder="—"></label>`).join('')}
        </fieldset>`).join('')}
        <div class="row full"><button class="primary" type="submit">Save goals</button><button type="button" data-mot="cancel">Cancel</button>
        <span class="hint">Leave a box empty for no target.</span></div></form>` : '';
    return `<div class="mot-goals">${has ? period('week', 'This week') + period('month', 'This month') : '<p class="hint">No goals set. Weekly or monthly targets (distance, time, climbing, rides or TSS) show as rings here and after each ride.</p>'}
      ${streak}${editing ? form : `<button type="button" data-mot="edit">${has ? 'Edit goals' : 'Set goals'}</button>`}</div>`;
  }

  function achHtml(a) {
    const p = a.progress;
    return `<div class="mot-ach ${a.earned ? 'earned' : 'locked'} t-${a.tier}" title="${esc(a.desc)}">
      <i class="medal"></i><div><b>${esc(a.name)}</b><small>${esc(a.desc)}</small>
      ${a.earned ? `<em>${TIER[a.tier]} · ${fmtDate(a.earned.date)}</em>`
        : p ? `<span class="bar"><span style="width:${p.pct}%"></span></span><em>${num(p.value)} / ${num(p.target)} ${esc(p.unit)}</em>` : ''}</div></div>`;
  }

  function render() {
    const d = data, el = box();
    const groups = [...new Set(d.achievements.map(a => a.group))];
    const recent = d.achievements.filter(a => a.earned).sort((a, b) => (b.earned.date > a.earned.date ? 1 : -1)).slice(0, 4);
    el.innerHTML = `<div class="mot-head"><h3>Goals & achievements</h3><span class="hint">${d.earned_count} of ${d.total} achievements</span></div>
      ${d.intro ? `<p class="mot-intro">You already earned <b>${d.intro}</b> achievement${d.intro === 1 ? '' : 's'} with your past rides. <button type="button" data-mot="seen">OK</button></p>` : ''}
      ${goalsHtml()}
      ${recent.length ? `<div class="mot-recent">${recent.map(achHtml).join('')}</div>` : ''}
      <details class="mot-all"><summary>All achievements</summary>
        ${groups.map(g => `<h4>${esc(g)}</h4><div class="mot-grid">${d.achievements.filter(a => a.group === g).map(achHtml).join('')}</div>`).join('')}
        <h4>Looks they unlock</h4><div class="mot-unlocks">${d.unlocks.map(u => `<span class="${u.unlocked ? 'on' : ''}">${esc(u.value)} ${LABEL[u.key]}: ${u.unlocked ? 'unlocked' : `<i>${esc(u.name)}</i>`}</span>`).join('')}</div>
      </details>`;
  }

  async function onClick(e) {
    const b = e.target.closest('[data-mot]'); if (!b) return;
    const act = b.dataset.mot;
    if (act === 'edit') { editing = true; render(); }
    else if (act === 'cancel') { editing = false; render(); }
    else if (act === 'seen') { data.intro = null; render(); send('POST', '/api/motivation/seen').catch(() => {}); }
  }

  async function onSubmit(e) {
    if (!e.target.classList.contains('mot-goals-form')) return;
    e.preventDefault();
    const goals = { week: {}, month: {} };
    for (const inp of e.target.querySelectorAll('input[name]')) {
      const [per, k] = inp.name.split('.');
      if (inp.value !== '' && Number(inp.value) > 0) goals[per][k] = Number(inp.value);
    }
    try { data = await send('PUT', '/api/motivation/goals', goals); editing = false; render(); toast('Goals saved'); }
    catch (err) { toast(err.message); }
  }

  // ------------------------------------------------------------ after a ride --
  function summaryBlock(s, aid) {
    live = null; fired = new Set();                    // the next ride arms again
    if (!on || !aid) return '';
    setTimeout(() => fillSummary(aid), 0);
    return '<div id="mot-sum" class="mot-sum"></div>';
  }

  async function fillSummary(aid) {
    let r;
    try { r = await send('GET', `/api/motivation/ride/${encodeURIComponent(aid)}`); } catch { return; }
    const el = $('#mot-sum'); if (!el) return;
    const rings = r.progress.week ? r.progress.week.items.map(i => ring(i.pct, i.label, `${num(i.value)} / ${num(i.target)} ${i.unit}`, 52)).join('') : '';
    const parts = [];
    if (r.earned.length) {
      parts.push(`<h3>Earned on this ride</h3><div class="mot-grid">${r.earned.map(achHtml).join('')}</div>`);
      if (r.unlocked.length) parts.push(`<p class="hint">Unlocked for your look: ${r.unlocked.map(u => `${esc(u.value)} ${LABEL[u.key]}`).join(', ')} (Rider → Your look).</p>`);
    }
    if (rings) parts.push(`<div class="mot-sum-goals"><span>This week's goal${r.streak && r.streak.current ? ` · streak ${r.streak.current} wk` : ''}</span><div class="mot-rings">${rings}</div></div>`);
    el.innerHTML = parts.join('');
    data = null;           // the Rider tab reloads it
  }

  // --------------------------------------------------------------- in a ride --
  // When a ride starts, ask once what it could cross (relative to the ride's own distance,
  // climbing and moving time); a small toast says so when it does, without covering the road.
  async function onState(m) {
    if (!on || app.spectating || m.state !== 'riding') return;
    if (!live && !arming) {
      arming = true;
      try { live = (await send('GET', '/api/motivation')).live; } catch { live = []; }
      arming = false;
      for (const x of live) if ((m[x.field] || 0) >= x.at) fired.add(x.id);   // already past (a resumed ride)
      return;
    }
    if (!live) return;
    for (const x of live) {
      if (!fired.has(x.id) && (m[x.field] || 0) >= x.at) { fired.add(x.id); show(x); }
    }
  }

  function show(x) {
    let t = $('#mot-toast');
    if (!t) { t = document.createElement('div'); t.id = 'mot-toast'; document.body.append(t); }
    t.className = `t-${x.tier}`;
    t.innerHTML = `<i class="medal"></i> Achievement: <b>${esc(x.name)}</b>`;
    requestAnimationFrame(() => t.classList.add('show'));
    clearTimeout(show._t); show._t = setTimeout(() => t.classList.remove('show'), 4500);
  }

  return { configure, open, attachEditor, badge, summaryBlock, onState, get on() { return on; } };
}
