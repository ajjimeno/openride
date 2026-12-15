// Name labels over riders (road races, group rides, track races): how big each is on screen,
// how faded, and which are hidden. The pure part (no DOM, no Three.js), tested under node
// (tests/test_track_js.py); world.js placeLabels applies it to the name tag sprites.
//
// A name tag is a sprite of a fixed size in the world (LABEL.worldH metres high), so a rider
// right in front of the camera got a label filling half the screen, and a bunch's labels piled
// on top of each other. Now:
//   * the size on screen is clamped between minPx and maxPx (scaled with the HUD's text size):
//     near riders' labels shrink to maxPx, far ones grow to stay readable;
//   * within `near` metres of the camera a label is hidden, and it fades in up to `fade` m;
//   * where labels overlap, the one that matters more (the rider you follow, then the nearest)
//     is shown and the others are hidden.

// worldH: the tag's height in the world (m); headM: its bottom edge above the road, just over
// a rider's head (the sprite is anchored at its bottom)
export const LABEL = Object.freeze({ worldH: 0.7, aspect: 4, headM: 1.95, minPx: 12, maxPx: 22, near: 4, fade: 9, pad: 2 });

/** Pixels per metre at `dist` metres for a camera of vertical field `fovDeg` on a canvas
 *  `heightPx` high. */
export function pxPerMetre(heightPx, fovDeg, dist) {
  return heightPx / (2 * Math.tan(fovDeg * Math.PI / 360) * Math.max(0.01, dist));
}

/** Lay out labels. items: [{ id, x, y (px: the middle of the label's bottom edge on screen,
 *  over the rider's head), dist (m from the
 *  camera), front (in front of the camera), prio (lower first: 0 for the followed rider) }].
 *  view: { width, height (px), fov (degrees), scale (text size factor, 1 normal) }.
 *  Returns a Map id -> { show, scale (times the label's size in the world), opacity, px (its
 *  height on screen) }. */
export function layoutLabels(items, view, opts = {}) {
  const o = { ...LABEL, ...opts };
  const k = view.scale || 1, minPx = o.minPx * k, maxPx = o.maxPx * k;
  const out = new Map(), boxes = [];
  const ranked = [...items].sort((a, b) => (a.prio || 0) - (b.prio || 0) || a.dist - b.dist);
  for (const it of ranked) {
    const natural = o.worldH * pxPerMetre(view.height, view.fov, it.dist);
    const px = Math.max(minPx, Math.min(maxPx, natural));
    const opacity = it.dist <= o.near ? 0 : it.dist >= o.fade ? 1 : (it.dist - o.near) / (o.fade - o.near);
    const r = { show: false, scale: px / natural, opacity, px };
    out.set(it.id, r);
    const w = px * o.aspect, h = px;
    if (!it.front || opacity < 0.05) continue;
    if (it.x + w / 2 < 0 || it.x - w / 2 > view.width || it.y < 0 || it.y - h > view.height) continue;
    const box = [it.x - w / 2 - o.pad, it.y - h - o.pad, it.x + w / 2 + o.pad, it.y + o.pad];
    if (boxes.some(b => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
    boxes.push(box);
    r.show = true;
  }
  return out;
}
