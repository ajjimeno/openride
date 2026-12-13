"""Check the famous-climb library (openride/climbs.json) against the road.

  python scripts/check_climbs.py [--cache DIR] [--only ID ...] [--tolerance 0.15]

Every climb is routed from its start to its summit with the routing service (BRouter by
default, one request a second, cached in --cache), then given terrain elevation the way a
saved route is. A climb whose routed length is more than --tolerance (15 %) off its
published length, or whose climbing is more than 25 % off (climbs of 3 km or more: the
terrain smoothing flattens short walls), is listed as a mismatch: its start or end is
probably on the wrong road. Exits 1 when there is any.

It contacts the routing service and the elevation tile server: it is a maintenance tool,
not part of the tests (tests/test_climbs.py checks the file itself, offline).
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openride import climbs as library  # noqa: E402
from openride import config  # noqa: E402
from openride.route import build_route  # noqa: E402
from openride.routing import DEFAULT_PROFILE, DEFAULT_URL, Router, RoutingError, track_gpx  # noqa: E402
from openride.tiles import DemSampler, TileCache  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default=str(Path(tempfile.gettempdir()) / "openride-climb-check"))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--tolerance", type=float, default=0.15)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--profile", default=DEFAULT_PROFILE)
    a = ap.parse_args()
    cache = Path(a.cache)
    cache.mkdir(parents=True, exist_ok=True)
    router = Router(cache, lambda: (a.url, a.profile))
    tiles = TileCache(cache, config.DEFAULT_TILE_SOURCES)
    bad = 0
    print(f"{'id':28} {'pub km':>7} {'road km':>8} {'pub m':>6} {'dem m':>6}  verdict")
    for c in library.load():
        if a.only and c["id"] not in a.only:
            continue
        try:
            track = router.path(library.waypoints(c))
        except RoutingError as e:
            print(f"{c['id']:28} {c['length_km']:7.1f} {'-':>8} {c['gain_m']:6d} {'-':>6}  NO ROUTE: {e}")
            bad += 1
            continue
        r = build_route(track_gpx(track), c["name"], "dem", DemSampler(tiles))
        km, gain = r["distance_m"] / 1000, r["ascent_m"]
        dl = km / c["length_km"] - 1
        dg = gain / c["gain_m"] - 1 if r.get("ele_dem") else 0.0
        # Short walls (the cobbled classics) lose height to the import's ~200 m terrain smoothing:
        # their climbing is shown, but only their length is checked.
        short = c["length_km"] < 3
        ok = abs(dl) <= a.tolerance and (short or abs(dg) <= 0.25)
        bad += not ok
        print(f"{c['id']:28} {c['length_km']:7.1f} {km:8.1f} {c['gain_m']:6d} {gain:6.0f}  "
              f"{'ok' if ok else 'MISMATCH'} ({dl:+.0%} length, {dg:+.0%} climbing{', not checked' if short else ''})")
    print(f"{bad} mismatch(es)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
