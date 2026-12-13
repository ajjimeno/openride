// Level of detail for the other riders on the road (races, group rides, pacers, the ghost).
// Pure functions, no three.js: world.js measures the distance from the camera and whether the
// rider is in view, these pick the rider.js detail and how often to animate it.
//
// Distances in metres from the camera, per graphics quality. The chase camera sits ~6 m behind
// the rider, so `high` covers the riders around you. `medium` has the same shapes and draw calls
// (~29) with fewer polygons and plain materials, so it only bridges a short band; past that the
// low rider (3 draw calls, ~1.7k triangles, palette colours, still skinned and pedalling).
//   high:    full detail nearer than this (0: never; the low presets' own rider is medium)
//   medium:  medium detail nearer than this, low beyond
//   maxHigh, maxMedium: at most this many riders at high / at high or medium (the nearest;
//            a bunch right around the camera would otherwise all be full detail)
//   anim:    animated every frame nearer than this; every 2nd frame to twice as far, then every 4th
//   shadow:  casts a shadow-map shadow nearer than this (0: none) and only while high; the soft
//            blob underneath stays for everyone
//   full:    races: how many of the nearest competitors get a rider model (the rest share one
//            instanced figure, world.js)
export const LOD_BANDS = {
  high:   { high: 14, medium: 30, maxHigh: 8,  maxMedium: 14, anim: 60, shadow: 14, full: 32 },
  medium: { high: 10, medium: 22, maxHigh: 6,  maxMedium: 12, anim: 45, shadow: 10, full: 24 },
  low:    { high: 0,  medium: 14, maxHigh: 0,  maxMedium: 8,  anim: 30, shadow: 0,  full: 16 },
  tablet: { high: 0,  medium: 8,  maxHigh: 0,  maxMedium: 4,  anim: 20, shadow: 0,  full: 10 },
};
export const HYSTERESIS = 0.15;     // a switch needs the distance 15% past the boundary
const ORDER = ['high', 'medium', 'low'];

export const lodBands = (quality) => LOD_BANDS[quality] || LOD_BANDS.medium;

// The detail for a rider `dist` metres from the camera, now showing `cur`. Each boundary has a
// dead band: going further out switches at boundary * (1 + h), coming back in at boundary * (1 - h),
// so a rider riding at a boundary doesn't flicker between two models. `cap` is the most detail
// allowed (the quality preset's own rider detail).
export function pickDetail(cur, dist, bands, cap = 'high', h = HYSTERESIS) {
  const c = Math.max(0, ORDER.indexOf(cur));
  const edges = [bands.high, bands.medium];
  let i = 0;
  edges.forEach((e, k) => { if (dist > e * (c <= k ? 1 + h : 1 - h)) i = k + 1; });
  return ORDER[Math.max(i, Math.max(0, ORDER.indexOf(cap)))];
}

// The bands for this frame: `dists` are the riders' distances from the camera last frame. With
// more riders than maxHigh / maxMedium inside a band, the band ends halfway between the last
// rider in the budget and the next one. `out` is reused.
export function budgetBands(bands, dists, out = {}) {
  Object.assign(out, bands);
  const n = dists.length;
  if (n > Math.min(bands.maxHigh, bands.maxMedium)) {
    const d = Float64Array.from(dists).sort();
    const cut = (k) => (k <= 0 ? 0 : (d[k - 1] + d[k]) / 2);
    if (n > bands.maxHigh) out.high = Math.min(bands.high, cut(bands.maxHigh));
    if (n > bands.maxMedium) out.medium = Math.min(bands.medium, cut(bands.maxMedium));
    out.shadow = Math.min(bands.shadow, out.high);
  }
  return out;
}

// Shadows with hysteresis too (a shadow appearing is as visible as a model switching).
export function pickShadow(cur, dist, bands, h = HYSTERESIS) {
  return bands.shadow > 0 && dist < bands.shadow * (cur ? 1 + h : 1 - h);
}

// Animation rate: call each frame with the rider's state object `st` ({} to start). Returns
// the time step to animate with now (everything since the last update), or -1 to skip this
// frame. Out of view riders are only stepped now and then, so they are posed when they come back.
export function animStep(st, dt, dist, inView, bands) {
  st.acc = (st.acc || 0) + dt;
  st.n = (st.n || 0) + 1;
  const every = !inView ? 8 : dist < bands.anim ? 1 : dist < 2 * bands.anim ? 2 : 4;
  if (st.n < every) return -1;
  const step = Math.min(st.acc, 0.5);
  st.n = 0; st.acc = 0;
  return step;
}

// How far `d` is ahead of `ref` along the road (negative: behind). On a loop (`lap` metres) race
// distances keep counting up lap after lap, but a rider a lap ahead is on the same bit of road:
// the gap wraps into [-lap/2, lap/2).
export function roadGap(d, ref, lap = 0) {
  if (!(lap > 0)) return d - ref;
  const g = (((d - ref) % lap) + lap) % lap;
  return g >= lap / 2 ? g - lap : g;
}
