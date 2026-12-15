"""A standard 250 m indoor velodrome.

The track is laid out along its measurement (black) line, 20 cm from the inner edge of the
riding surface, which is exactly 250 m long: two straights and two bends, each bend a circular
arc between two transition curves (clothoids: the curvature grows linearly, as on real
tracks, so riders are not thrown sideways where a bend starts). The banking eases from about
12 degrees on the straights to about 42 degrees in the bends along the transitions.

Distances along the track, ``s``, are metres along the black line from the finish line, in
the riding direction (anticlockwise seen from above: riders turn left). Positions are in a
plan view with x and y in metres around the track's centre. A rider's ``lane`` is how far up
the track (metres, along the surface) they ride above the black line.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

LENGTH = 250.0
RADIUS = 22.0          # bends: radius of the black line's circular arc
TRANSITION = 18.0      # length of each transition curve
WIDTH = 7.0            # riding surface, inner edge to the outer rail
COTE_WIDTH = 0.9       # the côte d'azur, the blue band below the inner edge
BANK_STRAIGHT = 12.0   # degrees
BANK_BEND = 42.0
STEP = 0.05            # integration step (m) for the plan of the black line
# lines across the surface, metres up from the inner edge
LINES = {"measurement": 0.20, "sprinter": 0.85, "stayer": 2.50}
MEASUREMENT = LINES["measurement"]
G = 9.80665


@dataclass
class TrackPoint:
    s: float            # metres along the black line from the finish line (0 <= s < 250)
    x: float
    y: float
    heading: float      # radians, direction of riding in the plan (0 = +x, anticlockwise)
    curvature: float    # 1/m, positive turning left
    bank: float         # degrees


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


class Velodrome:
    """The geometry of the track. ``u`` is the layout parameter, metres along the black line
    from the start of the home straight; ``s`` counts from the finish line."""

    def __init__(self, length: float = LENGTH, radius: float = RADIUS, transition: float = TRANSITION,
                 width: float = WIDTH, bank_straight: float = BANK_STRAIGHT, bank_bend: float = BANK_BEND):
        self.length, self.radius, self.transition = length, radius, transition
        self.width, self.bank_straight, self.bank_bend = width, bank_straight, bank_bend
        # 2 straights + 2 bends (transition, arc, transition): 2 Ls + 2 Lt + 2 pi R = length
        self.straight = (length - 2 * math.pi * radius) / 2 - transition
        if self.straight <= 0 or transition >= math.pi * radius:
            raise ValueError("the bends don't fit in that length")
        # the finish line three quarters down the home straight; the pursuit lines in the
        # middle of each straight; the 200 m line 200 m before the finish
        self.u_finish = 0.75 * self.straight
        self.marks = {
            "finish": 0.0,
            "200m": (length - 200.0) % length,
            "pursuit_home": self.s_of(self.straight / 2),
            "pursuit_back": self.s_of(self.straight / 2 + length / 2),
        }
        self._build()

    # ---------------------------------------------------------- layout ---
    def s_of(self, u: float) -> float:
        return (u - self.u_finish) % self.length

    def u_of(self, s: float) -> float:
        return (s + self.u_finish) % self.length

    def _section(self, u: float) -> tuple[str, float]:
        """Which part of the lap `u` is on and how far into it: straight, in (transition into a
        bend), arc, out (transition out of it)."""
        half = self.length / 2
        v = u % half
        ls, lt = self.straight, self.transition
        arc = math.pi * self.radius - lt
        for name, n in (("straight", ls), ("in", lt), ("arc", arc), ("out", lt)):
            if v < n:
                return name, v
            v -= n
        return "out", lt

    def curvature_u(self, u: float) -> float:
        name, v = self._section(u)
        r, lt = self.radius, self.transition
        if name == "straight":
            return 0.0
        if name == "in":
            return v / (r * lt)
        if name == "arc":
            return 1.0 / r
        return (lt - v) / (r * lt)

    def heading_u(self, u: float) -> float:
        """Heading at `u`: the curvature integrated (exactly, it is piecewise linear)."""
        u %= self.length
        half = self.length / 2
        base = math.pi if u >= half else 0.0
        name, v = self._section(u)
        r, lt = self.radius, self.transition
        if name == "straight":
            return base
        if name == "in":
            return base + v * v / (2 * r * lt)
        if name == "arc":
            return base + lt / (2 * r) + v / r
        return base + lt / (2 * r) + (math.pi * r - lt) / r + (lt * v - v * v / 2) / (r * lt)

    def bank_u(self, u: float) -> float:
        """Banking (degrees): flat-ish on the straights, steep in the bends, easing along the
        transitions (smoothstep: continuous, with a continuous rate of change)."""
        name, v = self._section(u)
        a, b = self.bank_straight, self.bank_bend
        if name == "straight":
            return a
        if name == "arc":
            return b
        t = _smoothstep(v / self.transition)
        return a + (b - a) * (t if name == "in" else 1.0 - t)

    def _build(self) -> None:
        """The plan of the black line, integrated from its heading in small steps."""
        n = int(round(self.length / STEP))
        h = self.length / n
        xs, ys = [0.0], [0.0]
        x = y = 0.0
        for i in range(n):
            th = self.heading_u((i + 0.5) * h)       # midpoint rule: second-order accurate
            x += h * math.cos(th)
            y += h * math.sin(th)
            xs.append(x)
            ys.append(y)
        # the lap closes (centrally symmetric layout): centre it on the symmetry point
        cx, cy = xs[n // 2] / 2, ys[n // 2] / 2
        self._h = h
        self._x = [v - cx for v in xs]
        self._y = [v - cy for v in ys]
        self.closure = math.hypot(xs[-1], ys[-1])

    # ------------------------------------------------------------ query ---
    def at(self, s: float) -> TrackPoint:
        """The black line at `s` metres from the finish line (any number of laps)."""
        s %= self.length
        u = self.u_of(s)
        k = u / self._h
        i = min(int(k), len(self._x) - 2)
        f = k - i
        x = self._x[i] + (self._x[i + 1] - self._x[i]) * f
        y = self._y[i] + (self._y[i + 1] - self._y[i]) * f
        return TrackPoint(s, x, y, self.heading_u(u) % (2 * math.pi), self.curvature_u(u), self.bank_u(u))

    def bank(self, s: float) -> float:
        return self.bank_u(self.u_of(s % self.length))

    def curvature(self, s: float) -> float:
        return self.curvature_u(self.u_of(s % self.length))

    def section(self, s: float) -> str:
        return self._section(self.u_of(s % self.length))[0]

    def surface(self, s: float, y: float) -> tuple[float, float, float]:
        """(x, y, height) of the point `y` metres up the track from the inner edge, measured
        along the surface (negative: down on the côte d'azur). The inner edge is level at
        height 0; the surface rises outwards at the banking angle."""
        p = self.at(s)
        bank = math.radians(p.bank)
        if y < 0:     # the côte d'azur slopes at half the banking
            bank /= 2
        horiz = (y - MEASUREMENT) * math.cos(math.radians(p.bank)) if y >= 0 else \
            -MEASUREMENT * math.cos(math.radians(p.bank)) + y * math.cos(bank)
        ox, oy = math.sin(p.heading), -math.cos(p.heading)       # outwards (right of the heading)
        return p.x + ox * horiz, p.y + oy * horiz, y * math.sin(bank)

    def lane_length(self, lane: float) -> float:
        """One lap `lane` metres above the black line. For a closed convex curve a parallel at
        distance d is 2*pi*d longer (Steiner); the banking leans the lane over, so its plan
        offset is lane * cos(bank), taken at the bends' banking where the length is gained."""
        return self.length + 2 * math.pi * max(0.0, lane) * math.cos(math.radians(self.bank_bend))

    def lane_ratio(self, lane: float) -> float:
        """Metres of black line covered per metre ridden `lane` metres up the track."""
        return self.length / self.lane_length(lane)

    def lean(self, s: float, speed: float, lane: float = 0.0) -> float:
        """How far (degrees from vertical) a rider leans at `speed` m/s: the angle at which
        gravity and the turn balance (tan = v^2 k / g), kept near the banking so the bike
        stays on the boards at low speed and on the straights."""
        k = self.curvature(s)
        if k > 0:
            k = 1.0 / (1.0 / k + max(0.0, lane) * math.cos(math.radians(self.bank(s))))
        phys = math.degrees(math.atan(speed * speed * k / G))
        b = self.bank(s)
        return max(b - 12.0, min(b + 8.0, phys))

    def black_line_length(self, step: float = 0.05) -> float:
        """The measured length of the black line in 3D (its height follows the banking)."""
        n = int(round(self.length / step))
        step = self.length / n
        prev, total = None, 0.0
        for i in range(n + 1):
            s = i * step
            x, y, z = self.surface(s, MEASUREMENT)
            if prev is not None:
                total += math.dist(prev, (x, y, z))
            prev = (x, y, z)
        return total

    # ------------------------------------------------------------- laps ---
    @staticmethod
    def laps_done(pos: float, length: float = LENGTH) -> int:
        """Whole laps ridden `pos` metres (black line) after the start."""
        return int(math.floor(max(0.0, pos) / length + 1e-9))

    def crossings(self, s0: float, pos_a: float, pos_b: float, mark_s: float) -> list[float]:
        """Positions (metres from the start, which is at s0) in (pos_a, pos_b] where the rider
        crosses the line at `mark_s`."""
        L = self.length
        first = (mark_s - s0) % L            # first crossing after the start (0 = the start line)
        out = []
        k = math.ceil((pos_a - first) / L + 1e-12)
        p = first + k * L
        while p <= pos_b + 1e-12:
            if p > pos_a:
                out.append(p)
            p += L
        return out

    # ------------------------------------------------------ for clients ---
    def sample(self, step: float = 0.5) -> dict:
        """The track for the 3D view: the black line every `step` metres from the finish line
        as [x, y, heading, bank], plus the dimensions and where the lines are."""
        n = int(round(self.length / step))
        pts = []
        for i in range(n):
            p = self.at(i * step)
            pts.append([round(p.x, 4), round(p.y, 4), round(p.heading, 5), round(p.bank, 3)])
        return {"length": self.length, "step": self.length / n, "width": self.width,
                "cote": COTE_WIDTH, "lines": LINES, "marks": {k: round(v, 3) for k, v in self.marks.items()},
                "radius": self.radius, "straight": round(self.straight, 3), "transition": self.transition,
                "points": pts}

    def route_data(self, start_s: float = 0.0, name: str = "Velodrome 250 m",
                   rid: str = "velodrome-250") -> dict:
        """A loop route along the black line from `start_s`, for the ride session: flat, at
        "Null Island" (0, 0), which is where position-less rides conventionally sit. The track
        is never exported with positions (see TrackSession.save)."""
        m_per_deg = 111_320.0
        pts = []
        n = 250
        for i in range(n + 1):
            d = self.length * i / n
            p = self.at(start_s + d)
            pts.append([round(p.y / m_per_deg, 8), round(p.x / m_per_deg, 8), 0.0, round(d, 3)])
        return {"id": rid, "name": name, "points": pts, "loop": True, "distance_m": self.length,
                "ascent_m": 0.0}


@lru_cache(maxsize=1)
def standard() -> Velodrome:
    return Velodrome()

