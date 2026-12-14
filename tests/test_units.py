"""Display units (openride/units.py and the browser's i18n.js): conversions and rounding, the
``units`` setting (default from the locale, an explicit choice wins), and everything stored
staying metric."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from openride import units
from openride.config import Settings, SettingsError

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------ conversions --
def test_exact_definitions():
    assert units.M_PER_MI == 1609.344
    assert units.M_PER_FT == 0.3048
    assert units.KG_PER_LB == 0.45359237


@pytest.mark.parametrize("kind, metric, imperial", [
    ("distance_m", 1609.344, 1.0),
    ("distance_m", 100_000, 62.13711922373339),
    ("distance_km", 160.9344, 100.0),
    ("height", 0.3048, 1.0),
    ("height", 8848, 29028.871391076115),
    ("speed", 16.09344, 10.0),
    ("weight", 0.45359237, 1.0),
    ("weight", 75, 165.3466966387),
    ("temp", 100, 212.0),
    ("temp", -40, -40.0),
    ("temp", 0, 32.0),
])
def test_conversions_both_ways(kind, metric, imperial):
    assert units.to_imperial(kind, metric) == pytest.approx(imperial, rel=1e-12)
    assert units.from_imperial(kind, imperial) == pytest.approx(metric, rel=1e-12)


def test_rounding_for_display():
    assert units.display_value("weight", 75, "imperial") == 165.3
    assert units.display_value("weight", 75, "metric") == 75.0
    assert units.display_value("distance_km", 100, "imperial", 2) == 62.14
    assert units.display_value("height", 1000, "imperial", 0) == 3281


def test_typed_values_round_trip_without_drift():
    # anything typed in lb with one decimal shows the same number after it is saved in kg
    for tenth in range(500, 4001):
        lb = tenth / 10
        kg = units.read_value("weight", lb, "imperial")
        assert units.display_value("weight", kg, "imperial") == lb
        # saved again untouched: the kg stay exactly what they were
        assert units.read_value("weight", units.display_value("weight", kg, "imperial"), "imperial", original=kg) == kg
    # a metric value saved through an imperial form many times never moves
    for kg in (52.3, 68.0, 75.0, 81.65, 99.99):
        v = kg
        for _ in range(10):
            v = units.read_value("weight", units.display_value("weight", v, "imperial"), "imperial", original=v)
        assert v == kg
    # a changed field is converted
    assert units.read_value("weight", 170, "imperial", original=75) == pytest.approx(77.1107029)
    assert units.read_value("weight", 76, "metric", original=75.04) == 76.0
    assert units.read_value("weight", 75.0, "metric", original=75.04) == 75.04


# ------------------------------------------------------------ the setting --
@pytest.mark.parametrize("locales, expected", [
    ("en-US,en;q=0.9", "imperial"),
    ("en-us", "imperial"),
    (["en_US"], "imperial"),
    ("en-GB,en-US;q=0.8", "metric"),
    ("es-US", "metric"),
    ("es-ES,es;q=0.9", "metric"),
    ("en", "metric"),
    ("", "metric"),
    (None, "metric"),
])
def test_default_from_the_locale(locales, expected):
    assert units.locale_units(locales) == expected
    assert units.resolve("auto", locales) == expected


def test_explicit_choice_wins():
    assert units.resolve("metric", "en-US") == "metric"
    assert units.resolve("imperial", "es-ES") == "imperial"
    assert units.resolve("", "en-US") == "imperial"


def test_settings_default_and_override(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = Settings()
    assert s.units == "auto"
    s.update({"units": "Imperial"}, strict=True)
    assert s.units == "imperial"
    with pytest.raises(SettingsError) as e:
        s.update({"units": "furlongs", "ftp_w": 300}, strict=True)
    assert "units" in e.value.errors and s.units == "imperial" and s.ftp_w == 200   # nothing applied
    s.rider_weight_kg = 74.84274105
    s.save()
    again = Settings.load()
    assert again.units == "imperial"
    assert again.rider_weight_kg == 74.84274105            # kg kept exactly, never in lb
    # a hand-edited bad value keeps the default; the rest loads
    (tmp_path / "settings.json").write_text(json.dumps({"units": 3, "ftp_w": 250}), encoding="utf-8")
    s = Settings.load()
    assert s.units == "auto" and s.ftp_w == 250


def test_settings_api_keeps_weights_metric(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    from aiohttp.test_utils import TestClient, TestServer

    import openride.server as server

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            st = await (await c.get("/api/settings")).json()
            assert st["units"] == "auto"
            # the browser sends kg even when the rider typed 180 lb
            kg = units.read_value("weight", 180, "imperial")
            r = await c.put("/api/settings", json={"units": "imperial", "rider_weight_kg": kg})
            assert r.status == 200
            st = await r.json()
            assert st["units"] == "imperial" and st["rider_weight_kg"] == kg
            assert units.display_value("weight", st["rider_weight_kg"], "imperial") == 180.0
            r = await c.put("/api/settings", json={"units": "stone"})
            assert r.status == 400 and "units" in (await r.json())["fields"]
            saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
            assert saved["units"] == "imperial" and saved["rider_weight_kg"] == kg
        finally:
            await c.close()
    asyncio.run(go())


def test_companion_state_carries_the_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    from aiohttp.test_utils import TestClient, TestServer

    import openride.server as server

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            core = c.server.app[server.CORE]
            assert core.companion.state()["units"] == "auto"
            core.settings.units = "imperial"
            assert core.companion.state() == {"type": "idle", "rider": "Rider", "units": "imperial"}
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------------ the browser --
@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_units_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/units.test.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "units: ok" in r.stdout


def test_js_and_python_constants_agree():
    js = (ROOT / "openride/web/i18n.js").read_text(encoding="utf-8")
    assert f"M_PER_MI = {units.M_PER_MI};" in js
    assert f"M_PER_FT = {units.M_PER_FT};" in js
    assert f"KG_PER_LB = {units.KG_PER_LB};" in js
