"""User settings and data directories.

Everything lives under ``~/.openride`` (override with the OPENRIDE_HOME
environment variable): settings.json, imported routes, recorded activities
and the map/elevation tile cache.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .look import clean_look
from .zones import HR_DEFAULT, HR_RANGE, POWER_DEFAULT, POWER_RANGE, clean_edges


def home() -> Path:
    p = Path(os.environ.get("OPENRIDE_HOME", Path.home() / ".openride"))
    p.mkdir(parents=True, exist_ok=True, mode=0o700)    # settings and tokens: this user only
    return p


def _chmod(path: Path, mode: int) -> None:
    try:
        if path.exists() and (os.stat(path).st_mode & 0o777) != mode:
            os.chmod(path, mode)
    except OSError:      # not ours, or a file system without modes
        pass


def write_private(path: Path, text: str) -> None:
    """Write ``path`` readable by this user only (0600), atomically: the secrets in it are
    never in a world-readable file, not even half written."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")   # made 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def routes_dir() -> Path:
    p = home() / "routes"
    p.mkdir(exist_ok=True)
    return p


def activities_dir() -> Path:
    p = home() / "activities"
    p.mkdir(exist_ok=True)
    return p


def workouts_dir() -> Path:
    p = home() / "workouts"
    p.mkdir(exist_ok=True)
    return p


def cache_dir() -> Path:
    p = home() / "cache"
    p.mkdir(exist_ok=True)
    return p


# Tile sources. Elevation must be in Terrarium encoding.
# Imagery URLs use {z}/{x}/{y}; swap them in settings.json for another provider.
DEFAULT_TILE_SOURCES = {
    "elevation": {
        "url": "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
        "ext": "png",
        "max_zoom": 15,
        "attribution": "Elevation: Mapzen Terrain Tiles (AWS Open Data), SRTM, USGS, others",
    },
    "imagery": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "ext": "jpg",
        "max_zoom": 18,
        "attribution": "Imagery: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    },
}


@dataclass
class Settings:
    # Rider & bike (used by the physics model)
    rider_weight_kg: float = 75.0
    bike_weight_kg: float = 9.0
    ftp_w: int = 200
    cda_m2: float = 0.32
    crr: float = 0.004
    drivetrain_efficiency: float = 0.97

    # Training zones (openride/zones.py): upper edges of each power zone but the last as
    # fractions of FTP (default Coggan's 7), and of the heart-rate zones as fractions of max
    # HR or threshold HR (hr_zone_basis "max" | "lthr"); max_hr / lthr 0 = not set
    power_zones: list = field(default_factory=lambda: list(POWER_DEFAULT))
    hr_zone_basis: str = "max"
    hr_zones: list = field(default_factory=lambda: list(HR_DEFAULT["max"]))
    max_hr: int = 0
    lthr: int = 0

    # Trainer behaviour
    trainer_difficulty: float = 0.5   # like Zwift's slider: fraction of the route grade felt
    # Virtual gears on a smart trainer: "equivalent_grade" sends the whole force of the
    # virtual gear (route grade, rolling and air drag at the road speed the gear gives) as one
    # grade, which every FTMS trainer honours; "scaled" (the old model) scales grade, crr and
    # cw by the gear, which trainers that ignore crr/cw (the Zwift Hub...) barely feel.
    virtual_shifting: str = "equivalent_grade"
    # Safety clamp in % on what is sent (after the gear): 20 % at 85 rpm in 36x15 already
    # takes ~1300 W, so it only bites in absurd cases; -10 % lets the trainer spin freely
    max_trainer_grade: float = 20.0
    min_trainer_grade: float = -10.0
    # The real gear your chain sits in while you use virtual gears (big ring / cog teeth).
    # Virtual gear ratios are felt relative to it; 36x15 = 2.40 makes gear 12 neutral.
    physical_chainring: int = 36
    physical_cog: int = 15
    # ERG at low cadence (openride/erg.py): ease the target when cadence drops below the
    # threshold so the rider doesn't stall against the trainer, then ramp back over
    # erg_ramp_s; workout step-ups are spread over erg_step_ramp_s (0 = at once)
    erg_ease: bool = True
    erg_low_cadence_rpm: float = 55.0
    erg_ramp_s: float = 5.0
    erg_step_ramp_s: float = 3.0

    # Ride assist (ride_assist.py): auto-pause stops the ride clock (moving time, the workout
    # timer, the recording) when you are stopped and not pedalling for auto_pause_s seconds,
    # never in races or group rides; a sensor that sends nothing for dropout_warn_s seconds
    # is named on the HUD and the gap is kept with the ride
    auto_pause: bool = True
    auto_pause_s: float = 3.0
    dropout_warn_s: float = 5.0

    # Route elevation: "auto" = GPX elevation if present else DEM, "gpx", "dem"
    elevation_source: str = "auto"

    # Route builder and climb library: road routing between the points you click. A BRouter
    # server (brouter.de, or your own) or an OSRM API URL (with /route/v1/ in it); "" =
    # straight lines only. routing_profile is BRouter's: fastbike, trekking, ...
    routing_url: str = "https://brouter.de/brouter"
    routing_profile: str = "fastbike"

    # Remembered devices (BLE addresses / ids; ANT+ devices as ant:<profile>:<device number>)
    trainer_address: str = ""
    hr_address: str = ""
    power_address: str = ""   # optional separate power meter (Cycling Power Service / ANT+ power)
    cadence_address: str = ""   # optional ANT+ speed / cadence sensor
    # recorded power: "auto" (the power meter while it reports, else the trainer), "power", "trainer"
    power_source: str = "auto"
    controls_address: str = ""    # Zwift Ride / Play / Click controller(s)
    controls2_address: str = ""
    # remap controller buttons, e.g. {"y": "skip"}; see openride/controls.py
    controller_buttons: dict = field(default_factory=dict)

    # Uploads: your own Strava API application (strava.com/settings/api) and/or an
    # intervals.icu API key (intervals.icu → Settings → Developer)
    strava_client_id: str = ""
    strava_client_secret: str = ""
    intervals_api_key: str = ""
    auto_upload_strava: bool = False
    auto_upload_intervals: bool = False

    # Network mode (`openride serve --lan`): devices other than this computer need this PIN
    network_pin: str = ""
    network_secret: str = ""
    scenery_from_osm: bool = True     # buildings, guardrails, bridges, road widths from OpenStreetMap
    # group rides: your name on the road, the code others need to join you, the last host you joined
    rider_name: str = ""
    group_code: str = ""
    join_host: str = ""
    join_code: str = ""
    relay_url: str = ""         # the relay for group rides over the internet (`openride relay`)

    # Races (docs/racing.md): the central race server (`openride race-server`); "" = races
    # run inside this openride (you against bots, no network)
    race_server_url: str = ""
    race_create_key: str = ""   # the race server's create key, if it has one
    # where rider profiles come from: json | json:PATH | python:package.module:factory
    # (docs/profiles-store.md: a database-backed store plugs in here)
    profile_store: str = "json"
    profile_id: str = ""        # this rider's profile id; made ("local-" + 12 hex) on first use
    race_category: str = ""     # preferred category when signing up ("" = from W/kg)
    # the openride accounts service to sign in to (`openride accounts`); "" = off. The
    # sign-in itself (an app token) is kept in account.json, not here (see account.py)
    accounts_url: str = ""

    # Street-level photos beside the 3D view: "off", "mapillary" or "google"
    street_provider: str = "off"
    mapillary_token: str = ""
    google_maps_key: str = ""

    # Aerial imagery on the terrain: "esri" (the tile_sources imagery URL) or "bing"
    # (Bing Maps Aerial through a free Cesium ion token, non-commercial use)
    imagery_provider: str = "esri"
    cesium_ion_token: str = ""

    tile_sources: dict = field(default_factory=lambda: json.loads(json.dumps(DEFAULT_TILE_SOURCES)))

    # Training & progress (optional): the Progress tab (power curve, FTP estimates, fitness
    # and form) and training plans. Off: nothing of it shows and nothing extra is computed.
    training_enabled: bool = False
    # Goals & achievements (motivation.py): weekly / monthly goals, achievements and the looks
    # they unlock. Off: none of it shows and nothing of it is computed.
    motivation_enabled: bool = True

    # Automatic weekly backups (backup.py): a full path to a folder ("" = off) and how many
    # to keep there. They never include API keys or tokens.
    auto_backup_dir: str = ""
    auto_backup_keep: int = 4

    # how your rider looks (jersey, kit, helmet, body, bike): see openride/look.py. Empty until
    # set (the app then fills it from the jersey colours it used to keep in the browser).
    look: dict = field(default_factory=dict)

    @property
    def system_mass(self) -> float:
        return self.rider_weight_kg + self.bike_weight_kg

    # ---- persistence -------------------------------------------------------
    @classmethod
    def load(cls) -> "Settings":
        path = home() / "settings.json"
        # API keys and the --lan secret are in there: make a file and folder written by an
        # older openride (0644 / 0755) private too
        _chmod(path.parent, 0o700)
        _chmod(path, 0o600)
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text())
                s.update(data)
            except (ValueError, OSError):
                pass
        return s

    def save(self) -> None:
        write_private(home() / "settings.json", json.dumps(asdict(self), indent=2))

    def update(self, data: dict) -> None:
        names = {f.name: f for f in fields(self)}
        for k, v in data.items():
            if k not in names:
                continue
            cur = getattr(self, k)
            if isinstance(cur, bool):
                v = bool(v)
            elif isinstance(cur, int) and not isinstance(cur, bool):
                v = int(float(v))
            elif isinstance(cur, float):
                v = float(v)
            elif isinstance(cur, str):
                v = str(v)
            elif k == "power_zones":
                v = clean_edges(v, POWER_DEFAULT, *POWER_RANGE)
            elif k == "hr_zones":
                v = clean_edges(v, HR_DEFAULT["max"], *HR_RANGE)
            elif k == "look":
                v = clean_look(v) if isinstance(v, dict) and v else {}
            elif isinstance(cur, dict):
                merged = dict(cur)
                merged.update(v or {})
                v = merged
            setattr(self, k, v)

    def to_dict(self) -> dict:
        return asdict(self)
