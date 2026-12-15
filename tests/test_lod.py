"""Level of detail for the other riders (simbici/web/lod.js), run in node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "simbici" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")


def run_node(tmp_path, script: str):
    shutil.copy(WEB / "lod.js", tmp_path / "lod.mjs")
    (tmp_path / "t.mjs").write_text("import * as L from './lod.mjs';\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_detail_by_distance_with_hysteresis(tmp_path):
    out = run_node(tmp_path, """
      const b = L.LOD_BANDS.medium;            // high < 10 m, medium < 22 m
      // ride away from the camera and back, 0.25 m at a time, and record each switch
      const walk = (cap) => { let d = 'high', cur = d; const sw = [];
        for (let x = 0; x <= 60; x += 0.25) { cur = L.pickDetail(cur, x, b, cap); if (cur !== d) { sw.push([x, cur]); d = cur; } }
        for (let x = 60; x >= 0; x -= 0.25) { cur = L.pickDetail(cur, x, b, cap); if (cur !== d) { sw.push([x, cur]); d = cur; } }
        return sw; };
      // jitter around a boundary: no flicker
      let cur = 'high', flips = 0;
      for (let i = 0; i < 200; i++) { const n = L.pickDetail(cur, 10 + Math.sin(i) * 1.2, b); if (n !== cur) flips++; cur = n; }
      console.log(JSON.stringify({ out: walk('high'), capped: walk('medium'), flips,
        same: L.pickDetail('low', 3, b) === 'high' && L.pickDetail('high', 100, b) === 'low',
        quality: ['tablet', 'low', 'medium', 'high', 'nonsense'].map(q => L.lodBands(q).high),
        shadow: [L.pickShadow(false, 8, b), L.pickShadow(false, 9.5, b), L.pickShadow(true, 11, b), L.pickShadow(true, 12, b),
                 L.pickShadow(true, 1, L.LOD_BANDS.low)] }));""")
    # out: high -> medium past 10 * 1.15, medium -> low past 22 * 1.15; back in at 0.85 of each
    assert out["out"] == [[11.75, "medium"], [25.5, "low"], [18.5, "medium"], [8.5, "high"]]
    assert out["capped"] == [[0, "medium"], [25.5, "low"], [18.5, "medium"]]   # the preset's cap: never high
    assert out["flips"] <= 1
    assert out["same"]
    assert out["quality"] == [0, 0, 10, 14, 10]          # unknown quality: medium's
    assert out["shadow"] == [True, False, True, False, False]


def test_budget_keeps_the_nearest(tmp_path):
    out = run_node(tmp_path, """
      const b = L.LOD_BANDS.medium;            // at most 6 high, 12 high or medium
      const few = L.budgetBands(b, [3, 4, 5]);
      const bunch = Array.from({ length: 40 }, (_, i) => 2 + i * 0.5);    // a bunch right at the camera
      const B = L.budgetBands(b, bunch);
      let det = bunch.map(d => L.pickDetail('low', d, B));
      const count = (k) => det.filter(x => x === k).length;
      console.log(JSON.stringify({ few: [few.high, few.medium, few.shadow], B: [B.high, B.medium, B.shadow],
        high: count('high'), medium: count('medium'), low: count('low'), reuse: L.budgetBands(b, [], B).high }));""")
    assert out["few"] == [10, 22, 10]                     # under budget: the plain bands
    assert out["B"] == [4.75, 7.75, 4.75]                 # halfway between the 6th / 12th and the next
    assert out["high"] == 5 and out["medium"] == 5         # coming in from low: 15% inside each band
    assert out["high"] + out["medium"] <= 12
    assert out["reuse"] == 10                             # the reused object goes back to the bands


def test_animation_rate(tmp_path):
    out = run_node(tmp_path, """
      const b = L.LOD_BANDS.medium, dt = 1 / 60;
      const run = (dist, inView) => { const st = {}; let n = 0, t = 0;
        for (let i = 0; i < 120; i++) { const s = L.animStep(st, dt, dist, inView, b); if (s >= 0) { n++; t += s; } }
        return [n, +t.toFixed(4)]; };
      console.log(JSON.stringify({ near: run(5, true), mid: run(60, true), far: run(200, true), hidden: run(5, false) }));""")
    assert out["near"] == [120, 2.0]
    assert out["mid"] == [60, 2.0]                         # every 2nd frame, with the time of both
    assert out["far"] == [30, 2.0]
    assert out["hidden"] == [15, 2.0]                      # out of view: every 8th


def test_road_gap_wraps_on_loops(tmp_path):
    """Race distances count up lap after lap: on a 3 km loop a rider lapped (or a lap ahead)
    is on the same bit of road, so world.js draws them and ranks their detail by the wrapped gap."""
    out = run_node(tmp_path, """
      console.log(JSON.stringify([L.roadGap(1000, 4000, 3000), L.roadGap(4010, 1000, 3000), L.roadGap(5900, 4000, 3000),
        L.roadGap(2600, 4000, 3000), L.roadGap(1000, 4000, 0), L.roadGap(4500, 4000)]));""")
    assert out == [0, 10, -1100, 1600 - 3000, -3000, 500]


def test_low_detail_colours_keep_the_unlockables(tmp_path):
    """Distant (low detail) riders have one flat colour per part: an unlockable jersey pattern
    reads as its average colour, chrome / gold frames and the gold helmet keep their colour."""
    shutil.copy(WEB / "look-extras.js", tmp_path / "extras.mjs")
    shutil.copy(WEB / "i18n.js", tmp_path / "i18n.js")          # look-extras.js names its badges with t()
    shutil.copy(WEB / "storage-rename.js", tmp_path / "storage-rename.js")   # i18n.js imports it
    (tmp_path / "t.mjs").write_text("""import { flatColors } from './extras.mjs';
      const L = (pattern, finish, design) => ({ jersey: { pattern, colors: ['#ffffff', '#d7263d', '#111111'] },
        bike: { frame: '#d11f2f', finish }, helmet: { color: '#ffffff', design } });
      console.log(JSON.stringify([flatColors(L('panels', 'gloss', 'classic')), flatColors(L('polka', 'chrome', 'gold')),
        flatColors(L('stars', 'gold', 'stripe'))]));""", encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    plain, polka, stars = json.loads(r.stdout)
    assert plain == {"jersey": "#ffffff", "frame": "#d11f2f", "helmet": "#ffffff"}
    assert polka["jersey"] == "#f3bec5" and polka["helmet"] == "#d4a937"
    assert polka["frame"] not in ("#d11f2f", "#dfe3e8")            # chrome: mostly the tint
    assert stars["frame"] == "#d4a937" and stars["helmet"] == "#ffffff"
