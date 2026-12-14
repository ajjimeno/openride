"""Track mode's pure browser helpers (openride/web/track-logic.js), run in node against the
server's velodrome (openride/track/velodrome.py)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from openride.track.gearing import Gear
from openride.track.velodrome import standard

WEB = Path(__file__).resolve().parent.parent / "openride" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")


def run_node(tmp_path, script: str):
    shutil.copy(WEB / "track-logic.js", tmp_path / "track-logic.mjs")
    (tmp_path / "geo.json").write_text(json.dumps(standard().sample()), encoding="utf-8")
    (tmp_path / "t.mjs").write_text(
        "import * as T from './track-logic.mjs';\nimport { readFileSync } from 'node:fs';\n"
        "const geo = JSON.parse(readFileSync(new URL('./geo.json', import.meta.url)));\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_browser_track_matches_the_server(tmp_path):
    v = standard()
    probes = [(0.0, 0.2), (30.0, 1.0), (60.0, 0.2), (75.0, 3.5), (120.0, -0.5), (200.0, 7.0), (249.9, 0.85)]
    out = run_node(tmp_path, f"""
      const tr = T.makeTrack(geo);
      let len = 0, prev = tr.at(0);
      for (let i = 1; i <= 5000; i++) {{ const p = tr.at(i * tr.L / 5000); len += Math.hypot(p.x - prev.x, p.y - prev.y); prev = p; }}
      const probes = {json.dumps(probes)};
      console.log(JSON.stringify({{ len, L: tr.L, surf: probes.map(([s, y]) => tr.surface(s, y)),
        bank: [0, 30, 60, 125].map(s => tr.at(s).bank),
        lean: [tr.lean(10, 0), tr.lean(75, 16.7), tr.lean(75, 0)],
        wrap: [T.trackS(240, 20), T.trackS(10, -30), T.trackS(0, 500)],
        three: T.toThree(1, 2, 3), cad: T.gearCadence(60 / 3.6, 60, 14),
        gi: (() => {{ const g = T.gearInfo(64, 14); return [g.development, g.inches, g.kmhAt(120)]; }})() }}));""")
    assert out["L"] == 250 and out["len"] == pytest.approx(250.0, abs=0.05)
    for (s, y), got in zip(probes, out["surf"]):
        assert got == pytest.approx(list(v.surface(s, y)), abs=0.05)
    assert out["bank"] == pytest.approx([v.bank(s) for s in (0, 30, 60, 125)], abs=0.2)
    # standing still on the straight: upright-ish (within the banking's band); fast in the
    # bend: leaning in about as much as the banking
    lean_still, lean_fast, lean_slow = out["lean"]
    assert lean_fast == pytest.approx(v.lean(75, 16.7, 0.0), abs=1.0) and lean_fast > lean_slow
    assert out["wrap"] == pytest.approx([10, 230, 0])
    assert out["three"] == [1, 3, -2]
    assert out["cad"] == pytest.approx(Gear(60, 14).cadence(60 / 3.6))
    g = Gear(64, 14).info()
    assert out["gi"][0] == pytest.approx(g["development_m"], abs=0.01)
    assert out["gi"][1] == pytest.approx(g["inches"], abs=0.1)
    assert out["gi"][2] == pytest.approx(Gear(64, 14).speed(120) * 3.6)


def test_race_times_cues_and_following(tmp_path):
    out = run_node(tmp_path, """
      const st = {};
      const seq = [];
      // the server says 100 m, then 104 m a quarter second later; 60 fps in between at 16 m/s
      T.follow(st, 100, 16, 0.016);
      for (let i = 0; i < 15; i++) seq.push(T.follow(st, 100, 16, 1 / 60));
      for (let i = 0; i < 15; i++) seq.push(T.follow(st, 104, 16, 1 / 60));
      const jump = T.follow(st, 400, 16, 1 / 60);
      const tr = T.makeTrack(geo), M = T.mapPoints(tr, 220, 120, 10);
      const inside = M.pts.every(([x, y]) => x >= 9.9 && x <= 210.1 && y >= 9.9 && y <= 110.1);
      console.log(JSON.stringify({
        times: [T.fmtRaceTime(9.8764), T.fmtRaceTime(62.3451), T.fmtRaceTime(3723.44), T.fmtRaceTime(-1.5, 2), T.fmtRaceTime(null), T.fmtRaceTime(59.9996)],
        deltas: [T.fmtDelta(0.321), T.fmtDelta(-0.1), T.fmtDelta(0.001), T.fmtDelta(null)],
        laps: [T.lapText({ lap: 3, laps: 16 }), T.lapText({ lap: 18, laps: 16 }), T.lapText({ lap: 7, laps: null })],
        cues: [T.cueOf({ kind: 'sprint' }), T.cueOf({ kind: 'derny_up', label: 'Hard', target_w: 300 }), T.cueOf({ kind: 'derny_down' }), T.cueOf({ kind: 'split' })],
        fresh: T.newCues([{ n: 1 }, { n: 2 }, { n: 3 }], 2).map(c => c.n),
        seq, jump, inside, ease: T.ease(0, 10, 2, 0.25) }));""")
    assert out["times"] == ["9.876", "1:02.345", "1:02:03.4", "−1.50", "--", "1:00.000"]
    assert out["deltas"] == ["+0.32", "−0.10", "±0.00", ""]
    assert out["laps"] == ["3/16", "16/16", "7"]
    assert out["cues"][0] == {"key": "track.cue.sprint", "big": True}
    assert out["cues"][1]["key"] == "track.cue.derny_up_step" and out["cues"][1]["params"] == {"label": "Hard", "watts": 300}
    assert out["cues"][2]["key"] == "track.cue.derny_down" and out["cues"][3] is None
    assert out["fresh"] == [3]
    seq = out["seq"]
    assert all(b > a for a, b in zip(seq, seq[1:]))         # always moving forward, smoothly
    assert seq[-1] == pytest.approx(104 + 16 * 0.25, abs=1.5)
    assert out["jump"] == 400 and out["inside"] and out["ease"] == 5
