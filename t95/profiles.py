"""
Løperne som bruker programmet, og loggen over det hver av dem har løpt.

Hver løper har sin egen mappe med ruteløp (til ghost) og sin egen logg over økter og ruter. Av loggen kommer
rekordene: beste gjennomføring av en økt, antall løp og kilometer til sammen. Ingenting her bruker nett eller
grensesnitt, og alt ligger bare på PC-en.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field

COLORS = ("#4cc2ff", "#5ee08a", "#ffd24a", "#ff7a45", "#ff5c6c", "#b48cff", "#3fd6c0", "#ff8ad1")
AVATARS = ("🏃", "🦊", "🐼", "🦁", "🐯", "🐸", "🦄", "🐨", "🐙", "🚀", "⚡", "🌟")
# innstillinger hver løper har for seg selv
PREFS = ("route_speed", "route_max", "route_scale", "ghost", "ghost_of", "ghost_lead", "kid_view", "last_route",
         "last_file")
MAX_NAME = 18
MAX_PROFILES = 12
ROUTE, WORKOUT = "rute", "okt"
MIN_SECONDS, MIN_METERS = 60.0, 200.0       # kortere enn dette er ikke noe å logge


# ---------------------------------------------------------------- løperne

@dataclass
class Profile:
    id: str
    name: str
    color: str = COLORS[0]
    avatar: str = AVATARS[0]
    prefs: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "color": self.color, "avatar": self.avatar, "prefs": self.prefs}

    @property
    def initial(self) -> str:
        return self.name[:1].upper() or "?"


def new_id() -> str:
    return "l" + uuid.uuid4().hex[:8]


def clean_name(name: str) -> str:
    return " ".join(str(name).split())[:MAX_NAME].strip()


def make(name: str, others: list[Profile]) -> Profile:
    """En ny løper med en farge og en figur de andre ikke har tatt."""
    used_c, used_a = {p.color for p in others}, {p.avatar for p in others}
    color = next((c for c in COLORS if c not in used_c), COLORS[len(others) % len(COLORS)])
    avatar = next((a for a in AVATARS if a not in used_a), AVATARS[len(others) % len(AVATARS)])
    return Profile(new_id(), clean_name(name) or f"Løper {len(others) + 1}", color, avatar)


def load(data) -> list[Profile]:
    """Løperne slik de står i innstillingene. Tåler at lista er redigert for hånd. Alltid minst én."""
    out, seen = [], set()
    for d in data if isinstance(data, list) else []:
        try:
            pid, name = str(d["id"]), clean_name(d["name"])
        except (KeyError, TypeError):
            continue
        if not pid or pid in seen or not name or not pid.replace("-", "").replace("_", "").isalnum():
            continue
        seen.add(pid)
        color = d.get("color") if d.get("color") in COLORS else COLORS[len(out) % len(COLORS)]
        avatar = d.get("avatar") if d.get("avatar") in AVATARS or d.get("avatar") == "" else AVATARS[0]
        prefs = {k: v for k, v in (d.get("prefs") or {}).items() if k in PREFS} if isinstance(d.get("prefs"), dict) \
            else {}
        out.append(Profile(pid, name, color, avatar, prefs))
        if len(out) == MAX_PROFILES:
            break
    return out or [Profile(new_id(), "Løper 1")]


def migrate(folder: str, first: str) -> int:
    """Løp som ble lagret før løperne kom (rett i mappa) flyttes til den første løperen. Returnerer antallet."""
    try:
        names = [n for n in os.listdir(folder) if n.startswith("rute-") and n.endswith(".json")]
    except OSError:
        return 0
    moved = 0
    for name in names:
        src = os.path.join(folder, name)
        if not os.path.isfile(src):
            continue
        try:
            os.makedirs(os.path.join(folder, first), exist_ok=True)
            os.replace(src, os.path.join(folder, first, name))
            moved += 1
        except OSError:
            pass
    return moved


def remove_data(folder: str, pid: str) -> None:
    """Sletter alt som er lagret om en løper."""
    shutil.rmtree(os.path.join(folder, pid), ignore_errors=True)
    try:
        os.remove(journal_path(folder, pid))
    except OSError:
        pass


def journal_path(folder: str, pid: str) -> str:
    return os.path.join(folder, f"{pid}.logg.json")


# ---------------------------------------------------------------- loggen

@dataclass
class Entry:
    """Ett løp: ei økt eller ei rute."""
    start: float            # klokkeslett (time.time()) ved start
    kind: str               # ROUTE eller WORKOUT
    name: str
    key: str                # hva som ble løpt: se workout_key og route_key
    seconds: float
    meters: float
    complete: bool          # hele økta eller ruta ble gjennomført, uten å hoppe over noe
    sim: bool = False       # løpt i testmodus
    stars: int = 0          # stjerner plukket underveis
    medal: str = ""         # medaljen for ei fullført rute (game.MEDALS), ellers tom
    climb: float = 0.0      # høydemeter opp

    @property
    def speed(self) -> float:
        """Snittfart i km/t."""
        return self.meters / self.seconds * 3.6 if self.seconds > 0 else 0.0

    def to_json(self) -> dict:
        return {"start": round(self.start, 1), "kind": self.kind, "name": self.name, "key": self.key,
                "seconds": round(self.seconds, 1), "meters": round(self.meters, 1), "complete": self.complete,
                "sim": self.sim, "stars": self.stars, "medal": self.medal, "climb": round(self.climb, 1)}

    @staticmethod
    def from_json(d: dict) -> "Entry":
        return Entry(float(d["start"]), str(d["kind"]), str(d.get("name", "")), str(d["key"]), float(d["seconds"]),
                     float(d["meters"]), bool(d.get("complete")), bool(d.get("sim")), int(d.get("stars") or 0),
                     str(d.get("medal") or ""), float(d.get("climb") or 0.0))


def workout_key(segs: list) -> tuple[str, str]:
    """
    (nøkkel, form) for ei økt. Nøkkelen sier hvordan økta er bygd opp: lengden på hvert steg, men ikke farten.
    Samme økt med høyere fart er altså samme økt, og kan slå rekorden. Formen er «min» når alle stegene går på
    tid, «m» når alle går på distanse, ellers «mix».
    """
    shape = [(s.unit, round(float(s.length), 3)) for s in segs]
    units = {u for u, _ in shape}
    form = "min" if units == {"min"} else "m" if units == {"m"} else "mix"
    return "okt-" + hashlib.sha1(json.dumps(shape).encode()).hexdigest()[:12], form


def route_key(history_path: str) -> str:
    return "rute-" + os.path.splitext(os.path.basename(history_path))[0]


def better(a: Entry, b: Entry) -> bool:
    """Er a et bedre løp enn b av det samme? Raskest snittfart vinner: lengre på samme tid, eller samme på kortere."""
    return a.speed > b.speed + 1e-6


class Journal:
    """Alt en løper har løpt."""

    def __init__(self, path: str):
        self.path = path
        self.entries: list[Entry] = []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for d in data.get("entries", []):
                try:
                    self.entries.append(Entry.from_json(d))
                except (KeyError, TypeError, ValueError):
                    continue
        except (OSError, ValueError, AttributeError):
            pass

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "entries": [e.to_json() for e in self.entries]}, f, ensure_ascii=False,
                      separators=(",", ":"))
        os.replace(tmp, self.path)

    def usable(self, sim: bool = False) -> list[Entry]:
        """Løp i testmodus regnes bare med i testmodus."""
        return [e for e in self.entries if sim or not e.sim]

    def best(self, key: str, sim: bool = False) -> Entry | None:
        """Det beste fullførte løpet av denne økta eller ruta."""
        best = None
        for e in self.usable(sim):
            if e.key == key and e.complete and (best is None or better(e, best)):
                best = e
        return best

    def count(self, key: str, sim: bool = False) -> int:
        return sum(1 for e in self.usable(sim) if e.key == key)

    def totals(self, sim: bool = False) -> tuple[int, float, float]:
        """(antall løp, meter, sekunder) til sammen."""
        rows = self.usable(sim)
        return len(rows), sum(e.meters for e in rows), sum(e.seconds for e in rows)

    def add(self, entry: Entry) -> Entry | None:
        """
        Legger løpet i loggen. Returnerer rekorden det slo (det tidligere beste av det samme), eller None når det
        ikke ble noen ny rekord. Det første fullførte løpet av noe slår ingen, og gir derfor None.
        """
        before = self.best(entry.key, entry.sim) if entry.complete else None
        self.entries.append(entry)
        return before if before is not None and better(entry, before) else None


def entry_of(kind: str, name: str, key: str, state, sim: bool, complete: bool) -> Entry | None:
    """Loggføringen av løpet motoren nettopp kjørte, eller None når det ble for kort til å være noe."""
    if state.started is None or state.elapsed < MIN_SECONDS or state.distance < MIN_METERS:
        return None
    return Entry(state.started, kind, name, key, float(state.elapsed), float(state.distance), complete, sim)


def clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def kilometers(meters: float) -> str:
    return f"{meters / 1000:.2f}".replace(".", ",") + " km"


def result_text(e: Entry, form: str) -> str:
    """Resultatet slik det gir mening for økta: distansen når den går på tid, tiden når den går på distanse."""
    if form == "min":
        return kilometers(e.meters)
    if form == "m":
        return clock(e.seconds)
    return f"{kilometers(e.meters)} på {clock(e.seconds)}"


def gain_text(new: Entry, old: Entry, form: str) -> str:
    """Hvor mye bedre det nye løpet var enn den gamle rekorden."""
    if form == "min":
        return f"{max(1, round(new.meters - old.meters))} m lenger enn før"
    if form == "m":
        return f"{clock(max(1.0, old.seconds - new.seconds))} raskere enn før"
    return f"snittfart {new.speed:.1f} mot {old.speed:.1f} km/t før".replace(".", ",")


def totals_text(count: int, meters: float) -> str:
    if not count:
        return "Ingen løp ennå"
    return f"{count} løp  ·  {meters / 1000:.1f} km".replace(".", ",")


def day(stamp: float) -> str:
    t = time.localtime(stamp)
    months = ("jan.", "feb.", "mars", "apr.", "mai", "juni", "juli", "aug.", "sep.", "okt.", "nov.", "des.")
    return f"{t.tm_mday}. {months[t.tm_mon - 1]}"
