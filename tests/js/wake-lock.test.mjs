// The Screen Wake Lock during rides (openride/web/wake-lock.js) under node, run by
// tests/test_keep_awake.py: one lock however often asked, released at the end, asked again when
// the page is visible again, and quiet without the API (not a secure page) or when refused.
import assert from 'node:assert/strict';

const { ScreenWakeLock } = await import(new URL('../../openride/web/wake-lock.js', import.meta.url));

function fakes({ refuse = false } = {}) {
  const listeners = {};
  const doc = { visibilityState: 'visible', addEventListener: (ev, f) => { (listeners[ev] ||= []).push(f); } };
  const log = { requests: 0, releases: 0 };
  const nav = { wakeLock: { async request(type) {
    assert.equal(type, 'screen');
    log.requests++;
    if (refuse) throw new Error('NotAllowedError');
    return { released: false, async release() { if (!this.released) { this.released = true; log.releases++; } } };
  } } };
  const fire = (ev) => (listeners[ev] || []).forEach(f => f());
  return { doc, nav, log, fire };
}

// --- held once while wanted, released at the end
{
  const { doc, nav, log } = fakes();
  const w = new ScreenWakeLock({ nav, doc });
  assert.ok(w.supported);
  await w.set(true); await w.set(true); await Promise.all([w.set(true), w.set(true)]);
  assert.equal(log.requests, 1);
  assert.ok(w.held);
  await w.set(false); await w.set(false);
  assert.equal(log.releases, 1);
  assert.ok(!w.held);
  await w.set(true);
  assert.equal(log.requests, 2);
  await w.set(false);
}

// --- the browser drops it when the tab is hidden; visible again: asked again (only if wanted)
{
  const { doc, nav, log, fire } = fakes();
  const w = new ScreenWakeLock({ nav, doc });
  await w.set(true);
  w.lock.released = true;                 // what the browser does on a hidden tab
  doc.visibilityState = 'hidden';
  fire('visibilitychange');
  await w.pending;
  assert.equal(log.requests, 1);          // not while hidden
  doc.visibilityState = 'visible';
  fire('visibilitychange');
  await w.pending;
  assert.equal(log.requests, 2);
  assert.ok(w.held);
  await w.set(false);
  w.lock = null;
  fire('visibilitychange');
  await w.pending;
  assert.equal(log.requests, 2);          // the ride is over: not asked
}

// --- ended while the request was on its way: let go at once
{
  const { doc, nav, log } = fakes();
  const w = new ScreenWakeLock({ nav, doc });
  const p = w.set(true);
  w.set(false);
  await p;
  assert.equal(log.requests, 1);
  assert.equal(log.releases, 1);
  assert.ok(!w.held);
}

// --- hidden when the ride starts: asked once it shows
{
  const { doc, nav, log, fire } = fakes();
  doc.visibilityState = 'hidden';
  const w = new ScreenWakeLock({ nav, doc });
  await w.set(true);
  assert.equal(log.requests, 0);
  doc.visibilityState = 'visible';
  fire('visibilitychange');
  await w.pending;
  assert.ok(w.held);
}

// --- refused: quiet, and tried again next time
{
  const { doc, nav, log } = fakes({ refuse: true });
  const w = new ScreenWakeLock({ nav, doc });
  await w.set(true);
  assert.ok(!w.held);
  await w.set(true);
  assert.equal(log.requests, 2);
  await w.set(false);
}

// --- no API (http://<LAN IP> is not a secure page, older browsers): nothing happens, no error
{
  const { doc } = fakes();
  for (const nav of [{}, undefined, { wakeLock: {} }]) {
    const w = new ScreenWakeLock({ nav, doc });
    assert.ok(!w.supported);
    await w.set(true);
    assert.ok(!w.held);
    await w.set(false);
  }
}

console.log('wake-lock ok');
