"""Group rides on the local network.

One openride is the host (started with ``openride serve --lan``): it keeps the list of riders.
Every other rider runs openride on their own computer, with their own trainer, and joins the
host with its address and group code. Each openride sends where its rider is a few times a second and
gets everyone back; riders on the same route then see each other on the road. Only positions
and the numbers on the rider list are shared: no rides, settings or devices.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from typing import Callable, Optional

import aiohttp

log = logging.getLogger("openride.group")

SEND_EVERY = 0.5     # seconds between position updates
STALE_S = 10.0       # a rider not heard from for this long has left
CODE_HEADER = "X-Openride-Group"   # the group code: opens only the group socket and routes

_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_STATES = {"menu", "ready", "riding", "paused", "finished"}


def clean(r: dict) -> Optional[dict]:
    """Validate one rider's state as received from the network (never trust it as is)."""
    if not isinstance(r, dict) or not _ID.match(str(r.get("id", ""))):
        return None

    def num(k, lo, hi, nd=1):
        try:
            v = float(r.get(k) or 0)
        except (TypeError, ValueError):
            return 0
        if v != v:   # NaN
            return 0
        return round(min(hi, max(lo, v)), nd)

    route = str(r.get("route_id") or "")
    return {
        "id": str(r["id"]),
        "name": (str(r.get("name") or "").strip() or "Rider")[:24],
        "route_id": route if re.fullmatch(r"[a-f0-9]{6,32}", route) else None,
        "route_name": str(r.get("route_name") or "")[:80],
        "out_and_back": bool(r.get("out_and_back")),
        "state": r.get("state") if r.get("state") in _STATES else "menu",
        "distance": num("distance", 0, 1e6),
        "speed_kmh": num("speed_kmh", 0, 150),
        "power": int(num("power", 0, 3000, 0)),
        "wkg": num("wkg", 0, 40, 2),
        "elapsed": num("elapsed", 0, 1e6, 0),
        "age": num("age", 0, 30, 2),    # seconds since the host heard from this rider
    }


def draft_saving(gaps: list[float]) -> float:
    """Fraction of air drag saved by riding behind others, from the gaps (m) to the riders
    ahead. About 30% on a wheel, a fifth at 3 m, nearly nothing past 15 m (wind-tunnel and
    track measurements); a second rider ahead adds a little more, as in a paceline."""
    s = sorted(0.31 * math.exp(-(g - 0.5) / 4.5) for g in gaps if 0.2 < g < 15.0)
    if not s:
        return 0.0
    return min(0.45, s[-1] + (0.15 * s[-2] if len(s) > 1 else 0.0))


def extrapolate(r: dict, extra: float = 0.0) -> dict:
    """Where a rider is now, from where they were `age + extra` seconds ago."""
    if r.get("state") != "riding":
        return r
    return {**r, "distance": round(r["distance"] + r["speed_kmh"] / 3.6 * (r.get("age", 0) + extra), 1)}


class GroupHub:
    """The host's list of riders (the host's own rider included)."""

    def __init__(self, own_id: str = ""):
        self.own_id = own_id
        self._riders: dict[str, tuple[float, dict]] = {}
        self._owner: dict[str, object] = {}    # rider id -> the connection speaking for it

    def update(self, rider: dict) -> None:
        r = clean(rider)
        if r:
            self._riders[r["id"]] = (time.monotonic(), r)

    def remove(self, rid: str) -> None:
        self._riders.pop(rid, None)
        self._owner.pop(rid, None)

    def riders(self) -> list[dict]:
        now = time.monotonic()
        for rid in [k for k, (t, _) in self._riders.items() if now - t > STALE_S]:
            del self._riders[rid]
        return [{**r, "age": round(now - t, 2)} for t, r in self._riders.values()]

    async def serve(self, ws) -> None:
        """One joined openride, on the host's /api/group/ws socket."""
        ids: set[str] = set()

        async def pump():
            while not ws.closed:
                await ws.send_str(json.dumps({"type": "riders", "riders": self.riders()}))
                await asyncio.sleep(SEND_EVERY)

        task = asyncio.get_running_loop().create_task(pump())
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") == "state":
                    r = clean(d.get("rider"))
                    # one connection speaks for one rider, never for the host's own
                    if r and (not ids or r["id"] in ids) and r["id"] != self.own_id:
                        ids.add(r["id"])
                        self._owner[r["id"]] = ws    # a reconnect takes over from its old socket
                        self.update(r)
        finally:
            task.cancel()
            for rid in ids:
                if self._owner.get(rid) is ws:
                    self.remove(rid)


def host_url(address: str) -> str:
    """'192.168.1.20', '192.168.1.20:8765' or a full URL -> 'http://192.168.1.20:8765'."""
    a = address.strip().rstrip("/")
    if not re.match(r"^https?://", a):
        a = "http://" + a
    if not re.search(r":\d+$", a.split("://", 1)[1]):
        a += ":8765"
    return a


class GroupLink:
    """This openride joined to a host: send our rider, receive everyone."""

    def __init__(self, address: str, code: str, me: Callable[[], dict]):
        self.base = host_url(address)
        self.code = code
        self.me = me
        self.status = "connecting"     # connecting | connected | bad_code | unreachable
        self.error = ""
        self.riders: list[dict] = []
        self._heard = 0.0
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    def current(self) -> list[dict]:
        """The riders as the host last told us, moved on to where they should be by now."""
        since = time.monotonic() - self._heard
        return [extrapolate(r, since) for r in self.riders] if since < STALE_S else []

    async def _run(self) -> None:
        while True:
            try:
                async with aiohttp.ClientSession(headers={CODE_HEADER: self.code}) as http:
                    async with http.ws_connect(self.base + "/api/group/ws", heartbeat=30,
                                               timeout=aiohttp.ClientWSTimeout(ws_close=5)) as ws:
                        self.status, self.error = "connected", ""
                        log.info("joined the group ride at %s", self.base)
                        sender = asyncio.get_running_loop().create_task(self._send(ws))
                        try:
                            async for msg in ws:
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    continue
                                d = json.loads(msg.data)
                                if d.get("type") == "riders":
                                    self.riders = [r for r in map(clean, d.get("riders") or []) if r]
                                    self._heard = time.monotonic()
                        finally:
                            sender.cancel()
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as e:
                if e.status in (401, 403):
                    self.status = "bad_code"
                    self.error = ("Wrong group code" if e.status == 401 else
                                  "The host must be started with `openride serve --lan`")
                    log.warning("group ride: %s", self.error)
                    return
                self.status, self.error = "unreachable", f"host answered {e.status}"
            except Exception as e:
                self.status, self.error = "unreachable", str(e) or type(e).__name__
            self.riders = []
            await asyncio.sleep(3)
            self.status = "connecting"

    async def _send(self, ws) -> None:
        while not ws.closed:
            try:
                await ws.send_str(json.dumps({"type": "state", "rider": self.me()}))
            except Exception:
                return
            await asyncio.sleep(SEND_EVERY)

    async def fetch_route(self, rid: str) -> dict:
        """Copy one of the host's routes (so every rider rides the same road)."""
        if not re.fullmatch(r"[a-f0-9]{6,32}", rid):
            raise KeyError(rid)
        async with aiohttp.ClientSession(headers={CODE_HEADER: self.code}) as http:
            async with http.get(f"{self.base}/api/routes/{rid}", timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status != 200:
                    raise KeyError(rid)
                data = await r.json()
        data.pop("climbs", None)
        if data.get("id") != rid or not isinstance(data.get("points"), list):
            raise KeyError(rid)
        return data
