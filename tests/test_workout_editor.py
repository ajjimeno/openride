"""Workout editor: the block model, .zwo round trips, validation and the HTTP API."""
import asyncio
import copy
import shutil
import subprocess
import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import workout_editor as we
from openride.workout import Workout, WorkoutError, WorkoutStore, parse_zwo

ROOT = Path(__file__).parent.parent
BUILTIN = sorted((ROOT / "openride" / "workouts").glob("*.zwo"))

MODEL = {
    "name": "Editor test", "description": "Made in a test\nsecond line", "author": "me", "tags": ["Threshold"],
    "blocks": [
        {"type": "warmup", "duration": 600, "power_low": 0.45, "power_high": 0.75, "cadence": None},
        {"type": "steady", "duration": 300, "power": 0.9, "cadence": 95},
        {"type": "ramp", "duration": 120, "power_low": 0.8, "power_high": 1.0, "cadence": None},
        {"type": "intervals", "repeat": 4, "on_duration": 240, "on_power": 1.05, "off_duration": 120,
         "off_power": 0.5, "cadence": 100, "cadence_resting": 85},
        {"type": "free", "duration": 300, "cadence": None},
        {"type": "max", "duration": 15, "cadence": 110},
        {"type": "cooldown", "duration": 300, "power_low": 0.6, "power_high": 0.4, "cadence": None},
    ],
}


# ------------------------------------------------------------- round trips --

@pytest.mark.parametrize("zwo", BUILTIN, ids=[p.name for p in BUILTIN])
def test_every_builtin_round_trips_through_the_editor(zwo):
    raw = zwo.read_bytes()
    model = we.from_zwo(raw)
    clean, errs = we.validate(json.loads(json.dumps(model)))   # as the browser would send it back
    assert errs == [] and clean == model
    out = we.to_zwo(clean)
    assert parse_zwo(out) == parse_zwo(raw)
    assert we.from_zwo(out) == model


def test_model_round_trip_keeps_every_block_field():
    model, errs = we.validate(MODEL)
    assert not errs
    back = we.from_zwo(we.to_zwo(model))
    assert back == model
    w = parse_zwo(we.to_zwo(model))
    assert w["name"] == "Editor test" and w["author"] == "me" and w["category"] == "Threshold"
    assert w["description"] == "Made in a test\nsecond line"
    kinds = [s["kind"] for s in w["segments"]]
    assert kinds == ["ramp", "steady", "ramp"] + ["steady"] * 8 + ["free", "free", "ramp"]
    assert w["segments"][3]["cadence"] == 100 and w["segments"][4]["cadence"] == 85
    assert w["segments"][-2]["label"] == "Max effort"
    assert w["duration_s"] == 600 + 300 + 120 + 4 * 360 + 300 + 15 + 300


def test_parser_synonyms_and_defaults_survive():
    src = """<workout_file><name>Syn</name><sportType>bike</sportType><tags><tag name="A"/><tag name="B"/></tags><workout>
      <SolidState Duration="60" PowerLow="0.7"/>
      <Ramp Duration="90" Power="0.8"/>
      <Warmup Duration="30.5" PowerLow="0.4" CadenceLow="88"/>
      <IntervalsT Repeat="0" OnDuration="20" OffDuration="10" PowerHigh="1.2" PowerLow="0.4"/>
      <SteadyState Duration="0" Power="1"/>
      <textevent timeoffset="10" message="hi"/>
      <FreeRide Duration="45" Cadence="90"/>
    </workout></workout_file>"""
    model = we.from_zwo(src)
    assert model["tags"] == ["A", "B"] and len(model["blocks"]) == 5   # zero-length steady dropped, like the parser
    assert parse_zwo(we.to_zwo(model)) == parse_zwo(src)


def test_imports_from_older_versions_edit_as_plain_segments(tmp_path):
    store = WorkoutStore(tmp_path)
    w = store.add((ROOT / "openride/workouts/vo2max-5x3.zwo").read_bytes())
    (tmp_path / f"{w['id']}.zwo").unlink()          # saved before the editor existed
    model = we.model_of(store, w["id"])
    assert parse_zwo(we.to_zwo(model))["segments"] == w["segments"]
    assert [b["type"] for b in model["blocks"]] == [b["type"] for b in we.from_zwo((ROOT / "openride/workouts/vo2max-5x3.zwo").read_bytes())["blocks"]]


# --------------------------------------------------------------- validation --

def bad(**changes):
    m = copy.deepcopy(MODEL)
    for k, v in changes.items():
        if k[0] == "b" and k[1].isdigit():   # b1_power=... edits block 1
            i, f = k[1:].split("_", 1)
            m["blocks"][int(i)][f] = v
        else:
            m[k] = v
    model, errs = we.validate(m)
    assert model is None and errs
    return errs


@pytest.mark.parametrize("changes,field", [
    ({"name": ""}, "name"), ({"name": "   "}, "name"), ({"name": "x" * 81}, "name"), ({"name": "a\x00b"}, "name"),
    ({"name": 5}, "name"), ({"author": "x" * 81}, "author"), ({"description": "x" * 4001}, "description"),
    ({"description": "bell\x07"}, "description"), ({"tags": "Sweet spot"}, "tags"), ({"tags": ["x" * 41]}, "tags"),
    ({"blocks": []}, "blocks"), ({"blocks": "nope"}, "blocks"), ({"b1_type": "sprint"}, "blocks.1"),
    ({"b1_duration": 0}, "blocks.1.duration"), ({"b1_duration": -5}, "blocks.1.duration"),
    ({"b1_duration": 6 * 3600 + 1}, "blocks.1.duration"), ({"b1_duration": "300"}, "blocks.1.duration"),
    ({"b1_duration": float("nan")}, "blocks.1.duration"), ({"b1_duration": True}, "blocks.1.duration"),
    ({"b1_power": 3.01}, "blocks.1.power"), ({"b1_power": -0.1}, "blocks.1.power"), ({"b1_power": None}, "blocks.1.power"),
    ({"b0_power_high": 5}, "blocks.0.power_high"), ({"b1_cadence": 20}, "blocks.1.cadence"),
    ({"b1_cadence": 250}, "blocks.1.cadence"), ({"b3_repeat": 0}, "blocks.3.repeat"), ({"b3_repeat": 1.5}, "blocks.3.repeat"),
    ({"b3_repeat": 101}, "blocks.3.repeat"), ({"b3_on_duration": 0}, "blocks.3.on_duration"),
    ({"b3_off_duration": -1}, "blocks.3.off_duration"), ({"b3_off_power": 4}, "blocks.3.off_power"),
    ({"b3_cadence_resting": 10}, "blocks.3.cadence_resting"),
])
def test_validation_rejects_with_a_clear_message(changes, field):
    errs = bad(**changes)
    assert any(e["field"] == field for e in errs), errs
    assert all(e["message"] and len(e["message"]) < 200 for e in errs)


def test_validation_limits_and_cleanup():
    assert we.validate([])[1][0]["message"] == "Expected a workout object"
    m = copy.deepcopy(MODEL)
    m["blocks"] = [{"type": "steady", "duration": 21600, "power": 0.5}] * 3
    assert "too long" in we.validate(m)[1][0]["message"]
    m["blocks"] = [{"type": "steady", "duration": 1, "power": 0.5}] * 501
    assert "Too many blocks" in we.validate(m)[1][0]["message"]
    m["blocks"] = [{"type": "intervals", "repeat": 100, "on_duration": 1, "off_duration": 1, "on_power": 1, "off_power": 0.5}] * 11
    assert "Too many intervals" in we.validate(m)[1][0]["message"]
    m = copy.deepcopy(MODEL)
    m["name"], m["blocks"][0]["junk"], m["evil"] = "  Padded  ", "<x>", 1
    model, errs = we.validate(m)
    assert not errs and model["name"] == "Padded" and "junk" not in model["blocks"][0] and "evil" not in model
    m["blocks"][1]["cadence"] = 0                       # 0 = no cadence target, like the parser
    assert we.validate(m)[0]["blocks"][1]["cadence"] is None


def test_xml_special_characters_are_escaped():
    m = copy.deepcopy(MODEL)
    m["name"], m["description"], m["author"] = 'A <b>&"x"</b>', "</description><workout>", "O'Neil & co"
    w = parse_zwo(we.to_zwo(we.validate(m)[0]))
    assert (w["name"], w["description"], w["author"]) == (m["name"], m["description"], m["author"])


def test_check_raises_with_every_error():
    with pytest.raises(WorkoutError) as e:
        we.check({"name": "", "blocks": []})
    assert len(e.value.errors) == 2


# -------------------------------------------------------------------- store --

def test_store_saves_zwo_next_to_the_workout(tmp_path):
    store = WorkoutStore(tmp_path)
    w = store.save(we.to_zwo(we.check(MODEL)), source="editor")
    assert (tmp_path / f"{w['id']}.zwo").exists() and (tmp_path / f"{w['id']}.json").exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert store.get(w["id"])["source"] == "editor"
    assert Workout(store.get(w["id"])).duration == w["duration_s"]
    m = we.check(MODEL)
    m["name"] = "Renamed"
    w2 = store.save(we.to_zwo(m), w["id"], "editor")
    assert w2["id"] == w["id"] and store.get(w["id"])["name"] == "Renamed"
    assert len([x for x in store.list() if not x.get("builtin")]) == 1
    with pytest.raises(KeyError):
        store.save(we.to_zwo(m), "builtin-pyramid")
    with pytest.raises(KeyError):
        store.save(we.to_zwo(m), "nothere123")
    with pytest.raises(KeyError):
        store.save(we.to_zwo(m), "../../etc")
    store.delete(w["id"])
    assert not list(tmp_path.iterdir())


def test_store_zwo_lookup_rejects_traversal(tmp_path):
    store = WorkoutStore(tmp_path)
    assert b"<workout_file>" in store.zwo("builtin-pyramid")
    for wid in ("builtin-../../setup", "builtin-..%2f", "../settings", "builtin-nothere", "a/b"):
        with pytest.raises(KeyError):
            store.zwo(wid)


# ---------------------------------------------------------------------- API --

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    return tmp_path


def api(test):
    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            await test(c)
        finally:
            await c.close()
    asyncio.run(go())


def test_api_create_edit_update_export_delete(env):
    async def test(c):
        r = await c.post("/api/workouts", json=MODEL)
        w = await r.json()
        assert r.status == 201, w
        wid = w["id"]
        assert w["name"] == "Editor test" and w["source"] == "editor" and w["tss"] > 0
        assert (env / "workouts" / f"{wid}.zwo").exists()
        listed = await (await c.get("/api/workouts")).json()
        assert listed[0]["id"] == wid
        m = await (await c.get(f"/api/workouts/{wid}/edit")).json()
        assert m["builtin"] is False and m["blocks"] == we.check(MODEL)["blocks"] and m["tags"] == ["Threshold"]
        m["blocks"].append({"type": "steady", "duration": 60, "power": 0.5})
        m["name"] = "Editor test v2"
        r = await c.put(f"/api/workouts/{wid}", json=m)
        assert r.status == 200, await r.json()
        assert (await r.json())["duration_s"] == w["duration_s"] + 60
        r = await c.get(f"/api/workouts/{wid}.zwo")
        assert r.status == 200 and "Editor-test-v2.zwo" in r.headers["Content-Disposition"]
        assert parse_zwo(await r.read())["name"] == "Editor test v2"
        r = await c.post("/api/workouts/zwo", json=MODEL)
        assert r.status == 200 and parse_zwo(await r.text()) == parse_zwo(we.to_zwo(we.check(MODEL)))
        assert (await c.delete(f"/api/workouts/{wid}")).status == 200
        assert not list((env / "workouts").iterdir())
        assert (await c.get(f"/api/workouts/{wid}/edit")).status == 404
        assert (await c.put(f"/api/workouts/{wid}", json=MODEL)).status == 404
    api(test)


def test_api_builtins_are_read_only_but_can_be_duplicated(env):
    async def test(c):
        m = await (await c.get("/api/workouts/builtin-vo2max-5x3/edit")).json()
        assert m["builtin"] is True and m["name"] == "VO2 Max 5x3"
        assert any(b["type"] == "intervals" for b in m["blocks"])
        r = await c.put("/api/workouts/builtin-vo2max-5x3", json=m)
        assert r.status == 403 and "read-only" in (await r.json())["error"]
        assert (await c.delete("/api/workouts/builtin-vo2max-5x3")).status == 404
        r = await c.get("/api/workouts/builtin-vo2max-5x3.zwo")
        assert r.status == 200 and await r.read() == (ROOT / "openride/workouts/vo2max-5x3.zwo").read_bytes()
        m["name"] = "VO2 Max 5x3 (copy)"
        r = await c.post("/api/workouts", json=m)
        copy_ = await r.json()
        assert r.status == 201
        builtin = next(w for w in await (await c.get("/api/workouts")).json() if w["id"] == "builtin-vo2max-5x3")
        assert copy_["segments"] == builtin["segments"] and copy_["tss"] == builtin["tss"]
    api(test)


def test_api_rejects_invalid_and_oversized_input(env):
    async def test(c):
        r = await c.post("/api/workouts", json={**MODEL, "name": ""})
        j = await r.json()
        assert r.status == 400 and j["error"] == "Give the workout a name" and j["errors"][0]["field"] == "name"
        r = await c.post("/api/workouts", json={**MODEL, "blocks": [{"type": "steady", "duration": 60, "power": 9}]})
        assert r.status == 400 and "300% FTP" in (await r.json())["error"]
        r = await c.post("/api/workouts", data=b"{not json", headers={"Content-Type": "application/json"})
        assert r.status == 400
        r = await c.post("/api/workouts", data=b"\xff\xfe", headers={"Content-Type": "application/json"})
        assert r.status == 400
        r = await c.post("/api/workouts", json=[1, 2])
        assert r.status == 400
        huge = {**MODEL, "description": "x" * (we.MAX_BODY + 10)}
        r = await c.post("/api/workouts", json=huge)
        assert r.status == 413
        r = await c.put("/api/workouts/whatever1", json=huge)
        assert r.status in (404, 413)

        async def chunks():   # no Content-Length: the read itself must stop
            for _ in range(we.MAX_BODY // 65536 + 2):
                yield b" " * 65536
        r = await c.post("/api/workouts/zwo", data=chunks(), headers={"Content-Type": "application/json"})
        assert r.status == 413
        assert not (env / "workouts").exists() or not list((env / "workouts").iterdir())
        # names must be unique among your workouts
        assert (await c.post("/api/workouts", json=MODEL)).status == 201
        r = await c.post("/api/workouts", json={**MODEL, "name": "EDITOR TEST"})
        assert r.status == 400 and "already have" in (await r.json())["error"]
    api(test)


@pytest.mark.parametrize("wid", ["..", "..%2F..%2Fsettings", "%2e%2e", "builtin-..%2F..%2Fsetup", "UPPER-case", "a" * 65, "x"])
def test_api_path_traversal_is_not_found(env, wid):
    async def test(c):
        (env / "settings.json").write_text("{}", encoding="utf-8")
        for method, url in (("GET", f"/api/workouts/{wid}/edit"), ("PUT", f"/api/workouts/{wid}"),
                            ("GET", f"/api/workouts/{wid}.zwo"), ("DELETE", f"/api/workouts/{wid}")):
            r = await c.request(method, url, json=MODEL)
            assert r.status == 404, (method, url, r.status)
        assert (env / "settings.json").read_text(encoding="utf-8") == "{}"
    api(test)


def test_api_multipart_upload_still_works_and_is_editable(env):
    async def test(c):
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("file", (ROOT / "openride/workouts/over-unders.zwo").read_bytes(), filename="ou.zwo")
        r = await c.post("/api/workouts", data=form)
        wid = (await r.json())["added"][0]["id"]
        m = await (await c.get(f"/api/workouts/{wid}/edit")).json()
        assert m["builtin"] is False and m["source"] == "upload:ou.zwo"
        assert m["blocks"] == we.from_zwo((ROOT / "openride/workouts/over-unders.zwo").read_bytes())["blocks"]
        r = await c.put(f"/api/workouts/{wid}", json=m)
        assert r.status == 200 and (await r.json())["source"] == "editor"
    api(test)


def test_editor_assets_are_served(env):
    async def test(c):
        for url in ("/static/workout-editor.js", "/static/workout-editor.css"):
            assert (await c.get(url)).status == 200, url
        page = await (await c.get("/")).text()
        assert "workout-editor.css" in page and 'id="btn-new-workout"' in page
    api(test)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_browser_preview_matches_the_server(tmp_path):
    """The editor's chart segments, TSS and validation agree with the server for every built-in."""
    models = {p.stem: we.from_zwo(p.read_bytes()) for p in BUILTIN}
    script = tmp_path / "check.mjs"
    script.write_text(f"""
      import {{ segmentsOf, stress, validate, parseDur, fmtDur }} from {json.dumps((ROOT / 'openride/web/workout-editor.js').as_uri())};
      const models = {json.dumps(models)};
      const out = {{}};
      for (const [k, m] of Object.entries(models)) {{
        const segs = segmentsOf(m.blocks);
        out[k] = {{ segs: segs.map(s => [s.kind, s.duration, s.start, s.end, s.label]), tss: stress(segs).tss, errs: validate(m) }};
      }}
      out.dur = ['5', '1:30', '1:02:03', '90s', '1h30m', '2m30s', '1:75', '', 'abc'].map(parseDur);
      out.fmt = [0, 59, 90, 3600, 3723.4].map(fmtDur);
      console.log(JSON.stringify(out));""", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    for p in BUILTIN:
        w = parse_zwo(p.read_bytes())
        assert got[p.stem]["errs"] == [], p.name
        assert got[p.stem]["tss"] == w["tss"], p.name
        assert got[p.stem]["segs"] == [[s["kind"], s["duration"], s["start"], s["end"], s["label"].replace("Warm up", "Warm-up").replace("Cool down", "Cool-down")]
                                       for s in w["segments"]], p.name
    assert got["dur"] == [300, 90, 3723, 90, 5400, 150, None, None, None]
    assert got["fmt"] == ["0:00", "0:59", "1:30", "1:00:00", "1:02:03"]
