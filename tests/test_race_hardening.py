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
