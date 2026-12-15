"""Private account pages for uploaded rides. Charts and route traces need no external services."""
from __future__ import annotations

import math
import time
from html import escape as esc

from ..i18n import tr
from ..units import M_PER_FT, M_PER_MI
from .pages import layout, s, when

BASE = "/account/activities"


def duration(seconds):
    hours, rest = divmod(round(seconds), 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"


def distance(metres, imperial):
    return f"{metres / M_PER_MI:.2f} mi" if imperial else f"{metres / 1000:.2f} km"


def height(metres, imperial):
    return f"{metres / M_PER_FT:.0f} ft" if imperial else f"{metres:.0f} m"


def metrics(values):
    return '<dl class="rider-metrics">' + "".join(
        f'<div><dt>{s(f"accounts.history.{key}")}</dt><dd>{esc(str(value))}</dd></div>'
        for key, value in values) + "</dl>"


def totals(rows, imperial, single=False):
    def total(key):
        return sum(row["summary"].get(key, 0) for row in rows)

    first = ("count", len(rows))
    if single:
        speed = total("avg_speed_kmh")
        first = ("avg_speed", f"{speed * 1000 / M_PER_MI:.1f} mph" if imperial else f"{speed:.1f} km/h")
    return metrics([first, ("distance", distance(total("distance_m"), imperial)),
                    ("time", duration(total("elapsed_s"))), ("ascent", height(total("climbed_m"), imperial))])


def cards(rows, imperial):
    out = []
    for item in rows:
        r = item["summary"]
        name = r.get("route_name") or tr("accounts.history.ride")
        out.append(f"""<a class="ride-row" href="{BASE}/{esc(item['id'])}">
<span><b>{esc(name)}</b> {esc(r.get("workout", ""))}<small>{esc(when(r["start"]))}</small></span>
<strong>{distance(r["distance_m"], imperial)}</strong>
<span>{duration(r["elapsed_s"])}</span><span>{r.get("avg_power", "—")} W</span></a>""")
    return "".join(out) or f'<p class="dim">{s("accounts.history.empty")}</p>'


def overview(rows, imperial):
    return (f'<h2><a href="{BASE}">{s("accounts.history.title")} →</a></h2>'
            + (totals(rows, imperial) if rows else "") + cards(rows[:3], imperial))


def listing(rows, imperial, now, query):
    term = query.get("q", "")[:100]
    date = query.get("date", "")[:10]
    workout = query.get("workout", "")[:100]
    sort = query.get("sort", "start")
    keys = ("start", "distance_m", "elapsed_s", "avg_power")
    options = "".join(f'<option value="{k}"{" selected" if k == sort else ""}>{s(f"accounts.history.{k}")}</option>'
                      for k in keys)
    selected = []
    for row in rows:
        r = row["summary"]
        if term.casefold() not in r.get("route_name", "").casefold() or workout.casefold() not in r.get("workout", "").casefold():
            continue
        if date and date != time.strftime("%Y-%m-%d", time.gmtime(r["start"])):
            continue
        selected.append(row)
    if sort in keys:
        selected.sort(key=lambda x: x["summary"].get(sort, 0), reverse=True)
    week = [r for r in rows if r["summary"]["start"] > now - 7 * 86400]
    title = tr("accounts.history.title")
    return layout(title, f"""<a href="/account">← {s("accounts.account.title")}</a>
<h1 class="ride-title">{esc(title)}</h1>{totals(rows, imperial)}
<h2>{s("accounts.history.week")}</h2>{totals(week, imperial)}
<form class="ride-search" method="get" action="{BASE}">
<label>{s("accounts.history.route")}<input type="text" name="q" value="{esc(term)}" maxlength="100"></label>
<label>{s("accounts.history.workout")}<input type="text" name="workout" value="{esc(workout)}" maxlength="100"></label>
<label>{s("accounts.history.start")}<input type="date" name="date" value="{esc(date)}"></label>
<label>{s("accounts.history.sort")}<select name="sort">{options}</select></label>
<button>{s("accounts.history.filter")}</button><a href="{BASE}">{s("accounts.history.reset")}</a></form>
{cards(selected, imperial)}""", wide=True)


def series(samples):
    """Keep the first and last sample and bound the size of the interactive graphics."""
    n = min(900, len(samples))
    return [samples[round(i * (len(samples) - 1) / max(1, n - 1))] for i in range(n)]


def plot(points, label, kind):
    xy = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    h = 280 if kind == "route" else 110
    return f"""<svg class="ride-plot {kind}" viewBox="-8 -8 616 {h + 16}" aria-label="{esc(label)}" role="img">
<polyline points="{xy}" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round"/>
<circle cx="{points[0][0]:.2f}" cy="{points[0][1]:.2f}" r="5" fill="#fff"/></svg>"""


def charts(samples, imperial):
    points = series(samples)
    out = []
    if all("lat" in p and "lon" in p for p in points):
        lat = [p["lat"] for p in points]
        lon = [p["lon"] * math.cos(math.radians(lat[0])) for p in points]
        scale = min(600 / max(1e-9, max(lon) - min(lon)), 280 / max(1e-9, max(lat) - min(lat)))
        cx, cy = (max(lon) + min(lon)) / 2, (max(lat) + min(lat)) / 2
        xy = [(300 + (x - cx) * scale, 140 - (y - cy) * scale) for x, y in zip(lon, lat)]
        title = tr("accounts.history.trace")
        out.append(f'<h2>{esc(title)}</h2>' + plot(xy, title, "route"))
    else:
        out.append(f'<p class="dim">{s("accounts.history.no_gps")}</p>')
    times = " ".join(duration(p["el"]) for p in points)
    out.append(f'<label>{s("accounts.history.inspect")} <output>{duration(points[0]["el"])}</output>'
               f'<input type="range" min="0" max="{len(points)-1}" value="0" data-times="{times}"></label>')
    for key, factor, unit in (("ele", 1 / M_PER_FT if imperial else 1, "ft" if imperial else "m"),
                              ("power", 1, "W"), ("hr", 1, "bpm"), ("cadence", 1, "rpm"),
                              ("speed", 3600 / M_PER_MI if imperial else 3.6, "mph" if imperial else "km/h")):
        values = [p[key] * factor for p in points]
        lo, hi = min(values), max(values)
        title = tr(f"accounts.history.{key}")
        xy = [(600 * i / max(1, len(values) - 1), 110 - 110 * (v - lo) / (hi - lo) if hi != lo else 55)
              for i, v in enumerate(values)]
        data = " ".join(f"{v:.1f}" for v in values)
        out.append(f'<div class="ride-series"><h3>{esc(title)} · <output data-values="{data}">{values[0]:.1f}</output> {unit}</h3>'
                   f'<small>{lo:.1f} – {hi:.1f} {unit}</small>{plot(xy, title, key)}</div>')
    return '<section class="ride-charts">' + "".join(out) + "</section>"


def breakdown(doc):
    out = []
    for kind, zone in doc["summary"].get("zones", {}).items():
        if not zone:
            continue
        out.append(f'<h2>{s("accounts.history.zones")} · {s(f"accounts.history.{kind}")}</h2>')
        for i, seconds in enumerate(zone["s"], 1):
            out.append(f'<p>Z{i} <progress max="{max(1, sum(zone["s"]))}" value="{seconds}"></progress> {duration(seconds)}</p>')
    if doc["intervals"]:
        out.append(f'<h2>{s("accounts.history.intervals")}</h2>')
        for item in doc["intervals"]:
            out.append(f'<p>{esc(item.get("label", ""))} · {duration(item.get("duration_s", 0))} · '
                       f'{item.get("avg_power", "—")} W · {item.get("avg_hr", "—")} bpm</p>')
    return "".join(out)


def detail(doc, imperial, csrf):
    r = doc["summary"]
    title = r.get("route_name") or tr("accounts.history.ride")
    url = BASE + "/" + esc(doc["id"])
    stats = metrics([("avg_power", f'{r.get("avg_power", "—")} W'), ("hr", f'{r.get("avg_hr", "—")} bpm'),
                     ("load", r.get("tss", "—")), ("intensity", r.get("if", "—"))])
    return layout(title, f"""<a href="{BASE}">← {s("accounts.history.title")}</a>
<h1 class="ride-title">{esc(title)}</h1><p>{esc(when(r["start"]))} {esc(r.get("workout", ""))}</p>
{totals([doc], imperial, single=True)}{stats}
<a href="{url}.tcx">{s("accounts.history.download")}</a>
{charts(doc["samples"], imperial)}{breakdown(doc)}
<details><summary class="danger">{s("accounts.history.delete")}</summary>
<form action="{url}/delete" method="post"><input type="hidden" name="csrf" value="{esc(csrf)}">
<input type="hidden" name="return" value="history">
<p>{s("accounts.history.warning")}</p><button>{s("accounts.history.delete")}</button></form></details>""", wide=True)
