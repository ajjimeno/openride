// Goals & achievements (the motivation_enabled setting, on by default; openride/motivation.py):
// the "Goals & achievements" box on the Rider tab (goal rings, the streak, the achievement
// list), what a ride earned in its summary, a small toast when a ride crosses a milestone, the
// locks on the unlockable looks in "Your look" and name badges in group rides.
// Off: nothing here shows, the server's /api/motivation endpoints answer 404 and nothing is asked.
import { EXTRAS_HIDDEN } from './look.js';
import { badgeHtml } from './look-extras.js';
import { lookValue } from './look.js';
import { t, tOr, fmt, errorText, onLanguageChange, toUnit, unitInput, readUnitInput } from './i18n.js';

// What the server sends in English is shown in the user's language by its stable id.
const slug = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '_');
// the distances and heights in achievement texts are metric milestones, shown in the chosen units
const D = (m) => ({ dist: fmt.distance(m, 0) }), E = (m) => ({ height: fmt.elevation(m) });
const ACH_PARAMS = {
  'dist-100': () => D(100000), 'dist-1000': () => D(1000000), 'dist-5000': () => D(5000000), 'dist-10000': () => D(10000000),
  'dist-40075': () => D(40075000), 'ride-50k': () => D(50000), century: () => D(100000), 'ride-200k': () => D(200000),
  'climb-1k': () => E(1000), 'climb-10k': () => E(10000), 'climb-100k': () => E(100000),
  'ride-climb-1000': () => E(1000), 'ride-climb-2500': () => E(2500), everesting: () => E(8848),
};
const achName = (id, name) => tOr(`achievements.list.${id}.name`, name, ACH_PARAMS[id]?.());
const achDesc = (id, desc) => tOr(`achievements.list.${id}.desc`, desc, ACH_PARAMS[id]?.());
// goals and achievement progress come in km and m (and h, W...): km and m in the chosen units
const QTY = { km: 'distanceKm', m: 'height' };
const qVal = (v, unit) => (QTY[unit] ? toUnit(QTY[unit], v) : v);
const qUnit = (unit) => (QTY[unit] ? fmt.unit(QTY[unit]) : unit);
const unlockKind = (key) => t(`goals.unlock_kind.${slug(key)}`);
const metricLabel = (k, label) => tOr(`goals.metric.${k}`, label);
const fmtDate = (iso) => fmt.date(iso + 'T12:00:00', { day: 'numeric', month: 'short', year: 'numeric' });
const num = (v) => (Math.abs(v) >= 100 ? fmt.int(v) : fmt.dec(v, 1));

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
    if (!r.ok) throw new Error(errorText(j, r.statusText));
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
    for (const u of data.unlocks) if (!u.unlocked) (locks[u.key] ||= {})[u.value] = achName(u.achievement, u.name);
    editor.setLocks(locks);
  }
  const badge = (look) => (on ? badgeHtml(look) : '');

  // ------------------------------------------------------------------ the box --
  const goalRing = (i, size = 64) => ring(i.pct, esc(metricLabel(i.metric, i.label)), `${num(qVal(i.value, i.unit))} / ${num(qVal(i.target, i.unit))} ${esc(qUnit(i.unit))}`, size);
  const unlockText = (u) => `${esc(lookValue(u.key, u.value))} (${unlockKind(u.key)})`;
  function goalsHtml() {
    const g = data.goals, pr = data.progress, M = data.metrics;
    const period = (k, title) => {
      const p = pr[k];
      if (!p) return '';
      return `<div class="mot-period"><h4>${title} <small class="hint">${fmtDate(p.start)} – ${fmtDate(p.end)}</small></h4>
        <div class="mot-rings">${p.items.map(i => goalRing(i)).join('')}</div></div>`;
    };
    const st = data.streak || {};
    const streak = g.week && Object.keys(g.week).length
      ? `<p class="mot-streak">${t('goals.streak', { count: st.current || 0 })}${st.best ? ` · ${t('goals.streak_best', { n: st.best })}` : ''}
         · ${st.token_left === false ? t('goals.rest_used') : t('goals.rest_available')}
         <span class="hint" title="${t('goals.rest_title')}">${t('goals.rest_hint')}</span></p>` : '';
    const has = Object.keys(g.week).length || Object.keys(g.month).length;
    const form = editing ? `<form class="mot-goals-form form">
        ${['week', 'month'].map(per => `<fieldset><legend>${per === 'week' ? t('goals.each_week') : t('goals.each_month')}</legend>
          ${Object.entries(M).map(([k, m]) => `<label>${esc(metricLabel(k, m.label))}${m.unit ? ` (${esc(qUnit(m.unit))})` : ''}<input type="number" min="0" step="any" name="${per}.${k}" value="${g[per][k] == null ? '' : QTY[m.unit] ? unitInput(QTY[m.unit], g[per][k], 2) : g[per][k]}" placeholder="—"></label>`).join('')}
        </fieldset>`).join('')}
        <div class="row full"><button class="primary" type="submit">${t('goals.save')}</button><button type="button" data-mot="cancel">${t('goals.cancel')}</button>
        <span class="hint">${t('goals.empty_hint')}</span></div></form>` : '';
    return `<div class="mot-goals">${has ? period('week', t('goals.this_week')) + period('month', t('goals.this_month')) : `<p class="hint">${t('goals.none')}</p>`}
      ${streak}${editing ? form : `<button type="button" data-mot="edit">${has ? t('goals.edit') : t('goals.set')}</button>`}</div>`;
  }

  function achHtml(a) {
    const p = a.progress;
    const desc = esc(achDesc(a.id, a.desc));
    return `<div class="mot-ach ${a.earned ? 'earned' : 'locked'} t-${a.tier}" title="${desc}">
      <i class="medal"></i><div><b>${esc(achName(a.id, a.name))}</b><small>${desc}</small>
      ${a.earned ? `<em>${t(`achievements.tier.${a.tier}`)} · ${fmtDate(a.earned.date)}</em>`
        : p ? `<span class="bar"><span style="width:${p.pct}%"></span></span><em>${num(qVal(p.value, p.unit))} / ${num(qVal(p.target, p.unit))} ${esc(qUnit(p.unit))}</em>` : ''}</div></div>`;
  }

  function render() {
    const d = data, el = box();
    const groups = [...new Set(d.achievements.map(a => a.group))];
    const recent = d.achievements.filter(a => a.earned).sort((a, b) => (b.earned.date > a.earned.date ? 1 : -1)).slice(0, 4);
    const wasOpen = el.querySelector('details.mot-all')?.open;
    el.innerHTML = `<div class="mot-head"><h3>${t('goals.title')}</h3><span class="hint">${t('achievements.count', { n: d.earned_count, total: d.total })}</span></div>
      ${d.intro ? `<p class="mot-intro">${t('achievements.intro', { count: d.intro })} <button type="button" data-mot="seen">${t('achievements.ok')}</button></p>` : ''}
      ${goalsHtml()}
      ${recent.length ? `<div class="mot-recent">${recent.map(achHtml).join('')}</div>` : ''}
      <details class="mot-all"${wasOpen ? ' open' : ''}><summary>${t('achievements.all')}</summary>
        ${groups.map(g => `<h4>${esc(tOr(`achievements.group.${slug(g)}`, g))}</h4><div class="mot-grid">${d.achievements.filter(a => a.group === g).map(achHtml).join('')}</div>`).join('')}
        <h4>${t('achievements.looks')}</h4><div class="mot-unlocks">${d.unlocks.map(u => `<span class="${u.unlocked ? 'on' : ''}">${unlockText(u)}: ${u.unlocked ? t('achievements.unlocked') : `<i>${esc(achName(u.achievement, u.name))}</i>`}</span>`).join('')}</div>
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
      // typed in miles / feet: saved in km / m (an untouched field keeps its value)
      const unit = data.metrics[k] && data.metrics[k].unit;
      const v = QTY[unit] ? readUnitInput(QTY[unit], inp.value, data.goals[per][k], 2) : Number(inp.value);
      if (inp.value !== '' && v > 0) goals[per][k] = v;
    }
    try { data = await send('PUT', '/api/motivation/goals', goals); editing = false; render(); toast(t('goals.saved')); }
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
    const rings = r.progress.week ? r.progress.week.items.map(i => goalRing(i, 52)).join('') : '';
    const parts = [];
    if (r.earned.length) {
      parts.push(`<h3>${t('achievements.earned_ride')}</h3><div class="mot-grid">${r.earned.map(achHtml).join('')}</div>`);
      if (r.unlocked.length) parts.push(`<p class="hint">${t('achievements.unlocked_look', { list: fmt.list(r.unlocked.map(unlockText)) })}</p>`);
    }
    if (rings) parts.push(`<div class="mot-sum-goals"><span>${t('goals.week_goal')}${r.streak && r.streak.current ? ` · ${t('goals.streak_short', { n: r.streak.current })}` : ''}</span><div class="mot-rings">${rings}</div></div>`);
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
    let el = $('#mot-toast');
    if (!el) { el = document.createElement('div'); el.id = 'mot-toast'; document.body.append(el); }
    el.className = `t-${x.tier}`;
    el.innerHTML = `<i class="medal"></i> ${t('achievements.toast', { name: esc(achName(x.id, x.name)) })}`;
    requestAnimationFrame(() => el.classList.add('show'));
    clearTimeout(show._t); show._t = setTimeout(() => el.classList.remove('show'), 4500);
  }

  onLanguageChange(() => { if (on && data) { render(); applyLocks(); } });

  return { configure, open, attachEditor, badge, summaryBlock, onState, get on() { return on; } };
}
