// Roadside things (simbici/web/roadside.js) under node, run by tests/test_osm.py: points mapped
// in the road move to its edge and face the road or the rider coming; barriers stop at the road.
import assert from 'node:assert/strict';

const R = await import(new URL('../../simbici/web/roadside.js', import.meta.url));

// a straight road north along x = 0 (z decreasing: north), 3 m half width; lat/lon are metres
const origin = { toLocal: (lon, lat) => [lon, -lat] };
const geo = {
  nearest(x, z, maxD) {
    const d = Math.abs(x);
    return d > maxD ? null : { dist: d, x: 0, z, y: 0, half: 3, bridge: false, tx: 0, tz: -1 };
  },
};
const near = (a, b) => Math.abs(a - b) < 1e-9;

{
  const sc = { objects: [
    ['lamp', 100, 0.5, -1],          // mapped in the road, right of the direction of travel
    ['bench', 120, -8, 1],           // west: left
    ['signals', 150, 0, 0],          // on the centre: to the traffic's side
    ['stop', 160, 2, -1],
    ['nope', 170, 9, 1],
    ['stop', 180, 20, -1],           // on another road, 20 m off: which way it faces isn't known
    ['lamp', 'x', 0, 1],
  ], barriers: [['hedge', [[10, -10], [20, -10], [30, 0], [40, 10], [50, 10]]], ['moat', [[0, 0], [1, 1]]]], crossings: [300, 'x'] };
  const rs = R.placeRoadside(sc, origin, geo, false);
  const [lamp] = rs.objects.lamp, [bench] = rs.objects.bench, [sig] = rs.objects.signals, [stop] = rs.objects.stop;
  assert.equal(rs.objects.lamp.length, 1);
  assert.ok(near(lamp[0], 3.9) && near(lamp[1], -100), 'the lamp at the right edge (east), 0.9 m off');
  assert.ok(near(Math.sin(lamp[2]), -1) && Math.abs(Math.cos(lamp[2])) < 1e-9, 'the lamp faces the road (west)');
  assert.ok(near(bench[0], -8), 'the bench stays where it was, off the road');
  assert.ok(near(Math.sin(bench[2]), 1), 'and faces the road (east)');
  assert.ok(near(sig[0], 3.9), 'lights on the centre go to the right (keep right)');
  assert.ok(near(Math.cos(sig[2]), 1), 'and face the rider coming (south)');
  assert.ok(near(stop[0], 3.9));
  assert.equal(rs.objects.stop.length, 1, 'the sign on another road is left out');
  assert.equal(R.placeRoadside(sc, origin, geo, true).objects.signals[0][0], -3.9, 'keep left: on the left');
  // the hedge is cut where it crosses the road: two pieces, none in it
  assert.equal(rs.barriers.length, 2);
  for (const b of rs.barriers) for (const x of b.x) assert.ok(Math.abs(x) >= 3.5);
  // a fence with its two ends either side of the road: cut, not across it
  const across = R.placeRoadside({ barriers: [['fence', [[10, -20], [10, 20]]]] }, origin, geo).barriers;
  assert.equal(across.length, 2);
  for (const b of across) for (const x of b.x) assert.ok(Math.abs(x) >= 3.5, `fence point at ${x}`);
  // one that ends in the road: kept up to it
  const into = R.placeRoadside({ barriers: [['wall', [[10, -20], [10, 0]]]] }, origin, geo).barriers;
  assert.equal(into.length, 1);
  assert.ok(Math.max(...into[0].x) > -6 && Math.max(...into[0].x) <= -3.5, 'up to the road');
  assert.deepEqual(rs.crossings, [300]);
}
{
  // zebra bars: inside the road's edges, centred, the right count
  const bars = R.zebraBars(3);
  assert.equal(bars.length, 5);
  assert.ok(bars[0][0] >= -2.7 && bars.at(-1)[1] <= 2.7);
  assert.ok(Math.abs(bars[0][0] + bars.at(-1)[1]) < 1e-9);
  // barrier pieces every step metres along the run
  const segs = R.barrierSegments({ x: [0, 10], z: [0, 0] }, 4);
  assert.equal(segs.length, 3);
  assert.deepEqual(segs.at(-1).slice(2), [10, 0]);
}
// mapped trees: in place, or off the road when mapped in it; height and needle kept
{
  const tr = R.placeRoadside({ trees: [[10, 20, 0, 0], [12, 1, 1, 14], ['x', 1, 0, 0]] }, origin, geo).trees;
  assert.equal(tr.length, 2);
  assert.ok(Math.abs(tr[0][0] - 20) < 1e-6 && tr[0][2] === 0 && tr[0][3] === 0);
  assert.ok(near(Math.abs(tr[1][0]), 3 + 1.5), `tree in the road moved to ${tr[1][0]}`);
  assert.equal(tr[1][2], 14); assert.equal(tr[1][3], 1);
}
// the town: cells around buildings and lamps
{
  const town = R.townCells({ buildings: [{ p: [[0, 0.0001]] }], objects: [['lamp', 0, 0.01, 1]] }, origin);
  const [bx, bz] = origin.toLocal(0.0001, 0), [lx, lz] = origin.toLocal(0.01, 0);
  assert.ok(town.has(bx, bz) && town.has(bx + 50, bz) && town.has(lx, lz));
  assert.ok(!town.has(bx + 500, bz));
}

// pickTrees: a dense forest over the cap keeps the spots nearest the road, band by band; when
// the near ones don't fill it the rest spread over the whole tile (not only its first rows)
{
  let seed = 7; const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const make = () => {
    const spots = [];
    for (let z = 0; z < 1000; z += 10) for (let x = 0; x < 1000; x += 10) {
      const s = [x, z]; s.road = x < 150 ? x : Infinity; spots.push(s);   // the road runs along x = 0
    }
    return spots;
  };
  const few = make().slice(0, 50);
  assert.equal(R.pickTrees(few, 100, rand), few);                 // under the cap: all of them
  const got = R.pickTrees(make(), 3000, rand);
  assert.equal(got.length, 3000);
  assert.equal(got.filter((s) => s.road < Infinity).length, 1500);   // every near spot kept
  const south = got.filter((s) => s.road === Infinity && s[1] >= 500).length, north = got.filter((s) => s.road === Infinity && s[1] < 500).length;
  assert.ok(south > 600 && north > 600, `spread over the tile: ${north} north, ${south} south`);
  const fewer = R.pickTrees(make(), 600, rand);                  // fewer than the near ones: the nearest
  assert.equal(fewer.length, 600);
  assert.ok(fewer.every((s) => s.road < 60), 'the nearest bands first');
  assert.equal(fewer.filter((s) => s.road < 40).length, 400);     // the first two 20 m bands whole
  assert.ok(fewer.some((s) => s[1] > 900) && fewer.some((s) => s[1] < 100), 'all along the road');
}
console.log('ok: roadside places');

// Mapillary's kinds: signs face the rider coming (and one on another road is left out), a pole
// detected in the road stands at its edge, a hydrant faces the road
{
  const rs = R.placeRoadside({ objects: [['sign', 100, 4, -1], ['warning', 110, -4, 1], ['sign', 120, 25, -1],
    ['pole', 130, 1, -1], ['hydrant', 140, 5, -1], ['bin', 150, -5, 1], ['cabinet', 160, 6, -1]] }, origin, geo, false);
  assert.equal(rs.objects.sign.length, 1, 'the sign 25 m off belongs to another road');
  assert.ok(near(Math.cos(rs.objects.sign[0][2]), 1) && near(Math.cos(rs.objects.warning[0][2]), 1), 'signs face the rider coming');
  assert.ok(near(rs.objects.pole[0][0], 3.9), 'the pole moved to the edge');
  assert.ok(near(Math.sin(rs.objects.hydrant[0][2]), -1), 'the hydrant faces the road (west)');
  assert.equal(rs.objects.bin.length + rs.objects.cabinet.length, 2);
}
console.log('ok: mapillary kinds');
