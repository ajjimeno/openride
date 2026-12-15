// The track look and equipment (openride/web/track-kit.js and look.js normalizeLook) under
// node, run by tests/test_look.py: what each event gets, the per-event-type overrides, the
// defaults an older look gets from its road colours, and strict cleaning. It prints the
// normalised looks of a few inputs for the Python side to compare with look.py's clean_look.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const web = new URL('../../openride/web/', import.meta.url);
const K = await import(new URL('track-kit.js', web));
const { normalizeLook, DEFAULT_LOOK } = await import(new URL('look.js', web));
const { trackEquipment, normalizeTrack, defaultTrack, EVENT_KIT, kitKey, sprocketRadius } = K;

const road = normalizeLook({ jersey: { colors: ['#1b4fa0', '#ffffff', '#e63946'] }, helmet: { color: '#223344' } });

// --- an older look (no `track`): the defaults, from the road look's colours
assert.deepEqual(road.track, {
  suit: 'short', helmet_color: '#223344', visor: false, overshoes: 'none',
  timed: { helmet: 'aero', wheels: 'disc' }, bunch: { helmet: 'road', wheels: 'spoked' },
});
assert.deepEqual(defaultTrack(road), road.track);
assert.deepEqual(DEFAULT_LOOK.track.helmet_color, DEFAULT_LOOK.helmet.color);

// --- per event: the bars and position come with the event, the helmet and wheels with its type
const eq = (ev, look = road, gear) => trackEquipment(look, ev, gear);
for (const ev of ['ip3000', 'ip4000', 'kilo', 'hour']) {
  const e = eq(ev);
  assert.equal(e.group, 'timed', ev); assert.equal(e.bars, 'pursuit', ev); assert.equal(e.ride, 'aero', ev);
  assert.equal(e.helmet, 'aero', ev); assert.equal(e.front, 'trispoke', ev); assert.equal(e.rear, 'disc', ev);
}
for (const ev of ['f200', '500']) {
  const e = eq(ev);
  assert.equal(e.group, 'timed', ev); assert.equal(e.bars, 'drops', ev); assert.equal(e.ride, 'sprint', ev);
  assert.equal(e.helmet, 'aero', ev); assert.equal(e.rear, 'disc', ev);
}
for (const ev of ['derny', 'free']) {
  const e = eq(ev);
  assert.equal(e.group, 'bunch', ev); assert.equal(e.bars, 'drops', ev); assert.equal(e.ride, 'bunch', ev);
  assert.equal(e.helmet, 'road', ev); assert.equal(e.front, 'box', ev); assert.equal(e.rear, 'box', ev);
  assert.equal(e.visor, false, ev);
}
assert.equal(eq('nonsense').event, 'free');
assert.deepEqual(Object.keys(EVENT_KIT).sort(), ['500', 'derny', 'elimination', 'f200', 'free', 'hour', 'ip3000', 'ip4000', 'keirin', 'kilo',
  'points', 'scratch', 'tempo']);
for (const ev of ['scratch', 'elimination', 'tempo', 'points', 'keirin']) {
  const e = eq(ev);
  assert.equal(e.group, 'bunch', ev); assert.equal(e.bars, 'drops', ev); assert.equal(e.helmet, 'road', ev);
}

// --- the rider's overrides per event type, and the kit
const mine = normalizeLook({ ...road, track: { suit: 'long', visor: true, overshoes: 'matched', helmet_color: '#ABCDEF',
  timed: { helmet: 'road', wheels: 'disc_deep' }, bunch: { helmet: 'aero', wheels: 'deep' } } });
let e = eq('kilo', mine);
assert.equal(e.helmet, 'road'); assert.equal(e.visor, false);            // a visor only on the aero helmet
assert.deepEqual([e.front, e.rear], ['deep', 'disc']);
assert.equal(e.suit, 'long'); assert.equal(e.overshoeColor, '#1b4fa0'); assert.equal(e.helmetColor, '#abcdef');
e = eq('derny', mine);
assert.equal(e.helmet, 'aero'); assert.equal(e.visor, true); assert.deepEqual([e.front, e.rear], ['deep', 'deep']);
assert.equal(eq('kilo', normalizeLook({ track: { overshoes: 'white' } })).overshoeColor, '#f2f3f5');
assert.equal(eq('kilo').overshoeColor, null);

// --- the gear sizes the chainring and sprocket
e = eq('f200', road, { chainring: 64, sprocket: 14 });
assert.deepEqual([e.chainring, e.sprocket], [64, 14]);
assert.deepEqual([eq('f200', road, [56, 15]).chainring, eq('f200', road, [56, 15]).sprocket], [56, 15]);
assert.deepEqual([eq('f200', road, { chainring: 999, sprocket: 'x' }).chainring, eq('f200', road, { chainring: 999, sprocket: 'x' }).sprocket], [72, 14]);
assert.ok(Math.abs(sprocketRadius(60) - 0.1213) < 0.001 && sprocketRadius(60) > sprocketRadius(48) && sprocketRadius(14) > sprocketRadius(12));
assert.notEqual(kitKey(eq('kilo')), kitKey(eq('f200')));               // other bars: a rebuild
assert.notEqual(kitKey(eq('kilo', road, [60, 14])), kitKey(eq('kilo', road, [62, 14])));
assert.equal(kitKey(null), '');

// --- strict: unknown values take the defaults, unknown keys go
const bad = normalizeTrack({ suit: 'none', visor: 'yes', overshoes: 'pink', helmet_color: 'red', evil: '<x>',
  timed: { helmet: 'space', wheels: 'ultradeep', x: 1 }, bunch: 'big' }, road);
assert.deepEqual(bad, road.track);
assert.deepEqual(normalizeTrack(null, road), road.track);
assert.deepEqual(normalizeLook(normalizeLook(mine)), normalizeLook(mine));  // idempotent

// for test_look.py: the same inputs through look.py
const cases = JSON.parse(readFileSync(0, 'utf8') || '[]');
console.log(JSON.stringify(cases.map(c => normalizeLook(c))));
console.error('track kit: ok');
