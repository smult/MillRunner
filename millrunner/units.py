"""
Fart kan vises og skrives som km/t eller som tempo i min/km.

Økter, filer og mølla bruker alltid km/t; dette gjelder bare det du ser og skriver.
"""

from __future__ import annotations

import math
import re

from .workout import parse_float, parse_minutes

KMH, PACE = "kmh", "pace"
PACE_STEP = 5        # sekunder per km for hvert trykk på − og +
mode = KMH


def set_mode(value: str) -> None:
    global mode
    mode = PACE if value == PACE else KMH


def is_pace() -> bool:
    return mode == PACE


def unit() -> str:
    return "min/km" if mode == PACE else "km/t"


def word() -> str:
    """Ledeteksten til et fartsfelt."""
    return "Tempo" if mode == PACE else "Fart"


def pace_secs(speed: float) -> int:
    """Sekunder per km."""
    return round(3600 / speed)


def pace_text(speed: float) -> str:
    if speed < 0.05:
        return "–"
    secs = pace_secs(speed)
    return f"{secs // 60}:{secs % 60:02d}"


def kmh_text(speed: float, fixed: bool = False) -> str:
    """fixed: alltid én desimal (8,0), ellers bare de som trengs (8 eller 8,5)."""
    return (f"{speed:.1f}" if fixed else f"{round(speed, 2):g}").replace(".", ",")


def fmt(speed: float, fixed: bool = False) -> str:
    """Tallet uten enhet, i valgt enhet."""
    return pace_text(speed) if mode == PACE else kmh_text(speed, fixed)


def text(speed: float, fixed: bool = False) -> str:
    return f"{fmt(speed, fixed)} {unit()}"


def other_text(speed: float) -> str:
    """Samme fart i den enheten som ikke er valgt, som hjelp ved siden av feltet."""
    return f"{kmh_text(speed)} km/t" if mode == PACE else f"{pace_text(speed)} min/km"


def parse(value: str) -> float:
    """Det som står i et fartsfelt -> km/t. Tempo kan skrives 7:30 eller 7,5."""
    if mode != PACE:
        return parse_float(value)
    minutes = parse_minutes(re.sub(r"(min/km|/km)$", "", value.strip().lower()).strip())
    if minutes <= 0:
        raise ValueError("tempo må være større enn 0")
    return round(60 / minutes, 4)


def bump_pace(speed: float, d: int, lo: float, hi: float) -> float:
    """Ett trinn opp (d > 0) eller ned i tempo. lo og hi er grensene i km/t."""
    q = 3600 / speed / PACE_STEP
    q = math.floor(q + 1e-6) + 1 if d > 0 else math.ceil(q - 1e-6) - 1
    secs = min(3600 / lo, max(3600 / hi, q * PACE_STEP))
    return round(3600 / secs, 4)


def range_error(lo: float, hi: float) -> str:
    if mode == PACE:
        return f"Tempoet må være mellom {pace_text(hi)} og {pace_text(lo)} min/km"
    return f"Farten må være mellom {kmh_text(lo)} og {kmh_text(hi)} km/t"
