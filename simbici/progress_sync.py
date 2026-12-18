"""Private progress archive shared by the local app and the accounts service.

Only a bounded projection of the training index crosses the wire. Never accept
a raw training cache, arbitrary award definitions, coordinates or samples.
"""
from __future__ import annotations

import asyncio
from datetime import date
import hashlib
import json
import re
import time

import aiohttp

from . import account, config, motivation as goals, training
from .route import RouteStore

LIMIT = 8 * 1024 * 1024
REVISION = "X-Simbici-Progress-Revision"
DELTA = "X-Simbici-Progress-Delta"


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def request_body(sent, previous):
    if previous is None:
        return encode(sent)
    known = {identity(r): r for r in previous}
    changed = [r for r in sent["rides"] if known.get(identity(r)) != r]
    return encode(dict(sent, rides=changed))


def response_data(raw, delta, previous, sent):
    data = clean(json.loads(raw))
    if delta:
        if previous is None or data["rides"]:
            raise ValueError
        data["rides"] = union(previous, sent["rides"])
    return data


def day(value):
    d = date.fromisoformat(value)
    if not 1970 <= d.year <= 2200:
        raise ValueError
    return d.isoformat()


def number(value):
    if type(value) not in (int, float) or not 0 <= value <= 1e10:
        raise ValueError
    return value


def label(value, size=160):
    if not isinstance(value, str) or len(value) > size:
        raise ValueError
    return value


def identifier(value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError
    return value


def record(r):
    result = dict(id=identifier(r["id"]), date=day(r["date"]), name=label(r.get("name", "")),
                  route_id=label(r.get("route_id") or ""), workout_done=bool(r.get("workout_done")),
                  workout_id=training.ftp_test_id(r), pacers=None)
    if r.get("recording_id"):
        result["recording_id"] = identifier(r["recording_id"])
    for key in ("seconds", "distance_m", "climbed_m", "tss", "weight_kg", "elapsed_s",
                "finish_m", "avg_power", "np", "ftp"):
        result[key] = number(r.get(key) or 0)
    if 0 < result["weight_kg"] < 1:
        raise ValueError
    curve = r["curve"]
    if not isinstance(curve, list) or len(curve) != len(training.CURVE_DURATIONS):
        raise ValueError
    result["curve"] = [number(v) if v is not None else None for v in curve]
    if r.get("race"):
        race = r["race"]
        result["race"] = {"finished": bool(race.get("finished")), "pos": number(race.get("pos") or 0),
                          "of": number(race.get("of") or 0)}
    if r.get("pacers"):
        result["pacers"] = {"beat": bool(r["pacers"].get("beat"))}
    if r.get("climb"):
        result["climb"] = identifier(r["climb"])
    return result


def targets(value):
    periods = goals.clean_goals(value)
    for period in periods.values():
        if any(not target for target in period.values()):
            raise ValueError
    return {**periods, "since": day(value["since"]) if value.get("since") else None}


def clean(data):
    earned = {k: dict(date=day(v["date"]), ride=identifier(v["ride"]))
              for k, v in data["earned"].items() if k in goals.BY_ID}
    ftp = [dict(date=day(c["date"]), at=number(c["at"]), to=number(c["to"]),
                method=label(c.get("method") or ""), **{"from": number(c["from"])})
           for c in data["ftp"]]
    return dict(earned=earned, goals=targets(data["goals"]), best=int(number(data.get("best", 0))),
                ftp=ftp, rides=[record(r) for r in data["rides"]])


def combine(old, new):
    # Keep the first date even after its source ride has expired or been deleted.
    for key, item in new.items():
        if key not in old or old[key]["date"] > item["date"]:
            old[key] = item


def changes(old, new):
    by_time = {c["at"]: c for c in new}
    by_time.update({c["at"]: c for c in old})
    return sorted(by_time.values(), key=lambda c: c["at"])


def evaluate(data, today):
    climbs = {r["route_id"]: (r["climb"], 0) for r in data["rides"] if r.get("climb")}
    return goals.evaluate(data["rides"], data["goals"], climbs, today)


class GoalConflict(Exception):
    """The same target changed on both devices since their common baseline."""


def merge_goals(remote, local, base):
    if base is None:
        return remote
    base = targets(base)
    merged = {"week": {}, "month": {}}
    for period, values in merged.items():
        for key in goals.GOAL_METRICS:
            before = base[period].get(key)
            here, there = local[period].get(key), remote[period].get(key)
            if here != before and there != before and here != there:
                raise GoalConflict(remote)
            target = there if here == before else here
            if target is not None:
                values[key] = target
    dates = [g["since"] for g in (remote, local) if g.get("since")]
    merged["since"] = min(dates, default=None) if any(merged.values()) else None
    return merged


def identity(ride):
    if ride.get("recording_id"):
        return "uuid", ride["recording_id"]
    # Old recordings have only local wall-clock IDs. Include stable ride
    # measurements to distinguish different efforts started in the same second.
    return ("legacy", ride["id"], ride.get("route_id"), ride.get("seconds"),
            ride.get("distance_m"), ride.get("elapsed_s"), tuple(ride.get("curve") or ()))


def union(previous, incoming):
    rides = {identity(r): r for r in previous}
    for r in incoming:
        rides[identity(r)] = r
    return sorted(rides.values(), key=lambda r: (r["date"], r["id"], r.get("recording_id", "")))


def merge(old, incoming, today):
    data = clean(incoming)
    if old:
        data["goals"] = merge_goals(old["goals"], data["goals"], incoming.get("base"))
        combine(data["earned"], old["earned"])
        data["best"] = max(old["best"], data["best"])
        data["ftp"] = changes(old["ftp"], data["ftp"])
    data["rides"] = union((old or {}).get("rides", []), data["rides"])
    ev = evaluate(data, today)
    combine(data["earned"], ev["earned"])
    data["best"] = max(data["best"], ev["goal_streak"]["best"])
    return data


def snapshot(base, active):
    m = goals.Motivation()
    climbs = goals.climb_routes()
    local = [r for r in training.TrainingIndex().update() if r["id"] != active]
    # Evaluate local-time rules here without sharing exact start times.
    ev = goals.evaluate(local, m.data["goals"], climbs, date.today())
    combine(m.data["earned"], ev["earned"])
    routes = RouteStore(config.routes_dir())
    lengths = {}
    rides = []
    for r in local:
        item = record(r)
        rid = item["route_id"]
        if r.get("legacy_course") and rid:
            # Older free rides lack a finish marker. Only count a match to
            # the original route length, never a partial or open-ended loop.
            if rid not in lengths:
                try:
                    course = routes.get(rid)
                    lengths[rid] = 0 if course.get("loop") else number(course["distance_m"])
                except (KeyError, OSError, TypeError, ValueError, AttributeError):
                    lengths[rid] = 0
            end = lengths[rid] * (2 if r.get("out_and_back") else 1)
            if abs(item["distance_m"] - end) <= .5:
                item["finish_m"] = end
        climb = climbs.get(rid)
        if climb and item["distance_m"] >= goals.CLIMB_DONE * climb[1]:
            item["climb"] = climb[0]
        rides.append(item)
    data = clean(dict(earned=m.data["earned"], goals=m.data["goals"], rides=rides,
                      best=m.data.get("streak", {}).get("best", 0), ftp=training.FtpHistory().changes))
    data["base"] = base
    return data


def restore(data, sent):
    m = goals.Motivation()
    combine(m.data["earned"], data["earned"])
    if m.data["goals"] == sent["goals"]:
        m.data["goals"] = data["goals"]
    streak = m.data.setdefault("streak", {})
    streak["best"] = max(streak.get("best", 0), data["best"])
    if m.data != goals.Motivation().data:
        m.save()
    hist = training.FtpHistory()
    merged = changes(hist.changes, data["ftp"])
    if merged != hist.changes:
        hist.changes = merged
        hist.save()


class ProgressSync:
    def __init__(self, core):
        self.core = core
        self.queue = core.ride_uploads
        self.wake = asyncio.Event()
        self.cache = None

    def owns_home(self, claim=False):
        """A shared local history belongs to one service and rider, across sign-outs."""
        acc = self.queue.connection()
        if not acc:
            return False
        owner = hashlib.sha256(json.dumps([acc["url"], acc["id"]]).encode()).hexdigest()
        path = config.home() / "progress-owner"
        try:
            if claim:
                try:
                    with path.open("x", encoding="utf-8") as f:
                        f.write(owner)
                except FileExistsError:
                    pass
            return path.read_text(encoding="utf-8") == owner
        except FileNotFoundError:
            return not claim
        except OSError:
            return False

    def enabled(self):
        acc = self.queue.connection()
        return bool(acc and acc.get("progress_allowed") and self.queue.state.get("progress")
                    and self.core.motivation.on and self.owns_home(claim=True))

    def configure(self, enabled):
        if type(enabled) is not bool:
            raise ValueError
        if enabled and (not (self.queue.connection() or {}).get("progress_allowed") or not self.core.motivation.on):
            raise ValueError
        if enabled and not self.owns_home(claim=True):
            raise ValueError
        self.queue.state.update(progress=enabled, progress_status="queued" if enabled else "")
        self.queue.persist()
        if not enabled:
            self.cache = None
        self.wake.set()

    def resolve(self, choice, expected):
        state = self.queue.state
        conflict = state.get("goal_conflict")
        if not self.enabled() or not conflict or conflict != expected or choice not in ("here", "online"):
            raise ValueError
        base = targets(state["goal_base"])
        # For disputed metrics only, mark the rejected value as the baseline.
        # A subsequent change on either side is still checked by the next sync.
        for period, metrics in conflict.items():
            for metric, pair in metrics.items():
                target = pair["online" if choice == "here" else "here"]
                if target is None:
                    base[period].pop(metric, None)
                else:
                    base[period][metric] = target
        state["goal_base"] = base
        state.pop("goal_conflict")
        self.configure(True)

    def index(self):
        if self.cache and self.enabled() and self.cache[0] is self.queue.state:
            return self
        return None

    def update(self):
        return union(self.cache[1] if self.cache else [], training.TrainingIndex().update())

    async def sync(self):
        state = self.queue.state
        acc = self.queue.connection()
        active = self.core.session
        aid = active.activity_id if active and active.state != "finished" else None
        async with self.core.motivation.lock, self.core.training.lock:
            sent = await asyncio.to_thread(snapshot, state.get("goal_base"), aid)
        if not self.enabled() or state is not self.queue.state:
            return
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + acc["activity_token"]}
        previous = None
        if self.cache and self.cache[0] is state and self.cache[2]:
            previous = self.cache[1]
            headers[REVISION] = self.cache[2]
        body = await asyncio.to_thread(request_body, sent, previous)
        if len(body) > LIMIT:
            state["progress_status"] = "limit"
            return
        if not self.enabled() or state is not self.queue.state:
            return
        async with aiohttp.ClientSession(timeout=account.TIMEOUT) as http:
            async with http.post(acc["url"] + "/api/progress", data=body, allow_redirects=False,
                                 headers=headers) as res:
                if res.status == 412:
                    # The archive was reset. Never reuse a baseline from before the reset.
                    self.cache = None
                    state["progress_status"] = "retry"
                    return
                if res.status == 409:
                    remote = targets((await res.json())["goals"])
                    if state is self.queue.state and self.enabled():
                        conflict = {}
                        for period in ("week", "month"):
                            for key in goals.GOAL_METRICS:
                                before = sent["base"][period].get(key)
                                here = sent["goals"][period].get(key)
                                there = remote[period].get(key)
                                if here != before and there != before and here != there:
                                    conflict.setdefault(period, {})[key] = dict(here=here, online=there)
                        state.update(progress_status="goalConflict", goal_conflict=conflict)
                        self.queue.persist()
                    return
                if res.status != 200:
                    state["progress_status"] = {401: "revoked", 403: "revoked", 413: "limit"}.get(res.status, "retry")
                    return
                revision = res.headers.get(REVISION, "")
                if not re.fullmatch("[a-f0-9]{64}", revision):
                    revision = ""
                delta = res.headers.get(DELTA) == "1"
                raw = bytearray()
                async for chunk in res.content.iter_chunked(65536):
                    raw.extend(chunk)
                    if len(raw) > LIMIT:
                        raise ValueError
        data = await asyncio.to_thread(response_data, raw, delta, previous, sent)
        async with self.core.motivation.lock, self.core.training.lock:
            if not self.enabled() or state is not self.queue.state:
                return
            await asyncio.to_thread(restore, data, sent)
            self.cache = state, data["rides"], revision
            state.pop("goal_conflict", None)
            state.update(goal_base=data["goals"], progress_status="synced", progress_last=time.time())
            self.queue.persist()

    async def run(self):
        while True:
            self.wake.clear()
            state = None
            delay = 600
            try:
                if self.enabled():
                    state = self.queue.state
                    state.pop("progress_retry", None)
                    state["progress_status"] = "sending"
                    await self.sync()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, TypeError,
                    AttributeError, KeyError, OverflowError, RecursionError):
                if state is self.queue.state and state.get("progress"):
                    state["progress_status"] = "retry"
            if state is self.queue.state and state.get("progress_status") == "retry":
                delay = 60
                state["progress_retry"] = time.time() + delay
            try:
                await asyncio.wait_for(self.wake.wait(), delay)
            except asyncio.TimeoutError:
                pass
