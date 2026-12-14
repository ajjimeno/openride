"""The "Ride screen text size" setting (Rider tab): Normal / Large / Extra large, saved in
settings.json, checked like every other setting; the browser scales the ride HUD by it."""
import asyncio
import json
import re
from pathlib import Path

import pytest

from openride.config import HUD_TEXT_SIZES, Settings, SettingsError

WEB = Path(__file__).resolve().parent.parent / "openride" / "web"


def test_default_and_choices(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = Settings()
    assert s.hud_text_size == "normal"
    for v in HUD_TEXT_SIZES:
        s.update({"hud_text_size": v}, strict=True)
        assert s.hud_text_size == v
    s.update({"hud_text_size": " XLarge "}, strict=True)
    assert s.hud_text_size == "xlarge"
    s.update({"hud_text_size": ""}, strict=True)           # empty: back to the default
    assert s.hud_text_size == "normal"


@pytest.mark.parametrize("bad", ["huge", "150%", 1.5, ["large"], {"a": 1}])
def test_bad_values_are_refused(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = Settings()
    s.update({"hud_text_size": "large"}, strict=True)
    with pytest.raises(SettingsError) as e:
        s.update({"hud_text_size": bad, "ftp_w": 300}, strict=True)
    assert "hud_text_size" in e.value.errors
    assert s.hud_text_size == "large" and s.ftp_w == 200     # nothing applied


def test_saved_and_a_hand_edited_bad_value_keeps_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    s = Settings()
    s.update({"hud_text_size": "xlarge"}, strict=True)
    s.save()
    assert Settings.load().hud_text_size == "xlarge"
    (tmp_path / "settings.json").write_text(json.dumps({"hud_text_size": "giant", "ftp_w": 250}), encoding="utf-8")
    s = Settings.load()
    assert s.hud_text_size == "normal" and s.ftp_w == 250


def test_settings_api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    from aiohttp.test_utils import TestClient, TestServer

    import openride.server as server

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            assert (await (await c.get("/api/settings")).json())["hud_text_size"] == "normal"
            r = await c.put("/api/settings", json={"hud_text_size": "large"})
            assert r.status == 200 and (await r.json())["hud_text_size"] == "large"
            r = await c.put("/api/settings", json={"hud_text_size": "enormous"})
            assert r.status == 400 and "hud_text_size" in (await r.json())["fields"]
            assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["hud_text_size"] == "large"
        finally:
            await c.close()
    asyncio.run(go())


def test_browser_offers_the_same_sizes():
    """app.js's scale table has exactly the sizes the server accepts, at 100 / 125 / 150%."""
    js = (WEB / "app.js").read_text(encoding="utf-8")
    m = re.search(r"const HUD_TEXT_SIZES = \{([^}]*)\}", js)
    assert m, "HUD_TEXT_SIZES not found in app.js"
    sizes = dict((k, float(v)) for k, v in re.findall(r"(\w+): ([\d.]+)", m.group(1)))
    assert sizes == {"normal": 1, "large": 1.25, "xlarge": 1.5}
    assert tuple(sizes) == HUD_TEXT_SIZES
