// Side roads (simbici/web/side-roads.js) under node, run by tests/test_osm.py: clipped to a
// tile's bounds without gaps or overlaps, standing on its ground, rising to the ridden road
// where they meet it, and the trees' "how far from a side road" query.
import assert from 'node:assert/strict';

const { SideRoads, sideRoadArrays, clipStep, SIDE_LOOKS } = await import(new URL('../../simbici/web/side-roads.js', import.meta.url));

// lat/lon straight through as x/z (metres), to keep the numbers readable
const origin = { toLocal: (lon, lat) => [lon, lat] };
// the ridden road: along x = 0, 3 m half-width, at height 50; nothing elsewhere
const geo = { nearest: (x, z, maxD) => Math.abs(x) <= maxD ? { dist: Math.abs(x), half: 3, y: 50, bridge: 0 } : null };
const ground = () => 40;

// clipStep
assert.deepEqual(clipStep(-10, 5, 10, 5, { x0: 0, x1: 100, z0: 0, z1: 100 }), [0.5, 1]);
assert.equal(clipStep(-10, -5, -1, -5, { x0: 0, x1: 100, z0: 0, z1: 100 }), null);
console.log('clip ok');

// a road meeting the ridden one at x = 0 and running east 200 m, across two tiles split at x = 100
const side = new SideRoads([['plain', 6, [[0, 0], [0, 200]]], ['nope', 6, [[0, 0], [1, 1]]], ['gravel', 3, [[5, 300]]]], origin);
assert.equal(side.roads.length, 1);
const A = sideRoadArrays(side, SIDE_LOOKS.indexOf('plain'), { x0: -50, x1: 100, z0: -50, z1: 50 }, ground, geo);
const B = sideRoadArrays(side, SIDE_LOOKS.indexOf('plain'), { x0: 100, x1: 300, z0: -50, z1: 50 }, ground, geo);
assert.ok(A && B);
const xs = (a) => { const out = []; for (let i = 0; i < a.pos.length; i += 6) out.push(a.pos[i] / 2 + a.pos[i + 3] / 2); return out; };
const ax = xs(A), bx = xs(B);
assert.equal(ax[0], 0); assert.equal(ax[ax.length - 1], 100);      // ends exactly at the tile edge
assert.equal(bx[0], 100); assert.equal(bx[bx.length - 1], 200);    // and the next tile starts there
for (let i = 1; i < ax.length; i++) assert.ok(ax[i] - ax[i - 1] <= 4.0001 && ax[i] > ax[i - 1]);
// the along-distance (for the asphalt texture) carries across the tile edge
assert.equal(A.road[(ax.length - 1) * 8 + 2], 100); assert.equal(B.road[2], 100);
// width: 3 m either side of the centreline
assert.equal(Math.abs(A.pos[2] - A.pos[5]), 6);
// heights: at the ridden road its height (+6 cm); 10 m past its edge, the ground (+ lift)
const y = (a, i) => a.pos[i * 6 + 1];
assert.ok(Math.abs(y(A, 0) - 50.06) < 1e-4, y(A, 0));
const far = ax.findIndex(x => x >= 16);
assert.ok(Math.abs(y(A, far) - 40.08) < 1e-4, y(A, far));
for (let i = 1; i < far; i++) assert.ok(y(A, i) <= y(A, i - 1) + 1e-6);   // eases down, never steps up
assert.equal(A.idx.length, (ax.length - 1) * 6);
console.log('tiles ok');

// across a slope (the ground rises 10% to +z): each edge on its own ground
const slope = (x, z) => 40 + z * 0.1;
const S = sideRoadArrays(side, 1, { x0: 50, x1: 100, z0: -50, z1: 50 }, slope, geo);
assert.ok(Math.abs(S.pos[1] - (40 + 0.3 + 0.08)) < 1e-4 && Math.abs(S.pos[4] - (40 - 0.3 + 0.08)) < 1e-4, [S.pos[1], S.pos[4]]);

// a bend on a tile edge: both tiles end on the same edge points (no wedge between them)
const bend = new SideRoads([['plain', 6, [[0, 0], [0, 1]]]], origin).roads.length &&
  new SideRoads([['plain', 6, [[0, 30], [0, 100], [60, 180]]]], origin);
const L1 = sideRoadArrays(bend, 1, { x0: 0, x1: 100, z0: -50, z1: 100 }, ground, { nearest: () => null });
const R1 = sideRoadArrays(bend, 1, { x0: 100, x1: 300, z0: -50, z1: 100 }, ground, { nearest: () => null });
const last = L1.pos.length - 6;
assert.deepEqual([...L1.pos.slice(last, last + 6)], [...R1.pos.slice(0, 6)]);
// a road along a shared tile edge is drawn by one tile only
const edge = new SideRoads([['plain', 6, [[10, 100], [60, 100]]]], origin);
const n = [{ x0: 0, x1: 100, z0: 0, z1: 100 }, { x0: 100, x1: 200, z0: 0, z1: 100 }]
  .map(bb => sideRoadArrays(edge, 1, bb, ground, { nearest: () => null })).filter(Boolean).length;
assert.equal(n, 1);
console.log('slopes and seams ok');

// a tile the road doesn't cross; a look with no roads
assert.equal(sideRoadArrays(side, 0, { x0: 500, x1: 600, z0: 500, z1: 600 }, ground, geo), null);
assert.equal(sideRoadArrays(side, 2, { x0: -50, x1: 100, z0: -50, z1: 50 }, ground, geo), null);

// distance to the edge, for keeping trees off the road
assert.equal(side.edgeDist(50, 10, 20), 7);
assert.equal(side.edgeDist(50, 2, 20), -1);
assert.equal(side.edgeDist(50, 40, 20), Infinity);
console.log('side roads ok');
