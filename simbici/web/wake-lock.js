// Keep the screen on during a ride: trainer data is not keyboard or mouse input, so without
// this the screensaver or display sleep starts in the middle of a long ERG workout.
//
// The Screen Wake Lock API needs a secure page: http://127.0.0.1 and http://localhost are, but
// openride opened over the network by IP (a tablet on `serve --lan`) is not, and browsers hide
// navigator.wakeLock there. Then this does nothing; the computer running openride is still kept
// awake by the server (keep_awake.py). The browser drops the lock when the tab is hidden, so it
// is asked for again when the page is visible again.
export class ScreenWakeLock {
  constructor({ nav = globalThis.navigator, doc = globalThis.document } = {}) {
    this.nav = nav; this.doc = doc;
    this.wanted = false; this.lock = null; this.pending = null;
    this.supported = !!(nav && nav.wakeLock && typeof nav.wakeLock.request === 'function');
    if (doc && doc.addEventListener) {
      doc.addEventListener('visibilitychange', () => { if (this.wanted && this.visible()) this.acquire(); });
    }
  }

  get held() { return !!(this.lock && !this.lock.released); }

  visible() { return !this.doc || !this.doc.visibilityState || this.doc.visibilityState === 'visible'; }

  // On while a ride is on, off otherwise; any number of times.
  set(on) {
    this.wanted = !!on;
    return on ? this.acquire() : this.release();
  }

  acquire() {
    if (!this.supported || this.held || !this.visible()) return Promise.resolve();   // a hidden page is refused
    if (this.pending) return this.pending;
    this.pending = (async () => {
      try {
        const lock = await this.nav.wakeLock.request('screen');
        if (this.wanted) this.lock = lock;
        else await lock.release();     // the ride ended while we asked
      } catch (e) {
        // refused (battery saver, a policy, the page lost focus): quietly ride on without it
      } finally {
        this.pending = null;
      }
    })();
    return this.pending;
  }

  async release() {
    const lock = this.lock;
    this.lock = null;
    if (lock && !lock.released) {
      try { await lock.release(); } catch (e) { /* already gone */ }
    }
  }
}
