"""ANT+ devices on one shared USB stick.

`AntStick` owns the radio (an `AntNode`): it opens the stick when the first ANT+ device is
paired, hands each device its own channel (8 on usual sticks), reopens channels the radio
closed, and when the stick is unplugged keeps retrying until it is back, then reopens every
channel. Each paired device searches for its own device number for ever, so a sensor that
drops out (out of range, asleep) is picked up again as soon as it transmits.

The device classes fill the same roles as the Bluetooth ones (openride.ble.devices):
  trainer - FE-C smart trainer (power, cadence, speed; grade / ERG / user config control)
            or a power meter used read-only
  power   - Bicycle Power meter (power; cadence from page 16 or crank torque)
  hr      - heart-rate strap
  cadence - speed & cadence, cadence-only or speed-only sensor
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Callable, Optional

from ..ble.devices import Device, Metrics
from . import profiles as A
from .node import (EVENT_CHANNEL_CLOSED, EVENT_RX_FAIL_GO_TO_SEARCH, EVENT_RX_SEARCH_TIMEOUT,
                   AntError, AntNode, AntNoStick, AntUnavailable, openant_status)

log = logging.getLogger("openride.ant")

SIGNAL_LOST_S = 5.0     # no message for this long: the device is out of range (still searched for)


def default_node() -> AntNode:
    from .node import OpenAntNode
    return OpenAntNode()


class AntStick:
    """The shared ANT+ USB stick and its channels."""

    RETRY_S = 5.0

    def __init__(self, node_factory: Callable[[], AntNode] = default_node):
        self.node_factory = node_factory
        self.node: Optional[AntNode] = None
        self.state = "off"        # off | ready | absent | error | unavailable
        self.message = ""
        self.users: list[AntDevice] = []
        self.channels: dict[int, object] = {}    # channel number -> AntDevice, _ScanChannel or _CLOSING
        self.on_change: Callable[[], None] = lambda: None
        self._scans = 0
        self._task: Optional[asyncio.Task] = None
        self._wake: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread = 0
        self._open_lock: Optional[asyncio.Lock] = None
        self._send_lock: Optional[asyncio.Lock] = None
        self._stopping: Optional[asyncio.Future] = None     # node.stop() running in a thread

    # ------------------------------------------------------------ status --
    def status(self) -> dict:
        n = self.node.max_channels if self.node is not None else 0
        return {"state": self.state, "message": self.message, "channels": n,
                "channels_used": len(self.channels)}

    def _set(self, state: str, message: str = "") -> None:
        if (state, message) != (self.state, self.message):
            self.state, self.message = state, message
            self.on_change()

    # ---------------------------------------------- radio callbacks (any thread) --
    def _call(self, fn, *args) -> None:
        if self._loop is None:
            return
        if threading.get_ident() == self._loop_thread:
            fn(*args)
        else:
            try:
                self._loop.call_soon_threadsafe(fn, *args)
            except RuntimeError:     # loop closed
                pass

    def _on_data(self, ch: int, payload: bytes, ext: Optional[tuple]) -> None:
        self._call(self._data, ch, payload, ext)

    def _on_event(self, ch: int, code: int) -> None:
        self._call(self._event, ch, code)

    def _on_lost(self, reason: str) -> None:
        self._call(self._lost, reason)

    def _data(self, ch: int, payload: bytes, ext: Optional[tuple]) -> None:
        owner = self.channels.get(ch)
        if owner is not None:
            owner.on_page(payload, ext)

    def _event(self, ch: int, code: int) -> None:
        owner = self.channels.get(ch)
        if owner is None:
            return
        if code in (EVENT_CHANNEL_CLOSED, EVENT_RX_SEARCH_TIMEOUT) and isinstance(owner, AntDevice):
            # the radio closed it (we pop our own closes first): open it again
            del self.channels[ch]
            owner.channel = None
            owner.searching()
            self._poke()
        elif code == EVENT_RX_FAIL_GO_TO_SEARCH and isinstance(owner, AntDevice):
            owner.searching()

    def _lost(self, reason: str) -> None:
        log.warning("ANT+: %s", reason)
        node, self.node = self.node, None
        if node is not None:
            asyncio.get_running_loop().run_in_executor(None, node.stop)
        self.channels.clear()
        for u in self.users:
            u.channel = None
            u.stick_error(reason + "; plug it back in")
        self._set("absent", reason)
        self._poke()

    # ----------------------------------------------------------- the loop --
    def _ensure_running(self) -> None:
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
            self._loop_thread = threading.get_ident()
            self._wake = asyncio.Event()
            self._open_lock = asyncio.Lock()
            self._send_lock = asyncio.Lock()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def _poke(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _sleep(self, s: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), s)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def _open(self) -> bool:
        """Open the stick if it isn't; False (state/message say why) if it can't be."""
        async with self._open_lock:
            if self.node is not None:
                return True
            node = None
            try:
                node = self.node_factory()
                starting = asyncio.ensure_future(asyncio.to_thread(node.start, self._on_data, self._on_event,
                                                                   self._on_lost))
                try:
                    await asyncio.shield(starting)
                except asyncio.CancelledError:
                    # closed while the stick was opening: the thread still opens it, so close
                    # it again once it has, rather than leave it held with nobody using it
                    starting.add_done_callback(lambda f, n=node: f.cancelled() or f.exception() is not None
                                               or self._stop_later(n))
                    raise
            except AntUnavailable as e:
                self._set("unavailable", str(e))
            except AntNoStick as e:
                self._set("absent", str(e))
            except AntError as e:
                self._set("error", str(e))
            except Exception as e:      # an odd libusb failure must not kill the loop
                log.exception("ANT+ stick failed to open")
                self._set("error", f"ANT+ stick error: {e}")
            else:
                self.node = node
                self.channels.clear()
                self._set("ready", f"{node.max_channels} channels")
                return True
            return False

    def _stop_later(self, node: AntNode) -> asyncio.Future:
        """Stop ``node`` in a thread; ``close`` waits for it even if the loop is cancelled meanwhile."""
        self._stopping = asyncio.ensure_future(asyncio.to_thread(node.stop))
        return self._stopping

    async def _close_node(self) -> None:
        node, self.node = self.node, None
        self.channels.clear()
        if node is not None:
            await asyncio.shield(self._stop_later(node))
        self._set("off")

    async def _run(self) -> None:
        try:
            while True:
                while self.users or self._scans:
                    if self.node is None and not await self._open():
                        for u in self.users:
                            u.stick_error(self.message)
                        # no library: retrying won't help until openride restarts
                        await self._sleep(60.0 if self.state == "unavailable" else self.RETRY_S)
                        continue
                    for u in list(self.users):
                        if u.channel is None and u in self.users:
                            await self._assign(u)
                    now = time.monotonic()
                    for u in self.users:
                        u.watchdog(now)
                    await self._sleep(1.0)
                if self.node is not None:
                    await self._close_node()   # nothing paired: free the stick for other programs
                if not (self.users or self._scans):
                    break                      # else a device came while the stick was closing
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("ANT+ stick loop failed")

    def _free_channel(self) -> Optional[int]:
        n = self.node.max_channels if self.node is not None else 0
        return next((c for c in range(n) if c not in self.channels), None)

    async def _assign(self, u: "AntDevice") -> None:
        ch = self._free_channel()
        if ch is None:
            u.stick_error(f"all {self.node.max_channels} ANT+ channels are in use")
            return
        self.channels[ch] = u
        try:
            await asyncio.to_thread(self.node.open_channel, ch, u.device_type, u.number, u.period, A.ANT_FREQ)
        except AntError as e:
            self.channels.pop(ch, None)
            u.stick_error(str(e))
            return
        except Exception as e:
            self.channels.pop(ch, None)
            u.stick_error(f"ANT+ stick error: {e}")
            return
        if self.channels.get(ch) is u:
            u.channel = ch
            u.searching()

    # ---------------------------------------------------------- devices --
    async def add(self, u: "AntDevice") -> None:
        if u not in self.users:
            self.users.append(u)
        self._ensure_running()
        self._poke()

    async def remove(self, u: "AntDevice") -> None:
        if u in self.users:
            self.users.remove(u)
        ch, u.channel = u.channel, None
        if ch is not None and self.channels.get(ch) is u:
            await self._close_channel(ch)
        self._poke()

    async def _close_channel(self, ch: int) -> None:
        """Close one of our channels. It stays taken until the stick has closed it: given to
        another device meanwhile, the open would fail, or the stick's "closed" event for the
        old one would be taken for the new one (which is then closed and reopened for ever)."""
        self.channels[ch] = _CLOSING
        try:
            if self.node is not None:
                await asyncio.to_thread(self.node.close_channel, ch)
        except Exception:
            pass
        finally:
            if self.channels.get(ch) is _CLOSING:
                del self.channels[ch]

    async def send(self, ch: int, payload: bytes, tries: int = 2) -> bool:
        """Send an acknowledged message on `ch`; True once the device acknowledged it."""
        async with self._send_lock:
            for _ in range(tries):
                node = self.node
                if node is None:
                    return False
                try:
                    if await asyncio.to_thread(node.send_acknowledged, ch, payload):
                        return True
                except AntError as e:
                    log.debug("ANT+ send on %d failed: %s", ch, e)
                    return False
            return False

    async def close(self) -> None:
        for u in list(self.users):
            await self.remove(u)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        if self.node is not None:
            await self._close_node()
        # the loop may have been stopping the stick when it was cancelled: it is released
        # once close returns, so another program (or the next start) can have it
        stopping, self._stopping = self._stopping, None
        if stopping is not None:
            try:
                await stopping
            except Exception:
                log.exception("ANT+ stick failed to close")

    # -------------------------------------------------------------- scan --
    async def scan(self, timeout: float = 8.0) -> tuple[list[dict], str]:
        """Find ANT+ devices in range: (devices, message). Opens a wildcard search channel for
        each profile on the channels paired devices leave free; each finds one device (the
        first it hears). Already-paired devices are listed too."""
        ok, msg = openant_status() if self.node_factory is default_node else (True, "")
        if not ok:
            return [], msg
        self._ensure_running()
        self._scans += 1
        found: dict[str, dict] = {}
        scans: list[int] = []
        try:
            if not await self._open():
                return [], self.message
            for profile, (dtype, period, _label, _roles) in A.PROFILES.items():
                ch = self._free_channel()
                if ch is None:
                    break
                sc = _ScanChannel(profile, found)
                self.channels[ch] = sc
                try:
                    await asyncio.to_thread(self.node.open_channel, ch, dtype, 0, period, A.ANT_FREQ)
                    scans.append(ch)
                except AntError:
                    self.channels.pop(ch, None)
            for u in self.users:          # paired ones don't answer a wildcard search
                if u.state == "connected":
                    found[u.address] = _entry(u.profile, u.number)
            await asyncio.sleep(timeout)
        finally:
            for ch in scans:
                if isinstance(self.channels.get(ch), _ScanChannel):
                    await self._close_channel(ch)
            self._scans -= 1
            self._poke()
        msg = "" if scans or found else "all ANT+ channels are in use"
        return sorted(found.values(), key=lambda d: d["address"]), msg


def _entry(profile: str, number: int) -> dict:
    label = A.PROFILES[profile][2]
    kinds = {"fec": ["trainer"], "pwr": ["power"], "hr": ["hr"]}.get(profile, ["cadence"])
    return {"address": A.address(profile, number), "name": f"{label} {number}", "rssi": None,
            "kinds": kinds, "ant": True, "profile": profile, "device_number": number}


class _Closing:
    """In AntStick.channels: a channel we are closing (what it still hears is dropped)."""

    def on_page(self, payload: bytes, ext: Optional[tuple]) -> None:
        pass


_CLOSING = _Closing()


class _ScanChannel:
    def __init__(self, profile: str, found: dict):
        self.profile, self.found = profile, found

    def on_page(self, payload: bytes, ext: Optional[tuple]) -> None:
        if ext is None or not ext[0]:
            return       # no extended data: can't tell which device it is
        profile = A.BY_TYPE.get(ext[1], self.profile)
        e = _entry(profile, ext[0])
        self.found.setdefault(e["address"], e)


# ---------------------------------------------------------------- devices --

class AntDevice(Device):
    kind = "ant"

    def __init__(self, metrics: Metrics, stick: AntStick, profile: str, number: int, name: str = ""):
        dtype, period, label, _roles = A.PROFILES[profile]
        super().__init__(metrics, A.address(profile, number), name or f"{label} {number}")
        self.stick = stick
        self.profile, self.number = profile, number
        self.device_type, self.period = dtype, period
        self.channel: Optional[int] = None
        self.last_data = 0.0
        self.pages = 0

    def info(self) -> dict:
        return {**super().info(), "device_number": self.number, "profile": self.profile, "channel": self.channel}

    async def start(self) -> None:
        self._set_state("connecting")
        await self.stick.add(self)

    async def stop(self) -> None:
        await self.stick.remove(self)
        self._set_state("disconnected")

    # called by the stick
    def on_page(self, payload: bytes, ext: Optional[tuple]) -> None:
        self.last_data = time.monotonic()
        self.pages += 1
        fresh = self.state != "connected"
        if fresh:
            self._set_state("connected")
        try:
            self.handle(payload)
        except (IndexError, ValueError):
            log.debug("%s: bad page %s", self.name, payload.hex())
        if fresh:
            self.on_found()

    def searching(self) -> None:
        if self.state != "connecting" or self.error:
            self._set_state("connecting")

    def stick_error(self, message: str) -> None:
        if (self.state, self.error) != ("error", message):
            self._set_state("error", message)

    def watchdog(self, now: float) -> None:
        if self.state == "connected" and now - self.last_data > SIGNAL_LOST_S:
            log.info("%s: no signal, searching", self.name)
            self.searching()

    def handle(self, p: bytes) -> None:
        raise NotImplementedError

    def on_found(self) -> None:
        """The device was (re)found after a search."""


class AntHeartRate(AntDevice):
    role = "hr"

    def handle(self, p: bytes) -> None:
        self.metrics.set("hr", A.decode_heart_rate(p))


class AntPowerMeter(AntDevice):
    """Bicycle Power: as the power source (pm_*), or as a read-only trainer (trainer_*)."""

    role = "power"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.tracker = A.PowerTracker()

    def handle(self, p: bytes) -> None:
        if p[0] not in (0x10, 0x11, 0x12):
            return
        self.tracker.update(p)
        prefix = "trainer_" if self.role == "trainer" else "pm_"
        self.metrics.set(prefix + "power", self.tracker.power)
        self.metrics.set(prefix + "cadence", self.tracker.cadence)


class AntSpeedCadence(AntDevice):
    role = "cadence"

    def __init__(self, *a, wheel_m: float = 2.1, **kw):
        super().__init__(*a, **kw)
        self.sensor = A.SpeedCadence(self.profile, wheel_m)

    def handle(self, p: bytes) -> None:
        self.sensor.update(p)
        self.metrics.set("cad_cadence", self.sensor.cadence)
        self.metrics.set("cad_speed", self.sensor.speed_kmh)


class AntFecTrainer(AntDevice):
    """ANT+ FE-C smart trainer: reads power, cadence, speed (and HR some relay); controls
    simulation (grade + rolling resistance + wind resistance) and ERG target power."""

    role = "trainer"

    def __init__(self, *a, user_kg: float = 75.0, bike_kg: float = 9.0, wheel_m: float = 2.1, **kw):
        super().__init__(*a, **kw)
        self.controllable = True
        self.user = (user_kg, bike_kg, wheel_m)
        self.capabilities: Optional[A.FecCapabilities] = None
        self.fe_state = 0
        self._wrc: Optional[float] = None       # wind resistance coefficient last sent
        self._last: Optional[bytes] = None      # the last grade / target command (resent on reconnect)
        self._setup_task: Optional[asyncio.Task] = None
        self._config_at = -1e9

    def info(self) -> dict:
        c = self.capabilities
        return {**super().info(), "fe_state": A.FE_STATES.get(self.fe_state, ""),
                "modes": None if c is None else [m for m, ok in (("resistance", c.basic), ("erg", c.target_power),
                                                                 ("sim", c.simulation)) if ok]}

    def handle(self, p: bytes) -> None:
        page = p[0]
        if page == 0x10:
            g = A.decode_fec_general(p)
            self.metrics.set("trainer_speed", g.speed_kmh)
            self.metrics.set("trainer_hr", g.hr)
            self.fe_state = g.fe_state
        elif page == 0x19:
            t = A.decode_fec_trainer(p)
            self.metrics.set("trainer_power", t.power_w)
            self.metrics.set("trainer_cadence", t.cadence_rpm)
            self.fe_state = t.fe_state
            if t.user_config_needed and time.monotonic() - self._config_at > 10.0:
                self._spawn(self._send_user())
        elif page == 0x36:
            self.capabilities = A.decode_fec_capabilities(p)
            self.on_change()

    def on_found(self) -> None:
        self._spawn(self._setup())

    def _spawn(self, coro) -> None:
        if self._setup_task is not None and not self._setup_task.done():
            coro.close()
            return
        self._setup_task = asyncio.get_running_loop().create_task(coro)

    async def _send_user(self) -> bool:
        self._config_at = time.monotonic()
        kg, bike, wheel = self.user
        return await self._send(A.fec_user_config(kg, bike, wheel / 3.14159265))

    async def _setup(self) -> None:
        """On (re)pairing: rider and bike weight, ask what it can do, repeat the last command."""
        await self._send_user()
        if self.capabilities is None:
            await self._send(A.fec_request_page(54))
        if self._wrc is not None:
            await self._send(A.fec_wind_resistance(self._wrc))
        if self._last is not None:
            await self._send(self._last)

    def set_user(self, user_kg: float, bike_kg: float, wheel_m: float) -> None:
        if (user_kg, bike_kg, wheel_m) != self.user:
            self.user = (user_kg, bike_kg, wheel_m)
            if self.state == "connected":
                self._spawn(self._send_user())

    async def _send(self, payload: bytes) -> bool:
        if self.channel is None or self.state != "connected":
            return False
        return await self.stick.send(self.channel, payload)

    async def set_grade(self, grade: float, crr: float, cw: float) -> None:
        # openride's cw is the force per v^2 (0.5 rho CdA); FE-C's coefficient is rho CdA
        wrc = round(min(1.86, max(0.0, 2.0 * cw)), 2)
        if wrc != self._wrc and await self._send(A.fec_wind_resistance(wrc)):
            self._wrc = wrc
        self._last = A.fec_track_resistance(grade, crr)
        await self._send(self._last)

    async def set_target_power(self, watts: float) -> None:
        self._last = A.fec_target_power(watts)
        await self._send(self._last)


def make_device(role: str, addr: str, metrics: Metrics, stick: AntStick, name: str = "",
                user: tuple = (75.0, 9.0, 2.1)) -> AntDevice:
    """The ANT+ device for `addr` (ant:<profile>:<number>) in `role`."""
    parsed = A.parse_address(addr)
    if parsed is None:
        raise ValueError(f"not an ANT+ address: {addr}")
    profile, number = parsed
    if role not in A.PROFILES[profile][3]:
        raise ValueError(f"an {A.PROFILES[profile][2]} can't be used as {role}")
    if profile == "fec":
        dev: AntDevice = AntFecTrainer(metrics, stick, profile, number, name,
                                       user_kg=user[0], bike_kg=user[1], wheel_m=user[2])
    elif profile == "pwr":
        dev = AntPowerMeter(metrics, stick, profile, number, name)
    elif profile == "hr":
        dev = AntHeartRate(metrics, stick, profile, number, name)
    else:
        dev = AntSpeedCadence(metrics, stick, profile, number, name, wheel_m=user[2])
    dev.role = role
    return dev
