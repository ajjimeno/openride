// The unlockable parts of the look (goals & achievements, openride/motivation.py): extra jersey
// patterns, helmet designs and frame finishes. rider.js calls these from its own drawing code
// (drawJersey, drawHelmet, materials), so everything stays procedural: canvas drawing on the
// textures rider.js already has, and material parameters. No images, nothing new to load.
import { t, fmt } from './i18n.js';

// Draws an extra jersey pattern on the jersey part of the atlas (y from 0 at the collar to
// hem at the hem). False when the pattern isn't one of these (rider.js draws its own).
export function drawJerseyExtra(g, pat, [c1, c2, c3], W, hem, H) {
  if (pat === 'polka') {                        // the climber's dots
    g.fillStyle = c2;
    const r = 0.035 * H;
    for (let row = 0, y = r * 1.6; y < hem - r * 0.5; row++, y += r * 2.6) {
      for (let x = (row % 2) * r * 1.4; x < W + r; x += r * 2.8) { g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); }
    }
    return true;
  }
  if (pat === 'pinstripe') {
    const n = 48;
    for (let i = 0; i < n; i++) { g.fillStyle = i % 4 === 0 ? c3 : c2; g.fillRect(i / n * W, 0, i % 4 === 0 ? 2 : 1.5, hem); }
    return true;
  }
  if (pat === 'split') {                        // two halves, a thin line between
    for (const x0 of [0.25 * W, 0.75 * W]) { g.fillStyle = c2; g.fillRect(x0, 0, 0.25 * W, hem); }
    g.fillStyle = c3;
    for (const x of [0.25, 0.5, 0.75, 1]) g.fillRect(x * W - 1.5, 0, 3, hem);
    return true;
  }
  if (pat === 'stars') {
    g.fillStyle = c2; g.fillRect(0, 0.28 * hem, W, 0.2 * hem);
    g.fillStyle = c3;
    for (let x = 0.04 * W; x < W; x += 0.083 * W) star(g, x, 0.38 * hem, 0.05 * hem);
    return true;
  }
  if (pat === 'rainbow') {                      // the champion's bands round the chest
    const bands = ['#2f6fd6', '#d62f2f', '#111111', '#f0c419', '#2f9e44'];
    bands.forEach((c, i) => { g.fillStyle = c; g.fillRect(0, (0.3 + i * 0.045) * hem, W, 0.045 * hem); });
    return true;
  }
  return false;
}

function star(g, x, y, r) {
  g.beginPath();
  for (let i = 0; i < 10; i++) {
    const a = -Math.PI / 2 + i * Math.PI / 5, rr = i % 2 ? r * 0.45 : r;
    g.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
  }
  g.closePath(); g.fill();
}

// Helmet designs on the shell texture (u around, 0.5 the crown; v front to back), under the vents.
export function drawHelmetDesign(g, L, w, h) {
  const d = L.helmet.design, [c1, c2] = L.jersey.colors;
  if (!d || d === 'classic') return;
  if (d === 'stripe') { g.fillStyle = c1; g.fillRect(0.44 * w, 0, 0.12 * w, h); g.fillStyle = c2; g.fillRect(0.485 * w, 0, 0.03 * w, h); }
  else if (d === 'checker') {
    const n = 16, s = w / n;
    for (let i = 0; i < n; i++) for (let j = 0; j < 2; j++) { g.fillStyle = (i + j) % 2 ? '#111111' : '#f4f4f4'; g.fillRect(i * s, h * (0.84 + j * 0.08), s, h * 0.08); }
  } else if (d === 'dots') {
    g.fillStyle = c1;
    for (let u = 0.15; u < 0.9; u += 0.1) for (let v = 0.1; v < 0.95; v += 0.17) { g.beginPath(); g.arc(u * w, (v + (u * 10 % 2 ? 0.08 : 0)) * h, 0.022 * w, 0, Math.PI * 2); g.fill(); }
  } else if (d === 'gold') {
    const gr = g.createLinearGradient(0, 0, w, 0);
    gr.addColorStop(0, '#8a6a1c'); gr.addColorStop(0.5, '#f2d16b'); gr.addColorStop(1, '#8a6a1c');
    g.fillStyle = gr; g.fillRect(0.1 * w, 0, 0.8 * w, h);
  }
}

// Frame finishes: material parameters (and for chrome / gold the colour). Gloss is rider.js's own.
const FINISH = {
  gloss: { roughness: 0.32, metalness: 0.15, clearcoat: 1 },
  matte: { roughness: 0.78, metalness: 0.05, clearcoat: 0 },
  pearl: { roughness: 0.22, metalness: 0.45, clearcoat: 1 },
  chrome: { roughness: 0.08, metalness: 1, clearcoat: 1, tint: '#dfe3e8', mix: 0.65 },
  gold: { roughness: 0.18, metalness: 1, clearcoat: 1, tint: '#d4a937', mix: 1 },
};
export function applyFinish(mat, L) {
  const f = FINISH[L.bike.finish] || FINISH.gloss;
  mat.roughness = f.roughness; mat.metalness = f.metalness;
  if ('clearcoat' in mat) mat.clearcoat = f.clearcoat;
  if (f.tint) mat.color.set(L.bike.frame).lerp(mat.color.clone().set(f.tint), f.mix);
}

// The colours the low-detail rider (rider.js, distant riders: one flat colour per part) uses
// for the jersey, frame and helmet: an unlockable pattern's average colour (how it reads from
// afar), chrome and gold frames, the gold helmet.
const COVER = { polka: 0.3, pinstripe: 0.12, split: 0.45, stars: 0.2 };   // share of the second colour
const hex = (c) => { const m = /^#([0-9a-f]{6})$/i.exec(c || ''); return m ? parseInt(m[1], 16) : 0x888888; };
const mixHex = (a, b, t) => '#' + [16, 8, 0].map(sh => Math.round(((hex(a) >> sh) & 255) * (1 - t) + ((hex(b) >> sh) & 255) * t)
  .toString(16).padStart(2, '0')).join('');
export function flatColors(L) {
  const f = FINISH[L.bike.finish] || FINISH.gloss;
  const [c1, c2] = L.jersey.colors, cover = COVER[L.jersey.pattern] || 0;
  return { jersey: cover ? mixHex(c1, c2, cover) : c1, frame: f.tint ? mixHex(L.bike.frame, f.tint, f.mix) : L.bike.frame,
           helmet: L.helmet.design === 'gold' ? '#d4a937' : L.helmet.color };
}

// A name badge (look.badge) as a small inline label, for lists of riders.
// The label on the badge, and its title (look.badges.<id> in the locale files).
export const BADGES = {
  first: '1st', century: '100', everest: '8848', climber: 'KOM', podium: 'P3', winner: 'WIN', streak: '12W', power: '4W', globe: '40K',
};
// distances in a badge's title, in the chosen units
const BADGE_PARAMS = { century: () => ({ dist: fmt.distance(100000, 0) }), globe: () => ({ dist: fmt.distance(40075000, 0) }) };
export function badgeHtml(look) {
  const b = look && BADGES[look.badge];
  return b ? ` <span class="mot-badge b-${look.badge}" title="${t(`look.badges.${look.badge}`, BADGE_PARAMS[look.badge]?.())}">${b}</span>` : '';
}
