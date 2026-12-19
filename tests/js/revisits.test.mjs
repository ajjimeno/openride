// The drawing's levelling of a place the route passes twice (simbici/web/revisits.js) under
// node, run by tests/test_route.py.
import assert from 'node:assert/strict';

const { levelRevisits, EASE, NEAR, MAX_STEP } = await import(new URL('../../simbici/web/revisits.js', import.meta.url));

// a loop: 2 km east along z = 0, then back west 4 m north of it, every 10 m; the way out
// smoothed to 64 m at the start, the way back to 69 m at the same place (the Vilafamés case)
function loop(backY, gap = 4) {
  const x = [], z = [], y = [], d = [];
  for (let i = 0; i <= 200; i++) { x.push(i * 10); z.push(0); y.push(64 + i * 0.01); d.push(i * 10); }
  for (let i = 0; i <= 200; i++) { x.push(2000 - i * 10); z.push(-gap); y.push(backY(i)); d.push(2010 + gap + i * 10); }
  return { x, z, y, d };
}
{
  const r = loop((i) => 69 - i * 0.001);
  const out = levelRevisits(r.x, r.z, r.y, r.d);
  const n = r.y.length;
  // start and end: one height, between the two
  assert.ok(Math.abs(out[0] - out[n - 1]) < 0.3, `${out[0]} ${out[n - 1]}`);
  assert.ok(out[0] > 64 && out[0] < 69);
  // the whole shared stretch too (both passes run side by side here)
  // (near the far turn the two passes are under APART apart along the route: each its own)
  for (let i = 0; i <= 180; i++) assert.ok(Math.abs(out[i] - out[n - 1 - i]) < 0.3, `at ${i}`);
}
{
  // the passes meet only at the start and end: the change eases out along the route
  const x = [], z = [], y = [], d = [];
  for (let i = 0; i <= 400; i++) {
    const a = 2 * Math.PI * i / 400;          // a 4 km circle, ending on its start
    x.push(Math.sin(a) * 636.6); z.push(636.6 - Math.cos(a) * 636.6); y.push(64 + 5 * i / 400); d.push(i * 10);
  }
  const out = levelRevisits(x, z, y, d);
  assert.ok(Math.abs(out[0] - out[400]) < 0.3);
  assert.equal(out[200], y[200]);                               // far from the start: untouched
  const k = Math.round(EASE / 10) + 1;
  assert.ok(Math.abs(out[k + 6] - y[k + 6]) < 1e-9);         // (the smoothing reaches a few points further)
  // eased: no step between neighbouring points
  for (let i = 1; i <= 400; i++) assert.ok(Math.abs((out[i] - out[i - 1]) - (y[i] - y[i - 1])) < 0.2, `step at ${i}`);
}
{
  // a road crossing over the route on a bridge (more than MAX_STEP above): left as it is
  const r = loop((i) => 64 + MAX_STEP + 2);
  assert.equal(levelRevisits(r.x, r.z, r.y, r.d), r.y);
  // the way back 30 m away: another road, not the same one
  const f = loop((i) => 69, 30);
  assert.ok(30 > NEAR);
  assert.equal(levelRevisits(f.x, f.z, f.y, f.d), f.y);
}
{
  // an out-and-back sampled every metre: the shared ends meet (Codex: 32 cm apart after 30 rounds)
  const x = [], z = [], y = [], d = [];
  for (let i = 0; i <= 1000; i++) { x.push(i <= 500 ? i : 1000 - i); z.push(0); y.push(5 * i / 1000); d.push(i); }
  const out = levelRevisits(x, z, y, d);
  assert.ok(Math.abs(out[0] - out[1000]) < 0.05, `${out[0]} ${out[1000]}`);
}
{
  // a height that isn't a number neither joins nor spreads
  const r = loop((i) => 69);
  r.y[r.y.length - 1] = NaN;
  const out = levelRevisits(r.x, r.z, r.y, r.d);
  for (let i = 0; i < r.y.length - 1; i++) assert.ok(Number.isFinite(out[i]), `at ${i}`);
}
console.log('ok: revisits levelled');
