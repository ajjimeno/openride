// A road cyclist on a road bike. The legs and arms use inverse kinematics, so the feet stay
// clipped into the pedals and the hands on the bars at any cadence. The bike faces -Z, Y is up,
// X is to the right.
//
//   makeRider()                         full detail, default look (what world.js has always used)
//   makeRider({ detail: 'medium' })     same shapes, fewer polygons, no physical materials
//   makeRider({ detail: 'low' })        a handful of draw calls, shared geometry, for distant riders
//   makeRider({ lod: { near: 'high', far: 'low', at: 40 } })
//                                       switches by distance: call obj.userData.lod(camera)
//   makeRider({ look, model: true })    a look (see look.js); model: use ~/.simbici/models/rider.glb
//                                       for the body if there is one
//   makeRider({ fade: 0.45 })           see-through (the ghost), every detail level, no shadow
//
// The other riders on the road get their detail from world.js (lod.js: by camera distance, per
// graphics quality) through setDetail / setShadow; every level draws the same look.
//
// On the velodrome the rider rides a track bike in track kit: setTrack(equipment) with
// track-kit.js trackEquipment(look, event, gear) (null: back to the road bike). The track bike
// has a fixed gear (one chainring, one sprocket, the chain straight), no brakes, a steep short
// rear triangle with horizontal track ends, sprint drops or pursuit extensions, and track
// wheels; the rider wears a skinsuit, a track helmet and maybe overshoes.
//
// obj.userData: update(speed m/s, cadence rpm, dt s, grade, w/kg), setKit(primary, secondary),
// setLook(look), getLook(), setTrack(equipment|null), trackKit(), posture(), force(posture|null), gesture('lookback'|'glance'), setBraking(on),
// setDetail(detail), setShadow(on), lod(camera|distance), dispose(), detail.
import * as THREE from 'three';
import { mergeGeometries } from './vendor/jsm/utils/BufferGeometryUtils.js';
import { DEFAULT_LOOK, SKIN_TONES, normalizeLook, kitLook } from './look.js';
import { bodyGeometry, hairGeometry, BONE_NAMES, BIND, B as BONE, REST, LUMBAR } from './rider-body.js';
import { drawJerseyExtra, drawHelmetDesign, applyFinish, flatColors } from './look-extras.js';   // unlockables
import { kitKey, sprocketRadius } from './track-kit.js';

const V3 = THREE.Vector3;
export const DETAILS = ['high', 'medium', 'low'];

// Bike and rider dimensions in metres, for a 1.78 m rider on a 56 cm frame. A look's body height
// scales the rider and the frame around the bottom bracket; the wheels stay 700c.
const WHEEL_R = 0.336;
const BB = new V3(0, 0.27, 0);
const REAR_AXLE = new V3(0, WHEEL_R, 0.405);
const CRANK = 0.1725;
const RING_R = 0.1, COG_R = 0.045, CHAIN_X = 0.044;

// ---------------------------------------------------------------- helpers --
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

// Two-bone IK in 3D: the middle joint (knee / elbow) bends towards `pole`.
const _d = new V3(), _p = new V3();
function ik(a, c, l1, l2, pole, out) {
  _d.subVectors(c, a);
  let d = _d.length();
  _d.divideScalar(d || 1);
  d = clamp(d, Math.abs(l1 - l2) + 1e-4, l1 + l2 - 1e-4);
  const cosA = clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1), sinA = Math.sqrt(1 - cosA * cosA);
  _p.copy(pole).addScaledVector(_d, -pole.dot(_d)).normalize();
  return out.copy(a).addScaledVector(_d, l1 * cosA).addScaledVector(_p, l1 * sinA);
}

// Point a mesh's local +Y from a to b (the geometry runs from y = 0 to y = 1), with its local +Z
// on the limb's front: the direction rotated a quarter turn forward in the side plane, or `hint`.
const _x = new V3(), _y = new V3(), _z = new V3(), _m4 = new THREE.Matrix4();
function orient(obj, a, b, gx = 1, gz = gx, hint = null, twist = 0) {
  _y.subVectors(b, a);
  const len = _y.length() || 1e-6;
  _y.divideScalar(len);
  if (hint) _z.copy(hint); else _z.set(0, -_y.z, _y.y);
  _z.addScaledVector(_y, -_z.dot(_y));
  if (_z.lengthSq() < 1e-8) _z.set(0, 0, 1).addScaledVector(_y, -_y.z);
  _z.normalize();
  if (twist) _z.applyAxisAngle(_y, twist);
  _x.crossVectors(_y, _z);
  _m4.makeBasis(_x, _y, _z);
  obj.quaternion.setFromRotationMatrix(_m4);
  obj.position.copy(a);
  obj.scale.set(gx, len, gz);
}

// Bake a placed copy of a geometry (for parts merged into one mesh per material).
const _o = new THREE.Object3D();
function placed(geo, a, b, gx = 1, gz = gx, hint = null) {
  orient(_o, a, b, gx, gz, hint);
  _o.updateMatrix();
  return geo.clone().applyMatrix4(_o.matrix);
}
function at(geo, pos, rot = null, scale = null) {
  _o.position.copy(pos);
  _o.rotation.set(0, 0, 0);
  if (rot) _o.rotation.set(rot[0], rot[1], rot[2]);
  _o.scale.set(1, 1, 1);
  if (scale) _o.scale.set(scale[0], scale[1], scale[2]);
  _o.updateMatrix();
  return geo.clone().applyMatrix4(_o.matrix);
}

// A smooth body or tube: rings of ellipses along y. rings: [t, rx, rz, oz = 0, ox = 0], with
// t in units of the shape's length; +z is the front of a limb (the back of the torso).
// The texture u goes around (or stays at `col` for an atlas column), v along.
function loft(rings, radial = 16, { col = null, uScale = 1 } = {}) {
  const pos = [], uv = [], idx = [], n = radial + 1;
  for (const [t, rx, rz, oz = 0, ox = 0] of rings) {
    for (let j = 0; j <= radial; j++) {
      const th = j / radial * Math.PI * 2;
      pos.push(ox + Math.sin(th) * rx, t, oz + Math.cos(th) * rz);
      uv.push(col ?? j / radial * uScale, clamp(t, 0, 1));
    }
  }
  for (let r = 0; r < rings.length - 1; r++)
    for (let j = 0; j < radial; j++) {
      const a = r * n + j, b = a + n;
      idx.push(a, a + 1, b, a + 1, b + 1, b);
    }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx);
  g.computeVertexNormals();
  const nm = g.attributes.normal;               // weld the normals across the u seam
  for (let r = 0; r < rings.length; r++) {
    const a = r * n, b = a + radial;
    _x.fromBufferAttribute(nm, a).add(_y.fromBufferAttribute(nm, b)).normalize();
    nm.setXYZ(a, _x.x, _x.y, _x.z); nm.setXYZ(b, _x.x, _x.y, _x.z);
  }
  return g;
}

// A tube swept along a smooth path, radius r(t) (or [rx, ry]).
function sweep(points, r, radial = 8, segs = 24, closed = false) {
  const curve = new THREE.CatmullRomCurve3(points, closed);
  const fr = curve.computeFrenetFrames(segs, closed);
  const pos = [], uv = [], idx = [], n = radial + 1, P = new V3();
  for (let i = 0; i <= segs; i++) {
    const t = i / segs;
    curve.getPointAt(t, P);
    const N = fr.normals[i % (closed ? segs : segs + 1)] || fr.normals[segs], B = fr.binormals[i % (closed ? segs : segs + 1)] || fr.binormals[segs];
    const rr = typeof r === 'function' ? r(t) : r, rx = Array.isArray(rr) ? rr[0] : rr, ry = Array.isArray(rr) ? rr[1] : rr;
    for (let j = 0; j <= radial; j++) {
      const th = j / radial * Math.PI * 2, c = Math.cos(th), s = Math.sin(th);
      pos.push(P.x + N.x * c * rx + B.x * s * ry, P.y + N.y * c * rx + B.y * s * ry, P.z + N.z * c * rx + B.z * s * ry);
      uv.push(t, j / radial);
    }
  }
  for (let i = 0; i < segs; i++)
    for (let j = 0; j < radial; j++) {
      const a = i * n + j, b = a + n;
      idx.push(a, a + 1, b, a + 1, b + 1, b);
    }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}

// a cylinder / box from y = 0 to y = 1, for placed() and orient()
const unitCyl = (rTop, rBot, radial, open = false) => new THREE.CylinderGeometry(rTop, rBot, 1, radial, 1, open).translate(0, 0.5, 0);
const unitBox = () => new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0);
const lathe = (pts, seg = 32, phi0 = 0, phiLen = Math.PI * 2) => new THREE.LatheGeometry(pts.map(([r, y]) => new THREE.Vector2(r, y)), seg, phi0, phiLen);

// Every vertex samples one texel column (atlas) or one cell (palette).
function paint(geo, u, v = null) {
  const a = geo.attributes.uv;
  for (let i = 0; i < a.count; i++) a.setXY(i, u, v ?? a.getY(i));
  return geo;
}

// Merge many geometries; all must have position, normal and uv, and an index.
function merge(list) {
  const clean = list.filter(Boolean).map(g => {
    for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k);
    if (!g.attributes.normal) g.computeVertexNormals();
    return g;
  });
  return clean.length ? mergeGeometries(clean, false) : null;
}

const GEO = new Map();     // geometry shared by every rider (never disposed)
const cached = (key, make) => { let g = GEO.get(key); if (!g) { g = make(); GEO.set(key, g); } return g; };
const shared = (m) => { m.userData.shared = true; return m; };     // used by many riders: never change in place

// The shadow on the road under a rider, for every quality (with or without the sun's shadow
// map): a soft oval with two darker spots where the tyres touch, never a hard-edged disc.
let contactShadow = null;
function contactShadowTexture() {
  if (contactShadow) return contactShadow;
  const N = 128, c = document.createElement('canvas');
  c.width = c.height = N;
  const g = c.getContext('2d');
  const blob = (x, y, r, a) => {
    const gr = g.createRadialGradient(x, y, 0, x, y, r);
    gr.addColorStop(0, `rgba(0,0,0,${a})`); gr.addColorStop(0.55, `rgba(0,0,0,${a * 0.5})`); gr.addColorStop(1, 'rgba(0,0,0,0)');
    g.fillStyle = gr; g.fillRect(0, 0, N, N);
  };
  blob(N / 2, N / 2, N / 2, 0.55);                  // the rider and bike, broad and faint
  blob(N / 2, N * 0.255, N * 0.13, 0.75);           // the tyres' contact patches
  blob(N / 2, N * 0.745, N * 0.13, 0.75);
  contactShadow = new THREE.CanvasTexture(c);
  return contactShadow;
}
const contactShadowMaterial = () => new THREE.MeshBasicMaterial({ color: 0xffffff, map: contactShadowTexture(), transparent: true,
  opacity: 0.6, depthWrite: false });

// ------------------------------------------------------------- dimensions --
function dims(look) {
  const s = clamp(look.body.height / 1.78, 0.84, 1.16);
  const g = { slim: 0.9, regular: 1, strong: 1.12 }[look.body.build] || 1;
  const sc = (x, y, z) => new V3(x * s, BB.y + (y - BB.y) * s, z * s);               // rider and frame, around the BB
  const ck = (x, y, z) => new V3(x * (0.6 + 0.4 * s), BB.y + (y - BB.y) * s, z - (s - 1) * 0.45);   // cockpit
  const headBot = new V3(0, 0.67, -0.475 - (s - 1) * 0.25);
  const headTop = new V3(0, 0.67 + 0.16 * s, headBot.z + 0.045 * s);
  const D = {
    s, g, key: `${s.toFixed(3)}`,
    headBot, headTop, steerAxis: new V3().subVectors(headTop, headBot).normalize(),
    front: new V3(0, WHEEL_R, headBot.z - 0.11),
    seatTop: sc(0, 0.81, 0.155), saddle: sc(0, 0.96, 0.2),
    stemEnd: ck(0, 0.885, -0.53), barX: 0.2 * (0.6 + 0.4 * s), ck,
    thigh: 0.45 * s, shin: 0.45 * s, upper: 0.3 * s, fore: 0.29 * s, shX: 0.18 * s,
    // where the hips, shoulders (y, z) and wrists go in each position; bow: how rounded the
    // back is (m; 0 is flat)
    postures: {
      hoods: { hip: sc(0, 1.01, 0.18), sh: sc(0, 1.3, -0.29), hand: ck(0.2, 0.955, -0.55), head: 0.45, bow: 0.004 },
      tops: { hip: sc(0, 1.01, 0.19), sh: sc(0, 1.34, -0.24), hand: ck(0.13, 0.905, -0.5), head: 0.3, bow: 0.012 },
      drops: { hip: sc(0, 1.01, 0.19), sh: sc(0, 1.23, -0.34), hand: ck(0.205, 0.8, -0.585), head: 0.65, bow: -0.008 },
      stand: { hip: sc(0, 1.06, -0.05), sh: sc(0, 1.38, -0.38), hand: ck(0.2, 0.955, -0.55), head: 0.5, bow: 0.006 },
      tuck: { hip: sc(0, 1.015, 0.23), sh: sc(0, 1.17, -0.33), hand: ck(0.205, 0.8, -0.585), head: 0.85, bow: -0.008 },
    },
  };
  D.rear = REAR_AXLE;
  const tk = look.kit;
  if (tk) {
    // The track bike: a steeper seat tube, a shorter rear triangle and a lower front; the
    // bars are sprint drops (no hoods: the tops or the drops) or pursuit extensions.
    D.ride = tk.ride; D.bars = tk.bars;
    D.rear = new V3(0, WHEEL_R, 0.385);
    D.seatTop = sc(0, 0.81, 0.137);
    D.stemEnd = ck(0, 0.85, -0.535);
    const P = D.postures;
    P.drops = { hip: sc(0, 1.01, 0.19), sh: sc(0, 1.2, -0.35), hand: ck(0.205, 0.765, -0.59), head: 0.72, bow: -0.008 };
    P.tops = { hip: sc(0, 1.01, 0.19), sh: sc(0, 1.31, -0.25), hand: ck(0.12, 0.872, -0.505), head: 0.32, bow: 0.012 };
    P.stand = { hip: sc(0, 1.06, -0.05), sh: sc(0, 1.33, -0.4), head: 0.55, bow: 0.006,
      hand: tk.bars === 'pursuit' ? ck(0.19, 0.866, -0.655) : ck(0.205, 0.765, -0.59) };      // the base bar's wings, or the drops
    // on the extensions: forearms on the pads, hands together in front, the back flat
    P.aero = { hip: sc(0, 1.02, 0.15), sh: sc(0, 1.19, -0.36), hand: ck(0.05, 0.945, -0.765), head: 0.95, bow: -0.012 };
  }
  // the same back length in every position (the shoulders move along the line from the hips)
  for (const p of Object.values(D.postures)) p.sh.sub(p.hip).setLength(0.545 * s).add(p.hip);
  return D;
}

// ------------------------------------------------------------------ motion --
// Where every joint is, from speed, cadence, grade and w/kg. Shared by every detail level.
const POSTURE_NAMES = ['hoods', 'tops', 'drops', 'stand', 'tuck', 'aero'];
function joint() { return new V3(); }

// lean a point about the line where the tyres touch the road
function rz(v, a) { const c = Math.cos(a), sn = Math.sin(a), x = v.x, y = v.y; v.x = x * c - y * sn; v.y = x * sn + y * c; return v; }

class Motion {
  constructor(D) {
    this.D = D;
    this.crank = 0.3; this.wheelA = 0; this.sway = 0; this.breath = Math.random() * 6; this.t = Math.random() * 100;
    this.posture = 'hoods'; this.held = 0; this.standW = 0; this.tuckW = 0; this.forced = null;
    this.braking = false;     // braking for a bend (the ride's speed is being held down)
    this.climbClock = Math.random() * 30;     // riders on the same climb don't all stand at once
    this.yaw = 0; this.yawTarget = 0; this.twist = 0; this.gHold = 0; this.gTimer = 4 + Math.random() * 8;
    this.cur = { hip: new V3(), sh: new V3(), hand: new V3(), head: 0.35, bow: 0 };
    this.reset();
    if (D.ride) this.setDims(D);
    const leg = () => ({ hip: joint(), knee: joint(), ankle: joint(), pedal: joint(), pitch: 0, load: 0 });
    const arm = () => ({ sh: joint(), el: joint(), wrist: joint(), tip: joint() });
    this.pose = { legs: [leg(), leg()], arms: [arm(), arm()], hip: joint(), lumbar: joint(), top: joint(), shoulder: joint(), neck: joint(), head: joint(),
      headRot: new THREE.Euler(0, 0, 0, 'YXZ'), twist: 0, chest: 1, crank: 0, wheelA: 0, roll: 0, bodyRoll: 0, steer: 0, pony: 0 };
  }
  reset() {
    const P = this.D.postures.hoods;
    this.cur.hip.copy(P.hip); this.cur.sh.copy(P.sh); this.cur.hand.copy(P.hand); this.cur.head = P.head; this.cur.bow = P.bow;
  }
  setDims(D) {
    this.D = D;
    // no hoods on a track bike, and no aero bars on the road
    if (!D.postures[this.posture] || (D.ride && (this.posture === 'hoods' || this.posture === 'tuck')))
      this.posture = D.ride === 'aero' ? 'aero' : D.ride === 'sprint' ? 'drops' : D.ride ? 'tops' : 'hoods';
    const p = this.D.postures[this.posture]; this.cur.hip.copy(p.hip); this.cur.sh.copy(p.sh); this.cur.hand.copy(p.hand); }
  force(p) { this.forced = POSTURE_NAMES.includes(p) ? p : null; }
  gesture(g) {
    if (g === 'lookback') { this.yawTarget = Math.random() < 0.5 ? 1.25 : -1.25; this.gHold = 1.6; }
    else if (g === 'glance') { this.yawTarget = (Math.random() < 0.5 ? 1 : -1) * 0.4; this.gHold = 1.2; }
  }

  // Seated on the hoods is the default; riders stand on steep pitches (in turns, as on a long
  // climb) and to sprint, sit up with hands on the tops on steady climbs, go to the drops when
  // riding hard and fast, and tuck with level pedals on fast descents. Braking for a bend, the
  // hands go to the drops, on the levers, at once.
  choose(speed, cadence, grade, wkg, dt) {
    this.held += dt;
    const pedalling = cadence > 15;
    let want;
    if (!pedalling) want = speed > (this.posture === 'tuck' ? 9.5 : 12.5) ? 'tuck' : 'hoods';
    else if (wkg > 8.5 && cadence > 60) want = 'stand';                       // sprinting
    else if (grade > 0.06 && cadence < 85) {
      this.climbClock += dt;
      const cycle = grade > 0.1 ? 28 : 55, up = grade > 0.1 ? 9 : 7;
      want = this.climbClock % cycle < up ? 'stand' : (wkg < 4.5 ? 'tops' : 'hoods');
    } else if (speed > 11 && wkg > 3) want = 'drops';
    else want = 'hoods';
    const braking = this.braking && speed > 3;
    if (braking) want = 'drops';
    // On the track bike: no hoods and no freewheel. On the extensions in the pursuits, the kilo
    // and the hour (out of the saddle for a standing start), in the drops to sprint, and behind
    // the derny in the drops when it's fast, on the tops when it isn't.
    const ride = this.D.ride;
    if (ride) {
      const sprint = wkg > 8.5 && cadence > 60;
      if (ride === 'aero') want = wkg > 7 && speed < 8 && cadence > 20 ? 'stand' : 'aero';
      else if (sprint) want = 'stand';
      else if (ride === 'sprint') want = 'drops';
      else want = speed > 11 && wkg > 3 ? 'drops' : 'tops';
    }
    if (this.forced && this.D.postures[this.forced]) want = this.forced;
    // hold a position at least a couple of seconds, so it doesn't flicker between two
    if (want !== this.posture && (this.held > 2 || this.forced || braking || want === 'tuck' || this.posture === 'tuck')) { this.posture = want; this.held = 0; }
  }

  // Head turns: a glance to the side now and then; freewheeling, sometimes a look back.
  look(speed, cadence, dt) {
    if (this.gHold > 0) {
      this.gHold -= dt;
      if (this.gHold <= 0) this.yawTarget = 0;
    } else if (dt) {
      this.gTimer -= dt;
      if (this.gTimer <= 0) {
        const coasting = cadence < 5 && speed > 2 && this.posture !== 'tuck';
        if (coasting && Math.random() < 0.6) { this.yawTarget = Math.random() < 0.5 ? 1.25 : -1.25; this.gHold = 1.1 + Math.random() * 0.6; }
        else if (this.posture !== 'tuck' && speed > 0.5) { this.yawTarget = (Math.random() < 0.5 ? 1 : -1) * (0.2 + Math.random() * 0.3); this.gHold = 0.6 + Math.random() * 1.2; }
        this.gTimer = coasting ? 3 + Math.random() * 6 : 6 + Math.random() * 10;
      }
    }
    if (this.posture === 'tuck' || this.posture === 'stand') this.yawTarget *= 0.5;
    const k = dt ? Math.min(1, dt * 4.5) : 1;
    this.yaw += (this.yawTarget - this.yaw) * k;
    this.twist += ((Math.abs(this.yaw) > 0.7 ? Math.sign(this.yaw) * 0.22 : 0) - this.twist) * k;
  }

  step(speed, cadence, dt, grade = 0, wkg = 3) {
    const D = this.D, s = D.s, O = this.pose;
    speed = speed || 0; cadence = cadence || 0; grade = grade || 0; wkg = wkg || 0; dt = dt || 0;
    this.t += dt;
    this.wheelA -= speed * dt / WHEEL_R;
    this.choose(speed, cadence, grade, wkg, dt);
    this.look(speed, cadence, dt);
    if (cadence > 5) this.crank += cadence / 60 * Math.PI * 2 * dt;
    else if (dt) {
      // freewheeling: bring the pedals level (right or left foot forward, whichever is nearer)
      const level = Math.round((this.crank - Math.PI / 2) / Math.PI) * Math.PI + Math.PI / 2;
      this.crank += (level - this.crank) * Math.min(1, dt * 2.5);
    }
    const crank = this.crank, effort = Math.min(1, cadence / 90);
    this.sway += ((cadence > 5 ? 1 : 0) - this.sway) * Math.min(1, dt * 2);
    const sway = this.sway;
    const P = D.postures[this.posture], k = dt ? 1 - Math.exp(-dt * 3.5) : 1;
    this.cur.hip.lerp(P.hip, k); this.cur.sh.lerp(P.sh, k); this.cur.hand.lerp(P.hand, k);
    this.cur.head += (P.head - this.cur.head) * k;
    this.cur.bow += (P.bow - this.cur.bow) * k;
    this.standW += ((this.posture === 'stand' ? 1 : 0) - this.standW) * k;
    this.tuckW += ((this.posture === 'tuck' ? 1 : 0) - this.tuckW) * k;
    const standW = this.standW, tuckW = this.tuckW;

    // The bike rocks under the pedal stroke: a little seated, side to side out of the saddle
    // (with the bars steering against it), while the body stays over it. Hard efforts seated
    // rock the shoulders too.
    const power = smooth(3.5, 9, wkg) * sway * (1 - standW);
    const roll = -Math.sin(crank) * sway * (0.022 * effort * effort * (1 - standW) + 0.11 * standW);
    const rockAmp = 0.035 * sway * effort * (1 - standW) + 0.04 * power;
    const rock = Math.sin(crank) * rockAmp;
    const bodyRoll = roll * (0.5 + 0.5 * standW) - Math.sin(crank) * 0.05 * power;
    const counter = -roll * standW;
    O.roll = roll; O.bodyRoll = bodyRoll;
    O.steer = -roll * 0.35 * standW + Math.sin(this.t * 0.9) * 0.006 * Math.min(1, speed / 3);
    O.crank = crank; O.wheelA = this.wheelA;
    this.breath += dt * (1.6 + 2.2 * effort + 1.2 * power);       // breathing quickens with effort
    O.chest = 1 + Math.sin(this.breath) * 0.018 * (0.3 + effort);
    O.twist = this.twist;

    // body: pelvis, torso top, shoulders, neck, head (rotated with the body's lean)
    const hx = counter * 0.9 + Math.sin(crank) * 0.035 * standW;    // standing, the hips move over the pushing leg
    const hy = this.cur.hip.y - Math.abs(Math.sin(crank)) * 0.02 * standW, hz = this.cur.hip.z;
    const sx = counter * 1.3 + rock * 0.5, sy = this.cur.sh.y + Math.abs(Math.cos(crank)) * (0.006 + 0.025 * standW) * sway, sz = this.cur.sh.z;
    O.hip.set(hx, hy, hz);
    O.shoulder.set(sx, sy, sz);
    _y.subVectors(O.shoulder, O.hip).normalize();
    O.top.copy(O.shoulder).addScaledVector(_y, 0.075 * s);
    // the small of the back: on the line from the hips to the neck, pushed out when the back rounds
    O.lumbar.lerpVectors(O.hip, O.top, LUMBAR).addScaledVector(_x.set(0, -_y.z, _y.y).normalize(), this.cur.bow * s);
    const bob = -Math.abs(Math.cos(crank)) * (0.004 * effort + 0.008 * power + 0.01 * standW) * sway;    // the head nods with the stroke
    O.neck.copy(O.shoulder).add(_x.set(rock, (0.068 - 0.02 * tuckW) * s + bob, (-0.105 - 0.02 * tuckW) * s));
    O.head.copy(O.neck).add(_x.set(0, 0.07 * s, -0.05 * s));
    for (const v of [O.hip, O.lumbar, O.top, O.shoulder, O.neck, O.head]) rz(v, bodyRoll);
    // the flatter the back, the further the head tips back to look up the road; it stays
    // level while the shoulders rock
    O.headRot.set(0.35 - (this.cur.head - 0.35) * 0.6 - Math.abs(this.yaw) * 0.12, this.yaw, rock * 2 - bodyRoll * 0.7);
    O.pony = Math.sin(crank * 2) * 0.08 * sway + Math.sin(this.t * 1.7) * 0.03;

    // legs: hip -> knee -> ankle, the cleat on the pedal; the foot drops its heel through the
    // push and points the toe through the bottom and back up
    for (let i = 0; i < 2; i++) {
      const L = O.legs[i], side = i ? 1 : -1;
      const a = crank + (side > 0 ? 0 : Math.PI);
      L.pedal.set(side * 0.11, BB.y + Math.cos(a) * CRANK, BB.z - Math.sin(a) * CRANK);
      L.load = Math.max(0, Math.sin(a + 0.3)) * sway * (0.4 + 0.6 * effort);   // the push, for the muscles
      L.pitch = -0.12 + sway * (-0.06 + 0.18 * Math.sin(a + 0.3)) + standW * 0.06 * Math.sin(a);
      const c = Math.cos(L.pitch), sn = Math.sin(L.pitch), ay = 0.085 * s, az = 0.105 * s;
      L.ankle.set(side * 0.1, L.pedal.y + ay * c - az * sn, L.pedal.z + ay * sn + az * c);
      rz(L.pedal, roll); rz(L.ankle, roll);
      L.hip.set(hx + side * 0.09 * s, hy - 0.02 * s, hz);     // out to the side of the pelvis, then leaned
      rz(L.hip, bodyRoll);
      ik(L.hip, L.ankle, D.thigh, D.shin, _p.set(side * (0.12 + 0.05 * Math.sin(a)), 0.1, -1), L.knee);   // knees track in a little at the top
    }

    // arms: shoulder -> elbow -> wrist, the hands on the bars (which steer and roll with the bike)
    for (let i = 0; i < 2; i++) {
      const A = O.arms[i], side = i ? 1 : -1;
      A.sh.set(side * D.shX + sx, sy - 0.03 * s + side * Math.sin(crank) * (0.006 * effort + 0.012 * power) * sway, sz - 0.005 * s + side * this.twist * 0.1);
      rz(A.sh, bodyRoll);
      A.wrist.set(side * this.cur.hand.x, this.cur.hand.y, this.cur.hand.z);
      if (O.steer) A.wrist.sub(D.headTop).applyAxisAngle(D.steerAxis, O.steer).add(D.headTop);
      rz(A.wrist, roll);
      ik(A.sh, A.wrist, D.upper, D.fore, _p.set(side * 0.6, -1, 0.35), A.el);
      _x.subVectors(A.wrist, A.el).normalize();
      A.tip.copy(_x).add(_y.set(0, -0.4, -0.5)).normalize().multiplyScalar(0.095 * s).add(A.wrist);
    }
  }
}

// --------------------------------------------------------------- textures --
let ENV = null;   // a small sky/ground gradient for reflections on glossy parts
function envMap() {
  if (ENV) return ENV;
  const c = document.createElement('canvas'); c.width = 64; c.height = 32;
  const g = c.getContext('2d'), gr = g.createLinearGradient(0, 0, 0, 32);
  gr.addColorStop(0, '#6f9fd8'); gr.addColorStop(0.45, '#cfe0f0'); gr.addColorStop(0.5, '#9a9488'); gr.addColorStop(1, '#3d362c');
  g.fillStyle = gr; g.fillRect(0, 0, 64, 32);
  ENV = new THREE.CanvasTexture(c);
  ENV.mapping = THREE.EquirectangularReflectionMapping;
  ENV.colorSpace = THREE.SRGBColorSpace;
  return ENV;
}

function stripTexture(key, w, h, draw) {
  return cached('tex:' + key, () => {
    const c = document.createElement('canvas'); c.width = w; c.height = h;
    draw(c.getContext('2d'), w, h);
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  });
}
// tyre: tread in the middle of v, sidewalls with a thin label band either side
const tyreTexture = () => stripTexture('tyre', 4, 64, (g, w, h) => {
  g.fillStyle = '#2c2a28'; g.fillRect(0, 0, w, h);
  g.fillStyle = '#121212'; g.fillRect(0, h * 0.34, w, h * 0.32);
  g.fillStyle = '#5a5650'; g.fillRect(0, h * 0.2, w, 2); g.fillRect(0, h * 0.8 - 2, w, 2);
});
const chainImage = () => stripTexture('chain', 16, 4, (g) => {
  g.fillStyle = '#3a3c40'; g.fillRect(0, 0, 16, 4);
  g.fillStyle = '#b9bdc2'; g.fillRect(0, 0, 3, 4); g.fillRect(8, 0, 3, 4);
});

const lum = (hex) => { const n = parseInt(hex.slice(1), 16); return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255; };
const near = (a, b) => Math.abs(lum(a) - lum(b)) < 0.25;

// The body atlas: the jersey artwork on the left half (around the torso: u = 0 the back,
// 0.125 the right side, 0.25 the chest, v from the hips up to the collar), one column per limb on
// the right half (v along the limb).
const AW = 512, AH = 256, JW = 256;
const COL = { thigh: 0, shin: 1, upper: 2, fore: 3, hand: 4, skin: 5, shorts: 6, jersey: 7 };
const colU = (c) => (JW + 32 * c + 16) / AW;
const SOCK_TOP = { low: 0.86, mid: 0.68, high: 0.5 };
const SHORTS_BLACK = '#141519';
const GLOVE = '#1f2125';

// A skinsuit (track kit): the jersey's design from the collar down over the hips, no hem,
// no pockets and no shorts line.
const suitOf = (L) => (L.kit ? L.kit.suit : null);
function drawJersey(g, L, W, H) {
  const [c1, c2, c3] = L.jersey.colors, pat = L.jersey.pattern, suit = suitOf(L);
  const Y = (t) => (1 - t) * H, HEM = suit ? 0 : 0.2;
  const shorts = suit || L.shorts === 'matched' ? c1 : SHORTS_BLACK;
  g.fillStyle = c1; g.fillRect(0, 0, W, Y(HEM));
  const poly = (pts, dx = 0) => { g.beginPath(); pts.forEach(([x, y], i) => (i ? g.lineTo(x + dx, y) : g.moveTo(x + dx, y))); g.closePath(); g.fill(); };
  if (pat === 'panels') {
    g.fillStyle = c2; g.fillRect(0.17 * W, 0, 0.16 * W, Y(HEM)); g.fillRect(0.67 * W, 0, 0.16 * W, Y(HEM));
    g.fillStyle = c3; g.fillRect(0.33 * W, Y(0.66), 0.34 * W, 0.045 * H);
  } else if (pat === 'hoops') {
    for (let t = 0.26, i = 0; t < 0.95; t += 0.12, i++) {
      g.fillStyle = c2; g.fillRect(0, Y(t + 0.06), W, 0.06 * H);
      g.fillStyle = c3; g.fillRect(0, Y(t + 0.06) - 2, W, 2);
    }
  } else if (pat === 'sash') {
    for (const dx of [-W, 0, W]) {
      g.fillStyle = c2;
      poly([[0.56 * W, 0], [0.72 * W, 0], [0.4 * W, Y(HEM)], [0.24 * W, Y(HEM)]], dx);       // front: left shoulder to right hip
      poly([[0.78 * W, 0], [0.94 * W, 0], [1.26 * W, Y(HEM)], [1.1 * W, Y(HEM)]], dx);       // back
      g.fillStyle = c3;
      poly([[0.72 * W, 0], [0.74 * W, 0], [0.42 * W, Y(HEM)], [0.4 * W, Y(HEM)]], dx);
      poly([[0.94 * W, 0], [0.96 * W, 0], [1.28 * W, Y(HEM)], [1.26 * W, Y(HEM)]], dx);
    }
  } else if (pat === 'chevron') {
    const vee = (cx, w, colour, th) => {
      g.fillStyle = colour;
      poly([[cx - w, Y(0.97)], [cx, Y(0.6)], [cx + w, Y(0.97)], [cx + w, Y(0.97) + th], [cx, Y(0.6) + th], [cx - w, Y(0.97) + th]]);
    };
    for (const cx of [0, W / 2, W]) { vee(cx, 0.24 * W, c2, 0.16 * H); vee(cx, 0.24 * W, c3, 0.025 * H); }
  } else if (pat === 'gradient') {
    const gr = g.createLinearGradient(0, 0, 0, Y(HEM));
    gr.addColorStop(0, c2); gr.addColorStop(1, c1);
    g.fillStyle = gr; g.fillRect(0, 0, W, Y(HEM));
    g.fillStyle = c3; g.fillRect(0, Y(0.62), W, 0.02 * H);
  } else drawJerseyExtra(g, pat, [c1, c2, c3], W, Y(HEM), H);
  g.fillStyle = c2; g.fillRect(0, 0, W, 0.035 * H);                             // collar
  g.fillStyle = 'rgba(0,0,0,0.4)'; g.fillRect(W / 2 - 1, Y(0.98), 2, Y(suit ? 0.62 : 0.42) - Y(0.98));   // zip
  if (!suit) {
    g.fillStyle = 'rgba(0,0,0,0.16)';                                            // back pockets
    g.fillRect(0, Y(0.36), 0.1 * W, Y(HEM) - Y(0.36)); g.fillRect(0.9 * W, Y(0.36), 0.1 * W, Y(HEM) - Y(0.36));
    g.fillStyle = 'rgba(0,0,0,0.3)';
    for (const u of [0.9, 0.967, 0.033]) g.fillRect(u * W - 1, Y(0.36), 2, Y(HEM) - Y(0.36));
    g.fillRect(0, Y(0.36), 0.1 * W, 2); g.fillRect(0.9 * W, Y(0.36), 0.1 * W, 2);
  }
  // number and name on the back (the back centre is at both edges: draw both halves)
  const ink = near(c3, c1) ? (lum(c1) > 0.55 ? '#111111' : '#ffffff') : c3;
  if (L.jersey.number > 0) {
    g.font = `bold ${Math.round(0.15 * H)}px system-ui, sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
    for (const x of [0, W]) {
      g.fillStyle = lum(ink) > 0.5 ? '#ffffff' : '#111111'; g.fillRect(x - 0.11 * W, Y(0.72), 0.22 * W, 0.18 * H);
      g.fillStyle = lum(ink) > 0.5 ? '#111111' : '#ffffff'; g.fillText(String(L.jersey.number), x, Y(0.63));
    }
  }
  if (L.jersey.name) {
    g.font = `bold ${Math.round(0.065 * H)}px system-ui, sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillStyle = ink;
    for (const x of [0, W]) g.fillText(L.jersey.name, x, Y(0.81));
  }
  if (suit) return;                                                              // one piece: no hem
  // hem and shorts
  g.fillStyle = 'rgba(0,0,0,0.3)'; g.fillRect(0, Y(HEM) - 2, W, 2);
  g.fillStyle = shorts; g.fillRect(0, Y(HEM), W, H - Y(HEM));
  if (L.shorts !== 'black') { g.fillStyle = c2; g.fillRect(0.23 * W, Y(HEM), 0.04 * W, H); g.fillRect(0.73 * W, Y(HEM), 0.04 * W, H); }
}

// Draws the colour atlas, or (sheen = true) the matching sheen mask: fabric white, skin black.
function drawAtlas(c, L, sheen = false) {
  const g = c.getContext('2d');
  const [c1, c2] = L.jersey.colors, skin = SKIN_TONES[L.skin], suit = suitOf(L);
  const shorts = suit || L.shorts === 'matched' ? c1 : SHORTS_BLACK, grip = suit ? c1 : L.shorts === 'black' ? '#2a2c33' : c2;
  if (sheen) { g.fillStyle = '#ffffff'; g.fillRect(0, 0, JW, AH); } else drawJersey(g, L, JW, AH);
  const sock = SOCK_TOP[L.socks.height], sleeve = L.jersey.pattern === 'gradient' ? c2 : c1;
  const over = L.kit && L.kit.overshoeColor;          // overshoes come up over the ankle
  const cols = {
    thigh: [[0, 0.8, shorts, 1], [0.8, 0.87, grip, 1], [0.87, 1.01, skin, 0]],
    shin: [[0, sock, skin, 0], [sock, over ? 0.9 : 1.01, L.socks.color, 1], ...(over ? [[0.9, 1.01, over, 1]] : [])],
    upper: suit === 'long' ? [[0, 1.01, sleeve, 1]] : [[0, 0.655, sleeve, 1], [0.655, 0.703, c2, 1], [0.703, 1.01, skin, 0]],
    fore: suit === 'long' ? [[0, 0.83, sleeve, 1], [0.83, 0.86, c2, 1], [0.86, 0.9, skin, 0], [0.9, 1.01, GLOVE, 1]] : [[0, 0.9, skin, 0], [0.9, 1.01, GLOVE, 1]],
    hand: [[0, 1.01, GLOVE, 1]],
    skin: [[0, 1.01, skin, 0]],
    shorts: [[0, 1.01, shorts, 1]],
    jersey: [[0, 1.01, c1, 1]],
  };
  for (const [name, segs] of Object.entries(cols)) {
    const x = JW + 32 * COL[name];
    for (const [t0, t1, colour, fabric] of segs) {
      g.fillStyle = sheen ? (fabric ? '#ffffff' : '#000000') : colour;
      g.fillRect(x, Math.floor((1 - t1) * AH), 32, Math.ceil((t1 - t0) * AH) + 1);
    }
  }
}

// Roughness for the body atlas (green channel): fabric matte, skin a little smoother and uneven.
function roughness(c, L) {
  drawAtlas(c, L, true);
  const g = c.getContext('2d'), im = g.getImageData(0, 0, c.width, c.height), d = im.data;
  let n = 7;
  for (let i = 0; i < d.length; i += 4) { n = (n * 1103515245 + 12345) & 0x7fffffff; d[i] = d[i + 1] = d[i + 2] = d[i + 1] > 127 ? 168 : 108 + (n % 28); }
  g.putImageData(im, 0, 0);
}
// The sheen mask, with a warm sheen on the skin: light seems to glow through at the edges.
function warmSheen(c) {
  const g = c.getContext('2d'), im = g.getImageData(0, 0, c.width, c.height), d = im.data;
  for (let i = 0; i < d.length; i += 4) if (d[i + 1] < 128) { d[i] = 120; d[i + 1] = 42; d[i + 2] = 26; }
  g.putImageData(im, 0, 0);
}
// Fabric relief on the body atlas (a normal map, the same for every look): folds over the
// stomach, the small of the back and the sleeves, seams down the sides of the jersey and the
// shorts, the edges of the leg and sleeve grippers and the jersey hem.
function fabricNormals() {
  return cached('tex:fabricNormals', () => {
    const c = document.createElement('canvas'); c.width = AW; c.height = AH;
    const g = c.getContext('2d'), im = g.createImageData(AW, AH), d = im.data;
    const N = new Float32Array(AW * AH * 2);             // the slope (dx, dy) of a height field
    const add = (x, y, dx, dy) => { if (x >= 0 && x < AW && y >= 0 && y < AH) { N[(y * AW + x) * 2] += dx; N[(y * AW + x) * 2 + 1] += dy; } };
    for (let y = 0; y < AH; y++) {
      const v = 1 - y / AH;
      for (let x = 0; x < AW; x++) {
        if (x < JW) {
          const f = x / JW;                               // round the torso: 0 the back, 0.5 the chest
          const front = Math.exp(-(((f - 0.5) / 0.17) ** 2)), back = Math.exp(-((Math.min(f, 1 - f) / 0.12) ** 2));
          const belly = front * smooth(0.2, 0.26, v) * smooth(0.5, 0.36, v), lumbar = back * smooth(0.2, 0.23, v) * smooth(0.36, 0.28, v);
          const w = Math.sin((v * 34 + Math.sin(f * 40) * 0.35) * Math.PI * 2);
          add(x, y, 0, (belly * 0.55 + lumbar * 0.4) * w);
          const seam = Math.exp(-((((f % 0.5) - 0.25) / 0.006) ** 2));       // side seams
          add(x, y, seam * 0.6 * Math.sign((f % 0.5) - 0.25), 0);
          add(x, y, 0, 0.7 * (Math.exp(-(((v - 0.2) / 0.006) ** 2)) * -1 + Math.exp(-(((v - 0.212) / 0.006) ** 2))));   // hem
        } else {
          const col = Math.floor((x - JW) / 32), f = clamp(((x - JW) % 32 - 3) / 26, 0, 1);
          const edge = (v0) => -Math.exp(-(((v - v0 + 0.006) / 0.005) ** 2)) + Math.exp(-(((v - v0 - 0.006) / 0.005) ** 2));
          if (col === COL.thigh) {
            const seam = Math.exp(-((((f % 0.5) - 0.25) / 0.02) ** 2));       // in- and outseam
            add(x, y, seam * 0.6 * Math.sign((f % 0.5) - 0.25) * (v < 0.8 ? 1 : 0), 0.6 * (edge(0.8) - edge(0.87)));
          } else if (col === COL.upper) {
            const inner = Math.exp(-((Math.min(f, 1 - f) / 0.2) ** 2)), w = Math.sin((v * 16 + Math.sin(f * 9) * 0.6 + Math.sin(v * 23) * 0.4) * Math.PI * 2) * smooth(0.3, 0.45, v) * smooth(0.64, 0.52, v) * 0.3 * inner;   // creases inside the elbow
            add(x, y, 0, w + 0.6 * (edge(0.655) - edge(0.703)));
          }
        }
      }
    }
    for (let i = 0; i < AW * AH; i++) {
      const nx = -N[i * 2], ny = N[i * 2 + 1], l = Math.hypot(nx, ny, 1);
      d[i * 4] = 128 + 127 * nx / l; d[i * 4 + 1] = 128 + 127 * ny / l; d[i * 4 + 2] = 128 + 127 / l; d[i * 4 + 3] = 255;
    }
    g.putImageData(im, 0, 0);
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.NoColorSpace; t.anisotropy = 4;
    return t;
  });
}

function canvasTex(w, h) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

// helmet shell: u around (0.5 = the crown), v front to back
function drawHelmet(c, L) {
  const g = c.getContext('2d'), w = c.width, h = c.height;
  g.fillStyle = L.helmet.color; g.fillRect(0, 0, w, h);
  g.fillStyle = L.jersey.colors[1];
  g.fillRect(0, 0, w * 0.1, h); g.fillRect(w * 0.9, 0, w * 0.1, h);          // a stripe round the rim
  drawHelmetDesign(g, L, w, h);
  g.fillStyle = '#1b1d22';
  if (L.helmet.shape === 'road') {
    for (const [u, v0, v1] of [[0.5, 0.18, 0.62], [0.41, 0.2, 0.58], [0.59, 0.2, 0.58], [0.32, 0.26, 0.55], [0.68, 0.26, 0.55], [0.5, 0.7, 0.86], [0.4, 0.68, 0.82], [0.6, 0.68, 0.82]]) {
      g.beginPath(); g.ellipse(u * w, (v0 + v1) / 2 * h, w * 0.022, (v1 - v0) / 2 * h, 0, 0, Math.PI * 2); g.fill();
    }
  } else {
    for (const u of [0.44, 0.56]) { g.beginPath(); g.ellipse(u * w, 0.1 * h, w * 0.02, 0.05 * h, 0, 0, Math.PI * 2); g.fill(); }
  }
}

// shoe: u around (0 = top, 0.5 = sole), v heel to toe
function drawShoe(c, L) {
  const g = c.getContext('2d'), w = c.width, h = c.height;
  const over = L.kit && L.kit.overshoeColor;
  if (over) {                     // a smooth overshoe over the whole shoe, the cleat and sole showing
    g.fillStyle = over; g.fillRect(0, 0, w, h);
    g.fillStyle = '#16171a'; g.fillRect(w * 0.42, 0, w * 0.16, h);
    return;
  }
  g.fillStyle = L.shoes; g.fillRect(0, 0, w, h);
  g.fillStyle = '#16171a'; g.fillRect(w * 0.34, 0, w * 0.32, h);
  g.fillStyle = lum(L.shoes) > 0.5 ? '#2a2c31' : '#d8d8d8';
  for (const v of [0.42, 0.6]) { g.fillRect(0, (1 - v) * h, w * 0.2, 3); g.fillRect(w * 0.8, (1 - v) * h, w * 0.2, 3); }
  g.beginPath(); g.arc(w * 0.12, (1 - 0.3) * h, 4, 0, Math.PI * 2); g.fill();    // dial
}

const LENS = {
  dark: { color: 0x0b0d12, metalness: 0.7, roughness: 0.08 },
  mirror: { color: 0x2f6bd6, metalness: 1, roughness: 0.05 },
  gold: { color: 0xd39a2c, metalness: 1, roughness: 0.08 },
  clear: { color: 0xd8e4f0, metalness: 0, roughness: 0.05, transparent: true, opacity: 0.35 },
};

// --------------------------------------------------------------- geometry --
// the shoe, heel to toe (the body's cross-sections are in rider-body.js)
const RINGS = {
  shoe: [[-0.178, 0.006, 0.01, 0.05], [-0.172, 0.03, 0.038, 0.05], [-0.14, 0.037, 0.048, 0.054], [-0.08, 0.041, 0.044, 0.05], [-0.02, 0.045, 0.036, 0.044],
    [0.04, 0.044, 0.028, 0.037], [0.08, 0.036, 0.021, 0.031], [0.1, 0.022, 0.014, 0.028], [0.108, 0.004, 0.004, 0.028]],
};

// The body is one skinned mesh (rider-body.js); the shoes are separate (their own texture).
// Its regions map onto the atlas: the jersey artwork round the torso, a column per limb.
const ATLAS_UV = {
  uv: (region, v, f) => (region === 'jersey' ? [f * JW / AW, v] : [(JW + 32 * COL[region] + 3 + 26 * f) / AW, v]),
  key: (region) => region,
};
function bodyGeos(detail) {
  return cached('body:' + detail, () => {
    const hi = detail === 'high';
    const shoe = loft(RINGS.shoe, hi ? 16 : 10);
    shoe.rotateX(-Math.PI / 2); shoe.translate(0, -0.003, 0);
    return {
      body: bodyGeometry(detail, ATLAS_UV),
      hair: hairGeometry(detail), shoe,
    };
  });
}

// helmet shells: lathe profiles swept round the long axis (front -z to back +z), open below
function helmetGeo(shape, detail) {
  return cached(`helmet:${shape}:${detail}`, () => {
    const prof = shape === 'tt'          // the track's time-trial helmet: a long tail down the back
      ? [[0.006, -0.126], [0.062, -0.117], [0.1, -0.088], [0.12, -0.045], [0.126, 0.0], [0.121, 0.05], [0.11, 0.1], [0.094, 0.15],
        [0.076, 0.2], [0.057, 0.25], [0.038, 0.295], [0.019, 0.335], [0.004, 0.355]]
      : shape === 'aero'
      ? [[0.006, -0.124], [0.06, -0.118], [0.098, -0.09], [0.118, -0.045], [0.124, 0.005], [0.118, 0.055], [0.104, 0.105], [0.084, 0.155], [0.058, 0.2], [0.032, 0.24], [0.004, 0.258]]
      : [[0.006, -0.126], [0.065, -0.115], [0.1, -0.082], [0.12, -0.04], [0.126, 0.0], [0.123, 0.04], [0.113, 0.08], [0.092, 0.112], [0.062, 0.132], [0.03, 0.142], [0.004, 0.144]];
    const span = shape === 'tt' ? 4.1 : shape === 'aero' ? 3.9 : 3.6;
    const g = lathe(prof, detail === 'high' ? 32 : 18, Math.PI - span / 2, span);
    g.rotateX(Math.PI / 2);   // lathe axis -> z (front at -z), its phi = pi at the crown
    if (shape === 'tt') {     // the tail follows the line of the back, down from the crown
      const p = g.attributes.position;
      for (let i = 0; i < p.count; i++) { const z = p.getZ(i); if (z > 0.04) p.setY(i, p.getY(i) - (z - 0.04) ** 1.4 * 0.55); }
      g.computeVertexNormals();
    }
    // lathe u runs round the axis; v along the profile, front to back
    return g;
  });
}

function glassesGeo() {
  return cached('glasses', () => {
    const g = new THREE.CylinderGeometry(0.103, 0.1, 0.034, 20, 1, true, Math.PI - 1.15, 2.3);
    g.scale(0.97, 1, 1.02);
    return g;
  });
}

// the visor of the track's aero helmet: a wide lens wrapped round the front, under its brim
function visorGeo() {
  return cached('visor', () => {
    const g = new THREE.CylinderGeometry(0.128, 0.118, 0.078, 24, 1, true, Math.PI - 1.35, 2.7);
    g.scale(1, 1, 1.04); g.translate(0, -0.012, 0.004);
    return g;
  });
}

function ponytailGeo() {
  return cached('ponytail', () => {
    // out from under the back of the helmet and back over the collar: the head is tipped up to
    // look along the road and the back is close below, so in head space it goes back and up
    const g = sweep([new V3(0, -0.022, 0.088), new V3(0, -0.016, 0.13), new V3(0, -0.006, 0.17), new V3(0, -0.002, 0.21), new V3(0, -0.006, 0.245)],
      (t) => [0.024 * (1 - t * 0.55) * (0.75 + 0.25 * Math.sin(Math.min(1, t * 4) * Math.PI / 2)), 0.018 * (1 - t * 0.5)], 8, 12);
    const tie = new THREE.TorusGeometry(0.017, 0.006, 6, 12); tie.rotateX(1.75); tie.translate(0, -0.019, 0.11);
    return merge([g, tie]);
  });
}

// ----- the bike
// Built once per (size, wheels, detail) and shared; each part list is merged per material.
// kind: shallow | deep | disc | ultradeep (road), trispoke | box (track: no brake rotor)
function wheelParts(kind, rear, hi, track = false) {
  const P = [];
  const seg = hi ? 64 : 36;
  // tyre: a round section, open where it sits in the rim
  const tp = [];
  for (let i = 0; i <= 14; i++) { const a = -2.3 + i / 14 * 4.6; tp.push([WHEEL_R - 0.0135 + Math.cos(a) * 0.0135, Math.sin(a) * 0.0128]); }
  P.push(['tyre', lathe(tp, seg)]);
  const thin = kind === 'shallow' || kind === 'box';
  const depth = kind === 'box' ? 0.02 : kind === 'shallow' ? 0.028 : kind === 'ultradeep' ? 0.085 : 0.058, w = thin ? 0.0115 : 0.0135, rb = WHEEL_R - 0.024;
  P.push([kind === 'box' ? 'metal' : thin ? 'alloy' : 'carbon', lathe([[rb, -w * 0.75], [rb - 0.004, -w], [rb - depth * 0.45, -w * 0.97], [rb - depth * 0.85, -w * 0.7], [rb - depth, -w * 0.2],
    [rb - depth, w * 0.2], [rb - depth * 0.85, w * 0.7], [rb - depth * 0.45, w * 0.97], [rb - 0.004, w], [rb, w * 0.75], [rb + 0.002, 0], [rb, -w * 0.75]], seg)]);
  // hub
  P.push(['spoke', lathe([[0.006, -0.054], [0.012, -0.052], [0.013, -0.036], [0.03, -0.034], [0.03, -0.028], [0.016, -0.024], [0.015, 0.024], [0.03, 0.028], [0.03, 0.034], [0.013, 0.036], [0.012, 0.052], [0.006, 0.054]], 16)]);
  // disc brake rotor on the left (a track bike has no brakes)
  if (!track) P.push(['spoke', lathe([[0.05, -0.0425], [0.08, -0.0425], [0.08, -0.0405], [0.05, -0.0405], [0.05, -0.0425]], hi ? 40 : 24)]);
  const disc = kind === 'disc' && rear;
  if (kind === 'trispoke') {
    // three carbon blades, an aerofoil in section, wide at the hub and the rim
    const blade = unitCyl(0.5, 0.5, hi ? 12 : 6), parts = [];
    for (let i = 0; i < 3; i++) {
      const a = i / 3 * Math.PI * 2 + 0.3, dir = new V3(0, Math.cos(a), Math.sin(a));
      parts.push(placed(blade, dir.clone().multiplyScalar(0.02), dir.clone().multiplyScalar(rb - depth * 0.5), 0.026, 0.05));
      parts.push(placed(blade, dir.clone().multiplyScalar(rb - depth * 0.9), dir.clone().multiplyScalar(rb - depth * 0.4), 0.022, 0.085));
    }
    parts.push(at(new THREE.CylinderGeometry(0.05, 0.05, 0.05, hi ? 24 : 12), new V3(), [0, 0, Math.PI / 2]));   // the hub fairing
    P.push(['carbon', merge(parts), true]);
  } else if (disc) {
    P.push(['carbon', lathe([[rb - depth + 0.002, -w * 0.25], [0.16, -0.018], [0.04, -0.03], [0.02, -0.03], [0.02, 0.03], [0.04, 0.03], [0.16, 0.018], [rb - depth + 0.002, w * 0.25]], seg)]);
  } else {
    const n = kind === 'box' ? 32 : rear ? 24 : (kind === 'deep' || kind === 'disc' ? 18 : 20), spoke = unitCyl(0.0012, 0.0012, 3, true);
    const parts = [];
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2, side = i % 2 ? 0.03 : -0.03;
      const hub = new V3(side, Math.cos(a + 0.18) * 0.026, Math.sin(a + 0.18) * 0.026);     // (axis x, plane y/z)
      const rim = new V3(0, Math.cos(a) * (rb - depth - 0.002), Math.sin(a) * (rb - depth - 0.002));
      parts.push(placed(spoke, hub, rim));
    }
    P.push([kind === 'box' ? 'metal' : 'spoke', merge(parts), true]);   // already round the x axis
  }
  // lathe axis is Y: turn it to the wheel axle (X)
  for (const p of P) if (!p[2]) p[1].rotateZ(-Math.PI / 2);
  return P;
}

function bikeGeos(D, kind, detail) {
  return cached(`bike:${D.key}:${kind}:${detail}`, () => {
    const hi = detail !== 'low', r = detail === 'high' ? 14 : 8;
    const S = [], F = [];   // static frame parts, steering parts (relative to the head tube top)
    const cyl = (a, b, ra, rb = ra, oval = 1) => placed(unitCyl(rb, ra, r), a, b, 1 / oval, oval);
    const ball = (p, rad) => at(new THREE.SphereGeometry(rad, r, Math.round(r * 0.7)), p);
    const { seatTop, headTop, headBot, saddle, front } = D;
    // frame: oval aero tubes, tapered head tube, thin stays, smooth junctions
    S.push(['frame', cyl(BB, seatTop, 0.019, 0.017, 1.15)]);
    S.push(['frame', cyl(seatTop, headTop.clone().add(new V3(0, -0.02, 0.01)), 0.017, 0.019, 1.1)]);
    S.push(['frame', cyl(BB, headBot.clone().add(new V3(0, 0.02, 0.01)), 0.026, 0.022, 1.35)]);
    S.push(['frame', cyl(headBot.clone().add(new V3(0, -0.012, -0.003)), headTop, 0.028, 0.022)]);
    S.push(['frame', at(new THREE.CylinderGeometry(0.023, 0.023, 0.09, r), BB, [0, 0, Math.PI / 2])]);
    S.push(['frame', ball(seatTop, 0.021), ball(headTop.clone().add(new V3(0, -0.02, 0.01)), 0.022), ball(headBot.clone().add(new V3(0, 0.02, 0)), 0.026)]);
    for (const s of [-1, 1]) {
      const ra = REAR_AXLE.clone().setX(s * 0.062);
      S.push(['frame', cyl(BB.clone().setX(s * 0.03), ra, 0.013, 0.008, 1.3)]);                     // chain stays
      S.push(['frame', cyl(seatTop.clone().add(new V3(s * 0.012, -0.03, 0.005)), ra, 0.011, 0.007)]);   // seat stays
      S.push(['frame', at(new THREE.BoxGeometry(0.008, 0.035, 0.04), ra.clone().add(new V3(0, 0.005, 0.005)))]);   // dropouts
    }
    // seat post and saddle
    const sp = saddle.clone().add(new V3(0, -0.025, -0.005));
    S.push(['carbon', cyl(seatTop.clone().add(new V3(0, -0.02, 0.004)), sp, 0.0135, 0.0135, 1.3)]);
    const sad = loft([[-0.142, 0.006, 0.005], [-0.13, 0.016, 0.01, -0.002], [-0.09, 0.021, 0.013, -0.004], [-0.03, 0.033, 0.015, -0.006], [0.03, 0.058, 0.016, -0.008],
      [0.09, 0.072, 0.017, -0.008], [0.12, 0.07, 0.015, -0.007], [0.132, 0.05, 0.011, -0.005], [0.136, 0.006, 0.004, -0.004]], hi ? 16 : 8);
    sad.rotateX(Math.PI / 2);
    S.push(['rubber', at(sad, saddle.clone().add(new V3(0, 0.002, 0.012)))]);
    S.push(['metal', ...[-1, 1].map(s => cyl(sp.clone().add(new V3(s * 0.02, 0.012, -0.06)), sp.clone().add(new V3(s * 0.022, 0.012, 0.07)), 0.0028))]);
    // drivetrain: cassette, derailleurs, chain path
    if (hi) {
      const cog = [];
      for (let i = 0; i < 11; i++) { const rr = 0.026 + i * 0.0026, x = 0.022 + (10 - i) * 0.0036; cog.push([rr, x - 0.0012], [rr, x + 0.0012], [rr - 0.003, x + 0.0013]); }
      cog.sort((a, b) => a[1] - b[1]);
      const cg = lathe([[0.012, 0.02], ...cog, [0.012, 0.062]], 24); cg.rotateZ(-Math.PI / 2); cg.translate(REAR_AXLE.x, REAR_AXLE.y, REAR_AXLE.z);
      S.push(['metal', cg]);
      const rd = REAR_AXLE.clone().add(new V3(0.05, -0.02, 0.012));
      S.push(['darkMetal', cyl(rd, rd.clone().add(new V3(0.008, -0.04, -0.02)), 0.012, 0.01),
        at(new THREE.BoxGeometry(0.004, 0.085, 0.03), rd.clone().add(new V3(0.01, -0.075, -0.02)), [0.25, 0, 0])]);
      for (const p of [rd.clone().add(new V3(0.006, -0.045, -0.025)), rd.clone().add(new V3(0.006, -0.11, -0.01))])
        S.push(['rubber', at(new THREE.CylinderGeometry(0.0095, 0.0095, 0.007, 12), p, [0, 0, Math.PI / 2])]);
      const fd = BB.clone().add(new V3(0.045, 0, 0)).addScaledVector(new V3().subVectors(seatTop, BB).normalize(), 0.13);
      S.push(['darkMetal', at(new THREE.BoxGeometry(0.01, 0.025, 0.06), fd, [-0.25, 0, 0]), cyl(fd.clone().setX(0.02), fd, 0.006)]);
      // bottle cages and bottles: on the down tube and the seat tube
      const along = (geo, a, b) => placed(geo, a, a.clone().addScaledVector(new V3().subVectors(b, a).normalize(), 1));
      const bottle = (a, b) => along(lathe([[0.0, 0], [0.034, 0.002], [0.036, 0.03], [0.033, 0.09], [0.036, 0.14], [0.03, 0.165], [0.018, 0.176], [0, 0.177]], 14), a, b);
      const cap = (a, b) => along(lathe([[0, 0.17], [0.018, 0.172], [0.016, 0.19], [0.009, 0.192], [0.008, 0.207], [0, 0.208]], 10), a, b);
      const cage = (a, b) => [0.04, 0.12].map(h => along(new THREE.TorusGeometry(0.0375, 0.0032, 4, 16).rotateX(Math.PI / 2).translate(0, h, 0), a, b));
      const dt0 = new V3().lerpVectors(BB, headBot, 0.22).add(new V3(0, 0.045, 0.02)), dt1 = new V3().lerpVectors(BB, headBot, 0.62).add(new V3(0, 0.045, 0.02));
      const st0 = new V3().lerpVectors(BB, seatTop, 0.26).add(new V3(0, 0.0, -0.045)), st1 = new V3().lerpVectors(BB, seatTop, 0.72).add(new V3(0, 0.0, -0.045));
      S.push(['bottle', bottle(dt0, dt1), bottle(st0, st1)]);
      S.push(['rubber', cap(dt0, dt1), cap(st0, st1), ...cage(dt0, dt1), ...cage(st0, st1)]);
      S.push(['rubber', cyl(dt0.clone().add(new V3(0.02, -0.01, 0)), dt1.clone().add(new V3(0.02, -0.01, 0)), 0.003), cyl(dt0.clone().add(new V3(-0.02, -0.01, 0)), dt1.clone().add(new V3(-0.02, -0.01, 0)), 0.003),
        cyl(st0.clone().add(new V3(0.02, 0, 0.01)), st1.clone().add(new V3(0.02, 0, 0.01)), 0.003), cyl(st0.clone().add(new V3(-0.02, 0, 0.01)), st1.clone().add(new V3(-0.02, 0, 0.01)), 0.003)]);
      // rear brake caliper
      S.push(['darkMetal', at(new THREE.BoxGeometry(0.014, 0.03, 0.05), REAR_AXLE.clone().add(new V3(-0.05, 0.07, -0.02)), [0.6, 0, 0])]);
    }
    // ----- steering: fork, stem, bars, hoods, levers (relative to the head tube top)
    const rel = (v) => v.clone().sub(headTop);
    const hb = rel(headBot), fa = rel(front);
    for (const s of [-1, 1]) {
      const c0 = hb.clone().add(new V3(s * 0.028, -0.01, 0)), c2 = fa.clone().setX(s * 0.05), c1 = new V3().lerpVectors(c0, c2, 0.5).add(new V3(0, 0, -0.012));
      F.push(['frame', sweep([c0, c1, c2], (t) => [0.016 - 0.007 * t, 0.012 - 0.004 * t], r > 8 ? 10 : 6, 10)]);
    }
    F.push(['frame', at(new THREE.SphereGeometry(0.034, r, 8), hb.clone().add(new V3(0, -0.012, 0)), null, [1, 0.5, 0.8])]);
    F.push(['carbon', at(new THREE.CylinderGeometry(0.019, 0.02, 0.035, r), new V3(0, 0.015, 0.004), [-0.27, 0, 0])]);    // spacers / top cap
    const stemA = new V3(0, 0.025, 0.006), stemB = rel(D.stemEnd);
    F.push(['carbon', cyl(stemA, stemB, 0.017, 0.016, 1.2), ball(stemB, 0.02)]);
    const bx = D.barX, by = stemB.y, bz = stemB.z;
    F.push(['carbon', cyl(new V3(-0.04, by, bz), new V3(0.04, by, bz), 0.016)]);
    F.push(['tape', sweep([new V3(-bx, by, bz + 0.002), new V3(-bx * 0.5, by, bz - 0.004), new V3(0, by, bz - 0.005), new V3(bx * 0.5, by, bz - 0.004), new V3(bx, by, bz + 0.002)], 0.0125, r > 8 ? 10 : 6, 12)]);
    for (const s of [-1, 1]) {
      const x = s * bx;
      F.push(['tape', sweep([new V3(x, by, bz + 0.002), new V3(x * 1.02, by + 0.004, bz - 0.06), new V3(x * 1.04, by - 0.04, bz - 0.12),
        new V3(x * 1.07, by - 0.11, bz - 0.1), new V3(x * 1.07, by - 0.125, bz - 0.005)], 0.0122, r > 8 ? 10 : 6, 28)]);
      // hood: the lever body standing up from the front of the bend, the blade down behind the drop
      const hood = loft([[-0.05, 0.012, 0.012], [0, 0.017, 0.018], [0.35, 0.017, 0.02, 0.002], [0.65, 0.015, 0.019, 0.004], [0.85, 0.016, 0.017, 0.006], [0.95, 0.01, 0.01, 0.006], [1, 0.002, 0.002, 0.006]], r > 8 ? 12 : 6);
      F.push(['rubber', placed(hood, new V3(x * 1.02, by + 0.005, bz - 0.052), new V3(x * 1.03, by + 0.05, bz - 0.135))]);
      if (hi) F.push(['rubber', sweep([new V3(x * 1.03, by + 0.03, bz - 0.12), new V3(x * 1.04, by - 0.03, bz - 0.135), new V3(x * 1.05, by - 0.1, bz - 0.115)], (t) => [0.006, 0.0035], 5, 8)]);
    }
    if (hi) F.push(['rubber', at(new THREE.BoxGeometry(0.014, 0.03, 0.05), fa.clone().add(new V3(-0.06, 0.06, 0.03)), [-0.5, 0, 0])]);   // front caliper
    // ----- crank set: chainrings and spider turn with the cranks (relative to the BB); arms are separate
    const C = [];
    if (hi) {
      for (const [rr, x] of [[RING_R, CHAIN_X], [0.068, CHAIN_X - 0.006]]) {
        const ring = lathe([[rr - 0.012, x - 0.0015], [rr, x - 0.0012], [rr + 0.003, x], [rr, x + 0.0012], [rr - 0.012, x + 0.0015], [rr - 0.012, x - 0.0015]], 48);
        ring.rotateZ(-Math.PI / 2);
        C.push(['metal', ring]);
      }
      for (let i = 0; i < 4; i++) {
        const a = i / 4 * Math.PI * 2 + 0.4;
        C.push(['darkMetal', placed(unitBox(), new V3(CHAIN_X + 0.003, 0, 0), new V3(CHAIN_X + 0.003, Math.cos(a) * 0.09, Math.sin(a) * 0.09), 0.006, 0.014)]);
      }
      C.push(['darkMetal', at(new THREE.CylinderGeometry(0.03, 0.03, 0.008, 16), new V3(CHAIN_X + 0.004, 0, 0), [0, 0, Math.PI / 2])]);
    } else C.push(['metal', at(new THREE.TorusGeometry(RING_R - 0.004, 0.005, 4, 24), new V3(CHAIN_X, 0, 0), [0, Math.PI / 2, 0])]);
    // crank arms: tapered, right one up and left one down at crank angle 0
    const arm = loft([[-0.12, 0.006, 0.012], [0, 0.009, 0.018], [0.5, 0.008, 0.014], [1, 0.007, 0.012], [1.1, 0.004, 0.006]], 8);
    arm.scale(1, CRANK, 1);
    C.push(['alloy', arm.clone().translate(0.075, 0, 0), arm.clone().rotateX(Math.PI).translate(-0.075, 0, 0)]);
    const pedal = merge([at(new THREE.BoxGeometry(0.07, 0.016, 0.085), new V3(0, -0.003, 0)), at(new THREE.CylinderGeometry(0.007, 0.007, 0.05, 8), new V3(0, -0.004, 0), [0, 0, Math.PI / 2]),
      at(new THREE.BoxGeometry(0.045, 0.006, 0.06), new V3(0, 0.007, -0.008))]);   // body, spindle, cleat
    // chain: one closed loop over the big ring, the cog and the derailleur pulleys
    let chain = null, chainLen = 1;
    if (hi) {
      const rd = REAR_AXLE.clone().add(new V3(0.05, -0.02, 0.012));
      // order: ring (bottom -> front -> top), cog, pulleys, back to the ring's bottom
      const ringArc = [];
      for (let i = 0; i <= 10; i++) { const a = -Math.PI / 2 - i / 10 * Math.PI; ringArc.push(new V3(CHAIN_X, BB.y + Math.sin(a) * RING_R, BB.z + Math.cos(a) * RING_R)); }
      const cogArc = [];
      for (let i = 0; i <= 6; i++) { const a = Math.PI / 2 - i / 6 * Math.PI * 0.8; cogArc.push(new V3(CHAIN_X - 0.004, REAR_AXLE.y + Math.sin(a) * COG_R, REAR_AXLE.z + Math.cos(a) * COG_R)); }
      const pul = [rd.clone().add(new V3(-0.002, -0.045, -0.038)), rd.clone().add(new V3(-0.002, -0.09, -0.02)), rd.clone().add(new V3(-0.002, -0.125, 0.002)), rd.clone().add(new V3(-0.002, -0.13, -0.03))];
      const loop = [...ringArc, ...cogArc, ...pul];
      const curve = new THREE.CatmullRomCurve3(loop, true);
      chainLen = curve.getLength();
      chain = new THREE.TubeGeometry(curve, 160, 0.0034, 4, true);
    }
    const mergeBy = (list) => {
      const by = new Map();
      for (const [k, ...gs] of list) for (const g of gs) if (g && g.isBufferGeometry) { if (!by.has(k)) by.set(k, []); by.get(k).push(g); }
      return [...by].map(([k, gs]) => [k, merge(gs)]);
    };
    return {
      frame: mergeBy(S), steer: mergeBy(F), crankset: mergeBy(C), pedal, chain, chainLen,
      front: mergeBy(wheelParts(kind === 'disc' ? 'deep' : kind, false, hi)), rear: mergeBy(wheelParts(kind, true, hi)),
    };
  });
}

// ----- the track bike
// The chain's loop round a chainring (radius R at the BB) and a sprocket (r at the rear axle),
// in the side plane at x: the two straight runs are the circles' outer tangents.
function chainLoop(x, R, r, rear) {
  const dz = rear.z - BB.z, dy = rear.y - BB.y, d = Math.hypot(dz, dy), al = Math.atan2(dy, dz);
  const th = Math.acos(clamp((R - r) / d, -1, 1));
  const pt = (c, rr, a) => new V3(x, c.y + Math.sin(a) * rr, c.z + Math.cos(a) * rr);
  const pts = [];
  const arc = (c, rr, a0, a1, n) => { for (let i = 0; i <= n; i++) pts.push(pt(c, rr, a0 + (a1 - a0) * i / n)); };
  const line = (a, b, n) => { for (let i = 1; i < n; i++) pts.push(new V3().lerpVectors(a, b, i / n)); };
  arc(BB, R, al + th, al - th + Math.PI * 2, 24);                 // round the front of the ring, top to bottom
  line(pt(BB, R, al - th), pt(rear, r, al - th), 8);              // the bottom run
  arc(rear, r, al - th, al + th, 10);                             // round the back of the sprocket
  line(pt(rear, r, al + th), pt(BB, R, al + th), 8);              // the top run
  return pts;
}

// Built once per (size, equipment, detail) and shared, like the road bike.
function trackBikeGeos(D, kit, detail) {
  return cached(`trackbike:${D.key}:${kit.bars}:${kit.group}:${kit.front}:${kit.rear}:${kit.chainring}:${kit.sprocket}:${detail}`, () => {
    const r = detail === 'high' ? 14 : 8, hi = detail === 'high';
    const S = [], F = [];
    const cyl = (a, b, ra, rb = ra, oval = 1) => placed(unitCyl(rb, ra, r), a, b, 1 / oval, oval);
    const ball = (p, rad) => at(new THREE.SphereGeometry(rad, r, Math.round(r * 0.7)), p);
    const { seatTop, headTop, headBot, saddle, front } = D, RA = D.rear;
    const aero = kit.group === 'timed';           // the pursuit frame: deeper aerofoil tubes
    const o = aero ? 1.7 : 1.3;
    S.push(['frame', cyl(BB, seatTop, 0.02, 0.017, o)]);
    S.push(['frame', cyl(seatTop, headTop.clone().add(new V3(0, -0.02, 0.01)), 0.017, 0.019, o * 0.9)]);
    S.push(['frame', cyl(BB, headBot.clone().add(new V3(0, 0.02, 0.01)), 0.027, 0.022, o)]);
    S.push(['frame', cyl(headBot.clone().add(new V3(0, -0.012, -0.003)), headTop, 0.028, 0.022, aero ? 1.4 : 1)]);
    S.push(['frame', at(new THREE.CylinderGeometry(0.024, 0.024, 0.075, r), BB, [0, 0, Math.PI / 2])]);
    S.push(['frame', ball(seatTop, 0.021), ball(headTop.clone().add(new V3(0, -0.02, 0.01)), 0.022), ball(headBot.clone().add(new V3(0, 0.02, 0)), 0.026)]);
    for (const sd of [-1, 1]) {
      const ra = RA.clone().setX(sd * 0.06);
      S.push(['frame', cyl(BB.clone().setX(sd * 0.028), ra, 0.014, 0.009, 1.4)]);                         // short chain stays
      S.push(['frame', cyl(seatTop.clone().add(new V3(sd * 0.012, -0.03, 0.005)), ra, 0.012, 0.008, 1.2)]);   // seat stays
      // the track end: a horizontal slot opening backwards, the axle nut in it
      S.push(['frame', at(new THREE.BoxGeometry(0.007, 0.026, 0.075), ra.clone().add(new V3(sd * 0.002, 0, 0.022)))]);
      S.push(['darkMetal', at(new THREE.BoxGeometry(0.009, 0.007, 0.05), ra.clone().add(new V3(sd * 0.003, 0, 0.03)))]);
      S.push(['metal', at(new THREE.CylinderGeometry(0.009, 0.009, 0.012, 6), ra.clone().setX(sd * 0.069), [0, 0, Math.PI / 2])]);
    }
    const sp = saddle.clone().add(new V3(0, -0.025, -0.005));
    S.push(['carbon', cyl(seatTop.clone().add(new V3(0, -0.02, 0.004)), sp, 0.014, 0.0135, 1.6)]);
    const sad = loft([[-0.142, 0.006, 0.005], [-0.13, 0.016, 0.01, -0.002], [-0.09, 0.019, 0.013, -0.004], [-0.03, 0.03, 0.015, -0.006], [0.03, 0.054, 0.016, -0.008],
      [0.09, 0.066, 0.017, -0.008], [0.12, 0.064, 0.015, -0.007], [0.132, 0.046, 0.011, -0.005], [0.136, 0.006, 0.004, -0.004]], hi ? 16 : 8);
    sad.rotateX(Math.PI / 2);
    S.push(['rubber', at(sad, saddle.clone().add(new V3(0, 0.002, 0.012)))]);
    S.push(['metal', ...[-1, 1].map(sd => cyl(sp.clone().add(new V3(sd * 0.02, 0.012, -0.06)), sp.clone().add(new V3(sd * 0.022, 0.012, 0.07)), 0.0028))]);
    // the fixed gear: one sprocket and its lockring on the rear hub, the chain straight
    const R = sprocketRadius(kit.chainring), cr = sprocketRadius(kit.sprocket);
    const cog = lathe([[0.012, CHAIN_X - 0.004], [cr - 0.004, CHAIN_X - 0.0015], [cr + 0.003, CHAIN_X - 0.001], [cr + 0.003, CHAIN_X + 0.001],
      [cr - 0.004, CHAIN_X + 0.0015], [0.016, CHAIN_X + 0.003], [0.016, CHAIN_X + 0.008], [0.012, CHAIN_X + 0.008]], 24);
    cog.rotateZ(-Math.PI / 2); cog.translate(RA.x, RA.y, RA.z);
    S.push(['metal', cog]);
    // ----- steering: fork, stem and bars (relative to the head tube top)
    const rel = (v) => v.clone().sub(headTop);
    const hb = rel(headBot), fa = rel(front);
    for (const sd of [-1, 1]) {
      const c0 = hb.clone().add(new V3(sd * 0.028, -0.01, 0)), c2 = fa.clone().setX(sd * 0.05), c1 = new V3().lerpVectors(c0, c2, 0.5).add(new V3(0, 0, -0.01));
      F.push(['frame', sweep([c0, c1, c2], (t) => [aero ? 0.022 - 0.01 * t : 0.016 - 0.007 * t, 0.012 - 0.004 * t], r > 8 ? 10 : 6, 10)]);
    }
    F.push(['frame', at(new THREE.SphereGeometry(0.034, r, 8), hb.clone().add(new V3(0, -0.012, 0)), null, [1, 0.5, 0.8])]);
    F.push(['carbon', at(new THREE.CylinderGeometry(0.019, 0.02, 0.02, r), new V3(0, 0.01, 0.004), [-0.27, 0, 0])]);
    const stemA = new V3(0, 0.012, 0.006), stemB = rel(D.stemEnd);
    F.push(['carbon', cyl(stemA, stemB, 0.018, 0.017, 1.2), ball(stemB, 0.021)]);
    const bx = D.barX, by = stemB.y, bz = stemB.z, tube = r > 8 ? 10 : 6;
    if (kit.bars === 'pursuit') {
      // the base bar: flat wings forward and a touch down at the ends
      F.push(['carbon', sweep([new V3(-0.2, by - 0.022, bz - 0.13), new V3(-0.195, by - 0.004, bz - 0.055), new V3(-0.15, by, bz - 0.005), new V3(0, by, bz + 0.004),
        new V3(0.15, by, bz - 0.005), new V3(0.195, by - 0.004, bz - 0.055), new V3(0.2, by - 0.022, bz - 0.13)], (t) => [0.014, 0.022], tube, 28)]);
      for (const sd of [-1, 1]) F.push(['tape', cyl(new V3(sd * 0.2, by - 0.022, bz - 0.13), new V3(sd * 0.198, by - 0.01, bz - 0.075), 0.0145)]);
      // the pads under the elbows and the extensions to the hands: where the rider's arms are
      // in the aero position (the same IK)
      const m = new Motion(D);
      m.force('aero'); m.step(0, 0, 0); m.step(0, 0, 0);
      for (let i = 0; i < 2; i++) {
        const A = m.pose.arms[i], sd = i ? 1 : -1;
        const fwd = new V3().subVectors(A.wrist, A.el).normalize();
        const pad = A.el.clone().addScaledVector(fwd, 0.05).add(new V3(0, -0.05, 0)).sub(headTop);
        const hand = A.wrist.clone().addScaledVector(fwd, 0.035).add(new V3(0, -0.028, 0)).sub(headTop);
        hand.x = sd * Math.max(0.035, Math.abs(hand.x)); pad.x = sd * Math.max(0.06, Math.abs(pad.x));
        // the cup: a shallow trough
        F.push(['rubber', at(new THREE.CylinderGeometry(0.036, 0.036, 0.11, tube, 1, true, Math.PI / 2, Math.PI), pad.clone().add(new V3(0, 0.022, 0)), [Math.PI / 2, 0, 0])]);
        F.push(['darkMetal', at(new THREE.BoxGeometry(0.07, 0.006, 0.1), pad)]);
        // a riser down to the base bar
        const foot = new V3(pad.x * 0.9, by + 0.01, clamp(pad.z, bz - 0.05, bz + 0.04));
        if (pad.y > foot.y + 0.01) F.push(['darkMetal', cyl(foot, pad, 0.009)]);
        // the extension: from under the pad forward and up to a bend at the hands
        const e0 = pad.clone().add(new V3(0, -0.006, 0.03)), e2 = hand.clone(), e1 = new V3().lerpVectors(e0, e2, 0.6).add(new V3(0, -0.012, 0));
        F.push(['carbon', sweep([e0, e1, e2, e2.clone().add(new V3(0, 0.035, -0.015))], 0.011, tube, 16)]);
        F.push(['tape', sweep([new V3().lerpVectors(e1, e2, 0.3), e2, e2.clone().add(new V3(0, 0.035, -0.015))], 0.0125, tube, 10)]);
      }
    } else {
      // sprint drops: deep, round, no levers, taped all the way
      F.push(['carbon', cyl(new V3(-0.04, by, bz), new V3(0.04, by, bz), 0.017)]);
      F.push(['tape', sweep([new V3(-bx, by, bz + 0.002), new V3(-bx * 0.5, by, bz - 0.004), new V3(0, by, bz - 0.005), new V3(bx * 0.5, by, bz - 0.004), new V3(bx, by, bz + 0.002)], 0.0125, tube, 12)]);
      for (const sd of [-1, 1]) {
        const x = sd * bx;
        F.push(['tape', sweep([new V3(x, by, bz + 0.002), new V3(x * 1.02, by - 0.002, bz - 0.065), new V3(x * 1.04, by - 0.05, bz - 0.125),
          new V3(x * 1.06, by - 0.115, bz - 0.1), new V3(x * 1.06, by - 0.135, bz + 0.01)], 0.0124, tube, 28)]);
      }
    }
    // ----- the crank set: one chainring
    const C = [];
    const ring = lathe([[R - 0.014, CHAIN_X - 0.0018], [R, CHAIN_X - 0.0013], [R + 0.003, CHAIN_X], [R, CHAIN_X + 0.0013], [R - 0.014, CHAIN_X + 0.0018], [R - 0.014, CHAIN_X - 0.0018]], hi ? 64 : 40);
    ring.rotateZ(-Math.PI / 2);
    C.push(['metal', ring]);
    for (let i = 0; i < 5; i++) {
      const a = i / 5 * Math.PI * 2 + 0.4;
      C.push(['darkMetal', placed(unitBox(), new V3(CHAIN_X + 0.003, 0, 0), new V3(CHAIN_X + 0.003, Math.cos(a) * (R - 0.01), Math.sin(a) * (R - 0.01)), 0.006, 0.014)]);
    }
    C.push(['darkMetal', at(new THREE.CylinderGeometry(0.032, 0.032, 0.008, 16), new V3(CHAIN_X + 0.004, 0, 0), [0, 0, Math.PI / 2])]);
    const arm = loft([[-0.12, 0.006, 0.012], [0, 0.009, 0.018], [0.5, 0.008, 0.014], [1, 0.007, 0.012], [1.1, 0.004, 0.006]], 8);
    arm.scale(1, CRANK, 1);
    C.push(['alloy', arm.clone().translate(0.075, 0, 0), arm.clone().rotateX(Math.PI).translate(-0.075, 0, 0)]);
    const pedal = merge([at(new THREE.BoxGeometry(0.07, 0.016, 0.085), new V3(0, -0.003, 0)), at(new THREE.CylinderGeometry(0.007, 0.007, 0.05, 8), new V3(0, -0.004, 0), [0, 0, Math.PI / 2]),
      at(new THREE.BoxGeometry(0.045, 0.006, 0.06), new V3(0, 0.007, -0.008))]);
    const curve = new THREE.CatmullRomCurve3(chainLoop(CHAIN_X - 0.001, R, cr, RA), true, 'centripetal');
    const chainLen = curve.getLength();
    const chain = new THREE.TubeGeometry(curve, hi ? 200 : 120, 0.0034, 4, true);
    const mergeBy = (list) => {
      const by2 = new Map();
      for (const [k, ...gs] of list) for (const g of gs) if (g && g.isBufferGeometry) { if (!by2.has(k)) by2.set(k, []); by2.get(k).push(g); }
      return [...by2].map(([k, gs]) => [k, merge(gs)]);
    };
    return {
      frame: mergeBy(S), steer: mergeBy(F), crankset: mergeBy(C), pedal, chain, chainLen, ringR: R,
      front: mergeBy(wheelParts(kit.front, false, hi, true)), rear: mergeBy(wheelParts(kit.rear, true, hi, true)),
    };
  });
}

// ------------------------------------------------------------ materials --
function materials(detail, L) {
  const hi = detail === 'high', env = envMap();
  const std = (o) => new THREE.MeshStandardMaterial(o);
  const phys = (o) => (hi ? new THREE.MeshPhysicalMaterial(o) : (() => { const p = { ...o }; for (const k of ['clearcoat', 'clearcoatRoughness', 'sheen', 'sheenRoughness', 'sheenColor', 'sheenColorMap']) delete p[k]; return std(p); })());
  const atlas = canvasTex(AW, AH), sheenTex = hi ? canvasTex(AW, AH) : null, roughTex = canvasTex(AW, AH);
  atlas.anisotropy = 4; roughTex.colorSpace = THREE.NoColorSpace;
  const helmetTex = canvasTex(256, 128), shoeTex = canvasTex(64, 64);
  const chainTex = hi ? chainImage().clone() : null;
  if (chainTex) { chainTex.wrapS = THREE.RepeatWrapping; chainTex.needsUpdate = true; }
  const M = {
    body: phys({ map: atlas, roughness: 1, roughnessMap: roughTex, normalMap: fabricNormals(), normalScale: new THREE.Vector2(0.8, 0.8), vertexColors: true, sheen: 0.7, sheenRoughness: 0.45, sheenColor: new THREE.Color(0xffffff), sheenColorMap: sheenTex }),
    helmet: phys({ map: helmetTex, roughness: 0.3, clearcoat: 1, clearcoatRoughness: 0.1, envMap: env, envMapIntensity: 0.6, side: THREE.DoubleSide }),
    shoe: phys({ map: shoeTex, roughness: 0.35, clearcoat: 0.8, clearcoatRoughness: 0.15, envMap: env, envMapIntensity: 0.5 }),
    lens: std({ ...LENS.dark, envMap: env, envMapIntensity: 1.2, side: THREE.DoubleSide }),
    hair: std({ color: 0x3a2618, roughness: 0.75 }),
    frame: phys({ color: L.bike.frame, roughness: 0.32, metalness: 0.15, clearcoat: 1, clearcoatRoughness: 0.06, envMap: env, envMapIntensity: 0.7 }),
    carbon: phys({ color: 0x17181b, roughness: 0.38, metalness: 0.2, clearcoat: 0.8, clearcoatRoughness: 0.12, envMap: env, envMapIntensity: 0.6 }),
    alloy: std({ color: 0x2b2d31, roughness: 0.35, metalness: 0.75, envMap: env, envMapIntensity: 0.8 }),
    metal: std({ color: 0xc4c8ce, roughness: 0.28, metalness: 0.9, envMap: env, envMapIntensity: 1 }),
    darkMetal: std({ color: 0x2e3034, roughness: 0.4, metalness: 0.6, envMap: env, envMapIntensity: 0.6 }),
    spoke: std({ color: 0x222428, roughness: 0.35, metalness: 0.7, envMap: env, envMapIntensity: 0.8 }),
    tyre: std({ map: tyreTexture(), roughness: 0.88 }),
    tape: std({ color: L.bike.tape, roughness: 0.75 }),
    rubber: std({ color: 0x18191c, roughness: 0.7 }),
    bottle: std({ color: 0xe9ecef, roughness: 0.35 }),
    chain: std({ map: chainTex, color: 0xffffff, roughness: 0.35, metalness: 0.7, envMap: env, envMapIntensity: 0.8 }),
    shadow: contactShadowMaterial(),
  };
  const recolor = (L) => {
    drawAtlas(atlas.image, L); atlas.needsUpdate = true;
    if (sheenTex) { drawAtlas(sheenTex.image, L, true); warmSheen(sheenTex.image); sheenTex.needsUpdate = true; }
    roughness(roughTex.image, L); roughTex.needsUpdate = true;
    drawHelmet(helmetTex.image, L); helmetTex.needsUpdate = true;
    drawShoe(shoeTex.image, L); shoeTex.needsUpdate = true;
    M.frame.color.set(L.bike.frame); M.tape.color.set(L.bike.tape); applyFinish(M.frame, L);
    const lens = LENS[L.glasses] || LENS.dark;           // (no glasses: a visor is tinted dark)
    M.lens.color.setHex(lens.color); M.lens.metalness = lens.metalness; M.lens.roughness = lens.roughness;
    M.lens.transparent = !!lens.transparent || !!M.lens.userData.faded; M.lens.opacity = (lens.opacity ?? 1) * (M.lens.userData.faded || 1);
  };
  recolor(L);
  const owned = [atlas, sheenTex, roughTex, helmetTex, shoeTex, chainTex].filter(Boolean);
  return { M, recolor, chainTex, dispose: () => { for (const t of owned) t.dispose(); for (const m of Object.values(M)) m.dispose(); } };
}

// ------------------------------------------------------- full / medium rider --
// Bones from the joints. A bone runs from one joint towards the next (orient()), stretched by
// the distance over its rest length. The leg and arm roots turn with the pelvis and the chest,
// holding the hip and shoulder the way they sit in the rest position (rel), so the top of a
// thigh or an arm bends out of the body rather than swinging through it.
const _q = new THREE.Quaternion();
function bone(b, a, c, gx, gz, rest, hint = null, twist = 0) { orient(b, a, c, gx, gz, hint, twist); b.scale.y /= rest; }
const HAND_HINT = new V3(0, 1, 0.3);
function poseBones(O, D, bn, rel) {
  const g = D.g, s = D.s, gs = g * s;
  bone(bn.pelvis, O.hip, O.lumbar, gs, gs, REST.torso * LUMBAR);
  bone(bn.chest, O.lumbar, O.top, gs * O.chest, gs * O.chest, REST.torso * (1 - LUMBAR), null, -O.twist * 0.5);
  bone(bn.neck, O.top, O.neck, s, s, REST.neck);
  bn.head.position.copy(O.head);
  bn.head.rotation.copy(O.headRot);
  bn.head.rotation.z += O.bodyRoll;
  bn.head.scale.setScalar(0.85 + 0.15 * s);
  for (let i = 0; i < 2; i++) {
    const k = i ? 'R' : 'L', J = O.legs[i], A = O.arms[i];
    // quads and calves tighten (and thicken a little) through the push
    bone(bn['thigh' + k], J.hip, J.knee, gs * (1 + 0.035 * J.load), gs * (1 + 0.06 * J.load), REST.thigh);
    bone(bn['shin' + k], J.knee, J.ankle, gs * (1 + 0.03 * J.load), gs * (1 + 0.06 * J.load), REST.shin);
    bone(bn['upper' + k], A.sh, A.el, gs, gs, REST.upper);
    bone(bn['fore' + k], A.el, A.wrist, gs, gs, REST.fore);
    bone(bn['hand' + k], A.wrist, A.tip, s, s, REST.hand, HAND_HINT);
    const ft = bn['foot' + k];
    ft.position.copy(J.pedal); ft.rotation.set(J.pitch, 0, O.roll); ft.scale.setScalar(s);
    if (!rel) continue;
    const lr = bn['legRoot' + k], ar = bn['armRoot' + k];
    lr.position.copy(J.hip); lr.quaternion.copy(bn.pelvis.quaternion).multiply(rel.leg[i]); lr.scale.set(gs, s, gs);
    ar.position.copy(A.sh); ar.quaternion.copy(bn.chest.quaternion).multiply(rel.arm[i]); ar.scale.set(gs, s, gs);
  }
}
// the rest position of the thighs (averaged over a pedal stroke) and upper arms, relative to the
// pelvis and the chest, seated on the hoods
function anchors(D) {
  return cached('anchors:' + D.key, () => {
    const m = new Motion(D), tmp = Object.fromEntries(BONE_NAMES.map(n => [n, new THREE.Object3D()]));
    m.force('hoods');
    const leg = [new THREE.Quaternion(0, 0, 0, 0), new THREE.Quaternion(0, 0, 0, 0)], arm = [new THREE.Quaternion(), new THREE.Quaternion()];
    const add = (acc, q) => { const sg = acc.dot(q) < 0 ? -1 : 1; acc.x += q.x * sg; acc.y += q.y * sg; acc.z += q.z * sg; acc.w += q.w * sg; };
    for (let k = 0; k < 16; k++) {
      m.crank = k / 16 * Math.PI * 2;
      m.step(0, 0, 0);
      poseBones(m.pose, D, tmp, null);
      for (let i = 0; i < 2; i++) {
        const t = i ? 'R' : 'L';
        add(leg[i], _q.copy(tmp.pelvis.quaternion).invert().multiply(tmp['thigh' + t].quaternion));
        if (!k) arm[i].copy(tmp.chest.quaternion).invert().multiply(tmp['upper' + t].quaternion);
      }
    }
    leg.forEach(q => q.normalize());
    return { leg, arm };
  });
}

function buildFull(detail, L, D) {
  const group = new THREE.Group();
  const mats = materials(detail, L), M = mats.M;
  const B = L.kit ? trackBikeGeos(D, L.kit, detail) : bikeGeos(D, L.bike.wheels, detail), G = bodyGeos(detail);
  const meshes = (list, parent) => { for (const [k, g] of list) if (g) parent.add(new THREE.Mesh(g, M[k])); };
  // bike
  const bike = new THREE.Group(); group.add(bike);
  meshes(B.frame, bike);
  const steer = new THREE.Group(); steer.position.copy(D.headTop); bike.add(steer);
  meshes(B.steer, steer);
  const wheel = (list, pos, parent) => { const w = new THREE.Group(); w.position.copy(pos); meshes(list, w); parent.add(w); return w; };
  const rear = wheel(B.rear, D.rear, bike), front = wheel(B.front, D.front.clone().sub(D.headTop), steer);
  const crankset = new THREE.Group(); crankset.position.copy(BB); meshes(B.crankset, crankset); bike.add(crankset);
  const pedals = [0, 1].map(() => { const m = new THREE.Mesh(B.pedal, M.rubber); bike.add(m); return m; });
  let chain = null;
  if (B.chain) { chain = new THREE.Mesh(B.chain, M.chain); chain.castShadow = false; bike.add(chain); if (mats.chainTex) mats.chainTex.repeat.x = B.chainLen / 0.0254; }
  // rider: one skinned body; bones are children of `body`, in rider space
  const body = new THREE.Group(); group.add(body);
  const bones = BONE_NAMES.map((n) => { const b = new THREE.Bone(); b.name = n; body.add(b); return b; });
  const bn = Object.fromEntries(BONE_NAMES.map((n, i) => [n, bones[i]]));
  const skin = new THREE.SkinnedMesh(G.body, M.body);
  skin.bind(new THREE.Skeleton(bones, BIND.map(o => new THREE.Matrix4().makeTranslation(-o.x, -o.y, -o.z))), new THREE.Matrix4());
  skin.boundingSphere = new THREE.Sphere(new V3(0, 0.85, -0.1), 1.25);    // the bind pose is laid out elsewhere
  body.add(skin);
  const shoes = [0, 1].map(() => { const m = new THREE.Mesh(G.shoe, M.shoe); body.add(m); return m; });
  const headB = bn.head;
  const helmet = new THREE.Mesh(helmetGeo(L.helmet.shape, detail), M.helmet);
  helmet.position.set(0, 0.03, 0.005);
  const glasses = new THREE.Mesh(glassesGeo(), M.lens);
  const visor = L.kit && L.kit.visor ? new THREE.Mesh(visorGeo(), M.lens) : null;
  glasses.position.set(0, -0.004, 0); glasses.visible = L.glasses !== 'none' && !visor; glasses.castShadow = false;
  const hair = new THREE.Mesh(G.hair, M.hair);
  headB.add(helmet, glasses, hair);
  if (visor) { visor.position.set(0, 0.03, 0.005); visor.castShadow = false; headB.add(visor); }
  let pony = null;
  if (L.ponytail) { pony = new THREE.Mesh(ponytailGeo(), M.hair); headB.add(pony); }
  // shadows: the body, helmet, frame and wheels; small parts would only cost a depth pass (the
  // game's shadow map has texels several centimetres across)
  const SMALL = new Set([M.spoke, M.metal, M.darkMetal, M.rubber, M.bottle, M.chain, M.lens, M.hair, M.shoe]);
  group.traverse(o => { if (o.isMesh && !SMALL.has(o.material)) o.castShadow = o.userData.caster = true; });
  const sh = new THREE.Mesh(cached('blobQuad', () => new THREE.PlaneGeometry(1.4, 1.4)), M.shadow);
  sh.rotation.x = -Math.PI / 2; sh.position.set(0, 0.02, -0.09); sh.scale.set(0.45, 1.45, 1);
  group.add(sh);

  const rel = anchors(D);
  function apply(O) {
    bike.rotation.z = O.roll;
    steer.quaternion.setFromAxisAngle(D.steerAxis, O.steer);
    rear.rotation.x = front.rotation.x = O.wheelA;
    crankset.rotation.x = -O.crank;
    if (mats.chainTex) mats.chainTex.offset.x = -(O.crank * (B.ringR || RING_R) / B.chainLen) * mats.chainTex.repeat.x % 1;
    poseBones(O, D, bn, rel);
    if (pony) pony.rotation.x = O.pony - (O.headRot.x - 0.35) * 0.8;      // it hangs the same way when the head tips
    for (let i = 0; i < 2; i++) {
      const J = O.legs[i];
      shoes[i].position.copy(J.pedal); shoes[i].rotation.set(J.pitch, 0, O.roll); shoes[i].scale.setScalar(D.s);
      pedals[i].position.copy(J.pedal); pedals[i].rotation.set(J.pitch, 0, O.roll);
    }
  }
  return {
    group, apply, body, bike,
    setLook: (L2) => { mats.recolor(L2); glasses.visible = L2.glasses !== 'none' && !visor; },
    dispose: () => mats.dispose(),
  };
}

// ------------------------------------------------------------- low detail --
// For distant riders: a palette texture (one cell per colour), shared geometry, one material,
// nine draw calls and no shadow casting (the soft blob underneath stays).
const PAL = ['jersey', 'jersey2', 'shorts', 'skin', 'helmet', 'frame', 'dark', 'grey', 'sock', 'shoe', 'tape'];
const cell = (name) => { const i = PAL.indexOf(name); return [((i % 4) + 0.5) / 4, 1 - (Math.floor(i / 4) + 0.5) / 4]; };
const paintCell = (g, name) => { const [u, v] = cell(name); return paint(g, u, v); };
const LOW_MATS = new Map();
function lowMaterial(L) {
  const flat = flatColors(L);
  const suit = suitOf(L), over = L.kit && L.kit.overshoeColor;
  const cols = { jersey: flat.jersey, jersey2: L.jersey.colors[1], shorts: suit ? flat.jersey : L.shorts === 'matched' ? L.jersey.colors[0] : SHORTS_BLACK,
    skin: SKIN_TONES[L.skin], helmet: flat.helmet, frame: flat.frame, dark: '#16171a', grey: '#8d9299', sock: L.socks.color, shoe: over || L.shoes, tape: L.bike.tape };
  const key = PAL.map(k => cols[k]).join('');
  let m = LOW_MATS.get(key);
  if (!m) {
    const c = document.createElement('canvas'); c.width = c.height = 16;
    const g = c.getContext('2d');
    PAL.forEach((k, i) => { g.fillStyle = cols[k]; g.fillRect((i % 4) * 4, Math.floor(i / 4) * 4, 4, 4); });
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace; t.magFilter = t.minFilter = THREE.NearestFilter; t.generateMipmaps = false;
    m = shared(new THREE.MeshLambertMaterial({ map: t }));
    LOW_MATS.set(key, m);
    if (LOW_MATS.size > 64) LOW_MATS.delete(LOW_MATS.keys().next().value);   // the evicted one stays alive while used
  }
  return m;
}
// the track bike far away: its frame, wheels (a disc solid), drops or extensions
function lowTrackGeos(D, kit) {
  return cached(`lowtrack:${D.key}:${kit.bars}:${kit.front}:${kit.rear}`, () => {
    const r = 6, { seatTop, headTop, headBot, saddle, front } = D, RA = D.rear, se = D.stemEnd;
    const cyl = (a, b, ra, name) => paintCell(placed(unitCyl(ra, ra, r, true), a, b), name);
    const wheel = (p, kind) => [paintCell(at(new THREE.TorusGeometry(WHEEL_R - 0.018, 0.02, 4, 20), p, [0, Math.PI / 2, 0]), 'dark'),
      kind === 'disc' ? paintCell(at(new THREE.CylinderGeometry(WHEEL_R - 0.03, WHEEL_R - 0.03, 0.02, 20), p, [0, 0, Math.PI / 2]), 'dark') : null,
      ...(kind === 'trispoke' ? [0, 1, 2].map(i => { const a = i / 3 * Math.PI * 2 + 0.3; return cyl(p, p.clone().add(new V3(0, Math.cos(a), Math.sin(a)).multiplyScalar(WHEEL_R - 0.05)), 0.018, 'dark'); }) : [])];
    const bars = kit.bars === 'pursuit'
      ? [cyl(new V3(-0.2, se.y, se.z - 0.12), new V3(0.2, se.y, se.z - 0.12), 0.014, 'dark'),
        ...[-1, 1].map(sd => { const h = D.postures.aero.hand; return cyl(new V3(sd * 0.07, se.y + 0.03, se.z + 0.06), new V3(sd * Math.max(0.035, h.x), h.y - 0.03, h.z - 0.03), 0.012, 'dark'); })]
      : [cyl(new V3(-D.barX, se.y, se.z), new V3(D.barX, se.y, se.z), 0.014, 'tape'),
        ...[-1, 1].map(sd => cyl(new V3(sd * D.barX, se.y, se.z), new V3(sd * D.barX, se.y - 0.13, se.z - 0.11), 0.013, 'tape'))];
    return merge([
      cyl(BB, seatTop, 0.022, 'frame'), cyl(seatTop, headTop, 0.02, 'frame'), cyl(BB, headBot, 0.027, 'frame'), cyl(headBot, headTop, 0.024, 'frame'),
      cyl(headBot, front, 0.016, 'frame'), cyl(BB, RA, 0.014, 'frame'), cyl(seatTop, RA, 0.012, 'frame'),
      ...wheel(RA, kit.rear), ...wheel(front, kit.front),
      paintCell(at(new THREE.BoxGeometry(0.1, 0.025, 0.26), saddle), 'dark'),
      cyl(headTop, se, 0.017, 'dark'), ...bars,
    ]);
  });
}
function lowGeos(D, kind) {
  return cached(`low:${D.key}:${kind}`, () => {
    const r = 6, { seatTop, headTop, headBot, saddle, front } = D;
    const cyl = (a, b, ra, name) => paintCell(placed(unitCyl(ra, ra, r, true), a, b), name);
    const wheel = (p) => paintCell(at(new THREE.TorusGeometry(WHEEL_R - 0.018, 0.02, 4, 20), p, [0, Math.PI / 2, 0]), 'dark');
    return merge([
      cyl(BB, seatTop, 0.02, 'frame'), cyl(seatTop, headTop, 0.019, 'frame'), cyl(BB, headBot, 0.026, 'frame'), cyl(headBot, headTop, 0.024, 'frame'),
      cyl(headBot, front, 0.014, 'frame'), cyl(BB, REAR_AXLE, 0.013, 'frame'), cyl(seatTop, REAR_AXLE, 0.011, 'frame'),
      wheel(REAR_AXLE), wheel(front),
      paintCell(at(new THREE.BoxGeometry(0.11, 0.025, 0.26), saddle), 'dark'),
      cyl(headTop, D.stemEnd, 0.016, 'dark'), cyl(new V3(-D.barX, D.stemEnd.y, D.stemEnd.z), new V3(D.barX, D.stemEnd.y, D.stemEnd.z), 0.014, 'tape'),
      ...[-1, 1].map(s => cyl(new V3(s * D.barX, D.stemEnd.y, D.stemEnd.z), new V3(s * D.barX, D.stemEnd.y - 0.12, D.stemEnd.z - 0.1), 0.013, 'tape')),
    ]);
  });
}
// the low-detail body: the same skinned body with fewer rings, one palette colour per region
function lowBody(sock, sleeves = '') {
  const long = sleeves === 'long';         // a skinsuit (track kit): its sleeves; the shoe (overshoe) colour over the ankle
  const name = (region, v) => ({
    jersey: v < 0.2 ? 'shorts' : 'jersey', thigh: v < 0.84 ? 'shorts' : 'skin', shin: v < SOCK_TOP[sock] ? 'skin' : sleeves && v > 0.9 ? 'shoe' : 'sock',
    upper: long || v < 0.68 ? 'jersey' : 'skin', fore: long && v < 0.86 ? 'jersey' : v < 0.9 ? 'skin' : 'dark', hand: 'dark',
  }[region] || region);
  return cached(`lowbody:${sock}:${sleeves}`, () => bodyGeometry('low', { uv: (region, v) => cell(name(region, v)), key: name }));
}
function buildLow(L, D) {
  const group = new THREE.Group();
  let mat = lowMaterial(L);
  const bike = new THREE.Mesh(L.kit ? lowTrackGeos(D, L.kit) : lowGeos(D, L.bike.wheels), mat); group.add(bike);
  const body = new THREE.Group(); group.add(body);
  const bones = BONE_NAMES.map((n) => { const b = new THREE.Bone(); b.name = n; body.add(b); return b; });
  const bn = Object.fromEntries(BONE_NAMES.map((n, i) => [n, bones[i]]));
  const skin = new THREE.SkinnedMesh(lowBody(L.socks.height, suitOf(L) || ''), mat);
  skin.bind(new THREE.Skeleton(bones, BIND.map(o => new THREE.Matrix4().makeTranslation(-o.x, -o.y, -o.z))), new THREE.Matrix4());
  skin.boundingSphere = new THREE.Sphere(new V3(0, 0.85, -0.1), 1.25);
  body.add(skin);
  const sh = new THREE.Mesh(cached('blobQuad', () => new THREE.PlaneGeometry(1.4, 1.4)), cached('blobMat', () => shared(contactShadowMaterial())));
  sh.rotation.x = -Math.PI / 2; sh.position.set(0, 0.02, -0.09); sh.scale.set(0.45, 1.45, 1);
  group.add(sh);
  const rel = anchors(D);
  function apply(O) {
    bike.rotation.z = O.roll;
    poseBones(O, D, bn, rel);
  }
  return {
    group, apply, body,
    setLook: (L2) => { mat = lowMaterial(L2); bike.material = mat; skin.material = mat; if (L2.socks.height !== L.socks.height) { skin.geometry = lowBody(L2.socks.height, suitOf(L2) || ''); } L = L2; },
    dispose: () => {},
  };
}

// --------------------------------------------------------- glTF rider body --
// If ~/.simbici/models/rider.glb (or .gltf) exists, the local server lists it at /api/models and
// serves it under /models/. It must be a rigged humanoid with Mixamo-style bone names (see
// docs/riding.md); it is scaled to the look's leg length and posed by the same IK as the built-in body.
let MODEL = null;
export function riderModel() {
  if (MODEL) return MODEL;
  MODEL = (async () => {
    try {
      const r = await fetch('/api/models');
      if (!r.ok) return null;
      const j = await r.json();
      if (!j || !j.rider) return null;
      const { GLTFLoader } = await import('./vendor/jsm/loaders/GLTFLoader.js');
      const gltf = await new GLTFLoader().loadAsync('/models/' + encodeURIComponent(j.rider));
      return gltf.scene;
    } catch (e) {
      console.warn('simbici: rider model not loaded:', e);
      return null;
    }
  })();
  return MODEL;
}

const BONES = {
  hips: 'Hips', spine: 'Spine', chest: 'Spine2', chest1: 'Spine1', neck: 'Neck', head: 'Head',
  lUp: 'LeftUpLeg', lLeg: 'LeftLeg', lFoot: 'LeftFoot', rUp: 'RightUpLeg', rLeg: 'RightLeg', rFoot: 'RightFoot',
  lArm: 'LeftArm', lFore: 'LeftForeArm', lHand: 'LeftHand', rArm: 'RightArm', rFore: 'RightForeArm', rHand: 'RightHand',
};
function findBones(scene) {
  const byName = new Map();
  scene.traverse(o => { if (o.isBone || o.type === 'Bone' || o.isObject3D) { const n = o.name.replace(/^.*[:|]/, '').replace(/^mixamorig/, ''); if (!byName.has(n)) byName.set(n, o); } });
  const out = {};
  for (const [k, n] of Object.entries(BONES)) out[k] = byName.get(n) || null;
  if (!out.chest) out.chest = out.chest1 || out.spine;
  const need = ['hips', 'spine', 'neck', 'head', 'lUp', 'lLeg', 'lFoot', 'rUp', 'rLeg', 'rFoot', 'lArm', 'lFore', 'lHand', 'rArm', 'rFore', 'rHand'];
  const missing = need.filter(k => !out[k]);
  return missing.length ? { missing } : out;
}

function attachModel(variant, scene, D) {
  const bones = findBones(scene);
  if (bones.missing) { console.warn('simbici: rider model is missing bones:', bones.missing.join(', ')); return null; }
  const holder = new THREE.Group();
  holder.add(scene);
  variant.group.add(holder);
  scene.updateWorldMatrix(true, true);
  const wp = (b) => b.getWorldPosition(new V3());
  // face -z (glTF characters usually face +z: their left leg is then at +x)
  if (wp(bones.lUp).x > wp(bones.hips).x) scene.rotation.y = Math.PI;
  scene.updateWorldMatrix(true, true);
  const legLen = (wp(bones.lUp).distanceTo(wp(bones.lLeg)) + wp(bones.lLeg).distanceTo(wp(bones.lFoot)));
  holder.scale.setScalar(legLen > 0 ? (D.thigh + D.shin) / legLen : 1);
  scene.traverse(o => { if (o.isMesh) { o.castShadow = true; o.frustumCulled = false; } });
  const rest = new Map();
  for (const b of Object.values(bones)) if (b && !rest.has(b)) rest.set(b, b.quaternion.clone());
  variant.body.visible = false;
  // each aimed bone: its rest direction (to the child joint) in its own space
  const restDir = (b, c) => {
    b.updateWorldMatrix(true, false);
    const d = wp(c).sub(wp(b)).normalize();
    const q = b.getWorldQuaternion(new THREE.Quaternion()).invert();
    return d.applyQuaternion(q);
  };
  const chains = [['spine', 'neck'], ['neck', 'head'], ['lUp', 'lLeg'], ['lLeg', 'lFoot'], ['rUp', 'rLeg'], ['rLeg', 'rFoot'],
    ['lArm', 'lFore'], ['lFore', 'lHand'], ['rArm', 'rFore'], ['rFore', 'rHand']].map(([a, b]) => [bones[a], restDir(bones[a], bones[b])]);
  const hipsLocal = bones.hips.position.clone();
  const tq = new THREE.Quaternion(), pq = new THREE.Quaternion(), wq = new THREE.Quaternion(), dir = new V3(), tgt = new V3(), tmpA = new V3(), tmpB = new V3();
  const aim = (bone, rd, from, to) => {
    bone.parent.updateWorldMatrix(true, false);
    bone.parent.getWorldQuaternion(pq);
    wq.copy(pq).multiply(bone.quaternion);
    dir.copy(rd).applyQuaternion(wq);
    variant.group.localToWorld(tmpA.copy(from)); variant.group.localToWorld(tmpB.copy(to));
    tgt.subVectors(tmpB, tmpA).normalize();
    tq.setFromUnitVectors(dir, tgt);
    wq.premultiply(tq);
    bone.quaternion.copy(pq.invert().multiply(wq));
    bone.updateWorldMatrix(false, false);
  };
  holder.updateWorldMatrix(true, true);
  const lens = chains.map(([b], k) => (k >= 2 ? wp(b).distanceTo(wp([bones.lLeg, bones.lFoot, bones.rLeg, bones.rFoot, bones.lFore, bones.lHand, bones.rFore, bones.rHand][k - 2])) : 0));
  const _q = new V3(), root = new V3(), end = new V3(), mid = new V3();
  const toLocal = (v) => variant.group.worldToLocal(v);
  function limb(k, target, pole) {
    const [b1, rd1] = chains[k], [, rd2] = chains[k + 1];
    b1.parent.updateWorldMatrix(true, false);
    toLocal(b1.getWorldPosition(root));
    end.copy(target);
    ik(root, end, lens[k] / variant.group.getWorldScale(tmpA).x, lens[k + 1] / tmpA.x, pole, mid);
    aim(b1, rd1, root, mid);
    aim(chains[k + 1][0], rd2, mid, end);
  }
  return function apply(O) {
    for (const [b, q] of rest) b.quaternion.copy(q);
    bones.hips.position.copy(hipsLocal);
    // pelvis: move the hips bone so the hip joints sit where the built-in body's do
    holder.updateWorldMatrix(true, true);
    const mid = wp(bones.lUp).add(wp(bones.rUp)).multiplyScalar(0.5);
    const want = variant.group.localToWorld(tmpA.addVectors(O.legs[0].hip, O.legs[1].hip).multiplyScalar(0.5));
    const delta = want.sub(mid);
    const hw = wp(bones.hips).add(delta);
    bones.hips.parent.worldToLocal(hw);
    bones.hips.position.copy(hw);
    const pts = { spine: [O.hip, O.shoulder], neck: [O.shoulder, O.neck], head: null };
    aim(chains[0][0], chains[0][1], pts.spine[0], pts.spine[1]);
    aim(chains[1][0], chains[1][1], O.shoulder, O.head);
      // limbs: two-bone IK on the model's own bone lengths, from where its hips and shoulders
    // really are to the ankles on the pedals and the wrists on the bars
    for (let i = 0; i < 2; i++) {
      const side = i ? 1 : -1, J = O.legs[i], A = O.arms[i];
      limb(2 + 2 * i, J.ankle, _q.set(side * 0.12, 0.1, -1));
      limb(6 + 2 * i, A.wrist, _q.set(side * 0.6, -1, 0.35));
    }
    bones.head.rotation.y += O.headRot.y;
  };
}

// ------------------------------------------------------------------ rider --
const STRUCT = (L) => JSON.stringify([L.body, L.bike.wheels, L.helmet.shape, L.ponytail, kitKey(L.kit)]);

// The look the 3D rider wears: on the track, with its equipment (kit) and the track helmet.
function withKit(look, kit) {
  if (!kit) return look;
  return { ...look, helmet: { ...look.helmet, shape: kit.helmet === 'aero' ? 'tt' : 'road', color: kit.helmetColor || look.helmet.color }, kit };
}

export function makeRider(opts = {}) {
  let road = normalizeLook(opts.look || DEFAULT_LOOK);
  let kit = opts.track || null;
  let look = withKit(road, kit);
  let D = dims(look);
  const root = new THREE.Group();
  const motion = new Motion(D);
  const lod = opts.lod ? { near: DETAILS.includes(opts.lod.near) ? opts.lod.near : 'high', far: DETAILS.includes(opts.lod.far) ? opts.lod.far : 'low', at: opts.lod.at || 40 } : null;
  let detail = lod ? lod.near : (DETAILS.includes(opts.detail) ? opts.detail : 'high');
  const variants = {};
  let active = null, model = null, modelApply = null;
  const fade = opts.fade > 0 && opts.fade < 1 ? opts.fade : 0;
  let shadow = !fade;

  const build = (d) => (d === 'low' ? buildLow(look, D) : buildFull(d, look, D));
  // shadow-map casting on the parts that cast one (the blob underneath is always there)
  const castShadows = (v) => v.group.traverse(o => { if (o.isMesh) o.castShadow = shadow && !!o.userData.caster; });
  // see-through: a rider's own materials fade in place (once); shared ones get a faded copy
  const fadedCopies = new Map();
  const fadeVariant = (v) => v.group.traverse(o => {
    if (!o.isMesh || !o.material) return;
    let m = o.material;
    if (m.userData.shared) {
      if (!fadedCopies.has(m)) { const c = m.clone(); c.userData = {}; fadedCopies.set(m, c); }
      m = o.material = fadedCopies.get(m);
    }
    if (m.userData.faded) return;
    m.userData.faded = fade;                         // the factor (rider.js materials() keeps it on a new look)
    m.transparent = true; m.depthWrite = false;
    m.opacity = (m.opacity ?? 1) * fade;
  });
  function variant(d) {
    if (!variants[d]) {
      variants[d] = build(d);
      castShadows(variants[d]);
      if (fade) fadeVariant(variants[d]);
      root.add(variants[d].group);
      if (d !== 'low' && model && d === detail) modelApply = attachModel(variants[d], model, D);
    }
    return variants[d];
  }
  function show(d) {
    detail = d;
    active = variant(d);
    for (const k of Object.keys(variants)) variants[k].group.visible = variants[k] === active;
    root.userData.detail = d;
    active.apply(motion.pose);
  }
  function rebuild() {
    for (const k of Object.keys(variants)) { root.remove(variants[k].group); variants[k].dispose(); delete variants[k]; }
    modelApply = null;
    show(detail);
  }

  motion.step(0, 0, 0);
  show(detail);

  const U = root.userData;
  U.update = (speed, cadence, dt, grade = 0, wkg = 3) => {
    motion.step(speed, cadence, dt, grade, wkg);
    active.apply(motion.pose);
    if (modelApply && active === variants[detail] && detail !== 'low') modelApply(motion.pose);
  };
  const wear = (nextRoad, nextKit) => {
    const next = withKit(nextRoad, nextKit);
    const structural = STRUCT(next) !== STRUCT(look);
    road = nextRoad; kit = nextKit; look = next;
    if (structural) { D = dims(look); motion.setDims(D); motion.step(0, 0, 0); rebuild(); }
    else for (const v of Object.values(variants)) { v.setLook(look); if (fade) fadeVariant(v); }
  };
  U.setLook = (l) => wear(normalizeLook(l), kit);
  // on the velodrome: track-kit.js trackEquipment(look, event, gear); null: the road bike
  U.setTrack = (eq) => wear(road, eq && typeof eq === 'object' ? eq : null);
  U.trackKit = () => (kit ? { ...kit } : null);
  U.getLook = () => JSON.parse(JSON.stringify(road));
  U.setKit = (primary, secondary) => U.setLook(kitLook(primary, secondary, look));   // the old two jersey colours
  U.posture = () => motion.posture;
  U.pose = () => motion.pose;                       // joint positions (rider space), for tests and tools
  U.force = (p) => motion.force(p);                 // for screenshots and tests
  U.setBraking = (on) => { motion.braking = !!on; };   // braking for a bend: hands on the drops
  U.gesture = (g) => motion.gesture(g);
  U.setDetail = (d) => { if (DETAILS.includes(d) && d !== detail) show(d); };
  // free the GPU side (materials, canvas textures) of a rider that is gone for good
  U.dispose = () => {
    for (const k of Object.keys(variants)) { root.remove(variants[k].group); variants[k].dispose(); delete variants[k]; }
    for (const m of fadedCopies.values()) m.dispose();
    fadedCopies.clear();
    active = null; modelApply = null;
  };
  U.setShadow = (on) => { on = !!on && !fade; if (on !== shadow) { shadow = on; for (const v of Object.values(variants)) castShadows(v); } };
  // pick the detail by distance (pass the camera or a distance in metres); with hysteresis
  U.lod = (cam) => {
    if (!lod) return detail;
    const dist = typeof cam === 'number' ? cam : cam.position.distanceTo(root.getWorldPosition(_p));
    const want = dist > lod.at * (detail === lod.far ? 0.9 : 1.1) ? lod.far : lod.near;
    if (want !== detail) show(want);
    return detail;
  };
  if (opts.model) {
    U.ready = riderModel().then(scene => {
      if (!scene) return false;
      model = scene;
      if (detail !== 'low') modelApply = attachModel(variants[detail], model, D);
      return !!modelApply;
    });
  }
  return root;
}

// A low-poly cyclist for riders far from the camera: one small geometry (about 400 triangles)
// drawn many times with THREE.InstancedMesh. Vertex colours: the jersey and helmet are white,
// so the instance colour (the rider's kit) tints them; wheels, frame and shorts stay dark.
export function figureGeometry() {
  const parts = [];
  const add = (geo, colour, { pos = [0, 0, 0], rot = [0, 0, 0], scale = [1, 1, 1] } = {}) => {
    const m = new THREE.Matrix4().compose(new THREE.Vector3(...pos),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(...rot)), new THREE.Vector3(...scale));
    parts.push([(geo.index ? geo.toNonIndexed() : geo).applyMatrix4(m), new THREE.Color(colour)]);
  };
  const wheel = new THREE.TorusGeometry(WHEEL_R - 0.02, 0.03, 4, 12);
  add(wheel, 0x1c1c1c, { pos: REAR_AXLE.toArray(), rot: [0, Math.PI / 2, 0] });
  add(wheel, 0x1c1c1c, { pos: [0, WHEEL_R, -0.585], rot: [0, Math.PI / 2, 0] });   // front axle, ~99 cm wheelbase
  const bar = new THREE.BoxGeometry(1, 1, 1);
  add(bar, 0x303030, { pos: [0, 0.6, -0.1], rot: [0.35, 0, 0], scale: [0.05, 0.05, 0.75] });    // frame
  add(bar, 0x1a1a1a, { pos: [0, 0.62, 0.1], scale: [0.2, 0.62, 0.16] });                         // legs
  add(bar, 0xffffff, { pos: [0, 1.17, -0.06], rot: [-1.0, 0, 0], scale: [0.36, 0.56, 0.22] });   // torso
  add(bar, 0xffffff, { pos: [0, 1.06, -0.36], rot: [0.55, 0, 0], scale: [0.42, 0.07, 0.07] });   // arms
  add(new THREE.IcosahedronGeometry(0.13, 0), 0xffffff, { pos: [0, 1.5, -0.36] });               // helmet
  const n = parts.reduce((a, [g]) => a + g.attributes.position.count, 0);
  const pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
  let o = 0;
  for (const [g, c] of parts) {
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++, o++) {
      pos[o * 3] = p.getX(i); pos[o * 3 + 1] = p.getY(i); pos[o * 3 + 2] = p.getZ(i);
      col[o * 3] = c.r; col[o * 3 + 1] = c.g; col[o * 3 + 2] = c.b;
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  geo.computeVertexNormals();
  return geo;
}

// Riders with level of detail: full detail up close, cheap far away. Call obj.userData.lod(camera)
// each frame (or now and then).
export const makeLodRider = (opts = {}) => makeRider({ ...opts, lod: { near: 'high', far: 'low', at: 40, ...(opts.lod || {}) } });

// A small turntable preview of a look (the Rider tab). One WebGL context, made on first use and
// rendering only while the element is on screen.
export function mountRiderPreview(el, look) {
  const canvas = document.createElement('canvas');
  canvas.className = 'look-canvas';
  el.appendChild(canvas);
  let renderer;
  try { renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }); } catch { return { setLook() {}, dispose() {} }; }
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 0.6;
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  const scene = new THREE.Scene();
  const sun = new THREE.DirectionalLight(0xfff1dc, 2.8); sun.position.set(-2, 4, 3);
  scene.add(sun, new THREE.HemisphereLight(0xcfe3ff, 0x4a4030, 1.2));
  const cam = new THREE.PerspectiveCamera(30, 1, 0.1, 20);
  const rider = makeRider({ look });
  scene.add(rider);
  let a = 0.6, alive = true, last = performance.now();
  const loop = (t) => {
    if (!alive) return;
    requestAnimationFrame(loop);
    if (!el.isConnected || el.offsetParent === null) { last = t; return; }
    const w = el.clientWidth || 200, h = el.clientHeight || 200;
    if (canvas.width !== Math.round(w * renderer.getPixelRatio())) { renderer.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix(); }
    const dt = Math.min(0.05, (t - last) / 1000); last = t;
    a += dt * 0.35;
    rider.userData.update(8, 85, dt, 0, 3);
    cam.position.set(Math.sin(a) * 3.6, 1.45, Math.cos(a) * 3.6);
    cam.lookAt(0, 0.8, -0.1);
    renderer.render(scene, cam);
  };
  requestAnimationFrame(loop);
  return {
    setLook: (l) => rider.userData.setLook(l),
    setTrack: (eq) => rider.userData.setTrack(eq),
    dispose: () => { alive = false; renderer.dispose(); renderer.forceContextLoss(); canvas.remove(); },
  };
}
