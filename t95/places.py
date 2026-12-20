"""Forslag til en reise mellom to steder: finner stedene, veien mellom dem og stedsnavn underveis.

Stedene slås opp hos Nominatim (stedsøket til OpenStreetMap), veien hos de samme rutetjenestene som siden
Rute bruker, og navnene på stoppestedene er stedet Nominatim oppgir der hver etappe slutter. Nominatim tåler
ett oppslag i sekundet, så vi venter litt mellom hvert. Ingenting her bruker Qt.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import game as GM
from . import route as R
from . import routing as RT

SEARCH = "https://nominatim.openstreetmap.org/search"
REVERSE = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "TreadmillRouteApp/2.1 (desktop; Qt)"
CREDIT = "Steder og vei: © OpenStreetMap-bidragsytere"
PAUSE = 1.1                 # sekunder mellom oppslagene hos Nominatim
# feltene i svaret fra Nominatim som kan navngi et stoppested, det mest lokale først
LEVELS = ("village", "town", "suburb", "city_district", "hamlet", "city", "municipality")


class PlaceError(Exception):
    pass


@dataclass
class Place:
    name: str
    lat: float
    lon: float
    label: str              # hele navnet, så en ser at det er riktig sted (Oppdal, Trøndelag, Norge)


@dataclass
class Road:
    start: Place
    end: Place
    points: list            # (lat, lon) langs veien
    marks: list             # kilometer fra start til hvert punkt

    @property
    def km(self) -> float:
        return self.marks[-1]


# ---------------------------------------------------------------- adresser og svar

def search_url(query: str, base: str = SEARCH) -> str:
    return base + "?" + urllib.parse.urlencode({"q": query, "format": "jsonv2", "limit": 5, "accept-language": "nb"})


def parse_search(body: bytes, query: str) -> Place:
    """Det beste treffet. Et sted (by, bygd) går foran en kommunegrense med samme navn."""
    try:
        hits = [h for h in json.loads(body) if isinstance(h, dict)]
        hits.sort(key=lambda h: h.get("category") != "place")       # stabil: ellers Nominatims rekkefølge
        h = hits[0]
        lat, lon = float(h["lat"]), float(h["lon"])
        label = str(h.get("display_name") or "")
        name = str(h.get("name") or label.split(",")[0]).strip()
    except IndexError:
        raise PlaceError(f"Fant ikke stedet «{query}».") from None
    except (ValueError, KeyError, TypeError):
        raise PlaceError("Uventet svar fra stedsøket.") from None
    if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise PlaceError(f"Fant ikke stedet «{query}».")
    parts = [p.strip() for p in label.split(",") if p.strip() and not p.strip().isdigit()]     # uten postnummer
    return Place(name[:GM.MAX_PLACE], lat, lon, ", ".join(parts[:3]))


def reverse_url(lat: float, lon: float, base: str = REVERSE) -> str:
    return base + "?" + urllib.parse.urlencode({"lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "format": "jsonv2",
                                                "zoom": 13, "accept-language": "nb"})


def parse_reverse(body: bytes) -> list[str]:
    """Navnene stedet kan kalles, det mest lokale først. Tom liste når det ikke er noe sted der (til havs)."""
    try:
        d = json.loads(body)
        address = d.get("address") or {}
        names = [d.get("name")] + [address.get(k) for k in LEVELS]
    except (ValueError, AttributeError):
        return []
    out = []
    for n in names:
        n = " ".join(str(n or "").split())[:GM.MAX_PLACE].strip()
        if n and n not in out:
            out.append(n)
    return out


def get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (adressene er faste)
        return r.read(64 * 1024 * 1024)


def wait(secs: float) -> None:
    time.sleep(secs)


# ---------------------------------------------------------------- veien

def measure(points: list) -> list[float]:
    """Kilometer fra start til hvert punkt."""
    marks, total = [0.0], 0.0
    for a, b in zip(points, points[1:]):
        total += R.haversine(a, b) / 1000
        marks.append(total)
    return marks


def point_at(road: Road, km: float) -> tuple:
    """Punktet (lat, lon) så langt ut på veien."""
    pts, marks = road.points, road.marks
    if km <= 0:
        return pts[0]
    lo, hi = 0, len(marks) - 1
    if km >= marks[hi]:
        return pts[hi]
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if marks[mid] <= km:
            lo = mid
        else:
            hi = mid
    f = (km - marks[lo]) / ((marks[hi] - marks[lo]) or 1.0)
    return (pts[lo][0] + f * (pts[hi][0] - pts[lo][0]), pts[lo][1] + f * (pts[hi][1] - pts[lo][1]))


def find_road(start: str, end: str, fetch=None, sleep=None, tell=None, services=RT.SERVICES,
              search: str = SEARCH) -> Road:
    """Slår opp de to stedene og finner veien til fots mellom dem. PlaceError med forklaring når det ikke går."""
    fetch, sleep = fetch or get, sleep or wait
    places = []
    for n, q in enumerate((start, end)):
        if tell:
            tell(f"Finner {q} …")
        if n:
            sleep(PAUSE)
        try:
            places.append(parse_search(fetch(search_url(q, search)), q))
        except (OSError, ValueError) as e:
            raise PlaceError("Fikk ikke kontakt med stedsøket. Sjekk nettet.") from e
    a, b = places
    if R.haversine((a.lat, a.lon), (b.lat, b.lon)) < 500:
        raise PlaceError("Start og mål er samme sted.")
    if tell:
        tell(f"Finner veien fra {a.name} til {b.name} …")
    answered = False
    for _, kind, base in services:
        try:
            body = fetch(RT.url(kind, base, (a.lat, a.lon), (b.lat, b.lon)), 90.0)
        except (OSError, ValueError):
            continue
        answered = True
        try:
            points = RT.parse(kind, body)
        except ValueError:
            continue
        marks = measure(points)
        if marks[-1] > GM.MAX_KM:
            raise PlaceError("Reisen er for lang.")
        return Road(a, b, points, marks)
    raise PlaceError(f"Fant ingen vei fra {a.name} til {b.name}." if answered
                     else "Fikk ikke kontakt med rutetjenesten. Sjekk nettet.")


def name_stops(road: Road, stages: int | None = None, fetch=None, sleep=None, tell=None, stop=None,
               reverse: str = REVERSE) -> list[tuple]:
    """Deler veien i etapper og gir stedet der hver etappe slutter et navn. Returnerer (navn, km) fra start til mål.

    Får vi ikke navn på et sted (ikke nett, eller ingenting der), heter det «Etappe 3» og kan rettes for hånd."""
    fetch, sleep = fetch or get, sleep or wait
    n = stages or GM.stage_count(road.km)
    marks = GM.even_marks(road.km, n)
    stops, used = [(road.start.name, 0)], {road.start.name.casefold(), road.end.name.casefold()}
    for k, km in enumerate(marks[:-1], 1):
        if stop is not None and stop():
            raise PlaceError("Avbrutt.")
        if tell:
            tell(f"Finner stedsnavn {k} av {len(marks) - 1} …")
        sleep(PAUSE)
        lat, lon = point_at(road, km)
        try:
            names = parse_reverse(fetch(reverse_url(lat, lon, reverse)))
        except (OSError, ValueError):
            names = []
        name = next((x for x in names if x.casefold() not in used), f"Etappe {k}")
        used.add(name.casefold())
        stops.append((name, km))
    stops.append((road.end.name, marks[-1]))
    return stops
