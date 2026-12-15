// Track mode: the pure parts (no DOM, no Three.js), shared by track.js and track-view.js and
// tested under node (tests/test_track_js.py).
//
// The velodrome comes from the server (openride/track/velodrome.py, GET /api/track): the black
// line every half metre as [x, y, heading, bank] in a plan view (metres; heading in radians,
// anticlockwise from +x; bank in degrees). Positions along the track, `s`, are metres along
// the black line from the finish line. `y` across the track is metres up the surface from the
// inner edge (the black line is at 0.2 m; below 0 is the côte d'azur).

const G = 9.80665;

/** A track from the server's geometry: at(s), surface(s, y), lean(s, speed, lane). */
export function makeTrack(geo) {
  const P = geo.points, n = P.length, L = geo.length, step = geo.step || L / n;
  const wrap = (s) => ((s % L) + L) % L;
  // heading unwrapped between neighbours (it jumps from 2pi back to 0 once a lap)
  const angle = (a, b, f) => { let d = b - a; d = Math.atan2(Math.sin(d), Math.cos(d)); return a + d * f; };
  function at(s) {
    const u = wrap(s) / step, i = Math.floor(u) % n, j = (i + 1) % n, f = u - Math.floor(u);
    const a = P[i], b = P[j];
    return { x: a[0] + (b[0] - a[0]) * f, y: a[1] + (b[1] - a[1]) * f, heading: angle(a[2], b[2], f), bank: a[3] + (b[3] - a[3]) * f };
  }
  const meas = (geo.lines && geo.lines.measurement) || 0.2;
  /** [x, y, h]: the point `y` metres up the track (along the surface) at `s`; h is the height. */
  function surface(s, y) {
    const p = at(s), bank = p.bank * Math.PI / 180;
    const cb = Math.cos(bank), half = bank / 2;
    const horiz = y >= 0 ? (y - meas) * cb : -meas * cb + y * Math.cos(half);
    const h = y >= 0 ? y * Math.sin(bank) : y * Math.sin(half);
    return [p.x + Math.sin(p.heading) * horiz, p.y - Math.cos(p.heading) * horiz, h];
  }
  /** Curvature (1/m) at `s`, from the headings around it. */
  function curvature(s) {
    const a = at(s - 1), b = at(s + 1);
    let d = b.heading - a.heading; d = Math.atan2(Math.sin(d), Math.cos(d));
    return d / 2;
  }
  /** Degrees from vertical a rider leans at `speed` m/s `lane` m up the track: the angle that
   *  balances the turn, kept near the banking (velodrome.py lean). */
  function lean(s, speed, lane = 0) {
    const p = at(s);
    let k = curvature(s);
    if (k > 1e-4) k = 1 / (1 / k + Math.max(0, lane) * Math.cos(p.bank * Math.PI / 180));
    const phys = Math.atan(speed * speed * Math.max(0, k) / G) * 180 / Math.PI;
    return Math.max(p.bank - 12, Math.min(p.bank + 8, phys));
  }
  return { geo, L, step, n, at, surface, curvature, lean, wrap, marks: geo.marks || {}, width: geo.width || 7, cote: geo.cote || 0.9 };
}

/** Where a rider is on the track: s from the ride's start position and metres ridden. */
export const trackS = (startS, pos, L = 250) => ((((startS + pos) % L) + L) % L);

/** Plan (x, y) and height to Three.js (X, Y up, Z): y north becomes -Z. */
export const toThree = (x, y, h = 0) => [x, h, -y];

/** Rider yaw for Three.js (models face -Z) from a plan heading. */
export const yawOf = (heading) => heading - Math.PI / 2;

/** The cadence (rpm) of a fixed gear at `speedMps`. */
export const gearCadence = (speedMps, chainring, sprocket, wheel = 2.1) => Math.max(0, speedMps) / (chainring / sprocket * wheel) * 60;

/** The gear's numbers: development (m), gear inches, and the speed (km/h) at `rpm`. */
export function gearInfo(chainring, sprocket, wheel = 2.1) {
  const ratio = chainring / sprocket, dev = ratio * wheel;
  return { ratio, development: dev, inches: dev / Math.PI / 0.0254, kmhAt: (rpm) => rpm / 60 * dev * 3.6 };
}

/** A race time: 9.876, 1:02.345, 1:02:03.4. Milliseconds below a minute, then fewer. */
export function fmtRaceTime(sec, digits = 3) {
  if (sec == null || !Number.isFinite(sec)) return '--';
  const neg = sec < 0;
  let a = Math.abs(sec);
  const d = a >= 3600 ? 1 : digits, k = 10 ** d;
  a = Math.round(a * k) / k;
  const h = Math.floor(a / 3600), m = Math.floor((a - h * 3600) / 60);
  const s = Math.max(0, a - h * 3600 - m * 60).toFixed(d);
  const pad = (x) => x.padStart(d ? d + 3 : 2, '0');
  const body = h ? `${h}:${String(m).padStart(2, '0')}:${pad(s)}` : m ? `${m}:${pad(s)}` : s;
  return (neg ? '−' : '') + body;
}

/** A gap against your best: +0.32 (behind), −0.10 (ahead), ±0.00. */
export function fmtDelta(sec, digits = 2) {
  if (sec == null || !Number.isFinite(sec)) return '';
  const r = Number(sec.toFixed(digits));
  return `${r > 0 ? '+' : r < 0 ? '−' : '±'}${Math.abs(r).toFixed(digits)}`;
}

/** The ride's laps for the HUD: "3/16" and laps to go, or just the lap when open-ended. */
export function lapText(st) {
  if (!st) return '';
  return st.laps ? `${Math.min(st.lap, st.laps)}/${st.laps}` : String(st.lap);
}

/** What the HUD's big cue says for a timer or derny event (a locale key and its values), or
 *  null for those it does not show. */
export function cueOf(c) {
  switch (c && c.kind) {
    case 'start': return { key: 'track.cue.go' };
    case 'finish': return { key: 'track.cue.finish' };
    case 'sprint': return { key: 'track.cue.sprint', big: true };
    case 'sprint_done': return { key: 'track.cue.sprint_done' };
    case 'gained': return { key: 'track.cue.gained', big: true };
    case 'gain_failed': return { key: 'track.cue.gain_failed' };
    // a workout on the derny: a step coming (params: its name and watts)
    case 'derny_up': return { key: c.label ? 'track.cue.derny_up_step' : 'track.cue.derny_up', big: true, params: { label: c.label, watts: c.target_w } };
    case 'derny_down': return { key: c.label ? 'track.cue.derny_down_step' : 'track.cue.derny_down', params: { label: c.label, watts: c.target_w } };
    // bunch races (openride/track/races.py, bunch.py): yours, and everyone's eliminations and laps
    case 'points': return { key: 'track.cue.points', big: c.place === 1, params: { n: c.points, count: c.points } };
    case 'finished': return { key: 'track.cue.finished', big: true, params: { n: c.place } };
    case 'out': return c.me ? { key: 'track.cue.you_out', big: true } : { key: 'track.cue.out', params: { name: c.name } };
    case 'final': return { key: 'track.cue.final', big: true };
    case 'lap_gained': return c.me ? { key: 'track.cue.lap_gained', big: true, params: { n: c.points } } : { key: 'track.cue.they_gained', params: { name: c.name } };
    case 'lap_lost': return c.me ? { key: 'track.cue.lap_lost', big: true, params: { n: -c.points } } : { key: 'track.cue.they_lost', params: { name: c.name } };
    case 'relegated': return { key: 'track.cue.relegated', big: true };
    case 'chase': return { key: 'track.cue.chase' };
    case 'let_go': return { key: 'track.cue.let_go' };
    case 'derny_off': return { key: 'track.cue.derny_off', big: true };
    default: return null;
  }
}

/** New cues since `lastN` (cues carry an increasing n). */
export const newCues = (cues, lastN) => (cues || []).filter(c => c.n > lastN);

/** A smooth follow: move `cur` toward `target` (numbers) at rate k per second. */
export const ease = (cur, target, k, dt) => cur + (target - cur) * Math.min(1, dt * k);

/** Rider position along the track between server updates: run on at `speed`, pulled gently
 *  toward the server's position (like world.js), snapping on a big jump. */
export function follow(state, target, speed, dt) {
  if (state.pos == null || Math.abs(target - state.pos) > 30) { state.pos = state.target = state.last = target; return state.pos; }
  if (target !== state.last) { state.last = target; state.target = target; }    // a new update
  state.pos += speed * dt + (state.target - state.pos) * Math.min(1, dt * 1.5);
  state.target += speed * dt;
  return state.pos;
}

/** Points of the oval for a small map: [[x, y], ...] scaled into w x h with a margin. */
export function mapPoints(track, w, h, pad = 8, y = 0.2) {
  const pts = [];
  for (let i = 0; i < 100; i++) { const p = track.surface(i * track.L / 100, y); pts.push([p[0], p[1]]); }
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
  const sc = Math.min((w - 2 * pad) / (maxx - minx), (h - 2 * pad) / (maxy - miny));
  const ox = w / 2 - (minx + maxx) / 2 * sc, oy = h / 2 + (miny + maxy) / 2 * sc;
  const xy = (x, yy) => [x * sc + ox, oy - yy * sc];
  return { pts: pts.map(([x, yy]) => xy(x, yy)), xy, sc };
}


// ------------------------------------------------------------ bunch races ---
export const RACES = ['scratch', 'elimination', 'tempo', 'points', 'keirin'];

/** What the race panel's banner says about the next line (a locale key and its values), from
 *  the snapshot's track.race: the bell, a sprint coming, an elimination, the derny. */
export function raceBanner(race) {
  if (!race) return null;
  if (race.over || race.me?.finish) return { key: 'track.race.banner.done' };
  if (race.me?.out) return { key: 'track.race.banner.out' };
  if (race.derny && race.derny.mode === 'lead') return { key: 'track.race.banner.derny', params: { m: Math.round(race.derny.pull_in_m) } };
  const next = race.next_line;
  if (race.bell) return { key: race.kind === 'points' ? 'track.race.banner.bell_double' : 'track.race.banner.bell', bell: true };
  if (race.kind === 'points' && race.sprint_in != null) {
    if (race.sprint_in <= 1) return { key: race.final_sprint ? 'track.race.banner.final_sprint' : 'track.race.banner.sprint_lap', sprint: true };
    return { key: 'track.race.banner.sprint_in', params: { n: race.sprint_in, count: race.sprint_in } };
  }
  if (race.kind === 'tempo' && next === 'sprint') return { key: 'track.race.banner.tempo_point', sprint: true };
  if (race.kind === 'elimination' && next === 'elim') return { key: 'track.race.banner.elim', sprint: true };
  if (race.kind === 'elimination' && next === 'finish') return { key: 'track.race.banner.final' };
  return { key: 'track.race.banner.laps', params: { n: race.laps_to_go, count: race.laps_to_go } };
}

/** The standings to show: the first `max` and you (if you are further down), each with a
 *  separator flag when there is a gap in places. */
export function standingsRows(rows, max = 8) {
  const all = rows || [];
  const top = all.slice(0, max);
  const me = all.find(r => r.me);
  if (me && !top.includes(me)) top.push({ ...me, gap: true });
  return top;
}

/** Laps gained or lost as shown: +1, -2 ("" for none). */
export const lapsText = (n) => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : '');
