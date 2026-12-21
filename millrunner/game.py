"""
Leken oppå løpingen: stjerner i løypa, medaljer per rute, merker, rekker, familietavla og den felles reisen.

Alt regnes ut av loggen hver løper har (profiles.Journal). Ingenting her bruker nett eller grensesnitt.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

STAR_EVERY = 100.0          # én stjerne for hver hundrede meter
GOLD, SILVER, BRONZE = "gull", "solv", "bronse"
MEDALS = (GOLD, SILVER, BRONZE)
MEDAL_NAME = {GOLD: "Gull", SILVER: "Sølv", BRONZE: "Bronse"}
MEDAL_COLOR = {GOLD: "#ffd24a", SILVER: "#cfd8e3", BRONZE: "#e0915a"}
SILVER_SLACK = 1.05         # sølv: inntil 5 % saktere enn bestetiden
WEEK_RUNS = 2               # så mange løp må til i ei uke for at rekka skal holde
DAY = 86400.0


# ---------------------------------------------------------------- stjerner og medaljer

def stars(meters: float) -> int:
    """Stjernene som er plukket etter så mange meter."""
    return max(0, int((meters + 1e-6) // STAR_EVERY))


def star_positions(total: float) -> list[float]:
    """Hvor i ruta (meter fra start) stjernene ligger."""
    return [n * STAR_EVERY for n in range(1, stars(total) + 1)]


def medal(seconds: float, best: float | None) -> str:
    """
    Medaljen for et fullført ruteløp, målt mot løperens egen bestetid fra før: gull for ny bestetid, sølv inntil
    5 % bak, ellers bronse. Det første fullførte løpet setter tiden og gir bronse.
    """
    if best is None or best <= 0:
        return BRONZE
    if seconds < best - 0.5:
        return GOLD
    return SILVER if seconds <= best * SILVER_SLACK else BRONZE


def medal_limits(best: float | None) -> tuple[float, float] | None:
    """(tid for gull, tid for sølv): raskere enn disse gir medaljen. None før ruta er fullført første gang."""
    return (best, best * SILVER_SLACK) if best and best > 0 else None


def medal_hint(kind: str, best: float | None, clock) -> str:
    """Kort tekst om hva som skal til, ved siden av medaljen løperen ligger an til."""
    if not best or best <= 0:
        return "første løp gir bronse"
    if kind == GOLD:
        return f"foran bestetiden {clock(best)}"
    if kind == SILVER:
        return f"gull under {clock(best)}"
    return f"sølv under {clock(best * SILVER_SLACK)}"


def climb_of_track(track: list) -> float:
    """Høydemeter opp i ei økt, regnet av stigningen mølla sto på. track: (sekunder, meter, km/t, stigning)."""
    up = 0.0
    for a, b in zip(track, track[1:]):
        inc = (a[3] if len(a) > 3 else 0.0) or 0.0
        up += max(0.0, float(b[1]) - float(a[1])) * max(0.0, float(inc)) / 100.0
    return up


# ---------------------------------------------------------------- tall om en løper

def day_number(stamp: float) -> int:
    """Dagen som et løpenummer, i lokal tid."""
    t = time.localtime(stamp)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, -1)) // DAY)


def week_number(stamp: float) -> int:
    """Uka som et løpenummer (mandag til søndag, lokal tid)."""
    t = time.localtime(stamp)
    return (day_number(stamp) - t.tm_wday) // 7


def week_bounds(now: float) -> tuple[float, float]:
    """Mandag kl. 00 og neste mandag kl. 00 for uka «now» ligger i."""
    t = time.localtime(now)
    start = time.mktime((t.tm_year, t.tm_mon, t.tm_mday - t.tm_wday, 0, 0, 0, 0, 0, -1))
    return start, time.mktime((t.tm_year, t.tm_mon, t.tm_mday - t.tm_wday + 7, 0, 0, 0, 0, 0, -1))


def days_in_row(entries: list) -> int:
    """Flest dager på rad med minst ett løp."""
    days = sorted({day_number(e.start) for e in entries})
    best = run = 0
    prev = None
    for d in days:
        run = run + 1 if prev is not None and d == prev + 1 else 1
        best, prev = max(best, run), d
    return best


def week_streak(entries: list, now: float | None = None) -> int:
    """
    Rekka: hvor mange uker på rad løperen har hatt minst to løp, fram til nå. Uka som går teller med når den
    alt har to løp, men bryter ikke rekka før den er over.
    """
    now = time.time() if now is None else now
    per_week: dict[int, int] = {}
    for e in entries:
        w = week_number(e.start)
        per_week[w] = per_week.get(w, 0) + 1
    this = week_number(now)
    streak = 1 if per_week.get(this, 0) >= WEEK_RUNS else 0
    w = this - 1
    while per_week.get(w, 0) >= WEEK_RUNS:
        streak += 1
        w -= 1
    return streak


def best_week_streak(entries: list) -> int:
    """Den lengste rekka løperen noen gang har hatt."""
    good = sorted({w for w in {week_number(e.start) for e in entries}
                   if sum(1 for e in entries if week_number(e.start) == w) >= WEEK_RUNS})
    best = run = 0
    prev = None
    for w in good:
        run = run + 1 if prev is not None and w == prev + 1 else 1
        best, prev = max(best, run), w
    return best


@dataclass
class Stats:
    runs: int = 0
    meters: float = 0.0
    seconds: float = 0.0
    longest: float = 0.0        # lengste enkeltløp (meter)
    days_row: int = 0
    weeks_row: int = 0          # lengste rekke av uker med minst to løp
    routes: int = 0             # forskjellige ruter fullført
    climb: float = 0.0          # høydemeter på ruter
    stars: int = 0
    medals: dict = field(default_factory=lambda: {GOLD: 0, SILVER: 0, BRONZE: 0})


def stats(entries: list) -> Stats:
    s = Stats(len(entries), sum(e.meters for e in entries), sum(e.seconds for e in entries),
              max((e.meters for e in entries), default=0.0), days_in_row(entries), best_week_streak(entries),
              len({e.key for e in entries if e.kind == "rute" and e.complete}),
              sum(e.climb for e in entries), sum(e.stars for e in entries))
    for e in entries:
        if e.medal in s.medals:
            s.medals[e.medal] += 1
    return s


# ---------------------------------------------------------------- merker

@dataclass(frozen=True)
class Badge:
    id: str
    icon: str
    title: str
    text: str
    what: str                   # hvilket tall i Stats merket teller
    goal: float

    def value(self, s: Stats) -> float:
        return float(s.medals[GOLD]) if self.what == "gold" else float(getattr(s, self.what))

    def earned(self, s: Stats) -> bool:
        return self.value(s) >= self.goal

    def progress(self, s: Stats) -> float:
        return min(1.0, self.value(s) / self.goal) if self.goal else 1.0


def _km(n: int) -> float:
    return n * 1000.0


BADGES = (
    Badge("start", "👟", "I gang", "Første løp", "runs", 1),
    Badge("runs5", "✋", "Fem på rad", "5 løp", "runs", 5),
    Badge("runs10", "🔟", "Tieren", "10 løp", "runs", 10),
    Badge("runs25", "🎯", "Treffsikker", "25 løp", "runs", 25),
    Badge("runs50", "🏅", "Femti løp", "50 løp", "runs", 50),
    Badge("runs100", "💯", "Hundre løp", "100 løp", "runs", 100),
    Badge("one3", "🐇", "Tre i ett", "3 km i ett løp", "longest", _km(3)),
    Badge("one5", "🦌", "Femmer", "5 km i ett løp", "longest", _km(5)),
    Badge("one10", "🐎", "Mila", "10 km i ett løp", "longest", _km(10)),
    Badge("sum10", "🥾", "Ti kilometer", "10 km til sammen", "meters", _km(10)),
    Badge("sum50", "🚲", "Femti kilometer", "50 km til sammen", "meters", _km(50)),
    Badge("sum100", "🚂", "Hundre kilometer", "100 km til sammen", "meters", _km(100)),
    Badge("sum250", "✈️", "Langfarer", "250 km til sammen", "meters", _km(250)),
    Badge("sum500", "🌍", "Jorda rundt (nesten)", "500 km til sammen", "meters", _km(500)),
    Badge("days3", "📅", "Tre dager på rad", "Løp tre dager etter hverandre", "days_row", 3),
    Badge("days7", "🗓️", "Hel uke", "Løp sju dager etter hverandre", "days_row", 7),
    Badge("weeks2", "🔥", "Rekka er i gang", "To uker på rad med minst to løp", "weeks_row", 2),
    Badge("weeks4", "☄️", "En hel måned", "Fire uker på rad med minst to løp", "weeks_row", 4),
    Badge("weeks12", "🌋", "Ustoppelig", "Tolv uker på rad med minst to løp", "weeks_row", 12),
    Badge("routes3", "🧭", "Utforsker", "Fullført 3 forskjellige ruter", "routes", 3),
    Badge("routes10", "🗺️", "Kartleser", "Fullført 10 forskjellige ruter", "routes", 10),
    Badge("climb300", "⛰️", "Bakkeløper", "300 høydemeter på ruter", "climb", 300),
    Badge("climb1000", "🏔️", "Fjellgeit", "1000 høydemeter på ruter", "climb", 1000),
    Badge("stars100", "⭐", "Stjernesamler", "100 stjerner", "stars", 100),
    Badge("stars1000", "🌟", "Stjernehimmel", "1000 stjerner", "stars", 1000),
    Badge("gold1", "🥇", "Første gull", "Ny bestetid på ei rute", "gold", 1),
    Badge("gold10", "👑", "Gullgraver", "10 gullmedaljer", "gold", 10),
)


def earned(s: Stats) -> list[Badge]:
    return [b for b in BADGES if b.earned(s)]


def new_badges(before: Stats, after: Stats) -> list[Badge]:
    """Merkene løperen fikk av det siste løpet."""
    return [b for b in BADGES if b.earned(after) and not b.earned(before)]


# ---------------------------------------------------------------- familietavla

@dataclass
class BoardRow:
    who: object                 # profiles.Profile
    km: float                   # denne uka
    runs: int                   # denne uka
    usual: float                # snitt per uke de fire ukene før (km)
    change: float | None        # prosent bedre enn vanlig; None uten noe å måle mot
    streak: int
    stars: int                  # til sammen


def board(people: list[tuple], now: float | None = None) -> list[BoardRow]:
    """
    Ukas tavle. people: (løper, løpene). Rangert etter hvor mye hver har forbedret seg mot sitt eget snitt de fire
    ukene før, ikke etter hvem som løper lengst: da kan barna slå de voksne.
    """
    now = time.time() if now is None else now
    start, end = week_bounds(now)
    rows = []
    for who, entries in people:
        week = [e for e in entries if start <= e.start < end]
        km = sum(e.meters for e in week) / 1000
        before = sum(e.meters for e in entries if start - 28 * DAY <= e.start < start) / 1000
        usual = before / 4
        change = (km - usual) / usual * 100 if usual >= 0.25 else None
        rows.append(BoardRow(who, km, len(week), usual, change, week_streak(entries, now),
                             sum(e.stars for e in entries)))

    def rank(r: BoardRow) -> tuple:
        if r.km <= 0:
            return 0, 0.0, 0.0                  # har ikke løpt denne uka: sist
        if r.change is None:
            return 1, 0.0, r.km                 # ny løper uten noe å måle mot
        return 2, r.change, r.km

    rows.sort(key=rank, reverse=True)
    return rows


def change_text(row: BoardRow) -> str:
    if row.change is None:
        return "første uke" if row.km > 0 else ""
    return f"{row.change:+.0f} %".replace("-", "−")


# ---------------------------------------------------------------- den felles reisen

@dataclass(frozen=True)
class Journey:
    id: str
    name: str
    stops: tuple                # (sted, kilometer fra start), omtrentlige avstander langs vei

    @property
    def km(self) -> float:
        return float(self.stops[-1][1])


JOURNEYS = (
    Journey("lillehammer", "Oslo–Lillehammer", (("Oslo", 0), ("Gardermoen", 48), ("Eidsvoll", 68), ("Hamar", 125),
                                               ("Lillehammer", 180))),
    Journey("bergen", "Oslo–Bergen", (("Oslo", 0), ("Hønefoss", 57), ("Flå", 120), ("Gol", 190), ("Geilo", 240),
                                      ("Haugastøl", 265), ("Eidfjord", 330), ("Voss", 395), ("Bergen", 495))),
    Journey("norge", "Norge på langs", (("Lindesnes", 0), ("Kristiansand", 80), ("Oslo", 400), ("Lillehammer", 580),
                                        ("Dombås", 740), ("Trondheim", 940), ("Mosjøen", 1330),
                                        ("Polarsirkelen", 1500), ("Fauske", 1650), ("Narvik", 1890), ("Alta", 2400),
                                        ("Nordkapp", 2640))),
)
JOURNEY = {j.id: j for j in JOURNEYS}
MAX_STOPS = 13              # start, mål og stedene mellom (flere får ikke plass på veien som tegnes)
MAX_JOURNEYS = 30
MAX_PLACE = 28              # tegn i et stedsnavn
MAX_KM = 50000.0


def stage_count(km: float) -> int:
    """Et passende antall etapper: få på en kort reise, flere på en lang. 60 km gir 4, 320 km gir 8."""
    return max(2, min(MAX_STOPS - 1, round(math.sqrt(max(0.0, km)) / 2.2)))


def even_marks(km: float, n: int) -> list[float]:
    """Kilometerne der etappene slutter når reisen deles i n like deler. Hele kilometer når reisen er lang nok."""
    n = max(1, min(MAX_STOPS - 1, int(n)))
    digits = 0 if km >= 4 * n else 1
    marks = [round(km * k / n, digits) for k in range(1, n)] + [round(km, digits)]
    out = []
    for m in marks:             # like tall etter avrunding (svært kort reise) slås sammen
        if m > (out[-1] if out else 0.0):
            out.append(m)
    return out


def clean_stops(rows) -> tuple:
    """Stedene slik de skal lagres: (navn, km), fra 0 og stigende. ValueError med forklaring når noe er galt."""
    stops = []
    try:
        for name, km in rows:
            name = " ".join(str(name).split())[:MAX_PLACE].strip()
            km = round(float(km), 1)
            if not name:
                raise ValueError("Alle stedene må ha et navn.")
            stops.append((name, int(km) if km == int(km) else km))
    except TypeError:
        raise ValueError("Stedene kunne ikke leses.") from None
    if len(stops) < 2:
        raise ValueError("Reisen må ha både start og mål.")
    if len(stops) > MAX_STOPS:
        raise ValueError(f"Reisen kan ha opptil {MAX_STOPS - 1} etapper.")
    if stops[0][1] != 0:
        raise ValueError("Reisen må starte på 0 km.")
    for (_, a), (name, b) in zip(stops, stops[1:]):
        if not b > a:
            raise ValueError(f"{name} må ligge lenger ut enn stedet før.")
    if stops[-1][1] > MAX_KM:
        raise ValueError("Reisen er for lang.")
    return tuple(stops)


def journey_name(name, stops: tuple) -> str:
    name = " ".join(str(name or "").split())[:2 * MAX_PLACE + 1].strip()
    return name or f"{stops[0][0]}–{stops[-1][0]}"


def make_journey(name, rows, others, jid: str | None = None) -> Journey:
    """En ny reise, eller en endret (jid). ValueError med forklaring når den ikke kan brukes."""
    stops = clean_stops(rows)
    taken = {j.id for j in others}
    if jid is None:
        n = 1
        while f"egen-{n}" in taken:
            n += 1
        jid = f"egen-{n}"
    return Journey(jid, journey_name(name, stops), stops)


def journey_json(j: Journey) -> dict:
    return {"id": j.id, "name": j.name, "stops": [[n, km] for n, km in j.stops]}


def journeys(data) -> list[Journey]:
    """Reisene slik de står i innstillingene. None (aldri endret) gir de innebygde. Tåler at lista er redigert."""
    if not isinstance(data, list):
        return list(JOURNEYS)
    out, seen = [], set()
    for d in data:
        try:
            jid = str(d["id"])
            if not jid or jid in seen:
                continue
            stops = clean_stops(d["stops"])
            out.append(Journey(jid, journey_name(d.get("name"), stops), stops))
            seen.add(jid)
        except (KeyError, TypeError, ValueError):
            continue
        if len(out) == MAX_JOURNEYS:
            break
    return out or list(JOURNEYS)


@dataclass
class Trip:
    journey: Journey
    km: float                   # familien har løpt så langt (ikke mer enn hele reisen)
    at: int                     # siste sted som er nådd (indeks i stops)
    next_name: str              # neste sted, tomt når reisen er ferdig
    next_km: float              # kilometer igjen dit
    done: bool
    shares: list                # (løper, kilometer) for hver som har bidratt, størst først

    @property
    def frac(self) -> float:
        return self.km / self.journey.km if self.journey.km else 0.0


def trip(journey: Journey, people: list[tuple], since: float = 0.0) -> Trip:
    """Hvor langt familien er kommet. people: (løper, løpene). Bare løp etter «since» teller."""
    shares = []
    for who, entries in people:
        km = sum(e.meters for e in entries if e.start >= since) / 1000
        if km > 0:
            shares.append((who, km))
    shares.sort(key=lambda s: s[1], reverse=True)
    total = sum(km for _, km in shares)
    km = min(total, journey.km)
    at = max(i for i, (_, d) in enumerate(journey.stops) if d <= km + 1e-9)
    done = total >= journey.km
    nxt = journey.stops[at + 1] if not done and at + 1 < len(journey.stops) else None
    return Trip(journey, km, at, nxt[0] if nxt else "", (nxt[1] - km) if nxt else 0.0, done, shares)


def reached(journey: Journey, before_km: float, after_km: float) -> list[str]:
    """Stedene familien kom fram til da kilometerne økte fra before_km til after_km."""
    return [name for name, d in journey.stops if d > 0 and before_km < d <= after_km]
