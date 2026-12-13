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
// data-i18n-title, data-i18n-placeholder, data-i18n-aria-label. translateDom() applies them and
// runs again after every language change; modules that render text in JS re-render through
// onLanguageChange().
//
// Loading the dictionaries is awaited at module level, so any module importing this one can call
// t() while it is evaluated.

export const LANGUAGES = { en: 'English', es: 'Español' };
const PREF_KEY = 'openride.lang';
const PLURAL_FORMS = new Set(['zero', 'one', 'two', 'few', 'many', 'other']);

const dicts = {};          // lang -> nested dictionary
let current = 'en';
let pref = 'auto';
const warned = new Set();
const listeners = new Set();
const dev = typeof location !== 'undefined' && (/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname)
  || (typeof localStorage !== 'undefined' && localStorage.getItem('openride.i18nDebug') === '1'));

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

/** The text of an API error: servers send {"error": English, "code", "params"} (openride/i18n.py
 *  api_error); a code we have a translation for is shown in the user's language. */
export function errorText(body, fallback) {
  if (body && body.code && has(`errors.${body.code}`)) return t(`errors.${body.code}`, body.params || {});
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

/** Call `fn(lang)` after every language change; returns a function that unsubscribes. */
export function onLanguageChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }

/** For tests (node): install dictionaries and pick a language without fetching. */
export function _install(all, code = 'en') {
  Object.assign(dicts, all);
  current = code;
  warned.clear();
}

// -------------------------------------------------------------------- DOM --
const ATTRS = [['data-i18n-title', 'title'], ['data-i18n-placeholder', 'placeholder'], ['data-i18n-aria-label', 'aria-label']];
const SELECTOR = '[data-i18n],[data-i18n-html],' + ATTRS.map(([a]) => `[${a}]`).join(',');

/** Translate every element under `root` that has data-i18n* attributes. */
export function translateDom(root = document) {
  const els = [...(root.matches?.(SELECTOR) ? [root] : []), ...root.querySelectorAll(SELECTOR)];
  for (const el of els) {
    if (el.dataset.i18n) el.textContent = t(el.dataset.i18n);
    if (el.dataset.i18nHtml) el.innerHTML = t(el.dataset.i18nHtml);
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

/** Number and date formatting in the current language (decimal comma in Spanish, and so on).
 *  Units stay metric: openride has no imperial setting. */
export const fmt = {
  /** `v` with exactly `digits` decimals (like toFixed, localised). */
  num: (v, digits = 0) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(digits, digits).format(v)),
  /** `v` with at most `digits` decimals. */
  dec: (v, digits = 1) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(0, digits).format(v)),
  /** Integer with thousands separators. */
  int: (v) => (v == null || !Number.isFinite(Number(v)) ? '--' : nf(0, 0).format(Math.round(v))),
  /** Percentage of a fraction: pct(0.42) -> "42 %" in Spanish, "42%" in English. */
  pct: (frac, digits = 0) => nf(digits, digits, '{"style":"percent"}').format(frac),
  /** Distance in metres as km with `digits` decimals ("12.3 km"). */
  km: (m, digits = 1) => `${fmt.num(m / 1000, digits)} km`,
  date: (d, opts = { day: 'numeric', month: 'short', year: 'numeric' }) => new Date(d).toLocaleDateString(current, opts),
  dateTime: (d, opts) => new Date(d).toLocaleString(current, opts),
  time: (d, opts = { hour: '2-digit', minute: '2-digit' }) => new Date(d).toLocaleTimeString(current, opts),
  /** A list joined the way the language does it ("a, b and c" / "a, b y c"). */
  list: (items) => new Intl.ListFormat(current, { style: 'long', type: 'conjunction' }).format(items.map(String)),
};

// ------------------------------------------------------------------- boot --
if (typeof window !== 'undefined' && typeof fetch !== 'undefined') {
  let stored = 'auto';
  try { stored = localStorage.getItem(PREF_KEY) || 'auto'; } catch { /* private mode */ }
  pref = stored;
  const code = resolvePref(stored);
  await Promise.all([load('en'), code === 'en' ? null : load(code)]);
  current = code in dicts && Object.keys(dicts[code]).length ? code : 'en';
  if (typeof document !== 'undefined') {
    document.documentElement.lang = current;
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => translateDom(document));
    else translateDom(document);
  }
}
