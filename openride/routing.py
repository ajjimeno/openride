"""Road routing between two points, for the route builder and the climb library.

The browser never talks to the routing service: it asks the local server, which asks the
service in the settings and keeps every answer on disk, so a leg is fetched once.

Two kinds of service work:

* BRouter (the default, https://brouter.de/brouter, or your own instance): bicycle
  profiles; ``routing_profile`` picks one (``fastbike`` prefers paved roads).
* OSRM's HTTP API, when the URL has ``/route/v1/`` in it (for example
  ``https://routing.openstreetmap.de/routed-bike/route/v1/bike``).

Being polite to free public services: at most one request a second from this computer,
a plain User-Agent with nothing about the rider in it, only the two points of the leg are
sent, and answers are cached for good. "Straight line" needs no service at all.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from .geo import haversine
from .i18n import CodedError

log = logging.getLogger("openride.routing")

DEFAULT_URL = "https://brouter.de/brouter"
DEFAULT_PROFILE = "fastbike"
USER_AGENT = "openride/0.1 (source-available indoor cycling; route builder)"
MIN_INTERVAL_S = 1.0        # at most one request a second to the public service
BUSY_RETRY_S = 3.0          # a busy BRouter server is asked once more after this
TIMEOUT_S = 30
MAX_LEG_KM = 300            # longer legs are refused (public services cap them anyway)
MAX_ANSWER = 8 * 1024 * 1024
CACHE_VERSION = 1

LatLon = tuple[float, float]


class RoutingError(CodedError):
    pass


class BadPoint(RoutingError):
    """The request itself is wrong (not the service): a point off the map, a leg too long."""


def straight(a: LatLon, b: LatLon, step_m: float = 25.0) -> list[LatLon]:
    """A straight line from a to b, with a point every ``step_m`` (so the elevation profile
    and the 3D road follow the terrain between the two clicks)."""
    d = haversine(a[0], a[1], b[0], b[1])
    n = max(1, int(math.ceil(d / step_m)))
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def _round(p: LatLon) -> LatLon:
    return (round(float(p[0]), 6), round(float(p[1]), 6))


def check_point(p) -> LatLon:
    try:
        lat, lon = float(p[0]), float(p[1])
    except (TypeError, ValueError, IndexError, KeyError):
        raise BadPoint("a point is [lat, lon]", "routing_bad_point") from None
    if not (math.isfinite(lat) and math.isfinite(lon) and -85 <= lat <= 85 and -180 <= lon <= 180):
        raise BadPoint("a point is outside the map", "routing_off_map")
    return lat, lon


def brouter_url(base: str, profile: str, a: LatLon, b: LatLon) -> str:
    q = urllib.parse.urlencode({"lonlats": f"{a[1]:.6f},{a[0]:.6f}|{b[1]:.6f},{b[0]:.6f}",
                                "profile": profile or DEFAULT_PROFILE, "alternativeidx": 0, "format": "geojson"},
                               safe=",|")
    return f"{base.rstrip('/')}?{q}"


def osrm_url(base: str, a: LatLon, b: LatLon) -> str:
    return (f"{base.rstrip('/')}/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
            "?overview=full&geometries=geojson")


def is_osrm(base: str) -> bool:
    return "/route/v1/" in base


def parse_answer(body: dict, osrm: bool) -> list[LatLon]:
    """The leg's [(lat, lon)] from a BRouter GeoJSON or an OSRM answer."""
    try:
        if osrm:
            if body.get("code") != "Ok":
                raise RoutingError(body.get("message") or body.get("code") or "no route")
            coords = body["routes"][0]["geometry"]["coordinates"]
        else:
            coords = body["features"][0]["geometry"]["coordinates"]
        pts = [(float(c[1]), float(c[0])) for c in coords]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise RoutingError("the routing service sent an answer openride doesn't understand", "routing_bad_answer") from None
    if len(pts) < 2:
        raise RoutingError("no route between those points", "routing_no_route")
    return pts


def _http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            data = r.read(MAX_ANSWER + 1)
    except urllib.error.HTTPError as e:   # BRouter says why in the body ("position not mapped"...)
        msg = e.read(300).decode("utf-8", "replace").strip().splitlines()
        raise RoutingError(f"the routing service could not route this leg: {msg[0] if msg else e.code}") from None
    except (OSError, ValueError) as e:
        raise RoutingError(f"the routing service is unreachable ({type(e).__name__})", "routing_unreachable") from None
    if len(data) > MAX_ANSWER:
        raise RoutingError("the routing service's answer is too large", "routing_too_large")
    return data


class Router:
    """Legs between two points, by road (cached on disk) or in a straight line."""

    def __init__(self, cache_dir: Path, settings_fn: Callable[[], tuple[str, str]],
                 fetch: Callable[[str], bytes] = _http_get):
        """settings_fn() -> (service URL, profile); "" as the URL means straight lines only."""
        self.dir = cache_dir / "routing"
        self.settings_fn = settings_fn
        self.fetch = fetch
        self._lock = threading.Lock()
        self._last = 0.0
        self.requests = 0       # sent to the service (tests and the log)

    def _key(self, base: str, profile: str, a: LatLon, b: LatLon) -> Path:
        raw = json.dumps([CACHE_VERSION, base.rstrip("/"), profile if not is_osrm(base) else "", a, b])
        return self.dir / f"{hashlib.sha256(raw.encode()).hexdigest()[:40]}.json"

    def leg(self, a, b, mode: str = "road") -> dict:
        """``{"points": [[lat, lon], ...], "distance_m", "mode": "road"|"straight"}``.
        Raises RoutingError when the road can't be routed (the caller may draw a straight line)."""
        a, b = _round(check_point(a)), _round(check_point(b))
        if haversine(a[0], a[1], b[0], b[1]) > MAX_LEG_KM * 1000:
            raise BadPoint(f"legs longer than {MAX_LEG_KM} km can't be routed: add a point in between", "routing_leg_too_long",
                               km=MAX_LEG_KM)
        base, profile = self.settings_fn()
        base = (base or "").strip()
        if mode == "straight" or not base:
            return self._answer(straight(a, b), "straight")
        if not base.startswith(("http://", "https://")):
            raise RoutingError("the routing service URL must start with http:// or https://")
        p = self._key(base, profile, a, b)
        try:
            return self._answer([tuple(x) for x in json.loads(p.read_text(encoding="utf-8"))], "road")
        except (OSError, ValueError, TypeError):
            pass
        osrm = is_osrm(base)
        url = osrm_url(base, a, b) if osrm else brouter_url(base, profile, a, b)
        with self._lock:     # one request at a time, at most one a second
            for attempt in range(2):
                wait = self._last + (MIN_INTERVAL_S if not attempt else BUSY_RETRY_S) - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                try:
                    self.requests += 1
                    data = self.fetch(url)
                    break
                except RoutingError as e:
                    # brouter.de drops requests while it is busy ("thread-priority-watchdog"):
                    # one more try a little later, then give up
                    if attempt or "watchdog" not in str(e):
                        raise
                finally:
                    self._last = time.monotonic()
        try:
            body = json.loads(data)
        except ValueError:
            raise RoutingError("the routing service sent an answer openride doesn't understand", "routing_bad_answer") from None
        pts = parse_answer(body, osrm)
        # the road's ends are where the clicks snapped to: join them to the clicks exactly
        if haversine(*a, *pts[0]) > 0.5:
            pts.insert(0, a)
        if haversine(*b, *pts[-1]) > 0.5:
            pts.append(b)
        pts = [_round(x) for x in pts]
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_text(json.dumps(pts, separators=(",", ":")), encoding="utf-8")
        tmp.replace(p)
        return self._answer(pts, "road")

    @staticmethod
    def _answer(pts, mode: str) -> dict:
        d = sum(haversine(p[0], p[1], q[0], q[1]) for p, q in zip(pts, pts[1:]))
        return {"points": [[p[0], p[1]] for p in pts], "distance_m": round(d, 1), "mode": mode}

    def path(self, points: list, mode: str = "road") -> list[LatLon]:
        """A whole route through ``points`` (start, vias..., end), leg by leg."""
        out: list[LatLon] = []
        for a, b in zip(points, points[1:]):
            leg = self.leg(a, b, mode)["points"]
            out.extend(tuple(p) for p in (leg if not out else leg[1:]))
        return out


def track_gpx(points, name: str = "") -> str:
    """A GPX 1.1 track (no elevation) through ``points`` [(lat, lon), ...]: what the builder
    and the climb library hand to the same import as an uploaded file."""
    from xml.sax.saxutils import escape
    pts = "".join(f'<trkpt lat="{float(p[0]):.7f}" lon="{float(p[1]):.7f}"/>' for p in points)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<gpx version="1.1" creator="openride" xmlns="http://www.topografix.com/GPX/1/1">'
            f"<trk><name>{escape(name)}</name><trkseg>{pts}</trkseg></trk></gpx>")
