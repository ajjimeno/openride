# Competitions: the contract

Races with many riders (computer bots, this rider, other riders over the internet), timed,
with a live leaderboard. Formats: **individual time trial** and **road race**. Riders race
in **categories**. Anyone can **create an event**; events are listed in an **event
calendar**; riders sign up, wait in a **waiting room**, race, and get **results**. Everyone
can **watch**: every competitor is drawn on the road.

This file is the contract between the parts, and now describes what was built. Code to it
exactly; when something here is ambiguous, pick the simplest reading, write it in your
module docstring, and add it to [Decisions made while building](#decisions-made-while-building).
How to use it (create an event, race bots, watch) is in the README,
[Competitions](../README.md#competitions), and in [competitions.md](competitions.md); hosting a
race server is in [race-server.md](race-server.md).

## Architecture

```
 rider's openride (server.py)                      race server (hub.RaceHub)
 ┌──────────────────────────────┐   HTTP + ws     ┌──────────────────────────────┐
 │ browser ⇄ /api/race/*, /ws   │ ──────────────▶ │ EventStore  (events/*.json)  │
 │ RaceController (client.py)   │ ◀────────────── │ RouteBlobs (routes/sha256/)  │
 │   RemoteRaceClient ──────────┼─ or ─┐          │ ProfileStore (profiles.py)   │
 │   LocalRaceClient ── RaceHub ┼──────┘ in-proc. │ RaceEngine per live event    │
 │ RideSession (the real rider) │                 │   bots.BotBrain, BikeModel   │
 └──────────────────────────────┘                 └──────────────────────────────┘
```

- **The race server is authoritative.** A `RaceHub` owns the clock, the calendar,
  sign-ups, the race state of every live event (one `RaceEngine` each), and the results.
  Bots ride on the hub. Each real rider's own openride moves its rider (its trainer, its
  physics) and sends its state to the hub 2x a second; the hub checks the claims are
  plausible, ranks everyone, and sends the whole field back to every rider and spectator.
- **Central**: `openride race-server` (new CLI, like `openride relay`) runs a RaceHub behind
  HTTPS on a public host. openride connects to it when `race_server_url` is set.
- **Local**: with `race_server_url` empty, openride creates a RaceHub **in-process** and
  talks to it through `LocalRaceClient` (direct method calls, same message dicts, no
  network): one rider races bots on one computer.
- **Profiles** (name, weight, FTP, category, kit) are read only through a `ProfileStore`
  (`profiles.py`): a JSON file now, a colleague's database later
  (see [profiles-store.md](profiles-store.md)).

Reused: `physics.BikeModel` (bots), `route.Route` / `route.out_and_back` (the road),
`group.draft_saving` (drafting), `group.extrapolate` idea (between updates),
`group.host_url` (normalising the server address), `group.clean_route` (routes from the
network), `segments.find_climbs` (auto KOMs).

## Modules (`openride/race/`)

| module | status | what |
|---|---|---|
| `profiles.py` | **done** | `RiderProfile`, `ProfileStore` protocol, `JsonProfileStore`, `load_store(spec)`, `category_for`, `clean_profile`, `profile_from_settings` |
| `events.py` | **done** | `Category`, `TimingPoint`, `Entrant`, `Event` (create/update validation, status, sign-up, to_dict/from_dict), `EventStore`, `default_categories`, `auto_timing_points`, tokens |
| `protocol.py` | **done** | constants (rates, limits, headers, close codes) and `clean_*` validators for every network message |
| `bots.py` | **done** | `generate_bots`, `make_field`, `BotContext`, `BotBrain` |
| `engine.py` | **done** | `RaceEngine` (pure simulation, scoring, results) |
| `hub.py` | **done** | `RaceError`, `RaceHub` (methods + aiohttp app), `run_race_server` |
| `client.py` | **done** | `RaceClient`, `LocalRaceClient`, `RemoteRaceClient`, `RaceFeed`, `RaceController`, `make_client` |
| `auth.py`, `policy.py` | **done** | identities; limits, text rules, plausibility, no-shows, `Moderation`, `Reviews` (see *Access, limits and abuse*) |
| `admin.py` | **done** | `RaceAdmin`: the `/admin` pages (see *Admin pages*) |
| `web/race.js` | **done** | events calendar, create form, waiting room, leaderboard, follow, spectating, results |

The module docstrings hold the exact signatures; they are part of this contract.

Tests: `tests/test_race_*.py` (each part on its own, with fakes for the others) and
`tests/test_race_e2e.py` (the real hub, engine and bots, in-process and over HTTP /
websocket, and the local server's `/api/race/*`). `scripts/smoke_browser.py` rides a race
against ~30 bots in headless Chrome.

## File ownership

(How the first version was built.) Four builders worked in parallel, each in their own
worktree from the architect's commit. **Edit only your files.** Need something from another module? Code against the signature
here; do not change it. Tests may use fakes for other builders' modules.

| builder | owns | depends on (read only) |
|---|---|---|
| ENGINE | `openride/race/bots.py`, `openride/race/engine.py`, `tests/test_race_engine.py`, `tests/test_race_bots.py` | events, profiles, protocol, physics, route, group.draft_saving, segments |
| HUB | `openride/race/hub.py`, `openride/cli.py` (only the new `race-server` subcommand), `tests/test_race_hub.py` | engine/bots (signatures; tests may fake the engine), events, profiles, protocol, route.RouteStore, group.clean_route |
| CLIENT | `openride/race/client.py`, `openride/server.py`, `openride/session.py`, `openride/config.py`, `tests/test_race_client.py` | hub (signatures; LocalRaceClient wraps it), events, profiles, protocol, group |
| UI | `openride/web/app.js`, `openride/web/world.js`, `openride/web/rider.js`, `openride/web/index.html`, `openride/web/style.css`, new `openride/web/race.js` | the browser API and RaceView below |

Nobody edits `profiles.py`, `events.py`, `protocol.py`, this file, CI, or `run-windows.bat`.
House rules: Python 3.9 compatible (`from __future__ import annotations`, no `match`, no
runtime `X | Y`), aiohttp/Pillow/stdlib only, no npm/build step, concise commented code in
the existing style, validate everything from the network. Commit messages end with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push or touch `main`.

## Data shapes

All times are **unix seconds (UTC, float)** unless named `*_s` (a duration in seconds).
Distances are metres. **Race distance** of a rider = metres from their own start line
along the race, laps included (= their `RideSession.distance`). One lap = the ridden route
(after out-and-back); `event.distance_m = laps x route_distance_m`.

### Event (EventPublic = `Event.to_dict(now)`)

```json
{"id": "3f9a0c11b2d4", "name": "Tuesday hill race", "description": "", "format": "road",
 "route_id": "a1b2c3d4", "route_name": "Mt Hotham", "out_and_back": false,
 "route_distance_m": 30500.0, "route_loop": false, "route_hash": "sha256:9f2c...", "laps": 1, "distance_m": 30500.0,
 "start_at": 1765562400.0,
 "categories": [{"id": "A", "name": "A (4.0+ W/kg)", "min_wkg": 4.0, "max_wkg": null,
                 "start_offset_s": 0, "bots": 5, "color": "#e63946"}, ...],
 "timing_points": [{"id": "kom-1", "name": "KOM Climb 1", "kind": "kom", "distance_m": 12000.0,
                    "laps": [], "kom_category": "Cat 2"}, ...],
 "drafting": true, "bot_difficulty": 1.0, "tt_interval_s": 30, "max_riders": 200,
 "enforce_categories": true, "created_at": 1765500000.0, "created_by": "Antonio",
 "started_at": null, "finished_at": null, "cancelled": false, "cancel_reason": "",
 "entrant_count": 3, "counts": {"A": 1, "B": 2, "C": 0, "D": 0},
 "status": "upcoming", "waiting_open": false, "signup_open": true,
 "entrants": [{"id": "u-42", "name": "Ann", "category": "B", "is_bot": false, "country": "AU",
               "kit": ["#ff6a13", "#222222"], "wkg": 3.5, "joined_at": 1765501000.0}]}
```

EventSummary (lists) = the same without `entrants`, plus `"phase"` (hub phase or null).
Weight, FTP and token hashes are never in public dicts.

**Create / update body** (untrusted; `Event.create(body, now, route)` /
`event.update(body, now, route)` validate it; errors are `EventError(msg, status)`):
`name` (required, ≤80), `description` (≤500), `route_id` (required), `route_name`,
`out_and_back`, `format` (`"tt"`/`"road"`, default road), `start_at` (unix s or ISO 8601;
no zone = UTC) or `start_in_s`, `laps` (1-50, >1 only on loop routes), `categories`
(list of Category dicts, or `"default"`), `bots_per_category` (0-100, sets every
category's `bots`), `bot_difficulty` (`"easy"` 0.85 / `"normal"` 1.0 / `"hard"` 1.15 or
0.5-1.5), `drafting` (forced false for tt), `tt_interval_s` (5-300), `max_riders`
(1-500, bots included), `enforce_categories`, `timing_points` (list of TimingPoint dicts,
or `"auto"`), `created_by`. Other keys are ignored. Limits: 8 categories, 200 bots, 50
timing points, start ≤ 1 year ahead, not in the past. Updates only before the start (409
after); a category with entrants can't be removed.

**Status** (`event.status(now)`): `cancelled` if cancelled; `finished` if finished_at;
`live` if started (or past start_at) and within MAX_RACE_S; `upcoming` before start_at.
`waiting_open`: upcoming and within WAITING_ROOM_S (600 s) of the start.
`signup_open`: upcoming, or live within LATE_JOIN_S (300 s) of start_at.

### Categories

Default A ≥ 4.0, B 3.2-4.0, C 2.5-3.2, D < 2.5 W/kg (FTP/weight), colours
`#e63946 #2a9d8f #457b9d #ffb703`, 5 bots each. `min_wkg` inclusive, `max_wkg` exclusive.
A rider's category = `profiles.category_for(profile, event.categories)`: the profile's fixed
`category` if the event has it, else by W/kg, else the nearest. With `enforce_categories`
a rider may enter their own category or a harder one (`event.allowed_categories`).
Each category has its own start (`start_offset_s` after the gun), ranking, points and KOM.

### Timing points

`kind`: `sprint` (intermediate sprint points, road), `kom` (mountain points by
`kom_category`, road), `split` (time only). `distance_m` is along one lap; `laps` = the laps
it counts on (`[]` = every lap); `tp.crossings(lap_len, laps)` gives `[(lap, race_distance)]`.
In a time trial every timing point is just a split (no points). `"auto"`: road = a KOM at
each categorised climb top + a sprint half-way (routes ≥ 10 km); tt = splits at 1/3, 2/3.

### FieldEntry (static, per competitor; `protocol.clean_field_entry`)

```json
{"id": "bot-b-3-1a2b", "name": "Marta Ruiz", "category": "B", "is_bot": true, "country": "ES",
 "kit": ["#2a9d8f", "#ffffff"], "wkg": 3.6, "start_offset_s": 0.0}
```

### TickRow (live, per competitor; `protocol.clean_tick_row`)

```json
{"id": "bot-b-3-1a2b", "state": "racing", "distance": 10234.5, "speed_kmh": 38.2, "power": 245,
 "wkg": 3.62, "lap": 1, "pos": 4, "cat_pos": 2, "time_s": 1043.25, "gap_s": 12.4,
 "points": 8, "kom": 0, "draft": 27}
```

- `state`: `waiting` (before own start) | `racing` | `finished` | `dnf` | `dns`.
- `time_s`: seconds since the rider's own start (live while racing, final when finished;
  null while waiting / dns). `gap_s`: behind the category leader (see ranking); null if
  unknown. `draft`: % drag saved now. `lap`: current lap (1-based, ≤ laps).
- `pos`: overall position, `cat_pos`: in category (1-based, unique).

### Live ranking (engine)

Order classes: finished → racing → waiting → dnf → dns.
- finished: by `time_s` (TT and road; road times count from the category start, so the
  category ranking is finish order). Ties (same time to 0.01 s): earlier crossing (engine
  order within the tick, then larger overshoot) first. Positions are always unique.
- racing, **road**: by race distance, descending. **TT**: by `gap_s` ascending (null last,
  then distance descending).
- waiting: by start offset; dnf: by distance descending; dns: by name.
- `gap_s`, **per category**: the engine keeps each rider's time-at-distance track every
  TRACK_STEP_M (50 m). Finished riders: `time_s - winner time_s`. Racing riders: their
  elapsed now minus the elapsed of the category's reference rider when that rider was at
  this rider's distance (reference = road: the category leader; TT: whichever rider in the
  category was fastest to that distance). Leader 0.0. Null when nobody ahead has a
  track point there.
- `pos` uses the same rules over everyone; `cat_pos` within the category.

### Scoring (road race; per category)

- **General classification**: finish order (above). This is `pos` / `cat_pos`.
- **Points**: sprint lines `SPRINT_POINTS = [10, 8, 6, 5, 4, 3, 2, 1]` by crossing order in
  the category; finish line `FINISH_POINTS = [25, 20, 16, 13, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]`.
- **Mountains (KOM)**: by `kom_category`: HC `[20,15,12,10,8,6,4,2]`, Cat 1 `[10,8,6,4,2,1]`,
  Cat 2 `[5,3,2,1]`, Cat 3 `[2,1]`, Cat 4 `[1]`.
- Points ties: better finish position first. DNF/DNS keep points already scored but are
  ranked after all finishers in GC. A line awards each place once (each rider scores once
  per crossing).
- **Time trial**: ranking by time only; points and kom stay 0.
- **DNF**: withdrew, not heard for STALE_S (60 s) while racing, or still racing when the
  race closes. **DNS**: real rider never heard from by start + LATE_JOIN_S.
- **Closing**: road race: per category, CLOSE_AFTER_S (1200 s) after that category's first
  finisher (its riders still out become DNF). Time trial: per category at its last
  starter's start + the winning time + CLOSE_AFTER_S, and only riders on the road become
  DNF (a rider waiting for their slot never does). The race closes when nobody is
  waiting/racing, or MAX_RACE_S (6 h) after the gun.
- Places at lines and the finish go by crossing time, not by when the crossing reached the
  engine: a real rider's report can arrive after a bot that crossed later, so each new
  crossing re-scores its line (and the finish) for its category.
- **Real riders' claims** (`update_real`): the distance grows at most by what they could
  ride since the last report (a token bucket, BURST_S = 2 s of slack at MAX_SPEED_KMH; many
  reports in quick succession share it), and never faster than a physics ceiling:
  BikeModel at CEIL_POWER_X (3) x their FTP, CdA 0.18 (x 0.55 with drafting), Crr 0.001,
  0.7-1.4 x their weight, on the steepest descent within reach, carrying speed from a
  descent as long as it would last. Reported power is capped at 6 x FTP. A rider who
  finishes on a report clamped at the line gets the crossing time from their speed.
- A late entrant in a road race may start until max(start + LATE_JOIN_S, sign-up +
  LATE_GRACE_S (120 s)).

### Results (`engine.results()`, stored by the hub, `GET .../results`)

```json
{"event_id": "3f9a0c11b2d4", "name": "...", "format": "road", "route_id": "a1b2c3d4",
 "route_name": "...", "route_hash": "sha256:9f2c..." ("" = an old event, unchecked), "distance_m": 30500.0, "laps": 1, "start_at": 1765562400.0,
 "finished_at": 1765567000.0, "provisional": false,
 "categories": [{"id": "A", "name": "A (4.0+ W/kg)", "color": "#e63946"}],
 "overall": [ResultRow, ...],
 "by_category": {"A": [ResultRow, ...]},
 "points": {"A": [{"pos": 1, "id": "...", "name": "...", "points": 41}]},
 "kom": {"A": [{"pos": 1, "id": "...", "name": "...", "kom": 10}]},
 "timing_points": [{"id": "kom-1", "name": "KOM Climb 1", "kind": "kom", "lap": 1,
                    "distance_m": 12000.0,
                    "crossings": [{"id": "...", "category": "A", "time_s": 1500.2, "points": 5}]}]}
```

ResultRow: `{"pos", "cat_pos", "id", "name", "category", "is_bot", "country", "state",
"time_s", "gap_s", "distance_m", "avg_power", "avg_wkg", "points", "kom"}` (+ `"under_review"`,
and `"disqualified": true` after an admin disqualified the rider: state `"dnf"`, ranked last,
no time, points or KOM).
`points`/`kom` maps are `{}` for a time trial. The engine sets `finished_at: null` and
`provisional: true` while racing; the hub sets both when it stores them. `time_s` in
crossings is since the rider's own start.

## Engine (`engine.py`, `bots.py`)

Pure Python: no I/O, wall clock, asyncio, or global random. `RaceEngine(event, route,
entrants, seed)`; the hub passes `seed = int(event.id, 16)`, `route = Route(out_and_back(data)
if event.out_and_back else data)`, entrants = real `Entrant`s + `bots.make_field(event,
profiles.list(is_bot=True), seed)`.

Per `tick(dt)` (see the docstring for the full order):
1. Start riders whose start offset ≤ t (bots: racing at speed 0; real riders: racing
   when first heard after their start).
2. Gaps: sort racing riders by race distance; each rider's gaps to the riders ahead within
   DRAFT_RANGE_M → `group.draft_saving(gaps)` when `event.drafting` (road; always 0 in a
   TT). Gaps are differences of race distance (a rider a lap down does not draft the
   leaders it is physically beside: accepted).
3. Bots: `BotBrain.power(ctx, dt)`; `BikeModel(mass_kg=weight+bike, cda=0.32*(1-draft),
   crr=0.004).step(v, power, route.at(distance mod lap).grade, dt, ele)`; move.
4. Real riders: position = last reported distance + speed x (t - heard_t), capped at
   STALE_S; at STALE_S → DNF.
   Braking for bends (cornering.py, the solo-ride "corner_braking" setting) is off in races,
   in the racer's openride too: bots and the power check model free speed, so every racer
   rides the same physics whatever their setting or openride version.
5. Timing lines, the 50 m time track, finishing (time interpolated within the tick), closing.

Bots per category: `make_field` (roster bots first, then generated). Generated bot ids
start with `bot-`; real riders' ids are profile ids.

### Bot behaviour (`BotBrain`)

Deterministic from the bot's `random.Random`. `ftp = profile.ftp_w x difficulty`.
Power is smoothed (no jumps > 150 W/s except attacks/sprints), noise ±3%, ≥ 0.
- **W' (anaerobic reserve)**: 15-25 kJ (random per bot); drains by (P - ftp) x dt above
  ftp, refills at (ftp - P) x 0.5 x dt below; with W' < 10% the bot can't exceed 0.95 ftp.
- **Time trial**: target = ftp x min(1.15, (expected_duration_h)^-0.07) where expected
  duration = distance / steady_speed(ftp, avg grade); +6% on grades > 3%, -10% on
  descents < -2%, freewheel (0 W) below -6%. Spend W' in the last 1 km.
- **Road race**:
  - In a group (gap ahead < 10 m): match the wheel ahead (power for speed_ahead at the
    current draft), at most 1.05 ftp; minimum 0.5 ftp unless descending.
  - Alone: 0.75-0.85 ftp (bot's own "engine" factor); bridges to a group ahead < 60 m by
    going to 1.1 ftp for up to 30 s.
  - Attacks: on climbs (climb_left_m > 500), each second with probability
    `0.002 x aggression` (aggression grows with the bot's W/kg rank in its category; 0 in
    the first 2 km), an attack = 1.25-1.5 ftp for 20-60 s if W' > 50%.
  - Followers: if the rider ahead accelerates away (gap opening > 1 m/s) and W' > 30%, chase
    at up to 1.2 ftp for 30 s.
  - Sprints: from `to_sprint_m` < 250 m (intermediate: only bots with aggression above
    median; KOM: climbers with W/kg above the category median) and in the last 300 m to
    the finish (everyone with W' left): 1.6-2.2 ftp until the line or W' is empty.
  - Descents: 0 W below -5% unless chasing; otherwise 0.5 ftp.

The ENGINE builder tunes the numbers; tests should show: TT bots finish in W/kg order
(within noise), road bots form groups and finish within seconds of each other on flats,
climbs split the field, a deterministic seed reproduces results.

## Hub (`hub.py`)

Scheduler (`run_once`, every TICK_S): per active event (upcoming within the waiting room,
or live):
- waiting room opens → build bots (`make_field`), broadcast `field`; rebuild on sign-up
  changes.
- start_at reached → load the route from its RouteStore, create the engine, set
  `event.started_at`, persist, broadcast `field` (with start offsets).
- every TICK_S → `engine.tick(dt)`; every BROADCAST_S → broadcast `tick`.
- engine done → results (`finished_at` = clock, `provisional` false) saved with
  `EventStore.save_results`, `event.finished_at` persisted, broadcast `results`; the engine
  is dropped 10 min later.
- at start-up: events never started and more than LATE_START_S past start_at are cancelled
  with `cancel_reason: "missed"`.
- An event cancelled while live: broadcast `cancelled`, drop the engine, no results.

Sign-up uses `profiles.clean_profile(body.profile)`; the profile's id is never trusted.
Who the rider is comes from, in order: `trusted` (the in-process hub's own openride), the
request's bearer credential (`Authorization: Bearer ...`, checked by the server's
`Authenticator`, see *Access, limits and abuse*), a database profile whose store's
`verify(profile_id, credential)` accepts the body's `credential`, an id an older server
bound to a `credential` (`<data>/rider_claims.json`), else (rider-key servers) a new
rider, whose `rider_id` and `rider_key` come back in the answer. If the hub's ProfileStore
has the rider id the stored profile wins (the database is authoritative); with openride
accounts that id is `acct-<n>`, and the account's display name replaces the sent one.
openride keeps its identity per server Real riders are what openride
sends; bots come from the store (`is_bot`) or are generated. Data folder: `<data>/events`,
`<data>/routes`. Rate limits: CREATES_PER_HOUR per address (a create that uploads a
route counts even when it fails; the route is only written once the event is valid),
SIGNUPS_PER_HOUR (120) per address and SIGNUPS_PER_EVENT (20) per address and event,
SOCKETS_PER_ADDRESS,
MAX_SPECTATORS per event (entrants always get in), ws `max_msg_size` 64 KB, HTTP body 16 MB (routes), state
messages over 10/s from one rider dropped (per rider, not per socket). One connection per
rider and event: a second rider hello for the same rider closes the older socket with 4409. `trust_proxy`: take the address from
X-Forwarded-For (last), like `group.Relay`.

### Race server HTTP API

Errors are `{"error": "message"}` with the status. All bodies JSON.

| method & path | body / headers | answer |
|---|---|---|
| `GET /` | | text: name, events, riders connected |
| `GET /api/race/info` | | `info()`: `{"name", "proto", "server_now", "events": {"upcoming", "live", "finished"}, "auth": "rider-key" \| "accounts", "accounts_url" (accounts), "presets": {id: text}, "limits": {...}}` (counts: the public calendar only) |
| `GET /api/race/me` | `Authorization: Bearer` | `{"id", "name", "organiser"}`; 401, 403 banned, 503 accounts service down |
| `POST /api/riders` | | 201 `{"rider_id": "rk-...", "rider_key": "rk_..."}` (rider-key servers; 404 on accounts servers; 20 a day per address) |
| `GET /api/invites/{code}` | | `{"event": EventSummary, "server_now"}` for a private ride's invite code; 404 (30 tries an hour per address, failures count as strikes) |
| `GET /api/events?status=upcoming\|live\|finished\|cancelled&limit=N` | | `{"events": [EventSummary], "server_now"}`; 400 bad status |
| `POST /api/events` | `{...create body, "visibility": "public" \| "private", "route": RouteData?}`, `X-Openride-Create-Key` or `Authorization: Bearer` | 201 `{"event": EventPublic, "admin_token"}` (+ `"invite_code"` for a private ride); 400, 401, 403, 409, 413, 429 |
| `GET /api/events/{id}` | | `{"event": EventPublic, "phase", "server_now"}`; 404 |
| `PATCH /api/events/{id}` | update body, `X-Openride-Admin: <admin_token>` | `{"event"}`; 400, 403, 404, 409 |
| `DELETE /api/events/{id}` | `X-Openride-Admin` | 204 (cancel; delete if already finished/cancelled); 403, 404 |
| `POST /api/events/{id}/hide` | `{"hidden": bool, "reason"}`, `X-Openride-Create-Key` | `{"hidden"}` (the server owner hides an event from everyone); 403 |
| `POST /api/events/{id}/bans` | `{"rider_id", "reason", "ban": true}`, `X-Openride-Admin` | `{"banned": [ids]}`: the organiser removes a rider (entry gone, or DNF) and bans them from the event (`"ban": false`: only removes; 404 if not entered); 403, 404 |
| `DELETE /api/events/{id}/bans/{rider_id}` | `X-Openride-Admin` | `{"banned"}` |
| `POST /api/events/{id}/entries` | `{"profile": RiderProfile dict, "category": "B" \| null, "invite": code (private rides), "credential": optional}`, `Authorization: Bearer` (rider key or accounts token) | 201 `{"entry": EntrantPublic, "entry_token", "rider_id", "allowed_categories", "start_offset_s": n \| null}` (+ `"rider_key"` when it made the rider); 400, 401, 403, 404, 409, 429 |
| `DELETE /api/events/{id}/entries/{rider_id}` | `X-Openride-Entry: <entry_token>` | 204; 403, 404 |
| `GET /api/events/{id}/live` | | `live()`: `{"phase", "t", "server_now", "field", "riders"}` |
| `GET /api/events/{id}/results` | | Results; 404 until finished |
| `GET /api/routes/{rid}?hash=sha256:...` | | route data (like the relay): with `hash` (the event's `route_hash`) exactly that road, whose id must be `rid`; without it the newest coming event's route with that id, else an old by-id route; 404 |
| `GET /api/race/ws` | websocket | below |

Event ids match `^[a-f0-9]{12}$`, route ids `^[a-f0-9]{6,32}$`, rider ids
`profiles.PROFILE_ID`; anything else is 404. `phase` = `"waiting"` (waiting room open),
`"racing"`, `"finished"`, or null (not active).

### Websocket `/api/race/ws`

JSON text messages. The client's first message must be `hello` within 10 s.

client → hub:

| type | fields | notes |
|---|---|---|
| `hello` | `event_id`, `role` (`rider`/`spectator`), `rider_id`, `token` (entry token, riders), `proto`, `route_hash` (riders: the fingerprint of the road they ride) | `protocol.clean_hello`. Bad (also a malformed `route_hash`): close 4400; unknown event 4404; bad token 4401; replaced by a newer connection of the same rider 4409; `route_hash` not the event's 4412 (`WS_ROUTE_MISMATCH`, also sent to riders on the old road when the organiser changes the route before the start) |
| `state` | `rider`: `{state, distance, speed_kmh, power, cadence, hr, elapsed}` | riders only, every SEND_EVERY (0.5 s); `protocol.clean_rider_state` then `engine.update_real` |
| `ping` | `c`: client time.time() | answered with `pong` |
| `withdraw` | | rider abandons (DNF / entry removed before the start) |
| `say` | `preset`: a key of `policy.PRESETS` | riders only; one every `say_every_s` (5 s); bad preset / too soon: `error` (the socket stays open) |

hub → client:

| type | fields | when |
|---|---|---|
| `welcome` | `proto`, `event` (EventSummary), `phase`, `server_now`, `role`, `rider_id`, `start_offset_s` (rider; null until known) | after a good hello |
| `field` | `riders`: [FieldEntry] | after welcome if the waiting room is open; whenever the field changes (sign-ups, the start) |
| `tick` | `phase`, `t` (race clock, s since the gun; negative before), `server_now`, `riders`: [TickRow] sorted by pos | every BROADCAST_S (0.5 s) while waiting or racing |
| `pong` | `c` (echo), `s` (server time.time()) | reply to ping |
| `results` | `results`: Results | once, when the race closes (and after welcome if already finished) |
| `cancelled` | `reason` | the event was cancelled |
| `say` | `rider_id`, `preset`, `server_now` | a rider's preset message, to everyone on the event |
| `error` | `message` | before closing with a 44xx code |

**Clock sync**: the client sends `ping` 3 times on connect and every 10 s; offset =
`s - (c + rtt/2)` from the sample with the smallest rtt of the last 8. The countdown and
the rider's start use `start_at + start_offset_s - offset` in local time. In-process:
offset 0, no pings.

**In-process (LocalRaceClient)**: `hub.subscribe(eid, send, rider_id, token)` delivers the
same dicts to `send`; `RaceFeed.send_state` calls `hub.rider_state(eid, rider_id, state)`.

### Same road for everyone

A rider's speed comes from their own openride's gradients, so every rider must ride the
very same road. A route id alone does not ensure it (a stale or edited local copy keeps its
id), so roads are compared by **fingerprint**: `route.route_fingerprint(data)` =
`"sha256:<hex>"` over exactly what riding uses: every point in order (lat/lon rounded to
1e-6 degree, elevation and distance to 0.01 m, as integers), the loop flag, and
`ROUTE_FORMAT` with the load-time grade parameters (`GRADE_WINDOW_M`, `MAX_GRADE`). Name,
description, place, DEM heights (drawing only) and timestamps are left out. Bump
`ROUTE_FORMAT` whenever openride would ride the same stored points differently.

- **Hub.** Routes are stored by fingerprint (`<data>/routes/sha256/<hex>.json`,
  `route.RouteBlobs`, re-checked on every read), never by id: two creators' different routes
  with one id never share a copy. A create (or a `PATCH` before the start) that sends a route
  races exactly that route; one that only names a known id uses the newest coming event's
  route with that id. The event keeps `route_hash` (public), its results too. Events from
  before fingerprints (no `route_hash`) still use `<data>/routes/<id>.json`, unchecked
  (logged).
  Stored routes no event refers to (a deleted event, a road replaced before the start)
  are deleted by an hourly sweep once their file is older than `route_keep_days` (policy
  setting, default 30; 0 keeps them all). By-id files are never swept.
- **Joining** (`RaceController._race_route`): our route `route_id` is ridden only when its
  fingerprint is the event's. Otherwise the server's copy is fetched with `?hash=`, its
  fingerprint checked (a mismatch is refused, 502: not riding it) and saved as a separate
  local route `"<name> (race copy)"` (id from the fingerprint, `copy_of` = the original id
  and hash). The rider's own routes are never overwritten; a copy of the same road is
  reused. Old events: copied by id only when missing, as before.
  Joining records the road's fingerprint and start time with the entry token. In the
  Routes tab copies are listed last ("Race and group copies", each tagged) with **Remove
  copies** (`POST /api/routes/remove-copies`): it deletes copies only (`copy_of`), never
  the rider's own routes, and keeps the road of a race we are signed up for and joined
  that started less than 12 h ago or is still to come, and the route being ridden.
- **Feed.** A rider's hello carries `route_hash`; another road closes 4412 and the race
  panel shows "Your copy of the route differs from the race's; re-join to download it".
  Spectators are not checked. A hello without `route_hash` (openride before fingerprints)
  is accepted and logged with the openride version the hello names (`client`, sent since
  this change; "unknown" before), so an operator can tell when no old openride is left;
  `openride race-server --require-route-hash` then refuses such hellos (4412, "needs a newer
  openride").
- **Group rides** (`group.py`): each rider's state carries `route_hash`; riders are on the
  same road when fingerprints match (ids only when one has none). *Ride with* checks the
  host's route against the fingerprint and keeps a `"<name> (group copy)"` when ours
  differs; a relay keeps routes by fingerprint (`GET /api/routes/{id}?hash=`).

## Access, limits and abuse (`auth.py`, `policy.py`)

**Identity.** A race server identifies riders with one `Authenticator` (`auth.py`),
chosen with `openride race-server --auth rider-key|accounts`:

- `rider-key` (default): a rider's first sign-up (or `POST /api/riders`) makes them a rider
  id `rk-<12 hex>` and a secret rider key `rk_...` (stored hashed, `<data>/rider_keys.json`);
  openride keeps both per server in `race_tokens.json` and sends the key as
  `Authorization: Bearer`. Names are what riders type, within the text rules.
- `accounts`: riders sign in to openride accounts (`--accounts-url URL`); openride sends its
  accounts app token, and the race server asks the accounts service
  (`POST /api/introspect`, header `X-Openride-Introspect-Key` from
  `OPENRIDE_ACCOUNTS_INTROSPECT_KEY`) who it is. Answers are cached 30 s (valid) / 10 s
  (invalid); the accounts service down = 503. A disabled account answers inactive, and
  the cache is skipped where it matters: a rider's websocket hello carries their token
  (`auth`) and is checked afresh (another account's or an inactive one closes 4401, and
  so does a hello without one). The entry token is checked first, so the accounts service
  is only asked for an entrant's hello, at most SIGN_IN_CHECKS_PER_MIN per address (then
  1013); refused hellos count as failed requests (strikes). At the gun every connected
  rider's token is checked again, an inactive account withdrawn (DNF) and dropped. The rider id is `acct-<n>` and the name the
  account's. A ProfileStore keyed by `acct-<n>` gives those riders their stored numbers.
  openride only sends its token to a race server whose `accounts_url` matches its own
  `accounts_url` setting.

**Who may create what.** The public calendar takes events from organisers only: the
create key's holders, riders whose id is in the policy's `organisers` (or
`--organiser ID`), and the in-process hub's own openride. Any identified rider may create
a *private ride*: unlisted (not in `GET /api/events`, the counts or `info`), joined with
its 8-character invite code, at most `private_max_riders` (20) real riders and
`private_max_bots` (50) bots, at most `private_upcoming_per_rider` (3) upcoming per rider
and `private_per_day_per_address` (10) created per address a day. Visibility can't change
after creation.

**Server limits** (409 with a message saying which): at most `max_bots_per_event` (100)
bots in an event, `max_live_races` (50) races and `max_total_bots` (2000) bots running at
any one time (checked over each event's expected duration), events at most
`max_ahead_days` (90) ahead. With `enforce_categories` riders race their own W/kg
category or a harder one.

**Text.** Rider names (2-24 characters), event names (3-80) and descriptions: no web
addresses or handles, no words from `race/banned_words.txt` (or the policy's
`banned_words_file`), matched as whole words case-insensitively, through look-alike
digits (`sh1t`), repeated letters and spelled-out letters (`f u c k`); "Scunthorpe" passes.

**Messages.** No free text: riders send a preset (`policy.PRESETS`: "Ride on", "Nice
pull!", ...) over the race socket, one every 5 s. The UI shows the latest per rider in the
race panel and as a bubble on their leaderboard row; muting a rider is local (browser
storage).

**Plausibility.** Each real rider's reports pass `policy.Plausibility`: speed over 120 km/h,
power over 25 W/kg averaged over 5 s or 7 W/kg over 20 minutes, or a distance jump the
speed can't explain are capped, and the rider is flagged: their result rows carry
`"under_review": true` and the results `"review": {rider_id: [reasons]}`; the flag is
logged to the moderation log. Big weight (2 kg) or FTP (10%) changes between sign-ups are
allowed once a day (429 otherwise).

**No-shows.** Signing up and not starting 3 times in 30 days blocks sign-ups for 7 days
(`<data>/noshows.json`).

**Moderation.** The organiser of an event removes and bans riders from it (`POST
/api/events/{id}/bans`; banned riders can't sign up, subscribe or send messages; openride's
Events tab: *Riders* on the event's card). The server owner bans riders (by id) and
addresses (or networks, `10.0.0.0/8`) from the whole server and hides events: on the admin
pages (below), with `openride race-server ban|unban|hide|unhide TARGET [--reason ...]`, or
by editing `<data>/moderation.json` (re-read when it changes; `details` holds each ban's
reason, author and optional `until`, a unix time after which it no longer counts;
`organisers` adds to the policy's). Every action, and every plausibility flag, is appended
to `<data>/moderation.log.jsonl` (never rewritten). A flag also goes to
`<data>/reviews.json` with its evidence (reports, weight, peak power, best 5 s and 20 min
W/kg, top speed, biggest distance jump) until an admin decides.
An address that keeps failing (401/403, or 4xx on writes: 10 strikes in 10 minutes) is
slowed down, then refused (429) after 60.

**Policy file.** `openride race-server --config policy.json` overrides any of the
defaults above (`policy.Policy` field names; unknown keys are an error).

### Admin pages (`admin.py`)

`/admin` on the race server: server-rendered HTML (no script; CSP `default-src 'none';
style-src 'self'; form-action 'self'`, frame-ancestors none, no-store), every value escaped,
a CSRF token (per admin session) in every form.

| page | what |
|---|---|
| `/admin` | dashboard: live races / `max_live_races`, bots racing / `max_total_bots`, riders and spectators connected, waiting rooms, upcoming events (how many private), results under review, hidden events, bans; the last moderation lines |
| `/admin/events?q=&status=` | every event, private and hidden ones too; `q` matches an id prefix, the name, the organiser's name or the owner id |
| `/admin/events/{id}` | details and riders; POST `.../hide` (`hidden`, `reason`), `.../cancel` (`reason`, `confirm=yes`; cancel_reason "cancelled by the race server"), `.../entrants` (`rider_id`, `action` remove \| ban \| unban, `reason`) |
| `/admin/reviews` | pending flags with reasons and evidence; POST `/admin/reviews/decide` (`event_id`, `rider_id`, `decision` clear \| disqualify, `note`): the stored results change (`under_review` off and the `review` entry gone; disqualified: see ResultRow) |
| `/admin/bans` | server bans; POST (`target` rider id or address/network, `action` add \| remove, `reason`, `days` empty = no end). A new rider ban closes their connections at once |
| `/admin/organisers` | the policy's organisers (read-only) and added ones; POST (`rider_id`, `action` add \| remove) |
| `/admin/limits` | the effective Policy and the built-in limits, read-only (change `--config` and restart) |
| `/admin/log?kind=&rider=&event=` | the moderation log, newest first (at most 300, from the last 4 MB) |

Log actions: `ban`, `unban`, `hide`, `unhide`, `event_ban`, `event_unban`, `event_remove`,
`event_cancel`, `review`, `review_clear`, `review_disqualify`, `organiser_add`,
`organiser_remove`, `admin_login`, `admin_login_failed`, `admin_logout`; `by` is
`admin <id>` (`admin-key` or `acct-<n>`), `organiser`, `command line` or `server owner`.

**Who is an admin.** With rider keys: whoever has the admin key (`--admin-key` or
`OPENRIDE_RACE_ADMIN_KEY`, at least 24 characters; compared in constant time as SHA-256
digests). With `--auth accounts`: the accounts given with `--admin acct-<n>`, signing in
through the accounts service's connect flow, which was the simplest secure option: the race
server sends the browser to `{accounts}/connect/openride?redirect_uri={--public-url}/admin/callback&state=S`
(state also in a Lax, HttpOnly cookie on `/admin`), the accounts service shows the callback
only if it is listed in its `OPENRIDE_ACCOUNTS_SERVER_CALLBACKS` and only to an account with
two-step login and a login from the last 15 minutes, and the race server trades the
one-time code (2 minutes, once, bound to that callback) at `POST /api/connect/token` for
`{"id", "name", "server": true, "two_step": true}`; for a server callback no app token is
made (an answer with a token is revoked at once and refused). Introspection was the other
option, but it needs a token in hand, i.e. a long-lived app token for the admin. The key is
ignored on accounts servers.

Either way the browser gets a random session cookie (`openride_race_admin`, `__Host-` over
https, HttpOnly, SameSite=Strict, 30 minutes). The server keeps only its SHA-256, the
admin and the form token in `<data>/admin_sessions.json` (mode 600), so a restart keeps
admins signed in; on start-up expired sessions are dropped, all of them when the admin key
(the file keeps a hash of it) or the sign-in kind changed, and an account's when it is no
longer listed with `--admin`. Since SameSite=Strict cookies don't come along on a redirect that
started on the accounts site, the callback answers with a page that moves on to `/admin`
itself (`Refresh: 0`). Sign-ins: 10 failures per address in 15 minutes block it (also the
right key), 30 attempts of any kind likewise; each failure is logged with the address.
Without a session a page redirects to `/admin/login` and a POST gets 403; a wrong or missing
CSRF token gets 403. With neither a key nor admins the pages answer 404.

**Privacy.** Public endpoints and race messages carry rider ids, names, categories, W/kg,
kit colours and race positions, never weights, FTPs, entry/admin tokens, rider keys or
invite codes (`tests/test_race_access.py::test_privacy_public_endpoints` walks them all).

## Client (`client.py`, `server.py`, `session.py`, `config.py`)

New settings (config.Settings):

```python
race_server_url: str = ""     # the central race server (`openride race-server`); "" = in-process
race_create_key: str = ""     # the server's create key, if it has one
profile_store: str = "json"   # profiles.load_store spec: json | json:PATH | python:module:factory
profile_id: str = ""          # this rider's profile id; generated ("local-" + 12 hex) and saved on first use
race_category: str = ""       # preferred category when signing up ("" = from W/kg)
accounts_url: str = ""        # openride accounts service ("" = no online account)
```

Signing in (`account.py`): `GET /api/account/connect` sends the browser to
`{accounts_url}/connect/openride?redirect_uri=http://127.0.0.1:{port}/api/account/callback&state=S`;
the callback trades the code (`POST /api/connect/token`) for an app token kept in
`<home>/account.json` (mode 0600), never in settings.json or the browser.
`DELETE /api/account` revokes it (`POST /api/token/revoke`) and deletes the file.

This rider's profile: `store.get(settings.profile_id)` or else
`profile_from_settings(settings, settings.profile_id)`. In-process hub:
`RaceHub(config.home() / "race", load_store(settings.profile_store))`, started with the app.
Tokens: `<home>/race_tokens.json`.

### Browser API (local openride)

| method & path | body | answer |
|---|---|---|
| `GET /api/race` | | `{"server": url \| "", "local": bool, "status", "error", "profile": RiderProfile dict, "joined": {event_id, role, category} \| null, "auth", "accounts_url", "account": {signed_in, name, url}, "me": {id, name, organiser} \| null}` |
| `GET /api/race/invite/{code}` | | `{"event" + "me", "server_now"}` for a private ride's invite code |
| `POST /api/race/events/{id}/ban` | `{"rider_id", "reason", "ban"}` | as the server's bans (uses the kept admin token); the Events tab's *Riders* list (organisers) |
| `GET /api/account` / `DELETE` | | `{"configured", "signed_in", "id", "name", "url"}` / sign out |
| `GET /api/account/connect`, `/api/account/callback` | | the sign-in redirects; back to `/?account=connected\|denied\|failed` |
| `GET /api/race/events?status=` | | `{"events": [EventSummary + "me": {"signed_up", "category", "admin"}], "server_now"}` |
| `POST /api/race/events` | create body (route data added from the local RouteStore) | `{"event", "admin": true}`; admin token kept locally |
| `GET /api/race/events/{id}` | | `{"event", "phase", "server_now", "me": {"signed_up", "category", "admin", "allowed_categories"}}` |
| `PATCH /api/race/events/{id}` / `DELETE` | update body | as the server (uses the kept admin token; 403 without) |
| `POST /api/race/events/{id}/signup` | `{"category": optional, "invite": optional}` | `{"entry", "allowed_categories"}` |
| `DELETE /api/race/events/{id}/signup` | | `{}` |
| `POST /api/race/events/{id}/join` | | `{"event", "route_id", "out_and_back", "start_at_local"}`; `route_id` is the local route ridden: ours, or a race copy (*Same road for everyone*); a RideSession made (state ready); `{"type": "session", ..., "race": true}` broadcast as for start_route |
| `POST /api/race/events/{id}/spectate` | | same shape; no session |
| `POST /api/race/leave` | | `{}` (rider still racing: withdraw) |
| `GET /api/race/events/{id}/live` | | live() |
| `GET /api/race/events/{id}/results` | | Results |

Errors from the race server pass through as `{"error"}` with the same status (503 when
the server can't be reached). Browser `/ws` commands: `{"cmd": "race_follow", "id": rider_id | null}`,
`{"cmd": "race_say", "preset": id}` (answered `{"type": "race_said", "ok", "message"}`).
`GET /api/race/events` also lists the private rides we created or entered (known from
`race_tokens.json`), with `me.invite` for their organiser. RaceView carries `messages`
(`[{rider_id, name, preset, text, age_s}]`, the last 8 s) and `presets`.

### Riding a race

1. `join` → RideSession on the event's route at distance 0, state `ready` (waiting room).
2. Ticker (4 Hz): when `time.time() >= controller.my_start_local()` and the session is
   `ready` → `session.start()`. Before that the trainer is free-riding at the start line.
3. Every tick: `controller.feed_session(snapshot)`; `session.draft_target =
   group.draft_saving(controller.draft_gaps(session.distance))` (instead of the group
   ride's); `snapshot["race"] = controller.view(session.distance)`.
4. Finish: the session finishes at `event.distance_m` (session.py: a `finish_at` distance
   for loops with laps; non-loops already finish at the route end). The activity summary
   gets `"race": {"event_id", "event_name", "format", "category", "pos", "cat_pos", "of",
   "time_s", "points", "kom", "server"}` (from the last tick; rewritten in the saved
   activity when `results` arrive).
5. `end` during a race withdraws (DNF). Pausing does not stop the race clock.
6. Spectating: no session; the ticker broadcasts `{"type": "race", ...RaceView}` every
   0.5 s instead.

### RaceView (`snapshot["race"]`, or the `race` message when spectating)

```json
{"event": EventSummary, "role": "rider", "phase": "racing", "status": "connected", "error": "",
 "t": 1043.2, "server_now": 1765563443.2, "countdown_s": -1043.2,
 "me": "u-42", "follow": "u-42", "subject_distance": 10230.0,
 "riders": [RaceRider, ...],
 "results": null}
```

RaceRider = FieldEntry ∪ TickRow ∪ `{"color": category colour, "me": bool, "gap_m":
distance - subject_distance}`, every competitor, sorted by `pos`. `countdown_s` = seconds to
my start (rider) or the gun (spectator), negative after. `follow` = the rider the camera
follows: `race_follow` id, else me, else (spectator) the overall leader. `results` is set
once the race is finished. Before the field exists, `riders` is the entrants with state
`waiting`.

## UI (`web/`)

- **Events tab** (menu): calendar in three groups, Upcoming / Live / Finished (from
  `GET /api/race/events`); a card per event: name, format badge, route, distance, laps,
  local start time and countdown, riders per category (category colours). Actions: Sign up
  (category select limited to `allowed_categories`), Withdraw, Ride (signed up and
  `waiting_open` or live), Watch, Results, Edit/Cancel (admin).
- **Create event** form: name, route (local routes), out and back, format, start
  (`datetime-local` → epoch), laps (loop routes), categories table (A-D defaults: W/kg
  range, bots, start offset), bot difficulty (easy/normal/hard), drafting (road),
  TT interval, timing points (`"auto"` default, or edit: kind, name, km).
- **Waiting room**: on join/spectate before the gun: big countdown (`countdown_s`), the
  field by category, my start time (TT).
- **3D**: when `race` is present draw `race.riders` instead of `group` (`world.setRace`):
  riders racing (and finished/waiting riders near the subject), within ±2 km of the
  subject; positions by `gap_m`; kit = `kit` or `groupKit(id)`; name-tag stripe =
  category colour. **Level of detail**: full rider model for the nearest 24, a simple
  low-poly figure with `THREE.InstancedMesh` (one draw call) for the rest up to 150; name
  tags for the nearest 12 plus me and the followed rider. ~100 riders must stay smooth.
- **Leaderboard panel** (riding and spectating): Overall + one tab per category; rows:
  pos, colour dot, name (escaped), gap (`gap_s` as +m:ss, or distance), road: points / KOM
  columns; me highlighted. Click a row → `race_follow` → the camera follows that rider
  ("back to me" button while riding).
- **Spectator mode**: Watch opens the route with no session; the camera follows
  `follow`; the ride screen (the figures and panels over the 3D view) shows the followed rider's speed / power / W/kg from their row.
- **Mini elevation profile**: the route profile with a dot per racing rider (category
  colour, `distance mod lap`), me larger, timing points marked.
- **Results page**: tabs Overall / categories / Points / KOM / timing points, from
  `GET /api/race/events/{id}/results`.
- Always escape names and event text (`esc()`).

## Decisions made while building

Readings of points the contract left open (each is also in its module's docstring).

**Engine / bots**
- Closing is per category (above): with one clock for the whole race, a slow category on a
  hilly course was all DNF before its first rider could finish.
- `BotContext` has three more fields with defaults: `altitude` (air density), `course` (a
  grade histogram for time-trial pacing) and `lap_m`. `BotBrain` exposes `aggression`,
  `sprinter`, `climber` (set by the engine from the whole field), `w`, `w_max`, `mode` and a
  `power_for()` helper. Tuned numbers: bridging at 1.15 ftp, followers up to 1.2 ftp to hold
  an opening wheel, a neutral first minute and a ramp-up over the second, pulls of 15-40 s
  with swing-offs at 0.4 ftp; riders level with each other draft as if 0.8 m behind.
- Time-trial start order: a category starts at its `start_offset_s` or, if later, one
  interval after the previous category's last starter. A late TT entrant gets the next free
  slot after every starter and at least 30 s from now.
- `gap_s` is interpolated in the reference rider's 50 m track; where it has no point there
  yet, the last common 50 m mark is used. Never negative; TT racers always get one.
- A real rider finishes on a report within 1 m of the race distance, or a `"finished"`
  report within 10 m. Their timing-line crossings come only from their reports; between
  reports the leaderboard extrapolates them, never past the line. In a TT, timing points
  appear in the results with kind `"split"`.

**Hub**
- In the waiting room the hub builds a *preview* engine (never ticked) over the entrants and
  bots: its `field()` gives start offsets before the gun (time-trial slots too), its `rows()`
  the waiting `tick` rows, and `welcome.start_offset_s` comes from it. So a rider knows their
  TT start before the gun. The engine constructor must stay cheap and side-effect free.
- A race that was live when the hub stopped is cancelled with `cancel_reason: "interrupted"`
  (engines live in memory). "missed" is applied at every scheduler step.
- `phase` is `"finished"` for any finished event, also after its engine is dropped.
- Sign-up rejects rider ids starting with `bot-` and ids the ProfileStore holds as bots;
  `is_bot` is forced false for real riders.
- Websocket: an unknown rider in a rider hello closes 4401; a full event, or a socket 200
  messages behind, closes 1013. `withdraw` after the finish gets an `error` (HTTP: 409).
  `PATCH /api/events/{id}` may carry a `"route"` (the local server sends ours whenever
  the body names a route, so an edited route is raced as it is now).
- Routes are content-addressed rather than refusing a create whose route id exists with
  other content: an organiser who edits a route and makes a new event with it is not
  blocked, and no event's road can change under it.

**Client / local server**
- A bare race server address on the local network (`192.168.1.20`) means port 8768.
- Our start offset comes from, in order: our entry in the latest `field` (time-trial slots
  move as riders sign up or withdraw), the welcome's `start_offset_s`, the sign-up's
  answer (late entries), the category's offset (road).
- Results from a remote server go through `client.clean_results` (every number typed,
  ids and categories matched, text bounded); race.js still escapes or `int()`s everything
  it puts in the page.
- `leave` withdraws only while the race is on and we have not finished; leaving the waiting
  room keeps the entry (`DELETE .../signup` un-signs). `leave` / `end` also stop and save the
  race ride and broadcast the usual `finished` message.
- The activity's `race.of` counts competitors overall, like `pos`.
- `GET /api/race` `status`: `"ok"`, `"unreachable"` (503, also an in-process hub that failed
  to start) or `"error"`.
- A changed `profile_store` setting reaches the in-process hub on the next race call (its
  `profiles` is swapped); live races keep running.
- The race server address, its create key and the preferred category are set in the
  Events tab (*Race server…*), saved in the settings.

**Access**
- Rider-key servers make the rider on their first sign-up, after every other check
  passed, so a refused sign-up leaves no rider behind. A rider who used a server before
  rider keys keeps their id: the old per-server credential still proves it (`legacy`).
- Without a create key or an organiser identity, a create defaults to a private ride; an
  explicit public one is 403. The in-process hub's own openride publishes freely.
- Capacity is checked against each event's expected duration (distance at about 25 km/h,
  the longest category start offset, time-trial slots and 10 minutes), not just its start.
- Plausibility caps power at the limit and marks the result; it does not remove the
  rider. Clearing a flag is left to the operator (the log says why).
- A rider banned from the event or the server can't subscribe (in-process 403; the socket
  closes with 4401 like a bad token).

**UI**
- The spectator's ride screen shows the followed rider's power, W/kg, speed, distance and time, and
  hides HR, cadence, grade and the trainer controls.
- Competitors are placed at their race `distance` (equivalent to `subject + gap_m`). Level of
  detail ranks riders by distance from the chase camera (riders behind it count 3x). Waiting
  riders line up six abreast at the start. Name tags closer than 6 m to the camera are hidden.
- `window.openride.mockRace({n, format, t, speedup})` watches a fake race (UI development).

## Pacers (local, no race server)

Pacers (`openride/pacer.py`, `web/pacer.js`) are the bots' little sibling for ordinary rides
(free ride, route, workout): up to 3 computer riders holding a target (watts, % FTP, W/kg,
speed, a solved finish time, the workout, a ProfileStore rider, or a replay of one of your
rides), simulated by the ride session at 4 Hz and sent in the `state` message as `pacers`.
They reuse the race pieces: `physics.BikeModel` (on your own mass, CdA and Crr, so their
speed is comparable with yours), `group.draft_saving` (drafting behind a pacer, when on),
`bots.BotBrain` with a time-trial `BotContext` (a "profile" pacer), and the race rendering
(rider.js `makeRider` with LOD, name tags). Pacers are not part of races: a race ride has
none, and nothing is sent to a race server. [riding.md](riding.md#pacers) has the details.
