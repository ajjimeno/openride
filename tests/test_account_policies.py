"""Public notices and rider-only profile data, exercised over HTTP."""
from simbici.accounts.app import Config, TERMS_VERSION
from test_accounts import run
from test_accounts_admin import admin_run, setup


def test_public_policies(tmp_path):
    async def test(e):
        for path, phrase, spanish in (("/privacy", "Monthly lists", "Listas mensuales"),
                                      ("/terms", "Ride safely", "Pedalea con seguridad")):
            res = await e.c.get(path + "?lang=en")
            assert res.status == 200
            body = await res.text()
            assert phrase in body and "United States" in body and "Draft." not in body
            assert "privacy@example.org" in body and "&lt;Team&gt;" in body and "<Team>" not in body
            assert spanish in await (await e.c.get(path + "?lang=es")).text()
        privacy = await (await e.c.get("/privacy?lang=en")).text()
        for detail in ("30 days", "180 days", "sex field", "not active", "watts per kilogram",
                       "coordinates", "heart rate", "Erase online progress", "repeat uses"):
            assert detail in privacy
        await e.register()
        assert e.user()["terms_version"] == TERMS_VERSION == "2026-12-16"
    run(test, tmp_path, operator="<Team>", privacy_email="privacy@example.org")


def test_operator_configuration():
    cfg = Config.from_env({"SIMBICI_ACCOUNTS_OPERATOR": "Club", "SIMBICI_ACCOUNTS_COUNTRY": "Spain",
                           "SIMBICI_ACCOUNTS_PRIVACY_EMAIL": "info@example.org"})
    assert (cfg.operator, cfg.operator_country, cfg.privacy_email) == ("Club", "Spain", "info@example.org")


def test_measurements_stay_off_admin_pages(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        response = await e.post("/account/profile", c=rider, display_name="Ada Rider", age="47",
                                weight_kg="73.6", ftp_w="251", units="metric", avatar="bike",
                                jersey_color="#007755")
        assert response.status == 303
        profile = await (await rider.get("/account/profile")).text()
        assert 'value="47"' in profile and 'value="73.6"' in profile
        admin = await (await e.c.get(f"/admin/accounts/{uid}")).text()
        assert "251 W" in admin and "73.6" not in admin and "Age" not in admin
    admin_run(test, tmp_path)
