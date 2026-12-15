"""Competitions: events, categories, bots, a central race server, live leaderboards.

Modules (docs/racing.md is the contract between them):

- profiles: RiderProfile and the pluggable ProfileStore (JSON file now, a database later)
- events:   Event / Category / TimingPoint / Entrant, validation, EventStore
- protocol: wire constants and validators for everything sent over the network
- bots:     computer riders (who they are, how hard they pedal)
- engine:   the race simulation (pure: positions, drafting, timing, scoring, results)
- hub:      the race server (central `openride race-server`, or in-process)
- client:   this openride talking to a race server
"""
from __future__ import annotations

from .events import Category, Entrant, Event, EventError, EventStore, TimingPoint, default_categories
from .profiles import (JsonProfileStore, ProfileError, ProfileStore, ReadOnlyStore, RiderProfile,
                       category_for, load_store)

__all__ = ["Category", "Entrant", "Event", "EventError", "EventStore", "TimingPoint", "default_categories",
           "JsonProfileStore", "ProfileError", "ProfileStore", "ReadOnlyStore", "RiderProfile",
           "category_for", "load_store"]
