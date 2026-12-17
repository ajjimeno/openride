"""W′ balance and the live training numbers (simbici/effort.py), and how a ride carries them."""
import json
import random

import pytest

from simbici import effort
from simbici.ble.devices import DeviceManager
from simbici.config import Settings, SettingsError
from simbici.effort import Effort, WBal
from simbici.route import Route, build_route
from simbici.session import RideSession, normalized_power
from test_core import GPX


def ride(w, power, seconds):
    for _ in range(int(seconds)):
        w.step(power, 1.0)


def test_above_cp_drains_one_joule_per_watt_second():
    w = WBal(250, 20000)
    ride(w, 350, 60)                      # 100 W over CP for a minute
    assert w.w == pytest.approx(14000)
    assert w.state()["pct"] == 70
    assert w.time_to_empty() == pytest.approx(140)     # 14 kJ left at 100 W over
    ride(w, 250, 10)                      # at CP: nothing spent, nothing back
    assert w.w == pytest.approx(14000)
    assert w.time_to_empty() is None


def test_recovery_is_fast_when_empty_and_never_overfills():
    w = WBal(250, 20000)
    ride(w, 450, 100)                     # 200 W over for 100 s: empty
    assert w.w == pytest.approx(0)
    ride(w, 125, 1)                       # 125 W under CP, all of W′ missing: 125 J back
    assert w.w == pytest.approx(125)
    ride(w, 0, 3600)
    assert w.w <= 20000 and w.w > 19990
    assert w.min == pytest.approx(0) and w.summary()["min_pct"] == 0


def test_matches_one_long_effort_is_one_match():
    w = WBal(250, 20000)
    ride(w, 450, 90)                      # 18 kJ in one go
    assert w.matches == 1
    ride(w, 100, 120)                     # recover well past a tenth of W′
    ride(w, 450, 30)                      # 6 kJ: more than a quarter of W′
    assert w.matches == 2
    ride(w, 260, 5)                       # a short dig of 50 J: not a match
    assert w.matches == 2
    assert w.below_s > 0                  # the first effort went under a quarter


def test_effort_np_matches_the_ride_summary():
    rnd = random.Random(4)
    powers = [rnd.choice([120, 180, 250, 400, 0]) for _ in range(900)]
    e = Effort(250)
    for p in powers:
        e.add(p)
    st = e.state()
    assert st["np"] == round(normalized_power(powers))
    np_ = normalized_power(powers)
    assert st["tss"] == pytest.approx(len(powers) * np_ * (np_ / 250) / (250 * 3600) * 100, abs=0.06)
    assert st["vi"] == pytest.approx(np_ / (sum(powers) / len(powers)), abs=0.006)
    assert "ef" not in st and "decoupling_pct" not in st     # no heart rate


def test_short_rides_and_decoupling():
    e = Effort(200)
    for _ in range(10):
        e.add(150, 120)
    assert e.state()["np"] == 150                            # under 30 s: the average
    assert "decoupling_pct" not in e.state()                 # too short to say
    e = Effort(200)
    for i in range(1800):                                     # same power, HR creeping up 10 bpm
        e.add(180, 130 if i < 900 else 140)
    st = e.state()
    assert st["decoupling_pct"] == pytest.approx((140 / 130 - 1) * 100, abs=0.05)
    assert st["ef"] == pytest.approx(180 / 135, abs=0.01)


def test_settings():
    s = Settings()
    assert effort.cp_and_w_prime(s) == (200.0, 20000.0)      # CP 0: FTP
    s.update({"cp_w": 260, "w_prime_kj": 18.5}, strict=True)
    assert effort.cp_and_w_prime(s) == (260.0, 18500.0)
    for bad in ({"w_prime_kj": 2}, {"w_prime_kj": 80}, {"cp_w": -5}, {"cp_w": 10}):
        with pytest.raises(SettingsError):
            s.update(bad, strict=True)
    assert s.cp_w == 260 and s.w_prime_kj == 18.5
    s.update({"cp_w": 0}, strict=True)
    assert s.cp_w == 0


def test_a_ride_carries_wbal(tmp_path):
    devices = DeviceManager()
    for key, value in (("trainer_power", 300), ("trainer_cadence", 90), ("hr", 150)):
        devices.metrics.set(key, value)
    st = Settings(ftp_w=250, w_prime_kj=10)
    s = RideSession(Route(build_route(GPX)), st, devices, tmp_path)
    s.state = "riding"
    for _ in range(40 * 4):                 # 40 s at 50 W over CP
        s.tick(0.25)
    snap = s.snapshot()
    assert snap["wbal"]["cp"] == 250 and snap["wbal"]["w_prime_j"] == 10000
    assert snap["wbal"]["j"] == pytest.approx(8000, abs=60)
    assert snap["wbal"]["empty_in_s"] == pytest.approx(160, abs=2)
    assert snap["effort"]["np"] == 300 and snap["effort"]["if"] == 1.2
    doc = json.loads((tmp_path / f"{s.save()}.json").read_text(encoding="utf-8"))
    assert doc["samples"][-1]["wbal"] == pytest.approx(8000, abs=60)
    sm = doc["summary"]
    assert sm["wbal"]["matches"] == 0 and sm["wbal"]["min_j"] == pytest.approx(8000, abs=60)
    assert sm["vi"] == 1.0 and sm["ef"] == 2.0
