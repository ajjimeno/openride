"""The ANT radio: one USB stick, up to `max_channels` channels (8 on ANTUSB2 / ANTUSB-m).

`AntNode` is the small interface the rest of openride uses; `OpenAntNode` implements it
with the optional `openant` library (pip install "openride[ant]"), and tests use the fake
in `openride.ant.fake`. Calls are blocking (run them in a thread); callbacks arrive on the
node's own thread.
"""
from __future__ import annotations

import errno
import functools
import logging
import threading
import time
from typing import Callable, Optional

log = logging.getLogger("openride.ant")

# channel event codes (ANT message protocol, channel response 0x40 with message id 0x01)
EVENT_RX_SEARCH_TIMEOUT = 0x01
EVENT_RX_FAIL = 0x02
EVENT_TRANSFER_TX_COMPLETED = 0x05
EVENT_TRANSFER_TX_FAILED = 0x06
EVENT_CHANNEL_CLOSED = 0x07
EVENT_RX_FAIL_GO_TO_SEARCH = 0x08

INSTALL_HINT = "ANT+ needs the optional extra: pip install \"openride[ant]\""


class AntError(Exception):
    """The stick can't be used right now (retry later: it may be plugged in, freed...)."""


class AntUnavailable(AntError):
    """ANT+ can't work on this install at all (library or libusb missing): don't retry."""


class AntNoStick(AntError):
    pass


# on_data(channel, payload[8], (device number, device type, transmission type) or None)
DataFn = Callable[[int, bytes, Optional[tuple]], None]
EventFn = Callable[[int, int], None]          # (channel, event code)
LostFn = Callable[[str], None]                # the stick went away (unplugged...)


class AntNode:
    max_channels = 8

    def start(self, on_data: DataFn, on_event: EventFn, on_lost: LostFn) -> None:
        """Open the stick and set the ANT+ network key. Raises AntError."""
        raise NotImplementedError

    def stop(self) -> None: ...

    def open_channel(self, ch: int, device_type: int, device_number: int, period: int,
                     rf: int = 57, trans_type: int = 0) -> None:
        """Open a receive (slave) channel that searches for ever; device number 0 = any.
        Extended messages are on, so on_data gets the sender's id (wildcard searches)."""
        raise NotImplementedError

    def close_channel(self, ch: int) -> None:
        raise NotImplementedError

    def send_acknowledged(self, ch: int, payload: bytes) -> bool:
        """Send 8 bytes to the device on `ch`; True once it acknowledged them."""
        raise NotImplementedError


@functools.lru_cache(maxsize=1)
def openant_status() -> tuple[bool, str]:
    """(usable, message): whether the optional ANT+ libraries are installed."""
    try:
        import openant  # noqa: F401
        import usb.core  # noqa: F401
    except ImportError:
        return False, INSTALL_HINT
    return True, ""


def _usb_error_message(e: Exception) -> str:
    code = getattr(e, "errno", None)
    text = str(e)
    if code in (errno.EACCES, errno.EPERM) or "Access denied" in text or "insufficient permissions" in text:
        return ("permission denied opening the ANT+ stick (Linux: add the udev rule from docs/troubleshooting.md, "
                "then unplug and replug it)")
    if code == errno.EBUSY or "Resource busy" in text:
        return "the ANT+ stick is in use by another program (Garmin Express, Zwift, TrainerRoad...): close it"
    return f"ANT+ stick error: {text or e.__class__.__name__}"


class OpenAntNode(AntNode):
    """ANT stick through openant's low-level `Ant` class (pyusb + libusb).

    openant's "easy" layer keeps every channel event in a queue nobody drains and retries
    failed acknowledged messages for ever, so we drive `openant.base.ant.Ant` directly: our
    own response waits, channel events, and unplug detection (its reader thread otherwise
    spins on USB errors after the stick is pulled out)."""

    RESPONSE_TIMEOUT = 2.0

    def __init__(self):
        self._ant = None
        self._thread: Optional[threading.Thread] = None
        self._cond = threading.Condition()
        self._responses: dict[tuple, int] = {}      # (channel, message id) -> response code
        self._events: list[tuple[int, int]] = []      # transfer / close events waited on
        self._lost_sent = False

    def start(self, on_data: DataFn, on_event: EventFn, on_lost: LostFn) -> None:
        ok, msg = openant_status()
        if not ok:
            raise AntUnavailable(msg)
        import usb.core
        from openant.base.ant import Ant
        from openant.base.driver import DriverNotFound
        from openant.devices import ANTPLUS_NETWORK_KEY

        try:
            ant = Ant()
        except DriverNotFound:
            raise AntNoStick("no ANT+ USB stick found") from None
        except usb.core.NoBackendError:
            raise AntUnavailable("ANT+ needs libusb: macOS `brew install libusb`, Linux `sudo apt install "
                                 "libusb-1.0-0`, Windows: install the WinUSB driver with Zadig (see docs/troubleshooting.md)") from None
        except (usb.core.USBError, ValueError, OSError) as e:
            raise AntError(_usb_error_message(e)) from None
        self._ant = ant
        self._lost_sent = False
        self.max_channels = 8

        def lost(reason: str) -> None:
            if not self._lost_sent:
                self._lost_sent = True
                ant._running = False         # ends openant's reader and dispatch loops
                on_lost(reason)

        # unplug detection: wrap the driver's read; timeouts are normal, anything else twice
        # in a row (No such device, pipe error...) means the stick is gone
        drv, read = ant._driver, ant._driver.read
        fails = [0]

        def guarded_read():
            try:
                data = read()
            except usb.core.USBTimeoutError:
                raise
            except usb.core.USBError as e:
                fails[0] += 1
                if getattr(e, "errno", None) == errno.ENODEV or fails[0] >= 3:
                    lost("the ANT+ stick was unplugged")
                    time.sleep(0.1)
                raise
            fails[0] = 0
            return data
        drv.read = guarded_read

        def on_response(channel, event, data):
            with self._cond:
                self._responses[(channel, event)] = data[0] if len(data) else 0
                self._cond.notify_all()

        def on_channel_event(channel, event, data):
            try:
                if event in (1000, 2000) and len(data) >= 8:   # openant's EVENT_RX_BROADCAST / _ACKNOWLEDGED
                    payload = bytes(data[:8])
                    ext = None
                    if len(data) >= 13 and data[8] & 0x80:
                        ext = (data[9] | (data[10] << 8), data[11], data[12])
                    on_data(channel, payload, ext)
                    return
                if event in (EVENT_TRANSFER_TX_COMPLETED, EVENT_TRANSFER_TX_FAILED, EVENT_CHANNEL_CLOSED):
                    with self._cond:
                        self._events.append((channel, event))
                        del self._events[:-32]
                        self._cond.notify_all()
                on_event(channel, event)
            except Exception:
                log.exception("ANT+ event handler failed")

        ant.response_function = on_response
        ant.channel_event_function = on_channel_event
        self._thread = threading.Thread(target=ant.start, name="openride.ant", daemon=True)
        self._thread.start()
        try:
            self._cmd(lambda: ant.set_network_key(0, list(ANTPLUS_NETWORK_KEY)), 0, 0x46)
            with self._cond:        # capabilities: how many channels this stick has
                self._responses.pop((None, 0x54), None)
            ant.request_message(0, 0x54)
            with self._cond:
                self._cond.wait_for(lambda: (None, 0x54) in self._responses, 1.0)
                n = self._responses.pop((None, 0x54), 0)
            if 1 <= n <= 15:
                self.max_channels = n
        except Exception:
            self.stop()
            raise

    def _cmd(self, send: Callable[[], None], channel: Optional[int], msg_id: int) -> None:
        with self._cond:
            self._responses.pop((channel, msg_id), None)
        try:
            send()
        except Exception as e:
            raise AntError(_usb_error_message(e)) from None
        deadline = time.monotonic() + self.RESPONSE_TIMEOUT
        with self._cond:
            while (channel, msg_id) not in self._responses:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AntError(f"ANT+ stick did not answer command 0x{msg_id:02x}")
                self._cond.wait(left)
            code = self._responses.pop((channel, msg_id))
        if code != 0:
            raise AntError(f"ANT+ command 0x{msg_id:02x} failed (code {code})")

    def stop(self) -> None:
        ant, self._ant = self._ant, None
        if ant is None:
            return
        try:
            if ant._running:
                for ch in range(self.max_channels):
                    try:
                        ant.close_channel(ch)
                    except Exception:
                        break
                ant.stop()
            else:                   # unplugged: the loops already ended; release the USB handle
                ant._driver.close()
        except Exception:
            pass

    def open_channel(self, ch: int, device_type: int, device_number: int, period: int,
                     rf: int = 57, trans_type: int = 0) -> None:
        a = self._ant
        if a is None:
            raise AntError("ANT+ stick not open")
        self._cmd(lambda: a.assign_channel(ch, 0x00, 0, None), ch, 0x42)
        self._cmd(lambda: a.set_channel_id(ch, device_number, device_type, trans_type), ch, 0x51)
        self._cmd(lambda: a.set_channel_period(ch, period), ch, 0x43)
        self._cmd(lambda: a.set_channel_search_timeout(ch, 0xFF), ch, 0x44)   # search for ever
        self._cmd(lambda: a.set_channel_rf_freq(ch, rf), ch, 0x45)
        try:
            self._cmd(lambda: a.enable_extended_messages(ch, 1), ch, 0x66)
        except AntError:
            pass   # older sticks: no extended data (wildcard scans can't tell device numbers)
        self._cmd(lambda: a.open_channel(ch), ch, 0x4B)

    def close_channel(self, ch: int) -> None:
        a = self._ant
        if a is None:
            return
        with self._cond:
            self._events = [e for e in self._events if e != (ch, EVENT_CHANNEL_CLOSED)]
        try:
            self._cmd(lambda: a.close_channel(ch), ch, 0x4C)
            self._wait_event(ch, (EVENT_CHANNEL_CLOSED,), 2.0)
        except AntError:
            pass
        try:
            self._cmd(lambda: a.unassign_channel(ch), ch, 0x41)
        except AntError:
            pass

    def _wait_event(self, ch: int, codes: tuple, timeout: float) -> Optional[int]:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for e in self._events:
                    if e[0] == ch and e[1] in codes:
                        self._events.remove(e)
                        return e[1]
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)

    def send_acknowledged(self, ch: int, payload: bytes) -> bool:
        a = self._ant
        if a is None:
            return False
        with self._cond:
            self._events = [e for e in self._events
                            if not (e[0] == ch and e[1] in (EVENT_TRANSFER_TX_COMPLETED, EVENT_TRANSFER_TX_FAILED))]
        a.send_acknowledged_data(ch, list(payload))      # goes out in the channel's next time slot
        return self._wait_event(ch, (EVENT_TRANSFER_TX_COMPLETED, EVENT_TRANSFER_TX_FAILED), 1.5) \
            == EVENT_TRANSFER_TX_COMPLETED
