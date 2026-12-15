// Translations for the browser UI.
//
//   import { t, fmt } from './i18n.js';
//   t('routes.import.done', { name, km: fmt.num(12.3, 1) })
//
// Strings live in /static/locales/<lang>.json (en.json is the source of truth). Keys are
// dotted paths into nested objects. Placeholders are named, {like_this}. A value that is an
// object with an "other" member is a plural: t(key, { count }) picks the form with
// Intl.PluralRules ("one", "other", ...). A key missing from the chosen language falls back to
// English (warned once on the console when developing); missing from English too, the key itself
// is shown, which scripts/i18n_check.py prevents.
//
// Static HTML is translated with attributes: data-i18n (text), data-i18n-html (markup),
// data-i18n-title, data-i18n-placeholder, data-i18n-aria-label, and data-unit="speed" for a unit
// label. translateDom() applies them and runs again after every language or units change;
// modules that render text in JS re-render through onLanguageChange(), which also runs when the
// units change (setUnits).
//
// Loading the dictionaries is awaited at module level, so any module importing this one can call
// t() while it is evaluated.

import { currentCode } from './storage-rename.js';   // also copies old settings keys first

export const LANGUAGES = { en: 'English', es: 'Español' };
const PREF_KEY = 'simbici.lang';
const PLURAL_FORMS = new Set(['zero', 'one', 'two', 'few', 'many', 'other']);

const dicts = {};          // lang -> nested dictionary
let current = 'en';
let pref = 'auto';
const warned = new Set();
const listeners = new Set();
const dev = typeof location !== 'undefined' && (/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname)
  || (typeof localStorage !== 'undefined' && localStorage.getItem('simbici.i18nDebug') === '1'));

// ------------------------------------------------------------------ lookup --
function lookup(dict, key) {
  let v = dict;
  for (const part of key.split('.')) {
    if (v == null || typeof v !== 'object') return undefined;
    v = v[part];
  }
  return v;
}

const isPlural = (v) => v && typeof v === 'object' && 'other' in v && Object.keys(v).every(k => PLURAL_FORMS.has(k));
const pluralRules = {};
function pluralForm(lang, n) {
  pluralRules[lang] ??= new Intl.PluralRules(lang);
  return pluralRules[lang].select(n);
}

function resolve(lang, key, params) {
  let v = lookup(dicts[lang] || {}, key);
  if (isPlural(v)) {
    const n = Number(params?.count ?? 0);
    v = v[pluralForm(lang, n)] ?? v.other;
  }
  return typeof v === 'string' ? v : undefined;
}

function fill(s, params) {
  if (!params) return s;
  return s.replace(/\{(\w+)\}/g, (m, name) => (name in params && params[name] != null ? String(params[name]) : m));
}

/** The text for `key` in the current language, with {placeholders} filled from `params`. */
export function t(key, params) {
  let s = resolve(current, key, params);
  if (s === undefined && current !== 'en') {
    s = resolve('en', key, params);
    if (dev && !warned.has(key)) { warned.add(key); console.warn(`i18n: "${key}" is missing in ${current}.json`); }
  }
  if (s === undefined) {
    if (dev && !warned.has('!' + key)) { warned.add('!' + key); console.warn(`i18n: unknown key "${key}"`); }
    return key;
  }
  return fill(s, params);
}

/** Whether `key` has a text (in the current language or English). */
export function has(key) {
  return resolve(current, key, { count: 1 }) !== undefined || resolve('en', key, { count: 1 }) !== undefined;
}

/** t(key) when the key exists, otherwise `fallback` (for texts that come with the data, like a
 *  server's English name for an achievement). */
export function tOr(key, fallback, params) {
  return has(key) ? t(key, params) : fallback;
}

/** The text of an API error: servers send {"error": English, "code", "params"} (simbici/i18n.py
 *  api_error); a code we have a translation for is shown in the user's language. */
export function errorText(body, fallback) {
  const code = body && currentCode(body.code);
  if (code && has(`errors.${code}`)) return t(`errors.${code}`, body.params || {});
  return (body && body.error) || fallback || t('errors.unknown');
}

// --------------------------------------------------------------- language --
/** The language in use ("en", "es"). */
export const lang = () => current;
/** The user's choice: "auto" (from the browser) or a language code. */
export const languagePref = () => pref;

export function browserLanguage(list = typeof navigator !== 'undefined' ? navigator.languages || [navigator.language] : []) {
  for (const l of list) {
    const base = String(l || '').toLowerCase().split('-')[0];
    if (base in LANGUAGES) return base;
  }
  return 'en';
}

const resolvePref = (p) => (p && p !== 'auto' && p in LANGUAGES ? p : browserLanguage());

async function load(code) {
  if (dicts[code]) return;
  try {
    const r = await fetch(new URL(`locales/${code}.json`, import.meta.url));   // next to this file: /static/ or /companion/
    dicts[code] = r.ok ? await r.json() : {};
  } catch { dicts[code] = {}; }
}

/** Switch language ("auto", "en", "es"...): loads it, re-translates the page and tells every
 *  onLanguageChange listener so JS-rendered views can render again. */
export async function setLanguage(p) {
  pref = p && (p === 'auto' || p in LANGUAGES) ? p : 'auto';
  try { localStorage.setItem(PREF_KEY, pref); } catch { /* private mode */ }
  const code = resolvePref(pref);
  await load(code);
  if (code === current) return;
  current = code;
  if (typeof document !== 'undefined') {
    document.documentElement.lang = code;
    translateDom(document);
  }
  for (const fn of listeners) { try { fn(code); } catch (e) { console.error(e); } }
}

/** Call `fn(lang)` after every language change, and after every change of units (setUnits);
 *  returns a function that unsubscribes. */
export function onLanguageChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }

/** For tests (node): install dictionaries and pick a language without fetching. */
export function _install(all, code = 'en') {
  Object.assign(dicts, all);
  current = code;
  warned.clear();
}

// -------------------------------------------------------------------- DOM --
const ATTRS = [['data-i18n-title', 'title'], ['data-i18n-placeholder', 'placeholder'], ['data-i18n-aria-label', 'aria-label']];
const SELECTOR = '[data-i18n],[data-i18n-html],[data-unit],' + ATTRS.map(([a]) => `[${a}]`).join(',');

/** Translate every element under `root` that has data-i18n* attributes. */
export function translateDom(root = document) {
  const els = [...(root.matches?.(SELECTOR) ? [root] : []), ...root.querySelectorAll(SELECTOR)];
  for (const el of els) {
    if (el.dataset.i18n) el.textContent = t(el.dataset.i18n);
    if (el.dataset.i18nHtml) el.innerHTML = t(el.dataset.i18nHtml);
    if (el.dataset.unit && KINDS[el.dataset.unit]) el.textContent = unitLabel(el.dataset.unit);   // <small data-unit="speed">
    for (const [a, prop] of ATTRS) {
      const k = el.getAttribute(a);
      if (k) el.setAttribute(prop, t(k));
    }
  }
  return root;
}

// ------------------------------------------------------------- formatting --
const nfCache = new Map();
function nf(min, max, extra = '') {
  const k = `${current}|${min}|${max}|${extra}`;
  let f = nfCache.get(k);
  if (!f) {
    f = new Intl.NumberFormat(current, { minimumFractionDigits: min, maximumFractionDigits: max, ...(extra ? JSON.parse(extra) : {}) });
    nfCache.set(k, f);
  }
  return f;
}

/** Number and date formatting in the current language (decimal comma in Spanish, and so on),
 *  and quantities in the chosen units (setUnits): fmt.distance, fmt.speed, fmt.elevation... take
 *  the metric value simbici keeps everywhere (metres, km/h, kg, °C) and show it in km or miles. */
export const fmt = {
  /** `v` with exactly `digits` decimals (like toFixed, localised). */
  num: (v, digits = 0) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(digits, digits).format(v)),
  /** `v` with at most `digits` decimals. */
  dec: (v, digits = 1) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(0, digits).format(v)),
  /** Integer with thousands separators. */
  int: (v) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(0, 0).format(Math.round(v))),
  /** Percentage of a fraction: pct(0.42) -> "42 %" in Spanish, "42%" in English. */
  pct: (frac, digits = 0) => nf(digits, digits, '{"style":"percent"}').format(frac),
  /** Distance in metres, in km or miles with `digits` decimals ("12.3 km", "7.6 mi"). */
  distance: (m, digits = 1) => q('distance', m, digits),
  /** Old name of fmt.distance. */
  km: (m, digits = 1) => q('distance', m, digits),
  /** A distance in metres that may be short: metres / feet when short ("450 m", "820 ft"),
   *  else km / miles with `digits` decimals. */
  distanceAuto: (m, digits = 1) => (Math.abs(m) < (units === 'imperial' ? 1000 * M_PER_FT : 1000) ? q('height', m, 0) : q('distance', m, digits)),
  /** Speed in km/h, in km/h or mph. */
  speed: (kmh, digits = 1) => q('speed', kmh, digits),
  /** Height or climbing in metres, in m or ft ("1,234 m", "4,049 ft"). */
  elevation: (m, digits = 0) => q('height', m, digits),
  /** Weight in kg, in kg or lb. */
  weight: (kg, digits = 1) => q('weight', kg, digits),
  /** Temperature in °C, in °C or °F. */
  temp: (c, digits = 0) => q('temp', c, digits),
  /** Climbing rate (VAM) in m/h, in m/h or ft/h. */
  climbRate: (mh, digits = 0) => q('climbRate', mh, digits),
  /** Just the number of a quantity in the chosen units, for a label that shows the unit apart
   *  (fmt.value('distance', 12345, 2) -> "12.35" or "7.67"). */
  value: (kind, v, digits = 0) => fmt.num(toUnit(kind, v), digits),
  /** The unit of a kind in the chosen units ("km", "mi", "mph", "ft", "lb", "°F"). */
  unit: (kind) => unitLabel(kind),
  date: (d, opts = { day: 'numeric', month: 'short', year: 'numeric' }) => new Date(d).toLocaleDateString(current, opts),
  dateTime: (d, opts) => new Date(d).toLocaleString(current, opts),
  time: (d, opts = { hour: '2-digit', minute: '2-digit' }) => new Date(d).toLocaleTimeString(current, opts),
  /** A list joined the way the language does it ("a, b and c" / "a, b y c"). */
  list: (items) => new Intl.ListFormat(current, { style: 'long', type: 'conjunction' }).format(items.map(String)),
};

// ------------------------------------------------------------------ units --
// simbici keeps, sends and saves everything metric (metres, km/h, kg, °C): the chosen units are
// only how numbers are shown and typed. Mirrors simbici/units.py.
export const M_PER_MI = 1609.344;
export const M_PER_FT = 0.3048;
export const KG_PER_LB = 0.45359237;
export const UNIT_SYSTEMS = ['metric', 'imperial'];
const UNITS_KEY = 'simbici.units';
let unitsPref = 'auto';
let units = 'metric';

// kind: [metric unit, imperial unit, metric -> imperial, imperial -> metric]. "distance" and
// "height" take metres; "distanceKm" takes km (goals); "speed" km/h; "weight" kg; "temp" °C;
// "climbRate" m/h.
const KINDS = {
  distance: ['km', 'mi', (m) => m / M_PER_MI, (mi) => mi * M_PER_MI, (m) => m / 1000, (km) => km * 1000],
  distanceKm: ['km', 'mi', (km) => km * 1000 / M_PER_MI, (mi) => mi * M_PER_MI / 1000],
  height: ['m', 'ft', (m) => m / M_PER_FT, (ft) => ft * M_PER_FT],
  speed: ['km/h', 'mph', (k) => k * 1000 / M_PER_MI, (mph) => mph * M_PER_MI / 1000],
  weight: ['kg', 'lb', (kg) => kg / KG_PER_LB, (lb) => lb * KG_PER_LB],
  temp: ['°C', '°F', (c) => c * 9 / 5 + 32, (f) => (f - 32) * 5 / 9],
  climbRate: ['m/h', 'ft/h', (m) => m / M_PER_FT, (ft) => ft * M_PER_FT],
};
KINDS.elevation = KINDS.height;
// a person's height: metres, or inches (5 ft 10 in = 70 in)
KINDS.bodyHeight = ['m', 'in', (m) => m / (M_PER_FT / 12), (inch) => inch * (M_PER_FT / 12)];

/** The units the locale suggests: imperial for US English (en-US), metric everywhere else. */
export function localeUnits(list = typeof navigator !== 'undefined' ? navigator.languages || [navigator.language] : []) {
  const first = String((list && list[0]) || '').toLowerCase().replace('_', '-');
  return first === 'en-us' || first.startsWith('en-us-') ? 'imperial' : 'metric';
}
/** The units shown for a choice ("auto", "metric", "imperial"): an explicit choice wins. */
export const resolveUnits = (p, list) => (UNIT_SYSTEMS.includes(p) ? p : localeUnits(list));
/** The units in use ("metric" | "imperial"). */
export const unitSystem = () => units;
/** The user's choice: "auto" (from the locale), "metric" or "imperial". */
export const unitsPreference = () => unitsPref;

/** A metric value in the chosen units (distance: metres -> km or mi). */
export function toUnit(kind, v, system = units) {
  const k = KINDS[kind];
  if (v == null || !Number.isFinite(Number(v))) return NaN;
  if (system === 'imperial') return k[2](Number(v));
  return k[4] ? k[4](Number(v)) : Number(v);
}
/** A value typed in the chosen units back to metric (distance: km or mi -> metres). */
export function fromUnit(kind, v, system = units) {
  const k = KINDS[kind];
  if (v == null || !Number.isFinite(Number(v))) return NaN;
  if (system === 'imperial') return k[3](Number(v));
  return k[5] ? k[5](Number(v)) : Number(v);
}
export function unitLabel(kind, system = units) { return KINDS[kind][system === 'imperial' ? 1 : 0]; }
function q(kind, v, digits) {
  const x = toUnit(kind, v);
  return `${Number.isFinite(x) ? nf(digits, digits).format(x) : '--'} ${unitLabel(kind)}`;
}

/** A form field's value for a metric quantity, in the chosen units with at most `digits`
 *  decimals (no grouping, a dot: what <input type="number"> takes). */
export function unitInput(kind, v, digits = 1, system = units) {
  const x = toUnit(kind, v, system);
  return Number.isFinite(x) ? String(Number(x.toFixed(digits))) : '';
}
/** What a form field typed in the chosen units means in metric. When the text is what
 *  unitInput(kind, original, digits) gave (the field was not touched), `original` comes back as
 *  it was: saving a form never drifts a value through the conversion. `system`: the units the
 *  field was drawn in, when they may have changed since. */
export function readUnitInput(kind, text, original, digits = 1, system = units) {
  const s = String(text ?? '').trim();
  if (s === '') return NaN;
  if (original != null && Number.isFinite(Number(original)) && Number(s) === Number(unitInput(kind, original, digits, system))) return Number(original);
  return fromUnit(kind, Number(s), system);
}

/** Switch units ("auto", "metric", "imperial"): re-labels the page and tells every
 *  onLanguageChange listener, so the views that format numbers draw again. */
export function setUnits(p) {
  unitsPref = p === 'metric' || p === 'imperial' ? p : 'auto';
  try { localStorage.setItem(UNITS_KEY, unitsPref); } catch { /* private mode */ }
  const sys = resolveUnits(unitsPref);
  if (sys === units) return;
  units = sys;
  if (typeof document !== 'undefined') translateDom(document);
  for (const fn of listeners) { try { fn(current); } catch (e) { console.error(e); } }
}

/** For tests (node): pick the units without storage or listeners. */
export function _installUnits(system) { units = system === 'imperial' ? 'imperial' : 'metric'; }

// ------------------------------------------------------------------- boot --
if (typeof window !== 'undefined' && typeof fetch !== 'undefined') {
  let stored = 'auto';
  try { stored = localStorage.getItem(PREF_KEY) || 'auto'; } catch { /* private mode */ }
  pref = stored;
  try { unitsPref = localStorage.getItem(UNITS_KEY) || 'auto'; } catch { /* private mode */ }
  units = resolveUnits(unitsPref);
  const code = resolvePref(stored);
  await Promise.all([load('en'), code === 'en' ? null : load(code)]);
  current = code in dicts && Object.keys(dicts[code]).length ? code : 'en';
  if (typeof document !== 'undefined') {
    document.documentElement.lang = current;
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => translateDom(document));
    else translateDom(document);
  }
}
