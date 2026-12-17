"""Racing someone's recorded ride: a GPX / TCX / FIT file with times becomes a route with a
ghost (ghost.py, "imported rides")."""
import asyncio
import json
import struct
import time

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

import simbici.server as server
from simbici import ghost as ghosts
from simbici.linkimport import points_gpx
from simbici.route import build_route, parse_time, parse_timed_track, shareable
from simbici.workout_formats import fit_crc

START = 1720951200.0                     # 2024-07-14T10:00:00Z
LAT, LON0 = -36.8, 147.0
M_PER_DEG_LON = 111_320 * 0.8007         # cos(36.8°)


def ride(n=600, speed=10.0, stop_at=None, stop_s=0):
    """(lat, lon, ele, t) once a second east along a parallel at ``speed`` m/s, standing still
    for ``stop_s`` seconds after ``stop_at`` seconds."""
    out, x, t = [], 0.0, START
    for i in range(n):
        out.append((LAT, LON0 + x / M_PER_DEG_LON, 100.0 + x * 0.03, t))
        t += 1
        if stop_at is not None and i == stop_at:
            out += [(LAT, LON0 + x / M_PER_DEG_LON, 100.0 + x * 0.03, t + k) for k in range(stop_s)]
            t += stop_s
        x += speed
    return out


def gpx(points, name="Stage 15", times=True):
    fmt = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    body = "".join(f'<trkpt lat="{la:.7f}" lon="{lo:.7f}"><ele>{e:.1f}</ele>'
                   + (f"<time>{fmt(t)}</time>" if times else "") + "</trkpt>" for la, lo, e, t in points)
    return (f'<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
            f"<trk><name>{name}</name><trkseg>{body}</trkseg></trk></gpx>").encode()


def fit(points):
    """A minimal FIT activity: one record message (timestamp, position, altitude) a point."""
    sc = 2 ** 31 / 180.0
    recs = bytes([0x40, 0, 0]) + struct.pack("<H", 20) + bytes([4, 253, 4, 0x86, 0, 4, 0x85, 1, 4, 0x85, 2, 2, 0x84])
    for la, lo, e, t in points:
        recs += bytes([0x00]) + struct.pack("<IiiH", int(t - 631065600), round(la * sc), round(lo * sc), round((e + 500) * 5))
    head = bytearray(struct.pack("<BBHI4s", 14, 0x20, 2100, len(recs), b".FIT")) + b"\0\0"
    head[12:14] = struct.pack("<H", fit_crc(bytes(head[:12])))
    data = bytes(head) + recs
    return data + struct.pack("<H", fit_crc(data))


def test_parse_time():
    assert parse_time("2024-07-14T10:00:00Z") == START
    assert parse_time("2024-07-14T10:00:00.500Z") == START + 0.5
    assert parse_time("2024-07-14T12:00:00+02:00") == START
    assert parse_time("2024-07-14T05:30:00-0430") == START
    assert parse_time("2024-07-14T10:00:00") == START          # no offset: UTC
    for bad in ("", None, "yesterday", "2024-13-45T99:00:00Z"):
        assert parse_time(bad) is None


def test_a_recorded_ride_becomes_a_ghost():
    r = build_route(gpx(ride(600)))
    assert len(r["ghosts"]) == 1
    g = r["ghosts"][0]
    assert g["name"] == "Stage 15" and g["date"] == "2024-07-14" and len(g["t"]) == len(r["points"])
    ghost = ghosts.imported(r, ghosts.IMPORTED)
    assert ghost.finish_time == pytest.approx(599, abs=1)
    assert ghost.length == pytest.approx(r["distance_m"])
    assert ghost.time_at(3000) == pytest.approx(300, abs=1)      # 10 m/s
    assert ghost.label == "Stage 15 9:59"
    # one choice: it never stopped
    c = ghosts.imported_candidates(r)
    assert [x["id"] for x in c] == ["imported"] and c[0]["imported"] and c[0]["finished"]
    # a handicap: 80% of its speed
    slow = ghost.paced(80)
    assert slow.time_at(3000) == pytest.approx(375, abs=1) and slow.length == ghost.length
    assert ghost.paced(100) is ghost


def test_stops_count_only_when_asked():
    r = build_route(gpx(ride(600, stop_at=300, stop_s=240)))
    moving = ghosts.imported(r, ghosts.IMPORTED)
    stops = ghosts.imported(r, ghosts.IMPORTED_STOPS)
    assert moving.finish_time == pytest.approx(599, abs=3)
    assert stops.finish_time == pytest.approx(599 + 240, abs=3)
    assert stops.time_at(4000) - moving.time_at(4000) == pytest.approx(240, abs=3)   # after the café
    c = ghosts.imported_candidates(r)
    assert [(x["id"], x["stops"]) for x in c] == [("imported", False), ("imported-stops", True)]
    assert c[1]["label"] == "13:59"


def test_files_without_usable_times_have_no_ghost():
    assert "ghosts" not in build_route(gpx(ride(300), times=False))      # a planned route
    pts = ride(300)
    scrambled = [(la, lo, e, START + (i * 7919) % 300) for i, (la, lo, e, _) in enumerate(pts)]
    assert "ghosts" not in build_route(gpx(scrambled))                   # times all over the place
    assert "ghosts" not in build_route(gpx(ride(30)))                    # under a minute
    r = build_route(gpx(ride(300), times=False))
    assert ghosts.imported(r, ghosts.IMPORTED) is None and ghosts.imported_candidates(r) == []


def test_tcx_and_fit_rides():
    pts = ride(400)
    fmt = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    tcx = ('<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
           "<Activities><Activity><Lap><Track>" + "".join(
               f"<Trackpoint><Time>{fmt(t)}</Time><Position><LatitudeDegrees>{la}</LatitudeDegrees>"
               f"<LongitudeDegrees>{lo}</LongitudeDegrees></Position><AltitudeMeters>{e}</AltitudeMeters></Trackpoint>"
               for la, lo, e, t in pts) + "</Track></Lap></Activity></Activities></TrainingCenterDatabase>")
    r = build_route(tcx)
    assert ghosts.imported(r, "imported").finish_time == pytest.approx(399, abs=1)

    name, track, times = parse_timed_track(fit(pts))
    assert len(track) == 400 and times[0] == START and times[-1] == START + 399
    assert track[10][0] == pytest.approx(LAT, abs=1e-6) and track[10][2] == pytest.approx(pts[10][2], abs=0.2)
    r = build_route(fit(pts), fallback_name="morning ride")
    assert r["name"] == "morning ride"
    assert r["distance_m"] == pytest.approx(3990, rel=0.01)
    assert ghosts.imported(r, "imported").finish_time == pytest.approx(399, abs=1)


def test_strava_streams_keep_their_times():
    pts = ride(200)
    data = points_gpx("Morning Ride", [(la, lo, e) for la, lo, e, _ in pts], [t for *_, t in pts])
    _, track, times = parse_timed_track(data)
    assert times[0] == START and times[-1] == START + 199
    assert "ghosts" in build_route(data)
    assert b"<time>" not in points_gpx("x", [(la, lo, e) for la, lo, e, _ in pts])


def test_find_and_sharing():
    r = build_route(gpx(ride(300)))
    assert ghosts.find(None, r, "imported").finish_time == pytest.approx(299, abs=1)
    assert ghosts.find(None, r, "imported", out_and_back=True) is None
    assert ghosts.find(None, r, "../../etc/passwd") is None
    assert "ghosts" not in shareable(r) and "ghosts" in r
    r["ghosts"] = [{"t": "junk"}]
    assert ghosts.imported(r, "imported") is None


# ---------------------------------------------------------------- server --
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", lambda *_a, **_k: (lambda lats, lons: [100.0] * len(lats)))
    return tmp_path


def test_race_an_imported_ride_in_the_app(env, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            form = aiohttp.FormData()
            form.add_field("file", fit(ride(600, stop_at=200, stop_s=120)), filename="stage_15.fit",
                           content_type="application/octet-stream")
            body = await (await c.post("/api/routes", data=form)).json()
            assert body["name"] == "stage 15"
            rid = body["id"]
            offered = await (await c.get(f"/api/ghosts?route_id={rid}")).json()
            assert [(g["id"], g["imported"]) for g in offered] == [("imported", True), ("imported-stops", True)]
            assert offered[0]["name"] == "stage 15"
            # not for out and back or laps: the recording is this route once, its way
            assert await (await c.get(f"/api/ghosts?route_id={rid}&out_and_back=1")).json() == []
            # the route as the page (and other simbicis) get it: without the recording
            data = await (await c.get(f"/api/routes/{rid}")).json()
            assert "ghosts" not in data and data["has_ghost"] is True

            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": rid, "ghost_id": "imported", "ghost_pace": 80})
            await ws.send_json({"cmd": "resume"})
            session, st = None, None
            while st is None:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "session":
                    session = msg
                if msg["type"] == "state" and msg["state"] == "riding" and msg.get("ghost"):
                    st = msg
            assert session["ghost"].startswith("stage 15 ")
            assert st["ghost"]["activity_id"] == "imported"
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())
