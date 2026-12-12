# Rider profiles: plugging in a database

Everything in openride that needs to know about a rider (the race server signing riders
up, bot rosters, this rider's own entry) reads profiles through one small interface,
`ProfileStore` in `openride/race/profiles.py`. openride ships a JSON-file store. A
database-backed store is a Python class with the same methods; you point openride at it
with one setting, and nothing else in the code changes.

## Choosing the store

The spec is a string, `profile_store`:

| spec | store |
|---|---|
| `json` (default) | `JsonProfileStore(<home>/profiles.json)` |
| `json:/path/to/profiles.json` | a JSON file elsewhere |
| `python:package.module:factory` | `factory(home=<home>)` from any importable module |

- In openride (the app): `"profile_store"` in `~/.openride/settings.json`.
- On the race server: `openride race-server --profile-store python:mydb.openride:make_store`
  (its `home` is the server's data folder).
- In code: `from openride.race.profiles import load_store; store = load_store(spec)`.

`<home>` is openride's data folder (`OPENRIDE_HOME`, default `~/.openride`).

## The interface

```python
class ProfileStore(Protocol):
    readonly: bool

    def get(self, profile_id: str) -> Optional[RiderProfile]: ...
    def get_many(self, ids: Iterable[str]) -> dict[str, RiderProfile]: ...
    def list(self, *, is_bot: Optional[bool] = None, category: Optional[str] = None,
             limit: int = 1000) -> list[RiderProfile]: ...
    def save(self, profile: RiderProfile) -> None: ...      # optional
    def verify(self, profile_id: str, credential: str) -> bool: ...   # optional
```

- `get`: one profile, or `None` when the id doesn't exist (never raise for "not found").
- `get_many`: `{id: profile}` for the ids that exist; missing ids are left out.
- `list`: profiles matching **every** filter given. `is_bot` filters on the flag;
  `category` compares the profile's fixed `category` field case-insensitively (not the
  W/kg category). Sorted by name, at most `limit`. The race server uses
  `list(is_bot=True)` for bot rosters.
- `save`: insert or replace by id. A store openride may not write to sets
  `readonly = True` and raises `ReadOnlyStore` from `save` (or has no `save`: then
  `load_store` sets `readonly = True` for you).
- `verify` (optional, race servers): `True` when ``credential`` proves the caller is the
  rider ``profile_id`` (a password check, a signed token from your profile service, ...).
  Not needed with openride accounts (`acct-<n>` ids, below).
  A race server only lets a sign-up over the network use a stored profile when `verify`
  says so; without `verify`, stored riders can't sign up remotely (403) and must use the
  race server's own openride or another id. Never raise: return `False`.
- Calls are **synchronous** and made from the asyncio event loop, rarely (sign-up, race
  start, settings). Keep them fast: under ~100 ms, caching if the database is remote.
  They must be safe to call from any thread.
- Return `RiderProfile` objects. Build them with `RiderProfile.from_dict(row)`, which
  validates every field and raises `ProfileError` for a bad row: skip (and log) bad rows
  rather than failing the whole call.

## RiderProfile fields

| field | type | meaning |
|---|---|---|
| `id` | str, `^[A-Za-z0-9_.:-]{1,64}$` | stable and unique in the store; it is the rider's id in races and results (UUIDs and integer keys as strings fit) |
| `name` | str, 1-24 chars | shown on the road and on leaderboards (whitespace collapsed, cut at 24) |
| `weight_kg` | float, 30-200 (default 75) | the rider only |
| `ftp_w` | int, 50-600 (default 200) | functional threshold power: with weight, gives W/kg and the category |
| `bike_weight_kg` | float, 5-25 (default 8) | the physics uses weight_kg + bike_weight_kg |
| `category` | str or None, `^[A-Za-z0-9+]{1,8}$` | a fixed category id ("A".."D", or an event's own) that overrides W/kg when the event has it; None = from W/kg |
| `country` | str or None | ISO 3166-1 alpha-2 ("AU"), upper-cased |
| `kit_primary`, `kit_secondary` | str or None, `#rrggbb` | jersey colours; None = a colour picked from the id |
| `is_bot` | bool | a computer-controlled rider (a club's bot roster); real riders False |
| `extra` | dict, JSON, ≤ 4 KB | anything else (club, licence, avatar URL...), carried but not used by openride |

`profile.wkg` = ftp_w / weight_kg. `category_for(profile, categories)` picks a rider's
category in an event.

## An example

```python
# mydb/openride.py
from openride.race.profiles import ProfileError, ReadOnlyStore, RiderProfile


class DbProfileStore:
    readonly = True                       # openride only reads riders from the database

    def __init__(self, conn):
        self.conn = conn

    def _profile(self, row):
        try:
            return RiderProfile.from_dict(dict(row))
        except ProfileError:
            return None                   # a bad row is skipped, not fatal

    def get(self, profile_id):
        row = self.conn.execute("SELECT * FROM riders WHERE id = ?", (profile_id,)).fetchone()
        return self._profile(row) if row else None

    def get_many(self, ids):
        out = {}
        for i in ids:
            p = self.get(i)
            if p:
                out[p.id] = p
        return out

    def list(self, *, is_bot=None, category=None, limit=1000):
        sql, args = "SELECT * FROM riders WHERE 1=1", []
        if is_bot is not None:
            sql += " AND is_bot = ?"; args.append(int(is_bot))
        if category is not None:
            sql += " AND lower(category) = lower(?)"; args.append(category)
        sql += " ORDER BY lower(name), id LIMIT ?"; args.append(limit)
        return [p for p in map(self._profile, self.conn.execute(sql, args)) if p]

    def save(self, profile):
        raise ReadOnlyStore("profiles are managed in the database")


def make_store(home):
    import os, sqlite3
    conn = sqlite3.connect(os.environ["OPENRIDE_PROFILE_DB"], check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return DbProfileStore(conn)
```

Then `profile_store = "python:mydb.openride:make_store"`. Pass connection details through
environment variables or files under `home`: the spec has no room for secrets, on purpose.

## How openride uses the store

- **This rider** (the app): `store.get(settings.profile_id)`; if there is none, a profile
  is made from the app's settings (`profile_from_settings`). With a database, give the
  rider's database id as `profile_id` in settings.
- **Race server sign-up**: the rider's openride sends its profile, but the race server
  decides who the rider is (see "Access, limits and abuse" in [racing.md](racing.md)).
  If the server's store has that rider id, the **stored** profile is used instead (the
  database is authoritative for weight, FTP and category). Riders the store doesn't know
  race with what they sent.
- **Key your profiles by the race server's rider id.** With
  `openride race-server --auth accounts`, a rider signed in to openride accounts is
  `acct-<n>` (`<n>` the account's number, the `id` that the accounts service's
  `/api/me` and `/api/introspect` return): a database that keys its profiles by that id
  gets them used with no `verify` at all, because the accounts service already proved
  who the rider is. On a `rider-key` server (the default) riders are `rk-<12 hex>`, made
  by the server; there a stored profile needs its own id and a `verify` that checks the
  credential the rider's openride sends.
- **Bots**: at the start of a race, `list(is_bot=True)` gives roster bots, placed in each
  category by `category_for`; generated bots fill the rest.
- The numbers are copied into the event entry at sign-up; later profile changes don't
  alter a race already entered.

Test your store with the same checks openride's JSON store passes:
`tests/test_race_profiles.py` (`test_json_store_save_get_list` shows the expected
behaviour).
