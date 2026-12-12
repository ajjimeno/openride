// A road cyclist on a road bike, built from primitives. The legs and arms use
// two-bone inverse kinematics, so the feet stay clipped into the pedals and the
// hands on the hoods at any cadence. The bike faces -Z, Y is up, X is to the right.
import * as THREE from 'three';

const UP = new THREE.Vector3(0, 1, 0);

// Rider and bike dimensions in metres (a ~1.78 m rider on a 56 cm frame)
const WHEEL_R = 0.336;
const REAR_AXLE = new THREE.Vector3(0, WHEEL_R, 0.405);
const FRONT_AXLE = new THREE.Vector3(0, WHEEL_R, -0.585);
const BB = new THREE.Vector3(0, 0.27, 0);
const CRANK = 0.1725;
const SADDLE = new THREE.Vector3(0, 0.935, 0.2);
const HOODS_Z = -0.5, HOODS_Y = 0.95, HOODS_X = 0.2;
const THIGH = 0.45, SHIN = 0.47, UPPER_ARM = 0.3, FOREARM = 0.29;
const HIP = new THREE.Vector3(0, 0.985, 0.18);
const SHOULDER_Y = 1.345, SHOULDER_Z = -0.25, SHOULDER_X = 0.19;

// Two-bone IK in the (z, y) plane. Returns the middle joint (knee / elbow);
// bend = -1 puts it towards the front (-z), +1 towards the back.
function ik(a, c, l1, l2, bend, out) {
  const dz = c.z - a.z, dy = c.y - a.y;
  let d = Math.hypot(dz, dy);
  d = Math.min(l1 + l2 - 1e-4, Math.max(Math.abs(l1 - l2) + 1e-4, d));
  const base = Math.atan2(dy, dz);
  const ang = Math.acos((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d));
  const t = base - bend * ang;
  return out.set(a.x + (c.x - a.x) * l1 / (l1 + l2), a.y + Math.sin(t) * l1, a.z + Math.cos(t) * l1);
}

// Stretch a unit Y-aligned mesh between two points.
const _v = new THREE.Vector3();
function span(mesh, a, b) {
  _v.subVectors(b, a);
  const len = _v.length();
  mesh.position.copy(a).addScaledVector(_v, 0.5);
  mesh.quaternion.setFromUnitVectors(UP, _v.divideScalar(len || 1));
  mesh.scale.set(1, len, 1);
}

// Jersey artwork on a small canvas, mapped onto the torso capsule. Around the capsule
// u = 0 is the back, 0.25 the right side, 0.5 the chest; v runs from hips (0) to collar (1).
function jerseyCanvas(primary, secondary) {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d');
  g.fillStyle = primary; g.fillRect(0, 0, 256, 256);
  g.fillStyle = secondary;                                   // side panels
  g.fillRect(0.17 * 256, 0, 0.16 * 256, 256); g.fillRect(0.67 * 256, 0, 0.16 * 256, 256);
  g.fillRect(0, 0, 256, 0.1 * 256);                          // collar (canvas y is flipped: v = 1 at the top row)
  g.fillStyle = 'rgba(255,255,255,0.92)';                    // chest band
  g.fillRect(0.33 * 256, 0.3 * 256, 0.34 * 256, 0.055 * 256);
  g.fillStyle = 'rgba(0,0,0,0.45)';                          // zip
  g.fillRect(0.497 * 256, 0.08 * 256, 2, 0.6 * 256);
  g.fillStyle = 'rgba(0,0,0,0.16)';                          // back pockets
  g.fillRect(0, 0.66 * 256, 0.11 * 256, 0.13 * 256); g.fillRect(0.89 * 256, 0.66 * 256, 0.11 * 256, 0.13 * 256);
  g.fillStyle = 'rgba(0,0,0,0.3)';
  for (const u of [0.89, 0.963, 0.037]) g.fillRect(u * 256 - 1, 0.66 * 256, 2, 0.13 * 256);
  g.fillRect(0, 0.79 * 256, 0.11 * 256, 2); g.fillRect(0.89 * 256, 0.79 * 256, 0.11 * 256, 2);
  return c;
}

// White shell with dark vent slots.
function helmetTexture() {
  const c = document.createElement('canvas');
  c.width = 256; c.height = 128;
  const g = c.getContext('2d');
  g.fillStyle = '#f4f4f4'; g.fillRect(0, 0, 256, 128);
  g.fillStyle = '#20242c';
  for (let i = 0; i < 8; i++) {
    const x = 16 + i * 32;
    g.beginPath(); g.ellipse(x, 52, 6, 30, 0, 0, Math.PI * 2); g.fill();
  }
  return new THREE.CanvasTexture(c);
}

function mats() {
  const std = (color, rough = 0.6, metal = 0) => new THREE.MeshStandardMaterial({ color, roughness: rough, metalness: metal });
  return {
    frame: std(0xd11f2f, 0.35, 0.3),        // red frame
    frameDark: std(0x15171b, 0.4, 0.3),
    rim: std(0x101214, 0.35, 0.2),
    tyre: std(0x1b1b1b, 0.9),
    hub: std(0xb8bcc2, 0.3, 0.8),
    alloy: std(0x9aa0a8, 0.3, 0.8),
    tape: std(0x111111, 0.8),
    jersey: std(0xff6a13, 0.65),       // sleeves (plain primary colour)
    kit: std(0xffffff, 0.65),          // torso, with the jersey artwork
    cuff: std(0x1d3557, 0.6),
    shorts: std(0x0e0f12, 0.7),
    skin: std(0xd39a76, 0.75),
    sock: std(0xf1f1f1, 0.8),
    shoe: std(0xf5f5f5, 0.4),
    shoeSole: std(0x15161a, 0.6),
    helmet: new THREE.MeshStandardMaterial({ map: helmetTexture(), roughness: 0.35 }),
    helmet2: std(0x1d3557, 0.4),
    lens: new THREE.MeshStandardMaterial({ color: 0x1a1c22, roughness: 0.1, metalness: 0.9 }),
    spoke: new THREE.LineBasicMaterial({ color: 0x777b80, transparent: true, opacity: 0.7 }),
  };
}

function tube(points, r, mat, seg = 24) {
  const curve = new THREE.CatmullRomCurve3(points);
  return new THREE.Mesh(new THREE.TubeGeometry(curve, seg, r, 8, false), mat);
}

function rod(a, b, r, mat, r2 = r) {
  const m = new THREE.Mesh(new THREE.CylinderGeometry(r2, r, 1, 10), mat);
  span(m, a, b);
  return m;
}

function wheel(M) {
  const g = new THREE.Group();
  const tyre = new THREE.Mesh(new THREE.TorusGeometry(WHEEL_R - 0.014, 0.0135, 10, 48), M.tyre);
  const rim = new THREE.Mesh(new THREE.TorusGeometry(WHEEL_R - 0.045, 0.02, 6, 48), M.rim);
  rim.scale.set(1, 1, 0.6);                                 // deep-section rim
  const hub = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.02, 0.1, 12), M.hub);
  hub.rotation.x = Math.PI / 2;
  const pts = [];
  for (let i = 0; i < 24; i++) {                            // laced spokes
    const a = i / 24 * Math.PI * 2, side = i % 2 ? 0.035 : -0.035;
    pts.push(new THREE.Vector3(Math.cos(a + 0.12) * 0.02, Math.sin(a + 0.12) * 0.02, side),
      new THREE.Vector3(Math.cos(a) * (WHEEL_R - 0.065), Math.sin(a) * (WHEEL_R - 0.065), 0));
  }
  const spokes = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), M.spoke);
  g.add(tyre, rim, hub, spokes);
  g.rotation.y = Math.PI / 2;                               // wheel plane = (z, y)
  const spin = new THREE.Group();                           // rotates around X
  spin.add(g);
  return spin;
}

function bike(M) {
  const b = new THREE.Group();
  const rear = wheel(M), front = wheel(M);
  rear.position.copy(REAR_AXLE); front.position.copy(FRONT_AXLE);
  b.add(rear, front);

  const seatTop = new THREE.Vector3(0, 0.81, 0.155);
  const headTop = new THREE.Vector3(0, 0.83, -0.43), headBot = new THREE.Vector3(0, 0.67, -0.475);
  b.add(rod(BB, seatTop, 0.017, M.frame));                  // seat tube
  b.add(rod(seatTop, headTop, 0.016, M.frame));             // top tube (slightly sloping)
  b.add(rod(BB, headBot, 0.024, M.frame, 0.02));            // down tube
  b.add(rod(headBot, headTop, 0.022, M.frame));             // head tube
  for (const s of [-1, 1]) {
    const ra = REAR_AXLE.clone().setX(s * 0.065);
    b.add(rod(BB.clone().setX(s * 0.03), ra, 0.009, M.frame));            // chain stays
    b.add(rod(seatTop.clone().setX(s * 0.015), ra, 0.008, M.frame));      // seat stays
    const fa = FRONT_AXLE.clone().setX(s * 0.05);
    b.add(rod(headBot.clone().setX(s * 0.02), fa, 0.011, M.frameDark, 0.014)); // fork
  }
  b.add(rod(seatTop, SADDLE.clone().add(new THREE.Vector3(0, -0.03, -0.01)), 0.012, M.frameDark)); // seat post
  const saddle = new THREE.Mesh(new THREE.CylinderGeometry(0.075, 0.025, 0.26, 12, 1), M.tape);
  saddle.rotation.x = Math.PI / 2; saddle.scale.set(1, 1, 0.22);
  saddle.position.copy(SADDLE).add(new THREE.Vector3(0, 0, 0.01));
  b.add(saddle);

  // stem + drop bars: tops -> ramps/hoods -> drops
  const stemEnd = new THREE.Vector3(0, 0.885, -0.53);
  b.add(rod(headTop, new THREE.Vector3(0, 0.87, -0.44), 0.016, M.frameDark), rod(new THREE.Vector3(0, 0.87, -0.44), stemEnd, 0.016, M.frameDark));
  b.add(tube([new THREE.Vector3(-0.2, 0.885, -0.53), new THREE.Vector3(0, 0.885, -0.535), new THREE.Vector3(0.2, 0.885, -0.53)], 0.013, M.tape, 8));
  for (const s of [-1, 1]) {
    b.add(tube([
      new THREE.Vector3(s * 0.2, 0.885, -0.53), new THREE.Vector3(s * 0.205, 0.89, -0.6),
      new THREE.Vector3(s * 0.21, 0.84, -0.65), new THREE.Vector3(s * 0.215, 0.77, -0.62),
      new THREE.Vector3(s * 0.215, 0.76, -0.53),
    ], 0.012, M.tape));
    const hood = new THREE.Mesh(new THREE.CapsuleGeometry(0.018, 0.06, 4, 8), M.tape);
    hood.position.set(s * HOODS_X, HOODS_Y - 0.03, HOODS_Z - 0.1); hood.rotation.x = -1.1;
    b.add(hood);
  }
  // drivetrain
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.1, 0.006, 6, 40), M.alloy);
  ring.rotation.y = Math.PI / 2; ring.position.copy(BB).setX(0.05);
  const cassette = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 0.04, 16), M.alloy);
  cassette.rotation.z = Math.PI / 2; cassette.position.copy(REAR_AXLE).setX(0.04);
  b.add(ring, cassette);
  b.add(tube([BB.clone().setX(0.05).add(new THREE.Vector3(0, 0.1, 0)), REAR_AXLE.clone().setX(0.045).add(new THREE.Vector3(0, 0.05, 0))], 0.004, M.tyre, 2));
  b.add(tube([BB.clone().setX(0.05).add(new THREE.Vector3(0, -0.1, 0)), REAR_AXLE.clone().setX(0.045).add(new THREE.Vector3(0, -0.05, 0))], 0.004, M.tyre, 2));
  const bottle = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, 0.2, 12), M.sock);
  span(bottle, new THREE.Vector3(0, 0.42, -0.19), new THREE.Vector3(0, 0.6, -0.27)); bottle.scale.y = 0.2;
  b.add(bottle);

  // cranks + pedals (animated)
  const crankArms = [], pedals = [];
  for (const s of [-1, 1]) {
    const arm = new THREE.Mesh(new THREE.BoxGeometry(0.012, 1, 0.025), M.alloy);
    const pedal = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.012, 0.09), M.tyre);
    b.add(arm, pedal);
    crankArms.push(arm); pedals.push(pedal);
  }
  return { group: b, rear, front, crankArms, pedals };
}

function limb(r1, r2, mat) {
  return new THREE.Mesh(new THREE.CylinderGeometry(r2, r1, 1, 12), mat);
}

function riderBody(M) {
  const g = new THREE.Group();
  const P = {};
  // torso: a flattened capsule from hips to shoulders
  P.torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.135, 0.36, 8, 20), M.kit);
  P.torso.scale.set(1.3, 1, 0.85);
  P.hips = new THREE.Mesh(new THREE.SphereGeometry(0.15, 16, 12), M.shorts);
  P.hips.scale.set(1.15, 0.8, 1.0);
  P.neck = limb(0.05, 0.045, M.skin);
  P.head = new THREE.Mesh(new THREE.SphereGeometry(0.095, 20, 16), M.skin);
  P.head.scale.set(0.92, 1.05, 1.08);
  const helmet = new THREE.Mesh(new THREE.SphereGeometry(0.118, 20, 12, 0, Math.PI * 2, 0, Math.PI * 0.55), M.helmet);
  helmet.scale.set(0.98, 0.9, 1.3);
  const stripe = new THREE.Mesh(new THREE.SphereGeometry(0.119, 20, 6, 0, Math.PI * 2, Math.PI * 0.47, Math.PI * 0.06), M.helmet2);
  stripe.scale.set(0.98, 0.9, 1.3);
  const glasses = new THREE.Mesh(new THREE.BoxGeometry(0.17, 0.04, 0.03), M.lens);
  glasses.position.set(0, -0.005, -0.1);
  P.head.add(helmet, stripe, glasses);
  helmet.position.y = stripe.position.y = 0.02;
  g.add(P.torso, P.hips, P.neck, P.head);

  P.legs = [-1, 1].map(s => {
    const L = {
      s, thigh: limb(0.075, 0.05, M.shorts), shin: limb(0.05, 0.035, M.skin), sock: limb(0.037, 0.035, M.sock),
      knee: new THREE.Mesh(new THREE.SphereGeometry(0.05, 10, 8), M.skin),
      calf: new THREE.Mesh(new THREE.SphereGeometry(0.05, 12, 10), M.skin),
      gripper: limb(0.054, 0.052, M.cuff),
      shoe: new THREE.Mesh(new THREE.BoxGeometry(0.075, 0.06, 0.25), M.shoe),
      sole: new THREE.Mesh(new THREE.BoxGeometry(0.078, 0.015, 0.255), M.shoeSole),
    };
    L.shoe.add(L.sole); L.sole.position.y = -0.035;
    g.add(L.thigh, L.shin, L.sock, L.knee, L.shoe, L.calf, L.gripper);
    return L;
  });
  P.arms = [-1, 1].map(s => {
    const A = {
      s, upper: limb(0.045, 0.04, M.jersey), fore: limb(0.037, 0.03, M.skin),
      elbow: new THREE.Mesh(new THREE.SphereGeometry(0.038, 8, 6), M.skin),
      hand: new THREE.Mesh(new THREE.SphereGeometry(0.036, 8, 6), M.tape),
      shoulder: new THREE.Mesh(new THREE.SphereGeometry(0.06, 10, 8), M.jersey),
      cuff: limb(0.042, 0.04, M.cuff),
    };
    g.add(A.upper, A.fore, A.elbow, A.hand, A.shoulder, A.cuff);
    return A;
  });
  return { group: g, P };
}

export function makeRider() {
  const M = mats();
  const root = new THREE.Group();
  const B = bike(M);
  const R = riderBody(M);
  root.add(B.group, R.group);
  root.traverse(o => { if (o.isMesh) o.castShadow = true; });

  // soft contact shadow
  const sh = new THREE.Mesh(new THREE.CircleGeometry(0.7, 24),
    new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.28, depthWrite: false }));
  sh.rotation.x = -Math.PI / 2; sh.position.set(0, 0.02, -0.09); sh.scale.set(0.45, 1.45, 1);
  root.add(sh);

  // jersey colours (Rider tab); the texture is redrawn, nothing else changes
  const kitTex = new THREE.CanvasTexture(jerseyCanvas('#ff6a13', '#1d3557'));
  kitTex.colorSpace = THREE.SRGBColorSpace;
  M.kit.map = kitTex;
  root.userData.setKit = (primary, secondary) => {
    kitTex.image = jerseyCanvas(primary, secondary); kitTex.needsUpdate = true;
    M.jersey.color.set(primary); M.cuff.color.set(secondary); M.helmet2.color.set(secondary);
  };

  let crank = 0.3, wheelA = 0, sway = 0, breath = 0;
  const tmp = { hip: new THREE.Vector3(), knee: new THREE.Vector3(), ankle: new THREE.Vector3(), pedal: new THREE.Vector3(),
    sh: new THREE.Vector3(), el: new THREE.Vector3(), hand: new THREE.Vector3(), a: new THREE.Vector3(), b: new THREE.Vector3() };

  // Posture: where the hips, shoulders and hands go, eased from one position to the next.
  // Seated on the hoods is the default; riders stand on steep pitches (in turns, as on a long
  // climb) and to sprint, sit up with hands on the tops on steady climbs, go to the drops when
  // riding hard and fast, and tuck with level pedals on fast descents.
  const POSTURES = {
    hoods: { hip: [0, HIP.y, HIP.z], sh: [SHOULDER_Y, SHOULDER_Z], hand: [HOODS_X, HOODS_Y, HOODS_Z - 0.06], head: 0.35 },
    tops: { hip: [0, HIP.y, HIP.z + 0.01], sh: [1.36, -0.22], hand: [0.13, 0.9, -0.53], head: 0.25 },
    drops: { hip: [0, HIP.y, HIP.z + 0.01], sh: [1.25, -0.33], hand: [0.215, 0.79, -0.585], head: 0.6 },
    stand: { hip: [0, 1.06, -0.05], sh: [1.38, -0.38], hand: [HOODS_X, HOODS_Y, HOODS_Z - 0.06], head: 0.5 },
    tuck: { hip: [0, 0.99, 0.23], sh: [1.17, -0.33], hand: [0.215, 0.79, -0.585], head: 0.85 },
  };
  const cur = { hip: new THREE.Vector3(...POSTURES.hoods.hip), sh: new THREE.Vector2(...POSTURES.hoods.sh),
    hand: new THREE.Vector3(...POSTURES.hoods.hand), head: POSTURES.hoods.head };
  let posture = 'hoods', held = 0, standW = 0, tuckW = 0, forced = null;
  let climbClock = Math.random() * 30;    // riders on the same climb don't all stand at once

  function choose(speed, cadence, grade, wkg, dt) {
    held += dt;
    const pedalling = cadence > 15;
    let want;
    if (!pedalling) want = speed > (posture === 'tuck' ? 9.5 : 12.5) ? 'tuck' : 'hoods';
    else if (wkg > 8.5 && cadence > 60) want = 'stand';                       // sprinting
    else if (grade > 0.06 && cadence < 85) {
      // on a climb: mostly seated, standing for a few pedal strokes every so often, more
      // often the steeper it gets
      climbClock += dt;
      const cycle = grade > 0.1 ? 28 : 55, up = grade > 0.1 ? 9 : 7;
      want = climbClock % cycle < up ? 'stand' : (wkg < 4.5 ? 'tops' : 'hoods');
    } else if (speed > 11 && wkg > 3) want = 'drops';
    else want = 'hoods';
    // hold a position at least a couple of seconds, so it doesn't flicker between two
    if (forced) want = forced;
    if (want !== posture && (held > 2 || forced || want === 'tuck' || posture === 'tuck')) { posture = want; held = 0; }
  }

  function pose(speed, cadence, dt, grade = 0, wkg = 3) {
    wheelA -= speed * dt / WHEEL_R;
    B.rear.rotation.x = B.front.rotation.x = wheelA;
    choose(speed, cadence, grade, wkg, dt);
    if (cadence > 5) crank += cadence / 60 * Math.PI * 2 * dt;
    else if (dt) {
      // freewheeling: bring the pedals level (right or left foot forward, whichever is nearer)
      const level = Math.round((crank - Math.PI / 2) / Math.PI) * Math.PI + Math.PI / 2;
      crank += (level - crank) * Math.min(1, dt * 2.5);
    }
    const effort = Math.min(1, cadence / 90);
    sway += ((cadence > 5 ? 1 : 0) - sway) * Math.min(1, dt * 2);
    const P = POSTURES[posture], k = dt ? 1 - Math.exp(-dt * 3.5) : 1;
    cur.hip.lerp(tmp.a.set(...P.hip), k); cur.sh.lerp(new THREE.Vector2(...P.sh), k);
    cur.hand.lerp(tmp.a.set(...P.hand), k); cur.head += (P.head - cur.head) * k;
    standW += ((posture === 'stand' ? 1 : 0) - standW) * k;
    tuckW += ((posture === 'tuck' ? 1 : 0) - tuckW) * k;

    // the bike rocks under the pedal stroke: a little seated, side to side out of the saddle,
    // while the body stays over it
    const rock = Math.sin(crank) * 0.03 * sway * effort * (1 - standW);
    const roll = -Math.sin(crank) * sway * (0.022 * effort * effort * (1 - standW) + 0.11 * standW);
    B.group.rotation.z = roll; R.group.rotation.z = roll * (0.5 + 0.5 * standW);
    const counter = -roll * standW;                     // lean the body back over the wheels
    breath += dt * (1.6 + 2.2 * effort);                    // breathing quickens with cadence
    const shoulderC = new THREE.Vector3(counter * 1.3, cur.sh.x + Math.abs(Math.cos(crank)) * (0.006 + 0.025 * standW) * sway, cur.sh.y);
    const hipC = cur.hip.clone();
    hipC.x = counter * 0.9 + Math.sin(crank) * 0.035 * standW;   // standing, the hips move over the pushing leg
    hipC.y -= Math.abs(Math.sin(crank)) * 0.02 * standW;
    span(R.P.torso, hipC.clone().add(new THREE.Vector3(0, 0.02, -0.03)), shoulderC.clone().add(new THREE.Vector3(0, -0.04, 0.02)));
    const chest = 1 + Math.sin(breath) * 0.018 * (0.3 + effort);
    R.P.torso.scale.x = 1.3 * chest; R.P.torso.scale.z = 0.85 * chest; R.P.torso.scale.y = 1;
    R.P.torso.position.x += rock * 0.5;
    R.P.hips.position.copy(hipC);
    R.P.hips.quaternion.copy(R.P.torso.quaternion);
    const neckTop = shoulderC.clone().add(new THREE.Vector3(rock, 0.08 - 0.02 * tuckW, -0.1 - 0.02 * tuckW));
    span(R.P.neck, shoulderC.clone().add(new THREE.Vector3(0, 0.02, 0.0)), neckTop);
    R.P.head.position.copy(neckTop).add(new THREE.Vector3(0, 0.07, -0.05));
    // the flatter the back, the further the head tips back to look up the road
    R.P.head.rotation.set(0.35 - (cur.head - 0.35) * 0.6, 0, rock * 2);

    // legs: hip -> knee -> ankle, foot on the pedal
    for (const L of R.P.legs) {
      const a = crank + (L.s > 0 ? 0 : Math.PI);
      const x = L.s * 0.1;
      tmp.pedal.set(x, BB.y + Math.cos(a) * CRANK, BB.z - Math.sin(a) * CRANK);
      const arm = B.crankArms[L.s > 0 ? 1 : 0], ped = B.pedals[L.s > 0 ? 1 : 0];
      span(arm, tmp.a.copy(BB).setX(L.s * 0.075), tmp.b.copy(tmp.pedal).setX(L.s * 0.075));
      arm.scale.x = arm.scale.z = 1;
      ped.position.copy(tmp.pedal).setX(L.s * 0.11);
      // ankle sits above and slightly behind the pedal spindle; the foot flattens at the bottom
      const ankleTilt = 0.25 + Math.sin(a) * 0.25;
      tmp.ankle.set(x, tmp.pedal.y + 0.07, tmp.pedal.z + 0.07 + Math.cos(ankleTilt) * 0.01);
      tmp.hip.set(hipC.x + x * 0.9, hipC.y - 0.02, hipC.z);
      ik(tmp.hip, tmp.ankle, THIGH, SHIN, 1, tmp.knee);   // knee forward
      span(L.thigh, tmp.hip, tmp.knee);
      span(L.gripper, tmp.a.copy(tmp.hip).lerp(tmp.knee, 0.8), tmp.b.copy(tmp.hip).lerp(tmp.knee, 0.86));
      const shinMid = tmp.a.copy(tmp.knee).lerp(tmp.ankle, 0.78);
      span(L.shin, tmp.knee, shinMid);
      span(L.sock, shinMid, tmp.ankle);
      L.knee.position.copy(tmp.knee);
      // calf muscle: on the back of the upper shin
      L.calf.position.copy(tmp.knee).lerp(tmp.ankle, 0.32);
      L.calf.quaternion.copy(L.shin.quaternion);
      L.calf.translateZ(0.022);
      L.calf.scale.set(0.95, 2.6, 1.05);
      L.shoe.position.copy(tmp.pedal).add(new THREE.Vector3(0, 0.045, -0.02)).setX(x);
      L.shoe.rotation.set(-0.08 - ankleTilt * 0.5, 0, 0);   // toe slightly down, more at the bottom of the stroke
    }

    // arms: shoulder -> elbow -> hands on the hoods
    for (const A of R.P.arms) {
      tmp.sh.set(A.s * SHOULDER_X + shoulderC.x + rock * 0.5, shoulderC.y - 0.02, shoulderC.z + 0.02);
      tmp.hand.set(A.s * cur.hand.x, cur.hand.y, cur.hand.z);
      ik(tmp.sh, tmp.hand, UPPER_ARM, FOREARM, -1, tmp.el); // elbow down
      tmp.el.x += A.s * 0.04;                               // elbows slightly out
      span(A.upper, tmp.sh, tmp.el);
      span(A.cuff, tmp.a.copy(tmp.sh).lerp(tmp.el, 0.8), tmp.b.copy(tmp.sh).lerp(tmp.el, 0.9));
      span(A.fore, tmp.el, tmp.hand);
      A.elbow.position.copy(tmp.el);
      A.hand.position.copy(tmp.hand);
      A.shoulder.position.copy(tmp.sh);
    }
  }
  pose(0, 0, 0);
  root.userData.update = pose;
  root.userData.posture = () => posture;
  root.userData.force = p => { forced = POSTURES[p] ? p : null; };   // for screenshots and tests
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
  add(wheel, 0x1c1c1c, { pos: FRONT_AXLE.toArray(), rot: [0, Math.PI / 2, 0] });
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
