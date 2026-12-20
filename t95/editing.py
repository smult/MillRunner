"""
Redigering av en økt, uavhengig av grensesnittet.

En sti peker på et element: (i,) er element i på øverste nivå, (i, j) er steg j i gjentakelsen i.
Funksjonene endrer økta og returnerer stien(e) som bør være markert etterpå.
"""

from __future__ import annotations

import copy

from .workout import Repeat, Step, Workout

Path = tuple


def item_at(w: Workout, path: Path):
    it = w.items[path[0]]
    return it.items[path[1]] if len(path) == 2 else it


def add_step(w: Workout, paths: list[Path], new: Step) -> Path:
    """Legger steget etter det siste markerte (inne i gjentakelsen hvis det ligger i en)."""
    if not paths:
        w.items.append(new)
        return (len(w.items) - 1,)
    p = paths[-1]
    if len(p) == 2:
        w.items[p[0]].items.insert(p[1] + 1, new)
        return (p[0], p[1] + 1)
    w.items.insert(p[0] + 1, new)
    return (p[0] + 1,)


def duplicate(w: Workout, p: Path) -> Path:
    dup = copy.deepcopy(item_at(w, p))
    if len(p) == 2:
        w.items[p[0]].items.insert(p[1] + 1, dup)
        return (p[0], p[1] + 1)
    w.items.insert(p[0] + 1, dup)
    return (p[0] + 1,)


def delete(w: Workout, paths: list[Path]) -> Path | None:
    paths = sorted(paths)
    tops = {p[0] for p in paths if len(p) == 1}
    for p in sorted(paths, reverse=True):
        if len(p) == 2 and p[0] not in tops:
            rep = w.items[p[0]]
            del rep.items[p[1]]
            if not rep.items:
                tops.add(p[0])
    for i in sorted(tops, reverse=True):
        del w.items[i]
    n = len(w.items)
    return (min(paths[0][0], n - 1),) if n else None


def move(w: Workout, p: Path, d: int) -> Path | None:
    """Flytter ett hakk opp (d=-1) eller ned (d=1). Steg i en gjentakelse flyttes ut når de når kanten."""
    items = w.items
    if len(p) == 1:
        j = p[0] + d
        if not 0 <= j < len(items):
            return None
        items[p[0]], items[j] = items[j], items[p[0]]
        return (j,)
    rep = items[p[0]]
    j = p[1] + d
    if 0 <= j < len(rep.items):
        rep.items[p[1]], rep.items[j] = rep.items[j], rep.items[p[1]]
        return (p[0], j)
    step = rep.items.pop(p[1])
    at = p[0] if d < 0 else p[0] + 1
    items.insert(at, step)
    if not rep.items:
        items[:] = [x for x in items if x is not rep]
        if d > 0:
            at -= 1
    return (at,)


def group_error(w: Workout, paths: list[Path]) -> str | None:
    """Forklaring hvis de markerte stegene ikke kan gjentas, ellers None."""
    if not paths:
        return "Marker først stegene som skal gjentas."
    if any(len(p) != 1 or not isinstance(item_at(w, p), Step) for p in paths):
        return "Bare enkeltsteg på øverste nivå kan gjentas (ikke steg som allerede er i en gjentakelse)."
    idx = sorted(p[0] for p in paths)
    if idx != list(range(idx[0], idx[-1] + 1)):
        return "Stegene må ligge rett etter hverandre."
    return None


def group(w: Workout, paths: list[Path], count: int = 2) -> Path:
    idx = sorted(p[0] for p in paths)
    steps = [w.items[i] for i in idx]
    del w.items[idx[0]:idx[-1] + 1]
    w.items.insert(idx[0], Repeat(count, steps))
    return (idx[0],)


def ungroup(w: Workout, i: int) -> list[Path]:
    rep = w.items[i]
    w.items[i:i + 1] = rep.items
    return [(i + k,) for k in range(len(rep.items))]


def segment_paths(w: Workout) -> list[Path]:
    """Stien til steget bak hvert segment, i samme rekkefølge som Workout.segments()."""
    out: list[Path] = []
    for i, it in enumerate(w.items):
        if isinstance(it, Step):
            out.append((i,))
        else:
            for _ in range(it.count):
                out.extend((i, j) for j in range(len(it.items)))
    return out
