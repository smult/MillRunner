"""Navnebyttet fra T95 Intervall til MillRunner (versjon 2.14): flytter det programmet har lagret til de nye mappene.

Alt her tåler å kjøres hver gang programmet starter. Ligger det ingenting igjen under det gamle navnet, skjer
det ingenting. Ei mappe flyttes hel eller ikke i det hele tatt, og aldri oppå noe som finnes fra før.
Ingenting her bruker Qt.
"""

from __future__ import annotations

import json
import os
import shutil
import time

OLD = "T95"                                         # mappene het dette til og med 2.13
OLD_EXT, EXT = ".t95.json", ".millrunner.json"      # økt-filene


def move(old: str, new: str, wait: float = 0.0) -> bool:
    """Flytter mappa old til new. True når den ble flyttet.

    Finnes ikke old, finnes new fra før, eller er noe i mappa i bruk, står alt som det var."""
    if not old or not os.path.isdir(old) or os.path.lexists(new):
        return False
    end = time.monotonic() + wait
    while True:
        try:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.rename(old, new)
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
            time.sleep(0.25)


def move_cache(old: str, new: str, wait: float = 0.0) -> None:
    """Mellomlageret (kartbiter, nedlastet oppdatering). Lar det seg ikke flytte, slettes det: alt i det kan
    hentes på nytt."""
    if not old or not os.path.isdir(old) or move(old, new, wait):
        return
    if os.path.isdir(new):
        shutil.rmtree(old, ignore_errors=True)


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(folder))
    return p == f or p.startswith(f + os.sep)


def repath(value, moves: list[tuple[str, str]]):
    """Det samme, med stier inn i ei flyttet mappe rettet til der mappa ligger nå. moves: (gammel, ny)."""
    if isinstance(value, dict):
        return {k: repath(v, moves) for k, v in value.items()}
    if isinstance(value, list):
        return [repath(v, moves) for v in value]
    if isinstance(value, str) and value:
        for old, new in moves:
            if _inside(value, old):
                return new + os.path.normpath(value)[len(os.path.normpath(old)):]
    return value


def fix_settings(path: str, moves: list[tuple[str, str]]) -> bool:
    """Retter stiene i innstillingene etter at mapper er flyttet. True når fila ble skrevet på nytt."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        fixed = repath(data, moves)
        if fixed == data:
            return False
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(fixed, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except (OSError, ValueError):
        return False


def renamed(path):
    """Ei økt som het noe.t95.json og nå ligger som noe.millrunner.json (eksemplene som følger med programmet)."""
    if isinstance(path, str) and path.lower().endswith(OLD_EXT) and not os.path.exists(path):
        new = path[:-len(OLD_EXT)] + EXT
        if os.path.exists(new):
            return new
    return path
