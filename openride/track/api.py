"""Track mode over HTTP and the websocket (wired into server.py with a few lines).

  GET /api/track             the velodrome, the events, the gears, your settings and bests
  PUT /api/track/settings    the track bike (CdA, Crr, inertia, weight)
  ws {"cmd": "start_track", "event": "kilo", "options": {...}, "gear": [62, 14], "derny": {...},
       "workout_id": "...", "erg": true}   (a workout: free rides; the derny's is in "derny")
       bunch races: "event": "points", "options": {"bots": 12, "strength": 95, "laps": 40, ...}
  ws {"cmd": "track", "op": "lane", "delta": 0.5} | {"cmd": "track", "op": "attack"}
"""
from __future__ import annotations

import asyncio
import logging

from aiohttp import web

from .. import config
from . import derny as dernies
from . import events as track_events
from . import gearing, power_pace, races, records
from .gearing import DEFAULT_GEARS, Gear
from .session import DEFAULTS, RANGES, TrackSession, clean_settings
from .velodrome import standard
from ..workout import Workout, WorkoutError

log = logging.getLogger("openride.track")


def _gear(v, default: Gear) -> Gear:
    """[chainring, sprocket] from untrusted input, else `default`."""
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        return default
    return Gear.clean(v[0], v[1], default=default)


def stored(settings) -> dict:
    """The "track" block of settings.json: the bike, and the last gear and options per event."""
    raw = getattr(settings, "track", None)
    raw = raw if isinstance(raw, dict) else {}
    gears = raw.get("gears") if isinstance(raw.get("gears"), dict) else {}
    options = raw.get("options") if isinstance(raw.get("options"), dict) else {}
    return {"bike": clean_settings(raw.get("bike")),
            "gears": {k: _gear(gears.get(k), g).info() for k, g in DEFAULT_GEARS.items()},
            "options": {k: v for k, v in options.items() if k in track_events.EVENT_IDS and isinstance(v, dict)},
            "event": raw.get("event") if raw.get("event") in track_events.EVENT_IDS else "kilo"}


def _remember(settings, event: str, gear: Gear, options: dict) -> None:
    raw = dict(settings.track) if isinstance(getattr(settings, "track", None), dict) else {}
    raw["gears"] = {**(raw.get("gears") if isinstance(raw.get("gears"), dict) else {}),
                    event: [gear.chainring, gear.sprocket]}
    raw["options"] = {**(raw.get("options") if isinstance(raw.get("options"), dict) else {}), event: options}
    raw["event"] = event
    settings.track = raw
    try:
        settings.save()
    except OSError:
        log.warning("could not save the track choices", exc_info=True)


class TrackApi:
    def __init__(self, core):
        self.core = core

    async def info(self, request):
        s = self.core.settings
        pbs = await asyncio.to_thread(records.personal_bests, config.activities_dir())
        stats = await asyncio.to_thread(records.race_stats, config.activities_dir())
        return web.json_response({
            "geometry": standard().sample(), "events": list(track_events.EVENT_IDS),
            "windups": list(track_events.WINDUPS), "hour_minutes": list(track_events.HOUR_MINUTES),
            "countdown_s": track_events.COUNTDOWN_S, "gears": gearing.table(),
            "session_minutes": list(track_events.SESSION_MINUTES), "ftp_w": s.ftp_w,
            "zone2_pct": round(power_pace.zone2_fraction(s) * 100, 1),
            "bike_defaults": DEFAULTS, "bike_ranges": RANGES, "derny_defaults": dernies.DernyPlan().__dict__,
            "settings": stored(s), "pbs": pbs, "race_stats": stats,
            "races": {"ids": list(races.RACE_IDS), "bots": list(races.BOT_COUNTS), "strength": list(races.STRENGTHS),
                      "laps": races.LAP_CHOICES, "defaults": {k: races.RaceSpec.clean(k, {"seed": 0}).options()
                                                               for k in races.RACE_IDS}}})

    async def put_settings(self, request):
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return web.json_response({"error": "settings must be a JSON object"}, status=400)
        s = self.core.settings
        raw = dict(s.track) if isinstance(getattr(s, "track", None), dict) else {}
        raw["bike"] = clean_settings({**clean_settings(raw.get("bike")), **data})
        s.track = raw
        s.save()
        return web.json_response(stored(s))


def add_routes(router, core) -> TrackApi:
    t = TrackApi(core)
    router.add_get("/api/track", t.info)
    router.add_put("/api/track/settings", t.put_settings)
    return t


def make_session(core, c: dict) -> TrackSession:
    """A track ride from the websocket's start_track command (untrusted: cleaned here)."""
    event_id = str(c.get("event") or "")
    if event_id not in track_events.EVENT_IDS:
        raise ValueError(f"unknown track event {event_id!r}")
    options = c.get("options") if isinstance(c.get("options"), dict) else {}
    spec = track_events.make(event_id, options)
    gear = _gear(c.get("gear"), DEFAULT_GEARS[event_id])
    plan = dernies.DernyPlan.clean(c.get("derny")) if event_id == "derny" else None
    s = core.settings
    # a workout: on a free ride (ERG or by feel), or setting the derny's pace
    wid = plan.workout_id if plan is not None and plan.target == "workout" else (
        c.get("workout_id") if event_id == "free" else None)
    workout = None
    if wid:
        try:
            workout = Workout(core.get_workout(str(wid)))
        except (KeyError, OSError, ValueError, WorkoutError) as e:
            raise ValueError(f"unknown workout {wid!r}") from e
    acts = config.activities_dir()
    pb = records.best_for(acts, spec.key) if spec.timed and c.get("vs_pb", True) else None
    session = TrackSession(s, core.devices, acts, spec, gear, stored(s)["bike"], derny_plan=plan, pb=pb,
                           workout=workout, erg=c.get("erg", True) is not False)
    kept = dict(spec.options)
    kept.pop("seed", None)               # a new draw next time
    if plan is not None:
        kept = plan.__dict__.copy()
    kept["vs_pb"] = bool(c.get("vs_pb", True))
    if event_id == "free":
        kept["workout_id"] = str(wid or "")
        kept["erg"] = c.get("erg", True) is not False
    _remember(s, event_id, gear, kept)
    return session


async def start(core, c: dict) -> dict:
    """The start_track websocket command: a new ride on the track."""
    if getattr(core, "backup", None) is not None and core.backup.restoring:
        return {"type": "error", "message": "A restore is running: try again in a moment"}
    s = core.session
    if s and s.race_event_id:
        await core.leave_race()
    elif s and s.state != "finished":
        await s.stop()
    elif core.race_ctl is not None and core.race_ctl.joined:
        await core.race_ctl.leave()
    try:
        session = await asyncio.to_thread(make_session, core, c)
    except ValueError as e:
        return {"type": "error", "message": str(e)}
    core.session = session
    snap = session.track_state()
    return {"type": "session", "route_id": session.route.id, "track": snap,
            "route": session.route.data}


def command(session, c: dict):
    """In-ride track commands: move up or down the track, attack off the derny."""
    if not isinstance(session, TrackSession):
        return None
    op = c.get("op")
    if op == "lane":
        try:
            if "lane" in c:
                session.set_lane(lane=float(c["lane"]))
            else:
                session.set_lane(delta=float(c.get("delta", 0)))
        except (TypeError, ValueError):
            return None
    elif op == "attack":
        ok = session.attack()
        return {"type": "track", "op": "attack", "ok": ok}
    return None
