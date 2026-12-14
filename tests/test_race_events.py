"""Race events: validation of untrusted input, status, sign-up, storage; wire validators."""
import json

import pytest

from openride.race import protocol
from openride.race.events import (Event, EventError, EventStore, TimingPoint, auto_timing_points,
                                  check_token, parse_time)
from openride.race.profiles import RiderProfile

NOW = 1_800_000_000.0


def hill_route(loop=False):
    """3 km at 6% (a Cat 3), then 9 km flat; 10 m points."""
    pts = []
    for i in range(1201):
        d = i * 10.0
        ele = 100 + min(d, 3000) * 0.06
        pts.append([-37.0 + i * 0.00009, 145.0, ele, d])
    if loop:
        pts[-1][:3] = pts[0][:3]
    return {"id": "abcdef12", "name": "Hill road", "distance_m": 12000, "ascent_m": 180, "loop": loop,
            "points": pts}


def body(**kw):
    return {"name": "Club race", "route_id": "abcdef12", "start_at": NOW + 3600, "format": "road", **kw}


def rider(pid="r1", ftp=210, weight=60.0, **kw):
    return RiderProfile.from_dict({"id": pid, "name": pid.upper(), "weight_kg": weight, "ftp_w": ftp, **kw})


def test_create_defaults_and_admin_token():
    ev, token = Event.create(body(), NOW)
    assert len(ev.id) == 12 and ev.check_admin(token) and not ev.check_admin("x" * 24)
    assert token not in json.dumps(ev.to_dict(NOW, private=True))     # only its hash is stored
    assert [c.id for c in ev.categories] == ["A", "B", "C", "D"] and ev.categories[0].bots == 5
    assert ev.drafting and ev.laps == 1 and ev.status(NOW) == "upcoming"
    tt, _ = Event.create(body(format="tt", drafting=True), NOW)
    assert tt.drafting is False                                       # never in a time trial
    assert Event.create(body(start_at=None, start_in_s=90), NOW)[0].start_at == NOW + 90
    assert Event.create(body(start_at="2027-01-15T08:00:00Z"), NOW)[0].start_at == parse_time("2027-01-15T08:00:00+00:00")
    assert Event.create(body(bot_difficulty="hard"), NOW)[0].bot_difficulty == 1.15
    assert Event.create(body(bots_per_category=0), NOW)[0].categories[2].bots == 0


@pytest.mark.parametrize("bad", [
    {"name": "  "}, {"route_id": "../etc"}, {"format": "crit"}, {"start_at": NOW - 3600},
    {"start_at": "tomorrow"}, {"start_at": True}, {"laps": 0}, {"laps": 2},          # laps need a loop
    {"bot_difficulty": 3}, {"bot_difficulty": "brutal"}, {"tt_interval_s": 1}, {"max_riders": 0},
    {"categories": []}, {"categories": [{"id": "A"}, {"id": "A"}]},
    {"categories": [{"id": "A", "min_wkg": 4, "max_wkg": 3}]}, {"categories": [{"id": "A", "color": "red"}]},
    {"categories": [{"id": "A", "bots": 101}]}, {"categories": "lots"},
    {"bots_per_category": 60},                                                         # 240 bots
    {"max_riders": 10},                                                                # fewer than the bots
    {"timing_points": [{"id": "s", "kind": "sprint"}]}, {"timing_points": [{"id": "s", "kind": "x", "distance_m": 5}]},
    {"timing_points": [{"id": "S P", "kind": "sprint", "distance_m": 5}]},
    {"timing_points": [{"id": "k", "kind": "kom", "distance_m": 5, "kom_category": "Cat 9"}]},
    {"timing_points": [{"id": "s", "kind": "sprint", "distance_m": 5, "laps": [2]}]},
    {"timing_points": [{"id": "s", "kind": "sprint", "distance_m": 5}, {"id": "s", "kind": "kom", "distance_m": 9}]},
])
def test_create_rejects_bad_input(bad):
    with pytest.raises(EventError) as e:
        Event.create(body(**bad), NOW)
    assert e.value.status == 400 and str(e.value)
    with pytest.raises(EventError):
        Event.create("not an object", NOW)


def test_route_fills_distance_laps_and_auto_points():
    route = hill_route()
    ev, _ = Event.create(body(timing_points="auto", route_name=""), NOW, route=route)
    assert ev.route_name == "Hill road" and ev.route_distance_m == 12000 and ev.distance_m == 12000
    kinds = [(t.kind, t.distance_m, t.kom_category) for t in ev.timing_points]
    assert kinds == [("kom", 3000.0, "Cat 3"), ("sprint", 6000.0, None)]
    oab, _ = Event.create(body(out_and_back=True), NOW, route=route)
    assert oab.route_distance_m == 24000
    with pytest.raises(EventError):            # timing point past the end of the route
        Event.create(body(timing_points=[{"id": "s", "kind": "sprint", "distance_m": 12500}]), NOW, route=route)
    with pytest.raises(EventError):
        Event.create(body(route_id="fedcba98"), NOW, route=route)
    loop, _ = Event.create(body(laps=3, timing_points=[{"id": "s", "kind": "sprint", "distance_m": 6000, "laps": [1, 3]}]),
                           NOW, route=hill_route(loop=True))
    assert loop.distance_m == 36000
    assert loop.timing_points[0].crossings(loop.route_distance_m, loop.laps) == [(1, 6000.0), (3, 30000.0)]
    tt = auto_timing_points(route["points"], "tt")
    assert [t.kind for t in tt] == ["split", "split"] and tt[0].distance_m == 4000
    assert TimingPoint("x", "x", "sprint", 100.0).crossings(1000, 2) == [(1, 100.0), (2, 1100.0)]


def test_status_waiting_room_and_signup_window():
    ev, _ = Event.create(body(), NOW)
    start = ev.start_at
    assert ev.status(start - 1) == "upcoming" and not ev.waiting_open(start - 700) and ev.waiting_open(start - 60)
    assert ev.status(start + 10) == "live" and ev.signup_open(start + 10) and not ev.signup_open(start + 400)
    ev.started_at = start
    assert ev.status(start + 3600) == "live"
    ev.finished_at = start + 4000
    assert ev.status(start + 4000) == "finished" and not ev.signup_open(start - 10)
    ev.cancelled = True
    assert ev.status(start) == "cancelled"
    stale, _ = Event.create(body(), NOW)
    assert stale.status(stale.start_at + 7 * 3600) == "finished"     # never raced, long gone


def test_update_rules():
    ev, _ = Event.create(body(), NOW)
    ev.update({"name": "Renamed", "laps": 1, "id": "ffffffffffff", "admin_token_hash": "x"}, NOW)
    assert ev.name == "Renamed" and ev.id != "ffffffffffff" and ev.admin_token_hash != "x"
    before = ev.to_dict(NOW)
    with pytest.raises(EventError):                    # a failed update changes nothing
        ev.update({"name": "Half", "bots_per_category": 3, "format": "crit"}, NOW)
    assert ev.to_dict(NOW) == before
    ev.add_entrant(rider("b", ftp=210), None, NOW)     # 3.5 W/kg -> B
    with pytest.raises(EventError):                    # B has riders: can't drop it
        ev.update({"categories": [{"id": "A"}]}, NOW)
    ev.started_at = ev.start_at
    with pytest.raises(EventError) as e:
        ev.update({"name": "Late"}, ev.start_at + 5)
    assert e.value.status == 409


def test_signup_categories_and_limits():
    ev, _ = Event.create(body(), NOW)
    e, token = ev.add_entrant(rider("r1", ftp=210), None, NOW)        # 3.5 W/kg
    assert e.category == "B" and check_token(token, e.token_hash)
    assert ev.allowed_categories(rider("x", ftp=210)) == ["A", "B"]   # own or harder
    with pytest.raises(EventError):
        ev.add_entrant(rider("r2", ftp=210), "C", NOW)                # sandbagging
    with pytest.raises(EventError):
        ev.add_entrant(rider("r3", ftp=210), "Z", NOW)
    assert ev.add_entrant(rider("r4", ftp=210), "A", NOW)[0].category == "A"
    assert ev.add_entrant(rider("r5", ftp=100, category="B"), None, NOW)[0].category == "B"   # a fixed category
    with pytest.raises(EventError) as dup:
        ev.add_entrant(rider("r1"), None, NOW)
    assert dup.value.status == 409
    open_ev, _ = Event.create(body(enforce_categories=False), NOW)
    assert open_ev.add_entrant(rider("r2", ftp=300), "D", NOW)[0].category == "D"
    full, _ = Event.create(body(max_riders=21), NOW)                  # 20 bots + 1
    full.add_entrant(rider("a"), None, NOW)
    with pytest.raises(EventError) as e2:
        full.add_entrant(rider("b"), None, NOW)
    assert e2.value.status == 409
    closed, _ = Event.create(body(), NOW)
    with pytest.raises(EventError):
        closed.add_entrant(rider("late"), None, closed.start_at + 600)
    assert ev.remove_entrant("r1") and not ev.remove_entrant("r1")


def test_public_dict_hides_private_fields():
    ev, _ = Event.create(body(), NOW)
    ev.add_entrant(rider("r1"), None, NOW)
    pub = json.dumps(ev.to_dict(NOW))
    assert "token_hash" not in pub and "weight_kg" not in pub and "ftp_w" not in pub
    d = ev.to_dict(NOW)
    assert d["status"] == "upcoming" and d["counts"]["B"] == 1 and d["entrants"][0]["wkg"] == 3.5
    assert "entrants" not in ev.to_dict(NOW, entrants=False)


def test_store_round_trip_list_and_results(tmp_path):
    store = EventStore(tmp_path / "events")
    soon, _ = Event.create(body(start_at=NOW + 600), NOW)
    later, _ = Event.create(body(start_at=NOW + 7200, timing_points=[{"id": "s1", "kind": "sprint", "distance_m": 500}]), NOW)
    done, _ = Event.create(body(start_at=NOW + 60), NOW)
    soon.add_entrant(rider("r1", kit_primary="#112233", country="NZ"), None, NOW)
    for ev in (later, soon, done):
        store.create(ev)
    with pytest.raises(EventError):
        store.create(soon)
    back = store.get(soon.id)
    assert back.to_dict(NOW, private=True) == soon.to_dict(NOW, private=True)
    assert back.entrants[0].kit == ["#112233", "#112233"] and back.entrants[0].to_profile().country == "NZ"
    done.started_at, done.finished_at = NOW + 60, NOW + 1000
    store.update(done)
    assert [e.id for e in store.list(now=NOW)] == [soon.id, later.id, done.id]
    assert [e.id for e in store.list("upcoming", now=NOW)] == [soon.id, later.id]
    assert [e.id for e in store.list("finished", now=NOW)] == [done.id]
    assert store.results(done.id) is None
    store.save_results(done.id, {"event_id": done.id, "overall": []})
    assert store.results(done.id)["event_id"] == done.id
    (tmp_path / "events" / "0123456789ab.json").write_text("{broken", encoding="utf-8")
    assert len(store.list(now=NOW)) == 3                  # damaged files are skipped
    for bad in ("../x", "ABC", "0123456789ab"):
        with pytest.raises(KeyError):
            store.get(bad)
    store.delete(done.id)
    with pytest.raises(KeyError):
        store.get(done.id)
    assert store.results(done.id) is None


def test_protocol_validators():
    assert protocol.clean_hello({"type": "hello", "event_id": "0123456789ab", "role": "spectator"})["rider_id"] is None
    assert protocol.clean_hello({"type": "hello", "event_id": "0123456789ab", "role": "rider", "rider_id": "r1"}) is None
    ok = protocol.clean_hello({"type": "hello", "event_id": "0123456789ab", "role": "rider", "rider_id": "r1",
                               "token": "t" * 24})
    assert ok["rider_id"] == "r1" and ok["proto"] == protocol.PROTO
    assert protocol.clean_hello({"type": "hello", "event_id": "../", "role": "spectator"}) is None
    s = protocol.clean_rider_state({"distance": "1e9", "speed_kmh": 500, "power": -5, "state": "hacking",
                                    "hr": float("nan")})
    assert s == {"state": "ready", "distance": 1e6, "speed_kmh": 120.0, "power": 0, "cadence": 0, "hr": 0, "elapsed": 0.0}
    tick = protocol.clean_tick({"type": "tick", "phase": "racing", "t": 12.345, "server_now": NOW,
                                "riders": [{"id": "r1", "state": "racing", "distance": 100, "time_s": None},
                                           {"id": "<script>"}, "junk"]})
    assert len(tick["riders"]) == 1 and tick["riders"][0]["time_s"] is None and tick["riders"][0]["lap"] == 1
    assert protocol.clean_tick({"type": "tick", "phase": "over"}) is None
    f = protocol.clean_field({"type": "field", "riders": [{"id": "b1", "name": "<b>x</b>" * 9, "category": "A",
                                                           "kit": ["#000000", "red"], "country": "zz"}]})
    assert f["riders"][0]["kit"] is None and f["riders"][0]["country"] is None and len(f["riders"][0]["name"]) == 24
