"""route.route_fingerprint and the local copies of other simbicis' routes."""
import hashlib
import json

import pytest

from simbici import names
from simbici.route import (ROUTE_HASH, RouteBlobs, RouteStore, copy_ids, route_fingerprint, same_road,
                            save_copy)

ROUTE = {"id": "abc123", "name": "A", "loop": False,
         "points": [[45.0, 7.0, 100.0, 0.0], [45.0001, 7.0001, 101.5, 13.6], [45.0002, 7.0002, 103.25, 27.2]]}


def test_fixed_vectors():
    # pinned: the same on every platform and every simbici that rides a route the same way
    assert route_fingerprint(ROUTE) == "sha256:e53287be0f16f0b70cf574d763d2609d829e6e2ab0043803cec339b296d2d051"
    assert route_fingerprint({**ROUTE, "loop": True}) == \
        "sha256:fa0110cc465320ba31b9e267338ac95d321af7bc879a4f350bee6f1e2938c06d"
    # ... and it is exactly this encoding
    text = (f"{names.LEGACY_NAME}-route/1;grade_window=60;max_grade=30;loop=0;n=3\n"
            "45000000,7000000,10000,0\n45000100,7000100,10150,1360\n45000200,7000200,10325,2720\n")
    assert route_fingerprint(ROUTE) == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def test_only_the_road_counts():
    fp = route_fingerprint(ROUTE)
    assert ROUTE_HASH.match(fp)
    same = {**ROUTE, "id": "ffff00", "name": "Renamed", "description": "x", "place": {"country": "IT"},
            "ele_dem": [1, 2, 3], "created": 123, "distance_m": 27.2, "ascent_m": 3.2}
    assert route_fingerprint(same) == fp
    # a JSON round trip, ints for floats, and noise below the rounding keep it
    assert route_fingerprint(json.loads(json.dumps(ROUTE))) == fp
    nudged = {**ROUTE, "points": [[p[0] + 1e-8, p[1], p[2] + 1e-4, p[3]] for p in ROUTE["points"]]}
    assert route_fingerprint(nudged) == fp
    # any change to the road changes it
    for i, j, dv in ((1, 0, 1e-5), (1, 1, 1e-5), (2, 2, 0.05), (2, 3, 0.5)):
        pts = [list(p) for p in ROUTE["points"]]
        pts[i][j] += dv
        assert route_fingerprint({**ROUTE, "points": pts}) != fp, (i, j)
    assert route_fingerprint({**ROUTE, "points": ROUTE["points"][:2]}) != fp
    assert route_fingerprint({**ROUTE, "points": ROUTE["points"][::-1]}) != fp


def test_format_version_is_in_the_hash(monkeypatch):
    import simbici.route as R
    fp = route_fingerprint(ROUTE)
    monkeypatch.setattr(R, "ROUTE_FORMAT", 2)
    assert route_fingerprint(ROUTE) != fp
    monkeypatch.setattr(R, "ROUTE_FORMAT", 1)
    monkeypatch.setattr(R, "GRADE_WINDOW_M", 80.0)
    assert route_fingerprint(ROUTE) != fp


def test_bad_data_raises():
    for bad in ({}, {"points": [[1, 2]]}, {"points": [[float("nan"), 0, 0, 0]]}, {"points": [["x", 0, 0, 0]]}):
        with pytest.raises((KeyError, ValueError, TypeError, IndexError)):
            route_fingerprint(bad)


def test_blobs_are_content_addressed(tmp_path):
    blobs = RouteBlobs(tmp_path / "b")
    other = {**ROUTE, "points": [[p[0], p[1], p[2] + 50, p[3]] for p in ROUTE["points"]]}   # same id!
    fa, fb = blobs.put(ROUTE), blobs.put(other)
    assert fa != fb and blobs.get(fa)["points"] == ROUTE["points"] and blobs.get(fb)["points"] == other["points"]
    assert blobs.put(ROUTE) == fa
    p = tmp_path / "b" / f"{fa[7:]}.json"           # tampered on disk: never served
    d = json.loads(p.read_text(encoding="utf-8"))
    d["points"][1][2] = 999
    p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(KeyError):
        blobs.get(fa)
    with pytest.raises(KeyError):
        blobs.get("sha256:" + "0" * 64)
    with pytest.raises(KeyError):
        blobs.get("../etc/passwd")


def test_copies_never_overwrite_own_routes(tmp_path):
    store = RouteStore(tmp_path)
    fp = route_fingerprint(ROUTE)
    store.save({**ROUTE, "points": [[p[0], p[1], p[2] + 9, p[3]] for p in ROUTE["points"]]})   # stale own copy
    assert same_road(store, "abc123", fp) is None
    c = save_copy(store, ROUTE, fp, "race copy")
    assert c["id"] == copy_ids(fp)[0] and c["name"] == "A (race copy)" and c["copy_of"] == {"id": "abc123", "route_hash": fp, "kind": "race copy"}
    assert store.get("abc123")["points"][0][2] == 109        # the rider's own route untouched
    assert same_road(store, "abc123", fp)["id"] == c["id"]
    assert save_copy(store, ROUTE, fp, "group copy")["name"] == "A (race copy)"      # reused
    # an own route that happens to sit at the copy id is kept: the second id is used
    store.delete(c["id"])
    store.save({**ROUTE, "id": copy_ids(fp)[0], "name": "mine", "points": ROUTE["points"][:2]})
    c2 = save_copy(store, ROUTE, fp, "race copy")
    assert c2["id"] == copy_ids(fp)[1] and store.get(copy_ids(fp)[0])["name"] == "mine"
    with pytest.raises(ValueError):
        save_copy(store, ROUTE, "sha256:" + "1" * 64, "race copy")
