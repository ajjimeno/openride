"""The rider's look: validated in settings.json, in group-ride rider states, and the read-only
/models route for an optional glTF rider."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import config, group
from openride.look import DEFAULT_LOOK, clean_look

ROOT = Path(__file__).resolve().parent.parent


def test_clean_look_defaults_and_keeps_good_values():
    assert clean_look(None) == DEFAULT_LOOK
    assert clean_look("not a dict") == DEFAULT_LOOK
    good = {
        "jersey": {"pattern": "hoops", "colors": ["#1B4FA0", "#ffffff", "#e63946"], "number": 27, "name": "Ana"},
        "shorts": "bib", "helmet": {"color": "#111111", "shape": "aero"}, "glasses": "gold",
        "socks": {"color": "#000000", "height": "high"}, "shoes": "#222222", "skin": "dark", "ponytail": True,
        "body": {"height": 1.65, "build": "strong"}, "bike": {"frame": "#ffffff", "wheels": "disc", "tape": "#1b4fa0"},
    }
    L = clean_look(good)
    assert L["jersey"] == {"pattern": "hoops", "colors": ["#1b4fa0", "#ffffff", "#e63946"], "number": 27, "name": "ANA"}
    assert L["helmet"] == {"color": "#111111", "shape": "aero"} and L["ponytail"] is True
    assert L["body"] == {"height": 1.65, "build": "strong"} and L["bike"]["wheels"] == "disc"
    assert clean_look(L) == L          # idempotent


def test_clean_look_is_strict():
    bad = {
        "evil": "<script>", "jersey": {"pattern": "camo", "colors": ["red", "#12345", "#abcdefff", "#000000"], "number": 1e9,
                                       "name": "<b>x</b>" * 10, "extra": 1},
        "shorts": "none", "helmet": {"color": "url(x)", "shape": "space"}, "glasses": 3,
        "socks": {"color": "#GGGGGG", "height": "knee"}, "shoes": ["#ffffff"], "skin": "green", "ponytail": "yes",
        "body": {"height": "tall", "build": "huge"}, "bike": {"frame": None, "wheels": "square", "tape": "#fff"},
    }
    L = clean_look(bad)
    assert set(L) == set(DEFAULT_LOOK)
    assert set(L["jersey"]) == {"pattern", "colors", "number", "name"}
    assert L["jersey"]["pattern"] == "panels"
    assert L["jersey"]["colors"] == DEFAULT_LOOK["jersey"]["colors"]     # none of the three is #rrggbb
    assert L["jersey"]["number"] == 999
    assert all(c.isalnum() or c in " .'-" for c in L["jersey"]["name"]) and len(L["jersey"]["name"]) <= 12
    for k in ("shorts", "glasses", "shoes", "skin"):
        assert L[k] == DEFAULT_LOOK[k], k
    assert L["helmet"] == DEFAULT_LOOK["helmet"] and L["socks"] == DEFAULT_LOOK["socks"]
    assert L["ponytail"] is False and L["body"] == DEFAULT_LOOK["body"] and L["bike"] == DEFAULT_LOOK["bike"]
    assert clean_look({"body": {"height": 3.5}})["body"]["height"] == 2.05
    assert clean_look({"body": {"height": float("nan")}})["body"]["height"] == 1.78
    assert clean_look({"body": {"height": True}})["body"]["height"] == 1.78


def test_settings_look_is_validated_and_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = config.Settings.load()
    assert s.look == {}                      # not set yet: the app migrates the old jersey colours
    s.update({"look": {"jersey": {"colors": ["#00ff00", "javascript:", "#0000ff"]}, "skin": "light", "junk": 1}})
    assert s.look["jersey"]["colors"] == ["#00ff00", "#1d3557", "#0000ff"] and s.look["skin"] == "light"
    assert "junk" not in s.look
    s.save()
    data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert data["look"]["skin"] == "light"
    # a hand-edited settings.json is cleaned on load
    data["look"]["bike"] = {"wheels": "<img>"}
    (tmp_path / "settings.json").write_text(json.dumps(data), encoding="utf-8")
    assert config.Settings.load().look["bike"]["wheels"] == "deep"
    s.update({"look": "nonsense"})
    assert s.look == {}


def test_group_rider_look_is_cleaned():
    r = group.clean({"id": "abc", "name": "Ana", "look": {"jersey": {"colors": ["#ff0000"], "pattern": "sash"}, "x": "y",
                                                          "bike": {"frame": "red"}}})
    assert r["look"]["jersey"]["colors"][0] == "#ff0000" and r["look"]["jersey"]["pattern"] == "sash"
    assert "x" not in r["look"] and r["look"]["bike"]["frame"] == DEFAULT_LOOK["bike"]["frame"]
    assert group.clean({"id": "abc"})["look"] is None
    assert group.clean({"id": "abc", "look": "big string"})["look"] is None
    assert group.clean({"id": "abc", "look": ["#ff0000"]})["look"] is None


def test_model_file_only_serves_the_models_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path / "home"))
    models = tmp_path / "home" / "models"
    models.mkdir(parents=True)
    (models / "rider.glb").write_bytes(b"glTF")
    (models / "tex.png").write_bytes(b"png")
    (tmp_path / "home" / "settings.json").write_text("{}", encoding="utf-8")
    (tmp_path / "secret.glb").write_bytes(b"nope")
    assert server.model_file("rider.glb") == (models / "rider.glb").resolve()
    assert server.model_file("tex.png") is not None
    for bad in ["../settings.json", "..%2Fsettings.json", "../../secret.glb", "/etc/passwd", "settings.json", "rider.glb/..",
                ".hidden.glb", "sub/rider.glb", "rider.exe", "missing.glb", "", "a" * 200 + ".glb", "..glb"]:
        assert server.model_file(bad) is None, bad
    try:
        (models / "link.glb").symlink_to(tmp_path / "secret.glb")
    except OSError:
        pass
    else:
        assert server.model_file("link.glb") is None        # a link out of the folder


def test_models_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            for url in ["/static/look.js", "/static/vendor/jsm/loaders/GLTFLoader.js", "/static/vendor/jsm/utils/BufferGeometryUtils.js"]:
                assert (await c.get(url)).status == 200, url
            r = await c.get("/api/models")
            assert r.status == 200 and (await r.json()) == {"rider": None}
            assert (await c.get("/models/rider.glb")).status == 404
            (tmp_path / "models").mkdir(exist_ok=True)
            (tmp_path / "models" / "rider.glb").write_bytes(b"glTF-binary")
            assert (await (await c.get("/api/models")).json()) == {"rider": "rider.glb"}
            r = await c.get("/models/rider.glb")
            assert r.status == 200 and await r.read() == b"glTF-binary"
            for bad in ["/models/..%2Fsettings.json", "/models/%2e%2e%2fsettings.json", "/models/settings.json",
                        "/models/../settings.json"]:
                assert (await c.get(bad)).status == 404, bad
            # the look round-trips through the settings API, cleaned
            r = await c.put("/api/settings", json={"look": {"jersey": {"pattern": "chevron"}, "glasses": "<x>"}})
            L = (await r.json())["look"]
            assert L["jersey"]["pattern"] == "chevron" and L["glasses"] == "dark"
        finally:
            await c.close()
    asyncio.run(go())


def test_me_shares_the_look(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))

    async def go():      # the app makes asyncio objects: on Python 3.9 they need a running loop
        core = server.App(sim=True)
        core.settings.update({"look": {"skin": "tan"}})
        return group.clean(core.me())
    assert asyncio.run(go())["look"]["skin"] == "tan"


# ------------------------------------------------------------------ the track look --
def test_track_look_defaults_from_the_road_look():
    """An older look (no ``track``) gets a track look from its road colours."""
    old = {"jersey": {"colors": ["#1b4fa0", "#ffffff", "#e63946"]}, "helmet": {"color": "#223344", "shape": "road"}}
    T = clean_look(old)["track"]
    assert T == {"suit": "short", "helmet_color": "#223344", "visor": False, "overshoes": "none",
                 "timed": {"helmet": "aero", "wheels": "disc"}, "bunch": {"helmet": "road", "wheels": "spoked"}}
    assert DEFAULT_LOOK["track"]["helmet_color"] == DEFAULT_LOOK["helmet"]["color"]
    assert clean_look({"track": None})["track"] == DEFAULT_LOOK["track"]


def test_track_look_is_validated():
    good = {"suit": "long", "helmet_color": "#ABCDEF", "visor": True, "overshoes": "matched",
            "timed": {"helmet": "road", "wheels": "disc_deep"}, "bunch": {"helmet": "aero", "wheels": "deep"}}
    L = clean_look({"track": good})
    assert L["track"] == {**good, "helmet_color": "#abcdef"}
    assert clean_look(L) == L                                         # idempotent
    bad = {"suit": "none", "helmet_color": "url(x)", "visor": "yes", "overshoes": "<b>", "evil": 1,
           "timed": {"helmet": "space", "wheels": "ultradeep", "x": 2}, "bunch": ["deep"]}
    T = clean_look({"track": bad})["track"]
    assert T == DEFAULT_LOOK["track"]
    assert set(T) == {"suit", "helmet_color", "visor", "overshoes", "timed", "bunch"}
    assert clean_look({"track": "big string"})["track"] == DEFAULT_LOOK["track"]


def test_track_look_in_settings_and_group_rides(tmp_path, monkeypatch):
    """Saved in settings.json and shared in group rides and races, cleaned like the rest; an
    older openride (its clean_look keeps known keys only) simply drops ``track``."""
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = config.Settings.load()
    s.update({"look": {"skin": "tan", "track": {"suit": "long", "overshoes": "white", "visor": "<x>"}}})
    assert s.look["track"]["suit"] == "long" and s.look["track"]["visor"] is False
    s.save()
    assert config.Settings.load().look["track"]["overshoes"] == "white"
    r = group.clean({"id": "abc", "name": "Ana", "look": {"track": {"timed": {"wheels": "deep"}, "junk": 1}, "skin": "tan"}})
    assert r["look"]["track"]["timed"] == {"helmet": "aero", "wheels": "deep"} and "junk" not in r["look"]["track"]
    assert r["look"]["skin"] == "tan"
    # an older peer: only the keys it knows (its own DEFAULT_LOOK) survive; the road look is intact
    legacy_keys = set(DEFAULT_LOOK) - {"track"}
    legacy = {k: v for k, v in clean_look(r["look"]).items() if k in legacy_keys}
    assert clean_look(legacy)["skin"] == "tan" and clean_look(legacy)["jersey"] == r["look"]["jersey"]


def test_track_look_keeps_unlockables(tmp_path, monkeypatch):
    """The unlockables (ultradeep wheels and the rest) work as before with a track look."""
    from openride import motivation
    L = clean_look({"bike": {"wheels": "ultradeep", "finish": "chrome"}, "badge": "podium", "track": {"suit": "long"}})
    assert L["bike"]["wheels"] == "ultradeep" and L["bike"]["finish"] == "chrome" and L["badge"] == "podium"
    locked = motivation.enforce_look(L, clean_look({}), earned=[])
    assert locked["bike"]["wheels"] == "deep" and locked["track"]["suit"] == "long"
    assert motivation.enforce_look(L, clean_look({}), earned=list(motivation.BY_ID))["bike"]["wheels"] == "ultradeep"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_track_kit_js_under_node_matches_look_py():
    """track-kit.js (per-event equipment, defaults) under node, and look.js's normalizeLook
    giving the same look as clean_look for the same inputs."""
    cases = [{}, {"helmet": {"color": "#123456"}},
             {"track": {"suit": "long", "visor": True, "overshoes": "black", "helmet_color": "#FFAA00",
                        "timed": {"helmet": "road", "wheels": "deep"}, "bunch": {"helmet": "aero", "wheels": "disc_deep"}}},
             {"track": {"suit": 3, "timed": "x", "bunch": {"wheels": "spoked", "helmet": "tt"}, "visor": 1}},
             {"jersey": {"pattern": "sash", "colors": ["#ff0000"]}, "bike": {"wheels": "disc", "finish": "matte"}, "track": []}]
    r = subprocess.run(["node", str(ROOT / "tests/js/track-kit.test.mjs")], input=json.dumps(cases), capture_output=True,
                       text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "track kit: ok" in r.stderr
    js = json.loads(r.stdout)
    for case, got in zip(cases, js):
        assert got == clean_look(case), case
