"""Phone companion: a phone on the same Wi-Fi as a controller and second screen.

Security model (docs/security.md, "Phone companion"):

* simbici's own server stays on 127.0.0.1. Turning the companion on (Settings) starts a
  *second, separate* listener on the local network (``0.0.0.0``, port 8769 by default) that
  serves only the phone page and the companion API below: the desktop UI and its APIs are not
  routed there at all.
* On that listener everything except the phone page, its static files and the pairing
  endpoint needs a device token. A phone gets one by presenting the short-lived (2 min),
  one-time pairing code shown with the QR code in Settings; the token is 256 random bits,
  kept by the phone as an HttpOnly cookie and stored here only as a SHA-256 hash, and each
  device can be revoked in Settings.
* The pairing endpoint is rate limited (per address and overall) and a code is burnt after
  a few wrong guesses.
* Plain HTTP on the local network (no certificates to install on a phone); nothing goes
  through the internet.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

from . import config, names
from .i18n import api_error

log = logging.getLogger("simbici.companion")
WEB = Path(__file__).parent / "web" / "companion"
# the desktop's modules the phone page imports (../i18n.js from /companion/static/companion.js)
SHARED_JS = ("/companion/i18n.js", "/companion/climb-milestones.js", "/companion/storage-rename.js")
COOKIE = "simbici_phone"
DEVICE = web.RequestKey("device", dict)
DEFAULT_PORT = 8769
CODE_TTL_S = 120.0           # a pairing code lives two minutes ...
CODE_MAX_FAILS = 5           # ... and is burnt after five wrong guesses
PAIR_IP_FAILS = 5            # wrong codes per address per PAIR_IP_WINDOW_S before a lockout
PAIR_IP_WINDOW_S = 300.0
PAIR_GLOBAL_MAX = 20         # pairing attempts from everyone per PAIR_GLOBAL_WINDOW_S
PAIR_GLOBAL_WINDOW_S = 60.0
PAIR_FAIL_DELAY_S = 0.5
MAX_DEVICES = 10
PUSH_INTERVAL_S = 1.0        # state to the phones about once a second (low bandwidth)
CMD_PER_S = 15               # commands a phone may send per second (more are dropped)
STATE_KEYS = ("state", "route_id", "route_name", "power", "hr", "cadence", "speed_kmh", "gear", "gears", "grade",
              "elapsed", "distance", "route_length", "mode", "erg_watts", "avg_power", "climbed", "wkg",
              "lat", "lon", "markers", "clock", "moving", "auto_pause", "dropouts", "climb", "ride_length", "lap")
WORKOUT_KEYS = ("name", "label", "kind", "target_w", "remaining", "scale", "erg", "done", "next", "index", "cadence")

now = time.monotonic          # patched by tests


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RateLimit:
    """Wrong pairing codes per address, and pairing attempts from everyone."""

    def __init__(self):
        self.fails: dict[str, list[float]] = {}
        self.attempts: list[float] = []

    def blocked(self, ip: str) -> bool:
        t = now()
        self.attempts = [a for a in self.attempts if t - a < PAIR_GLOBAL_WINDOW_S]
        recent = [a for a in self.fails.get(ip, []) if t - a < PAIR_IP_WINDOW_S]
        if recent:
            self.fails[ip] = recent
        else:
            self.fails.pop(ip, None)
        return len(recent) >= PAIR_IP_FAILS or len(self.attempts) >= PAIR_GLOBAL_MAX

    def attempt(self, ip: str) -> None:
        self.attempts.append(now())

    def fail(self, ip: str) -> None:
        self.fails.setdefault(ip, []).append(now())


class Companion:
    def __init__(self, core):
        self.core = core
        self.path = config.home() / "companion.json"
        self.data = self._load()
        self.pairing: Optional[dict] = None     # {"code", "expires", "fails"}
        self.limit = RateLimit()
        self.sockets: dict[web.WebSocketResponse, str] = {}    # open phone sockets -> device id
        self.runner: Optional[web.AppRunner] = None
        self.bound: Optional[tuple[str, int]] = None
        self.error = ""
        self._push: Optional[asyncio.Task] = None
        self._skip_armed = 0.0
        self._closing: set[asyncio.Task] = set()     # revoked phones' sockets being closed

    # ------------------------------------------------------------ storage --
    def _load(self) -> dict:
        d = {"enabled": False, "port": DEFAULT_PORT, "devices": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                d["enabled"] = bool(raw.get("enabled"))
                port = raw.get("port")
                if isinstance(port, int) and 0 <= port < 65536:
                    d["port"] = port
                d["devices"] = [x for x in raw.get("devices") or []
                                if isinstance(x, dict) and isinstance(x.get("hash"), str) and isinstance(x.get("id"), str)]
        except (OSError, ValueError):
            pass
        return d

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.part")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    # ------------------------------------------------------------ devices --
    def device_for(self, request) -> Optional[dict]:
        token = names.first(request.cookies, COOKIE, "")
        auth = request.headers.get("Authorization", "")
        if not token and auth.startswith("Bearer "):
            token = auth[7:].strip()
        if not token or len(token) > 200:
            return None
        h = _hash(token)
        for d in self.data["devices"]:
            if hmac.compare_digest(d["hash"], h):
                return d
        return None

    def new_code(self) -> dict:
        """A fresh pairing code (the previous one stops working)."""
        self.pairing = {"code": f"{secrets.randbelow(10 ** 6):06d}", "expires": now() + CODE_TTL_S, "fails": 0}
        return self.pairing_info()

    def pairing_info(self) -> Optional[dict]:
        p = self.pairing
        if p is None or now() > p["expires"]:
            self.pairing = None
            return None
        return {"code": p["code"], "expires_in": round(p["expires"] - now()),
                "urls": [f"{u}#pair={p['code']}" for u in self.urls()]}

    def pair(self, code: str, name: str, ip: str) -> tuple[Optional[dict], Optional[str], str]:
        """(device, token, error). Rate limiting is the caller's (see pair_endpoint)."""
        p = self.pairing
        if p is None or now() > p["expires"]:
            self.pairing = None
            return None, None, "No pairing code is active: press Pair a phone in simbici's Settings"
        if not (isinstance(code, str) and hmac.compare_digest(code.strip().encode(), p["code"].encode())):
            p["fails"] += 1
            if p["fails"] >= CODE_MAX_FAILS:
                self.pairing = None
            return None, None, "Wrong code"
        if len(self.data["devices"]) >= MAX_DEVICES:
            return None, None, f"{MAX_DEVICES} phones are paired already: remove one in simbici's Settings"
        self.pairing = None                    # one time only
        token = secrets.token_urlsafe(32)
        name = re.sub(r"[^\w .,'()+-]", "", str(name or ""))[:40].strip() or "Phone"
        dev = {"id": secrets.token_hex(6), "name": name, "hash": _hash(token),
               "created": round(time.time()), "last_seen": round(time.time()), "ip": ip}
        self.data["devices"].append(dev)
        self._save()
        log.info("paired phone %s (%s) from %s", dev["id"], name, ip)
        return dev, token, ""

    async def revoke(self, device_id: str) -> bool:
        before = len(self.data["devices"])
        self.data["devices"] = [d for d in self.data["devices"] if d["id"] != device_id]
        if len(self.data["devices"]) == before:
            return False
        self._save()
        # Close the phone's sockets without waiting here for the close handshake: the request
        # that revoked it answers at once (waiting held it until the phone replied or the close
        # timed out, and a timed-out close drops the connection with the close frame unread).
        for ws, did in list(self.sockets.items()):
            if did == device_id:
                t = asyncio.ensure_future(ws.close(code=4401, message=b"revoked"))
                self._closing.add(t)
                t.add_done_callback(self._closing.discard)
        return True

    # ----------------------------------------------------------- listener --
    def bind_host(self) -> str:
        return names.env("COMPANION_BIND", "0.0.0.0")

    def urls(self) -> list[str]:
        if self.bound is None:
            return []
        host, port = self.bound
        if host in ("0.0.0.0", "::", ""):
            from .server import lan_addresses
            hosts = lan_addresses()
        else:
            hosts = [host]
        return [f"http://{h}:{port}/companion/" for h in hosts]

    async def start(self) -> None:
        if self.runner is not None:
            return
        self.error = ""
        runner = web.AppRunner(self.lan_app(), access_log=None, handle_signals=False)
        await runner.setup()
        host = self.bind_host()
        try:
            site = web.TCPSite(runner, host, self.data["port"], reuse_address=True)
            await site.start()
        except OSError as e:
            await runner.cleanup()
            self.error = f"could not listen on port {self.data['port']}: {e.strerror or e}"
            log.warning("phone companion: %s", self.error)
            return
        port = self.data["port"]
        server = getattr(site, "_server", None)
        if server is not None and server.sockets:
            port = server.sockets[0].getsockname()[1]
        self.runner, self.bound = runner, (host, port)
        self._push = asyncio.get_running_loop().create_task(self._pusher())
        log.info("phone companion listening on %s:%d", host, port)

    async def stop(self) -> None:
        self.pairing = None
        if self._push is not None:
            self._push.cancel()
            self._push = None
        for ws in list(self.sockets):
            try:
                await ws.close(code=1001, message=b"companion off")
            except Exception:
                pass
        self.sockets.clear()
        if self.runner is not None:
            await self.runner.cleanup()
        self.runner, self.bound = None, None

    async def set_enabled(self, on: bool) -> None:
        self.data["enabled"] = bool(on)
        self._save()
        if on:
            await self.start()
        else:
            self.error = ""
            await self.stop()

    def status(self) -> dict:
        connected = set(self.sockets.values())
        return {"enabled": self.data["enabled"], "listening": self.bound is not None,
                "port": self.bound[1] if self.bound else self.data["port"], "urls": self.urls(), "error": self.error,
                "pairing": self.pairing_info(),
                "devices": [{"id": d["id"], "name": d["name"], "created": d.get("created"), "last_seen": d.get("last_seen"),
                             "connected": d["id"] in connected} for d in self.data["devices"]]}

    # ---------------------------------------------------------- LAN app --
    def lan_app(self) -> web.Application:
        """What the local network sees: the phone page and the companion API, nothing else."""
        app = web.Application(client_max_size=16 * 1024, middlewares=[self.guard])
        r = app.router
        r.add_get("/", self.to_page)
        r.add_get("/companion", self.to_page)
        r.add_get("/companion/", self.page)
        # translations: companion.js imports ../i18n.js, which fetches ./locales/<lang>.json
        r.add_get("/companion/i18n.js", self.i18n_js)
        r.add_get("/companion/climb-milestones.js", self.shared_js)   # the same climb milestones as the HUD
        r.add_get("/companion/storage-rename.js", self.shared_js)    # old settings keys, before i18n.js reads them
        r.add_static("/companion/locales", WEB.parent / "locales")
        r.add_static("/companion/static", WEB)
        r.add_post("/companion/api/pair", self.pair_endpoint)
        r.add_get("/companion/api/me", self.me)
        r.add_post("/companion/api/forget", self.forget)
        r.add_get("/companion/api/route", self.route)
        r.add_get("/companion/ws", self.ws)
        return app

    @staticmethod
    def is_open(request) -> bool:
        """The requests a phone that is not paired yet may make."""
        p, m = request.path, request.method
        if m in ("GET", "HEAD") and (p in ("/", "/companion", "/companion/", *SHARED_JS)
                                     or p.startswith(("/companion/static/", "/companion/locales/"))):
            return True
        return m == "POST" and p == "/companion/api/pair"

    @web.middleware
    async def guard(self, request, handler):
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            raise web.HTTPForbidden(text="cross-site requests are not allowed")
        if self.is_open(request):
            resp = await handler(request)
        else:
            dev = self.device_for(request)
            if dev is None:
                raise web.HTTPUnauthorized(text="pair this phone first: simbici → Settings → Phone companion")
            request[DEVICE] = dev
            resp = await handler(request)
        if isinstance(resp, web.StreamResponse) and not isinstance(resp, web.WebSocketResponse) and not resp.prepared:
            h = resp.headers
            h["X-Frame-Options"] = "DENY"
            h["X-Content-Type-Options"] = "nosniff"
            h["Referrer-Policy"] = "no-referrer"
            h["Cache-Control"] = ("no-cache" if request.path.startswith(("/companion/static/", "/companion/locales/"))
                                  or request.path in ("/companion/", *SHARED_JS) else "no-store")
            if request.path == "/companion/":
                h["Content-Security-Policy"] = ("default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; "
                                                "style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        return resp

    async def to_page(self, request):
        raise web.HTTPFound("/companion/")

    async def page(self, request):
        return web.FileResponse(WEB / "index.html")

    async def i18n_js(self, request):
        return web.FileResponse(WEB.parent / "i18n.js")

    async def shared_js(self, request):
        return web.FileResponse(WEB.parent / request.path.rsplit("/", 1)[1])

    async def pair_endpoint(self, request):
        ip = request.remote or "?"
        if self.limit.blocked(ip):
            return api_error("companion_too_many", "Too many tries: wait a few minutes and make a new code", 429)
        self.limit.attempt(ip)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            body = {}
        if not isinstance(body, dict):
            body = {}
        dev, token, err = self.pair(str(body.get("code") or ""), str(body.get("name") or ""), ip)
        if dev is None:
            if err == "Wrong code":
                self.limit.fail(ip)
                await asyncio.sleep(PAIR_FAIL_DELAY_S)
            if err == "Wrong code":
                return api_error("companion_wrong_code", err, 401)
            if "No pairing" in err:
                return api_error("companion_no_code", err, 401)
            return api_error("companion_full", err, 409, max=MAX_DEVICES)
        resp = web.json_response({"device": {"id": dev["id"], "name": dev["name"]}})
        resp.set_cookie(COOKIE, token, max_age=365 * 86400, httponly=True, samesite="Strict", path="/companion")
        return resp

    async def me(self, request):
        d = request[DEVICE]
        return web.json_response({"device": {"id": d["id"], "name": d["name"]},
                                  "rider": self.core.settings.rider_name.strip() or "Rider"})

    async def forget(self, request):
        await self.revoke(request[DEVICE]["id"])
        resp = web.json_response({"ok": True})
        for name in names.both(COOKIE):      # and the one set before the rename
            resp.del_cookie(name, path="/companion")
        return resp

    async def route(self, request):
        """The route of the ride in progress, thinned out for a small screen."""
        s = self.core.session
        if s is None:
            raise web.HTTPNotFound(text="no ride")
        pts = s.route.data["points"]
        step = max(1, -(-len(pts) // 500))
        thin = pts[::step]
        if thin[-1] is not pts[-1]:
            thin.append(pts[-1])
        climbs = [{k: c.get(k) for k in ("start_m", "end_m", "category", "length_m", "avg_grade")} for c in s.climbs
                  if isinstance(c, dict)]
        return web.json_response({"id": s.route.id, "name": s.route.name, "distance_m": s.route.length,
                                  "loop": s.route.loop, "climbs": climbs,
                                  "points": [[round(p[0], 6), round(p[1], 6), round(p[2], 1), round(p[3], 1)] for p in thin]})

    async def ws(self, request):
        dev = request[DEVICE]
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await ws.prepare(request)
        self.sockets[ws] = dev["id"]
        dev["last_seen"] = round(time.time())
        self._save()
        bucket = [0.0, 0]
        try:
            await ws.send_str(json.dumps(self.state()))
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                t = now()
                if t - bucket[0] >= 1.0:
                    bucket[0], bucket[1] = t, 0
                bucket[1] += 1
                if bucket[1] > CMD_PER_S:
                    continue
                try:
                    c = json.loads(msg.data)
                    reply = await self.command(c if isinstance(c, dict) else {}, dev)
                except Exception as e:
                    log.exception("companion command failed")
                    reply = {"type": "ack", "ok": False, "message": str(e)[:200]}
                await ws.send_str(json.dumps(reply))
                await ws.send_str(json.dumps(self.state()))
        finally:
            self.sockets.pop(ws, None)
        return ws

    async def _pusher(self) -> None:
        while True:
            await asyncio.sleep(PUSH_INTERVAL_S)
            if not self.sockets:
                continue
            try:
                data = json.dumps(self.state())
            except Exception:
                log.exception("companion state failed")
                continue
            for ws in list(self.sockets):
                try:
                    await ws.send_str(data)
                except Exception:
                    self.sockets.pop(ws, None)

    # ------------------------------------------------------ ride control --
    def state(self) -> dict:
        """What a phone shows: the ride's numbers, the workout, the race or group around you."""
        core, s = self.core, self.core.session
        # units: the rider's choice ("auto" = the phone's locale); the numbers stay metric
        units = core.settings.units
        if s is None:
            return {"type": "idle", "rider": core.settings.rider_name.strip() or "Rider", "units": units}
        snap = s.snapshot()
        out = {"type": "state", **{k: snap.get(k) for k in STATE_KEYS}, "units": units,
               # climb milestones (web/climb-milestones.js): the phone shows them too, unless off
               "climb_milestones": core.settings.climb_milestones,
               "climb_milestones_every": core.settings.climb_milestones_every}
        w = snap.get("workout")
        if w:
            out["workout"] = {k: w.get(k) for k in WORKOUT_KEYS if k in w}
        if s.race_event_id and core.race_ctl is not None:
            v = core.race_ctl.view(s.distance)
            if v:
                riders = v["riders"]
                mine = next((i for i, r in enumerate(riders) if r.get("me")), None)
                keep = set(range(min(8, len(riders))))
                if mine is not None:
                    keep |= set(range(max(0, mine - 2), min(len(riders), mine + 3)))
                me_d = riders[mine]["distance"] if mine is not None else s.distance
                out["race"] = {"name": v["event"].get("name"), "phase": v["phase"], "countdown_s": v["countdown_s"],
                               "of": len(riders),
                               "riders": [{"pos": r.get("pos") or None, "name": r.get("name"), "me": bool(r.get("me")),
                                           "gap_m": round(r["distance"] - me_d), "wkg": r.get("wkg"),
                                           "color": r.get("color"), "d": round(r["distance"])}
                                          for i, r in enumerate(riders) if i in keep]}
        else:
            try:
                group = core.riding_with(snap)
            except Exception:
                group = []
            if group:
                out["group"] = [{"name": r.get("name"), "gap_m": r.get("gap_m"), "wkg": r.get("wkg"),
                                 "d": round(r.get("distance") or 0)} for r in group]
        return out

    async def command(self, c: dict, dev: dict) -> dict:
        """A phone's button press, as the desktop would have sent it (same session actions)."""
        core, s = self.core, self.core.session
        op = c.get("cmd")
        if s is None or s.state == "finished":
            return {"type": "ack", "cmd": op, "ok": False, "message": "No ride in progress"}
        msg, action = "", None
        if op == "shift":
            d = 1 if float(c.get("delta", 0)) > 0 else -1
            await core.command({"cmd": "shift", "delta": d})
            action, msg = ("gear_up" if d > 0 else "gear_down"), f"Gear {s.gear}"
        elif op == "adjust":          # the +/- pair: workout intensity, else the ERG target
            d = 1 if float(c.get("delta", 0)) > 0 else -1
            action = "harder" if d > 0 else "easier"
            if s.workout is not None:
                await core.command({"cmd": "intensity", "delta": 0.05 * d})
                msg = f"Intensity {round(s.workout_scale * 100)}%"
            elif s.mode == "erg":
                await core.command({"cmd": "mode", "watts": s.erg_watts + 10 * d})
                msg = f"ERG {round(s.erg_watts)} W"
            else:
                return {"type": "ack", "cmd": op, "ok": False, "message": "Turn ERG on first"}
        elif op == "erg":
            on = s.workout_erg if s.workout is not None else s.mode == "erg"
            await core.command({"cmd": "mode", "mode": "sim" if on else "erg"})
            action, msg = "erg", "ERG off" if on else "ERG on"
        elif op == "pause":
            await core.command({"cmd": "pause"})
            action, msg = "pause", "Paused"
        elif op == "resume":
            await core.command({"cmd": "resume"})
            action, msg = "pause", "Riding" if s.state == "riding" else "Starts with the race"
        elif op == "skip":
            if s.workout is None:
                return {"type": "ack", "cmd": op, "ok": False, "message": "No workout"}
            await core.command({"cmd": "skip"})
            action, msg = "skip", "Step skipped"
        elif op == "lap":
            n = s.mark()
            action, msg = "lap", f"Lap {n}" if n else "Start riding first"
        elif op == "end":
            if c.get("confirm") is not True:
                return {"type": "ack", "cmd": op, "ok": False, "message": "Confirm to end the ride"}
            reply = await core.command({"cmd": "end"})
            if reply:
                await core.broadcast(reply)        # the computer shows the summary
            await core.broadcast({"type": "control", "button": "phone", "action": "end", "message": "Ride ended from the phone"})
            return {"type": "ack", "cmd": op, "ok": True, "message": "Ride saved" if reply and reply.get("activity_id") else "Ride ended"}
        else:
            return {"type": "ack", "cmd": op, "ok": False, "message": "Unknown command"}
        await core.broadcast({"type": "control", "button": "phone", "action": action, "message": msg})
        return {"type": "ack", "cmd": op, "ok": True, "message": msg}


# --------------------------------------------- the computer's own API --
def register(app: web.Application, core) -> Companion:
    """Settings → Phone companion: turn it on/off, pair, list and revoke phones. These live on
    simbici's own (loopback) server, behind its usual protection."""
    comp = Companion(core)
    r = app.router

    async def status(request):
        return web.json_response(comp.status())

    async def put(request):
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="JSON expected")
        if "enabled" in body:
            await comp.set_enabled(bool(body["enabled"]))
        return web.json_response(comp.status())

    async def pairing(request):
        if comp.bound is None:
            return api_error("companion_off", "Turn the phone companion on first", 409)
        comp.new_code()
        return web.json_response(comp.status())

    async def cancel_pairing(request):
        comp.pairing = None
        return web.json_response(comp.status())

    async def revoke(request):
        if not await comp.revoke(request.match_info["id"]):
            raise web.HTTPNotFound(text="no such phone")
        return web.json_response(comp.status())

    r.add_get("/api/companion", status)
    r.add_put("/api/companion", put)
    r.add_post("/api/companion/pairing", pairing)
    r.add_delete("/api/companion/pairing", cancel_pairing)
    r.add_delete("/api/companion/devices/{id}", revoke)

    async def on_start(app):
        if comp.data["enabled"]:
            await comp.start()

    async def on_stop(app):
        await comp.stop()

    app.on_startup.append(on_start)
    app.on_shutdown.append(on_stop)
    return comp
