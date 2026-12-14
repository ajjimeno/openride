"""Regression tests for ride-data defects: settings validation, saving a ride at its end,
uploads, loop routes, cadence, activity ids, training plans, motivation and importers."""
import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import config
from openride.config import Settings, SettingsError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    return tmp_path


# ------------------------------------------------------------- settings ---

def test_settings_update_is_all_or_nothing_when_strict(home):
    s = Settings()
    with pytest.raises(SettingsError) as e:
        s.update({"rider_weight_kg": "68", "bike_weight_kg": "8", "ftp_w": "",
                  "trainer_difficulty": "0.7"}, strict=True)
    assert "ftp_w" in e.value.errors
    assert s.rider_weight_kg == 75.0 and s.bike_weight_kg == 9.0 and s.trainer_difficulty == 0.5


@pytest.mark.parametrize("field,value", [("rider_weight_kg", "0"), ("ftp_w", "-5"), ("ftp_w", 0),
                                         ("rider_weight_kg", "nan"), ("physical_cog", "0"),
                                         ("bike_weight_kg", "-1"), ("ftp_w", None)])
def test_settings_reject_values_that_break_the_ride(field, value):
    s = Settings()
    before = getattr(s, field)
    errors = s.update({field: value})
    assert field in errors and getattr(s, field) == before


def test_settings_load_skips_bad_values_and_keeps_the_rest(home):
    (home / "settings.json").write_text(json.dumps(
        {"ftp_w": None, "rider_weight_kg": "abc", "strava_client_secret": "keepme",
         "trainer_address": "AA:BB", "tile_sources": 5}), encoding="utf-8")
    s = Settings.load()
    assert s.ftp_w == 200 and s.rider_weight_kg == 75.0
    assert s.strava_client_secret == "keepme" and s.trainer_address == "AA:BB"
    assert isinstance(s.tile_sources, dict) and "elevation" in s.tile_sources
    s.save()
    assert json.loads((home / "settings.json").read_text(encoding="utf-8"))["strava_client_secret"] == "keepme"
    assert not list(home.glob("*.part"))


def test_settings_load_survives_a_non_object_file(home):
    (home / "settings.json").write_text("[1, 2]", encoding="utf-8")
    assert Settings.load().ftp_w == 200


def test_put_settings_with_an_empty_number_is_a_400_and_changes_nothing(home):
    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            r = await c.put("/api/settings", json={"rider_weight_kg": "68", "ftp_w": "",
                                                   "trainer_difficulty": "0.7"})
            assert r.status == 400
            body = await r.json()
            assert "ftp_w" in body["fields"] and body["error"]
            s = await (await c.get("/api/settings")).json()
            assert s["rider_weight_kg"] == 75.0 and s["trainer_difficulty"] == 0.5
            r = await c.put("/api/settings", json={"rider_weight_kg": "0"})
            assert r.status == 400
            r = await c.put("/api/settings", data="nope", headers={"Content-Type": "application/json"})
            assert r.status == 400
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------- saving a ride ---

from openride.ble.devices import DeviceManager  # noqa: E402
from openride.route import Route, build_route  # noqa: E402
from openride.session import RideSession  # noqa: E402

GPX = """<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Test hill</name><trkseg>
<trkpt lat="-36.80" lon="147.00"><ele>100</ele></trkpt>
<trkpt lat="-36.79" lon="147.00"><ele>150</ele></trkpt>
<trkpt lat="-36.78" lon="147.00"><ele>200</ele></trkpt></trkseg></trk></gpx>"""


def _ride(tmp_path, seconds=10, started_at=1_700_000_000, settings=None):
    dm = DeviceManager()
    sess = RideSession(Route(build_route(GPX)), settings or Settings(), dm, tmp_path)
    sess.state = "riding"
    sess.started_at = started_at
    for _ in range(int(seconds / 0.25)):
        dm.metrics.set("trainer_power", 200)
        sess.tick(0.25)
    return sess


def test_a_failing_summary_still_saves_the_samples(tmp_path, monkeypatch):
    sess = _ride(tmp_path)
    finished = []
    sess.on_finish = finished.append

    def boom():
        raise ZeroDivisionError("bad")
    monkeypatch.setattr(sess, "snapshot", boom)
    aid = asyncio.run(sess.stop())
    assert aid and sess.state == "finished" and finished == [sess]
    doc = json.loads((tmp_path / f"{aid}.json").read_text(encoding="utf-8"))
    assert doc["summary"]["partial_summary"] and doc["summary"]["id"] == aid
    assert len(doc["samples"]) == len(sess.samples) > 5
    assert (tmp_path / f"{aid}.tcx").exists()


def test_a_failed_write_keeps_the_ride_and_ending_again_retries(tmp_path, monkeypatch):
    sess = _ride(tmp_path)
    finished = []
    sess.on_finish = finished.append
    real = RideSession.save

    def full_disk(self):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(RideSession, "save", full_disk)
    assert asyncio.run(sess.stop()) is None
    assert sess.state == "paused" and "space" in sess.save_error and sess.activity_id is None
    assert not finished and not list(tmp_path.glob("*.json"))
    monkeypatch.setattr(RideSession, "save", real)
    aid = asyncio.run(sess.stop())
    assert aid and (tmp_path / f"{aid}.json").exists() and sess.state == "finished"
    assert finished == [sess] and sess.save_error is None


def test_a_zero_weight_cannot_break_the_ride_snapshot(tmp_path):
    s = Settings()
    s.rider_weight_kg = 0        # e.g. an old settings.json written before validation
    sess = _ride(tmp_path, settings=s)
    assert sess.snapshot()["wkg"] >= 0
    aid = asyncio.run(sess.stop())
    assert (tmp_path / f"{aid}.json").exists()


def test_activity_ids_never_overwrite_another_ride(tmp_path):
    """The night the clocks go back, two rides can start at the same local second."""
    first = _ride(tmp_path, seconds=3)
    a = first.save()
    second = _ride(tmp_path, seconds=3)       # same started_at -> same local time
    b = second.save()
    assert a != b and len(b) == len(a)
    assert (tmp_path / f"{a}.json").exists() and (tmp_path / f"{b}.json").exists()
    assert second.save() == b                  # a later checkpoint keeps its own id


# ------------------------------------------------------------ loop routes ---

from openride import segments  # noqa: E402


def _loop_gpx():
    """A ~4 km loop: 2 km north climbing 80 m, 2 km back south on a road 45 m east."""
    pts = [(-36.80 + i * 0.0018, 147.0, 100 + i * 8) for i in range(11)]
    pts += [(-36.782 - i * 0.0018, 147.0005, 180 - i * 8) for i in range(11)]
    body = "".join(f'<trkpt lat="{a:.6f}" lon="{b:.6f}"><ele>{e}</ele></trkpt>' for a, b, e in pts)
    return f'<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>{body}</trkseg></trk></gpx>'


def test_loop_routes_keep_their_surface_after_the_first_lap(tmp_path):
    route = Route(build_route(_loop_gpx()))
    assert route.loop
    sess = RideSession(route, Settings(), DeviceManager(), tmp_path)
    sess.scenery = {"surface": [[0, 500, "gravel"]]}
    L = route.length
    assert sess.surface(100) == "gravel" and sess.surface(L + 100) == "gravel"
    assert sess.surface(2 * L + 100) == "gravel" and sess.surface(L + 900) == "paved"
    assert sess.crr_factor(L + 100) == sess.crr_factor(100) > 1


def test_loop_routes_time_climbs_on_every_lap(tmp_path):
    route = Route(build_route(_loop_gpx()))
    climbs = segments.find_climbs(route.data["points"])
    assert climbs
    c, L = climbs[0], route.length
    # lap 1 slow, lap 2 fast, both over the climb
    samples, t, d = [], 0.0, 0.0
    while d < 2 * L:
        on = c["start_m"] <= d % L < c["end_m"]
        v = 2.0 if d < L else 5.0
        d += v if on else 10.0
        t += 1
        samples.append({"el": t, "dist": d, "power": 200, "hr": 0})
    lap1_only = segments.time_segments(samples, climbs)[0]["time_s"]
    best = segments.time_segments(samples, climbs, lap_m=L)[0]["time_s"]
    assert best < lap1_only * 0.6
    tracker = segments.SegmentTracker(climbs, {}, lambda aid: None, lap_m=L)
    mid = (c["start_m"] + c["end_m"]) / 2
    assert tracker.state(10, mid)["phase"] == "on"
    on2 = tracker.state(500, L + mid)
    assert on2["phase"] == "on" and on2["id"] == c["id"] and on2["time_s"] == 0      # a fresh lap
    nxt = tracker.state(600, L + c["end_m"] + 10)
    assert nxt["phase"] == "next" and nxt["in_m"] > 0
    sess = RideSession(route, Settings(), DeviceManager(), tmp_path)
    assert sess.segment_tracker.lap_m == L


# ---------------------------------------------------------- crank cadence ---

import struct  # noqa: E402

from openride.ble import devices as D  # noqa: E402
from openride.ble.protocol import CrankCadence  # noqa: E402


def _cadence_readings(rpm, hz, seconds=20):
    c, out, revs, last_ev = CrankCadence(), [], 0, 0.0
    period, next_rev = 60 / rpm, 60 / rpm
    for i in range(int(seconds * hz)):
        t = i / hz
        while next_rev <= t:
            revs, last_ev, next_rev = revs + 1, next_rev, next_rev + period
        out.append(c.update(revs & 0xFFFF, int(round(last_ev * 1024)) & 0xFFFF, now=t))
    return out[int(2 * hz):]          # after the first crank events


@pytest.mark.parametrize("rpm,hz", [(60, 4), (40, 4), (75, 4), (60, 1), (90, 2)])
def test_crank_cadence_is_steady_at_fast_notification_rates(rpm, hz):
    out = _cadence_readings(rpm, hz)
    assert all(abs(x - rpm) < 1 for x in out), out


def test_crank_cadence_drops_to_zero_when_the_crank_stops():
    c = CrankCadence()
    c.update(10, 1024, now=0.0)
    assert c.update(11, 2048, now=1.0) == 60
    assert c.update(11, 2048, now=2.0) == 60          # within a crank period or two
    assert c.update(11, 2048, now=3.6) == 0


def test_trainer_uses_cps_cadence_only_without_ftms_cadence():
    m = D.Metrics()
    tr = D.BleTrainer(m, "AA")
    cps = lambda revs, t: struct.pack("<HhHH", 0x20, 200, revs, t)   # noqa: E731
    tr._on_cp(None, cps(1, 1024))
    tr._on_cp(None, cps(2, 2048))
    assert m.get("trainer_cadence") == 60                      # no FTMS cadence yet: CPS
    tr._on_bike(None, struct.pack("<HHH", 0x0004, 3000, 180))   # speed + cadence 90 rpm
    assert m.get("trainer_cadence") == 90
    tr._on_cp(None, cps(3, 2560))                              # would be 120 rpm
    assert m.get("trainer_cadence") == 90 and m.get("trainer_power") == 200


# ------------------------------------------------- training plans & FTP ---

import threading  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from openride import motivation, plans, training  # noqa: E402
from openride.training import CURVE_DURATIONS  # noqa: E402
from openride.workout import WorkoutStore  # noqa: E402

TODAY = date(2026, 12, 12)


@pytest.fixture
def store(tmp_path):
    d = tmp_path / "workouts"
    d.mkdir()
    return plans.Memo(WorkoutStore(d))


def _plan_ride(day, wid=None, tss=60.0, aid=None, done=False):
    return {"id": aid or f"{day.replace('-', '')}-080000", "date": day, "workout_id": wid, "tss": tss,
            "workout_done": done}


def test_repeating_a_missed_week_never_moves_ridden_sessions(store):
    start = date(2026, 11, 2)
    p = plans.create("base8", 3, start, 250)
    wk2 = [e for e in p["entries"] if e["week"] == 2]
    rides = [_plan_ride(e["date"], tss=200, aid=f"r{i}") for i, e in enumerate(wk2)]
    plans.refresh(p, rides, date(2026, 11, 17), store)
    for i, e in enumerate(wk2):
        assert e["status"] == "done" and e["activity_id"] == f"r{i}" and e["date"] <= "2026-11-13"
    assert not any(w.get("repeat") for w in p["weeks"]) and p["repeats"] == 0
    assert all(e["date"] <= "2026-11-17" or e["status"] == "planned" for e in p["entries"])


def test_a_morning_ride_doesnt_take_todays_session(store):
    p = plans.create("ftp6", 4, TODAY, 250)
    e1 = p["entries"][0]
    free = _plan_ride(e1["date"], tss=200, aid="free")
    plans.refresh(p, [free], TODAY, store)
    assert e1["status"] == "planned"
    v = plans.view(p, TODAY, store)
    assert v["today_workout"] and v["today_workout"]["id"] == plans.workout_id(p, e1)
    # the real session later that day is the one that counts
    real = _plan_ride(e1["date"], plans.workout_id(p, e1), tss=56, aid="real", done=True)
    plans.refresh(p, [free, real], TODAY, store)
    assert (e1["status"], e1["activity_id"], e1["done_with"]) == ("done", "real", "plan")
    assert plans.feedback(p, "real", "hard", TODAY) is e1
    # once the day is over another ride may stand in for a session...
    p2 = plans.create("ftp6", 4, TODAY, 250)
    f = p2["entries"][0]
    plans.refresh(p2, [free], TODAY + timedelta(days=1), store)
    assert (f["status"], f["done_with"]) == ("done", "other ride")
    # ...until the plan workout itself turns up
    real2 = _plan_ride(f["date"], plans.workout_id(p2, f), tss=56, aid="real2", done=True)
    plans.refresh(p2, [free, real2], TODAY + timedelta(days=1), store)
    assert (f["activity_id"], f["done_with"]) == ("real2", "plan")


def test_a_minute_of_a_plan_workout_doesnt_complete_it(store):
    p = plans.create("ftp6", 4, TODAY, 250)
    e1 = p["entries"][0]
    wid = plans.workout_id(p, e1)
    plans.refresh(p, [_plan_ride(e1["date"], wid, tss=2, aid="quit")], TODAY, store)
    assert e1["status"] == "planned"
    plans.refresh(p, [_plan_ride(e1["date"], wid, tss=2, aid="quit")], TODAY + timedelta(days=1), store)
    assert e1["status"] == "missed"
    plans.refresh(p, [_plan_ride(e1["date"], wid, tss=2, aid="quit"),
                      _plan_ride(e1["date"], wid, tss=5, aid="full", done=True)], TODAY + timedelta(days=1), store)
    assert (e1["status"], e1["activity_id"]) == ("done", "full")


def _rec(aid, d, curve_fn, wid=None, done=False, ftp=None, base=None):
    return {"id": aid, "date": d.isoformat(), "curve": [curve_fn(s) for s in CURVE_DURATIONS], "workout_id": wid,
            "base_workout_id": base, "workout_done": done, "tss": 50, "seconds": 3600, "weight_kg": 70, "ftp": ftp}


def test_an_ftp_test_in_a_plan_is_a_test(store):
    p = plans.create("ftp6", 4, TODAY - timedelta(weeks=6), 250)
    e = next(x for x in p["entries"] if x["spec"].get("ref") == "builtin-ftp-test-20")
    w = plans.resolve(p, e, store)
    assert w["base_id"] == "builtin-ftp-test-20"
    # the index learns the base workout from the saved ride's workout
    rec = training.ride_record("20261209-080000", {"summary": {"workout_id": w["id"], "start": None},
                                                   "workout": w, "samples": []})
    assert rec["base_workout_id"] == "builtin-ftp-test-20"
    r = _rec("c", TODAY - timedelta(days=3), lambda s: 280 if s <= 1200 else None, w["id"], True, ftp=300,
             base="builtin-ftp-test-20")
    est = training.estimate_ftp([r], 300, TODAY)
    assert est["suggested"]["method"] == "test" and est["suggested"]["ftp"] == 266   # may lower FTP
    ev = motivation.evaluate([r], {"week": {}, "month": {}, "since": None}, {}, TODAY)
    assert "ftp-test" in ev["earned"]


def test_a_ramp_test_ridden_to_failure_is_done(tmp_path):
    w = WorkoutStore(tmp_path).get("builtin-ramp-test")
    segs = w["segments"]
    ivs, t = [], 0
    for i, s in enumerate(segs):
        if s["start"] > 1.25:               # fails at the 1.2x FTP step
            break
        ivs.append({"index": i, "duration_s": s["duration"]})
        t += s["duration"]
    assert t < 0.9 * sum(s["duration"] for s in segs)
    doc = {"summary": {"workout_id": "builtin-ramp-test"}, "workout": w, "intervals": ivs, "samples": []}
    assert training.ride_record("20261209-080000", doc)["workout_done"]
    early = {**doc, "intervals": [x for x in ivs if segs[x["index"]]["start"] < 0.9]}
    assert not training.ride_record("20261209-080000", early)["workout_done"]


def test_an_old_test_doesnt_override_newer_efforts_or_a_raised_ftp():
    ramp = _rec("a", TODAY - timedelta(days=30), lambda s: 333 if s <= 60 else (250 if s <= 1200 else None),
                "builtin-ramp-test", True, ftp=250)
    twenty = _rec("b", TODAY - timedelta(days=2), lambda s: 400 if s <= 60 else 300, ftp=250)
    est = training.estimate_ftp([ramp, twenty], 250, TODAY)
    assert (est["suggested"]["method"], est["suggested"]["ftp"]) == ("20min", 285)
    est = training.estimate_ftp([ramp, twenty], 285, TODAY)          # FTP raised since the test
    assert est["suggested"] is None
    # accepted after the test (from the history), even when the test's FTP is unknown
    ramp2 = {**ramp, "ftp": None, "start": 1000.0}
    est = training.estimate_ftp([ramp2], 300, TODAY, ftp_changed_at=2000.0)
    assert est["suggested"] is None
    # a fresh test still may lower FTP
    est = training.estimate_ftp([ramp2], 300, TODAY, ftp_changed_at=500.0)
    assert (est["suggested"]["method"], est["suggested"]["ftp"]) == ("test", 250)


def test_concurrent_index_updates_dont_collide(tmp_path):
    acts = tmp_path / "activities"
    acts.mkdir()
    errors = []
    for rnd in range(10):
        (acts / f"20261201-0800{rnd:02d}.json").write_text(json.dumps({"summary": {"start": 1.7e9}, "samples": [
            {"el": float(i), "power": 200} for i in range(300)]}), encoding="utf-8")

        def run():
            try:
                training.TrainingIndex(acts, tmp_path / "index.json").update()
            except Exception as e:      # noqa: BLE001
                errors.append(e)
        ts = [threading.Thread(target=run) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    assert not errors
    assert len(training.TrainingIndex(acts, tmp_path / "index.json").update()) == 10
    assert not list(tmp_path.glob("*.part"))


# -------------------------------------------------------------- importers ---

from openride.route import RouteError, parse_track, resample  # noqa: E402
from openride.workout import WorkoutError, import_zwift_folder, parse_zwo  # noqa: E402


@pytest.mark.parametrize("attrs", ['Duration="inf" Power="0.7"', 'Duration="NaN" Power="0.7"',
                                   'Duration="1e308" Power="1e308"'])
def test_zwo_with_absurd_numbers_is_a_workout_error(attrs):
    zwo = f'<workout_file><name>x</name><workout><SteadyState {attrs}/></workout></workout_file>'
    with pytest.raises(WorkoutError):
        parse_zwo(zwo)


def test_zwo_nan_power_reads_as_missing():
    w = parse_zwo('<workout_file><name>x</name><workout><SteadyState Duration="600" Power="NaN"/></workout></workout_file>')
    assert w["segments"][0]["start"] == parse_zwo(
        '<workout_file><name>x</name><workout><SteadyState Duration="600"/></workout></workout_file>')["segments"][0]["start"]
    assert isinstance(w["tss"], int)


def test_one_bad_zwo_doesnt_stop_the_folder_import(tmp_path, monkeypatch):
    import openride.workout as wmod
    monkeypatch.setattr(wmod, "zwift_workout_dirs", lambda: [])
    folder = tmp_path / "zwift"
    folder.mkdir()
    (folder / "a-bad.zwo").write_text('<workout_file><name>bad</name><workout>'
                                      '<SteadyState Duration="inf" Power="0.7"/></workout></workout_file>', encoding="utf-8")
    (folder / "b-good.zwo").write_text('<workout_file><name>good</name><sportType>bike</sportType><workout>'
                                       '<SteadyState Duration="600" Power="0.7"/></workout></workout_file>', encoding="utf-8")
    store = WorkoutStore(tmp_path / "workouts")
    (tmp_path / "workouts").mkdir(exist_ok=True)
    res = dict(import_zwift_folder(store, folder))
    assert len(res) == 2
    assert res[str(folder / "b-good.zwo")].startswith("imported")
    assert res[str(folder / "a-bad.zwo")].startswith("skipped")


def test_zwo_upload_with_nan_is_a_400(home):
    async def go():
        import aiohttp
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            form = aiohttp.FormData()
            form.add_field("file", b'<workout_file><name>x</name><workout><SteadyState Duration="inf" Power="0.7"/>'
                                   b'</workout></workout_file>', filename="x.zwo")
            r = await c.post("/api/workouts", data=form)
            assert r.status == 400 and (await r.json())["error"]
        finally:
            await c.close()
    asyncio.run(go())


TCX = """<?xml version="1.0"?><TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
<Activities><Activity><Lap><Track>
<Trackpoint><Position><LatitudeDegrees>-36.80</LatitudeDegrees><LongitudeDegrees>147.0</LongitudeDegrees></Position><AltitudeMeters/></Trackpoint>
<Trackpoint><Position><LatitudeDegrees>-36.79</LatitudeDegrees><LongitudeDegrees>147.0</LongitudeDegrees></Position><AltitudeMeters>abc</AltitudeMeters></Trackpoint>
<Trackpoint><Position><LatitudeDegrees></LatitudeDegrees><LongitudeDegrees>147.0</LongitudeDegrees></Position></Trackpoint>
<Trackpoint><Position><LatitudeDegrees>-36.78</LatitudeDegrees><LongitudeDegrees>147.0</LongitudeDegrees></Position><AltitudeMeters>200</AltitudeMeters></Trackpoint>
</Track></Lap></Activity></Activities></TrainingCenterDatabase>"""


def test_tcx_with_empty_values_imports():
    _, pts = parse_track(TCX)
    assert pts == [(-36.80, 147.0, None), (-36.79, 147.0, None), (-36.78, 147.0, 200.0)]
    with pytest.raises(RouteError):
        parse_track(TCX.replace("<LatitudeDegrees>-36.78", "<LatitudeDegrees>x").replace(
            "<LatitudeDegrees>-36.79", "<LatitudeDegrees>").replace("<LatitudeDegrees>-36.80", "<LatitudeDegrees>"))


def test_tcx_upload_with_empty_altitude_is_not_a_500(home, monkeypatch):
    monkeypatch.setattr(server, "DemSampler", lambda *a, **k: (lambda lats, lons: [100.0] * len(lats)))

    async def go():
        import aiohttp
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            form = aiohttp.FormData()
            form.add_field("file", TCX.encode(), filename="r.tcx")
            r = await c.post("/api/routes", data=form)
            assert r.status in (200, 400), r.status
        finally:
            await c.close()
    asyncio.run(go())


def test_one_gpx_point_without_elevation_keeps_the_profile():
    pts = [(-36.80 + i * 0.0005, 147.0, 100.0 + i) for i in range(200)]
    pts[2] = (pts[2][0], pts[2][1], None)
    pts[0] = (pts[0][0], pts[0][1], None)
    _, _, ele, _ = resample(pts)
    assert ele is not None and all(e is not None for e in ele)
    assert ele[0] == pytest.approx(101.0, abs=0.5) and max(ele) == pytest.approx(299.0, abs=0.5)
    # mostly without elevation: no profile from the file
    sparse = [(a, b, e if i % 3 == 0 else None) for i, (a, b, e) in enumerate(pts)]
    assert resample(sparse)[2] is None
