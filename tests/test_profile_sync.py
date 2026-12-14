"""Exercise both ends of profile sync on loopback with throwaway settings."""
from urllib.parse import parse_qs, urlsplit

from aiohttp.test_utils import TestClient, TestServer

from openride import account, server
from test_accounts import run
from test_accounts_apps import CB, STATE, bearer, connect_url, connected


async def grant(e):
    csrf = await e.csrf(connect_url())
    r = await e.c.post("/connect/openride", data={"csrf": csrf, "redirect_uri": CB, "state": STATE,
                                                  "decision": "allow", "profile_sync": "yes"}, allow_redirects=False)
    return parse_qs(urlsplit(r.headers["Location"]).query)["code"][0]


def test_profile_requires_distinct_revocable_grant(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        assert (await e.c.get("/api/profile", headers=bearer(token))).status == 401
        assert 'name="profile_sync" value="yes">' in await (await e.c.get(connect_url())).text()
        r = await e.c.post("/api/connect/token", json={"code": await grant(e), "redirect_uri": CB})
        d = await r.json()
        assert (await e.c.get("/api/profile", headers=bearer(d["token"]))).status == 401
        key = d["sync_token"]
        stored = e.acc.store.db.execute("SELECT sync_hash FROM app_tokens WHERE sync_hash IS NOT NULL").fetchone()[0]
        assert key != stored and key != d["token"]
        headers = bearer(key)
        assert (await e.c.get("/api/me", headers=headers)).status == 401
        data = await (await e.c.get("/api/profile", headers=headers)).json()
        assert not {"age", "email", "region", "country", "sync_location", "password_hash"} & data["profile"].keys()

        async def update(**changes):
            return await e.c.post("/api/profile", headers=headers, json={"revision": data["revision"], "changes": changes})

        for changes in ({"age": 28}, {"email": "x@y.io"}, {"country": "Spain"}, {"jersey_color": "invalid"},
                        {"ftp_w": -10}, {"sync_location": 1}):
            assert (await update(**changes)).status == 400
        assert (await update(ftp_w=251)).status == 200
        assert (await update(ftp_w=252)).status == 409
        stale = await e.post("/account/profile", display_name="Ada", revision=str(data["revision"]), ftp_w="150")
        assert stale.status == 409 and e.user()["ftp_w"] == 251
        page = await (await e.c.get("/account")).text()
        assert "251 W" in page and "Last profile sync" in page and "2 connected" in page
        await e.c.post("/api/token/revoke", headers=bearer(d["token"]))
        assert (await e.c.get("/api/profile", headers=headers)).status == 401
    run(test, tmp_path)


def test_profile_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path / "local"))

    async def test(e):
        await e.register()
        await e.login()
        fields = dict(display_name="Ada Rider", weight_kg="62.5", country="Spain", region="Madrid",
                      age="37", jersey_color="#0088ff", avatar="bolt", height_cm="166", sync_location="yes")
        assert (await e.post("/account/profile", **fields)).status == 303
        url = str(e.c.make_url("")).rstrip("/")
        local = server.make_app(sim=True)
        async with TestClient(TestServer(local)) as c:
            await c.put("/api/settings", json={"accounts_url": url, "ftp_w": 280, "bike_weight_kg": 11})
            acc = await account.exchange(url, await grant(e), CB)
            assert "sync_token" not in local[server.CORE].race_account()
            for path in ("/api/account", "/api/settings", "/api/race"):
                assert acc["sync_token"] not in await (await c.get(path)).text()

            async def sync(action="preview", preview="", keys=()):
                return await c.post("/api/account/profile", json={"action": action, "preview": preview, "fields": keys})

            view = await (await sync()).json()
            assert "age" not in [x["key"] for x in view["rows"]]
            assert (await sync("pull", view["preview"], ["network_secret"])).status == 400
            await c.put("/api/settings", json={"ftp_w": 275})
            assert (await sync("pull", view["preview"], ["weight_kg"])).status == 409
            view = await (await sync()).json()
            keys = ["display_name", "weight_kg", "country", "region", "height_cm", "avatar", "jersey_color"]
            assert (await sync("pull", view["preview"], keys)).status == 200
            settings = await (await c.get("/api/settings")).json()
            assert settings["rider_weight_kg"] == 62.5 and settings["look"]["body"]["height"] == 1.66
            assert "rider_height_cm" not in settings      # one height: the rider's body in the look
            assert settings["rider_name"] == "Ada Rider" and settings["rider_region"] == "Madrid"
            assert settings["look"]["jersey"]["colors"][0] == "#0088ff"
            assert settings["bike_weight_kg"] == 11 and settings["ftp_w"] == 275
            view = await (await sync()).json()
            assert (await sync("push", view["preview"], ["ftp_w"])).status == 200
            assert e.user()["ftp_w"] == 275 and e.user()["age"] == 37
            assert (await (await c.get("/api/account")).json())["synced_at"]
            view = await (await sync()).json()
            await e.post("/account/profile", **{**fields, "sync_location": ""})
            assert (await sync("push", view["preview"], ["ftp_w"])).status == 409
            await c.put("/api/settings", json={"rider_country": "Canada"})
            assert "country" not in [x["key"] for x in (await (await sync()).json())["rows"]]
            assert (await c.get("/api/settings")).status == 200
            await c.delete("/api/account")
            assert (await sync()).status == 403
    run(test, tmp_path)


def test_names_fit_the_road_and_height_is_the_look_body():
    from openride import profile_sync
    long = "Alexandra Catalina de la Fuente"               # 31 characters: fine online, too long on the road
    online = profile_sync.remote_values({"display_name": long, "height_cm": 166})
    assert online["display_name"] == long[:24].strip() and len(online["display_name"]) <= profile_sync.ROAD_NAME
    # a height the 3D rider cannot take (1.50-2.05 m) is shown but cannot be pulled
    assert "height_cm" not in profile_sync.checked({"height_cm": 120})
    assert profile_sync.checked({"height_cm": 166})["height_cm"] == 166
