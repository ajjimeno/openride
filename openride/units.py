"""Display units: metric (the default) or imperial (miles, feet, mph, pounds, °F).

openride keeps, sends and saves everything metric: metres, km/h, kg, °C, in settings.json, the
API, rides, routes and every exported file. The ``units`` setting ("auto", "metric",
"imperial") only changes how the browser shows numbers and reads what you type; "auto" follows
the locale (US English: imperial, everything else metric). The conversions mirror
openride/web/i18n.js (``toUnit`` / ``fromUnit``), which does the formatting.
"""
from __future__ import annotations

from typing import Iterable, Union

CHOICES = ("auto", "metric", "imperial")
SYSTEMS = ("metric", "imperial")

M_PER_MI = 1609.344          # international mile, exact
M_PER_FT = 0.3048            # international foot, exact
KG_PER_LB = 0.45359237       # avoirdupois pound, exact


def clean_choice(v) -> str:
    """A ``units`` setting: one of CHOICES (ValueError otherwise)."""
    s = str(v or "auto").strip().lower()
    if s not in CHOICES:
        raise ValueError("must be auto, metric or imperial")
    return s


def _tags(locales: Union[str, Iterable[str], None]) -> list[str]:
    if not locales:
        return []
    if isinstance(locales, str):      # an Accept-Language header or a single tag
        return [p.split(";")[0].strip() for p in locales.split(",") if p.strip()]
    return [str(x) for x in locales]


def locale_units(locales: Union[str, Iterable[str], None]) -> str:
    """The units a locale suggests: imperial for US English (the first, preferred language is
    en-US), metric for everything else."""
    tags = _tags(locales)
    first = tags[0].lower().replace("_", "-") if tags else ""
    return "imperial" if first == "en-us" or first.startswith("en-us-") else "metric"


def resolve(choice: str, locales: Union[str, Iterable[str], None] = None) -> str:
    """The units shown: an explicit "metric" / "imperial" wins, "auto" follows the locale."""
    c = str(choice or "auto").strip().lower()
    return c if c in SYSTEMS else locale_units(locales)


# kind -> (metric -> imperial, imperial -> metric); the metric side is what openride stores
_CONV = {
    "distance_m": (lambda m: m / M_PER_MI, lambda mi: mi * M_PER_MI),          # metres <-> miles
    "distance_km": (lambda km: km * 1000 / M_PER_MI, lambda mi: mi * M_PER_MI / 1000),
    "height": (lambda m: m / M_PER_FT, lambda ft: ft * M_PER_FT),              # metres <-> feet
    "speed": (lambda kmh: kmh * 1000 / M_PER_MI, lambda mph: mph * M_PER_MI / 1000),
    "weight": (lambda kg: kg / KG_PER_LB, lambda lb: lb * KG_PER_LB),
    "temp": (lambda c: c * 9 / 5 + 32, lambda f: (f - 32) * 5 / 9),
}


def to_imperial(kind: str, value: float) -> float:
    return _CONV[kind][0](float(value))


def from_imperial(kind: str, value: float) -> float:
    return _CONV[kind][1](float(value))


def display_value(kind: str, metric: float, system: str, digits: int = 1) -> float:
    """``metric`` as shown in ``system``, rounded to ``digits`` (what a form field holds)."""
    v = to_imperial(kind, metric) if system == "imperial" else float(metric)
    return round(v, digits)


def read_value(kind: str, typed: float, system: str, original: float | None = None, digits: int = 1) -> float:
    """What a value typed in ``system`` means in metric. A value equal to what the field showed
    for ``original`` (an untouched field) gives ``original`` back, so a save never drifts."""
    if original is not None and float(typed) == display_value(kind, original, system, digits):
        return float(original)
    return from_imperial(kind, typed) if system == "imperial" else float(typed)
