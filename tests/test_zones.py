"""Power and heart-rate zones: settings validation, time in zone, ride summaries, lazy backfill."""
import asyncio
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import training, zones
from openride.config import Settings

from test_training import TODAY, save_ride


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    return tmp_path


def samples(powers, hrs=None, step=1.0):
    return [{"el": i * step, "power": p, "hr": (hrs[i] if hrs else 0)} for i, p in enumerate(powers)]


def test_defaults_are_coggan_and_five_hr_zones():
    s = Settings()
    assert zones.power_edges(s, 200) == [110, 150, 180, 210, 240, 300]
    assert zones.hr_edges(s) is None                    # no max HR yet: no HR zones
    s.max_hr = 200
    assert zones.hr_edges(s) == [120, 140, 160, 180]
    s.update({"hr_zone_basis": "lthr", "lthr": 170, "hr_zones": zones.HR_DEFAULT["lthr"]})
    assert zones.hr_edges(s) == [137.7, 153, 159.8, 170]


def test_zone_edges_belong_to_the_lower_zone():
    e = [110, 150, 180, 210, 240, 300]
    assert [zones.zone_of(v, e) for v in (0, 110, 110.1, 180, 211, 300, 301, 2000)] == [0, 0, 1, 2, 4, 5, 6, 6]


def test_time_in_zones_uses_riding_time_and_skips_missing_hr():
    s = samples([100, 100, 200, 400], hrs=[0, 150, 150, 190], step=2.0)
    assert zones.time_in_zones(s, "power", [150, 300]) == [3, 2, 2]     # first sample counts 1 s
    assert zones.time_in_zones(s, "hr", [160, 180], skip_zero=True) == [4, 0, 2]
    # a pause (big gap in el) counts one second, not the gap
    gap = [{"el": 0.0, "power": 100}, {"el": 600.0, "power": 100}]
    assert zones.time_in_zones(gap, "power", [150]) == [2, 0]


@pytest.mark.parametrize("data, ok", [
    ({"power_zones": [0.55, 0.75, 0.9, 1.05, 1.2, 1.5]}, True),
    ({"power_zones": [0.6, 0.8]}, True),
    ({"power_zones": []}, False),                             # one zone
    ({"power_zones": [0.5] * 7}, False),                      # eight zones
    ({"power_zones": [0.75, 0.55]}, False),                   # not increasing
    ({"power_zones": [0.55, "x"]}, False),
    ({"power_zones": [0.1, 0.5]}, False),                     # below 20 %
    ({"power_zones": "0.5,0.7"}, False),
    ({"hr_zones": [0.6, 0.7, 0.8, 0.9]}, True),
    ({"hr_zones": [0.6, 0.6]}, False),
    ({"hr_zone_basis": "lthr"}, True),
    ({"hr_zone_basis": "rpe"}, False),
    ({"max_hr": "190"}, True), ({"max_hr": 0}, True), ({"max_hr": ""}, True),
    ({"max_hr": 300}, False), ({"lthr": "abc"}, False), ({"lthr": 50}, False),
])
def test_settings_validation(data, ok):
    assert (zones.check_settings(data) is None) == ok


def test_bad_hand_edited_settings_fall_back_to_defaults():
    s = Settings()
    s.update({"power_zones": [2, 1], "hr_zones": "nope"})
    assert s.power_zones == zones.POWER_DEFAULT and s.hr_zones == zones.HR_DEFAULT["max"]


def test_backfill_uses_the_rides_own_ftp_and_only_once():
    st = Settings()
    st.ftp_w, st.max_hr = 300, 200
    doc = {"summary": {"ftp": 200}, "samples": samples([100] * 10 + [250] * 5, hrs=[150] * 15)}
    assert zones.backfill(doc, st)
    z = doc["summary"]["zones"]
    assert z["power"]["edges"][0] == 110 and z["power"]["s"] == [10, 0, 0, 0, 0, 5, 0]
    assert z["hr"]["s"] == [0, 0, 15, 0, 0] and z["hr"]["basis"] == "max"
    assert not zones.backfill(doc, st)
    assert not zones.backfill({"summary": "x"}, st) and not zones.backfill({}, st)


def test_settings_api_validates_zones(home):
    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            r = await c.put("/api/settings", json={"power_zones": [0.6, 0.5]})
            assert r.status == 400 and "higher" in (await r.json())["error"]
            r = await c.put("/api/settings", json=[1, 2])
            assert r.status == 400
            r = await c.put("/api/settings", json={"power_zones": [0.6, 0.8, 1.0], "hr_zone_basis": "lthr",
                                                   "hr_zones": [0.85, 0.95, 1.05], "lthr": "165"})
            s = await r.json()
            assert r.status == 200 and s["power_zones"] == [0.6, 0.8, 1.0] and s["lthr"] == 165
            assert json.loads((home / "settings.json").read_text(encoding="utf-8"))["hr_zones"] == [0.85, 0.95, 1.05]
        finally:
            await c.close()
    asyncio.run(go())


def test_activity_list_backfills_old_rides_once(home):
    aid = save_ride(home, date(2026, 12, 10), [100] * 30 + [300] * 30, ftp=200)
    p = home / "activities" / f"{aid}.json"
    assert "zones" not in json.loads(p.read_text(encoding="utf-8"))["summary"]

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            return await (await c.get("/api/activities")).json()
        finally:
            await c.close()
    acts = asyncio.run(go())
    z = acts[0]["zones"]
    assert z["power"]["s"] == [30, 0, 0, 0, 0, 30, 0] and z["hr"] is None     # no max HR set
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["summary"]["zones"] == z and len(saved["samples"]) == 60
    mtime = p.stat().st_mtime_ns
    asyncio.run(go())
    assert p.stat().st_mtime_ns == mtime                                    # not rewritten again


def test_weekly_totals_sum_time_in_zone(home):
    st = Settings()
    st.max_hr = 190
    for d, pw in ((date(2026, 12, 7), [100] * 60), (date(2026, 12, 9), [200] * 30)):
        aid = save_ride(home, d, pw, ftp=200)
        p = home / "activities" / f"{aid}.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        zones.backfill(doc, st)
        p.write_text(json.dumps(doc), encoding="utf-8")
    save_ride(home, date(2026, 12, 8), [150] * 20, hour=9)     # an old ride without zones: not counted
    rides = training.TrainingIndex(home / "activities", home / "index.json").update()
    week = training.weekly_totals(rides, TODAY, weeks=1)[0]
    assert week["power_zones"] == [60, 0, 0, 30, 0, 0, 0]
    assert week["hr_zones"] == [0, 0, 90, 0, 0]          # 140 bpm = 74 % of 190: Z3
    assert week["rides"] == 3


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_browser_zones_agree_with_the_server(tmp_path):
    """zones.js puts values in the same zones as zones.py and has a colour for every zone."""
    root = Path(__file__).parent.parent
    edges = zones.power_edges(Settings(), 250)
    values = [0, 137.5, 137.6, 200, 262.5, 300, 375, 375.1, 900]
    script = tmp_path / "z.mjs"
    script.write_text(f"""
      import {{ zoneOf, ZONE_COLORS, POWER_DEFAULT, HR_DEFAULT, configureZones, powerZone, zoneStrip, zonesBlock }} from {json.dumps((root / 'openride/web/zones.js').as_uri())};
      configureZones({{ ftp_w: 250 }});
      console.log(JSON.stringify({{ zones: {json.dumps(values)}.map(v => zoneOf(v, {json.dumps(edges)})),
        hud: {json.dumps(values)}.map(powerZone), colours: ZONE_COLORS.length, power: POWER_DEFAULT, hr: HR_DEFAULT,
        strip: zoneStrip([10, 0, 5]).split('<i ').length - 1, empty: zoneStrip([0, 0]) + zonesBlock({{}}) }}));""", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    want = [zones.zone_of(v, edges) for v in values]
    assert got["zones"] == want and got["hud"] == want
    assert got["colours"] == zones.ZONES_MAX
    assert got["power"] == zones.POWER_DEFAULT and got["hr"] == zones.HR_DEFAULT
    assert got["strip"] == 2 and got["empty"] == ""
