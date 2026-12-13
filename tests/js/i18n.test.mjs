// Behaviour of openride/web/i18n.js under node (run by tests/test_i18n.py).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const web = new URL('../../openride/web/', import.meta.url);
const i18n = await import(new URL('i18n.js', web));
const { t, tOr, has, fmt, errorText, browserLanguage, _install, lang } = i18n;

const en = {
  a: { hello: 'Hello {name}', laps: { one: '{count} lap', other: '{count} laps' }, only_en: 'Only English',
       html: 'Press <b>{key}</b>' },
  errors: { no_file: 'No file uploaded', too_big: 'Over {mb} MB' },
};
const es = {
  a: { hello: 'Hola {name}', laps: { one: '{count} vuelta', other: '{count} vueltas' }, html: 'Pulsa <b>{key}</b>' },
  errors: { no_file: 'No se ha subido ningún archivo', too_big: 'Más de {mb} MB' },
};

// placeholders, plurals
_install({ en, es }, 'en');
assert.equal(t('a.hello', { name: 'Ana' }), 'Hello Ana');
assert.equal(t('a.laps', { count: 1 }), '1 lap');
assert.equal(t('a.laps', { count: 3 }), '3 laps');
assert.equal(t('a.hello'), 'Hello {name}', 'a missing parameter stays visible');
_install({}, 'es');
assert.equal(lang(), 'es');
assert.equal(t('a.hello', { name: 'Ana' }), 'Hola Ana');
assert.equal(t('a.laps', { count: 1 }), '1 vuelta');
assert.equal(t('a.laps', { count: 0 }), '0 vueltas');
assert.equal(t('a.html', { key: 'E' }), 'Pulsa <b>E</b>');

// fallback: missing in Spanish -> English; missing everywhere -> the key
assert.equal(t('a.only_en'), 'Only English');
assert.equal(t('nope.nothing'), 'nope.nothing');
assert.ok(has('a.only_en'));
assert.ok(!has('nope.nothing'));
assert.equal(tOr('achievements.x.name', 'Server name'), 'Server name');
assert.equal(tOr('a.hello', 'x', { name: 'Leo' }), 'Hola Leo');

// API errors: code translated, else the server's English
assert.equal(errorText({ error: 'Over 5 MB', code: 'too_big', params: { mb: 5 } }), 'Más de 5 MB');
assert.equal(errorText({ error: 'Server said no', code: 'unknown_code' }), 'Server said no');
assert.equal(errorText(null, 'fallback'), 'fallback');

// number formatting follows the language
assert.equal(fmt.num(1234.5, 1), '1234,5');   // Spanish groups from 5 digits
assert.equal(fmt.num(12345.5, 1), '12.345,5');
assert.equal(fmt.km(12345, 1), '12,3 km');
assert.equal(fmt.num(null), '--');
_install({}, 'en');
assert.equal(fmt.num(12345.5, 1), '12,345.5');
assert.equal(fmt.km(12345, 2), '12.35 km');
assert.equal(fmt.list(['a', 'b', 'c']), 'a, b, and c');

// browser language
assert.equal(browserLanguage(['es-ES', 'en']), 'es');
assert.equal(browserLanguage(['fr-FR', 'en-GB']), 'en');
assert.equal(browserLanguage(['de']), 'en');

// the real locale files parse and Spanish plural forms are objects like English ones
const real = (code) => JSON.parse(readFileSync(fileURLToPath(new URL(`locales/${code}.json`, web)), 'utf8'));
_install({ en: real('en'), es: real('es') }, 'es');
assert.equal(t('common.save'), 'Guardar');

console.log('i18n.js: ok');
