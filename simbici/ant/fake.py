"""An in-memory ANT node for tests (and trying the ANT+ code paths without a stick).

Devices "in range" are added with `add_device`; `broadcast` makes one of them send a page,
delivered to every open channel that matches it (by type, and device number unless the
channel is a wildcard search) the way a real stick would. `unplug` / `plug` simulate the
stick going away and coming back; `present=False` = no stick at all.
"""
from __future__ import annotations

from typing import Optional

from .node import (EVENT_CHANNEL_CLOSED, EVENT_RX_FAIL_GO_TO_SEARCH, AntError, AntNoStick,
                   AntNode, DataFn, EventFn, LostFn)


class FakeAntNode(AntNode):
    def __init__(self, max_channels: int = 8, present: bool = True, error: str = ""):
        self.max_channels = max_channels
        self.present = present
        self.error = error                    # e.g. a permission error to raise on start
        self.devices: dict[tuple[int, int], int] = {}     # (type, number) -> transmission type
        self.channels: dict[int, dict] = {}   # open channels: ch -> {type, number, period, paired}
        self.sent: list[tuple[int, bytes]] = []           # acknowledged messages sent
        self.ack_ok = True
        self.started = 0
        self.running = False
        self._cb: Optional[tuple[DataFn, EventFn, LostFn]] = None

    # ---------------------------------------------------------- AntNode --
    def start(self, on_data: DataFn, on_event: EventFn, on_lost: LostFn) -> None:
        if not self.present:
            raise AntNoStick("no ANT+ USB stick found")
        if self.error:
            raise AntError(self.error)
        self._cb = (on_data, on_event, on_lost)
        self.channels.clear()
        self.started += 1
        self.running = True

    def stop(self) -> None:
        self.running = False
        self.channels.clear()

    def open_channel(self, ch: int, device_type: int, device_number: int, period: int,
                     rf: int = 57, trans_type: int = 0) -> None:
        if not self.running:
            raise AntError("ANT+ stick not open")
        if ch in self.channels or not 0 <= ch < self.max_channels:
            raise AntError(f"channel {ch} not available")
        self.channels[ch] = {"type": device_type, "number": device_number, "period": period, "rf": rf,
                             "paired": device_number or None}

    def close_channel(self, ch: int) -> None:
        if self.channels.pop(ch, None) is not None and self._cb:
            self._cb[1](ch, EVENT_CHANNEL_CLOSED)

    def send_acknowledged(self, ch: int, payload: bytes) -> bool:
        if not self.running or ch not in self.channels:
            raise AntError("channel not open")
        self.sent.append((ch, bytes(payload)))
        return self.ack_ok

    # ------------------------------------------------------ test helpers --
    def add_device(self, device_type: int, number: int, trans_type: int = 1) -> None:
        self.devices[(device_type, number)] = trans_type

    def broadcast(self, device_type: int, number: int, payload: bytes) -> int:
        """Device (type, number) sends `payload`; returns how many channels received it.
        A wildcard channel pairs with the first device it hears, as on the real radio."""
        if not self.running or self._cb is None:
            return 0
        assert len(payload) == 8
        trans = self.devices.get((device_type, number), 1)
        n = 0
        for ch, c in list(self.channels.items()):
            if c["type"] not in (0, device_type):
                continue
            if c["paired"] is None:
                c["paired"] = number
            if c["paired"] != number:
                continue
            self._cb[0](ch, bytes(payload), (number, device_type, trans))
            n += 1
        return n

    def lose_signal(self, ch: int) -> None:
        """The device on `ch` went out of range: the channel goes back to searching."""
        if self._cb:
            self._cb[1](ch, EVENT_RX_FAIL_GO_TO_SEARCH)

    def close_by_radio(self, ch: int) -> None:
        """The stick closed the channel by itself (e.g. a search timeout)."""
        if self.channels.pop(ch, None) is not None and self._cb:
            self._cb[1](ch, EVENT_CHANNEL_CLOSED)

    def unplug(self) -> None:
        self.present = False
        self.running = False
        self.channels.clear()
        if self._cb:
            self._cb[2]("the ANT+ stick was unplugged")

    def plug(self) -> None:
        self.present = True
