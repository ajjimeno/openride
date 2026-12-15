"""Private ride storage through the real accounts HTTP API, with local simulated readings."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

from simbici import account
from simbici.accounts import activities
from simbici.ble.devices import DeviceManager
from simbici.config import Settings
from simbici.route import Route, build_route
from simbici.session import RideSession
from simbici.workout import Workout, parse_zwo
from test_accounts import GOOD, run
from test_accounts_apps import CB, STATE, bearer, connect_url, connected
from test_core import GPX, ZWO

API = "/api/activities"


def ride(e, seconds=3):
    devices = DeviceManager()
    for key, value in (("trainer_power", 250), ("trainer_cadence", 90), ("hr", 150)):
        devices.metrics.set(key, value)
    session = RideSession(Route(build_route(GPX)), Settings(max_hr=190), devices, e.tmp, workout=Workout(parse_zwo(ZWO)))
    session.state = "riding"
    session.started_at = e.clock.t - seconds
    for _ in range(seconds * 4):
        session.tick(0.25)
    path = e.tmp / f"{session.save()}.json"
    return json.loads(path.read_text(encoding="utf-8"))


async def code(e, gps=False, allow=True, c=None, progress=False):
    c = c or e.c
    data = {"csrf": await e.csrf(connect_url(), c), "redirect_uri": CB, "state": STATE,
            "decision": "allow", "progress": "yes" if progress else "", "gps": "yes" if gps else "", "activities": "yes" if allow else ""}
    r = await c.post("/connect/simbici", data=data, allow_redirects=False)
    return parse_qs(urlsplit(r.headers["Location"]).query)["code"][0]


async def grant(e, **kwargs):
    r = await e.c.post("/api/connect/token", json={"code": await code(e, **kwargs), "redirect_uri": CB})
    assert r.status == 200
    return await r.json()


def test_activity_permission_is_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "app"))

    async def test(e):
        await e.register()
        await e.login()
        assert (await e.c.get(API)).status == 401
        token, data = await connected(e)
        assert "activity_token" not in data
        assert (await e.c.get(API, headers=bearer(token))).status == 401
        assert "activity_token" not in await grant(e, gps=True, allow=False)
        url = str(e.c.make_url("")).rstrip("/")
        acc = await account.exchange(url, await code(e), CB)
        key = acc["activity_token"]
        assert key not in json.dumps(account.public(url)) and account.public(url)["can_upload_activities"]
        assert key != acc["token"] and key not in str(list(e.acc.store.db.iterdump()))
        assert (await e.c.get("/api/profile", headers=bearer(key))).status == 401
        assert (await e.c.get("/api/me", headers=bearer(key))).status == 401
        assert (await e.c.get(API, headers=bearer(key))).status == 200
        await account.sign_out()
        assert (await e.c.get(API, headers=bearer(key))).status == 401
    run(test, tmp_path)


def test_workout_roundtrip_retries_and_export(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        h = bearer((await grant(e))["activity_token"])
        doc = ride(e, 400)
        assert len(json.dumps(doc)) > 65536
        doc["include_gps"] = True
        doc["summary"]["extra"] = "private"
        results = await asyncio.gather(*(e.c.post(API, json=doc, headers=h) for _ in range(2)))
        assert sorted(x.status for x in results) == [200, 201]
        aid = (await results[0].json())["id"]
        assert (await results[1].json())["id"] == aid and e.count("activities") == 1
        page = await (await e.c.get(API, headers=h)).json()
        assert page["next_offset"] is None and "samples" not in page["activities"][0]
        item = await (await e.c.get(API + "/" + aid, headers=h)).json()
        assert item["summary"]["zones"] == doc["summary"]["zones"]
        assert item["intervals"] == doc["intervals"] and len(item["samples"]) == len(doc["samples"])
        assert "workout" not in item and "extra" not in item["summary"]
        assert all("lat" not in x and "lon" not in x for x in item["samples"])
        doc["summary"]["distance_m"] += 10
        assert (await e.c.post(API, json=doc, headers=h)).status == 409
        export = await (await e.post("/account/export", current=GOOD)).json()
        assert export["activities"] == [item]
        await e.post("/account/delete", confirm="DELETE", current=GOOD)
        assert e.count("activities") == 0
    run(test, tmp_path)


def test_gps_and_ownership(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com")
        await e.login()
        b = await e.browser()
        await e.login("other@example.com", c=b)
        owner = bearer((await grant(e, gps=True))["activity_token"])
        restricted = bearer((await grant(e))["activity_token"])
        other = bearer((await grant(e, c=b))["activity_token"])
        doc = ride(e)
        aid = (await (await e.c.post(API, headers=owner, json=doc)).json())["id"]
        assert "lat" not in (await (await e.c.get(API + "/" + aid, headers=owner)).json())["samples"][0]
        doc["summary"]["id"] = "20270101-123456"
        doc["include_gps"] = True
        aid = (await (await e.c.post(API, headers=owner, json=doc)).json())["id"]
        url = API + "/" + aid
        assert (await (await e.c.get(url, headers=owner)).json())["samples"][0]["lat"] == doc["samples"][0]["lat"]
        assert "lat" not in (await (await e.c.get(url, headers=restricted)).json())["samples"][0]
        assert (await e.c.get(url, headers=other)).status == 404
        assert not (await (await e.c.get(API, headers=other)).json())["activities"]
        assert (await e.c.post(API, headers=other, json=doc)).status == 201
        delete = f"/account/activities/{aid}/delete"
        assert (await e.c.post(delete)).status == 403
        assert (await e.post(delete, c=b, form_at="/account")).status == 404
        assert (await e.post(delete, form_at="/account")).status == 204
        assert (await e.c.get(url, headers=owner)).status == 404
        assert e.count("activities") == 2
    run(test, tmp_path)


def test_activity_validation_limits_and_expiry(tmp_path, monkeypatch):
    async def test(e):
        await e.register()
        await e.login()
        h = bearer((await grant(e))["activity_token"])
        doc = ride(e)
        assert (await e.c.post(API, json={}, headers=h)).status == 400
        for invalid in ({"samples": []}, {"samples": [None]}, {"summary": {**doc["summary"], "start": e.clock.t + 1}},
                        {"summary": {**doc["summary"], "distance_m": float("nan")}}):
            assert (await e.c.post(API, json={**doc, **invalid}, headers=h)).status == 400
        with monkeypatch.context() as m:
            m.setattr(activities, "MAX_UPLOAD", 100)
            assert (await e.c.post(API, json=doc, headers=h)).status == 413
        assert e.count("activities") == 0
        r = await e.c.post(API, json=doc, headers=h)
        aid = (await r.json())["id"]
        e.clock.t = doc["summary"]["start"] + activities.WINDOW
        assert (await e.c.get(API + "/" + aid, headers=h)).status == 404
        assert not (await (await e.c.get(API, headers=h)).json())["activities"]
        assert (await e.c.post(API, headers=h, json=doc)).status == 400
        e.acc.store.purge()
        assert e.count("activities") == 0
    run(test, tmp_path)


def test_activity_history_pagination_and_quota(tmp_path, monkeypatch):
    monkeypatch.setattr(activities, "PAGE", 1)
    monkeypatch.setattr(activities, "MAX_RIDES", 2)

    async def test(e):
        await e.register()
        await e.login()
        h = bearer((await grant(e))["activity_token"])
        doc = ride(e)
        for n, status in enumerate([201, 201, 413]):
            doc["summary"].update(id=f"20260101-12345{n}", start=e.clock.t - 100 + n)
            assert (await e.c.post(API, json=doc, headers=h)).status == status
        first = await (await e.c.get(API, headers=h)).json()
        assert first["next_offset"] == 1 and first["activities"][0]["summary"]["id"].endswith("1")
        second = await (await e.c.get(API + "?offset=1", headers=h)).json()
        assert second["next_offset"] is None and second["activities"][0]["summary"]["id"].endswith("0")
        assert (await e.c.get(API + "?offset=-1", headers=h)).status == 400
    run(test, tmp_path)


def test_private_history_detail_filters_and_tcx(tmp_path):
    import xml.etree.ElementTree as ET

    async def test(e):
        await e.register()
        await e.register("other@example.com")
        await e.login()
        b = await e.browser()
        await e.login("other@example.com", c=b)
        h = bearer((await grant(e, gps=True))["activity_token"])
        base = "/account/activities"
        assert (await (await e.browser()).get(base, allow_redirects=False)).status == 303
        doc = ride(e, 40)
        doc["summary"]["route_name"] = "<script>Hill</script>"
        doc["summary"]["workout"] = "Tempo"
        for gps in (True, False):
            doc["include_gps"] = gps
            doc["summary"]["id"] = f"20261214-10000{int(gps)}"
            aid = (await (await e.c.post(API, headers=h, json=doc)).json())["id"]
            detail = base + "/" + aid
            assert (await b.get(detail)).status == (await b.get(detail + ".tcx")).status == 404
            html = await (await e.c.get(detail)).text()
            assert "&lt;script&gt;Hill" in html and "Workout intervals" in html and "Time in zones" in html
            assert ('class="ride-plot route"' in html) == gps
            assert html.count("data-values=") == 5
            tcx = await e.c.get(detail + ".tcx")
            assert tcx.status == 200 and "attachment" in tcx.headers["Content-Disposition"]
            root = ET.fromstring(await tcx.read())
            assert any(n.tag.endswith("Position") for n in root.iter()) == gps
        assert "Hill" in await (await e.c.get("/account")).text()
        assert "Hill" not in await (await b.get(base)).text()
        assert "Hill" in await (await e.c.get(base + "?q=hill&workout=tempo&sort=distance_m")).text()
        assert "Hill" not in await (await e.c.get(base + "?date=2000-01-01")).text()
        assert (await e.post(detail + "/delete", form_at=detail, **{"return": "history"})).status == 303
        assert (await e.c.get(detail)).status == 404
    run(test, tmp_path)
