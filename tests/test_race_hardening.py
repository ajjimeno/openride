"""Race server hardening: each test pins one abuse or consistency defect that was fixed
(category bypass, late-join teleport, relay memory, implausible speed, event-list caching,
subscriber limits, race surfaces, accounts hellos, results after a disqualification)."""
import asyncio
import json

import pytest

from openride.race.hub import RaceError, RaceHub
from openride.race.policy import Policy
from openride.race.profiles import JsonProfileStore

from test_race_access import ANN, BOB, ORG, err, prof
from test_race_access import hub  # noqa: F401  (fixture)
from test_race_hub import NOW, body


# --------------------------------------------------------------- categories --
def test_profile_category_cannot_bypass_enforcement(hub):
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]
    strong = prof("x", ftp=350, weight=70)                         # 5 W/kg: an A rider
    status, msg = err(hub.signup, eid, {**strong, "category": "D"}, "D", identity=BOB)
    assert status == 400 and "A" in msg
    out = hub.signup(eid, {**strong, "category": "D"}, "A", identity=BOB)
    assert out["entry"]["category"] == "A" and out["allowed_categories"] == ["A"]


# ----------------------------------------------------------- late-join teleport --
def test_late_first_report_starts_at_the_line():
    from openride.race import protocol as P
    from test_race_engine import engine, rider, road
    eng = engine(road(20000), real=[(rider("me", ftp=250, weight=75.0), None)], drafting=False,
                 bots_per_category=3)
    while eng.t < 290:
        eng.tick(0.5)
    st = P.clean_rider_state({"state": "riding", "distance": 1e6, "speed_kmh": 35, "power": 200})
    assert eng.update_real("me", st)
    me = next(r for r in eng.racers if r.e.id == "me")
    assert me.dist < 400                               # not the ~5.5 km of 290 s at the ceiling
    leader = max(r.dist for r in eng.racers if r.bot)
    assert leader > 2000
