// What stands by the road (OpenStreetMap: osm.roadside; and what Mapillary's photos show that
// OpenStreetMap lacks: mapillary.py): street lamps, traffic lights, stop and give-way signs,
// other road signs, warning signs, benches, bus stops, shelters, utility poles, hydrants, bins
// and street cabinets as points; fences, walls and hedges as lines;
// and the marked crossings on the road ridden. This turns them into places in the world's
// metres: where each stands, which way it faces, and the barrier pieces off the road. No
// three.js here (tests/js/roadside.test.mjs runs it under node): world.js draws them.

export const OBJECT_KINDS = ['lamp', 'signals', 'stop', 'give_way', 'bench', 'bus_stop', 'shelter',
  'sign', 'warning', 'no_entry', 'one_way', 'one_way_left', 'pole', 'hydrant', 'bin', 'cabinet'];
export const BARRIER_KINDS = ['fence', 'wall', 'hedge'];
const CLEAR = 0.9;          // m from the road's edge: what was mapped in the road stands here
// what faces the rider coming (signs, lights) rather than the road beside it (benches, shelters)
const FACES_TRAFFIC = new Set(['signals', 'stop', 'give_way', 'bus_stop', 'sign', 'warning', 'no_entry', 'one_way', 'one_way_left']);
// signs and lights further than this from the road ridden belong to another road (which way
// they face isn't known): left out
const SIGN_REACH = 8;

// sc: the scenery; origin: toLocal(lon, lat); geo: RouteGeo (nearest(x, z, max) with the road's
// half width and direction tx, tz); keepLeft: left-hand traffic.
// Returns { objects: { kind: [[x, z, yaw], ...] }, barriers: [{ kind, x: [], z: [] }], crossings }.
// yaw: the turn about the vertical, three.js style (the object's +z faces sin(yaw), cos(yaw)).
export function placeRoadside(sc, origin, geo, keepLeft = false) {
  const objects = Object.fromEntries(OBJECT_KINDS.map((k) => [k, []]));
  for (const o of Array.isArray(sc?.objects) ? sc.objects : []) {
    if (!Array.isArray(o) || !objects[o[0]] || !Number.isFinite(o[1]) || !Number.isFinite(o[2])) continue;
    const kind = o[0];
    let [x, z] = origin.toLocal(o[2], o[1]);
    const r = geo ? geo.nearest(x, z, 80) : null;
    let yaw = 0;
    if (FACES_TRAFFIC.has(kind) && kind !== 'bus_stop' && (!r || r.dist > r.half + SIGN_REACH)) continue;
    if (r) {
      // left of the direction of travel, in x (east), z (south): (tz, -tx)
      const lx = r.tz, lz = -r.tx;
      let side = Math.sign((x - r.x) * lx + (z - r.z) * lz) || (o[3] > 0 ? 1 : o[3] < 0 ? -1 : 0);
      const onRoad = r.dist < r.half + CLEAR;
      if (onRoad && FACES_TRAFFIC.has(kind) && r.dist < 1.5) side = keepLeft ? 1 : -1;   // on the centre: the traffic's side
      if (!side) side = keepLeft ? 1 : -1;
      if (onRoad) { x = r.x + lx * side * (r.half + CLEAR); z = r.z + lz * side * (r.half + CLEAR); }
      // face the rider coming (against the direction of travel), or the road
      const fx = FACES_TRAFFIC.has(kind) ? -r.tx : -lx * side, fz = FACES_TRAFFIC.has(kind) ? -r.tz : -lz * side;
      yaw = Math.atan2(fx, fz);
    }
    objects[kind].push([x, z, yaw]);
  }
  const barriers = [];
  for (const b of Array.isArray(sc?.barriers) ? sc.barriers : []) {
    if (!Array.isArray(b) || !BARRIER_KINDS.includes(b[0]) || !Array.isArray(b[1])) continue;
    let run = { kind: b[0], x: [], z: [] };
    const flush = () => { if (run.x.length >= 2) barriers.push(run); run = { kind: b[0], x: [], z: [] }; };
    // every 2 m along it (a piece whose ends are either side of the road still crosses it)
    const clear = (x, z) => { const r = geo ? geo.nearest(x, z, 20) : null; return !(r && r.dist < r.half + 0.5); };
    let px = null, pz = null;
    for (const p of b[1]) {
      if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) { flush(); px = null; continue; }
      const [x, z] = origin.toLocal(p[1], p[0]);
      let lx = px, lz = pz;                   // the last clear place on the way
      if (px != null) {
        const n = Math.max(1, Math.ceil(Math.hypot(x - px, z - pz) / 2));
        for (let k = 1; k < n; k++) {
          const sx = px + (x - px) * k / n, sz = pz + (z - pz) * k / n;
          if (clear(sx, sz)) {
            if (!run.x.length) { run.x.push(sx); run.z.push(sz); }
            lx = sx; lz = sz;
          } else if (run.x.length) {
            if (run.x.at(-1) !== lx || run.z.at(-1) !== lz) { run.x.push(lx); run.z.push(lz); }
            flush();
          }
        }
      }
      px = x; pz = z;
      if (clear(x, z)) { run.x.push(x); run.z.push(z); } else {
        if (run.x.length && lx != null && (run.x.at(-1) !== lx || run.z.at(-1) !== lz)) { run.x.push(lx); run.z.push(lz); }
        flush();
      }
    }
    flush();
  }
  const crossings = (Array.isArray(sc?.crossings) ? sc.crossings : []).filter(Number.isFinite);
  // mapped trees: [x, z, height (0: not mapped), needle]; one mapped in the road stands off it
  const trees = [];
  for (const t of Array.isArray(sc?.trees) ? sc.trees : []) {
    if (!Array.isArray(t) || !Number.isFinite(t[0]) || !Number.isFinite(t[1])) continue;
    let [x, z] = origin.toLocal(t[1], t[0]);
    const r = geo ? geo.nearest(x, z, 20) : null;
    if (r && r.dist < r.half + 1.5) {
      const lx = r.tz, lz = -r.tx, side = Math.sign((x - r.x) * lx + (z - r.z) * lz) || 1;
      x = r.x + lx * side * (r.half + 1.5); z = r.z + lz * side * (r.half + 1.5);
    }
    trees.push([x, z, Number.isFinite(t[3]) ? t[3] : 0, t[2] ? 1 : 0]);
  }
  return { objects, barriers, crossings, trees };
}

// Where the town is: 40 m cells with a building or a street lamp in them (and their
// neighbours). The countryside's marker posts aren't put up there.
export function townCells(sc, origin, cell = 40) {
  const cells = new Set();
  const add = (lat, lon) => {
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const [x, z] = origin.toLocal(lon, lat), cx = Math.floor(x / cell), cz = Math.floor(z / cell);
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) cells.add(`${cx + a},${cz + b}`);
  };
  for (const b of Array.isArray(sc?.buildings) ? sc.buildings : []) {
    if (!Array.isArray(b?.p)) continue;
    for (const q of b.p) if (Array.isArray(q)) add(q[0], q[1]);    // every corner: a long building spans cells
  }
  for (const o of Array.isArray(sc?.objects) ? sc.objects : []) if (Array.isArray(o) && o[0] === 'lamp') add(o[1], o[2]);
  return { has: (x, z) => cells.has(`${Math.floor(x / cell)},${Math.floor(z / cell)}`), size: cells.size };
}

// The zebra's bars at a crossing: across the road (half width `half`), each `bar` wide, `gap`
// apart, `len` long along the road. Returns offsets across the road [from, to] for each bar.
export function zebraBars(half, bar = 0.5, gap = 0.5, edge = 0.3) {
  const w = 2 * (half - edge), n = Math.max(1, Math.floor((w + gap) / (bar + gap)));
  const used = n * bar + (n - 1) * gap, start = -used / 2;
  return Array.from({ length: n }, (_, i) => [start + i * (bar + gap), start + i * (bar + gap) + bar]);
}

// A barrier as quads standing on the ground: for each piece between points, [x0, z0, x1, z1].
// Long pieces are cut every `step` metres so they follow the ground.
export function barrierSegments(run, step = 4) {
  const out = [];
  for (let i = 0; i < run.x.length - 1; i++) {
    const x0 = run.x[i], z0 = run.z[i], x1 = run.x[i + 1], z1 = run.z[i + 1];
    const L = Math.hypot(x1 - x0, z1 - z0), n = Math.max(1, Math.ceil(L / step));
    if (L < 0.05) continue;
    for (let k = 0; k < n; k++) {
      const a = k / n, b = (k + 1) / n;
      out.push([x0 + (x1 - x0) * a, z0 + (z1 - z0) * a, x0 + (x1 - x0) * b, z0 + (z1 - z0) * b]);
    }
  }
  return out;
}

// A tile's trees, chosen from every forest spot its imagery shows, at most max of them. spots:
// [x, z, ...] with `road`, about how far the road is (m; Infinity when out of sight of it). The
// ones nearest the road come first, a band of `band` m at a time (at random within a band), so a
// winding road through dense forest has the trees along it, not a thin scatter over everything
// in sight; what the budget leaves goes to the rest, spread evenly over the tile. (A scan that
// stopped at the cap would fill only the tile's northern rows.)
export function pickTrees(spots, max, rand = Math.random, band = 20) {
  if (spots.length <= max) return spots;
  const near = [], far = [];
  for (const s of spots) (Number.isFinite(s.road) ? near : far).push(s);
  const shuffle = (list, n = list.length) => {   // the first n at random (partial Fisher–Yates)
    for (let i = 0; i < Math.min(n, list.length - 1); i++) {
      const j = i + Math.floor(rand() * (list.length - i));
      [list[i], list[j]] = [list[j], list[i]];
    }
    return list;
  };
  if (near.length >= max) {
    shuffle(near);
    near.sort((a, b) => Math.floor(a.road / band) - Math.floor(b.road / band));   // stable: random within a band
    return near.slice(0, max);
  }
  return near.concat(shuffle(far, max - near.length).slice(0, max - near.length));
}
