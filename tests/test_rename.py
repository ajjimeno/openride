"""The rename from openride to simbici (simbici/names.py): old installs, settings and peers keep
working, and the old name appears nowhere outside the places that need it.

Every test here uses temporary folders: never the real ~/.simbici or ~/.openride."""
import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from simbici import __version__, backup, cli, config, keep_awake, names
from simbici.accounts.app import Config

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = names.LEGACY_NAME, names.NAME


# ------------------------------------------------------------------- the data folder --

@pytest.fixture
def user_home(tmp_path, monkeypatch):
    """A fake user home with no data folder override: home() picks (and migrates) the default."""
    u = tmp_path / "user"
    u.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: u))
    for k in ("HOME",):
        monkeypatch.delenv(names.ENV_PREFIX + k, raising=False)
        monkeypatch.delenv(names.LEGACY_ENV_PREFIX + k, raising=False)
    monkeypatch.setattr(config, "_resolved", {})
    return u


def _fill(folder: Path):
    (folder / "routes").mkdir(parents=True)
    (folder / "settings.json").write_text('{"rider_name": "Ana"}', encoding="utf-8")
    (folder / "routes" / "abc123def0.json").write_text("{}", encoding="utf-8")


def test_old_folder_is_moved_and_linked(user_home, caplog):
    old, new = user_home / f".{OLD}", user_home / f".{NEW}"
    _fill(old)
    with caplog.at_level(logging.WARNING):
        assert config.home() == new
    assert json.loads((new / "settings.json").read_text(encoding="utf-8"))["rider_name"] == "Ana"
    assert (new / "routes" / "abc123def0.json").is_file()
    assert old.is_symlink() and old.resolve() == new.resolve()          # the old path still leads there
    assert "moved the data folder" in caplog.text
    # the next start (a new process): the link is ours, so no warning about two folders
    caplog.clear()
    config._resolved.clear()
    with caplog.at_level(logging.WARNING):
        assert config.home() == new
    assert "both" not in caplog.text


def test_no_folder_at_all_starts_fresh(user_home):
    assert config.home() == user_home / f".{NEW}"
    assert (user_home / f".{NEW}").is_dir() and not (user_home / f".{OLD}").exists()


def test_only_the_new_folder(user_home):
    _fill(user_home / f".{NEW}")
    assert config.home() == user_home / f".{NEW}"
    assert not (user_home / f".{OLD}").exists()


def test_both_folders_use_the_new_one_and_touch_nothing(user_home, caplog):
    old, new = user_home / f".{OLD}", user_home / f".{NEW}"
    _fill(old)
    new.mkdir()
    (new / "settings.json").write_text('{"rider_name": "Bea"}', encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert config.home() == new
    assert "both" in caplog.text and str(old) in caplog.text
    assert json.loads((old / "settings.json").read_text(encoding="utf-8"))["rider_name"] == "Ana"     # untouched
    assert json.loads((new / "settings.json").read_text(encoding="utf-8"))["rider_name"] == "Bea"
    assert not old.is_symlink()


def test_a_failed_move_keeps_using_the_old_folder(user_home, monkeypatch, caplog):
    old = user_home / f".{OLD}"
    _fill(old)

    def refuse(a, b):
        raise PermissionError("in use")
    monkeypatch.setattr(config.os, "rename", refuse)
    with caplog.at_level(logging.WARNING):
        assert config.home() == old
    assert "could not move" in caplog.text
    assert (old / "settings.json").is_file() and not (user_home / f".{NEW}").exists()


def test_no_link_where_links_cannot_be_made(user_home, monkeypatch, caplog):
    old, new = user_home / f".{OLD}", user_home / f".{NEW}"
    _fill(old)

    def no_links(*a, **k):
        raise OSError("not allowed")
    monkeypatch.setattr(config.os, "symlink", no_links)
    with caplog.at_level(logging.WARNING):
        assert config.home() == new
    assert (new / "settings.json").is_file() and not old.exists() and not old.is_symlink()
    assert "nothing is left at" in caplog.text


def test_another_process_moved_it_first(user_home, monkeypatch):
    old, new = user_home / f".{OLD}", user_home / f".{NEW}"
    _fill(old)
    real = os.rename

    def race(a, b):
        real(a, b)                     # the other process wins ...
        raise FileExistsError("gone")  # ... and ours fails
    monkeypatch.setattr(config.os, "rename", race)
    assert config.home() == new and (new / "settings.json").is_file()


def test_an_explicit_home_never_migrates(user_home, monkeypatch, tmp_path):
    _fill(user_home / f".{OLD}")
    monkeypatch.setenv(f"{names.ENV_PREFIX}HOME", str(tmp_path / "elsewhere"))
    assert config.home() == tmp_path / "elsewhere"
    assert (user_home / f".{OLD}" / "settings.json").is_file() and not (user_home / f".{NEW}").exists()


# --------------------------------------------------------------- environment variables --

def test_env_reads_the_new_name_then_the_old_one(monkeypatch):
    for k in ("X_TEST", "Y_TEST"):
        monkeypatch.delenv(f"{NEW.upper()}_{k}", raising=False)
        monkeypatch.delenv(f"{OLD.upper()}_{k}", raising=False)
    assert names.env("X_TEST") is None and names.env("X_TEST", "d") == "d" and not names.env_set("X_TEST")
    monkeypatch.setenv(f"{OLD.upper()}_X_TEST", "old")
    assert names.env("X_TEST") == "old" and names.env_set("X_TEST")
    monkeypatch.setenv(f"{NEW.upper()}_X_TEST", "new")
    assert names.env("X_TEST") == "new"
    monkeypatch.setenv(f"{NEW.upper()}_Y_TEST", "")                 # set but empty still counts as set
    monkeypatch.setenv(f"{OLD.upper()}_Y_TEST", "old")
    assert names.env("Y_TEST") == ""
    assert names.env("Z", environ={f"{OLD.upper()}_Z": "1"}) == "1"


def test_old_variables_still_work(monkeypatch, tmp_path):
    monkeypatch.delenv(f"{NEW.upper()}_HOME", raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_HOME", str(tmp_path / "h"))
    assert config.home() == tmp_path / "h"
    monkeypatch.delenv(f"{NEW.upper()}_KEEP_AWAKE", raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_KEEP_AWAKE", "off")
    assert keep_awake.disabled_by_env()
    monkeypatch.setenv(f"{NEW.upper()}_KEEP_AWAKE", "on")              # the new one wins
    assert not keep_awake.disabled_by_env()


def test_accounts_settings_from_old_variables():
    o, n = OLD.upper() + "_", NEW.upper() + "_"
    c = Config.from_env({o + "ACCOUNTS_INTROSPECT_KEY": "k-old", o + "ACCOUNTS_ADMINS": "acct-1, a@b.c",
                         o + "SMTP_HOST": "smtp.example.org", o + "SMTP_PORT": "587", o + "ACCOUNTS_URL": "https://acc.example.org"})
    assert c.introspect_key == "k-old" and c.admins == ["acct-1", "a@b.c"] and c.smtp_port == 587
    assert c.base_url == "https://acc.example.org" and {"smtp_host", "smtp_port"} <= c.mail_env
    c = Config.from_env({o + "ACCOUNTS_INTROSPECT_KEY": "k-old", n + "ACCOUNTS_INTROSPECT_KEY": "k-new"})
    assert c.introspect_key == "k-new"


def test_race_server_keys_from_old_variables(monkeypatch, tmp_path):
    got = {}
    monkeypatch.setattr("simbici.race.hub.run_race_server", lambda *a, **k: got.update(args=a, kw=k))
    for k in ("RACE_CREATE_KEY", "RACE_ADMIN_KEY", "RACE_PUBLIC_URL", "ACCOUNTS_INTROSPECT_KEY"):
        monkeypatch.delenv(names.ENV_PREFIX + k, raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_RACE_CREATE_KEY", "create-key-from-the-old-variable")
    monkeypatch.setenv(f"{OLD.upper()}_RACE_ADMIN_KEY", "admin-key-from-the-old-variable-0123456789")
    try:
        cli.main(["race-server", "--data", str(tmp_path / "rs")])
    except SystemExit:
        pass
    flat = json.dumps([*got.get("args", ()), *got.get("kw", {}).values()], default=str)
    assert "create-key-from-the-old-variable" in flat and "admin-key-from-the-old-variable-0123456789" in flat


def test_the_package_reads_its_variables_through_names_env():
    bad = []
    for p in (ROOT / NEW).rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        if re.search(r"environ(\.get)?[\[(]\s*[\"'](%s|%s)_" % (NEW.upper(), OLD.upper()), text):
            bad.append(p.relative_to(ROOT).as_posix())
    assert not bad, f"read these through names.env so the old names keep working: {bad}"


# ------------------------------------------------------------------- the command line --

def test_legacy_invocation_is_recognised():
    for argv0 in (f"/x/.venv/bin/{OLD}", f"C:\\x\\Scripts\\{OLD}.exe", f"{OLD}-script.py", OLD):
        assert cli.invoked_as_legacy(argv0.replace("\\", "/")), argv0
    for argv0 in (f"/x/bin/{NEW}", "", "-c", "/x/__main__.py", f"{OLD}x"):
        assert not cli.invoked_as_legacy(argv0), argv0


def _env(tmp_path):
    return dict(os.environ, **{f"{NEW.upper()}_HOME": str(tmp_path / "h"), f"{NEW.upper()}_KEEP_AWAKE": "off",
                               "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")})


def test_python_dash_m_old_name_still_works(tmp_path):
    r = subprocess.run([sys.executable, "-m", OLD, "--version"], capture_output=True, text=True, encoding="utf-8", env=_env(tmp_path), timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == __version__, r.stderr
    assert f"'{OLD}' is now called '{NEW}'" in r.stderr and len(r.stderr.strip().splitlines()) == 1
    r = subprocess.run([sys.executable, "-m", NEW, "--version"], capture_output=True, text=True, encoding="utf-8", env=_env(tmp_path), timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == __version__ and r.stderr == ""


def test_the_old_console_script_still_works(tmp_path):
    exe = Path(sys.executable).parent / (OLD + (".exe" if os.name == "nt" else ""))
    if not exe.exists():
        pytest.skip("the package is not installed with its console scripts here")
    r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, encoding="utf-8", env=_env(tmp_path), timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == __version__
    assert f"'{OLD}' is now called '{NEW}'" in r.stderr


def test_both_console_scripts_are_declared():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(rf'^{NEW} = "{NEW}\.cli:main"$', text, re.M)
    assert re.search(rf'^{OLD} = "{NEW}\.cli:main"$', text, re.M)


def test_the_old_import_name_is_the_same_modules():
    code = (f"import warnings; warnings.simplefilter('ignore')\n"
            f"import {OLD}.config, {NEW}.config, {OLD}.race.protocol as a, {NEW}.race.protocol as b\n"
            f"assert {OLD}.config is {NEW}.config and a is b\nprint('same')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", env=_env(Path(os.environ[f"{NEW.upper()}_HOME"])), timeout=60)
    assert r.stdout.strip() == "same", r.stderr


# ------------------------------------------------------------------------- backups --

def _home_with_data(h: Path):
    (h / "routes").mkdir(parents=True)
    (h / "routes" / "abc123def0.json").write_text('{"id": "abc123def0"}', encoding="utf-8")
    (h / "settings.json").write_text('{"rider_name": "Ana"}', encoding="utf-8")


def _as_old_backup(src: Path, dest: Path):
    """The same backup as an openride version wrote it: its file name and its manifest keys."""
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zo:
        for item in zi.infolist():
            data = zi.read(item)
            if item.filename == "manifest.json":
                man = json.loads(data)
                man["format"] = f"{OLD}-backup"
                man[f"{OLD}_version"] = man.pop(f"{NEW}_version")
                data = json.dumps(man).encode()
            zo.writestr(item, data)


def test_an_old_backup_restores(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _home_with_data(a)
    b.mkdir()
    made = backup.create(tmp_path / "new.zip", home=a)
    old = tmp_path / f"{OLD}-backup-20260101-080000.zip"
    _as_old_backup(tmp_path / "new.zip", old)
    pv = backup.preview(old, home=b)
    assert pv[f"{NEW}_version"] == made[f"{NEW}_version"] == __version__
    rep = backup.restore(old, home=b)
    assert rep["added"] >= 1 and (b / "routes" / "abc123def0.json").is_file()


def test_new_backups_are_named_for_the_new_name_and_readable_by_old_versions(tmp_path):
    a = tmp_path / "a"
    _home_with_data(a)
    assert backup.default_name(0).startswith(f"{NEW}-backup-")
    z = tmp_path / "b.zip"
    man = backup.create(z, home=a)
    with zipfile.ZipFile(z) as zf:
        written = json.loads(zf.read("manifest.json"))
    # what older versions compare for equality stays as they know it
    assert written["format"] == f"{OLD}-backup" and man[f"{NEW}_version"] == __version__
    # a manifest spelling the new name is accepted too
    renamed = tmp_path / "c.zip"
    with zipfile.ZipFile(z) as zi, zipfile.ZipFile(renamed, "w") as zo:
        for item in zi.infolist():
            data = zi.read(item)
            if item.filename == "manifest.json":
                data = json.dumps({**json.loads(data), "format": f"{NEW}-backup"}).encode()
            zo.writestr(item, data)
    assert backup.check(renamed)["format_version"] == backup.FORMAT_VERSION


def test_old_automatic_backups_still_rotate(tmp_path):
    a, folder = tmp_path / "a", tmp_path / "backups"
    _home_with_data(a)
    folder.mkdir()
    for d in ("20260101", "20260108"):
        (folder / f"{OLD}-backup-{d}-080000.zip").write_bytes(b"x")
    assert backup.last_auto(str(folder)) is not None
    backup.auto_backup(folder, keep=2, home=a)
    left = sorted(p.name for p in folder.iterdir())
    assert len(left) == 2 and left[-1].startswith(f"{NEW}-backup-") and left[0] == f"{OLD}-backup-20260108-080000.zip"


# ----------------------------------------------------------------- peers on the network --

def test_identifiers_accept_both_spellings_and_send_the_old_one():
    from simbici import group
    from simbici.race import auth, protocol as P
    for h in (group.CODE_HEADER, P.ADMIN_HEADER, P.ENTRY_HEADER, P.CREATE_HEADER, auth.INTROSPECT_HEADER):
        assert NEW.capitalize() in h and names.wire(h) == h.replace(NEW.capitalize(), OLD.capitalize())
        for sent in names.both(h):
            assert names.first({sent: "v"}, h) == "v"
    assert names.first({f"{OLD}_session": "a", f"{NEW}_session": "b"}, f"{NEW}_session") == "b"
    assert names.first({f"__Host-{OLD}_session": "a"}, f"__Host-{NEW}_session") == "a"


def test_old_header_names_on_the_relay():
    from simbici.group import CODE_HEADER, Relay

    async def go():
        relay = Relay()
        c = TestClient(TestServer(relay.app()))
        await c.start_server()
        try:
            a = await c.ws_connect("/api/group/ws", headers={names.legacy(CODE_HEADER): "ROOMCODE01"})   # an old client
            b = await c.ws_connect("/api/group/ws", headers={CODE_HEADER: "ROOMCODE01"})                 # a new one
            await asyncio.sleep(0.05)
            assert len(relay.rooms) == 1 and next(iter(relay.rooms.values())).sockets == 2
            await a.close()
            await b.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_old_header_names_on_a_group_ride_host(monkeypatch):
    from simbici import group, server
    from simbici.config import Settings

    class Core:
        settings = Settings()
    Core.settings.network_pin, Core.settings.group_code = "123456", "ABCDE-FGH23"
    monkeypatch.setattr(server, "_is_local", lambda r: False)
    monkeypatch.setattr(server, "_failed", {})

    async def ok(request):
        return web.Response(text="in")

    async def go():
        app = web.Application(middlewares=[server.network_auth])
        app[server.CORE] = Core()
        app.router.add_get("/api/routes/{rid}", ok)
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            for h in names.both(group.CODE_HEADER):
                r = await c.get("/api/routes/abcdef12", headers={h: "ABCDE-FGH23"})
                assert r.status == 200 and await r.text() == "in", h
        finally:
            await c.close()
    asyncio.run(go())


def test_old_client_on_a_new_race_server(tmp_path, monkeypatch):
    from simbici.race import protocol as P
    from simbici.race.auth import Identity
    from simbici.race.hub import RaceHub
    from simbici.race.policy import Policy
    from simbici.race.profiles import JsonProfileStore
    from test_race_hub import NOW, Clock, FakeEngine, body, fake_field, flat_route

    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    FakeEngine.made = []
    hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=Clock(),
                  create_key="ck-secret-key", policy=Policy())
    hub.routes.save(flat_route())

    async def go():
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        try:
            made = []
            for h in names.both(P.CREATE_HEADER):        # an old client's header, and the new name
                r = await c.post("/api/events", json=body(name=f"Race {len(made)}"), headers={h: "ck-secret-key"})
                assert r.status == 201, (h, await r.text())
                made.append(await r.json())
            ev = made[0]["event"]["id"]
            s = hub.signup(ev, {"id": "u-1", "name": "Ann", "weight_kg": 70.0, "ftp_w": 250}, identity=Identity("rk-aaaaaaaaaaaa", ""))
            # an old client says hello with its version and no route fingerprint: it gets in
            w = await c.ws_connect("/api/race/ws")
            await w.send_json({"type": "hello", "event_id": ev, "role": "rider", "rider_id": s["rider_id"],
                               "token": s["entry_token"], "proto": P.PROTO, "client": "0.1.0"})
            assert (await w.receive_json(timeout=5))["type"] == "welcome"
            await w.close()
            r = await c.delete(f"/api/events/{made[1]['event']['id']}", headers={names.legacy(P.ADMIN_HEADER): made[1]["admin_token"]})
            assert r.status in (200, 204), await r.text()
        finally:
            await c.close()
    asyncio.run(go())


def test_route_fingerprints_did_not_change():
    from test_route_fingerprint import ROUTE
    from simbici.route import route_fingerprint
    # the value pinned before the rename: races and group rides with older peers still match
    assert route_fingerprint(ROUTE) == "sha256:e53287be0f16f0b70cf574d763d2609d829e6e2ab0043803cec339b296d2d051"


# ------------------------------------------------------------------ accounts service --

def test_accounts_accept_the_old_cookie_and_approval_path(tmp_path):
    from test_accounts import Env

    async def go():
        async with Env(tmp_path) as e:
            await e.register()
            assert (await e.login()).status == 303
            token = e.cookie(e.c, f"{NEW}_session")
            assert token
            b = await e.browser()
            b.session.cookie_jar.update_cookies({f"{OLD}_session": token})       # a browser from before
            assert await e.logged_in(b)
            q = "?redirect_uri=http%3A%2F%2F127.0.0.1%3A8765%2Fapi%2Faccount%2Fcallback&state=" + "s" * 24
            for path in names.both(f"/connect/{NEW}"):
                r = await b.get(path + q, allow_redirects=False)
                assert r.status == 200, (path, r.status)
            r = await e.post("/logout", c=b, form_at="/account")
            assert r.status == 303 and not await e.logged_in(b)
    asyncio.run(go())


# --------------------------------------------------------------------- the browser --

@pytest.mark.skipif(not __import__("shutil").which("node"), reason="node is not installed")
def test_local_storage_keys_are_copied_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/storage-rename.test.mjs")], capture_output=True, text=True,
                       timeout=60, encoding="utf-8")
    assert r.returncode == 0 and "storage-rename ok" in r.stdout, r.stdout + r.stderr


def test_the_pages_load_the_storage_migration_first():
    app = (ROOT / NEW / "web/app.js").read_text(encoding="utf-8")
    phone = (ROOT / NEW / "web/companion/companion.js").read_text(encoding="utf-8")
    assert re.search(r"\A(//[^\n]*\n)*import '\./storage-rename\.js';", app)
    assert re.search(r"\A(//[^\n]*\n)*import '\.\./storage-rename\.js';", phone)


# -------------------------------------------------------- no leftovers of the old name --

# Where the old name may still be written, and why. Anything else is a leftover of the rename.
ALLOWED = {
    f"{NEW}/names.py": "the one constant for the old name, and the compatibility helpers",
    f"{NEW}/config.py": "the data folder migration from ~/.<old name> (docstrings)",
    f"{NEW}/web/storage-rename.js": "the browser's localStorage migration (the old key prefix)",
    f"{OLD}/__init__.py": "the deprecated import shim package",
    f"{OLD}/__main__.py": "python -m <old name>",
    "pyproject.toml": "the deprecated console script and the shim package",
    "run-windows.bat": "the Windows launcher, kept as it was: it runs the deprecated console script",
    "README.md": "'Renamed from openride': what happens to an existing install",
    "docs/accounts-server.md": "upgrading an accounts service from before the rename",
    "docs/race-server.md": "upgrading a relay or race server from before the rename",
    "docs/development.md": "how the compatibility code is organised",
    "CHANGELOG.md": "release history (the rename's entry lands here at the next release)",
    f"changes/rename-{NEW}.md": "the changelog entry for the rename",
    "tests/test_rename.py": "this file",
}


def _tracked_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, timeout=60, check=True).stdout
        return [f for f in out.decode().split("\0") if f]
    except (OSError, subprocess.SubprocessError):
        skip = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
        return [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
                if p.is_file() and not skip & set(p.relative_to(ROOT).parts)]


def test_the_old_name_appears_only_where_allowed():
    pattern = re.compile(OLD, re.I)
    leftovers = []
    for rel in _tracked_files():
        if rel in ALLOWED:
            continue
        p = ROOT / rel
        if pattern.search(rel):
            leftovers.append(f"{rel} (its path)")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                leftovers.append(f"{rel}:{n}: {line.strip()[:120]}")
    assert not leftovers, "the old name outside the allowlist (use names.LEGACY_NAME):\n" + "\n".join(leftovers)


def test_the_allowlist_has_no_stale_entries():
    files = set(_tracked_files())
    stale = [f for f in ALLOWED if f in files and f != "CHANGELOG.md" and not re.search(OLD, (ROOT / f).read_text(encoding="utf-8"), re.I)]
    assert not stale, f"no longer mention the old name, drop them from ALLOWED: {stale}"
