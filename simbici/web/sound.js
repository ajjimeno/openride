// Ride sounds, synthesised with Web Audio (no sound files): wind that grows with speed, tyre
// hum on the road, the freewheel buzzing (or ticking, slowly) when you coast, a soft hiss of
// brake pads when the rider brakes for a bend, and a click when you change gear. Browsers only allow audio after a click or key press: call start() from one.

const WHEEL_M = 2.1;          // tyre circumference
const ENGAGEMENTS = 36;       // freewheel clicks per wheel turn (a common 36-point hub)

function noiseBuffer(ctx, seconds, colour) {
  const n = Math.floor(ctx.sampleRate * seconds), buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0);
  let b0 = 0, b1 = 0, b2 = 0, last = 0;
  for (let i = 0; i < n; i++) {
    const w = Math.random() * 2 - 1;
    if (colour === 'pink') {          // Paul Kellet's economy pink filter
      b0 = 0.99765 * b0 + w * 0.0990460; b1 = 0.96300 * b1 + w * 0.2965164; b2 = 0.57000 * b2 + w * 1.0526913;
      d[i] = (b0 + b1 + b2 + w * 0.1848) * 0.2;
    } else {                          // brown: integrated white noise, all rumble
      last = (last + 0.02 * w) / 1.02; d[i] = last * 3.5;
    }
  }
  return buf;
}

// One second of freewheel clicks at `rate` per second; played faster or slower to match the wheel.
function clickBuffer(ctx, rate) {
  const n = ctx.sampleRate, buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0);
  const len = Math.floor(ctx.sampleRate * 0.004);
  for (let k = 0; k < rate; k++) {
    const at = Math.floor(k * n / rate), amp = 0.7 + Math.random() * 0.3;
    for (let i = 0; i < len && at + i < n; i++) d[at + i] += (Math.random() * 2 - 1) * amp * Math.exp(-i / (len / 5));
  }
  return buf;
}

export class RideSound {
  constructor() {
    this.enabled = localStorage.getItem('openride.sound') !== 'off';
    this.volume = Number(localStorage.getItem('openride.volume') || 0.6);
    this.ctx = null;
    this.lastGear = null;
  }

  // Must run inside a user gesture (the Ride / Start button, a key press).
  start() {
    if (!this.enabled) return;
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      const ctx = this.ctx = new AC();
      this.master = ctx.createGain(); this.master.gain.value = this.volume; this.master.connect(ctx.destination);
      const loop = (buf, rate = 1) => { const s = ctx.createBufferSource(); s.buffer = buf; s.loop = true; s.playbackRate.value = rate; s.start(); return s; };

      // wind: pink noise through a low-pass that opens up with speed
      this.windFilter = ctx.createBiquadFilter(); this.windFilter.type = 'lowpass'; this.windFilter.Q.value = 0.4;
      this.windGain = ctx.createGain(); this.windGain.gain.value = 0;
      loop(noiseBuffer(ctx, 4, 'pink')).connect(this.windFilter).connect(this.windGain).connect(this.master);
      // tyres on tarmac: low rumble, a band that rises a little with speed
      this.tyreFilter = ctx.createBiquadFilter(); this.tyreFilter.type = 'bandpass'; this.tyreFilter.Q.value = 0.8;
      this.tyreGain = ctx.createGain(); this.tyreGain.gain.value = 0;
      loop(noiseBuffer(ctx, 3, 'brown')).connect(this.tyreFilter).connect(this.tyreGain).connect(this.master);
      // freewheel: a loop of clicks whose playback rate follows the wheel
      this.hub = loop(clickBuffer(ctx, 40));
      this.hubFilter = ctx.createBiquadFilter(); this.hubFilter.type = 'highpass'; this.hubFilter.frequency.value = 1800;
      this.hubGain = ctx.createGain(); this.hubGain.gain.value = 0;
      this.hub.connect(this.hubFilter).connect(this.hubGain).connect(this.master);
      // brakes: pads on the rims, a quiet band of hiss that rises with speed
      this.brakeFilter = ctx.createBiquadFilter(); this.brakeFilter.type = 'bandpass'; this.brakeFilter.Q.value = 2.5;
      this.brakeGain = ctx.createGain(); this.brakeGain.gain.value = 0;
      loop(noiseBuffer(ctx, 2, 'pink')).connect(this.brakeFilter).connect(this.brakeGain).connect(this.master);
    }
    if (this.ctx.state === 'suspended') this.ctx.resume();
  }

  toggle() {
    this.enabled = !this.enabled;
    localStorage.setItem('openride.sound', this.enabled ? 'on' : 'off');
    if (this.enabled) this.start();
    else if (this.ctx) this.ctx.suspend();
    return this.enabled;
  }

  // Each frame: speed in m/s, cadence in rpm, whether the ride is rolling, braking for a bend.
  update(speed, cadence, riding, braking = false) {
    if (!this.ctx || !this.enabled || this.ctx.state !== 'running') return;
    const t = this.ctx.currentTime, v = riding ? Math.max(0, speed) : 0, ease = 0.25;
    const kmh = v * 3.6;
    // air noise goes with the square of speed: a whisper at 15 km/h, a roar at 70
    this.windGain.gain.setTargetAtTime(Math.min(0.9, (kmh / 55) ** 2 * 0.55), t, ease);
    this.windFilter.frequency.setTargetAtTime(250 + kmh * 28, t, ease);
    this.tyreGain.gain.setTargetAtTime(Math.min(0.5, kmh / 60 * 0.45), t, ease);
    this.tyreFilter.frequency.setTargetAtTime(90 + kmh * 3, t, ease);
    // coasting: the freewheel sounds; pedalling silences it
    const clicks = v / WHEEL_M * ENGAGEMENTS;             // clicks per second
    const coasting = riding && v > 0.8 && cadence < 5;
    this.hub.playbackRate.setTargetAtTime(Math.max(0.05, clicks / 40), t, 0.1);
    this.hubGain.gain.setTargetAtTime(coasting ? Math.min(0.35, 0.12 + clicks / 2500) : 0, t, 0.08);
    const brake = riding && braking && v > 3;
    this.brakeFilter.frequency.setTargetAtTime(1800 + kmh * 25, t, 0.1);
    this.brakeGain.gain.setTargetAtTime(brake ? Math.min(0.14, 0.04 + kmh / 900) : 0, t, brake ? 0.08 : 0.15);
  }

  // A crisp derailleur click (two quick ticks: the lever, then the chain landing).
  shift(gear) {
    if (this.lastGear === null || gear === this.lastGear) { this.lastGear = gear; return; }
    this.lastGear = gear;
    if (!this.ctx || !this.enabled || this.ctx.state !== 'running') return;
    const ctx = this.ctx, t = ctx.currentTime;
    for (const [dt, f, a] of [[0, 3200, 0.5], [0.07, 1400, 0.35]]) {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = 'square'; o.frequency.value = f;
      g.gain.setValueAtTime(0, t + dt);
      g.gain.linearRampToValueAtTime(a, t + dt + 0.002);
      g.gain.exponentialRampToValueAtTime(0.001, t + dt + 0.035);
      o.connect(g).connect(this.master); o.start(t + dt); o.stop(t + dt + 0.05);
    }
  }
}
