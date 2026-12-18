"""The sample routes shipped with simbici (simbici/samples/*.gpx).

A fresh install starts with a few of them (STARTER) so there is something to ride straight
away; the Routes tab adds the others on request. Every route is imported as if the rider had
uploaded it (elevation from the DEM, place names), and a route already there by name is not
added twice.
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import names

log = logging.getLogger(__name__)

SAMPLES = Path(__file__).parent / "samples"
# One of each kind, from each part of the world the samples cover: a town loop with a climb
# (Castellón), a city loop over the hills (Berkeley), a classic climb (Old La Honda), a flat
# coast ride (Half Moon Bay), a mountain pass (Col de la Faucille) and an alpine climb
# (Falls Creek).
STARTER = ("castellon-vilafames-loop", "berkeley-hills-loop", "old-la-honda",
           "half-moon-bay-pescadero-loop", "col-de-la-faucille-gex", "falls-creek")
MARKER = ".samples-added"


def files(only: tuple[str, ...] | None = None) -> list[Path]:
    out = sorted(SAMPLES.glob("*.gpx"))
    return [p for p in out if p.stem in only] if only is not None else out


def wanted(existing_names: set[str], only: tuple[str, ...] | None = None) -> list[Path]:
    """The sample files whose route isn't there yet: their GPX <name> isn't a route's name."""
    out = []
    for p in files(only):
        try:
            head = p.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        i, j = head.find("<name>"), head.find("</name>")
        name = head[i + 6:j].strip() if 0 <= i < j else ""
        if name not in existing_names:
            out.append(p)
    return out


def first_run(home: Path, has_routes: bool) -> bool:
    """Whether to add the starter routes: a fresh install (no routes, never done before) unless
    SIMBICI_SAMPLES=0. The marker is written either way, so deleting them all doesn't bring
    them back."""
    marker = home / MARKER
    if marker.exists():
        return False
    try:
        marker.write_text("starter sample routes offered\n", encoding="utf-8")
    except OSError:
        return False
    return not has_routes and names.env("SAMPLES", "1") != "0"
