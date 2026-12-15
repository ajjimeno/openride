// The rider's body as one skinned mesh: a spine chain (pelvis, chest, neck) with the head, two
// legs and two arms with gloved hands. Each chain is a loft of anatomical cross-sections laid
// out straight in the bind pose; rider.js drives the bones from its IK joints, so the knees,
// elbows, hips and shoulders bend smoothly instead of being separate tubes meeting at a seam.
//
// Bind space: every chain runs along +Y from its own origin (BIND below), with +Z on the front
// of a limb (the back of the torso) and +X to the rider's right, as orient() in rider.js lays
// out a bone. Lengths are for the nominal 1.78 m rider; bones scale for other heights.
import * as THREE from 'three';
import { mergeGeometries } from './vendor/jsm/utils/BufferGeometryUtils.js';

const V3 = THREE.Vector3;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const gauss = (x, s) => Math.exp(-(x / s) * (x / s));

// bone indices
export const BONE_NAMES = ['pelvis', 'chest', 'neck', 'head',
  'legRootL', 'thighL', 'shinL', 'legRootR', 'thighR', 'shinR',
  'armRootL', 'upperL', 'foreL', 'handL', 'armRootR', 'upperR', 'foreR', 'handR', 'footL', 'footR'];
export const B = Object.fromEntries(BONE_NAMES.map((n, i) => [n, i]));

// rest lengths (m) of the bones that stretch between two joints; LUMBAR is where the pelvis bone
// hands over to the chest bone, as a fraction of the torso (hip to the base of the neck)
export const REST = { torso: 0.62, neck: 0.053, thigh: 0.45, shin: 0.45, upper: 0.3, fore: 0.29, hand: 0.095 };
export const LUMBAR = 0.4;

// where each bone sits in the bind pose (translation only)
const LEG_X = [-1, 1], ARM_X = [-2, 2];
export const BIND = (() => {
  const o = new Array(BONE_NAMES.length);
  o[B.pelvis] = new V3(0, 0, 0);
  o[B.chest] = new V3(0, REST.torso * LUMBAR, 0);
  o[B.neck] = new V3(0, REST.torso, 0);
  o[B.head] = new V3(0, 3, 0);
  for (let i = 0; i < 2; i++) {
    const s = i ? 'R' : 'L';
    o[B['legRoot' + s]] = new V3(LEG_X[i], 0, 0);
    o[B['thigh' + s]] = new V3(LEG_X[i], 0, 0);
    o[B['shin' + s]] = new V3(LEG_X[i], REST.thigh, 0);
    o[B['armRoot' + s]] = new V3(ARM_X[i], 0, 0);
    o[B['upper' + s]] = new V3(ARM_X[i], 0, 0);
    o[B['fore' + s]] = new V3(ARM_X[i], REST.upper, 0);
    o[B['hand' + s]] = new V3(ARM_X[i], REST.upper + REST.fore, 0);
    o[B['foot' + s]] = new V3(LEG_X[i], -2, 0);
  }
  return o;
})();

// ------------------------------------------------------------- cross-sections --
// Ring: [y, rx, zp, zn, ox = 0, oz = 0, n = 2]: half-width, depth on the +z and -z side, an
// offset, and a superellipse exponent (2 = an ellipse, higher = squarer). ox is towards the
// outside of a limb (mirrored for the left side).
const TORSO = [
  [-0.146, 0.004, 0.004, 0.004, 0, -0.03], [-0.144, 0.03, 0.026, 0.022, 0, -0.022], [-0.138, 0.06, 0.05, 0.04, 0, -0.012], [-0.124, 0.09, 0.072, 0.055, 0, 0.002],
  [-0.1, 0.12, 0.088, 0.07, 0, 0.004], [-0.07, 0.14, 0.098, 0.082], [-0.035, 0.15, 0.102, 0.088], [0.01, 0.152, 0.102, 0.092],
  [0.06, 0.146, 0.1, 0.092], [0.13, 0.137, 0.092, 0.094], [0.21, 0.138, 0.09, 0.098], [0.29, 0.146, 0.094, 0.103],
  [0.37, 0.158, 0.1, 0.106, 0, 0, 2.2], [0.44, 0.168, 0.104, 0.104, 0, 0, 2.4], [0.5, 0.172, 0.102, 0.098, 0, 0, 2.6],
  [0.545, 0.168, 0.096, 0.09, 0, 0.002, 2.8], [0.575, 0.152, 0.088, 0.076, 0, 0.006, 2.8], [0.598, 0.122, 0.078, 0.062, 0, 0.008, 2.4],
  [0.612, 0.09, 0.068, 0.052, 0, 0.006, 2.2], [0.62, 0.068, 0.06, 0.047, 0, 0.004],
];
// the neck, from the base (the torso's top ring) into the head
const NECK = [[0, 0.068, 0.06, 0.047, 0, 0.004], [0.014, 0.06, 0.055, 0.046, 0, 0.002], [0.04, 0.055, 0.051, 0.045], [0.075, 0.051, 0.05, 0.046], [0.1, 0.047, 0.045, 0.042], [0.11, 0.03, 0.03, 0.03]];
const LEG = [
  [-0.075, 0.02, 0.02, 0.02], [-0.06, 0.055, 0.045, 0.05, 0, -0.008], [-0.03, 0.078, 0.068, 0.075, 0, -0.008], [0.01, 0.086, 0.08, 0.078, 0.002, -0.004],
  [0.08, 0.086, 0.088, 0.074, 0.004], [0.16, 0.082, 0.093, 0.07, 0.005], [0.24, 0.077, 0.085, 0.066, 0.003], [0.31, 0.068, 0.076, 0.058, 0],
  [0.36, 0.062, 0.067, 0.053, -0.007], [0.362, 0.064, 0.069, 0.056, -0.004], [0.385, 0.063, 0.067, 0.055, -0.004], [0.387, 0.058, 0.062, 0.051, -0.004],
  [0.42, 0.053, 0.056, 0.048, -0.003], [0.45, 0.05, 0.056, 0.046], [0.48, 0.048, 0.05, 0.047],
  [0.52, 0.049, 0.044, 0.062, -0.003], [0.58, 0.055, 0.042, 0.076, -0.006], [0.64, 0.054, 0.04, 0.074, -0.005], [0.7, 0.047, 0.037, 0.06, -0.003],
  [0.76, 0.038, 0.033, 0.043], [0.8, 0.034, 0.031, 0.036], [0.87, 0.03, 0.028, 0.03], [0.905, 0.032, 0.033, 0.034], [0.935, 0.031, 0.032, 0.032], [0.955, 0.02, 0.02, 0.02], [0.965, 0.004, 0.004, 0.004],
];
const ARM = [
  [-0.082, 0.01, 0.01, 0.01], [-0.072, 0.042, 0.044, 0.046], [-0.048, 0.064, 0.062, 0.064, 0.006], [-0.012, 0.07, 0.064, 0.064, 0.009],
  [0.03, 0.066, 0.06, 0.06, 0.009], [0.075, 0.056, 0.055, 0.054, 0.005], [0.12, 0.048, 0.056, 0.055], [0.165, 0.045, 0.053, 0.05], [0.19, 0.043, 0.048, 0.046],
  [0.1965, 0.047, 0.051, 0.05], [0.21, 0.047, 0.051, 0.05], [0.211, 0.041, 0.045, 0.043],
  [0.24, 0.039, 0.044, 0.041], [0.275, 0.036, 0.036, 0.038], [0.3, 0.036, 0.031, 0.041], [0.322, 0.042, 0.037, 0.042, 0.006],
  [0.352, 0.048, 0.042, 0.04, 0.01], [0.39, 0.045, 0.038, 0.035, 0.007], [0.45, 0.035, 0.029, 0.027, 0.002], [0.52, 0.027, 0.02, 0.019], [0.565, 0.025, 0.017, 0.017],
  [0.6, 0.024, 0.017, 0.017], [0.61, 0.012, 0.01, 0.01],
];

// ------------------------------------------------------------------ builders --
// A loft of rings along y. uv(y, f, yr) gives the texture coordinates at height y, f round the
// ring, for the region (texture column or colour) at height yr; uv.key(y) names that region.
// w(y, x, z) gives the bone weights [[bone, w], ...], c(y, th) a colour multiplier. Where the
// region changes the ring is doubled, so the texture doesn't smear from one to the next.
function loftPart(rings, radial, { side = 1, uv, w, c = null }) {
  const pos = [], uvs = [], idx = [], sk = [], sw = [], col = [], n = radial + 1;
  let count = 0, prevKey = null, prevY = 0;
  const emit = (ring, yr) => {
    const [y, rx, zp, zn, ox = 0, oz = 0, e = 2] = ring;
    for (let j = 0; j <= radial; j++) {
      const th = j / radial * Math.PI * 2, s = Math.sin(th), co = Math.cos(th), p = 2 / e;
      const x = side * ox + rx * Math.sign(s) * Math.abs(s) ** p, z = oz + (co >= 0 ? zp : zn) * Math.sign(co) * Math.abs(co) ** p;
      pos.push(x, y, z);
      const [u, v] = uv(y, j / radial, yr);
      uvs.push(u, v);
      const ws = w(y, x * side, z);
      sk.push(ws[0][0], ws[1] ? ws[1][0] : 0, 0, 0); sw.push(ws[0][1], ws[1] ? ws[1][1] : 0, 0, 0);
      const k = c ? c(y, th, x * side, z) : 1;
      col.push(k, k, k);
    }
    count++;
  };
  for (const ring of rings) {
    const key = uv.key ? uv.key(ring[0]) : 0;
    if (prevKey !== null && key !== prevKey) emit(ring, prevY);
    emit(ring, ring[0]);
    prevKey = key; prevY = ring[0];
  }
  for (let r = 0; r < count - 1; r++)
    for (let j = 0; j < radial; j++) {
      const a = r * n + j, b = a + n;
      idx.push(a, a + 1, b, a + 1, b + 1, b);
    }
  return finish(pos, uvs, idx, sk, sw, col);
}

function finish(pos, uvs, idx, sk, sw, col) {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  g.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(sk, 4));
  g.setAttribute('skinWeight', new THREE.Float32BufferAttribute(sw, 4));
  g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  weldNormals(g);
  return g;
}

// average the normals of vertices at the same place (texture seams and doubled rings)
function weldNormals(g) {
  const p = g.attributes.position, nm = g.attributes.normal, map = new Map();
  const key = (i) => `${Math.round(p.getX(i) * 1e5)},${Math.round(p.getY(i) * 1e5)},${Math.round(p.getZ(i) * 1e5)}`;
  for (let i = 0; i < p.count; i++) { const k = key(i); let l = map.get(k); if (!l) map.set(k, l = []); l.push(i); }
  const a = new V3(), b = new V3();
  for (const l of map.values()) {
    if (l.length < 2) continue;
    a.set(0, 0, 0);
    for (const i of l) a.add(b.fromBufferAttribute(nm, i));
    a.normalize();
    for (const i of l) nm.setXYZ(i, a.x, a.y, a.z);
  }
}

// A tube along a path (fingers): r(t), uv from uvAt(t), all weight on one bone.
function tubePart(points, r, radial, segs, { uvAt, bone, c = null }) {
  const curve = new THREE.CatmullRomCurve3(points);
  const fr = curve.computeFrenetFrames(segs, false);
  const pos = [], uvs = [], idx = [], sk = [], sw = [], col = [], n = radial + 1, P = new V3();
  for (let i = 0; i <= segs; i++) {
    const t = i / segs;
    curve.getPointAt(t, P);
    const N = fr.normals[i], Bn = fr.binormals[i], rr = typeof r === 'function' ? r(t) : r;
    const [u, v] = uvAt(t);
    for (let j = 0; j <= radial; j++) {
      const th = j / radial * Math.PI * 2, co = Math.cos(th), s = Math.sin(th);
      pos.push(P.x + (N.x * co + Bn.x * s) * rr, P.y + (N.y * co + Bn.y * s) * rr, P.z + (N.z * co + Bn.z * s) * rr);
      uvs.push(u, v); sk.push(bone, 0, 0, 0); sw.push(1, 0, 0, 0);
      const k = c ? c(t) : 1; col.push(k, k, k);
    }
  }
  for (let i = 0; i < segs; i++)
    for (let j = 0; j < radial; j++) { const a = i * n + j, b = a + n; idx.push(a, a + 1, b, a + 1, b + 1, b); }
  // close the ends with a fan to the end points
  const cap = (ring, tip) => {
    const ci = pos.length / 3;
    curve.getPointAt(tip, P);
    pos.push(P.x, P.y, P.z); uvs.push(uvs[ring * n * 2], uvs[ring * n * 2 + 1]); sk.push(bone, 0, 0, 0); sw.push(1, 0, 0, 0); col.push(col[ring * n * 3], col[ring * n * 3], col[ring * n * 3]);
    for (let j = 0; j < radial; j++) { const a = ring * n + j; if (tip) idx.push(a, a + 1, ci); else idx.push(a + 1, a, ci); }
  };
  cap(segs, 1); cap(0, 0);
  return finish(pos, uvs, idx, sk, sw, col);
}

// a rigid geometry (three.js primitive) on one bone, painted one texel and tinted
function rigid(geo, bone, u, v, tint = 1) {
  if (!geo.attributes.uv) geo.setAttribute('uv', new THREE.Float32BufferAttribute(new Float32Array(geo.attributes.position.count * 2), 2));
  const n = geo.attributes.position.count;
  const uv = geo.attributes.uv;
  for (let i = 0; i < n; i++) uv.setXY(i, u, v);
  geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(new Array(n * 4).fill(0).map((_, i) => (i % 4 ? 0 : bone)), 4));
  geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute(new Array(n * 4).fill(0).map((_, i) => (i % 4 ? 0 : 1)), 4));
  const t = typeof tint === 'function' ? null : tint, col = new Float32Array(n * 3);
  const p = geo.attributes.position, q = new V3();
  for (let i = 0; i < n; i++) { const k = t ?? tint(q.fromBufferAttribute(p, i)); col[i * 3] = col[i * 3 + 1] = col[i * 3 + 2] = k; }
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  return geo;
}

// ------------------------------------------------------------------- the head --
// Head space: origin in the middle of the skull, y up, the face towards -z (as the helmet and
// glasses in rider.js). A sphere pushed into a skull with a jaw, a chin, a nose, brows, cheek
// bones, lips and eye sockets; ears; eyes, brows and lips drawn with vertex colours.
function skull(d, face = true) {
  const P = new V3(d.x * 0.078, d.y * 0.098, d.z * (d.z > 0 ? 0.103 : 0.091));
  const down = smooth(0.05, -0.75, d.y), front = smooth(0.1, -0.85, d.z);
  P.y -= 0.03 * down * (0.3 + 0.7 * front);                 // the face is long
  P.x *= 1 - 0.36 * down * (0.35 + 0.65 * front);            // the jaw is narrower than the cheeks
  P.z -= 0.01 * down * front;
  const nape = smooth(-0.35, -0.9, d.y) * smooth(-0.1, 0.5, d.z);
  P.y += 0.018 * nape; P.z -= 0.012 * nape;                // the underside of the skull, where the neck goes in
  if (!face) return P;
  const fm = smooth(-0.45, -0.9, d.z), ax = Math.abs(P.x), y = P.y;
  // nose: a ridge from between the eyes to the tip, and the wings either side of the tip
  const ridge = y < -0.04 ? smooth(-0.052, -0.04, y) : 0.3 + 0.7 * smooth(0.008, -0.04, y);
  P.z -= fm * (0.021 * gauss(P.x, 0.0105) * ridge + 0.007 * gauss(P.x, 0.017) * gauss(y + 0.043, 0.007));
  P.z -= fm * 0.007 * gauss(y - 0.021, 0.009) * gauss(ax, 0.05);                   // brow ridge
  P.z += fm * 0.008 * gauss(ax - 0.031, 0.013) * gauss(y - 0.002, 0.011);           // eye sockets
  P.x += Math.sign(P.x) * 0.006 * gauss(y + 0.022, 0.018) * smooth(-0.1, -0.6, d.z); // cheek bones
  P.z -= fm * 0.005 * gauss(P.x, 0.021) * gauss(y + 0.074, 0.008);                  // lips
  P.z -= fm * 0.006 * gauss(P.x, 0.02) * gauss(y + 0.106, 0.011);                   // chin
  return P;
}

function faceTint(P) {
  const fm = smooth(-0.06, -0.085, P.z), ax = Math.abs(P.x), y = P.y;
  let k = 1;
  if (fm > 0) {
    const eye = ((ax - 0.031) / 0.0115) ** 2 + ((y - 0.001) / 0.0058) ** 2;
    if (eye < 1) k *= 0.18 + 0.5 * eye;                                     // eyes
    k *= 1 - 0.45 * gauss(y - 0.017, 0.0035) * gauss(ax - 0.032, 0.014);    // brows
    k *= 1 - 0.18 * gauss(P.x, 0.019) * gauss(y + 0.074, 0.006);            // lips
    k *= 1 - 0.4 * gauss(P.x, 0.017) * gauss(y + 0.0755, 0.0018);           // mouth
    k *= 1 - 0.35 * gauss(ax - 0.008, 0.005) * gauss(y + 0.047, 0.003);     // nostrils
  }
  k *= 1 - 0.18 * smooth(-0.075, -0.11, y) * smooth(-0.02, 0.03, P.z);      // under the jaw
  return k;
}

// the point of the face in a direction from the middle of the skull
const onFace = (x, y) => skull(new V3(x / 0.078, y / 0.098, -1).normalize());

function headPart(detail, [u, v], helmet, dark) {
  const hi = detail === 'high';
  if (detail === 'low') {
    const g = new THREE.SphereGeometry(1, 10, 7), p = g.attributes.position, d = new V3();
    for (let i = 0; i < p.count; i++) { d.fromBufferAttribute(p, i).normalize(); const P = skull(d, false); p.setXYZ(i, P.x, P.y, P.z); }
    g.computeVertexNormals();
    const h = new THREE.SphereGeometry(0.125, 10, 5, 0, Math.PI * 2, 0, Math.PI * 0.55).scale(0.98, 0.9, 1.22).translate(0, 0.03, 0.012);
    return mergeGeometries([rigid(g, B.head, u, v), rigid(h, B.head, ...helmet)].map(clean), false);
  }
  const g = new THREE.SphereGeometry(1, hi ? 40 : 24, hi ? 30 : 16);
  const p = g.attributes.position, d = new V3();
  for (let i = 0; i < p.count; i++) { d.fromBufferAttribute(p, i).normalize(); const P = skull(d); p.setXYZ(i, P.x, P.y, P.z); }
  g.computeVertexNormals();
  const parts = [rigid(g, B.head, u, v, faceTint)];   // eyes, brows, lips
  for (const s of [-1, 1]) {
    const ear = new THREE.SphereGeometry(1, hi ? 10 : 6, hi ? 8 : 5);
    ear.scale(0.0085, 0.029, 0.019); ear.rotateX(0.2); ear.rotateY(s * 0.25); ear.translate(s * 0.077, -0.016, 0.014);
    parts.push(rigid(ear, B.head, u, v, (q) => 0.78 + 0.22 * smooth(0.07, 0.085, Math.abs(q.x))));
    // eyes and brows (too small for the vertex colours to draw), in the glove's dark texel
    const e = onFace(s * 0.031, 0.0);
    const eye = new THREE.SphereGeometry(1, 8, 5).scale(0.0105, 0.0052, 0.004).rotateZ(s * -0.08).translate(e.x, e.y, e.z + 0.0012);
    const b = onFace(s * 0.032, 0.017);
    const brow = new THREE.SphereGeometry(1, 8, 4).scale(0.014, 0.0026, 0.004).rotateZ(s * 0.12).translate(b.x, b.y, b.z - 0.0005);
    parts.push(rigid(eye, B.head, ...dark, 0.7), rigid(brow, B.head, ...dark, 0.85));
  }
  // the nose: a wedge on the ridge the skull already has
  const n = onFace(0, -0.03);
  const nose = new THREE.SphereGeometry(1, 10, 8).scale(0.0085, 0.02, 0.0085).rotateX(-0.3).translate(0, n.y - 0.002, n.z + 0.0045);
  parts.push(rigid(nose, B.head, u, v, (q) => 1 - 0.3 * smooth(-0.035, -0.05, q.y)));
  return mergeGeometries(parts.map(clean), false);
}

// short hair below the helmet (sides and back), in head space; for the hair material
export function hairGeometry(detail) {
  const hi = detail === 'high';
  const g = new THREE.SphereGeometry(1, hi ? 24 : 12, hi ? 12 : 6, Math.PI / 2 - 1.85, 3.7, 0.25, 1.8);
  const p = g.attributes.position, d = new V3();
  for (let i = 0; i < p.count; i++) {
    d.fromBufferAttribute(p, i).normalize();
    const P = skull(d, false), lift = 1.035 + 0.01 * smooth(0, -0.4, d.y);
    // down to the nape at the back, above the ears at the sides
    const side = Math.abs(d.x) ** 1.5, burn = smooth(0.05, -0.2, d.z) * side;      // sideburns in front of the ears
    p.setXYZ(i, P.x * lift, Math.max(P.y * lift + 0.002, -0.052 + 0.06 * side - 0.036 * burn), P.z * lift);
  }
  g.computeVertexNormals();
  return g;
}

// ------------------------------------------------------------------- the hands --
// Hand space: y from the wrist along the hand, +z the back of the hand, the palm towards -z;
// the fingers curl round a bar across x, under the palm. thumb: -1 or 1, the side it's on.
function handPart(detail, bone, thumb, glove, skin) {
  const hi = detail === 'high', radial = hi ? 6 : 4, segs = hi ? 6 : 4;
  if (detail === 'low') return rigid(new THREE.SphereGeometry(1, 6, 4).scale(0.04, 0.055, 0.03).translate(0, 0.05, -0.012), bone, ...glove);
  const parts = [];
  // the cuff, back of the hand and the palm
  parts.push(loftPart([[-0.022, 0.026, 0.02, 0.02], [-0.02, 0.031, 0.025, 0.024], [0.0, 0.032, 0.024, 0.023], [0.012, 0.029, 0.018, 0.02],
    [0.03, 0.037, 0.016, 0.02, 0, 0, 2.6], [0.055, 0.043, 0.015, 0.018, 0, 0, 3], [0.072, 0.043, 0.013, 0.012, 0, -0.002, 3], [0.08, 0.034, 0.008, 0.008, 0, -0.004]],
  hi ? 12 : 8, { uv: () => glove, w: () => [[bone, 1]], c: (y, th) => 1 - 0.1 * smooth(0.5, 1, -Math.cos(th)) }));
  // fingers: round a bar 3 cm across under the palm, the tips bare (track mitts)
  const C = new V3(0, 0.064, -0.03), R = 0.026;
  const fingers = [[0.029, 3.25, 0.0095], [0.01, 3.45, 0.0098], [-0.01, 3.35, 0.0094], [-0.028, 3.0, 0.0085]];
  for (const [fx, curl, fr] of fingers) {
    const x = thumb * fx, pts = [];        // the index finger next to the thumb
    for (let k = 0; k <= 6; k++) {
      const a = 0.25 + k / 6 * curl;
      pts.push(new V3(x * (1 - 0.08 * k / 6), C.y + Math.sin(a) * R, C.z + Math.cos(a) * R));
    }
    parts.push(tubePart(pts, (t) => fr * (1 - 0.25 * t), radial, segs, { bone, uvAt: (t) => (t < 0.55 ? glove : skin), c: (t) => 1 - 0.12 * t }));
  }
  // thumb: from the base of the palm, round the inside of the bar
  const tx = thumb;
  parts.push(tubePart([new V3(tx * 0.022, 0.012, -0.012), new V3(tx * 0.04, 0.032, -0.02), new V3(tx * 0.044, 0.055, -0.035), new V3(tx * 0.037, 0.07, -0.052), new V3(tx * 0.024, 0.074, -0.063)],
    (t) => 0.0125 * (1 - 0.3 * t), radial, segs, { bone, uvAt: (t) => (t < 0.6 ? glove : skin) }));
  return mergeGeometries(parts.map(clean), false);
}

function clean(g) {
  for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv', 'skinIndex', 'skinWeight', 'color'].includes(k)) g.deleteAttribute(k);
  if (!g.attributes.normal) g.computeVertexNormals();
  return g;
}

// ------------------------------------------------------------------ the body --
// at.uv(region, v, f) -> [u, v] and at.key(region, v) -> a name, from rider.js: the regions are
// the atlas columns (thigh, shin, upper, fore, hand, skin), 'jersey' (the torso: v from the hips
// to the collar, f round from the back), 'helmet' and 'shoe' (low detail only). Returns the
// bind-pose geometry, one draw call. Low detail: fewer rings, mittens, a helmet and the shoes.
export function bodyGeometry(detail, at) {
  const hi = detail === 'high', low = detail === 'low';
  const T = REST.torso, P0 = T * LUMBAR;
  const blend = (y, y0, y1, a, b) => { const t = smooth(y0, y1, y); return t <= 0 ? [[a, 1]] : t >= 1 ? [[b, 1]] : [[a, 1 - t], [b, t]]; };
  const thin = (r) => (low ? r.filter((_, i) => i % 2 === 0 || i === r.length - 1) : r);
  // region(y) -> [name, v] along a chain: a up to y0, then b (v from 0 to 1 over each); a
  // doubled ring takes the texture of the ring before it
  const mapping = (region) => {
    const f = (y, fr, yr = y) => at.uv(...region(yr), fr);
    f.key = (y) => at.key(...region(y));
    return f;
  };
  const chain = (a, b, y0, len) => mapping((y) => (y > y0 + 0.001 ? [b, clamp((y - y0) / len, 0, 1)] : [a, clamp(y / y0, 0, 1)]));
  const parts = [];
  // spine: pelvis -> chest -> neck; the jersey artwork wraps the torso (u around, v up)
  const sp = thin([...TORSO, ...NECK.slice(1).map(([y, ...r]) => [T + y, ...r])]);
  parts.push(loftPart(sp, hi ? 26 : low ? 8 : 16, {
    uv: chain('jersey', 'skin', T, 1),
    w: (y) => (y < T - 0.06 ? blend(y, P0 - 0.07, P0 + 0.07, B.pelvis, B.chest) : blend(y, T - 0.045, T + 0.01, B.chest, B.neck)),
    // a touch of shade low on the shorts (the saddle) and under the chin
    c: (y, th) => 1 - 0.12 * smooth(-0.07, -0.13, y) - 0.12 * smooth(T + 0.03, T + 0.09, y) * smooth(0.3, 1, -Math.cos(th)),
  }).translate(...BIND[B.pelvis].toArray()));
  // legs: hip -> knee -> ankle, the top held by the pelvis
  for (let i = 0; i < 2; i++) {
    const s = i ? 'R' : 'L', side = i ? 1 : -1, root = B['legRoot' + s], th = B['thigh' + s], sh = B['shin' + s];
    parts.push(loftPart(thin(LEG), hi ? 16 : low ? 6 : 10, {
      side, uv: chain('thigh', 'shin', REST.thigh, REST.shin),
      w: (y) => (y < 0.2 ? blend(y, -0.04, 0.07, root, th) : blend(y, REST.thigh - 0.035, REST.thigh + 0.035, th, sh)),
      c: (y, a, x) => 1 - 0.18 * smooth(0.06, -0.05, y) * smooth(0, -0.07, x),       // inner thigh, up by the saddle
    }).translate(...BIND[th].toArray()));
    if (low) parts.push(rigid(new THREE.BoxGeometry(0.08, 0.06, 0.24).translate(0, 0.035, 0), B['foot' + s], ...at.uv('shoe', 0.5, 0)).translate(...BIND[B['foot' + s]].toArray()));
  }
  // arms: shoulder -> elbow -> wrist, the shoulder held by the chest; gloved hands
  for (let i = 0; i < 2; i++) {
    const s = i ? 'R' : 'L', side = i ? 1 : -1, root = B['armRoot' + s], up = B['upper' + s], fo = B['fore' + s], hd = B['hand' + s];
    parts.push(loftPart(thin(ARM), hi ? 14 : low ? 6 : 9, {
      side, uv: chain('upper', 'fore', REST.upper, REST.fore),
      w: (y) => (y < 0.15 ? blend(y, -0.05, 0.05, root, up) : blend(y, REST.upper - 0.03, REST.upper + 0.03, up, fo)),
      c: (y, a, x) => 1 - 0.15 * smooth(0.03, -0.05, y) * smooth(0, -0.05, x),       // the armpit
    }).translate(...BIND[up].toArray()));
    parts.push(handPart(detail, hd, -side, at.uv('hand', 0.5, 0), at.uv('skin', 0.5, 0)).translate(...BIND[hd].toArray()));
  }
  parts.push(headPart(detail, at.uv('skin', 0.5, 0), low ? at.uv('helmet', 0.5, 0) : null, at.uv('hand', 0.5, 0)).translate(...BIND[B.head].toArray()));
  return mergeGeometries(parts.map(clean), false);
}
