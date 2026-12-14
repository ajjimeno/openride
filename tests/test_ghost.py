"""Ghost rider: replaying and racing an earlier ride."""
import json

import pytest

from openride import ghost as ghosts
from openride.ghost import Ghost


def steady(speed=10.0, secs=100):
    return [(float(t), speed * t) for t in range(secs + 1)]


def test_ghost_position_and_gap():
    g = Ghost(steady())
    assert g.distance_at(0) == 0 and g.distance_at(50) == pytest.approx(500)
    assert g.distance_at(12.5) == pytest.approx(125)
    assert g.distance_at(500) == pytest.approx(1000)           # stays at the end of its ride
    assert g.time_at(250) == pytest.approx(25)
    assert g.gap(30, 250) == pytest.approx(5)                    # I took 30 s, it took 25 s: 5 s behind
    assert g.gap(20, 250) == pytest.approx(-5)                   # 5 s ahead
    assert g.gap(200, 1500) is None                              # past where its ride ended


def test_ghost_handles_stops_and_messy_tracks():
    # a café stop (distance flat for 20 s), a duplicate timestamp and a GPS-like step back
    track = [(0, 0), (10, 100), (10, 100), (30, 100), (40, 200), (41, 195), (50, 300)]
    g = Ghost(track)
    assert all(b >= a for a, b in zip(g.d, g.d[1:]))
    assert g.distance_at(20) == pytest.approx(100)
    assert g.time_at(100) == pytest.approx(10)                   # first time it got there
    assert g.time_at(150) == pytest.approx(35)


def save(d, aid, route_id, elapsed, dist, back=False, samples=None):
    name = "Climb (out and back)" if back else "Climb"
    doc = {"summary": {"id": aid, "route_id": route_id, "route_name": name,
                       "elapsed_s": elapsed, "distance_m": dist},
           "samples": samples if samples is not None else
           [{"el": float(t), "dist": dist * t / elapsed} for t in range(0, int(elapsed) + 1)]}
    (d / f"{aid}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_candidates_best_first_same_route_and_direction(tmp_path):
    save(tmp_path, "20261201-080000", "r1", 1300, 5000)
    save(tmp_path, "20261202-080000", "r1", 1200, 5000)              # fastest finished
    save(tmp_path, "20261203-080000", "r1", 900, 3000)               # unfinished
    save(tmp_path, "20261204-080000", "r1", 1000, 10000, back=True)  # other variant
    save(tmp_path, "20261205-080000", "r2", 100, 5000)               # other route
    (tmp_path / "20261206-080000.json").write_text("{broken", encoding="utf-8")
    c = ghosts.candidates(tmp_path, "r1", False, 5000)
    assert [x["id"] for x in c] == ["20261202-080000", "20261201-080000", "20261203-080000"]
    assert c[0]["finished"] and not c[2]["finished"]
    assert c[0]["label"] == "20:00 on 02/12/2026"
    back = ghosts.candidates(tmp_path, "r1", True, 10000)
    assert [x["id"] for x in back] == ["20261204-080000"]
    g = ghosts.load(tmp_path, "20261202-080000")
    assert g.finish_time == pytest.approx(1200) and g.length == pytest.approx(5000)
    assert ghosts.load(tmp_path, "20261206-080000") is None
    assert ghosts.load(tmp_path, "20991231-000000") is None
