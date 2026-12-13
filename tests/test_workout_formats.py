""".erg / .mrc import and export, FIT workout import: round trips against the editor model,
malformed files (clear errors, never a crash) and size limits."""
import asyncio
import copy
import json
import random
import struct
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import workout_editor as we
from openride import workout_formats as wf
from openride.workout import WorkoutError, parse_zwo

ROOT = Path(__file__).parent.parent
BUILTIN = sorted((ROOT / "openride" / "workouts").glob("*.zwo"))

MODEL = {
    "name": "Formats test", "description": "Two lines\nof text", "author": "", "tags": [],
    "blocks": [
        {"type": "warmup", "duration": 600, "power_low": 0.45, "power_high": 0.75, "cadence": None},
        {"type": "steady", "duration": 300, "power": 0.9, "cadence": None},
        {"type": "steady", "duration": 37, "power": 0.9, "cadence": None},       # same power, next block
        {"type": "ramp", "duration": 120, "power_low": 0.8, "power_high": 1.0, "cadence": None},
        {"type": "intervals", "repeat": 3, "on_duration": 40, "on_power": 1.2, "off_duration": 20,
         "off_power": 0.5, "cadence": None, "cadence_resting": None},
        {"type": "cooldown", "duration": 300, "power_low": 0.6, "power_high": 0.4, "cadence": None},
    ],
}


def played(model):
    """What a model plays: (seconds, start, end) per segment (labels and block types aside)."""
    segs = parse_zwo(we.to_zwo(model))["segments"]
    return [(s["duration"], s["start"], s["end"]) for s in segs]


def close(a, b, tol=1e-3):
    return len(a) == len(b) and all(abs(x[0] - y[0]) < 0.02 and abs(x[1] - y[1]) < tol and abs(x[2] - y[2]) < tol
                                    for x, y in zip(a, b))


# ------------------------------------------------------------ .erg / .mrc --

def test_mrc_round_trip_plays_the_same():
    text = wf.to_mrc(MODEL)
    assert "MINUTES PERCENT" in text and "FILE NAME = Formats test" in text and "DESCRIPTION = Two lines of text" in text
    back = wf.parse_course(text, ftp=0, filename="x.mrc")
    assert back["name"] == "Formats test" and back["description"] == "Two lines of text"
    assert played(back) == played(MODEL)
    assert back["blocks"][0]["type"] == "warmup" and back["blocks"][-1]["type"] == "cooldown"


@pytest.mark.parametrize("ftp", [250, 213, 387])
def test_erg_round_trip_plays_the_same_at_any_ftp(ftp):
    text = wf.to_erg(MODEL, ftp)
    assert f"FTP = {ftp}" in text and "MINUTES WATTS" in text
    back = wf.parse_course(text, ftp=999, filename="x.erg")     # the file's FTP wins
    assert close(played(back), played(MODEL))


@pytest.mark.parametrize("zwo", BUILTIN, ids=[p.name for p in BUILTIN])
def test_every_builtin_without_free_rides_round_trips(zwo):
    model = we.from_zwo(zwo.read_bytes())
    if any(b["type"] in ("free", "max") for b in model["blocks"]):
        with pytest.raises(WorkoutError, match="free-ride"):
            wf.to_mrc(model)
        return
    assert close(played(wf.parse_course(wf.to_mrc(model), 0, "a.mrc")), played(model))
    assert close(played(wf.parse_course(wf.to_erg(model, 240), 0, "a.erg")), played(model))


def test_random_models_round_trip():
    rnd = random.Random(7)
    for _ in range(30):
        blocks = []
        for _ in range(rnd.randint(1, 12)):
            t = rnd.choice(["steady", "ramp", "intervals"])
            if t == "steady":
                blocks.append({"type": t, "duration": rnd.randint(1, 900), "power": round(rnd.uniform(0.3, 2), 2), "cadence": None})
            elif t == "ramp":
                blocks.append({"type": t, "duration": rnd.randint(1, 900), "power_low": round(rnd.uniform(0.3, 2), 2),
                               "power_high": round(rnd.uniform(0.3, 2), 2), "cadence": None})
            else:
                blocks.append({"type": t, "repeat": rnd.randint(1, 6), "on_duration": rnd.randint(1, 300),
                               "on_power": round(rnd.uniform(0.3, 2), 2), "off_duration": rnd.randint(0, 300),
                               "off_power": round(rnd.uniform(0.3, 2), 2), "cadence": None, "cadence_resting": None})
        model = we.check({"name": "R", "blocks": blocks})
        assert close(played(wf.parse_course(wf.to_mrc(model), 0, "r.mrc")), played(model))


def test_erg_as_other_programs_write_it():
    erg = """[COURSE HEADER]
VERSION = 2
UNITS = ENGLISH
DESCRIPTION = Over-unders
FILE NAME = overunders.erg
MINUTES WATTS
[END COURSE HEADER]
[COURSE DATA]
0.00\t100
10.00\t200
10.00\t250
15.50\t250
15.50\t150
20.00\t150
20\t100
25\t100
[END COURSE DATA]
[COURSE TEXT]
600\tGo hard now\t10
[END COURSE TEXT]
"""
    m = wf.parse_course(erg, ftp=250, filename="whatever.erg")        # no FTP line: the rider's
    assert m["name"] == "overunders" and m["description"] == "Over-unders"
    assert [b["type"] for b in m["blocks"]] == ["warmup", "steady", "steady", "steady"]
    assert m["blocks"][0] == {"type": "warmup", "duration": 600.0, "power_low": 0.4, "power_high": 0.8, "cadence": None}
    assert m["blocks"][1]["duration"] == 330 and m["blocks"][1]["power"] == 1.0
    # an .mrc file with the extension wrong: the MINUTES line decides
    mrc = erg.replace("MINUTES WATTS", "MINUTES PERCENT").replace("\t250", "\t105").replace("\t200", "\t90")
    assert wf.parse_course(mrc, 0, "x.erg")["blocks"][1]["power"] == 1.05


@pytest.mark.parametrize("text, msg", [
    ("", "no \\[COURSE DATA\\]"),
    ("hello world", "no \\[COURSE DATA\\]"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n[END COURSE DATA]", "no segments"),
    ("[COURSE DATA]\n0 100\n10 100\n[END COURSE DATA]", "watts or % FTP"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 abc\n[END COURSE DATA]", "Line 5"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 50\n5 50\n2 50\n", "backwards"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 50\n-5 50\n", "out of range"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 500\n5 500\n", "300% FTP"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 50\n300 50\n600 60\n780 50\n", "too long"),
    ("[COURSE HEADER]\nMINUTES PERCENT\n[END COURSE HEADER]\n[COURSE DATA]\n0 50\n400 50\n", "between 1 s and 6 h"),
    ("[COURSE HEADER]\nMINUTES WATTS\n[END COURSE HEADER]\n[COURSE DATA]\n0 100\n5 100\n", "no FTP"),
])
def test_bad_course_files_say_why(text, msg):
    with pytest.raises(WorkoutError, match=msg):
        wf.parse_course(text, ftp=0, filename="bad.mrc" if "PERCENT" in text else "bad")


def test_course_garbage_never_crashes():
    rnd = random.Random(1)
    good = wf.to_erg(MODEL, 250).encode()
    for _ in range(300):
        b = bytearray(good)
        for _ in range(rnd.randint(1, 20)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        try:
            wf.parse_course(bytes(b), 250, "fuzz.erg")
        except WorkoutError:
            pass


def test_export_refuses_free_rides():
    m = copy.deepcopy(MODEL)
    m["blocks"].append({"type": "free", "duration": 60, "cadence": None})
    with pytest.raises(WorkoutError, match="export as .zwo"):
        wf.to_erg(we.check(m), 250)


# ------------------------------------------------------------------ FIT --

class Fit:
    """A minimal FIT encoder for the tests (little-endian, one local type per message kind)."""
    STR = 0x07

    def __init__(self):
        self.body = bytearray()
        self.local = {}

    def define(self, gnum, fields, big=False):
        lt = len(self.local)
        self.local[gnum] = (lt, fields, big)
        self.body += bytes([0x40 | lt, 0, 1 if big else 0]) + struct.pack(">H" if big else "<H", gnum) + bytes([len(fields)])
        for num, size, base in fields:
            self.body += bytes([num, size, base])

    def msg(self, gnum, values):
        lt, fields, big = self.local[gnum]
        self.body.append(lt)
        for num, size, base in fields:
            v = values.get(num)
            if base == self.STR:
                self.body += (v or "").encode()[:size - 1].ljust(size, b"\0")
            else:
                inv = {1: 0xFF, 2: 0xFFFF, 4: 0xFFFFFFFF}[size]
                self.body += (inv if v is None else v).to_bytes(size, "big" if big else "little")

    def bytes(self, crc_ok=True):
        head = bytes([14, 0x20]) + struct.pack("<H", 2132) + struct.pack("<I", len(self.body)) + b".FIT"
        head += struct.pack("<H", wf.fit_crc(head))
        data = head + bytes(self.body)
        crc = wf.fit_crc(data) ^ (0 if crc_ok else 1)
        return data + struct.pack("<H", crc)


STEP_FIELDS = [(254, 2, 0x84), (0, 16, 0x07), (1, 1, 0x00), (2, 4, 0x86), (3, 1, 0x00), (4, 4, 0x86),
               (5, 4, 0x86), (6, 4, 0x86), (7, 1, 0x00)]


def fit_workout(steps, name="FIT test", file_type=5, sport=2, big=False):
    f = Fit()
    f.define(0, [(0, 1, 0x00), (1, 2, 0x84)])
    f.msg(0, {0: file_type, 1: 255})
    f.define(26, [(4, 1, 0x00), (8, 20, 0x07), (6, 2, 0x84)], big=big)
    f.msg(26, {4: sport, 8: name, 6: len(steps)})
    f.define(27, STEP_FIELDS, big=big)
    for i, s in enumerate(steps):
        f.msg(27, {254: i, **s})
    return f


def step(secs, low=None, high=None, zone=None, intensity=None, ttype=4):
    return {1: 0, 2: int(secs * 1000), 3: ttype, 4: zone if zone else 0, 5: low, 6: high, 7: intensity}


def test_fit_workout_with_percent_watts_zones_and_repeats():
    steps = [
        step(600, 50, 60, intensity=2),            # warm-up at 55 % FTP (range ridden at its middle)
        step(300, 1000 + 225, 1000 + 225),          # 225 W at FTP 250
        step(240, 105, 105),                        # on
        step(120, 50, 50),                          # off
        {1: 6, 2: 2, 4: 4},                         # repeat from step 2, 4 times in all
        step(60, zone=4),                           # power zone 4
        {1: 5, 3: 2},                               # open step (lap button): left out
        step(90, ttype=2),                          # no target: free ride
        step(300, 40, 40, intensity=3),             # cool-down
    ]
    m = wf.parse_fit(fit_workout(steps).bytes(), ftp=250)
    assert m["name"] == "FIT test"
    assert m["blocks"] == [
        {"type": "warmup", "duration": 600, "power_low": 0.55, "power_high": 0.55, "cadence": None},
        {"type": "steady", "duration": 300, "power": 0.9, "cadence": None},
        {"type": "intervals", "repeat": 4, "on_duration": 240, "on_power": 1.05, "off_duration": 120, "off_power": 0.5,
         "cadence": None, "cadence_resting": None},
        {"type": "steady", "duration": 60, "power": 0.98, "cadence": None},
        {"type": "free", "duration": 90, "cadence": None},
        {"type": "cooldown", "duration": 300, "power_low": 0.4, "power_high": 0.4, "cadence": None},
    ]


def test_fit_repeats_of_other_shapes_are_written_out_and_big_endian_reads():
    steps = [step(60, 60, 60), step(30, 100, 100), step(30, 120, 120), step(30, 50, 50), {1: 6, 2: 1, 4: 3}]
    m = wf.parse_fit(fit_workout(steps, big=True).bytes(), ftp=200)
    assert [b.get("power") for b in m["blocks"]] == [0.6] + [1.0, 1.2, 0.5] * 3


def test_fit_editor_round_trip():
    """A workout the editor can express, written as FIT, reads back as the same model."""
    model = we.check({"name": "Round trip", "blocks": [
        {"type": "steady", "duration": 300, "power": 0.6},
        {"type": "intervals", "repeat": 5, "on_duration": 30, "on_power": 1.5, "off_duration": 30, "off_power": 0.4},
        {"type": "steady", "duration": 1200, "power": 0.88},
    ]})
    steps = [step(300, 60, 60), step(30, 150, 150), step(30, 40, 40), {1: 6, 2: 1, 4: 5}, step(1200, 88, 88)]
    back = wf.parse_fit(fit_workout(steps, name="Round trip").bytes(), ftp=250)
    assert back == model


@pytest.mark.parametrize("mutate, msg", [
    (lambda b: b[:10], "Not a FIT file"),
    (lambda b: b"<workout_file/>" + b, "Not a FIT file"),
    (lambda b: b[:-30], "cut short"),
    (lambda b: b[:20] + bytes([b[20] ^ 0xFF]) + b[21:], "checksum"),
])
def test_bad_fit_files_say_why(mutate, msg):
    raw = fit_workout([step(60, 50, 50)]).bytes()
    with pytest.raises(WorkoutError, match=msg):
        wf.parse_fit(mutate(raw), 250)


@pytest.mark.parametrize("kwargs, steps, msg", [
    ({"file_type": 4}, [step(60, 50, 50)], "not a workout"),
    ({"sport": 1}, [step(60, 50, 50)], "Only bike"),
    ({}, [], "no workout steps"),
    ({}, [{1: 5, 3: 2}], "no timed steps"),
    ({}, [step(60, 1300, 1300)], "no FTP"),
    ({}, [step(60, 50, 50), {1: 6, 2: 0, 4: 500}], "at most 100 repeats"),
    ({}, [step(60, 400, 400)], "300% FTP"),
])
def test_fit_workouts_we_cant_ride_say_why(kwargs, steps, msg):
    with pytest.raises(WorkoutError, match=msg):
        wf.parse_fit(fit_workout(steps, **kwargs).bytes(), 0)


def test_fit_data_before_definition_and_overruns_are_errors():
    f = Fit()
    f.body += bytes([0x03, 1, 2, 3])
    with pytest.raises(WorkoutError, match="before its definition"):
        wf.parse_fit(f.bytes(), 250)
    f = Fit()
    f.body += bytes([0x40, 0, 0, 27, 0, 50])                   # 50 fields promised, none there
    with pytest.raises(WorkoutError, match="past the end"):
        wf.parse_fit(f.bytes(), 250)


def test_fit_garbage_never_crashes():
    rnd = random.Random(3)
    good = fit_workout([step(600, 50, 60, intensity=2), step(30, 120, 120), step(30, 50, 50), {1: 6, 2: 1, 4: 8}]).body
    for _ in range(400):
        f = Fit()
        f.body = bytearray(good)
        for _ in range(rnd.randint(1, 8)):
            f.body[rnd.randrange(len(f.body))] = rnd.randrange(256)
        try:
            wf.parse_fit(f.bytes(), 250)          # a valid checksum over garbage
        except WorkoutError:
            pass


# ------------------------------------------------------------------ HTTP --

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


async def upload(c, name, data):
    form = aiohttp.FormData()
    form.add_field("file", data, filename=name, content_type="application/octet-stream")
    return await c.post("/api/workouts", data=form)


def test_api_imports_every_format_and_exports_erg_and_mrc(env):
    async def t(c):
        await c.put("/api/settings", json={"ftp_w": 250})
        fit = fit_workout([step(300, 60, 60), step(30, 150, 150), step(30, 40, 40), {1: 6, 2: 1, 4: 5}]).bytes()
        for name, data in (("a.mrc", wf.to_mrc(MODEL).encode()), ("b.erg", wf.to_erg(MODEL, 250).encode()),
                           ("c.fit", fit), ("noext", fit)):
            r = await upload(c, name, data)
            j = await r.json()
            assert r.status == 200, j
            wid = j["added"][0]["id"]
            ed = await (await c.get(f"/api/workouts/{wid}/edit")).json()     # editable like any other
            assert ed["blocks"]
            zwo = await (await c.get(f"/api/workouts/{wid}.zwo")).text()
            assert "<workout_file>" in zwo
        r = await c.post("/api/workouts/mrc", json=MODEL)
        assert r.status == 200 and 'filename="Formats-test.mrc"' in r.headers["Content-Disposition"]
        assert "MINUTES PERCENT" in await r.text()
        r = await c.post("/api/workouts/erg", json=MODEL)
        assert r.status == 200 and "FTP = 250" in await r.text()
        bad = copy.deepcopy(MODEL)
        bad["blocks"].append({"type": "max", "duration": 10})
        r = await c.post("/api/workouts/erg", json=bad)
        assert r.status == 400 and ".zwo" in (await r.json())["error"]
        r = await c.post("/api/workouts/txt", json=MODEL)
        assert r.status in (404, 405)
    api(t)


def test_api_rejects_bad_and_oversized_workout_files(env):
    async def t(c):
        r = await upload(c, "x.erg", b"[COURSE DATA]\n0 x\n")
        j = await r.json()
        assert r.status == 400 and "x.erg" in j["error"] and "Line 2" in j["error"]
        r = await upload(c, "x.fit", b"\x0e" + b"\0" * 40)
        assert r.status == 400 and "FIT" in (await r.json())["error"]
        r = await upload(c, "big.zwo", b"<workout_file>" + b" " * (wf.FILE_MAX + 10) + b"</workout_file>")
        assert r.status == 400 and "too large" in (await r.json())["error"]
        assert await (await c.get("/api/workouts")).json() == [w for w in await (await c.get("/api/workouts")).json() if w.get("builtin")]
    api(t)
