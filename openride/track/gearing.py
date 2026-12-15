"""The fixed gear of a track bike: one chainring, one sprocket, no freewheel.

On a fixed gear the pedals turn with the rear wheel, so cadence and speed are tied together:
cadence = speed / development, where the development is how far the bike moves per pedal
turn (chainring / sprocket x wheel circumference). Track riders talk in metres of development
or gear inches (the diameter of the equivalent penny-farthing wheel).

On the trainer the chosen gear works like one of the virtual gears (session.py): the bike's
real gear stays where it is and the trainer resists as if the chain were on chainring x
sprocket, for the whole ride; there is no shifting.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..session import WHEEL_M

CHAINRINGS = tuple(range(44, 67))      # 44 to 66 teeth
SPROCKETS = tuple(range(12, 19))       # 12 to 18 teeth
INCH = 0.0254


@dataclass(frozen=True)
class Gear:
    chainring: int = 50
    sprocket: int = 14

    @classmethod
    def clean(cls, chainring, sprocket, default: "Gear" = None) -> "Gear":
        """A gear from untrusted input; anything outside the offered teeth gives `default`."""
        default = default or cls()
        try:
            c, s = int(chainring), int(sprocket)
        except (TypeError, ValueError):
            return default
        if c not in CHAINRINGS or s not in SPROCKETS:
            return default
        return cls(c, s)

    @property
    def ratio(self) -> float:
        return self.chainring / self.sprocket

    @property
    def development(self) -> float:
        """Metres the bike moves per pedal turn."""
        return self.ratio * WHEEL_M

    @property
    def inches(self) -> float:
        """Gear inches: the ratio times the wheel's diameter in inches."""
        return self.ratio * WHEEL_M / math.pi / INCH

    def cadence(self, speed_mps: float) -> float:
        """The cadence (rpm) a fixed gear turns at `speed_mps`."""
        return max(0.0, speed_mps) / self.development * 60.0

    def speed(self, cadence_rpm: float) -> float:
        """The speed (m/s) a fixed gear gives at `cadence_rpm`."""
        return max(0.0, cadence_rpm) / 60.0 * self.development

    def label(self) -> str:
        return f"{self.chainring}x{self.sprocket}"

    def info(self) -> dict:
        return {"chainring": self.chainring, "sprocket": self.sprocket, "ratio": round(self.ratio, 3),
                "development_m": round(self.development, 2), "inches": round(self.inches, 1)}


# Typical gears per event (seniors, 2020s): sprinters push the biggest, pursuiters a bit less,
# behind the derny a moderate one you can spin at 130+ rpm when it winds up
DEFAULT_GEARS = {
    "f200": Gear(64, 14), "500": Gear(60, 14), "kilo": Gear(62, 14), "ip3000": Gear(58, 14),
    "ip4000": Gear(60, 14), "hour": Gear(58, 14), "derny": Gear(54, 14), "free": Gear(48, 16),
    # bunch races: a gear that spins up for the sprints; the keirin a sprinter's
    "scratch": Gear(54, 14), "elimination": Gear(54, 14), "tempo": Gear(54, 14), "points": Gear(54, 14),
    "keirin": Gear(60, 14),
}


def table() -> dict:
    """The offered teeth, for the gear picker."""
    return {"chainrings": list(CHAINRINGS), "sprockets": list(SPROCKETS), "wheel_m": WHEEL_M,
            "defaults": {k: g.info() for k, g in DEFAULT_GEARS.items()}}
