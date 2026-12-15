// Track mode's 3D view: a 250 m indoor velodrome in an empty arena, your rider (leaning with
// the banking) on the track bike in track kit for the event (track-kit.js trackEquipment), the
// derny (derny.js), your best as a ghost, the gain-a-lap marker, and in a bunch race the bots
// (the same rider model in their kit colours, with name tags laid out as on the road:
// world.js placeLabels) and the keirin's derny. Bots are only ever drawn in a race you start.
//
// It draws with the route world's renderer and camera (world.js setOverride): while a track
// ride is on (or the Track tab is open) the world hands each frame to TrackView.frame(dt).
// The track itself comes from the server (track-logic.js makeTrack): the same geometry the
// ride's physics and timing use.
import * as THREE from 'three';
import { makeRider } from './rider.js';
import { kitLook } from './look.js';
import { makeTrack, trackS, yawOf, follow, ease } from './track-logic.js';
import { trackEquipment, kitKey } from './track-kit.js';
import { makeDerny } from './derny.js';
import { nameTag, placeLabels } from './world.js';
import { LABEL } from './labels.js';

const BOT_GEAR = { chainring: 54, sprocket: 14 };
const HALF_BIKE = 0.875;          // a bot's position is its front wheel: the model sits half a bike back

const FLOOR = -0.45;              // the arena floor, below the inner edge of the track
const APRON = 3.0;                // the safety zone inside the côte d'azur (m, plan)
const RAIL_H = 1.15;              // the fence on the outer edge
const ROWS = 14, TREAD = 0.85, RISE = 0.42;   // the stands
const ROOF_H = 26;
const LINE_W = 0.05;
const LIFT = 0.006;               // painted lines sit this far off the boards

const GHOST_LOOK = kitLook('#8fd8ff', '#2b6f99');   // your best: a see-through rider in pale blue

// three.js point from the plan (x, y) and a height
const V = (x, y, h) => new THREE.Vector3(x, h, -y);

function woodTexture(renderer) {
  const c = document.createElement('canvas'); c.width = 1024; c.height = 512;
  const g = c.getContext('2d');
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const planks = 140, ph = c.height / planks;
  for (let i = 0; i < planks; i++) {
    const y = i * ph;
    // boards of Siberian pine: pale, a little warmer or cooler each
    let x = -rnd() * 400;
    while (x < c.width) {
      const len = 260 + rnd() * 420, tone = 0.86 + rnd() * 0.14;
      g.fillStyle = `rgb(${Math.round(222 * tone)},${Math.round(178 * tone)},${Math.round(122 * tone)})`;
      g.fillRect(x, y, len, ph);
      g.fillStyle = 'rgba(90,60,30,.35)'; g.fillRect(x + len - 1, y, 1, ph);    // the end joint
      for (let k = 0; k < 3; k++) {                                            // grain
        g.fillStyle = `rgba(120,80,40,${0.05 + rnd() * 0.06})`;
        g.fillRect(x + rnd() * len, y + rnd() * ph, 30 + rnd() * 80, 0.6);
      }
      x += len;
    }
    g.fillStyle = 'rgba(80,55,30,.22)'; g.fillRect(0, y, c.width, 0.7);        // the seam
  }
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = renderer ? renderer.capabilities.getMaxAnisotropy() : 1;
  return tex;
}

// A strip along the track between y0 and y1 (metres up the surface), from s0 to s1.
function strip(T, y0, y1, s0 = 0, s1 = T.L, { lift = 0, uv = null, step = null } = {}) {
  const st = step || T.step, n = Math.max(1, Math.round((s1 - s0) / st));
  const pos = [], uvs = [], idx = [];
  for (let i = 0; i <= n; i++) {
    const s = s0 + (s1 - s0) * i / n, p = T.at(s), b = p.bank * Math.PI / 180;
    // the surface normal: up, tilted inwards by the banking
    const nx = -Math.sin(p.heading) * Math.sin(b), ny = Math.cos(p.heading) * Math.sin(b), nh = Math.cos(b);
    for (const y of [y0, y1]) {
      const q = T.surface(s, y);
      pos.push(q[0] + nx * lift, q[2] + nh * lift, -(q[1] + ny * lift));
      if (uv) uvs.push(...uv(s, y));
    }
    // front faces up: forward then outwards is clockwise seen from above
    if (i < n) { const a = 2 * i; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  if (uv) geo.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  return geo;
}

// A ribbon through pairs of points [[a, b], ...] (three.js vectors), closed round the lap.
function ribbon(pairs, colors = null) {
  const pos = [], idx = [], col = [];
  pairs.forEach(([a, b], i) => {
    pos.push(a.x, a.y, a.z, b.x, b.y, b.z);
    if (colors) col.push(...colors[i], ...colors[i]);
    if (i < pairs.length - 1) { const k = 2 * i; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
  });
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  if (colors) geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  return geo;
}

// The gain-a-lap marker: where the bunch would be, a glowing band across the track.
function makeMarker(T) {
  const geo = strip(T, 0, T.width, -0.6, 0.6, { lift: 0.02, step: 0.3 });
  const mat = new THREE.MeshBasicMaterial({ color: 0xff8c1a, transparent: true, opacity: 0.6, depthWrite: false });
  const m = new THREE.Mesh(geo, mat);
  m.userData.geo = geo;
  return m;
}

export class TrackView {
  constructor(world, geometry, { look = null } = {}) {
    this.world = world;
    this.T = makeTrack(geometry);
    this.scene = new THREE.Scene();
    this.q = world.q || {};
    this.state = null;
    this.preview = true;
    this.me = { pos: null }; this.derny = { pos: null }; this.ghost = { pos: null }; this.bunch = { pos: null };
    this.lean = 0; this.dernyLean = 0; this.ghostLean = 0;
    this.lane = 0; this.dernyLane = 0;
    this.camPos = null; this.camLook = new THREE.Vector3();
    this.startS = 0;
    this.build();
    this.look = look; this.event = 'free'; this.gear = null; this.kitKey = '';
    this.rider = makeRider({ detail: world.riderDetail || 'high', model: true, look: look || undefined });
    this.rider.rotation.order = 'YXZ';
    this.applyKit();
    this.scene.add(this.rider);
    this.dernyObj = makeDerny({ detail: world.riderDetail === 'low' ? 'low' : 'high' });
    this.dernyObj.rotation.order = 'YXZ';
    this.dernyObj.visible = false;
    this.scene.add(this.dernyObj);
    this.ghostObj = null;
    this.marker = makeMarker(this.T);
    this.marker.visible = false;
    this.scene.add(this.marker);
    this.bots = new Map();          // bunch races: id -> { obj, tag, st, lean, lane }
  }

  // ------------------------------------------------------- race bots ---
  dropBot(b) {
    this.scene.remove(b.obj); b.obj.userData.dispose();
    this.scene.remove(b.tag); b.tag.material.map.dispose(); b.tag.material.dispose();
  }
  clearBots() { for (const b of this.bots.values()) this.dropBot(b); this.bots.clear(); }

  // The bots of a bunch race: made when they first show, moved like you between updates.
  drawBots(race, startS, riding, dt) {
    const seen = new Set(), cam = this.world.camera, tags = [];
    const near = this.world.riderDetail || 'high';
    for (const r of (race && race.riders) || []) {
      seen.add(r.id);
      let b = this.bots.get(r.id);
      if (!b) {
        const [k1, k2] = Array.isArray(r.kit) && r.kit.length === 2 ? r.kit : ['#888888', '#222222'];
        const look = kitLook(k1, k2);
        const obj = makeRider({ detail: 'low', look, track: trackEquipment(look, this.event || 'scratch', BOT_GEAR) });
        obj.rotation.order = 'YXZ';
        this.scene.add(obj);
        const tag = nameTag(r.name || '', k1);
        this.scene.add(tag);
        b = { obj, tag, st: { pos: null }, lean: 0, lane: r.lane || 0 };
        this.bots.set(r.id, b);
      }
      const v = riding ? (r.speed_kmh || 0) / 3.6 : 0;
      const pos = follow(b.st, r.pos - HALF_BIKE, v, dt);
      b.lane = ease(b.lane, r.lane || 0, 2, dt);
      this.placeOn(b.obj, trackS(startS, pos, this.T.L), b.lane, v, 'lean', dt, 0.01, b);
      const dist = cam.position.distanceTo(b.obj.position);
      b.obj.userData.setDetail(dist < 15 ? near : dist < 45 && near !== 'low' ? 'medium' : 'low');
      b.obj.userData.update(v, v > 0.5 ? v / 8.1 * 60 : 0, dt, 0, r.out ? 1.5 : 3.5);
      // over the rider's head, which leans into the banking: along the rider's up, not straight up
      b.obj.updateMatrixWorld();
      b.tag.position.set(0, LABEL.headM - 0.15, 0).applyMatrix4(b.obj.matrixWorld);   // (lower on the drops)
      tags.push({ id: r.id, tag: b.tag, pos: b.tag.position, prio: 1 });
    }
    for (const [id, b] of this.bots) if (!seen.has(id)) { this.dropBot(b); this.bots.delete(id); }
    return tags;
  }

  // the look (road + track, look.js) and the event and gear ridden: the track bike and kit
  setLook(look) {
    if (!look) return;
    const json = JSON.stringify(look);
    if (json !== this.lookJson) { this.lookJson = json; this.rider.userData.setLook(look); }
    this.look = look; this.applyKit();
  }
  setEvent(event, gear) { this.event = event; this.gear = gear; this.applyKit(); }
  applyKit() {
    const eq = trackEquipment(this.look || this.rider.userData.getLook(), this.event || 'free', this.gear);
    const key = kitKey(eq) + eq.helmetColor + eq.overshoes + eq.suit;
    if (key === this.kitKey) return;
    this.kitKey = key;
    this.rider.userData.setTrack(eq);
    if (this.ghostObj) this.ghostObj.userData.setTrack(trackEquipment(GHOST_LOOK, this.event || 'free', this.gear));
  }

  // ------------------------------------------------------------- build ---
  build() {
    const T = this.T, sc = this.scene, r = this.world.renderer;
    sc.background = new THREE.Color(0x15181d);
    sc.fog = new THREE.Fog(0x15181d, 120, 320);
    // light: a bright, even arena (rows of lamps under the roof) and a key light for shadows
    sc.add(new THREE.HemisphereLight(0xf4f7ff, 0x3a3530, 1.6));
    sc.add(new THREE.AmbientLight(0xffffff, 0.35));
    const key = this.key = new THREE.DirectionalLight(0xfff6e8, 1.6);
    const shadows = this.q.shadows || 0;
    key.castShadow = shadows > 0;
    if (shadows) {
      key.shadow.mapSize.set(shadows, shadows);
      const c = key.shadow.camera; c.left = c.bottom = -14; c.right = c.top = 14; c.near = 1; c.far = 80;
      key.shadow.bias = -0.0004; key.shadow.normalBias = 0.04;
    }
    sc.add(key, key.target);

    // the boards
    const wood = woodTexture(r);
    const boards = new THREE.Mesh(strip(T, 0, T.width, 0, T.L, { uv: (s, y) => [s / 8, y / T.width] }),
      new THREE.MeshStandardMaterial({ map: wood, roughness: 0.55, metalness: 0.0 }));
    boards.receiveShadow = true;
    sc.add(boards);
    // the côte d'azur: the blue band below the inner edge
    const cote = new THREE.Mesh(strip(T, -T.cote, 0), new THREE.MeshStandardMaterial({ color: 0x2f7fd6, roughness: 0.6 }));
    cote.receiveShadow = true;
    sc.add(cote);
    // the lines along the track: measurement (black), sprinter's (red), stayer's (blue)
    const L = this.T.geo.lines || { measurement: 0.2, sprinter: 0.85, stayer: 2.5 };
    const lineMat = (c) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.6 });
    for (const [y, c] of [[L.measurement, 0x111111], [L.sprinter, 0xd61f1f], [L.stayer, 0x1f4fd6]]) {
      sc.add(new THREE.Mesh(strip(T, y - LINE_W / 2, y + LINE_W / 2, 0, T.L, { lift: LIFT }), lineMat(c)));
    }
    // across the track: the finish line (a black line on a white band), the 200 m line (white)
    // and the two pursuit lines (red)
    const across = (s, w, c, lift = LIFT * 2) => sc.add(new THREE.Mesh(
      strip(T, -T.cote, T.width, s - w / 2, s + w / 2, { lift, step: w }), lineMat(c)));
    const m = T.marks;
    across(m.finish ?? 0, 0.72, 0xf4f4f4);
    across(m.finish ?? 0, 0.04, 0x111111, LIFT * 3);
    across(m['200m'] ?? 50, 0.04, 0xf4f4f4);
    for (const k of ['pursuit_home', 'pursuit_back']) if (m[k] != null) across(m[k], 0.04, 0xd61f1f);

    // inside: the apron (safety zone) down to the floor, and the infield
    const N = 250, inner = [], apron = [], outerEdge = [], outward = [];
    for (let i = 0; i <= N; i++) {
      const s = T.L * i / N, p = T.at(s), ox = Math.sin(p.heading), oy = -Math.cos(p.heading);
      const e = T.surface(s, -T.cote);
      const q = [e[0] - ox * APRON, e[1] - oy * APRON];
      apron.push([V(q[0], q[1], FLOOR + 0.01), V(e[0], e[1], e[2])]);
      inner.push(q);
      const o = T.surface(s, T.width);
      outerEdge.push(o); outward.push([ox, oy]);
    }
    const apronMat = new THREE.MeshStandardMaterial({ color: 0x5c6670, roughness: 0.9 });
    const ap = new THREE.Mesh(ribbon(apron), apronMat); ap.receiveShadow = true; sc.add(ap);
    const shape = new THREE.Shape(inner.map(([x, y]) => new THREE.Vector2(x, y)));
    const infield = new THREE.Mesh(new THREE.ShapeGeometry(shape, 24),
      new THREE.MeshStandardMaterial({ color: 0x3d6f8f, roughness: 0.85 }));
    infield.rotation.x = -Math.PI / 2; infield.position.y = FLOOR + 0.02; infield.receiveShadow = true;
    sc.add(infield);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(400, 400), new THREE.MeshStandardMaterial({ color: 0x4a4d52, roughness: 0.95 }));
    floor.rotation.x = -Math.PI / 2; floor.position.y = FLOOR; sc.add(floor);

    // outside: the structure under the outer edge, the fence and its rail
    const dark = new THREE.MeshStandardMaterial({ color: 0x23272e, roughness: 0.9, side: THREE.DoubleSide });
    sc.add(new THREE.Mesh(ribbon(outerEdge.map((o, i) => [V(o[0], o[1], FLOOR), V(o[0], o[1], o[2])])), dark));
    const fence = new THREE.MeshStandardMaterial({ color: 0xe9edf2, roughness: 0.7, side: THREE.DoubleSide });
    const fenceAt = (d) => outerEdge.map((o, i) => [V(o[0] + outward[i][0] * d, o[1] + outward[i][1] * d, o[2]),
      V(o[0] + outward[i][0] * d, o[1] + outward[i][1] * d, o[2] + RAIL_H)]);
    sc.add(new THREE.Mesh(ribbon(fenceAt(0.05)), fence));
    const railMat = new THREE.MeshStandardMaterial({ color: 0x9aa3ad, roughness: 0.3, metalness: 0.7 });
    const railTop = outerEdge.map((o, i) => [V(o[0] + outward[i][0] * 0.0, o[1] + outward[i][1] * 0.0, o[2] + RAIL_H),
      V(o[0] + outward[i][0] * 0.16, o[1] + outward[i][1] * 0.16, o[2] + RAIL_H)]);
    sc.add(new THREE.Mesh(ribbon(railTop), railMat));

    // the stands: rows rising from just behind the fence, empty
    const seat = [[0.13, 0.27, 0.53], [0.11, 0.23, 0.45]], tread = [0.42, 0.43, 0.45];
    const stand = (i, d, h) => {
      const o = outerEdge[i], w = outward[i];
      return V(o[0] + w[0] * d, o[1] + w[1] * d, h);
    };
    const meshes = [];
    for (let k = 0; k < ROWS; k++) {
      const d0 = 0.4 + k * TREAD, d1 = d0 + TREAD;
      const treadPairs = [], riserPairs = [];
      for (let i = 0; i <= N; i++) {
        const base = outerEdge[i][2] + RAIL_H - 0.2 + k * RISE;
        treadPairs.push([stand(i, d0, base), stand(i, d1, base)]);
        riserPairs.push([stand(i, d1, base), stand(i, d1, base + RISE)]);
      }
      meshes.push([ribbon(treadPairs), tread], [ribbon(riserPairs), seat[k % 2]]);
    }
    for (const [geo, c] of meshes) {
      sc.add(new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: new THREE.Color(...c), roughness: 0.85, side: THREE.DoubleSide })));
    }
    // the back wall up to the roof, and the roof
    const backD = 0.4 + ROWS * TREAD;
    const wall = outerEdge.map((o, i) => [stand(i, backD, o[2] + RAIL_H - 0.2 + ROWS * RISE), stand(i, backD, ROOF_H)]);
    sc.add(new THREE.Mesh(ribbon(wall), new THREE.MeshStandardMaterial({ color: 0x31363f, roughness: 0.9, side: THREE.DoubleSide })));
    const roofShape = new THREE.Shape(outerEdge.map((o, i) => new THREE.Vector2(o[0] + outward[i][0] * backD, o[1] + outward[i][1] * backD)));
    const roof = new THREE.Mesh(new THREE.ShapeGeometry(roofShape, 24), new THREE.MeshStandardMaterial({ color: 0x2a2e35, roughness: 0.95, side: THREE.DoubleSide }));
    roof.rotation.x = -Math.PI / 2; roof.position.y = ROOF_H; sc.add(roof);
    // roof trusses across the hall, and rows of lamps over the track
    const xs = outerEdge.map(o => o[0]), ys = outerEdge.map(o => o[1]);
    const span = (Math.max(...ys) - Math.min(...ys)) + 2 * backD;
    const steel = new THREE.MeshStandardMaterial({ color: 0x4b525c, roughness: 0.6, metalness: 0.5 });
    for (let x = Math.min(...xs) - 10; x <= Math.max(...xs) + 10; x += 9) {
      const b = new THREE.Mesh(new THREE.BoxGeometry(0.5, 1.4, span), steel);
      b.position.set(x, ROOF_H - 0.8, 0); sc.add(b);
    }
    const lamp = new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xfff5e0, emissiveIntensity: 2.2 });
    const lampGeo = new THREE.BoxGeometry(2.4, 0.25, 1.0);
    for (let i = 0; i < 24; i++) {
      const s = T.L * i / 24, p = T.surface(s, 3.5), a = T.at(s);
      const l = new THREE.Mesh(lampGeo, lamp);
      l.position.set(p[0], ROOF_H - 2.2, -p[1]); l.rotation.y = yawOf(a.heading);
      sc.add(l);
    }
    // the infield's middle: a light rectangle (the centre of the hall)
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2, cy = (Math.min(...ys) + Math.max(...ys)) / 2;
    this.centre = new THREE.Vector3(cx, 0, -cy);
    this.extent = { x: Math.max(...xs) - Math.min(...xs), y: Math.max(...ys) - Math.min(...ys) };
    // trackside camera spots: at the rail, eight round the lap
    this.spots = [];
    for (let i = 0; i < 8; i++) {
      const s = T.L * (i + 0.5) / 8, o = T.surface(s, T.width + 0.4);
      this.spots.push({ s, pos: new THREE.Vector3(o[0], o[2] + RAIL_H + 0.9, -o[1]) });
    }
  }

  // ------------------------------------------------------------- state ---
  setPreview(on, startS = 0) {
    this.preview = !!on;
    if (on) { this.state = null; this.startS = startS; this.me.pos = null; this.dernyObj.visible = false; this.marker.visible = false; if (this.ghostObj) this.ghostObj.visible = false; this.clearBots(); }
    this.camPos = null;
  }

  // a ride snapshot (session.py snapshot + its "track" block)
  setState(s) {
    if (!s || !s.track) return;
    this.preview = false;
    this.state = s;
    this.startS = s.track.start_s;
    this.stateAt = performance.now();
    const g = s.track.gear;
    if (s.track.event !== this.event || (g && (!this.gear || g.chainring !== this.gear.chainring || g.sprocket !== this.gear.sprocket)))
      this.setEvent(s.track.event, g ? { chainring: g.chainring, sprocket: g.sprocket } : null);
  }

  placeOn(obj, s, lane, speed, leanKey, dt, lift = 0.01, holder = this) {
    const T = this.T, y = 0.2 + lane, p = T.at(s), q = T.surface(s, y);
    const b = p.bank * Math.PI / 180;
    // a little off the boards along the surface's normal
    obj.position.set(q[0] - Math.sin(p.heading) * Math.sin(b) * lift, q[2] + Math.cos(b) * lift, -(q[1] + Math.cos(p.heading) * Math.sin(b) * lift));
    const want = T.lean(s, speed, lane) * Math.PI / 180;
    holder[leanKey] = dt ? ease(holder[leanKey], want, 3, dt) : want;
    obj.rotation.set(0, yawOf(p.heading), holder[leanKey]);
    return p;
  }

  frame(dt) {
    const w = this.world, cam = w.camera, r = w.renderer;
    if (!r) return;
    const T = this.T, st = this.state, tr = st && st.track;
    const riding = !!st && st.state === 'riding';
    const v = riding ? (st.speed_kmh || 0) / 3.6 : 0;
    // me
    let s;
    if (tr) {
      const pos = follow(this.me, tr.pos, v, dt);
      this.lane = ease(this.lane, tr.lane || 0, 2, dt);
      s = trackS(tr.start_s, pos, T.L);
    } else s = this.startS;
    this.placeOn(this.rider, s, this.lane, v, 'lean', dt);
    this.rider.userData.update(v, riding ? st.cadence || 0 : 0, dt, 0, riding ? st.wkg || 0 : 0);
    // the derny (pacing you, or the keirin's)
    const race = tr && tr.race;
    const d = tr && (tr.derny || (race && race.derny));
    this.dernyObj.visible = !!d;
    if (d) {
      const dv = (d.speed_kmh || 0) / 3.6 * (riding ? 1 : 0);
      const pos = follow(this.derny, d.pos, dv, dt);
      this.dernyLane = ease(this.dernyLane, d.lane || 0, 2, dt);
      // its front is at pos: the model's centre half its length back
      this.placeOn(this.dernyObj, trackS(tr.start_s, pos - 1.05, T.L), this.dernyLane, dv, 'dernyLean', dt);
      this.dernyObj.userData.update(dv, dt, cam.position.distanceTo(this.dernyObj.position));
    }
    // your best, as a ghost
    const gp = tr && tr.ghost_pos;
    if (gp != null) {
      if (!this.ghostObj) {
        this.ghostObj = makeRider({ detail: 'low', fade: 0.45, look: GHOST_LOOK, track: trackEquipment(GHOST_LOOK, this.event, this.gear) });
        this.ghostObj.rotation.order = 'YXZ';
        this.ghostObj.renderOrder = 2;
        this.scene.add(this.ghostObj);
      }
      this.ghostObj.visible = true;
      const prev = this.ghost.pos;
      const gpos = follow(this.ghost, gp, v, dt);
      const gv = prev == null ? v : Math.max(0, (gpos - prev) / Math.max(dt, 1e-3));
      this.placeOn(this.ghostObj, trackS(tr.start_s, gpos, T.L), 0.6, gv, 'ghostLean', dt);
      this.ghostObj.userData.update(gv, gv > 0.5 ? 100 : 0, dt, 0, 3);
    } else if (this.ghostObj) this.ghostObj.visible = false;
    // the gain-a-lap marker (no riders: just where the bunch is)
    const bp = d && d.bunch_pos;
    this.marker.visible = bp != null;
    if (bp != null) {
      const pos = follow(this.bunch, bp, (d.speed_kmh || 0) / 3.6, dt);
      const ms = trackS(tr.start_s, pos, T.L);
      // a band across the curved, banked surface: remade where it is (a few dozen vertices)
      if (this.markerS == null || Math.abs(ms - this.markerS) > 0.15) {
        this.markerS = ms;
        this.marker.geometry.dispose();
        this.marker.geometry = strip(T, 0, T.width, ms - 0.6, ms + 0.6, { lift: 0.02, step: 0.3 });
      }
    }
    // light and camera
    const rp = this.rider.position;
    if (this.key.castShadow) {
      this.key.target.position.copy(rp);
      this.key.position.set(rp.x + 6, rp.y + 30, rp.z + 4);
    }
    this.updateCamera(dt, rp, s);
    // the bunch, after the camera: their name tags are laid out on this frame's screen
    const tags = this.drawBots(race, tr ? tr.start_s : 0, riding, dt);
    placeLabels(cam, r, tags);
    if (cam.view && cam.view.enabled && !this.preview) cam.clearViewOffset();
    const exposure = r.toneMappingExposure;
    r.toneMappingExposure = 0.95;
    r.render(this.scene, cam);
    r.toneMappingExposure = exposure;
  }

  updateCamera(dt, rp, s) {
    const w = this.world, cam = w.camera, T = this.T;
    const up = new THREE.Vector3(0, 1, 0);
    let want, look, k = 3;
    if (this.preview) {
      const t = performance.now() / 1000 * 0.05;
      const c = this.centre;
      want = new THREE.Vector3(c.x + Math.cos(t) * 62, 22, c.z + Math.sin(t) * 40);
      look = c.clone();
      const W = w.renderer.domElement.width, H = w.renderer.domElement.height;
      cam.setViewOffset(W, H, -W * 0.22, 0, W, H);
    } else {
      const mode = (w.cameraMode || 0) % 4;
      if (mode === 0) {                    // chase: behind, a little up the track
        const q = T.surface(s - 6.5, 0.2 + this.lane + 0.6);
        want = new THREE.Vector3(q[0], q[2] + 2.3, -q[1]);
        const a = T.surface(s + 10, 0.2 + this.lane);
        look = new THREE.Vector3(a[0], a[2] + 0.9, -a[1]);
      } else if (mode === 1) {             // trackside: from the rail, the next spot along
        let best = this.spots[0], bd = Infinity;
        for (const sp of this.spots) { const dd = ((sp.s - s) % T.L + T.L) % T.L; if (dd < bd) { bd = dd; best = sp; } }
        if (bd > T.L / 8 * 0.9 || this._spot == null) this._spot = best;
        if (((this._spot.s - s) % T.L + T.L) % T.L > T.L * 0.75) this._spot = best;    // passed it
        want = this._spot.pos.clone(); look = rp.clone().addScaledVector(up, 1.0); k = 20;
      } else if (mode === 2) {             // infield: a dolly in the middle, panning with you
        want = this.centre.clone().lerp(rp, 0.45).setY(2.0);
        look = rp.clone().addScaledVector(up, 1.0);
      } else {                             // high in the stands: the whole track
        want = this.centre.clone().add(new THREE.Vector3(this.extent.x * 0.15, 21, this.extent.y * 0.95));
        look = rp.clone().lerp(this.centre, 0.5);
      }
    }
    if (!this.camPos) { this.camPos = want.clone(); this.camLook.copy(look); }
    const f = 1 - Math.exp(-dt * k);
    this.camPos.lerp(want, f); this.camLook.lerp(look, f);
    cam.position.copy(this.camPos);
    cam.lookAt(this.camLook);
  }
}
