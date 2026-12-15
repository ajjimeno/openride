// The track look and what you ride on the velodrome: the pure part (no DOM, no Three.js),
// shared by look.js (normalizeLook), rider.js and track-view.js, and tested under node
// (tests/js/track-kit.test.mjs). Python validates the same object: openride/look.py.
//
// look.track (one track look; older looks without it get these defaults):
//   suit: 'short' | 'long'               the skinsuit's sleeves (its colours: the jersey's)
//   helmet_color: '#rrggbb'               the track helmets (default: the road helmet's colour)
//   visor: false                          a visor on the aero helmet
//   overshoes: 'none' | 'matched' | 'white' | 'black'
//   timed: { helmet: 'aero', wheels: 'disc' }     pursuit, kilo, hour, flying 200, 500 m
//   bunch: { helmet: 'road', wheels: 'spoked' }   behind the derny, free rides
//
// The bars and the position come with the event, not the look: aero extensions for the
// pursuits, the kilo and the hour; sprint drops for the flying 200, the 500 m, the derny,
// free rides and the bunch races.

export const TRACK_SUITS = ['short', 'long'];
export const OVERSHOES = ['none', 'matched', 'white', 'black'];
export const TRACK_HELMETS = ['aero', 'road'];
// wheel sets: [front, rear]
export const TRACK_WHEELS = ['disc', 'disc_deep', 'deep', 'spoked'];
const WHEEL_PAIRS = { disc: ['trispoke', 'disc'], disc_deep: ['deep', 'disc'], deep: ['deep', 'deep'], spoked: ['box', 'box'] };
export const TRACK_GROUPS = ['timed', 'bunch'];
export const GROUP_DEFAULTS = Object.freeze({ timed: { helmet: 'aero', wheels: 'disc' }, bunch: { helmet: 'road', wheels: 'spoked' } });

// event -> [equipment group, how you ride it]: 'aero' on the extensions, 'sprint' in the
// drops, 'bunch' in the drops or on the tops
export const EVENT_KIT = Object.freeze({
  f200: ['timed', 'sprint'], 500: ['timed', 'sprint'], kilo: ['timed', 'aero'], ip3000: ['timed', 'aero'],
  ip4000: ['timed', 'aero'], hour: ['timed', 'aero'], derny: ['bunch', 'bunch'], free: ['bunch', 'bunch'],
  // bunch races (openride/track/races.py): in the drops; the keirin a sprinter's
  scratch: ['bunch', 'sprint'], elimination: ['bunch', 'sprint'], tempo: ['bunch', 'sprint'],
  points: ['bunch', 'sprint'], keirin: ['bunch', 'sprint'],
});
const OVERSHOE_COLORS = { white: '#f2f3f5', black: '#16171a' };

const HEX = /^#[0-9a-f]{6}$/;
const col = (v, d) => (typeof v === 'string' && HEX.test(v.toLowerCase()) ? v.toLowerCase() : d);
const pick = (v, list, d) => (list.includes(v) ? v : d);
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});

/** The track look an older look (no `track`) gets: from the road look's own colours. */
export function defaultTrack(road = {}) {
  const h = obj(road.helmet);
  return {
    suit: 'short', helmet_color: col(h.color, '#f4f4f4'), visor: false, overshoes: 'none',
    timed: { ...GROUP_DEFAULTS.timed }, bunch: { ...GROUP_DEFAULTS.bunch },
  };
}

/** A complete, valid track look from anything; `road` is the (normalised) road look. */
export function normalizeTrack(t, road = {}) {
  const T = obj(t), D = defaultTrack(road);
  const group = (g) => {
    const o = obj(T[g]);
    return { helmet: pick(o.helmet, TRACK_HELMETS, D[g].helmet), wheels: pick(o.wheels, TRACK_WHEELS, D[g].wheels) };
  };
  return {
    suit: pick(T.suit, TRACK_SUITS, D.suit), helmet_color: col(T.helmet_color, D.helmet_color),
    visor: T.visor === true, overshoes: pick(T.overshoes, OVERSHOES, D.overshoes),
    timed: group('timed'), bunch: group('bunch'),
  };
}

const clampInt = (v, lo, hi, d) => { const n = Math.round(Number(v)); return isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };

/** What the rider rides and wears for `event` with `gear` ({chainring, sprocket} or
 *  [chainring, sprocket]): the bike, the bars, the position and the kit. */
export function trackEquipment(look, event, gear = null) {
  const L = obj(look), T = normalizeTrack(L.track, L);
  const [group, ride] = EVENT_KIT[event] || EVENT_KIT.free;
  const g = T[group], [front, rear] = WHEEL_PAIRS[g.wheels];
  const gr = Array.isArray(gear) ? { chainring: gear[0], sprocket: gear[1] } : obj(gear);
  const c1 = obj(L.jersey).colors?.[0];
  return {
    event: EVENT_KIT[event] ? event : 'free', group, ride,
    bars: ride === 'aero' ? 'pursuit' : 'drops',
    helmet: g.helmet, helmetColor: T.helmet_color, visor: g.helmet === 'aero' && T.visor,
    wheels: g.wheels, front, rear,
    suit: T.suit, overshoes: T.overshoes,
    overshoeColor: T.overshoes === 'none' ? null : T.overshoes === 'matched' ? col(c1, '#ff6a13') : OVERSHOE_COLORS[T.overshoes],
    chainring: clampInt(gr.chainring, 40, 72, 52), sprocket: clampInt(gr.sprocket, 11, 22, 14),
  };
}

/** What changes the 3D bike or body (vs. only colours): a new equipment means a rebuild. */
export const kitKey = (eq) => (eq ? [eq.bars, eq.ride, eq.helmet, eq.front, eq.rear, eq.suit, eq.visor, eq.chainring, eq.sprocket].join(':') : '');

/** The radius (m) of a chainring or sprocket with `teeth` on a 1/2" chain. */
export const sprocketRadius = (teeth) => 0.0127 / (2 * Math.sin(Math.PI / Math.max(8, teeth)));
