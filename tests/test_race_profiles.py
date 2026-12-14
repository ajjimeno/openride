"""Rider profiles: validation, the JSON store, pluggable stores and categories."""
import json
import sys
import types

import pytest

from openride.config import Settings
from openride.race import profiles
from openride.race.events import default_categories
from openride.race.profiles import (JsonProfileStore, ProfileError, RiderProfile, category_for,
                                    clean_profile, load_store, profile_from_settings)


def prof(**kw):
    return RiderProfile.from_dict({"id": "r1", "name": "Ann", "weight_kg": 60, "ftp_w": 240, **kw})


def test_profile_validation_and_round_trip():
    p = prof(country="au", kit_primary="#ff0000", extra={"club": "Hills"})
    assert p.country == "AU" and p.wkg == 4.0 and p.kit == ["#ff0000", "#ff0000"]
    assert RiderProfile.from_dict(json.loads(json.dumps(p.to_dict()))) == p
    assert prof(name="  Ann   Lee  ").name == "Ann Lee"
    assert prof(name="x" * 40).name == "x" * 24
    for bad in ({"id": "has space"}, {"id": ""}, {"name": ""}, {"weight_kg": 10}, {"ftp_w": "lots"},
                {"ftp_w": float("nan")}, {"kit_primary": "red"}, {"country": "AUS"}, {"category": "A B"},
                {"extra": [1]}, {"extra": {"x": "y" * 5000}}):
        with pytest.raises(ProfileError):
            prof(**bad)
    assert clean_profile({"id": "x"}) is None and clean_profile("nope") is None
    assert prof(weight_kg=None, ftp_w="").weight_kg == 75.0     # defaults for blanks


def test_category_for_wkg_fixed_and_out_of_range():
    cats = default_categories()
    assert category_for(prof(ftp_w=300), cats) == "A"             # 5.0
    assert category_for(prof(ftp_w=210), cats) == "B"             # 3.5
    assert category_for(prof(ftp_w=192), cats) == "B"             # exactly 3.2: lower bound inclusive
    assert category_for(prof(ftp_w=150), cats) == "C"             # 2.5 exactly
    assert category_for(prof(ftp_w=100), cats) == "D"
    assert category_for(prof(ftp_w=100, category="a"), cats) == "A"    # a fixed category wins
    assert category_for(prof(ftp_w=100, category="Z"), cats) == "D"    # ... when the event has it
    gap = [{"id": "fast", "min_wkg": 3.0, "max_wkg": None}, {"id": "mid", "min_wkg": 2.0, "max_wkg": 2.5}]
    assert category_for(prof(ftp_w=60), gap) == "mid"             # 1.0: below them all -> easiest
    assert category_for(prof(ftp_w=165), gap) == "fast"           # 2.75: in a hole -> the hardest above
    assert category_for(prof(), []) is None


def test_json_store_save_get_list(tmp_path):
    path = tmp_path / "profiles.json"
    s = JsonProfileStore(path)
    assert s.get("r1") is None and s.list() == []
    s.save(prof())
    s.save(prof(id="b1", name="Zed Bot", is_bot=True, category="B"))
    s.save(prof(id="b2", name="Amy Bot", is_bot=True))
    assert s.get("r1").name == "Ann"
    assert set(s.get_many(["r1", "b2", "nope"])) == {"r1", "b2"}
    assert [p.id for p in s.list(is_bot=True)] == ["b2", "b1"]         # by name
    assert [p.id for p in s.list(category="b")] == ["b1"]
    assert len(s.list(limit=1)) == 1
    s.save(prof(name="Ann Two"))                                   # replace by id
    assert JsonProfileStore(path).get("r1").name == "Ann Two"     # persisted
    # a damaged entry is skipped, and kept through saves
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["profiles"].append({"id": "bad id"})
    path.write_text(json.dumps(doc), encoding="utf-8")
    s2 = JsonProfileStore(path)
    assert len(s2.list()) == 3
    s2.save(prof(id="r2"))
    assert {"id": "bad id"} in json.loads(path.read_text(encoding="utf-8"))["profiles"]
    path.write_text("not json", encoding="utf-8")
    assert JsonProfileStore(path).list() == []


def test_load_store_specs(tmp_path, monkeypatch):
    assert load_store("json", home=tmp_path).path == tmp_path / "profiles.json"
    assert load_store("", home=tmp_path).path == tmp_path / "profiles.json"
    assert load_store(f"json:{tmp_path / 'x.json'}").path == tmp_path / "x.json"

    class DbStore:          # what a database adapter looks like: no save -> read-only
        def __init__(self, home):
            self.home = home

        def get(self, pid):
            return prof(id=pid) if pid == "db1" else None

        def get_many(self, ids):
            return {i: p for i in ids if (p := self.get(i))}

        def list(self, *, is_bot=None, category=None, limit=1000):
            return [self.get("db1")]

    mod = types.ModuleType("fake_profile_db")
    mod.factory = lambda home: DbStore(home)
    mod.broken = lambda home: object()
    monkeypatch.setitem(sys.modules, "fake_profile_db", mod)
    s = load_store("python:fake_profile_db:factory", home=tmp_path)
    assert s.home == tmp_path and s.get("db1").id == "db1" and s.readonly is True
    with pytest.raises(TypeError):
        load_store("python:fake_profile_db:broken", home=tmp_path)
    with pytest.raises(ValueError):
        load_store("python:nomodule", home=tmp_path)
    with pytest.raises(ValueError):
        load_store("mysql://x", home=tmp_path)


def test_default_home_and_settings_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    assert load_store().path == tmp_path / "profiles.json"
    s = Settings()
    s.rider_name, s.rider_weight_kg, s.ftp_w = "", 500.0, 260      # clamped into range
    p = profile_from_settings(s, "me-123")
    assert p.id == "me-123" and p.name == "Rider" and p.weight_kg == 200 and p.ftp_w == 260
    assert not p.is_bot


def test_protocol_profile_patterns_are_shared():
    # the wire validators use the same id rules as profiles
    from openride.race import protocol
    assert protocol.clean_field_entry({"id": "db:42", "category": "A"})["id"] == "db:42"
    assert protocol.clean_field_entry({"id": "bad id", "category": "A"}) is None
    assert profiles.PROFILE_ID.match("550e8400-e29b-41d4-a716-446655440000")
