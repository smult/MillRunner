"""Lager løypene i eksempler/ruter (kjente løp) fra arrangørenes GPX-filer og fra OpenStreetMap.

Kildefilene ligger ikke i prosjektet. Last dem ned til ei mappe (adressene står i ROUTES under) og kjør
    .venv\\Scripts\\python tools\\make_routes.py <mappa med kildefilene>
Hver løype tynnes til under 1500 punkter (det programmet selv bruker), får navn og kilde skrevet inn i fila,
og føres opp i eksempler/ruter/ruter.json, som er lista programmet viser under «Kjente løp».

Løyper fra OpenStreetMap er relasjoner (route=running). De hentes med Overpass hvis de ikke ligger i kildemappa
som osm/<id>.json, veiene settes sammen til én sammenhengende løype, og høydene hentes fra Open-Meteo.
"""
import io
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from millrunner import route as R  # noqa: E402

OUT = os.path.join(ROOT, "eksempler", "ruter")
USER_AGENT = "TreadmillRouteApp/2.1 (desktop; Qt)"
LIMIT = 1450            # punkter per løype (programmet tynner selv til 1500 når ei fil åpnes)
DEM_STEP = 75.0         # meter mellom hvert oppslag i høydemodellen
DEM_SMOOTH = 300.0      # meter høydene fra høydemodellen glattes over (mer i tett by: «smooth» i ROUTES)
OSM = "OpenStreetMap"
OSM_NOTE = "© OpenStreetMap-bidragsyterne (ODbL). Høyder: Open-Meteo (Copernicus DEM)."

# src: fil i kildemappa (eller «zip:fil i zip-en»), og adressen den ble lastet ned fra. osm: relasjonen i OpenStreetMap.
ROUTES = [
    dict(file="oslo-maraton-2026.gpx", name="Oslo Maraton 2026", kind="Maraton", place="Oslo", country="Norge",
         src="oslo-maraton/Maraton.gpx", page="https://oslomaraton.no/loypa/",
         download="https://app.racedaymap.com/oslomaraton/6b4acec8b8396c30328e663ef9022d6d/gpx/Maraton.gpx"),
    dict(file="oslo-halvmaraton-2026.gpx", name="Oslo Maraton 2026 – halvmaraton", kind="Halvmaraton", place="Oslo",
         country="Norge", src="oslo-halv/Halvmaraton.gpx", page="https://oslomaraton.no/loypa/",
         download="https://app.racedaymap.com/oslomaraton/f16425c0b17f0bac8afe0757502e9f81/gpx/Halvmaraton.gpx"),
    dict(file="oslo-10km-2026.gpx", name="Oslo Maraton 2026 – 10 km", kind="10 km", place="Oslo", country="Norge",
         src="oslo-10/ti.gpx", page="https://oslomaraton.no/loypa/",
         download="https://drive.google.com/file/d/1SdWsiJ0iEpqZkLIR927ugsXGUyDozunB/view"),
    dict(file="stockholm-marathon-2026.gpx", name="Stockholm Marathon 2026", kind="Maraton", place="Stockholm",
         country="Sverige", src="stockholm-maraton/sm.zip:SM26h.gpx", page="https://stockholmmarathon.se/eng/eng-banan/",
         download="https://stockholmmarathon.se/wp-content/uploads/2026/05/SM26h.gpx_.zip"),
    dict(file="goteborgsvarvet-2026.gpx", name="Göteborgsvarvet 2026", kind="Halvmaraton", place="Göteborg",
         country="Sverige", src="goteborg-26/gv.zip:GV26a.gpx", page="https://www.goteborgsvarvet.se/en/track",
         download="https://www.goteborgsvarvet.se/content/pdf/GV26a.gpx.zip"),
    dict(file="tromso-midnight-sun-marathon-2026.gpx", name="Midnight Sun Marathon 2026", kind="Maraton",
         place="Tromsø", country="Norge", src="tromso-maraton/msm.gpx",
         page="https://msm.no/midnight-sun-marathon/loypekart-midnight-sun-marathon/",
         download="https://msm.no/wp-content/uploads/2026/04/msm-2026-kladd.gpx"),
    dict(file="tromso-midnight-sun-halvmaraton-2026.gpx", name="Midnight Sun Marathon 2026 – halvmaraton",
         kind="Halvmaraton", place="Tromsø", country="Norge", src="tromso-halv/halv.gpx",
         page="https://msm.no/midnight-sun-marathon/loypekart-midnight-sun-marathon/",
         download="https://msm.no/wp-content/uploads/2026/04/msm-mizuno-half-marathonkladd.gpx"),
    dict(file="boston-marathon.gpx", name="Boston Marathon", kind="Maraton", place="Boston", country="USA",
         osm=11680552, start=(42.2298, -71.5182), end=(42.3500, -71.0790)),
    dict(file="wien-marathon.gpx", name="Vienna City Marathon", kind="Maraton", place="Wien", country="Østerrike",
         osm=13196961, start=(48.2317, 16.4159), end=(48.2111, 16.3609), smooth=700.0),
]


# ------------------------------------------------------------ lesing
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_gpx(data: bytes) -> list:
    """Punktene i det første sporet i fila: (bredde, lengde, høyde eller None)."""
    if len(data) > 5_000_000 or b"<!ENTITY" in data:
        raise ValueError("fila er for stor eller inneholder ENTITY")
    pts = []
    for el in ET.fromstring(data).iter():
        if _local(el.tag) == "trkpt":
            ele = next((c.text for c in el if _local(c.tag) == "ele"), None)
            pts.append((float(el.get("lat")), float(el.get("lon")), float(ele) if ele else None))
    if len(pts) < 2:
        raise ValueError("fant ikke noe spor i fila")
    return pts


def read_source(folder: str, src: str) -> list:
    name, _, member = src.partition(":")
    with open(os.path.join(folder, name), "rb") as f:
        data = f.read()
    if member:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo(member).file_size > 5_000_000:
                raise ValueError("fila i zip-en er for stor")
            data = z.read(member)
    return read_gpx(data)


def get(url: str, data: bytes | None = None, tries: int = 4) -> bytes:
    for n in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(15 * (n + 1))        # tjenestene er gratis og av og til opptatt: vent og prøv igjen
    raise OSError("ingen svar")


def read_osm(folder: str, rel: int) -> dict:
    path = os.path.join(folder, "osm", f"{rel}.json")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        query = urllib.parse.urlencode({"data": f"[out:json][timeout:60];relation({rel});out geom;"}).encode()
        with open(path, "wb") as f:
            f.write(get("https://overpass-api.de/api/interpreter", query))
    with open(path, encoding="utf-8") as f:
        return json.load(f)["elements"][0]


# ------------------------------------------------------------ veiene i en relasjon settes sammen
def _turn(a: tuple, b: tuple, c: tuple) -> float:
    """Hvor mye en svinger i b på vei fra a til c (0 = rett fram, pi = snur)."""
    k = math.cos(math.radians(b[0]))
    v1, v2 = ((b[1] - a[1]) * k, b[0] - a[0]), ((c[1] - b[1]) * k, c[0] - b[0])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if not n1 or not n2:
        return 0.0
    return math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2))))


def chain(ways: list, start: tuple, end: tuple) -> list:
    """
    Setter veiene sammen til én løype fra start til end som bruker hver vei én gang.
    I et kryss der løypa møter seg selv, velges veien som går rettest fram. Det som da blir til overs
    (sløyfer løypa ikke var innom), flettes inn der de henger sammen med resten.
    """
    def key(p: tuple) -> tuple:
        return round(p[0], 6), round(p[1], 6)

    at: dict = {}
    for i, w in enumerate(ways):
        at.setdefault(key(w[0]), []).append(i)
        at.setdefault(key(w[-1]), []).append(i)
    used = [False] * len(ways)

    def walk(node: tuple, before: tuple | None) -> list:
        """Går så langt det er ubrukte veier. Returnerer bitene (punktlister i gåretningen)."""
        out = []
        while True:
            best = None
            for i in at.get(key(node), []):
                if used[i]:
                    continue
                pts = ways[i] if key(ways[i][0]) == key(node) else ways[i][::-1]
                turn = _turn(before, node, pts[1]) if before else 0.0
                if best is None or turn < best[0]:
                    best = (turn, i, pts)
            if best is None:
                return out
            used[best[1]] = True
            out.append(best[2])
            node, before = best[2][-1], best[2][-2]

    first = min(at, key=lambda n: R.haversine(n, start))
    trail = walk(first, None)
    while not all(used):                    # flett inn sløyfer som står igjen
        for k, piece in enumerate(trail):
            if any(not used[i] for i in at.get(key(piece[-1]), [])):
                extra = walk(piece[-1], piece[-2])
                trail[k + 1:k + 1] = extra
                break
        else:
            left = sum(1 for u in used if not u)
            raise ValueError(f"{left} veier henger ikke sammen med resten av løypa")
    points = list(trail[0])
    for piece in trail[1:]:
        points += piece[1:]
    if R.haversine(points[-1], end) > 300:
        raise ValueError(f"løypa slutter {R.haversine(points[-1], end):.0f} m fra målet")
    return [(p[0], p[1], None) for p in points]


def osm_points(rel: dict, start: tuple, end: tuple) -> list:
    ways = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in rel["members"]
            if m["type"] == "way" and m.get("geometry")]
    return chain(ways, start, end)


# ------------------------------------------------------------ tynning og høyder
def corners(points: list, tolerance: float) -> set:
    """Punktene som må med for at løypa ikke skal flytte seg mer enn tolerance meter (Douglas–Peucker)."""
    k = math.cos(math.radians(points[0][0])) * 111_320.0
    xy = [(p[1] * k, p[0] * 110_540.0) for p in points]
    keep, todo = {0, len(points) - 1}, [(0, len(points) - 1)]
    while todo:
        i, j = todo.pop()
        (ax, ay), (bx, by) = xy[i], xy[j]
        dx, dy = bx - ax, by - ay
        span = dx * dx + dy * dy
        worst, at = 0.0, None
        for n in range(i + 1, j):
            px, py = xy[n]
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span)) if span else 0.0
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > worst:
                worst, at = d, n
        if at is not None and worst > tolerance:
            keep.add(at)
            todo += [(i, at), (at, j)]
    return keep


def resample(points: list, limit: int = LIMIT) -> list:
    """
    Færre punkter (høyst limit) uten at løypa blir kortere: svingene beholdes nøyaktig, og på de rette strekkene
    settes det punkter med jevne mellomrom, så høyden underveis blir med.
    """
    tolerance, step = 1.5, 25.0
    while True:
        keep = corners(points, tolerance)
        out, since = [points[0]], 0.0
        for i in range(1, len(points)):
            a, b = points[i - 1], points[i]
            d, pos = R.haversine(a, b), 0.0
            while since + (d - pos) >= step:
                pos += step - since
                t = pos / d
                ele = None if a[2] is None or b[2] is None else a[2] + (b[2] - a[2]) * t
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, ele))
                since = 0.0
            since += d - pos
            if i in keep:
                if since < 3.0 and len(out) > 1:
                    out[-1] = b             # svingen ligger rett ved punktet vi nettopp satte: bruk svingen
                else:
                    out.append(b)
                since = 0.0
        if len(out) <= limit:
            return out
        tolerance, step = tolerance * 1.1, step * 1.15


def smooth(points: list, window: float) -> list:
    """Høyden som snittet av punktene innenfor window meter langs løypa (to runder, så kurven blir myk)."""
    dist = R.Route("", points).cumdist()
    ele = [p[2] for p in points]
    for _ in range(2):
        out, a, b, total = [], 0, 0, 0.0
        for i, d in enumerate(dist):
            while b < len(dist) and dist[b] <= d + window / 2:
                total += ele[b]
                b += 1
            while dist[a] < d - window / 2:
                total -= ele[a]
                a += 1
            out.append(total / (b - a))
        ele = out
    return [(p[0], p[1], e) for p, e in zip(points, ele)]


def elevations(points: list, cache: str | None = None, window: float = 300.0) -> list:
    """
    Høyden for hvert punkt fra Open-Meteo (Copernicus DEM, 90 m ruter). Det spørres for hver 75. meter langs
    løypa (modellen er ikke finere enn det), og punktene imellom får høyden regnet ut fra naboene.
    Modellen måler overflata, så i bygater hopper den opp på hustakene. Derfor glattes høydene etterpå:
    bakkene blir med, husene ikke.
    """
    route = R.Route("", points)
    dist = route.cumdist()
    n = max(2, math.ceil(dist[-1] / DEM_STEP) + 1)
    at = [dist[-1] * k / (n - 1) for k in range(n)]
    raw: list = []
    if cache and os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            raw = json.load(f)
    if len(raw) != n:
        where = [route.position_at(d, dist) for d in at]
        raw = []
        for i in range(0, n, 100):
            part = where[i:i + 100]
            url = ("https://api.open-meteo.com/v1/elevation?latitude=" + ",".join(f"{p[0]:.6f}" for p in part)
                   + "&longitude=" + ",".join(f"{p[1]:.6f}" for p in part))
            raw += json.loads(get(url))["elevation"]
            time.sleep(3.0)
        if cache:
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(raw, f)
    out, k = [], 0
    for p, d in zip(points, dist):
        while k < n - 2 and at[k + 1] < d:
            k += 1
        t = (d - at[k]) / (at[k + 1] - at[k])
        out.append((p[0], p[1], raw[k] + (raw[k + 1] - raw[k]) * min(1.0, max(0.0, t))))
    return smooth(out, window)


# ------------------------------------------------------------ skriving
def write_gpx(path: str, info: dict, points: list) -> None:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="MillRunner" xmlns="http://www.topografix.com/GPX/1/1">',
             "  <metadata>",
             f"    <name>{escape(info['name'])}</name>",
             f"    <desc>{escape(info['note'])}</desc>",
             f'    <link href="{escape(info["url"])}"><text>{escape(info["source"])}</text></link>',
             "  </metadata>",
             f"  <trk><name>{escape(info['name'])}</name><trkseg>"]
    lines += [f'    <trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele></trkpt>' for lat, lon, ele in points]
    lines += ["  </trkseg></trk>", "</gpx>"]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = sys.argv[1]
    os.makedirs(OUT, exist_ok=True)
    index = []
    for spec in ROUTES:
        if "osm" in spec:
            raw = osm_points(read_osm(folder, spec["osm"]), spec["start"], spec["end"])
            source, url, note = OSM, f"https://www.openstreetmap.org/relation/{spec['osm']}", OSM_NOTE
        else:
            raw = read_source(folder, spec["src"])
            source, url = "Arrangørens GPX-fil", spec["page"]
            note = f"Løypa slik arrangøren la den ut som GPX-fil ({spec['page']}). Tynnet for MillRunner."
        before = R.Route("", raw).meters
        points = resample(raw)
        if any(p[2] is None for p in points):       # de rå høydene legges i kildemappa, så de ikke hentes hver gang
            points = elevations(points, os.path.join(folder, "osm", f"{spec['osm']}-hoyder.json"),
                                spec.get("smooth", DEM_SMOOTH))
        route = R.Route(spec["name"], points)
        stats = route.stats()
        info = dict(file=spec["file"], name=spec["name"], kind=spec["kind"], place=spec["place"],
                    country=spec["country"], km=round(stats.meters / 1000, 2), ascent=round(stats.ascent),
                    source=source, url=url, note=note)
        write_gpx(os.path.join(OUT, spec["file"]), info, points)
        index.append({k: v for k, v in info.items() if k != "note"})
        print(f"{spec['file']}: {len(raw)} -> {len(points)} punkter, {before / 1000:.2f} -> {stats.meters / 1000:.2f} km, "
              f"{stats.ascent:.0f} m opp, {stats.descent:.0f} m ned, {stats.lowest:.0f}-{stats.highest:.0f} moh, "
              f"bratteste {stats.steepest:.1f} %")
    with open(os.path.join(OUT, "ruter.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"Skrev {len(index)} løyper og ruter.json til {OUT}")


if __name__ == "__main__":
    main()
