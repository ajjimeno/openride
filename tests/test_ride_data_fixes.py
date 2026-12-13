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
