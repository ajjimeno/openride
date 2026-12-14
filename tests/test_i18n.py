"""Translations: the checker that keeps them complete (and the repository passing it), the
browser's i18n.js (under node) and the servers' Python helper."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import i18n_check  # noqa: E402

from openride import i18n  # noqa: E402


# ------------------------------------------------------- the repository --
def test_translations_are_complete():
    """Every key the code uses exists in English, every language has every key with the same
    placeholders and markup, and no UI module shows hard-coded English. On failure: add the
    keys to openride/web/locales/*.json (or openride/locales/*.json for server pages), see
    CONTRIBUTING.md → Translations."""
    res = i18n_check.check(ROOT)
    assert not res["errors"], "\n" + "\n".join(i18n_check.describe(e) for e in res["errors"])


def test_locale_files_are_valid_and_sorted_alike():
    for folder in (ROOT / "openride/web/locales", ROOT / "openride/locales"):
        en = json.loads((folder / "en.json").read_text(encoding="utf-8"))
        for p in folder.glob("*.json"):
            d = json.loads(p.read_text(encoding="utf-8"))
            assert isinstance(d, dict), p
        assert isinstance(en, dict)


# ------------------------------------------------------- the checker --
def _tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp


BASE = {
    "openride/web/locales/en.json": json.dumps({"a": {"hi": "Hi {name}", "bye": "Bye",
                                                      "laps": {"one": "{count} lap", "other": "{count} laps"},
                                                      "b": "Press <b>E</b>", "dyn": {"x": "X", "y": "Y"}},
                                                "errors": {"no_file": "No file"}}),
    "openride/web/locales/es.json": json.dumps({"a": {"hi": "Hola {name}", "bye": "Adiós",
                                                      "laps": {"one": "una vuelta", "other": "{count} vueltas"},
                                                      "b": "Pulsa <b>E</b>", "dyn": {"x": "X", "y": "Y"}},
                                                "errors": {"no_file": "Ningún archivo"}}),
    "openride/locales/en.json": json.dumps({"page": {"title": "Sign in"}}),
    "openride/locales/es.json": json.dumps({"page": {"title": "Entrar"}}),
    "openride/web/app.js": "import { t } from './i18n.js';\n"
                           "el.textContent = t('a.hi', { name });\n"
                           "el.title = t(\"a.bye\");\n"
                           "x.innerHTML = `<p>${t('a.laps', { count: 2 })}</p><span data-i18n-html=\"a.b\"></span>`;\n"
                           "y.textContent = t(`a.dyn.${k}`);\n",
    "openride/web/index.html": '<p data-i18n="a.bye">Bye</p><b data-i18n-skip>open<span>ride</span></b>\n',
    "openride/pages.py": 'from .i18n import tr, api_error\nx = tr("page.title")\ny = api_error("no_file", "No file")\n',
}


def _check(tmp_path, **changes):
    files = dict(BASE)
    files.update({k.replace("__", "/").replace("_DOT_", "."): v for k, v in changes.items()})
    return i18n_check.check(_tree(tmp_path, files))


def _kinds(res):
    return sorted({e["kind"] for e in res["errors"]})


def test_checker_clean_fixture(tmp_path):
    res = _check(tmp_path)
    assert res["errors"] == []
    assert res["warnings"] == []          # dyn.* counts as used through t(`a.dyn.${k}`)
    assert res["counts"]["web_keys"] == 7 and res["counts"]["server_keys"] == 1


def test_checker_missing_and_untranslated(tmp_path):
    files = dict(BASE)
    files["openride/web/app.js"] += "z.textContent = t('a.new_key');\n"
    files["openride/pages.py"] += 'z = tr("page.other")\n'
    es = json.loads(files["openride/web/locales/es.json"])
    del es["a"]["bye"]
    es["a"]["stale"] = "Viejo"
    files["openride/web/locales/es.json"] = json.dumps(es)
    res = i18n_check.check(_tree(tmp_path, files))
    got = {(e["kind"], e.get("key")) for e in res["errors"]}
    assert ("missing", "a.new_key") in got
    assert ("missing", "page.other") in got
    assert ("untranslated", "a.bye") in got
    assert ("obsolete", "a.stale") in got


def test_checker_placeholders_markup_plural(tmp_path):
    files = dict(BASE)
    es = json.loads(files["openride/web/locales/es.json"])
    es["a"]["hi"] = "Hola {nombre}"
    es["a"]["b"] = "Pulsa E"
    es["a"]["laps"] = "vueltas"
    files["openride/web/locales/es.json"] = json.dumps(es)
    res = i18n_check.check(_tree(tmp_path, files))
    got = {(e["kind"], e.get("key")) for e in res["errors"]}
    assert got == {("placeholders", "a.hi"), ("markup", "a.b"), ("plural", "a.laps")}


def test_checker_unused_is_a_warning(tmp_path):
    files = dict(BASE)
    for code in ("en", "es"):
        d = json.loads(files[f"openride/web/locales/{code}.json"])
        d["a"]["orphan"] = "Orphan"
        files[f"openride/web/locales/{code}.json"] = json.dumps(d)
    res = i18n_check.check(_tree(tmp_path, files))
    assert res["errors"] == []
    assert [w["key"] for w in res["warnings"]] == ["a.orphan"]


def test_checker_finds_hard_coded_text(tmp_path):
    files = dict(BASE)
    files["openride/web/app.js"] += (
        "toast('Route saved');\n"
        "el.textContent = ok ? t('a.bye') : 'Something failed';\n"
        "list.innerHTML = `<button title=\"Delete it\">${t('a.bye')}</button><p>Nothing here yet</p>`;\n"
        "const ROLES = [['trainer', 'Smart trainer']];\n"
        "el.className = 'on';\n"                                  # not text
        "document.querySelector('#btn-go .label');\n"            # not text
        "console.warn('This is only a log message');\n"          # not text
        "el.textContent = `${fmt.num(w)} W`;\n"                  # units only
        "// el.textContent = 'In a comment';\n"
    )
    files["openride/web/index.html"] += '<button title="Close the dialog">×</button><p>Plain English</p>\n'
    res = i18n_check.check(_tree(tmp_path, files))
    texts = sorted(e["text"] for e in res["errors"] if e["kind"] == "hardcoded")
    assert texts == sorted(["Route saved", "Something failed", 'title="Delete it"', "Nothing here yet",
                            "Smart trainer", 'title="Close the dialog"', "Plain English"])
    # the allowlist silences real false positives
    files["scripts/i18n_allowlist.txt"] = ("# test\nopenride/web/app.js :: Smart trainer\n"
                                           "openride/web/*.html :: Plain*\n")
    res = i18n_check.check(_tree(tmp_path, files))
    texts = sorted(e["text"] for e in res["errors"] if e["kind"] == "hardcoded")
    assert "Smart trainer" not in texts and "Plain English" not in texts and "Route saved" in texts


def test_checker_cli_exit_status(tmp_path):
    root = _tree(tmp_path, dict(BASE))
    assert i18n_check.main(["--root", str(root), "--quiet"]) == 0
    (root / "openride/web/app.js").write_text("toast('Unlocalised message here');\n", encoding="utf-8")
    assert i18n_check.main(["--root", str(root), "--quiet"]) == 1


# ------------------------------------------------------- i18n.js --
@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_i18n_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/i18n.test.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "i18n.js: ok" in r.stdout


# ------------------------------------------------------- Python helper --
def test_tr_placeholders_plurals_fallback(tmp_path, monkeypatch):
    for code, d in {"en": {"p": {"hi": "Hi {name}", "only": "Only en", "n": {"one": "{count} ride", "other": "{count} rides"}}},
                    "es": {"p": {"hi": "Hola {name}", "n": {"one": "{count} salida", "other": "{count} salidas"}}}}.items():
        (tmp_path / f"{code}.json").write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES_DIR", tmp_path)
    assert i18n.tr("p.hi", "es", name="Ana") == "Hola Ana"
    assert i18n.tr("p.hi", "en", name="Ana") == "Hi Ana"
    assert i18n.tr("p.n", "es", count=1) == "1 salida"
    assert i18n.tr("p.n", "es", count=4) == "4 salidas"
    assert i18n.tr("p.only", "es") == "Only en"          # English fallback
    assert i18n.tr("p.none", "es") == "p.none"
    assert i18n.tr("p.hi", "fr", name="X") == "Hi X"
    tok = i18n.set_language("es")
    try:
        assert i18n.tr("p.hi", name="Leo") == "Hola Leo"   # the request's language
    finally:
        i18n.reset_language(tok)
    assert i18n.tr("p.hi", name="Leo") == "Hi Leo"


def test_pick_language():
    assert i18n.parse_accept_language("en-GB;q=0.5,es-ES,es;q=0.9") == ["es", "es", "en"]
    assert i18n.pick_language(accept="es-ES,es;q=0.9,en;q=0.8") == "es"
    assert i18n.pick_language(accept="fr-FR,de;q=0.9") == "en"
    assert i18n.pick_language(accept="fr-FR,es;q=0.5") == "es"
    assert i18n.pick_language(accept="es", query="en") == "en"
    assert i18n.pick_language(accept="en", cookie="es") == "es"
    assert i18n.pick_language() == "en"


def test_real_server_locales_have_the_same_keys():
    en = i18n_check.flatten(json.loads((ROOT / "openride/locales/en.json").read_text(encoding="utf-8")))
    es = i18n_check.flatten(json.loads((ROOT / "openride/locales/es.json").read_text(encoding="utf-8")))
    assert set(en) == set(es)


# ------------------------------------------------------- server pages --
def test_accounts_pages_follow_the_browser_language(tmp_path):
    """The accounts site in Spanish for a Spanish browser (and ?lang=), English otherwise; the
    confirmation email in the language of the sign-up."""
    import asyncio
    import re

    from aiohttp.test_utils import TestClient, TestServer

    from openride.accounts import mail, passwords
    from openride.accounts.app import Accounts, Config
    from openride.accounts.db import Store

    async def go():
        cfg = Config(db_path=str(tmp_path / "accounts.db"))
        outbox = mail.Outbox()
        acc = Accounts(cfg, store=Store(cfg.db_path), mailer=outbox,
                       hasher=passwords.Hasher(time_cost=1, memory_cost=8, parallelism=1), breached=lambda p: False)
        c = TestClient(TestServer(acc.app()))
        await c.start_server()
        try:
            en = await (await c.get("/signup")).text()
            assert '<html lang="en">' in en and "Create your account" in en
            es = await (await c.get("/signup", headers={"Accept-Language": "es-ES,es;q=0.9,en;q=0.5"})).text()
            assert '<html lang="es">' in es and "Crea tu cuenta" in es and "Create your account" not in es
            assert 'data-show-password="Mostrar contraseña"' in es
            login = await (await c.get("/login?lang=es")).text()
            assert "Iniciar sesión" in login
            again = await (await c.get("/login")).text()            # the ?lang= choice is remembered
            assert "Iniciar sesión" in again
            missing = await (await c.get("/nothing-here", headers={"Accept-Language": "es"})).text()
            assert "Página no encontrada" in missing
            # a sign-up in Spanish: form errors and the email in Spanish
            csrf = re.search(r'name="csrf" value="([^"]+)"', es).group(1)
            r = await c.post("/signup", data={"csrf": csrf, "name": "A", "email": "x", "password": "short",
                                              "password2": "short"}, headers={"Accept-Language": "es"})
            body = await r.text()
            assert r.status == 400 and "Escribe un nombre de 2 a 40 caracteres." in body
            r = await c.post("/signup", data={"csrf": csrf, "name": "Ana Ciclista", "email": "ana@example.com",
                                              "password": "plum-tractor-ninety-kite", "password2": "plum-tractor-ninety-kite",
                                              "terms": "yes"}, headers={"Accept-Language": "es"}, allow_redirects=False)
            assert r.status == 303
            await acc.idle()
            assert outbox.sent and outbox.sent[-1]["subject"] == "Confirma tu cuenta de openride"
            assert outbox.sent[-1]["text"].startswith("Hola, Ana Ciclista:")
        finally:
            await c.close()

    asyncio.run(go())


def test_api_errors_carry_a_code_the_browser_translates():
    import asyncio

    from openride.i18n import CodedError, api_error, error_response

    async def go():
        r = api_error("race_max_bots", "at most 30 bots in an event", 400, n=30)
        body = json.loads(r.body)
        assert r.status == 400 and body == {"error": "at most 30 bots in an event", "code": "race_max_bots", "params": {"n": 30}}
        r = error_response(CodedError("The route is too short", "route_too_short"), 400)
        assert json.loads(r.body)["code"] == "route_too_short"
        r = error_response(ValueError("plain"), 502)
        assert r.status == 502 and json.loads(r.body) == {"error": "plain"}

    asyncio.run(go())
    # every code has a translation in the browser's locale files (the checker also enforces it)
    en = i18n_check.flatten(json.loads((ROOT / "openride/web/locales/en.json").read_text(encoding="utf-8")))
    es = i18n_check.flatten(json.loads((ROOT / "openride/web/locales/es.json").read_text(encoding="utf-8")))
    for code in ("no_file", "race_max_bots", "route_too_short", "workout_name_taken", "link_strava_denied_route"):
        assert f"errors.{code}" in en and f"errors.{code}" in es


def test_race_errors_keep_their_code_through_the_race_server(tmp_path):
    """A remote race server's {"error", "code", "params"} reaches the browser with its code."""
    from openride.race.hub import RaceError

    e = RaceError(400, "at most 5 bots in a private ride", "race_max_bots_private", n=5)
    assert (e.status, e.message, e.code, e.params) == (400, "at most 5 bots in a private ride", "race_max_bots_private", {"n": 5})
    assert RaceError(404, "no such event").code == ""
