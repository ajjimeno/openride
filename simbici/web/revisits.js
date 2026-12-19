// Where a route passes the same place twice (a loop's end on its start, a roundabout ridden
// again, an out-and-back's shared stretch), the two passes must be drawn at one height. The
// route's elevation is smoothed along the ride (route.py: a 300 m median, then a Gaussian of
// 200 m), so each pass takes its own neighbourhood's average: at Vilafamés the loop's last
// pass by the start came out 5.5 m above it, and its road was drawn as a slab over the rider.
// This levels the drawing only (the riding grades, and the route's fingerprint, keep the
// stored elevations): each pass of a shared place is brought to the passes' mean, the change
// eased in and out over EASE m. No three.js here (tests/js/revisits.test.mjs runs it).

export const NEAR = 12;         // m between centrelines: the two roads' surfaces and shoulders meet
export const APART = 150;       // m along the route: another pass, not the next point
export const MAX_STEP = 6;      // m of height between them at most: more is a bridge over the road
export const EASE = 300;        // m along the route over which a pass eases to the shared height
const SMOOTH = 4;               // rounds of a 1-2-1 smoothing of the change
const ROUNDS = 500;             // of averaging at most: until no point moves a millimetre
const MAX_PARTNERS = 16;        // a place passed many times: enough to agree on

// x, z, y, d: arrays of n points (local metres; d along the route). Returns a new y, or the
// same array when nothing is shared.
export function levelRevisits(x, z, y, d, n = y.length) {
  const cell = NEAR, grid = new Map();
  const key = (i, j) => i + ',' + j;
  const ok = (i) => Number.isFinite(x[i]) && Number.isFinite(z[i]) && Number.isFinite(y[i]) && Number.isFinite(d[i]);
  for (let i = 0; i < n; i++) {
    if (!ok(i)) continue;
    const k = key(Math.floor(x[i] / cell), Math.floor(z[i] / cell));
    let l = grid.get(k);
    if (!l) grid.set(k, l = []);
    l.push(i);
  }
  // each point's partners: the other passes' points within NEAR
  const partners = new Array(n);
  let any = false;
  for (let i = 0; i < n; i++) {
    if (!ok(i)) continue;
    const ci = Math.floor(x[i] / cell), cj = Math.floor(z[i] / cell);
    let l = null;
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) {
      for (const j of grid.get(key(ci + a, cj + b)) || []) {
        if (Math.abs(d[j] - d[i]) < APART || Math.abs(y[j] - y[i]) > MAX_STEP) continue;
        if (Math.hypot(x[j] - x[i], z[j] - z[i]) > NEAR) continue;
        if ((l ??= []).length < MAX_PARTNERS) l.push(j);
      }
    }
    if (l) { partners[i] = l; any = true; }
  }
  if (!any) return y;
  // each shared point to its partners' mean, again and again until the passes agree
  const shared = new Uint8Array(n), off = new Float64Array(n);
  let cur = Float64Array.from(y);
  for (let it = 0; it < ROUNDS; it++) {
    const next = Float64Array.from(cur);
    let moved = 0;
    for (let i = 0; i < n; i++) {
      const l = partners[i];
      if (!l) continue;
      let s = cur[i];
      for (const j of l) s += cur[j];
      next[i] = s / (l.length + 1);
      moved = Math.max(moved, Math.abs(next[i] - cur[i]));
    }
    cur = next;
    if (moved < 0.001) break;
  }
  for (let i = 0; i < n; i++) if (partners[i]) { shared[i] = 1; off[i] = cur[i] - y[i]; }
  // between shared points less than EASE apart: a straight line between their offsets; further
  // from one: its offset fades by a cosine to 0 at EASE m (continuous either way)
  const w = (dist) => (dist >= EASE ? 0 : 0.5 * (1 + Math.cos(Math.PI * dist / EASE)));
  const before = new Int32Array(n).fill(-1), after = new Int32Array(n).fill(-1);
  for (let i = 0, last = -1; i < n; i++) { if (shared[i]) last = i; before[i] = last; }
  for (let i = n - 1, next = -1; i >= 0; i--) { if (shared[i]) next = i; after[i] = next; }
  const out = Float64Array.from(y);
  for (let i = 0; i < n; i++) {
    if (shared[i]) { out[i] = y[i] + off[i]; continue; }
    const b = before[i], a = after[i];
    if (b >= 0 && a >= 0 && d[a] - d[b] < EASE) {
      const f = (d[i] - d[b]) / (d[a] - d[b]);
      out[i] = y[i] + off[b] + (off[a] - off[b]) * f;
    } else {
      out[i] = y[i] + (b >= 0 ? off[b] * w(d[i] - d[b]) : 0) + (a >= 0 ? off[a] * w(d[a] - d[i]) : 0);
    }
  }
  // the passes' partners change from point to point, so the change wobbles: smooth it a little
  // along the route (a few metres; the passes still agree to centimetres)
  let o = Float64Array.from(out, (v, i) => v - y[i]);
  for (let it = 0; it < SMOOTH; it++) {
    const m = Float64Array.from(o);
    for (let i = 1; i < n - 1; i++) m[i] = (o[i - 1] + 2 * o[i] + o[i + 1]) / 4;
    o = m;
  }
  for (let i = 0; i < n; i++) if (Number.isFinite(o[i])) out[i] = y[i] + o[i];
  return out;
}
