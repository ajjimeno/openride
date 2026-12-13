"""Who may talk to openride's local server (server.py), beyond the PIN of ``serve --lan``.

The server trusts this computer (loopback peers) without a sign-in, so it must make sure a
request really comes from openride's own page and not from some other web site the rider
has open in the same browser:

* **Host** (DNS rebinding): a page on ``attacker.example`` that re-resolves its name to
  127.0.0.1 would be same-origin with openride. Browsers always send the name they used,
  so only IP addresses, ``localhost`` and this computer's own names are accepted
  (421 otherwise). Under ``--lan`` any IP address of this computer is fine; extra names
  (a DNS name you gave the computer) go in ``OPENRIDE_ALLOWED_HOSTS``, comma separated.
* **Origin** (cross-site requests, WebSockets): a state-changing request (POST, PUT,
  DELETE, ...) and every WebSocket upgrade must come from openride's own origin when the
  browser says where it comes from (``Origin`` / ``Sec-Fetch-Site``); other programs
  (another rider's openride joining a group ride, scripts) send neither and are let through.
* **Content-Type** (CSRF with "simple" requests): bodies must be JSON
  (``application/json``) or a file upload (``multipart/form-data``, also checked by Origin);
  only the PIN form at /login posts a classic form, and only a backup restore sends a raw .zip.
* **Login attempts** (``serve --lan``): wrong PINs and group codes are limited per address
  and overall, and an attempt is counted *before* the request body is read, so many requests
  sent at once can't all pass the check.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import time
from typing import Optional
from urllib.parse import urlsplit

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
BODY_TYPES = frozenset({"application/json", "multipart/form-data"})
FORM_PATHS = frozenset({"/login"})          # the PIN page's own <form>
# endpoints that take a raw file as the body (types a browser must preflight cross-site)
RAW_BODY = {"/api/restore/preview": frozenset({"application/zip", "application/x-zip-compressed",
                                               "application/octet-stream"})}

# serve --lan sign-in: wrong PINs / group codes per address, and from everyone
IP_FAILS = 5
GLOBAL_FAILS = 30
WINDOW_S = 300.0


def host_name(host: str) -> Optional[str]:
    """The name part of a Host header or URL netloc ("[::1]:8765" -> "::1"), lower case."""
    try:
        name = urlsplit("//" + (host or "")).hostname
    except ValueError:
        return None
    return name.rstrip(".") if name else None


def host_port(host: str, default: int = 80) -> Optional[int]:
    try:
        return urlsplit("//" + (host or "")).port or default
    except ValueError:
        return None


def own_names() -> set[str]:
    """This computer's own names (Linux maps the hostname to 127.0.1.1) and the extra names
    in OPENRIDE_ALLOWED_HOSTS."""
    names = {"localhost"}
    try:
        h = socket.gethostname().lower().rstrip(".")
        if h:
            names |= {h, h.split(".")[0], h.split(".")[0] + ".local"}
    except OSError:
        pass
    names |= {n.strip().lower().rstrip(".") for n in os.environ.get("OPENRIDE_ALLOWED_HOSTS", "").split(",") if n.strip()}
    return names


def host_allowed(name: Optional[str], lan: bool) -> bool:
    """A Host name openride answers to: loopback addresses and localhost always, any IP
    address of this computer under --lan, this computer's own names."""
    if not name:
        return False
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return name in own_names()
    return ip.is_loopback or lan


def origin_allowed(request, lan: bool) -> bool:
    """The request comes from openride's own page (or from no page at all)."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        return False
    origin = request.headers.get("Origin")
    if origin is None:
        return True          # not a browser page: another openride, a script
    u = urlsplit(origin)
    if u.scheme not in ("http", "https") or not u.netloc:
        return False         # "null" (sandboxed frames, file://) and the like
    if u.netloc.lower() == request.host.lower():
        return True
    # openride's other own origins: http://127.0.0.1:P and http://localhost:P are the same app
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return False
    return port == host_port(request.host) and host_allowed(host_name(u.netloc), lan)


def check(request, lan: bool) -> Optional[tuple[int, str]]:
    """Why ``request`` must be refused, as (status, text), or None when it may go on."""
    if not host_allowed(host_name(request.host), lan):
        return 421, "openride only answers to 127.0.0.1, localhost or this computer's own address"
    upgrade = request.headers.get("Upgrade", "").lower() == "websocket"
    if request.method not in SAFE_METHODS or upgrade:
        if not origin_allowed(request, lan):
            return 403, "cross-site requests are not allowed"
    if request.method not in SAFE_METHODS and request.body_exists:
        ctype = request.content_type
        if (ctype not in BODY_TYPES and ctype not in RAW_BODY.get(request.path, ())
                and not (request.path in FORM_PATHS and ctype == "application/x-www-form-urlencoded")):
            return 415, "send JSON (Content-Type: application/json)"
    return None


class Attempts:
    """Sign-in attempts under ``serve --lan``. ``take`` counts an attempt at once, before
    anything is awaited, and ``ok`` gives it back when it succeeded: so N requests sent
    together are N attempts, however slowly their bodies arrive."""

    def __init__(self, per_ip: int = IP_FAILS, overall: int = GLOBAL_FAILS, window: float = WINDOW_S):
        self.per_ip, self.overall, self.window = per_ip, overall, window
        self.by_ip: dict[str, list[float]] = {}
        self.all: list[float] = []

    def _prune(self, ip: str) -> list[float]:
        t = time.monotonic()
        self.all = [a for a in self.all if t - a < self.window]
        recent = [a for a in self.by_ip.get(ip, []) if t - a < self.window]
        if recent:
            self.by_ip[ip] = recent
        else:
            self.by_ip.pop(ip, None)
        return recent

    def blocked(self, ip: str) -> bool:
        return len(self._prune(ip)) >= self.per_ip or len(self.all) >= self.overall

    def take(self, ip: str) -> Optional[float]:
        """Count one attempt from ``ip`` (None, and nothing counted, when it is locked out)."""
        if self.blocked(ip):
            return None
        stamp = time.monotonic()
        self.by_ip.setdefault(ip, []).append(stamp)
        self.all.append(stamp)
        return stamp

    def ok(self, ip: str, stamp: float) -> None:
        """The attempt was right: forget it, and this address's earlier misses."""
        self.by_ip.pop(ip, None)
        try:
            self.all.remove(stamp)
        except ValueError:
            pass

    def clear(self) -> None:
        self.by_ip.clear()
        self.all.clear()
