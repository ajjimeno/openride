"""Route areas: the country and region of a route's start, and the grouped route list."""
import asyncio
from pathlib import Path

import simbici.server as server
from simbici import places
from simbici.route import RouteStore

from test_server import FakeDem, client, upload

ROOT = Path(__file__).parent.parent
REAL_REQUEST = places._request      # before the offline fixture replaces it
VICTORIA = {"address": {"state": "Victoria", "country": "Australia", "country_code": "au"}}


def route(rid, lat=-37.4, lon=144.6):
    return {"id": rid, "name": rid, "distance_m": 10.0, "ascent_m": 1.0, "loop": False,
            "points": [[lat, lon, 100.0, 0.0], [lat, lon + 0.0001, 101.0, 10.0]]}


def test_parse_nominatim_answers():
    assert places.parse(VICTORIA) == {"country": "Australia", "region": "Victoria"}
    assert places.parse({"address": {"province": "Castellón", "country": "Spain"}}) == {"country": "Spain", "region": "Castellón"}
    assert places.parse({"address": {"country": "Monaco"}}) == {"country": "Monaco", "region": ""}
    # the open sea, or anything unexpected: a place, but an empty one
    for odd in ({"error": "Unable to geocode"}, {}, [], {"address": "x"}, {"address": {"country": 7}}):
        assert places.parse(odd) == {"country": "", "region": ""}


def test_only_a_rounded_start_is_sent(monkeypatch):
    seen = []

    def no_network(req, timeout):
        seen.append(req.full_url)
        raise OSError("offline")
    monkeypatch.setattr(places.urllib.request, "urlopen", no_network)
    monkeypatch.setattr(places, "_request", REAL_REQUEST)
    assert places.lookup(-37.4123456, 144.5987654) is None
    assert "lat=-37.41&" in seen[0] and "lon=144.60&" in seen[0] and "37.4123" not in seen[0]


def test_tagging_and_retry_after_a_failure(tmp_path, monkeypatch):
    store = RouteStore(tmp_path)
    for rid in ("aaaaaa", "bbbbbb"):
        store.save(route(rid))
    assert places.tag_all(store) == 0                       # offline: nothing tagged, nothing lost
    assert [r["located"] for r in store.list()] == [False, False]

    calls = []
    monkeypatch.setattr(places, "_request", lambda lat, lon: calls.append((lat, lon)) or VICTORIA)
    assert places.tag_all(store) == 0 and not calls         # just failed: not asked again yet
    monkeypatch.setattr(places, "_failed_at", 0.0)
    before = [r["id"] for r in store.list()]
    assert places.tag_all(store) == 2 and len(calls) == 2
    after = store.list()
    assert [r["id"] for r in after] == before               # tagging doesn't reorder the list
    assert {(r["country"], r["region"]) for r in after} == {("Australia", "Victoria")}
    assert places.tag_all(store) == 0 and len(calls) == 2   # looked up once, then stored


def test_grouping_puts_unknown_routes_last():
    rs = [{"id": 1, "country": "Spain"}, {"id": 2, "country": ""}, {"id": 3, "country": "Australia"},
          {"id": 4, "country": "Spain"}, {"id": 5}]
    assert [(k, [r["id"] for r in g]) for k, g in places.grouped(rs)] == [
        ("Australia", [3]), ("Spain", [1, 4]), ("Other", [2, 5])]


def test_uploaded_routes_carry_their_area(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)

    async def go():
        c = await client()
        try:
            # imported offline: listed without an area
            await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-macedon.gpx")
            r, = await (await c.get("/api/routes")).json()
            assert (r["country"], r["region"], r["located"]) == ("", "", False)
            # back online: the next listing fills it in, and a new import has it straight away
            monkeypatch.setattr(places, "_request", lambda lat, lon: VICTORIA)
            monkeypatch.setattr(places, "_failed_at", 0.0)
            r, = await (await c.get("/api/routes")).json()
            assert (r["country"], r["region"], r["located"]) == ("Australia", "Victoria", True)
            await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-hotham.gpx")
            assert all(x["country"] == "Australia" for x in await (await c.get("/api/routes")).json())
        finally:
            await c.close()

    asyncio.run(go())
