"""Backup and restore (openride/backup.py, backup_api.py, `openride backup|restore`): round trip,
merge and replace, API keys left out unless asked, hostile .zip files, no restore during a ride."""
import asyncio
import hashlib
import io
import json
import os
import stat
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from openride import backup, cli, config
from openride.look import clean_look
import openride.server as server

ROOT = Path(__file__).parent.parent


def write(p: Path, data, mtime=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    if mtime:
        os.utime(p, (mtime, mtime))


def populate(h: Path):
    write(h / "settings.json", {"rider_weight_kg": 68.0, "ftp_w": 255, "rider_name": "Ana",
                                "trainer_address": "AA:BB", "look": clean_look({"glasses": "clear"}),
                                "strava_client_id": "123", "strava_client_secret": "s3cret",
                                "intervals_api_key": "ik", "mapillary_token": "MLY|x", "cesium_ion_token": "ion",
                                "network_pin": "1234"})
    write(h / "routes" / "abc123def0.json", {"id": "abc123def0", "name": "Hill", "points": []}, 1_700_000_000)
    write(h / "activities" / "20250101-080000.json", {"summary": {"id": "20250101-080000"}}, 1_700_000_100)
    write(h / "activities" / "20250101-080000.tcx", "<tcx/>", 1_700_000_100)
    write(h / "workouts" / "0123456789.json", {"id": "0123456789", "name": "SST"})
    write(h / "workouts" / "0123456789.zwo", "<workout_file/>")
    write(h / "plan.json", {"status": "active"})
    write(h / "motivation.json", {"version": 1, "goals": {"week": 100}, "earned": {"first": {"date": "2025-01-01"}}})
    write(h / "training" / "ftp.json", {"changes": [{"at": 1, "from": 200, "to": 255}], "dismissed": None})
    write(h / "training" / "index.json", {"cache": True})
    write(h / "profiles.json", {"riders": []})
    write(h / "models" / "rider.glb", "glb")
    write(h / "cache" / "tiles" / "elevation" / "1" / "1" / "1.png", "tile")
    write(h / "cache" / "osm" / "x.json", "{}")
    write(h / "strava_token.json", {"access_token": "tok"})
    write(h / "account.json", {"token": "t"})
    write(h / "race_tokens.json", {"x": "y"})
    write(h / "companion.json", {"enabled": False, "devices": [{"id": "p", "hash": "h"}]})


def snapshot(h: Path, skip=("cache", "training/index.json", "before-restore")) -> dict:
    out = {}
    for p in h.rglob("*"):
        rel = p.relative_to(h).as_posix()
        if p.is_file() and not any(rel.startswith(s) for s in skip):
            out[rel] = p.read_bytes()
    return out


@pytest.fixture
def homes(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    monkeypatch.setenv("OPENRIDE_HOME", str(a))
    return a, b


# ------------------------------------------------------------ round trip --

def test_round_trip_with_secrets(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    man = backup.create(z, include_secrets=True, home=a)
    assert man["format_version"] == backup.FORMAT_VERSION and man["counts"]["activities"] == 1
    assert all(len(f["sha256"]) == 64 for f in man["files"])
    with zipfile.ZipFile(z) as zf:
        names = set(zf.namelist())
    assert "data/cache/osm/x.json" not in names and "data/training/index.json" not in names
    assert "data/training/ftp.json" in names
    rep = backup.restore(z, home=b)
    assert rep["added"] > 5
    want = snapshot(a)
    got = snapshot(b)
    assert set(got) == set(want)
    for k in want:
        if k == "settings.json":
            sa, sb = json.loads(want[k]), json.loads(got[k])
            assert all(sb[f] == v for f, v in sa.items())
        else:
            assert got[k] == want[k], k
    assert int((b / "routes" / "abc123def0.json").stat().st_mtime) == 1_700_000_000


def test_round_trip_wipe_and_restore_same_home(homes, tmp_path):
    a, _ = homes
    populate(a)
    before = snapshot(a)
    z = tmp_path / "x.zip"
    backup.create(z, include_secrets=True, home=a)
    import shutil
    shutil.rmtree(a)
    a.mkdir()
    backup.restore(z, home=a)
    after = snapshot(a)
    assert set(after) == set(before)
    assert {k: v for k, v in after.items() if k != "settings.json"} == {k: v for k, v in before.items() if k != "settings.json"}


def test_tokens_left_out_by_default(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    man = backup.create(z, home=a)
    paths = {f["path"] for f in man["files"]}
    assert not paths & set(backup.SECRET_FILES)
    with zipfile.ZipFile(z) as zf:
        s = json.loads(zf.read("data/settings.json"))
        blob = b"".join(zf.read(n) for n in zf.namelist())
    for k in backup.SECRET_SETTINGS:
        assert k not in s
    assert s["strava_client_id"] == "123" and s["trainer_address"] == "AA:BB"
    assert b"s3cret" not in blob and b"MLY|x" not in blob and b"access_token" not in blob
    # restored elsewhere: no tokens there
    backup.restore(z, home=b)
    assert not (b / "strava_token.json").exists()
    assert json.loads((b / "settings.json").read_text(encoding="utf-8"))["strava_client_secret"] == ""


def test_tokens_included_on_request(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    man = backup.create(z, include_secrets=True, home=a)
    assert man["include_secrets"] and man["counts"]["tokens"] == 4
    backup.restore(z, home=b)
    assert json.loads((b / "strava_token.json").read_text(encoding="utf-8")) == {"access_token": "tok"}
    assert json.loads((b / "settings.json").read_text(encoding="utf-8"))["cesium_ion_token"] == "ion"


# --------------------------------------------------------- merge, replace --

def test_merge_keeps_existing_adds_new_and_merges(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    backup.create(z, home=a)
    write(b / "settings.json", {"ftp_w": 300, "mapillary_token": "mine"})
    write(b / "routes" / "fff000fff0.json", {"id": "fff000fff0", "name": "Mine", "points": []})
    write(b / "training" / "ftp.json", {"changes": [{"at": 5, "from": 255, "to": 300}], "dismissed": 290})
    write(b / "motivation.json", {"version": 1, "goals": {"week": 0}, "earned": {"other": {"date": "2025-02-01"}}})
    pv = backup.preview(z, home=b)
    assert pv["counts"]["routes"] == 1 and pv["current"]["routes"] == 1 and pv["conflicts"] == 0
    rep = backup.restore(z, "merge", home=b)
    s = json.loads((b / "settings.json").read_text(encoding="utf-8"))
    assert s["ftp_w"] == 300                  # changed here: kept
    assert s["rider_weight_kg"] == 68.0       # default here: the backup's
    assert s["mapillary_token"] == "mine"
    assert (b / "routes" / "fff000fff0.json").exists() and (b / "routes" / "abc123def0.json").exists()
    ftp = json.loads((b / "training" / "ftp.json").read_text(encoding="utf-8"))
    assert [c["at"] for c in ftp["changes"]] == [1, 5] and ftp["dismissed"] == 290
    mot = json.loads((b / "motivation.json").read_text(encoding="utf-8"))
    assert set(mot["earned"]) == {"first", "other"} and mot["goals"] == {"week": 100}
    assert rep["settings"] and rep["merged"] == 2
    # again: everything already there
    rep2 = backup.restore(z, "merge", home=b)
    assert rep2["added"] == 0 and rep2["same"] >= 4


def test_merge_conflicts_newer_and_both(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    backup.create(z, home=a)
    # this home has an older different copy of the route, a newer different workout
    write(b / "routes" / "abc123def0.json", {"id": "abc123def0", "name": "Old", "points": []}, 1_600_000_000)
    write(b / "workouts" / "0123456789.json", {"id": "0123456789", "name": "Mine"}, time.time() + 100)
    write(b / "workouts" / "0123456789.zwo", "<mine/>", time.time() + 100)
    assert backup.preview(z, home=b)["conflicts"] == 2
    rep = backup.restore(z, "merge", "newer", home=b)
    assert json.loads((b / "routes" / "abc123def0.json").read_text(encoding="utf-8"))["name"] == "Hill"     # backup newer
    assert json.loads((b / "workouts" / "0123456789.json").read_text(encoding="utf-8"))["name"] == "Mine"   # here newer
    assert rep["replaced"] == 1 and rep["kept"] == 1
    # keep both: the backup's workout under a new id, with its .zwo
    rep = backup.restore(z, "merge", "both", home=b)
    assert rep["kept_both"] == 1
    ws = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (b / "workouts").glob("*.json")}
    assert len(ws) == 2
    new = [k for k in ws if k != "0123456789"][0]
    assert ws[new]["id"] == new and ws[new]["name"].startswith("SST")
    assert (b / "workouts" / f"{new}.zwo").read_text(encoding="utf-8") == "<workout_file/>"


def test_replace_moves_current_data_aside(homes, tmp_path):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    backup.create(z, home=a)
    write(b / "settings.json", {"ftp_w": 300, "mapillary_token": "mine", "intervals_api_key": "k2"})
    write(b / "routes" / "fff000fff0.json", {"id": "fff000fff0", "name": "Mine", "points": []})
    write(b / "strava_token.json", {"access_token": "here"})
    write(b / "cache" / "tiles" / "t.png", "t")
    rep = backup.restore(z, "replace", home=b)
    aside = Path(rep["moved_to"])
    assert aside.parent == b and aside.name.startswith("before-restore-")
    assert (aside / "routes" / "fff000fff0.json").exists()            # never deleted
    assert not (b / "routes" / "fff000fff0.json").exists()
    assert (b / "routes" / "abc123def0.json").exists()
    s = json.loads((b / "settings.json").read_text(encoding="utf-8"))
    assert s["ftp_w"] == 255 and s["mapillary_token"] == "mine" and s["intervals_api_key"] == "k2"
    assert json.loads((b / "strava_token.json").read_text(encoding="utf-8")) == {"access_token": "here"}   # sign-in kept
    assert (b / "cache" / "tiles" / "t.png").exists()                  # caches untouched
    assert not (b / "training" / "index.json").exists()


def test_replace_rolls_back_on_failure(homes, tmp_path, monkeypatch):
    a, b = homes
    populate(a)
    z = tmp_path / "b.zip"
    backup.create(z, home=a)
    write(b / "routes" / "fff000fff0.json", {"id": "fff000fff0"})
    real = backup._extract
    calls = []

    def flaky(zf, e, dest):
        calls.append(dest)
        if len(calls) == 3:
            raise OSError("disk full")
        return real(zf, e, dest)
    monkeypatch.setattr(backup, "_extract", flaky)
    with pytest.raises(OSError):
        backup.restore(z, "replace", home=b)
    assert (b / "routes" / "fff000fff0.json").exists()
    assert not (b / "routes" / "abc123def0.json").exists()


# ------------------------------------------------------- hostile files --

def make_zip(path: Path, entries: dict, manifest=None, version=1, symlink=None):
    files = [{"path": n[len("data/"):], "size": len(d), "sha256": hashlib.sha256(d).hexdigest()}
             for n, d in entries.items() if n.startswith("data/")]
    man = manifest if manifest is not None else {"format": "openride-backup", "format_version": version, "files": files}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, d in entries.items():
            info = zipfile.ZipInfo(n)
            info.filename = n            # as given: on Windows ZipInfo turns backslashes into slashes
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, d)
        if symlink:
            info = zipfile.ZipInfo(symlink[0])
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, symlink[1])
        zf.writestr("manifest.json", json.dumps(man))
    return path


def refused(path, match):
    with pytest.raises(backup.BackupError, match=match):
        backup.check(path)


def test_good_handmade_zip_passes(tmp_path):
    p = make_zip(tmp_path / "ok.zip", {"data/routes/abc123def0.json": b"{}"})
    assert "routes/abc123def0.json" in backup.check(p)["entries"]


def test_path_traversal_and_absolute(tmp_path):
    refused(make_zip(tmp_path / "t.zip", {"data/../../evil.json": b"x"}), "leaves its folder")
    refused(make_zip(tmp_path / "a.zip", {"/etc/evil": b"x"}), "absolute")
    refused(make_zip(tmp_path / "w.zip", {"C:/evil": b"x"}), "absolute")
    # Windows paths, refused on every OS. (Python's zipfile on Windows reads backslashes as
    # slashes, so there the same entries are refused as climbing out or absolute.)
    win = "bad file name|leaves its folder|absolute"
    refused(make_zip(tmp_path / "b.zip", {"data\\..\\evil": b"x"}), win)
    refused(make_zip(tmp_path / "b2.zip", {"data\\..\\..\\evil.json": b"x"}), win)
    refused(make_zip(tmp_path / "w2.zip", {"C:\\Windows\\evil": b"x"}), win)
    refused(make_zip(tmp_path / "w3.zip", {"c:evil": b"x"}), "absolute")
    refused(make_zip(tmp_path / "u.zip", {"\\\\server\\share\\evil": b"x"}), win)
    refused(make_zip(tmp_path / "u2.zip", {"//server/share/evil": b"x"}), "absolute")
    refused(make_zip(tmp_path / "s.zip", {"data/routes/abc.json:hidden": b"x"}), "bad file name")
    for bad in ("..\\x", "routes\\..\\..\\x", "C:\\x", "\\\\server\\share\\x", "C:x", "routes/x.json:s"):
        p = make_zip(tmp_path / "mw.zip", {"data/x": b"x"}, manifest={"format": "openride-backup", "format_version": 1,
                     "files": [{"path": bad, "size": 1, "sha256": "0" * 64}]})
        refused(p, "bad path")
    # a manifest path that tries to climb out, even if the zip entry exists
    p = make_zip(tmp_path / "m.zip", {"data/x": b"x"}, manifest={"format": "openride-backup", "format_version": 1,
                 "files": [{"path": "../x", "size": 1, "sha256": "0" * 64}]})
    refused(p, "bad path")


def test_names_windows_would_change_are_not_restored():
    for rel in ("routes/NUL", "routes/con.json", "workouts/COM1.zwo", "routes/lpt9", "routes/abc.json.", "routes/abc.json "):
        assert not backup.allowed(rel), rel
    assert backup.allowed("routes/abc123def0.json") and backup.allowed("routes/console.json")


def test_paths_outside_the_list_are_never_written(homes, tmp_path):
    _, b = homes
    p = make_zip(tmp_path / "o.zip", {"data/cache/tiles/x.png": b"x", "data/evil.sh": b"x", "data/routes/sub/x.json": b"x",
                                      "data/routes/abc123def0.json": b"{}"})
    man = backup.check(p)
    assert set(man["ignored"]) == {"cache/tiles/x.png", "evil.sh", "routes/sub/x.json"}
    backup.restore(p, home=b)
    assert not (b / "evil.sh").exists() and not (b / "cache").exists() and (b / "routes" / "abc123def0.json").exists()


def test_symlink_refused(tmp_path):
    refused(make_zip(tmp_path / "s.zip", {}, symlink=("data/routes/link.json", "/etc/passwd")), "symbolic link")


def test_huge_uncompressed_and_bomb(tmp_path, monkeypatch):
    big = b"\0" * (3 << 20)
    refused(make_zip(tmp_path / "bomb.zip", {"data/models/x.bin": big}), "zip bomb")
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 1000)
    refused(make_zip(tmp_path / "big.zip", {"data/models/x.bin": os.urandom(800), "data/models/y.bin": os.urandom(800)}),
            "too much data")
    monkeypatch.setattr(backup, "MAX_FILE_BYTES", 100)
    refused(make_zip(tmp_path / "one.zip", {"data/models/x.bin": os.urandom(200)}), "too big")


def test_size_lie_is_caught(tmp_path):
    p = make_zip(tmp_path / "lie.zip", {"data/models/x.bin": b"a" * 5000})
    raw = bytearray(p.read_bytes())
    # shrink the declared size in the central directory: reading must stop at the cap
    with zipfile.ZipFile(p) as zf:
        info = zf.getinfo("data/models/x.bin")
    cd = raw.rfind(b"PK\x01\x02", 0, raw.rfind(b"data/models/x.bin") + 1)
    raw[cd + 24:cd + 28] = (100).to_bytes(4, "little")
    p.write_bytes(bytes(raw))
    with pytest.raises(backup.BackupError):
        backup.check(p)
    assert info.file_size == 5000


def test_too_many_files(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_FILES", 3)
    refused(make_zip(tmp_path / "n.zip", {f"data/routes/{i:010x}.json": b"{}" for i in range(5)}), "too many files")


def test_bad_hash_and_manifest_mismatches(tmp_path):
    p = tmp_path / "h.zip"
    make_zip(p, {"data/routes/abc123def0.json": b"{}"}, manifest={"format": "openride-backup", "format_version": 1,
             "files": [{"path": "routes/abc123def0.json", "size": 2, "sha256": "0" * 64}]})
    refused(p, "checksum")
    p2 = make_zip(tmp_path / "x.zip", {"data/routes/abc123def0.json": b"{}"}, manifest={"format": "openride-backup",
                  "format_version": 1, "files": []})
    refused(p2, "not in the manifest")
    p3 = make_zip(tmp_path / "y.zip", {}, manifest={"format": "openride-backup", "format_version": 1,
                  "files": [{"path": "routes/abc123def0.json", "size": 2, "sha256": "0" * 64}]})
    refused(p3, "missing")


def test_wrong_format_version_and_not_a_backup(tmp_path):
    refused(make_zip(tmp_path / "v.zip", {}, version=99), "newer openride")
    refused(make_zip(tmp_path / "v0.zip", {}, version=0), "format version")
    refused(make_zip(tmp_path / "f.zip", {}, manifest={"format": "something", "format_version": 1, "files": []}), "not an openride backup")
    with zipfile.ZipFile(tmp_path / "n.zip", "w") as zf:
        zf.writestr("x.txt", "x")
    refused(tmp_path / "n.zip", "no manifest")
    (tmp_path / "t.zip").write_text("not a zip", encoding="utf-8")
    refused(tmp_path / "t.zip", "not a .zip")


# --------------------------------------------------------------- automatic --

def test_auto_backup_weekly_and_keeps_n(homes, tmp_path):
    a, _ = homes
    populate(a)
    folder = tmp_path / "auto"
    t0 = 1_800_000_000
    assert backup.auto_backup(folder, 2, home=a, now=t0)
    assert backup.auto_backup(folder, 2, home=a, now=t0 + 3600) is None       # not due yet
    for i in range(1, 4):
        assert backup.auto_backup(folder, 2, home=a, now=t0 + i * backup.AUTO_EVERY_S + 10)
    (folder / "mine.zip").write_text("not ours", encoding="utf-8")
    backup.auto_backup(folder, 2, home=a, now=t0 + 9 * backup.AUTO_EVERY_S)
    ours = sorted(p.name for p in folder.iterdir() if backup.AUTO_NAME.match(p.name))
    assert len(ours) == 2 and (folder / "mine.zip").exists()
    with zipfile.ZipFile(folder / ours[-1]) as zf:
        assert not json.loads(zf.read("manifest.json"))["include_secrets"]
    with pytest.raises(backup.BackupError):
        backup.auto_backup(Path("relative/folder"), 2, home=a)


# ----------------------------------------------------------------- HTTP --

async def client():
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c


class Riding:
    state = "riding"


def test_http_backup_preview_restore_and_refused_while_riding(homes, tmp_path, monkeypatch):
    a, b = homes
    populate(a)

    async def go():
        c = await client()
        try:
            r = await c.get("/api/backup")
            assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
            data = await r.read()
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                assert "data/strava_token.json" not in zf.namelist()
            r = await c.get("/api/backup?secrets=1")
            with zipfile.ZipFile(io.BytesIO(await r.read())) as zf:
                assert "data/strava_token.json" in zf.namelist()
            # restore into an empty home through the API
            monkeypatch.setenv("OPENRIDE_HOME", str(b))
            core = c.server.app[server.CORE]
            r = await c.post("/api/restore/preview", data=data, headers={"Origin": "http://evil.example"})
            assert r.status == 403
            r = await c.post("/api/restore/preview", data=b"not a zip")
            assert r.status == 400 and "Not a backup" in (await r.json())["error"]
            r = await c.post("/api/restore/preview", data=data)
            pv = await r.json()
            assert r.status == 200 and pv["counts"]["activities"] == 1 and pv["current"]["routes"] == 0
            core.session = Riding()
            r = await c.post("/api/restore", json={"token": pv["token"], "mode": "merge"})
            assert r.status == 409
            r = await c.post("/api/restore/preview", data=data)
            assert r.status == 409
            core.session = None
            r = await c.post("/api/restore", json={"token": "wrong", "mode": "merge"})
            assert r.status == 404
            r = await c.post("/api/restore", json={"token": pv["token"], "mode": "merge"})
            rep = await r.json()
            assert r.status == 200 and rep["added"] > 3
            assert (b / "activities" / "20250101-080000.json").exists()
            assert core.settings.ftp_w == 255 and core.settings.rider_name == "Ana"   # reloaded in place
            r = await c.get("/api/activities")
            assert len(await r.json()) == 1
            r = await c.post("/api/restore", json={"token": pv["token"], "mode": "merge"})
            assert r.status == 404                                     # used once
        finally:
            await c.close()
    asyncio.run(go())


def test_no_ride_starts_while_restoring(homes):
    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            core.backup.restoring = True
            out = await core.command({"cmd": "start_route", "route_id": "abc"})
            assert out["type"] == "error" and core.session is None
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------------------ CLI --

def test_cli_backup_and_restore(homes, tmp_path, monkeypatch, capsys):
    a, b = homes
    populate(a)
    z = tmp_path / "cli.zip"
    cli.main(["backup", str(z)])
    assert "1 activities" in capsys.readouterr().out
    with zipfile.ZipFile(z) as zf:
        assert "data/strava_token.json" not in zf.namelist()
    cli.main(["backup", str(tmp_path / "s.zip"), "--include-secrets"])
    assert "keep the file private" in capsys.readouterr().out
    monkeypatch.setenv("OPENRIDE_HOME", str(b))
    monkeypatch.setattr(cli, "_riding_now", lambda port=8765: True)
    with pytest.raises(SystemExit, match="ride is running"):
        cli.main(["restore", str(z), "--yes"])
    monkeypatch.setattr(cli, "_riding_now", lambda port=8765: False)
    cli.main(["restore", str(z), "--yes"])
    assert "restored:" in capsys.readouterr().out
    assert (b / "routes" / "abc123def0.json").exists()
    (tmp_path / "bad.zip").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit, match="not a .zip"):
        cli.main(["restore", str(tmp_path / "bad.zip"), "--yes"])
    cli.main(["restore", str(z), "--mode", "replace", "--yes"])
    assert "previous data is in" in capsys.readouterr().out
