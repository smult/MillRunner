"""
Rute: en løype med høydeprofil som mølla følger med stigningen.

Ei rute er en liste punkter (breddegrad, lengdegrad, høyde). Den kan leses fra GPX eller tegnes i kartet.
For å kjøre den på mølla lages en plan: ruta deles i biter, og hver bit får stigningen terrenget har der.
Ingenting her bruker nett eller grensesnitt, så alt kan testes for seg.
"""

from __future__ import annotations

import bisect
import math
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from .workout import Segment

EARTH = 6_371_008.8     # meter
SAMPLE = 10.0           # avstand mellom punktene i høydeprofilen (m)
SMOOTH = 120.0          # høyden glattes over så mange meter (GPS-høyder hopper)
CHUNK = 100.0           # stigningen på mølla endres høyst så ofte (m)

Point = tuple  # (lat, lon, høyde eller None)


def haversine(a: Point, b: Point) -> float:
    """Avstand i meter mellom to punkter (lat, lon, …)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH * math.asin(min(1.0, math.sqrt(h)))


@dataclass
class Profile:
    """Glattet høydeprofil med fast avstand mellom punktene."""
    dist: list[float] = field(default_factory=list)   # meter fra start
    ele: list[float] = field(default_factory=list)    # meter over havet

    @property
    def total(self) -> float:
        return self.dist[-1] if self.dist else 0.0

    def ele_at(self, d: float) -> float:
        if not self.dist:
            return 0.0
        d = min(max(d, 0.0), self.total)
        i = min(len(self.dist) - 2, max(0, bisect.bisect_right(self.dist, d) - 1))
        if len(self.dist) == 1:
            return self.ele[0]
        span = self.dist[i + 1] - self.dist[i]
        t = (d - self.dist[i]) / span if span else 0.0
        return self.ele[i] + (self.ele[i + 1] - self.ele[i]) * t

    def grade_at(self, d: float, span: float = 50.0) -> float:
        """Stigning i prosent rundt d."""
        a, b = max(0.0, d - span / 2), min(self.total, d + span / 2)
        return (self.ele_at(b) - self.ele_at(a)) / (b - a) * 100 if b > a else 0.0


@dataclass
class Stats:
    meters: float = 0.0
    ascent: float = 0.0
    descent: float = 0.0
    lowest: float = 0.0
    highest: float = 0.0
    steepest: float = 0.0   # prosent, over 100 m


@dataclass
class Route:
    name: str = "Rute"
    points: list[Point] = field(default_factory=list)
    waypoints: list[tuple] = field(default_factory=list)   # (lat, lon) brukeren klikket da ruta ble tegnet

    @property
    def has_elevation(self) -> bool:
        return len(self.points) >= 2 and all(p[2] is not None for p in self.points)

    def cumdist(self) -> list[float]:
        out, d = [0.0], 0.0
        for a, b in zip(self.points, self.points[1:]):
            d += haversine(a, b)
            out.append(d)
        return out if self.points else []

    @property
    def meters(self) -> float:
        cd = self.cumdist()
        return cd[-1] if cd else 0.0

    def position_at(self, d: float, cd: list[float] | None = None) -> tuple[float, float] | None:
        """(lat, lon) d meter ut i ruta."""
        if not self.points:
            return None
        cd = cd or self.cumdist()
        d = min(max(d, 0.0), cd[-1])
        i = min(len(cd) - 2, max(0, bisect.bisect_right(cd, d) - 1))
        if len(self.points) == 1:
            return self.points[0][0], self.points[0][1]
        span = cd[i + 1] - cd[i]
        t = (d - cd[i]) / span if span else 0.0
        a, b = self.points[i], self.points[i + 1]
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

    def profile(self, sample: float = SAMPLE, smooth: float = SMOOTH) -> Profile:
        """Høyden for hver «sample» meter, glattet. Tom hvis ruta mangler høyder."""
        if not self.has_elevation:
            return Profile()
        cd = self.cumdist()
        total = cd[-1]
        if total <= 0:
            return Profile()
        n = max(2, round(total / sample) + 1)
        dist = [total * k / (n - 1) for k in range(n)]
        ele, i = [], 0
        for d in dist:
            while i < len(cd) - 2 and cd[i + 1] < d:
                i += 1
            span = cd[i + 1] - cd[i]
            t = (d - cd[i]) / span if span else 0.0
            ele.append(self.points[i][2] + (self.points[i + 1][2] - self.points[i][2]) * t)
        w = min(int(smooth / (total / (n - 1)) / 2), (n - 1) // 2)
        for _ in range(2):   # to runder med glidende snitt gir en myk kurve uten å flytte toppene
            if w < 1:
                break
            acc = [0.0]
            for e in ele:
                acc.append(acc[-1] + e)
            out = []
            for k in range(n):
                a, b = max(0, k - w), min(n - 1, k + w)
                mean = (acc[b + 1] - acc[a]) / (b - a + 1)
                if k - a != b - k:
                    # Skjevt vindu ved endene: følg trenden i vinduet, ellers flates en bakke
                    # helt i starten eller slutten av ruta ut.
                    mid = (a + b) / 2
                    sxx = sum((x - mid) ** 2 for x in range(a, b + 1))
                    sxy = sum((x - mid) * (ele[x] - mean) for x in range(a, b + 1))
                    mean += sxy / sxx * (k - mid)
                out.append(mean)
            ele = out
        return Profile(dist, ele)

    def stats(self, prof: Profile | None = None) -> Stats:
        prof = prof or self.profile()
        s = Stats(meters=self.meters)
        if not prof.dist:
            return s
        s.lowest, s.highest = min(prof.ele), max(prof.ele)
        for a, b in zip(prof.ele, prof.ele[1:]):
            if b > a:
                s.ascent += b - a
            else:
                s.descent += a - b
        d = 0.0
        while d < prof.total:
            s.steepest = max(s.steepest, prof.grade_at(min(prof.total, d + 50), 100))
            d += 50
        return s


# -------------------------------------------------------- plan for mølla

def plan(route: Route, speed: float, max_incline: float = 12.0, scale: float = 1.0, step: float = 0.5,
         chunk: float = CHUNK, prof: Profile | None = None) -> list[Segment]:
    """
    Deler ruta i biter med hver sin stigning. Nedoverbakker blir 0 %, og alt over max_incline kuttes.
    scale under 1 gjør bakkene slakere. Nabobiter med samme stigning slås sammen.
    """
    prof = prof or route.profile()
    total = prof.total
    if total <= 0:
        return []
    name = (route.name or "Rute")[:28]
    n = max(1, round(total / chunk))
    segs: list[Segment] = []
    for k in range(n):
        a, b = total * k / n, total * (k + 1) / n
        grade = (prof.ele_at(b) - prof.ele_at(a)) / (b - a) * 100 * scale
        inc = min(max_incline, max(0.0, round(grade / step) * step))
        if segs and segs[-1].incline == inc:
            segs[-1].length += b - a
        else:
            segs.append(Segment(name, "m", b - a, speed, inc))
    return segs


def fit_incline(value: float, rng: tuple[float, float, float] | None) -> float:
    """Tilpasser stigningen til det mølla oppgir at den støtter (laveste, høyeste, trinn)."""
    if not rng:
        return value
    lo, hi, step = rng
    if not lo < hi:
        return value
    if step > 0:
        value = round(value / step) * step
    return round(min(hi, max(lo, value)), 2)


@dataclass
class RouteRun:
    """Det overlayet og statuslinja trenger mens ei rute kjøres."""
    name: str
    meters: float
    shape: list[float]      # høydeprofilen som 0..1, jevnt fordelt over ruta
    points: list = field(default_factory=list)   # ruta slik den var ved start (for den lagrede aktiviteten)
    prof: Profile | None = None

    @staticmethod
    def of(route: Route, prof: Profile, points: int = 80) -> "RouteRun":
        lo, hi = (min(prof.ele), max(prof.ele)) if prof.ele else (0.0, 0.0)
        span = max(hi - lo, 10.0)    # flate ruter skal se flate ut
        shape = [(prof.ele_at(prof.total * k / (points - 1)) - lo) / span for k in range(points)]
        return RouteRun(route.name or "Rute", prof.total, shape, list(route.points), prof)


# -------------------------------------------------------- tegning i kart

def densify(points: list[Point], step: float = 25.0) -> list[Point]:
    """Legger inn punkter langs de rette linjene, så høyden kan hentes tett nok. Høyden settes til None."""
    out: list[Point] = []
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(haversine(a, b) / step))
        out.extend((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, None) for k in range(n))
    if points:
        out.append((points[-1][0], points[-1][1], None))
    return out


def thin(points: list[Point], step: float = 15.0, limit: int = 1500) -> list[Point]:
    """Fjerner punkter som ligger tettere enn «step» meter, og øker avstanden til antallet er under «limit»."""
    while True:
        out = points[:1]
        for p in points[1:-1]:
            if haversine(out[-1], p) >= step:
                out.append(p)
        if len(points) > 1:
            out.append(points[-1])
        if len(out) <= limit:
            return out
        step *= 1.5


def _same(a: tuple, b: tuple) -> bool:
    """Samme sted, slik punktene skrives i ei GPX-fil (seks desimaler)."""
    return round(a[0], 6) == round(b[0], 6) and round(a[1], 6) == round(b[1], 6)


def leg(points: list[tuple], start: tuple | None = None, step: float = 25.0, fine: float = 10.0) -> list[Point]:
    """
    Én strekning mellom to klikk, klar til å settes inn i ruta: punktene fra rutetjenesten tynnes der de ligger
    tettere enn «fine» meter, og fylles ut der de ligger lenger fra hverandre enn «step». Med «start» begynner
    strekningen nøyaktig der den forrige sluttet, selv om tjenesten festet punktet et lite stykke unna.
    """
    pts: list[Point] = [(p[0], p[1], None) for p in points]
    if start is not None:
        if pts and haversine(start, pts[0]) < 1.0:
            pts[0] = (start[0], start[1], None)
        else:
            pts.insert(0, (start[0], start[1], None))
    return densify(thin(pts, fine), step)


def join(legs: list[list[Point]]) -> list[Point]:
    """Setter strekningene sammen til ei rute. Punktet der to strekninger møtes tas med én gang."""
    out: list[Point] = []
    for part in legs:
        out.extend(part[1:] if out and part and _same(out[-1], part[0]) else part)
    return out


def split(points: list[Point], vertices: list[tuple]) -> list[list[Point]] | None:
    """
    Deler ei tegnet rute opp igjen i strekningene mellom punktene brukeren klikket, så den kan tegnes videre
    og angres punkt for punkt. None hvis punktene ikke ligger på ruta i riktig rekkefølge.
    """
    if len(vertices) < 2 or len(points) < 2 or not _same(points[0], vertices[0]) \
            or not _same(points[-1], vertices[-1]):
        return None
    cuts = [0]
    for v in vertices[1:-1]:
        at = next((i for i in range(cuts[-1] + 1, len(points) - 1) if _same(points[i], v)), None)
        if at is None:
            return None
        cuts.append(at)
    cuts.append(len(points) - 1)
    return [points[a:b + 1] for a, b in zip(cuts, cuts[1:])]


# -------------------------------------------------------- GPX

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def load_gpx(path: str) -> Route:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise ValueError(f"fila er ikke gyldig GPX ({e})")
    found: dict[str, list[Point]] = {"trkpt": [], "rtept": [], "wpt": []}
    name = ""
    for el in root.iter():
        tag = _local(el.tag)
        if tag in found:
            try:
                lat, lon = float(el.get("lat")), float(el.get("lon"))
            except (TypeError, ValueError):
                continue
            ele = next((c.text for c in el if _local(c.tag) == "ele"), None)
            try:
                ele = float(ele) if ele is not None else None
            except ValueError:
                ele = None
            found[tag].append((lat, lon, ele))
        elif tag in ("trk", "rte", "metadata") and not name:
            name = next((c.text or "" for c in el if _local(c.tag) == "name"), "").strip()
    points = found["trkpt"] or found["rtept"] or found["wpt"]
    if len(points) < 2:
        raise ValueError("fant ingen løype i fila (trenger minst to punkter)")
    if any(p[2] is None for p in points):   # delvis høyde er verre enn ingen: hent alt på nytt
        points = [(p[0], p[1], None) for p in points]
    waypoints = [(p[0], p[1]) for p in found["wpt"]] if points is not found["wpt"] else []
    return Route(name or os.path.splitext(os.path.basename(path))[0], points, waypoints)


def save_gpx(route: Route, path: str, waypoints: bool = False) -> None:
    """waypoints=True tar med punktene ruta ble tegnet fra, så den kan tegnes videre senere."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="T95 Intervall" xmlns="http://www.topografix.com/GPX/1/1">']
    if waypoints:
        lines += [f'  <wpt lat="{lat:.6f}" lon="{lon:.6f}"/>' for lat, lon in route.waypoints]
    lines.append(f"  <trk><name>{escape(route.name)}</name><trkseg>")
    for lat, lon, ele in route.points:
        e = f"<ele>{ele:.1f}</ele>" if ele is not None else ""
        lines.append(f'    <trkpt lat="{lat:.6f}" lon="{lon:.6f}">{e}</trkpt>')
    lines.append("  </trkseg></trk>")
    lines.append("</gpx>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
