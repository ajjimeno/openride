"""Owner-only achievement catalogue and long-term training history."""
from datetime import datetime, timedelta, timezone
from html import escape as esc
from itertools import groupby

from .. import motivation, progress_sync, training
from ..i18n import tr
from .history import distance, duration, height
from .pages import layout, s


def text(key):
    return s(f"accounts.progress.{key}")


def overview(data):
    title = f'<h2><a href="/account/achievements">{text("title")} →</a></h2>'
    if not data:
        return title + f'<p class="dim">{text("empty")}</p>'
    recent = sorted(data["earned"].items(), key=lambda x: x[1]["date"], reverse=True)
    return title + f'<p>{len(recent)} / {len(motivation.ACHIEVEMENTS)} · {text("recent")}</p>' + "".join(
        f'<div>{esc(motivation.BY_ID[key].name)} · {esc(item["date"])}</div>' for key, item in recent[:3])


def meter(p):
    return (f'<progress max="100" value="{p["pct"]}"></progress> '
            f'{p["value"]:g} / {p["target"]:g} {esc(p["unit"])}')


def awards(data, ev):
    unlocked = motivation.unlock_view(set(data["earned"]))
    for group, items in groupby(motivation.ACHIEVEMENTS, key=lambda a: a.group):
        yield f'<h3>{esc(group)}</h3><div class="award-grid">'
        for a in items:
            earned = data["earned"].get(a.id)
            info = motivation.achievement_view(a, earned, ev["progress"].get(a.id))
            state = esc(earned["date"]) if earned else text("locked")
            yield (f'<article class="award {a.tier if earned else "locked"}">'
                   f'<small>{esc(a.tier.title())} · {state}</small><h4>{esc(a.name)}</h4><p>{esc(a.desc)}</p>')
            if info.get("progress"):
                yield meter(info["progress"])
            for u in unlocked:
                if u["achievement"] == a.id and u["unlocked"]:
                    yield f'<div>{text("unlocked")} · {esc(u["key"].replace(".", " ").title())} · {esc(u["value"])}</div>'
            yield "</article>"
        yield "</div>"


def records(rides):
    groups = {}
    for r in rides:
        if r["route_id"] and r["finish_m"] and r["elapsed_s"] and r["distance_m"] >= r["finish_m"] - .5:
            groups.setdefault((r["route_id"], round(r["finish_m"])), []).append(r)
    for rows in groups.values():
        fastest = min(rows, key=lambda r: r["elapsed_s"])
        strongest = max(rows, key=lambda r: r["avg_power"])
        yield fastest, strongest


def stats(data, today, imperial):
    rides = data["rides"]
    yield f'<h2 id="training">{text("training")}</h2>'
    yield f'<h3>{text("weekly")}</h3>'
    weeks = training.weekly_totals(rides, today)
    peak = max(1, max(w["distance_m"] for w in weeks))
    for w in reversed(weeks):
        yield (f'<div class="week-line"><b>{w["week"]}</b> <progress max="{peak}" value="{w["distance_m"]}"></progress>'
               f'<span>{distance(w["distance_m"], imperial)} · {duration(w["seconds"])} · '
               f'{height(w["climbed_m"], imperial)} · {w["tss"]} TSS</span></div>')
    yield f'<h3>{text("months")}</h3>'
    for month, rows in groupby(reversed(rides), key=lambda r: r["date"][:7]):
        rows = list(rows)
        yield (f'<div>{month} · {distance(sum(r["distance_m"] for r in rows), imperial)} · '
               f'{duration(sum(r["seconds"] for r in rows))} · {height(sum(r["climbed_m"] for r in rows), imperial)}'
               f' · {sum(r["tss"] for r in rows):.0f} TSS</div>')
    yield f'<h3>{text("curve")}</h3><div class="award-grid">'
    for p in training.power_curve(rides):
        if p["w"] is not None:
            kg = f' · {p["wkg"]} W/kg' if p["wkg"] is not None else ""
            yield f'<div class="award">{duration(p["s"])} · <b>{p["w"]} W</b>{kg}<br>{p["date"]}</div>'
    yield f'</div><h3>{text("ftp")}</h3>'
    for c in reversed(data["ftp"]):
        yield f'<div>{c["date"]} · {c["from"]} → {c["to"]} W</div>'
    yield f'<h3>{text("records")}</h3><p class="dim">{text("finish")}</p>'
    for fast, power in records(rides):
        yield (f'<div class="award"><b>{esc(fast["name"])}</b> · {distance(fast["finish_m"], imperial)}'
               f'<br>{duration(fast["elapsed_s"])} ({fast["date"]}) · {power["avg_power"]} W ({power["date"]})</div>')


def page(data, now, imperial):
    today = datetime.fromtimestamp(now, timezone.utc).date()
    data = data or dict(earned={}, rides=[], goals=motivation.clean_goals(None), ftp=[], best=0)
    ev = progress_sync.evaluate(data, today)
    title = tr("accounts.progress.title")
    parts = [f'<a href="/account">← {s("accounts.account.title")}</a><h1>{esc(title)}</h1>',
             f'<a href="#awards">{len(data["earned"])} / {len(motivation.ACHIEVEMENTS)} {text("awards")}</a>'
             f' · <a href="#training">{text("training")}</a>']
    if not data["rides"]:
        parts.append(f'<p>{text("empty")}</p>')
    week, month = motivation.monday(today), motivation.month_start(today)
    for period, start, end in (("week", week, week + timedelta(days=7)), ("month", month, motivation._next_month(month))):
        for p in motivation.period_progress(data["rides"], data["goals"][period], start, end)["items"]:
            parts.append(f'<p>{text(period)} · {esc(p["label"])} {meter(p)}</p>')
    g = ev["goal_streak"]
    parts.append(f'<p>{text("streak")} · {g["current"]} / {max(g["best"], data["best"])}</p>')
    parts.append(f'<h2 id="awards">{text("awards")}</h2>')
    parts.extend(awards(data, ev))
    parts.extend(stats(data, today, imperial))
    return layout(title, "".join(parts), wide=True)
