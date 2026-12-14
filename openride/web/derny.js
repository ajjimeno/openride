// The derny (track-view.js): the small motorbike that paces riders on the velodrome. A long,
// low frame on two spoked wheels, a small single-cylinder engine low in the middle, the tank
// in front of the driver, wide swept-back bars, mudguards, and the roller behind the back
// wheel that the rider's front wheel follows. The driver sits bolt upright in black leathers
// and an open helmet, arms out to the bars, feet on the pegs, and now and then looks back.
//
// Two levels of detail: 'high' (spokes, cooling fins, exhaust, goggles) and 'low' (a few boxes
// and cylinders). Each is a handful of meshes, merged per material; only the wheels and the
// driver's head move. It faces -Z like the riders; the roller is at +Z.
//
//   const d = makeDerny({ detail: 'high' });  d.userData.update(speed m/s, dt, cameraDistance)
import * as THREE from 'three';
import { mergeGeometries } from './vendor/jsm/utils/BufferGeometryUtils.js';

const V = (x, y, z) => new THREE.Vector3(x, y, z);
const WHEEL_R = 0.33;
const FRONT = V(0, WHEEL_R, -0.8), REAR = V(0, WHEEL_R, 0.44);
const ROLLER = V(0, 0.3, 0.98);
const LOW_AT = 45;               // metres: the low detail beyond this

const _up = new THREE.Vector3(0, 1, 0), _m = new THREE.Matrix4(), _q = new THREE.Quaternion();
// a cylinder from a to b (radius r, or [r at a, r at b])
function tube(a, b, r, seg = 10) {
  const [ra, rb] = Array.isArray(r) ? r : [r, r];
  const d = new THREE.Vector3().subVectors(b, a), len = d.length() || 1e-6;
  const g = new THREE.CylinderGeometry(rb, ra, len, seg).translate(0, len / 2, 0);
  _q.setFromUnitVectors(_up, d.divideScalar(len));
  return g.applyMatrix4(_m.compose(a, _q, new THREE.Vector3(1, 1, 1)));
}
function place(g, pos, rot = [0, 0, 0], scale = [1, 1, 1]) {
  return g.applyMatrix4(_m.compose(pos, _q.setFromEuler(new THREE.Euler(...rot)), new THREE.Vector3(...scale)));
}
const box = (w, h, l, pos, rot) => place(new THREE.BoxGeometry(w, h, l), pos, rot);
const ball = (r, pos, seg = 12, scale) => place(new THREE.SphereGeometry(r, seg, Math.max(6, seg * 0.7 | 0)), pos, [0, 0, 0], scale);
const across = (r, len, pos, seg = 12) => place(new THREE.CylinderGeometry(r, r, len, seg), pos, [0, 0, Math.PI / 2]);

let MATS = null;
function materials() {
  if (MATS) return MATS;
  const std = (o) => new THREE.MeshStandardMaterial(o);
  MATS = {
    frame: std({ color: 0x15171b, roughness: 0.35, metalness: 0.5 }),
    guard: std({ color: 0x15171b, roughness: 0.3, metalness: 0.5, side: THREE.DoubleSide }),
    chrome: std({ color: 0xc9ced5, roughness: 0.18, metalness: 0.95 }),
    tank: std({ color: 0xc81e1e, roughness: 0.25, metalness: 0.35 }),
    engine: std({ color: 0x8e9399, roughness: 0.45, metalness: 0.7 }),
    tyre: std({ color: 0x1b1b1d, roughness: 0.85 }),
    leather: std({ color: 0x141518, roughness: 0.42, metalness: 0.15 }),
    helmet: std({ color: 0xf1f1ee, roughness: 0.3 }),
    skin: std({ color: 0xc8987a, roughness: 0.75 }),
    glass: std({ color: 0x20262e, roughness: 0.1, metalness: 0.8 }),
  };
  return MATS;
}

// a spoked wheel (its own group, it turns): tyre, rim, hub, and spokes up close
function wheel(detail, mudguard) {
  const M = materials(), hi = detail === 'high', parts = { tyre: [], chrome: [], frame: [] };
  parts.tyre.push(place(new THREE.TorusGeometry(WHEEL_R - 0.025, 0.028, hi ? 10 : 5, hi ? 36 : 16), V(0, 0, 0), [0, Math.PI / 2, 0]));
  parts.chrome.push(place(new THREE.TorusGeometry(WHEEL_R - 0.058, 0.009, 4, hi ? 36 : 16), V(0, 0, 0), [0, Math.PI / 2, 0]));
  parts.chrome.push(across(0.045, 0.11, V(0, 0, 0), hi ? 14 : 8));
  if (hi) {
    for (let i = 0; i < 28; i++) {
      const a = i / 28 * Math.PI * 2, side = i % 2 ? 0.045 : -0.045;
      parts.chrome.push(tube(V(side, Math.cos(a + 0.2) * 0.04, Math.sin(a + 0.2) * 0.04), V(0, Math.cos(a) * (WHEEL_R - 0.065), Math.sin(a) * (WHEEL_R - 0.065)), 0.0022, 3));
    }
  }
  const g = new THREE.Group();
  for (const [k, list] of Object.entries(parts)) if (list.length) g.add(new THREE.Mesh(mergeGeometries(list), M[k]));
  const spin = new THREE.Group();
  spin.add(g);
  // the mudguard does not turn: over the top of the wheel
  // (theta: 0 at the back, pi/2 on top, pi at the front)
  const guard = mudguard ? new THREE.Mesh(place(new THREE.CylinderGeometry(WHEEL_R + 0.035, WHEEL_R + 0.035, 0.1, hi ? 20 : 10, 1, true, mudguard[0], mudguard[1]),
    V(0, 0, 0), [0, 0, Math.PI / 2]), M.guard) : null;
  return { spin, guard };
}

function build(detail) {
  const M = materials(), hi = detail === 'high', seg = hi ? 12 : 6;
  const P = Object.fromEntries(Object.keys(M).map(k => [k, []]));
  // ----- the bike: a long, low frame (a backbone over the engine and a cradle under it)
  const headTop = V(0, 0.98, -0.6), headBot = V(0, 0.78, -0.55), seat = V(0, 0.86, 0.16), bb = V(0, 0.3, 0.02);
  P.frame.push(tube(headBot, headTop, 0.032, seg));
  P.frame.push(tube(headTop.clone().add(V(0, -0.03, 0.02)), seat, 0.026, seg));                     // the backbone
  for (const s of [-1, 1]) {                                                                       // the duplex cradle
    const x = s * 0.055;
    P.frame.push(tube(headBot.clone().setX(x * 0.5), V(x, 0.3, -0.36), 0.019, seg));
    P.frame.push(tube(V(x, 0.3, -0.36), V(x, 0.26, 0.04), 0.019, seg));
    P.frame.push(tube(V(x, 0.26, 0.04), seat.clone().setX(x * 0.6).add(V(0, -0.04, 0)), 0.019, seg));
    P.frame.push(tube(V(x, 0.26, 0.04), REAR.clone().setX(s * 0.07), 0.017, seg));                // chain stays
    P.frame.push(tube(seat.clone().setX(x * 0.6).add(V(0, -0.04, 0)), REAR.clone().setX(s * 0.07), 0.016, seg));   // seat stays
    // the roller's frame: arms back from the rear axle and a strut down from the seat stays
    P.chrome.push(tube(REAR.clone().setX(s * 0.08), ROLLER.clone().setX(s * 0.27), 0.013, seg));
    P.chrome.push(tube(V(s * 0.08, 0.62, 0.36), ROLLER.clone().setX(s * 0.27), 0.011, seg));
    // the fork: two legs to the front axle (springs at the top on the girder)
    P.chrome.push(tube(headBot.clone().setX(s * 0.05), FRONT.clone().setX(s * 0.06), 0.017, seg));
    if (hi) P.chrome.push(tube(headTop.clone().setX(s * 0.05).add(V(0, 0.02, 0)), headBot.clone().setX(s * 0.05).add(V(0, -0.1, -0.02)), 0.012, 6));
    // footpegs
    P.frame.push(tube(V(s * 0.05, 0.36, -0.12), V(s * 0.22, 0.36, -0.12), 0.012, 6));
  }
  // the roller: a fat chromed bar across, behind the back wheel
  P.chrome.push(across(0.055, 0.56, ROLLER, seg + 4));
  // the engine: a crankcase low in the frame and a finned cylinder leaning forward
  P.engine.push(box(0.2, 0.2, 0.32, V(0, 0.38, -0.12)));
  P.engine.push(across(0.09, 0.22, V(0, 0.36, -0.02), seg));
  const cylA = V(0, 0.46, -0.2), cylDir = V(0, 0.9, -0.42).normalize();
  if (hi) {
    for (let i = 0; i < 7; i++) {
      const c = cylA.clone().addScaledVector(cylDir, 0.03 + i * 0.026);
      P.engine.push(place(new THREE.CylinderGeometry(0.085, 0.085, 0.01, 16), c, [-Math.atan2(cylDir.z, cylDir.y), 0, 0]));
    }
    P.engine.push(tube(cylA, cylA.clone().addScaledVector(cylDir, 0.21), 0.05, 12));
    // the exhaust: from the front of the cylinder down and back along the right to a silencer
    const ex = [cylA.clone().addScaledVector(cylDir, 0.12).add(V(0.06, 0, -0.04)), V(0.12, 0.26, -0.3), V(0.15, 0.24, 0.0), V(0.16, 0.3, 0.38)];
    for (let i = 0; i < ex.length - 1; i++) P.chrome.push(tube(ex[i], ex[i + 1], 0.017, 8));
    P.chrome.push(tube(V(0.16, 0.3, 0.24), V(0.17, 0.33, 0.52), [0.03, 0.026], 10));
    // the drive: a chainring on the left and the chain to the back wheel
    P.frame.push(place(new THREE.TorusGeometry(0.11, 0.008, 4, 24), V(-0.1, 0.32, 0.02), [0, Math.PI / 2, 0]));
    P.frame.push(tube(V(-0.1, 0.43, 0.02), V(-0.1, REAR.y + 0.06, REAR.z), 0.005, 4), tube(V(-0.1, 0.21, 0.02), V(-0.1, REAR.y - 0.06, REAR.z), 0.005, 4));
  } else P.engine.push(tube(cylA, cylA.clone().addScaledVector(cylDir, 0.21), 0.08, 8));
  // the tank, between the driver's knees, and the sprung saddle
  P.tank.push(ball(0.15, V(0, 0.98, -0.32), seg + 4, [0.75, 0.55, 1.45]));
  P.leather.push(box(0.26, 0.07, 0.3, seat.clone().add(V(0, 0.04, 0.02))));
  if (hi) for (const s of [-1, 1]) P.chrome.push(tube(V(s * 0.08, 0.82, 0.2), V(s * 0.08, 0.86, 0.3), 0.014, 6));
  // wide bars, swept back towards the driver
  const grips = [-1, 1].map(s => V(s * 0.34, 1.13, -0.33));
  P.chrome.push(tube(headTop, headTop.clone().add(V(0, 0.08, 0.02)), 0.02, seg));
  for (const s of [-1, 1]) {
    const a = headTop.clone().add(V(0, 0.08, 0.02)), b = V(s * 0.25, 1.1, -0.52);
    P.chrome.push(tube(a, b, 0.013, 8), tube(b, grips[s < 0 ? 0 : 1], 0.013, 8));
    P.frame.push(tube(grips[s < 0 ? 0 : 1].clone().add(V(0, -0.005, -0.06)), grips[s < 0 ? 0 : 1].clone().add(V(s * 0.01, 0.005, 0.04)), 0.02, 8));
  }
  if (hi) P.chrome.push(ball(0.07, headTop.clone().add(V(0, 0.02, -0.1)), 12, [1, 1, 0.7]));      // the headlamp
  // ----- the driver: bolt upright (leaning back a touch), elbows out, knees on the tank
  const hip = V(0, 0.97, 0.17), sh = V(0, 1.5, 0.21);
  P.leather.push(tube(hip, sh, [0.15, 0.19], seg));                             // the torso, broad at the shoulders
  P.leather.push(ball(0.19, sh.clone().add(V(0, -0.02, 0)), seg, [1.05, 0.5, 0.75]));
  P.leather.push(ball(0.16, hip, seg, [1, 0.7, 0.85]));
  for (const s of [-1, 1]) {
    const hipJ = V(s * 0.1, 0.96, 0.14), knee = V(s * 0.17, 0.86, -0.28), ankle = V(s * 0.17, 0.42, -0.14);
    P.leather.push(tube(hipJ, knee, [0.075, 0.062], seg), tube(knee, ankle, [0.06, 0.048], seg), ball(0.064, knee, seg));
    P.frame.push(box(0.09, 0.09, 0.24, ankle.clone().add(V(0, -0.04, -0.06))));     // the boots on the pegs
    const shJ = V(s * 0.21, 1.44, 0.2), grip = grips[s < 0 ? 0 : 1], elbow = V(s * 0.31, 1.22, -0.03);
    P.leather.push(tube(shJ, elbow, [0.055, 0.047], seg), tube(elbow, grip, [0.046, 0.038], seg), ball(0.055, shJ, seg));
    P.frame.push(ball(0.04, grip.clone().add(V(0, 0.012, 0)), 8));                 // gloves
  }
  // the head (it turns): neck, face, the open helmet with its peak, goggles
  const head = new THREE.Group();
  head.position.copy(sh).add(V(0, 0.06, 0));
  const H = { skin: [], helmet: [], glass: [], leather: [] };
  H.skin.push(tube(V(0, -0.06, 0), V(0, 0.08, -0.01), 0.055, seg), ball(0.1, V(0, 0.14, -0.02), seg, [0.9, 1.1, 1]));
  H.helmet.push(place(new THREE.SphereGeometry(0.118, seg + 4, 8, 0, Math.PI * 2, 0, Math.PI * 0.55), V(0, 0.16, 0.0), [0.15, 0, 0]));
  if (hi) {
    H.helmet.push(place(new THREE.CylinderGeometry(0.12, 0.12, 0.012, 16, 1, false, Math.PI - 0.9, 1.8), V(0, 0.15, -0.02), [-0.12, 0, 0], [1, 1, 1.15]));   // the peak
    H.glass.push(place(new THREE.CylinderGeometry(0.104, 0.104, 0.045, 16, 1, true, Math.PI - 0.8, 1.6), V(0, 0.13, -0.01)));      // goggles
    H.leather.push(place(new THREE.CylinderGeometry(0.105, 0.105, 0.016, 16, 1, true), V(0, 0.13, 0.0)));                         // the strap
  }
  for (const [k, list] of Object.entries(H)) if (list.length) head.add(new THREE.Mesh(mergeGeometries(list), M[k]));
  // ----- put it together
  const g = new THREE.Group();
  for (const [k, list] of Object.entries(P)) if (list.length) g.add(new THREE.Mesh(mergeGeometries(list), M[k]));
  const fw = wheel(detail, [1.35, 1.6]), rw = wheel(detail, [-0.1, 2.0]);
  fw.spin.position.copy(FRONT); rw.spin.position.copy(REAR);
  g.add(fw.spin, rw.spin, head);
  for (const [w, p] of [[fw, FRONT], [rw, REAR]]) if (w.guard) { w.guard.position.copy(p); g.add(w.guard); }
  g.traverse(o => { if (o.isMesh) o.castShadow = hi; });
  return { group: g, wheels: [fw.spin, rw.spin], head };
}

export function makeDerny({ detail = 'high' } = {}) {
  const root = new THREE.Group();
  const levels = {};
  const minDetail = detail === 'low' ? 'low' : 'high';
  let active = null, wheelA = 0, look = 0, lookT = 6 + Math.random() * 8, lookHold = 0, t = 0;
  const show = (d) => {
    if (!levels[d]) { levels[d] = build(d); root.add(levels[d].group); }
    for (const k of Object.keys(levels)) levels[k].group.visible = k === d;
    active = levels[d];
    root.userData.detail = d;
  };
  show(minDetail);
  root.userData.derny = true;
  // speed (m/s), dt (s), the camera's distance (m): the wheels turn, the driver glances back
  root.userData.update = (speed = 0, dt = 0, dist = 0) => {
    const want = minDetail === 'low' || dist > LOW_AT * (active === levels.low ? 0.9 : 1.1) ? 'low' : 'high';
    if (levels[want] !== active) show(want);
    t += dt;
    wheelA -= speed * dt / WHEEL_R;
    for (const w of active.wheels) w.rotation.x = wheelA;
    // now and then a look back over the shoulder at the rider on the roller
    if (lookHold > 0) { lookHold -= dt; if (lookHold <= 0) lookT = 7 + Math.random() * 10; }
    else if ((lookT -= dt) <= 0 && speed > 2) lookHold = 1.2 + Math.random() * 0.8;
    const target = lookHold > 0 ? 1.35 : Math.sin(t * 0.7) * 0.05;
    look += (target - look) * Math.min(1, dt * 4);
    active.head.rotation.set(0, look, 0);
  };
  root.userData.lookBack = () => { lookHold = 1.6; };
  return root;
}
