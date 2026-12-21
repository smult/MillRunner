"""
Tallene fullskjermvisningen viser mens ei rute løpes: fart, stigning, høyde, tid, kilometertider og
avstanden til et tidligere løp av samme rute.

Alt regnes ut fra statusen motoren holder. Ingenting her bruker nett eller grensesnitt.
"""

from __future__ import annotations

import bisect
import math
import time
from dataclasses import dataclass, field

from . import ghost as G
from .route import Profile, Route, RouteRun


@dataclass
class Course:
    """Ruta som løpes, gjort klar for raske oppslag mens løpet går."""
    name: str
    route: Route
    cd: list[float]
    prof: Profile
    total: float
    climb: list[float] = field(default_factory=list)    # høydemeter opp fra start, per punkt i profilen
    parts: list[tuple] = field(default_factory=list)    # (fra meter, til meter, stigning på mølla)
    starts: list[float] = field(default_factory=list)   # der hver del begynner

    @staticmethod
    def of(run: RouteRun, segs: list) -> "Course":
        route = Route(run.name, list(run.points))
        prof = run.prof or Profile()
        climb, up = [0.0], 0.0
        for a, b in zip(prof.ele, prof.ele[1:]):
            up += max(0.0, b - a)
            climb.append(up)
        parts, d = [], 0.0
        for s in segs:
            parts.append((d, d + s.length, s.incline or 0.0))
            d += s.length
        return Course(run.name, route, route.cumdist(), prof, prof.total or run.meters, climb, parts,
                      [p[0] for p in parts])

    @property
    def ascent(self) -> float:
        return self.climb[-1] if self.climb else 0.0

    @property
    def lowest(self) -> float:
        return min(self.prof.ele) if self.prof.ele else 0.0

    @property
    def highest(self) -> float:
        return max(self.prof.ele) if self.prof.ele else 0.0

    def position(self, d: float) -> tuple[float, float] | None:
        """(lat, lon) d meter ut i ruta."""
        return self.route.position_at(d, self.cd) if self.cd else None

    def heading(self, d: float, span: float = 12.0) -> float | None:
        """Retningen ruta går i ved d, i grader med klokka fra nord."""
        a, b = self.position(max(0.0, d - span / 2)), self.position(min(self.total, d + span / 2))
        if not a or not b or a == b:
            return None
        east = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
        north = math.radians(b[0] - a[0])
        return math.degrees(math.atan2(east, north)) % 360

    def climbed(self, d: float) -> float:
        """Høydemeter opp fra start til d."""
        dist = self.prof.dist
        if len(dist) < 2:
            return 0.0
        d = min(max(d, 0.0), dist[-1])
        i = min(len(dist) - 2, max(0, bisect.bisect_right(dist, d) - 1))
        span = dist[i + 1] - dist[i]
        return self.climb[i] + (self.climb[i + 1] - self.climb[i]) * ((d - dist[i]) / span if span else 0.0)

    def part_at(self, d: float) -> int:
        return min(len(self.parts) - 1, max(0, bisect.bisect_right(self.starts, d) - 1))

    def next_change(self, d: float) -> tuple[float, float] | None:
        """(ny stigning, meter dit) for neste gang mølla endrer stigning, eller None på siste del."""
        if not self.parts:
            return None
        i = self.part_at(d)
        if i + 1 >= len(self.parts):
            return None
        return self.parts[i + 1][2], max(0.0, self.parts[i][1] - d)


@dataclass
class Live:
    phase: str
    done: float = 0.0               # meter
    total: float = 0.0
    elapsed: float = 0.0            # sekunder
    left: float = 0.0               # sekunder igjen (anslag)
    speed: float = 0.0              # km/t nå
    target: float = 0.0             # km/t ruta ble startet med
    avg: float = 0.0                # km/t i snitt
    incline: float = 0.0            # prosent på mølla nå
    grade: float = 0.0              # prosent i terrenget der du er
    ele: float = 0.0                # moh.
    climbed: float = 0.0            # høydemeter opp så langt
    ascent: float = 0.0             # høydemeter opp i hele ruta
    next: tuple | None = None       # (stigning, meter dit)
    pulse: int | None = None
    kcal: float | None = None
    ghost_at: float | None = None   # hvor langt ghosten har kommet (meter)
    ghost_dt: float | None = None   # sekunder mot ghosten: negativt er foran
    ghost_dm: float | None = None   # meter mot ghosten: positivt er foran
    ghost_done: bool = False        # ghosten er i mål, eller kom ikke lenger

    @property
    def frac(self) -> float:
        return min(1.0, max(0.0, self.done / self.total)) if self.total else 0.0

    @property
    def finish(self) -> float:
        """Antatt sluttid."""
        return self.elapsed + self.left


def snapshot(state, course: Course, ghost: G.Run | None = None) -> Live:
    segs = state.segs
    seg = segs[min(state.idx, len(segs) - 1)]
    done = min(max(state.distance, 0.0), course.total)
    elapsed = state.elapsed
    if state.phase == "done":           # klokka stoppes der ruta slutter, ikke der båndet stoppet
        elapsed = G.finish_time(state.track, course.total) or elapsed
    live = Live(state.phase, done, course.total, elapsed, target=segs[0].speed, ascent=course.ascent)
    running = state.phase == "running"
    actual = state.data.get("fart_kmh")
    live.speed = (actual if actual is not None and actual > 0.5 else seg.speed) if running else 0.0
    live.left = state.total_left if running else (course.total / (segs[0].speed / 3.6) if elapsed == 0 else 0.0)
    live.avg = done / elapsed * 3.6 if elapsed > 0 else 0.0
    inc = state.data.get("stigning_pct")
    live.incline = inc if inc is not None and running else (seg.incline or 0.0)
    live.grade = course.prof.grade_at(done, 60.0) if course.prof.dist else 0.0
    live.ele = course.prof.ele_at(done)
    live.climbed = course.climbed(done)
    live.next = course.next_change(done)
    pulse = state.data.get("puls")
    live.pulse = int(pulse) if pulse else None
    live.kcal = state.data.get("kcal")
    if ghost:
        live.ghost_at = min(ghost.dist_at(elapsed), course.total)
        live.ghost_done = elapsed >= ghost.seconds
        if elapsed > 0:
            live.ghost_dt, live.ghost_dm = G.gap(ghost, elapsed, done)
    return live


@dataclass
class Split:
    km: int                     # 1, 2, 3 …
    seconds: float              # tiden brukt på denne kilometeren (så langt, for den som går nå)
    meters: float               # 1000, eller mindre for den som går nå
    delta: float | None = None  # mot ghostens tid på samme kilometer: negativt er raskere
    open: bool = False          # kilometeren går nå


def splits(track: list, ghost: G.Run | None = None) -> list[Split]:
    """Kilometertidene så langt, og den som går nå sist."""
    if len(track) < 2:
        return []
    mine = G.km_times(track)
    theirs = G.km_times(ghost.track) if ghost else []
    out, prev = [], 0.0
    for n, t in enumerate(mine):
        delta = None
        if n < len(theirs):
            delta = (t - prev) - (theirs[n] - (theirs[n - 1] if n else 0.0))
        out.append(Split(n + 1, t - prev, 1000.0, delta))
        prev = t
    end_t, end_d = float(track[-1][0]), float(track[-1][1])
    rest = end_d - len(mine) * 1000.0
    if rest > 1.0:
        out.append(Split(len(mine) + 1, end_t - prev, rest, None, True))
    return out


# ---------------------------------------------------------------- tekst

MONTHS = ("jan.", "feb.", "mars", "apr.", "mai", "juni", "juli", "aug.", "sep.", "okt.", "nov.", "des.")


def day(stamp: float) -> str:
    """14. des."""
    t = time.localtime(stamp)
    return f"{t.tm_mday}. {MONTHS[t.tm_mon - 1]}"


def clock(secs: float) -> str:
    """1:02:03 eller 12:03."""
    secs = max(0, int(secs + 0.5))
    h, m, s = secs // 3600, secs // 60 % 60, secs % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def signed(secs: float) -> str:
    """−0:12 eller +1:05. Minustegn når du er raskere."""
    n = int(abs(secs) + 0.5)
    if n == 0:
        return "0:00"
    return f"{'−' if secs < 0 else '+'}{n // 60}:{n % 60:02d}"


def km(meters: float, decimals: int = 2) -> str:
    return f"{meters / 1000:.{decimals}f}".replace(".", ",")


def num(v: float, decimals: int = 1) -> str:
    return f"{v:.{decimals}f}".replace(".", ",")
