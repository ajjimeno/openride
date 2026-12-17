"""Import a route from a link: RideWithGPS, Strava, Komoot, or any GPX / TCX file on the web.

The local server fetches the link, never the browser, with limits: http(s) only, at most
``MAX_BYTES``, ``TIMEOUT_S`` in all, a few redirects, and never to this computer or the
local network (each address is checked before connecting, including after redirects, so
a link can't reach your router's admin page or a service on localhost).

* RideWithGPS: public routes and rides through their public GPX export
  (``/routes/<id>.gpx?sub_format=track``, ``/trips/<id>.gpx?sub_format=track``).
* Strava: routes and activities through Strava's API with your own connected Strava
  (Rider tab). The token is sent to www.strava.com only, never to any other site and never
  to the browser.
* Komoot: public tours through the tour data Komoot's own tour page loads; tours that need
  a sign-in can't be fetched: export the GPX on komoot.com and import the file.
* Anything else: the link must lead to a GPX or TCX file.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import time
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.sax.saxutils import escape

import aiohttp
from aiohttp.abc import AbstractResolver

from .i18n import CodedError
from .route import parse_time
from .routing import track_gpx

MAX_BYTES = 10 * 1024 * 1024
TIMEOUT_S = 30
MAX_REDIRECTS = 5
USER_AGENT = "simbici/0.1 (source-available indoor cycling; route import)"
STRAVA_API = "https://www.strava.com/api/v3"


class LinkError(CodedError):
    """Something the rider can act on (shown as is; ``code`` translates it in the browser)."""


# ------------------------------------------------------------------ addresses --
def is_public(ip: str) -> bool:
    """True for an address on the internet: not loopback, private, link-local (cloud metadata
    at 169.254.169.254), carrier-grade NAT, multicast, reserved or unspecified."""
    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return a.is_global and not (a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local
                                or a.is_private or a.is_unspecified)


async def _system_resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


class PublicResolver(AbstractResolver):
    """aiohttp's name lookups, refusing names that point at a non-public address (any one of
    them: a name with both a public and a private address is refused)."""

    def __init__(self, resolve: Callable[[str, int], Awaitable[list[str]]]):
        self._resolve = resolve

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        ips = await self._resolve(host, port)
        if not ips:
            raise LinkError(f"{host} has no address", "link_no_address", host=host)
        if not all(is_public(ip) for ip in ips):
            raise LinkError("links to this computer or your local network can't be imported", "link_local")
        return [{"hostname": host, "host": ip, "port": port, "family": socket.AF_INET6 if ":" in ip else socket.AF_INET,
                 "proto": 0, "flags": socket.AI_NUMERICHOST} for ip in ips]

    async def close(self) -> None:
        pass


def check_url(url: str) -> str:
    """The URL if it may be fetched at all (scheme, host, port, an address literal that's
    public); LinkError otherwise. Names are checked again when they are looked up."""
    url = (url or "").strip()
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        raise LinkError("that isn't a valid link", "link_invalid") from None
    if u.scheme not in ("http", "https"):
        raise LinkError("only http:// and https:// links can be imported", "link_scheme")
    host = (u.hostname or "").strip(".").lower()
    if not host:
        raise LinkError("that isn't a valid link", "link_invalid")
    if u.username or u.password:
        raise LinkError("links with a user name or password can't be imported", "link_credentials")
    if port is not None and not 1 <= port <= 65535:
        raise LinkError("that isn't a valid link", "link_invalid")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise LinkError("links to this computer or your local network can't be imported", "link_local")
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal and not is_public(host):
        raise LinkError("links to this computer or your local network can't be imported", "link_local")
    if not literal and re.fullmatch(r"[0-9.]+|0x[0-9a-f.x]+", host):   # 2130706433, 0x7f.1...
        raise LinkError("that isn't a valid link", "link_invalid")
    return url


class Fetcher:
    """GETs with the limits above. ``resolve`` is the name lookup (tests replace it)."""

    def __init__(self, resolve: Callable[[str, int], Awaitable[list[str]]] = _system_resolve,
                 max_bytes: int = MAX_BYTES, timeout_s: float = TIMEOUT_S):
        self.resolve = resolve
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s

    def session(self) -> aiohttp.ClientSession:
        conn = aiohttp.TCPConnector(resolver=PublicResolver(self.resolve), use_dns_cache=False, ssl=True)
        return aiohttp.ClientSession(connector=conn, timeout=aiohttp.ClientTimeout(total=self.timeout_s),
                                     headers={"User-Agent": USER_AGENT})

    async def get(self, url: str, headers: Optional[dict] = None) -> tuple[int, str, bytes]:
        """(status, final URL, body). ``headers`` go to the first URL only: a redirect to
        another site never gets them."""
        try:
            async with self.session() as http:
                return await asyncio.wait_for(self._get(http, url, headers), self.timeout_s)
        except LinkError:
            raise
        except (asyncio.TimeoutError, TimeoutError):
            raise LinkError("the site took too long to answer", "link_timeout") from None
        except aiohttp.ClientConnectorError as e:
            if isinstance(getattr(e, "os_error", None), LinkError):
                raise e.os_error from None
            raise LinkError("couldn't reach the site (offline?)", "link_unreachable") from None
        except (aiohttp.ClientError, OSError) as e:
            inner = e.__cause__ or e.__context__
            if isinstance(inner, LinkError):
                raise inner from None
            raise LinkError(f"couldn't download the link ({type(e).__name__})") from None

    def _too_big(self) -> LinkError:
        mb = self.max_bytes / (1024 * 1024)
        size = f"{mb:g} MB" if mb >= 1 else f"{self.max_bytes // 1024} KB"
        return LinkError(f"the file is larger than {size}", "link_too_big", size=size)

    async def _get(self, http, url, headers):
        origin = None
        for _ in range(MAX_REDIRECTS + 1):
            url = check_url(url)
            host = urlsplit(url).hostname
            send = headers if origin is None or origin == host else None
            origin = origin or host
            async with http.get(url, headers=send or {}, allow_redirects=False) as r:
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = urljoin(url, r.headers["Location"])
                    continue
                if r.content_length is not None and r.content_length > self.max_bytes:
                    raise self._too_big()
                body = bytearray()
                async for chunk in r.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > self.max_bytes:
                        raise self._too_big()
                return r.status, str(r.url), bytes(body)
        raise LinkError("too many redirects", "link_redirects")


# ------------------------------------------------------------------- providers --
def classify(url: str) -> tuple[str, dict]:
    """("ridewithgps"|"strava"|"komoot"|"file", details) for a link."""
    u = urlsplit((url or "").strip())
    host = (u.hostname or "").lower()
    path = u.path
    if host == "ridewithgps.com" or host.endswith(".ridewithgps.com"):
        m = re.match(r"^/(routes|trips)/(\d+)", path)
        if m:
            return "ridewithgps", {"kind": m.group(1), "id": m.group(2),
                                   "privacy_code": (parse_qs(u.query).get("privacy_code") or [""])[0]}
    if host in ("strava.com", "www.strava.com"):
        m = re.match(r"^/(routes|activities)/(\d+)", path)
        if m:
            return "strava", {"kind": m.group(1), "id": m.group(2)}
    if host == "strava.app.link":
        raise LinkError("that's a Strava app share link: open it, then copy the strava.com/routes/... "
                        "or strava.com/activities/... address from the browser", "link_strava_app")
    if re.fullmatch(r"(www\.)?komoot\.(com|de)", host):
        m = re.search(r"/tour/(\d+)", path)
        if m:
            return "komoot", {"id": m.group(1), "share_token": (parse_qs(u.query).get("share_token") or [""])[0]}
    return "file", {}


def looks_like_track(body: bytes) -> bool:
    head = body[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return head.startswith(b"<") and (b"<gpx" in body[:8192].lower() or b"<trainingcenterdatabase" in body[:8192].lower())


def komoot_track(body: dict) -> tuple[str, list]:
    """(name, [(lat, lon, ele)]) from Komoot's tour JSON."""
    try:
        items = body["_embedded"]["coordinates"]["items"]
        pts = [(float(p["lat"]), float(p["lng"]), float(p["alt"]) if p.get("alt") is not None else None) for p in items]
    except (KeyError, TypeError, ValueError):
        raise LinkError("Komoot didn't share this tour's track: open it on komoot.com, "
                        "choose Download → GPX file, and import the file", "link_komoot_private") from None
    return str(body.get("name") or ""), pts


def points_gpx(name: str, pts: list, times: Optional[list] = None) -> bytes:
    """A GPX with elevation when every point has one (else none: terrain data fills it), and
    each point's time (seconds since 1970) when ``times`` has one for every point."""
    if pts and (all(len(p) > 2 and p[2] is not None for p in pts) or times):
        tl = times if times and len(times) == len(pts) else [None] * len(pts)

        def pt(p, t):
            ele = f"<ele>{p[2]:.1f}</ele>" if len(p) > 2 and p[2] is not None else ""
            when = f"<time>{time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(t))}Z</time>" if t is not None else ""
            return f'<trkpt lat="{p[0]:.7f}" lon="{p[1]:.7f}">{ele}{when}</trkpt>'
        body = "".join(pt(p, t) for p, t in zip(pts, tl))
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="simbici" '
                f'xmlns="http://www.topografix.com/GPX/1/1"><trk><name>{escape(name)}</name><trkseg>{body}</trkseg></trk></gpx>').encode()
    return track_gpx([(p[0], p[1]) for p in pts], name).encode()


StravaToken = Callable[[], Awaitable[str]]


async def fetch_track(url: str, fetcher: Fetcher, strava_token: Optional[StravaToken] = None) -> tuple[bytes, str]:
    """(GPX or TCX bytes, a name to fall back on) for a link; LinkError says what to do."""
    url = check_url(url)
    kind, d = classify(url)
    if kind == "ridewithgps":
        q = "?sub_format=track" + (f"&privacy_code={d['privacy_code']}" if re.fullmatch(r"[A-Za-z0-9]{1,64}", d["privacy_code"]) else "")
        status, _, body = await fetcher.get(f"https://ridewithgps.com/{d['kind']}/{d['id']}.gpx{q}")
        if status in (401, 403, 404) or (status == 200 and not looks_like_track(body)):
            raise LinkError("RideWithGPS doesn't share this route publicly: make it public (or use its "
                            "privacy link), or export the GPX on ridewithgps.com and import the file", "link_rwgps_private")
        if status != 200:
            raise LinkError(f"RideWithGPS answered {status}", "link_rwgps_status", status=status)
        return body, f"RideWithGPS {d['kind'][:-1]} {d['id']}"
    if kind == "strava":
        if strava_token is None:
            raise LinkError("connect Strava first (Rider tab → Connect Strava) to import Strava routes and rides",
                            "link_strava_connect")
        token = await strava_token()
        auth = {"Authorization": f"Bearer {token}"}
        if d["kind"] == "routes":
            status, _, body = await fetcher.get(f"{STRAVA_API}/routes/{d['id']}/export_gpx", auth)
            _strava_status(status, "route")
            if not looks_like_track(body):
                raise LinkError("Strava didn't send a GPX for this route", "link_strava_no_gpx")
            return body, f"Strava route {d['id']}"
        status, _, meta = await fetcher.get(f"{STRAVA_API}/activities/{d['id']}", auth)
        _strava_status(status, "activity")
        status, _, body = await fetcher.get(
            f"{STRAVA_API}/activities/{d['id']}/streams?keys=latlng,altitude,time&key_by_type=true", auth)
        _strava_status(status, "activity")
        try:
            streams = json.loads(body)
            ll = streams["latlng"]["data"]
            alt = (streams.get("altitude") or {}).get("data") or [None] * len(ll)
            secs = (streams.get("time") or {}).get("data") or []
            info = json.loads(meta)
            name = str(info.get("name") or "")
        except (ValueError, KeyError, TypeError):
            raise LinkError("this Strava activity has no GPS track (an indoor ride?)") from None
        pts = [(float(a[0]), float(a[1]), (float(e) if e is not None else None)) for a, e in zip(ll, alt)]
        if len(pts) < 2:
            raise LinkError("this Strava activity has no GPS track (an indoor ride?)")
        # the ride's times too, so it can be raced as a ghost (ghost.py, imported rides)
        start = parse_time(info.get("start_date")) if isinstance(info, dict) else None
        times = None
        if start is not None and len(secs) == len(pts):
            try:
                times = [start + float(x) for x in secs]
            except (TypeError, ValueError):
                times = None
        return points_gpx(name, pts, times), name or f"Strava activity {d['id']}"
    if kind == "komoot":
        q = "?_embedded=coordinates" + (f"&share_token={d['share_token']}" if re.fullmatch(r"[A-Za-z0-9]{1,80}", d["share_token"]) else "")
        status, _, body = await fetcher.get(f"https://www.komoot.com/api/v007/tours/{d['id']}{q}",
                                            {"Accept": "application/hal+json"})
        if status != 200:
            raise LinkError("Komoot only shares this tour with signed-in users: open it on komoot.com, "
                            "choose Download → GPX file, and import the file")
        try:
            data = json.loads(body)
        except ValueError:
            raise LinkError("Komoot sent something that isn't a tour: export the GPX on komoot.com instead") from None
        name, pts = komoot_track(data)
        if len(pts) < 2:
            raise LinkError("this Komoot tour has no track")
        return points_gpx(name, pts), name or f"Komoot tour {d['id']}"
    status, final, body = await fetcher.get(url)
    if status != 200:
        raise LinkError(f"the site answered {status}")
    if not looks_like_track(body):
        raise LinkError("that link isn't a GPX or TCX file (or a RideWithGPS, Strava or Komoot route)")
    base = urlsplit(final).path.rsplit("/", 1)[-1]
    return body, re.sub(r"\.(gpx|tcx)$", "", base, flags=re.I).replace("_", " ").replace("-", " ")[:80]


def _strava_status(status: int, what: str) -> None:
    if status == 200:
        return
    if status == 401:
        raise LinkError(f"Strava didn't allow reading this {what}: press Connect Strava again (Rider tab) "
                        "and allow reading your routes and activities", f"link_strava_denied_{what}")
    if status in (403, 404):
        raise LinkError(f"Strava couldn't find this {what}, or it's private to someone else", f"link_strava_missing_{what}")
    if status == 429:
        raise LinkError("Strava's rate limit was reached: try again in 15 minutes", "link_strava_rate")
    raise LinkError(f"Strava answered {status}", "link_strava_status", status=status)
