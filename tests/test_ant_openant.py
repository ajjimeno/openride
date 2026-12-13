"""OpenAntNode against the real openant library, with a scripted USB stick in place of the
driver (skipped when openant isn't installed). It checks the glue: the bytes we make openant
send, how its responses and channel events reach us, extended (device id) data, acknowledged
messages, and unplug detection."""
import errno
import queue
import threading
import time
from functools import reduce

import pytest

pytest.importorskip("openant")
usb_core = pytest.importorskip("usb.core")

import openant.base.ant as oa_ant  # noqa: E402

from openride.ant import node as anode  # noqa: E402


def frame(mid, data):
    b = [0xA4, len(data), mid] + list(data)
    return bytes(b + [reduce(lambda x, y: x ^ y, b)])


class ScriptedStick:
    """Answers like an ANT USB stick: a response for every command, capabilities, channel
    closed events, acknowledged-transfer completion; broadcasts from devices on request."""

    def __init__(self):
        self.out = queue.Queue()
        self.written: list[tuple[int, bytes]] = []
        self.open_channels: set[int] = set()
        self.gone = False
        self.pending_ack: list[int] = []

    def open(self):
        pass

    def close(self):
        pass

    def write(self, data):
        data = bytes(data)
        mid, body = data[2], data[3:-1]
        self.written.append((mid, body))
        if mid == 0x4A:                                   # reset
            self.out.put(frame(0x6F, [0x20]))
        elif mid == 0x4D and body[1] == 0x54:             # capabilities: 8 channels, 3 networks
            self.out.put(frame(0x54, [8, 3, 0, 0, 0, 0]))
        elif mid == 0x4F:                                 # acknowledged data, in its time slot
            self.out.put(frame(0x40, [body[0], 0x01, anode.EVENT_TRANSFER_TX_COMPLETED]))
        elif mid in (0x46, 0x42, 0x51, 0x43, 0x44, 0x45, 0x66, 0x4B, 0x4C, 0x41):
            ch = body[0]
            self.out.put(frame(0x40, [ch, mid, 0x00]))
            if mid == 0x4B:
                self.open_channels.add(ch)
            if mid == 0x4C:
                self.open_channels.discard(ch)
                self.out.put(frame(0x40, [ch, 0x01, anode.EVENT_CHANNEL_CLOSED]))

    def read(self):
        if self.gone:
            raise usb_core.USBError("No such device", errno=errno.ENODEV)
        try:
            return self.out.get(timeout=0.05)
        except queue.Empty:
            raise usb_core.USBTimeoutError("timeout", errno=errno.ETIMEDOUT) from None

    def broadcast(self, ch, payload, number, dtype, trans=1):
        self.out.put(frame(0x4E, [ch] + list(payload) + [0x80, number & 0xFF, number >> 8, dtype, trans]))


@pytest.fixture
def stick(monkeypatch):
    s = ScriptedStick()
    monkeypatch.setattr(oa_ant, "find_driver", lambda: s)
    monkeypatch.setattr(oa_ant.Ant, "_RESET_WAIT", 0.01)
    return s


def wait(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_openant_node_end_to_end(stick):
    data, events, lost = [], [], []
    n = anode.OpenAntNode()
    n.start(lambda *a: data.append(a), lambda *a: events.append(a), lost.append)
    try:
        assert n.max_channels == 8
        key = next(b for m, b in stick.written if m == 0x46)
        assert key[0] == 0 and len(key) == 9                     # network 0 + 8-byte ANT+ key

        n.open_channel(2, 17, 1234, 8192, 57)
        cfg = [(m, b) for m, b in stick.written if b[:1] == bytes([2])]
        assert [m for m, _ in cfg] == [0x42, 0x51, 0x43, 0x44, 0x45, 0x66, 0x4B]
        assert cfg[1][1] == bytes([2, 0xD2, 0x04, 17, 0])         # set channel id: 1234, FE-C, any
        assert cfg[2][1] == bytes([2, 0x00, 0x20])                # period 8192
        assert cfg[3][1] == bytes([2, 0xFF])                      # search for ever
        assert cfg[4][1] == bytes([2, 57])                        # 2457 MHz

        payload = bytes([0x19, 1, 90, 0, 0, 250, 0, 0x30])
        stick.broadcast(2, payload, 1234, 17)
        wait(lambda: data)
        assert data[0] == (2, payload, (1234, 17, 1))

        def beacon():                                     # acks go out in the next time slot
            for i in range(40):
                time.sleep(0.02)
                stick.broadcast(2, bytes([0x10, 0x19, i, 0, 0, 0, 0xFF, 0x30]), 1234, 17)
        t = threading.Thread(target=beacon)
        t.start()
        assert n.send_acknowledged(2, bytes([0x33, 0xFF, 0xFF, 0xFF, 0xFF, 0x2D, 0x50, 80]))
        t.join()
        assert (0x4F, bytes([2, 0x33, 0xFF, 0xFF, 0xFF, 0xFF, 0x2D, 0x50, 80])) in stick.written

        n.close_channel(2)
        assert [m for m, b in stick.written if b[:1] == bytes([2]) and m in (0x4C, 0x41)] == [0x4C, 0x41]
        assert (2, anode.EVENT_CHANNEL_CLOSED) in events

        stick.gone = True                                     # unplugged
        wait(lambda: lost)
        assert "unplugged" in lost[0]
    finally:
        n.stop()
