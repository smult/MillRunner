"""
Oversikten over alt en løper har løpt, og sletting av løp man ikke vil ha med.

Et løp kan stå to steder: i loggen til løperen (rekorder, merker, tavla) og, for ruter, i fila ghosten leser.
Her vises de som ett løp, og slettes begge steder. Ingenting her bruker nett eller grensesnitt.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from . import ghost as G
from . import profiles as P

MONTHS = ("jan.", "feb.", "mars", "apr.", "mai", "juni", "juli", "aug.", "sep.", "okt.", "nov.", "des.")
SLACK = 1.5         # sekunder: loggen og ghost-fila runder starttiden litt forskjellig


@dataclass
class Item:
    """Ett løp slik det vises i oversikten."""
    start: float
    kind: str                       # P.ROUTE eller P.WORKOUT
    name: str
    seconds: float
    meters: float
    complete: bool
    sim: bool                       # løpt i testmodus
    stars: int = 0
    medal: str = ""
    entry: P.Entry | None = None    # linja i loggen. None for ruteløp fra før loggen kom
    path: str = ""                  # fila med ruteløpet ghosten bruker, tom når det ikke finnes der

    @property
    def speed(self) -> float:
        return self.meters / self.seconds * 3.6 if self.seconds > 0 else 0.0


def _same(start: float, sim: bool, run: G.Run) -> bool:
    return abs(run.start - start) <= SLACK and run.sim == sim


def collect(journal: P.Journal, folder: str) -> list[Item]:
    """Alle løpene til løperen, nyeste først. folder: mappa med ruteløpene til løperen."""
    histories = {P.route_key(h.path): h for h in G.histories(folder)}
    taken: set[int] = set()
    items = []
    for e in journal.entries:
        path = ""
        h = histories.get(e.key) if e.kind == P.ROUTE else None
        if h:
            run = next((r for r in h.runs if id(r) not in taken and _same(e.start, e.sim, r)), None)
            if run:
                taken.add(id(run))
                path = h.path
        items.append(Item(e.start, e.kind, e.name, e.seconds, e.meters, e.complete, e.sim, e.stars, e.medal, e, path))
    for h in histories.values():        # ruteløp som bare ghosten kjenner (fra før loggen kom)
        for r in h.runs:
            if id(r) not in taken:
                items.append(Item(r.start, P.ROUTE, h.name or "Rute", r.seconds, r.meters, r.complete, r.sim,
                                  path=h.path))
    items.sort(key=lambda i: i.start, reverse=True)
    return items


def remove(journal: P.Journal, folder: str, items: list[Item]) -> int:
    """
    Sletter løpene fra loggen og fra ghost-filene. Ei rute som ikke har flere løp igjen, mister fila si.
    Returnerer hvor mange løp som ble slettet. Kaster OSError når noe ikke lot seg lagre.
    """
    gone = {id(i.entry) for i in items if i.entry is not None}
    before = len(journal.entries)
    journal.entries = [e for e in journal.entries if id(e) not in gone]
    count = before - len(journal.entries)
    by_path: dict[str, list[Item]] = {}
    for i in items:
        if i.path and os.path.dirname(os.path.abspath(i.path)) == os.path.abspath(folder):
            by_path.setdefault(i.path, []).append(i)
    for path, group in by_path.items():
        h = G.load(path)
        if h is None:
            continue
        for i in group:
            run = next((r for r in h.runs if _same(i.start, i.sim, r)), None)
            if run is not None:
                h.runs.remove(run)
                if i.entry is None:
                    count += 1
        if h.runs:
            h.save()
        else:
            os.remove(path)
    if gone:
        journal.save()
    return count


def when(stamp: float, now: float | None = None) -> str:
    """«20. des. kl. 10:36», med årstall når det ikke er i år."""
    t = time.localtime(stamp)
    year = "" if t.tm_year == time.localtime(now).tm_year else f" {t.tm_year}"
    return f"{t.tm_mday}. {MONTHS[t.tm_mon - 1]}{year} kl. {t.tm_hour:02d}:{t.tm_min:02d}"


def result(item: Item) -> str:
    """«3,19 km  ·  19:08»."""
    return f"{P.kilometers(item.meters)}  ·  {P.clock(item.seconds)}"
