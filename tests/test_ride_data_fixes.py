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
         "trainer_address": "AA:BB", "tile_sources": 5}))
    s = Settings.load()
    assert s.ftp_w == 200 and s.rider_weight_kg == 75.0
    assert s.strava_client_secret == "keepme" and s.trainer_address == "AA:BB"
    assert isinstance(s.tile_sources, dict) and "elevation" in s.tile_sources
    s.save()
    assert json.loads((home / "settings.json").read_text())["strava_client_secret"] == "keepme"
    assert not list(home.glob("*.part"))


def test_settings_load_survives_a_non_object_file(home):
    (home / "settings.json").write_text("[1, 2]")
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
    doc = json.loads((tmp_path / f"{aid}.json").read_text())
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
