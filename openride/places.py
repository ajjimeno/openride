"""Where a route is: the country and region (state, province...) of its start.

Looked up once per route from OpenStreetMap's Nominatim and stored in the route as
``"place": {"country": "Australia", "region": "Victoria"}``, so the route list can be
grouped by area. Only the start, rounded to about a kilometre, is sent. A route in the
middle of nowhere gets an empty place; a failed lookup (offline) leaves the route without
one and is tried again later.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from typing import Optional

log = logging.getLogger("openride.places")

NOMINATIM = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "openride/0.1 (source-available indoor cycling; route areas)"
MIN_INTERVAL_S = 1.1        # Nominatim's usage policy: at most one request a second
RETRY_FAILED_S = 600        # after a failed lookup, try again this much later
OTHER = "Other"             # heading for routes with no known country

_lock = threading.Lock()
_last_request = 0.0
_failed_at = 0.0


def _request(lat: float, lon: float) -> dict:
    """One reverse-geocoding request, at state level and in English (so groups have one name)."""
    q = urllib.parse.urlencode({"format": "jsonv2", "lat": f"{lat:.2f}", "lon": f"{lon:.2f}",
                                "zoom": 5, "accept-language": "en"})
    req = urllib.request.Request(f"{NOMINATIM}?{q}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def parse(body: dict) -> dict:
    """Nominatim's answer as ``{"country", "region"}`` (empty strings when there is none)."""
    a = body.get("address") if isinstance(body, dict) else None
    if not isinstance(a, dict):
        return {"country": "", "region": ""}
    region = next((a[k] for k in ("state", "region", "province", "state_district", "county")
                   if isinstance(a.get(k), str) and a[k].strip()), "")
    country = a.get("country") if isinstance(a.get("country"), str) else ""
    return {"country": country.strip()[:80], "region": region.strip()[:80]}


def lookup(lat: float, lon: float) -> Optional[dict]:
    """The place at a point, or None when it can't be looked up right now."""
    global _last_request, _failed_at
    with _lock:
        if time.monotonic() - _failed_at < RETRY_FAILED_S and _failed_at:
            return None
        wait = _last_request + MIN_INTERVAL_S - time.monotonic()
        if wait > 0 and _last_request:
            time.sleep(wait)
        try:
            body = _request(lat, lon)
            _failed_at = 0.0
        except Exception as e:     # offline, busy, or an HTML error page
            log.info("place lookup failed: %s", e)
            _failed_at = time.monotonic()
            return None
        finally:
            _last_request = time.monotonic()
    return parse(body)


def tag(route: dict) -> bool:
    """Add ``place`` to a route that has none. True if the route was changed."""
    if isinstance(route.get("place"), dict) or not route.get("points"):
        return False
    lat, lon = route["points"][0][:2]
    place = lookup(lat, lon)
    if place is None:
        return False
    route["place"] = place
    return True


def tag_all(store) -> int:
    """Look up every stored route that has no place yet. Returns how many were tagged."""
    n = 0
    for meta in store.list():
        if meta.get("located"):
            continue
        try:
            route = store.get(meta["id"])
        except KeyError:
            continue
        if not tag(route):
            if isinstance(route.get("place"), dict):
                continue
            break                  # offline: no point trying the rest now
        store.save(route, keep_time=True)
        n += 1
    return n


def grouped(routes: list[dict]) -> list[tuple[str, list[dict]]]:
    """Routes by country, countries in alphabetical order, the unknown ones last."""
    groups: dict[str, list[dict]] = {}
    for r in routes:
        groups.setdefault(r.get("country") or OTHER, []).append(r)
    return sorted(groups.items(), key=lambda kv: (kv[0] == OTHER, kv[0].lower()))
