"""Eksemplene som følger med programmet: ferdige intervalløkter (eksempler/*.millrunner.json, med rekkefølge og
beskrivelse i okter.json) og løypene til kjente løp (eksempler/ruter/*.gpx med lista ruter.json, laget av
tools/make_routes.py)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass

from .rename import EXT
from .workout import Workout

ROUTES = "ruter"
INDEX = "ruter.json"
WORKOUTS = "okter.json"     # [{"file": "4x4min.millrunner.json", "description": "…"}, …] i den rekkefølgen de skal vises


@dataclass(frozen=True)
class WorkoutExample:
    path: str
    name: str
    description: str    # hva økta er til for, én setning
    seconds: float
    meters: float
    order: int


@dataclass(frozen=True)
class Race:
    path: str
    name: str
    kind: str           # «Maraton», «Halvmaraton», «10 km»
    place: str
    country: str
    km: float
    ascent: float       # meter stigning i alt
    source: str         # hvor løypa kommer fra
    url: str


def workouts(folder: str) -> list[WorkoutExample]:
    """Eksempeløktene i mappa, i rekkefølgen lista okter.json har dem. Økter lista ikke nevner, kommer til slutt."""
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    listed: dict = {}
    try:
        with open(os.path.join(folder, WORKOUTS), encoding="utf-8-sig") as f:
            for n, row in enumerate(json.load(f)):
                listed[str(row["file"]).lower()] = (n, str(row.get("description", "")))
    except (OSError, ValueError, KeyError, TypeError):
        pass                # uten lista vises øktene likevel, etter navn og uten beskrivelse
    for n in names:
        path = os.path.join(folder, n)
        if not n.lower().endswith(EXT) or not os.path.isfile(path):
            continue
        try:
            w = Workout.load(path)
            seconds, meters = w.summary()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue        # ei fil som ikke lar seg lese, skal ikke ta med seg resten
        order, description = listed.get(n.lower(), (len(listed), ""))
        out.append(WorkoutExample(path, w.name, description, seconds, meters, order))
    return sorted(out, key=lambda e: (e.order, e.name.lower()))


def races(folder: str) -> list[Race]:
    """Løypene i eksempelmappa, slik lista ruter.json ramser dem opp. Løyper som mangler fila, er ikke med."""
    base = os.path.join(folder, ROUTES)
    try:
        with open(os.path.join(base, INDEX), encoding="utf-8-sig") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            name = os.path.basename(str(r["file"]))     # aldri utenfor mappa, uansett hva lista sier
            path = os.path.join(base, name)
            if not name.lower().endswith(".gpx") or not os.path.isfile(path):
                continue
            out.append(Race(path, str(r["name"]), str(r.get("kind", "")), str(r.get("place", "")),
                            str(r.get("country", "")), float(r["km"]), float(r.get("ascent", 0)),
                            str(r.get("source", "")), str(r.get("url", ""))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def keep(race: Race, dest: str) -> str:
    """
    Kopierer løypa til brukerens egen mappe og returnerer den nye plasseringen. Eksemplene ligger inne i
    programmet (i enkeltfil-utgaven i ei midlertidig mappe som skifter navn hver gang), så «siste rute»
    må peke på en kopi som blir liggende.
    """
    os.makedirs(dest, exist_ok=True)
    target = os.path.join(dest, os.path.basename(race.path))
    shutil.copyfile(race.path, target)      # alltid på nytt: en ny utgave av programmet kan ha rettet løypa
    return target
