"""
Tidligere løp av samme rute, så et nytt løp kan måles mot det forrige eller det beste («ghost»).

Hvert løp lagres som tid og distanse med noen sekunders mellomrom, i én fil per rute. Ei rute kjennes igjen
på selve løypa (hvor den går og hvor lang den er), ikke på navnet eller fila den kom fra. Da finner vi
igjen løpene også når ruta er lagret på nytt eller hentet en gang til.

Ingenting her bruker nett eller grensesnitt.
"""

from __future__ import annotations

import bisect
import json
import os
import time
from dataclasses import dataclass, field

from .route import Route, haversine

LAST, BEST, OFF = "last", "best", "off"
MODES = (OFF, LAST, BEST)
SAMPLES = 20            # løypa sammenlignes i så mange punkter, jevnt fordelt
STEP = 5.0              # sekunder mellom punktene som lagres fra et løp
MIN_SECONDS, MIN_METERS = 60.0, 200.0   # kortere løp enn dette er ikke noe å måle seg mot
KEEP = 30               # løp som tas vare på per rute
DONE = 0.995            # andel av ruta som regnes som fullført


@dataclass
class Run:
    start: float                    # klokkeslett (time.time()) da beltet startet
    seconds: float
    meters: float
    complete: bool = False          # hele ruta ble løpt
    sim: bool = False               # løpt i testmodus
    track: list = field(default_factory=list)   # (sekunder, meter), stigende
    src: "Run | None" = field(default=None, repr=False, compare=False)  # løpet slik det var, før forsprang

    @property
    def plain(self) -> "Run":
        """Løpet uten forsprang: det som faktisk ble løpt."""
        return self.src or self

    def dist_at(self, t: float) -> float:
        """Hvor langt dette løpet hadde kommet etter t sekunder. Etter slutten står det stille."""
        tr = self.track
        if not tr:
            return 0.0
        if t <= tr[0][0]:
            return tr[0][1]
        if t >= tr[-1][0]:
            return tr[-1][1]
        i = bisect.bisect_right(tr, (t, float("inf"))) - 1
        (t0, d0), (t1, d1) = tr[i], tr[i + 1]
        return d0 + (d1 - d0) * ((t - t0) / (t1 - t0) if t1 > t0 else 0.0)

    def time_at(self, d: float) -> float | None:
        """Når dette løpet passerte d meter, eller None hvis det aldri kom så langt."""
        tr = self.track
        if not tr or d > tr[-1][1] + 0.5:
            return None
        if d <= tr[0][1]:
            return tr[0][0]
        lo, hi = 0, len(tr) - 1
        while hi - lo > 1:              # distansen står aldri stille lenge, men kan gjøre det
            mid = (lo + hi) // 2
            if tr[mid][1] < d:
                lo = mid
            else:
                hi = mid
        (t0, d0), (t1, d1) = tr[lo], tr[hi]
        return t0 + (t1 - t0) * ((d - d0) / (d1 - d0) if d1 > d0 else 0.0)

    def to_json(self) -> dict:
        return {"start": round(self.start), "seconds": round(self.seconds, 1), "meters": round(self.meters, 1),
                "complete": self.complete, "sim": self.sim,
                "track": [[round(t, 1), round(d, 1)] for t, d in self.track]}

    @staticmethod
    def from_json(d: dict) -> "Run":
        track = [(float(t), float(m)) for t, m in d["track"]]
        if len(track) < 2 or any(b[0] < a[0] or b[1] < a[1] for a, b in zip(track, track[1:])):
            raise ValueError("ugyldig løp")
        return Run(float(d["start"]), float(d["seconds"]), float(d["meters"]), bool(d.get("complete")),
                   bool(d.get("sim")), track)


def from_track(track: list, start: float, total: float, sim: bool = False, step: float = STEP) -> Run | None:
    """
    Lager et løp av det motoren har logget: rader som begynner med (sekunder, meter). None hvis løpet ble
    for kort til å være noe å måle seg mot.
    """
    if len(track) < 2:
        return None
    end_t, end_d = float(track[-1][0]), float(track[-1][1])
    if end_t < MIN_SECONDS or end_d < MIN_METERS:
        return None
    done = finish_time(track, total) if total > 0 else None
    if done is not None:                    # i mål: tiden regnes der ruta slutter, ikke der beltet stoppet
        end_t, end_d = done, total
    out = [(0.0, 0.0)]
    for row in track:
        t, d = float(row[0]), float(row[1])
        if t >= end_t:
            break
        if t - out[-1][0] >= step and d >= out[-1][1]:
            out.append((t, d))
    if out[-1][0] < end_t:
        out.append((end_t, max(end_d, out[-1][1])))
    return Run(start, end_t, end_d, total > 0 and end_d >= total * DONE, sim, out)


def handicap(run: Run | None, lead: float) -> Run | None:
    """
    Det samme løpet med forsprang. Positivt forsprang (meter) er ditt: ghosten starter så langt bak startstreken
    og må løpe det i tillegg. Negativt er ghostens: den starter så langt ute i løypa. Slik kan et barn løpe mot
    en voksen og likevel ha noe å kjempe om. Løpet som kommer tilbake lagres aldri.
    """
    if run is None or abs(lead) < 0.5 or len(run.track) < 2:
        return run
    end_t, end_d = run.track[-1]
    if lead > 0:
        track = [(t, d - lead) for t, d in run.track]
        speed = end_d / end_t if end_t > 0 else 0.0
        if run.complete and speed > 0:          # resten av veien i mål i samme fart som snittet
            track.append((end_t + lead / speed, end_d))
        return Run(run.start, track[-1][0], track[-1][1], run.complete, run.sim, track, run.plain)
    ahead = min(-lead, max(0.0, end_d - 1.0))
    cut = run.time_at(end_d - ahead)
    track = [(t, d + ahead) for t, d in run.track if t < cut] + [(cut, end_d)]
    if len(track) < 2:
        return run
    return Run(run.start, cut, end_d, run.complete, run.sim, track, run.plain)


# ---------------------------------------------------------------- hvilken rute

def signature(route: Route, n: int = SAMPLES) -> list[tuple]:
    """Løypa som n + 1 punkter jevnt fordelt fra start til mål."""
    cd = route.cumdist()
    if len(cd) < 2 or cd[-1] <= 0:
        return []
    return [tuple(round(v, 5) for v in route.position_at(cd[-1] * k / n, cd)) for k in range(n + 1)]


def same_course(sig_a: list, meters_a: float, sig_b: list, meters_b: float) -> bool:
    """Samme løype, selv om punktene er lagret litt forskjellig. Motsatt vei er ei annen løype."""
    if not sig_a or len(sig_a) != len(sig_b) or min(meters_a, meters_b) <= 0:
        return False
    longest = max(meters_a, meters_b)
    if abs(meters_a - meters_b) > max(30.0, 0.02 * longest):
        return False
    slack = 40.0 + 0.01 * longest
    return all(haversine(a, b) <= slack for a, b in zip(sig_a, sig_b))


# ---------------------------------------------------------------- lager

@dataclass
class History:
    """Alle løpene av ei rute."""
    path: str
    name: str = ""
    meters: float = 0.0
    sig: list = field(default_factory=list)
    runs: list[Run] = field(default_factory=list)

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        data = {"version": 1, "name": self.name, "meters": round(self.meters, 1),
                "signature": [list(p) for p in self.sig], "runs": [r.to_json() for r in self.runs]}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.path)      # aldri en halvskrevet fil

    def add(self, run: Run, keep: int = KEEP) -> None:
        self.runs.append(run)
        self.runs.sort(key=lambda r: r.start)
        while len(self.runs) > keep:    # de eldste går først, men aldri det beste løpet
            safe = {id(pick(self.runs, BEST, sim)) for sim in (False, True)}
            old = next((r for r in self.runs[:-1] if id(r) not in safe), None)
            if old is None:
                break
            self.runs.remove(old)


def _read(path: str) -> History | None:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        runs = []
        for r in d.get("runs", []):
            try:
                runs.append(Run.from_json(r))
            except (KeyError, TypeError, ValueError):
                continue                # ett ødelagt løp skal ikke ta med seg resten
        sig = [(float(a), float(b)) for a, b in d["signature"]]
        return History(path, str(d.get("name", "")), float(d["meters"]), sig, runs)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load(path: str) -> History | None:
    """Historikken i ei fil, eller None når fila mangler eller ikke lar seg lese."""
    return _read(path)


def histories(folder: str) -> list[History]:
    """Alle rutene det finnes løp av i mappa."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        return []
    return [h for h in (_read(os.path.join(folder, n)) for n in names) if h]


def find(folder: str, route: Route) -> History:
    """Løpene av denne ruta. Finnes det ingen, kommer en tom historikk som lagres første gang noe legges til."""
    sig, meters = signature(route), route.meters
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []
    for name in names:
        h = _read(os.path.join(folder, name))
        if h and same_course(sig, meters, h.sig, h.meters):
            return h
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path, n = os.path.join(folder, f"rute-{stamp}.json"), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(folder, f"rute-{stamp}-{n}.json")
    return History(path, route.name, meters, sig, [])


# ---------------------------------------------------------------- valg og sammenligning

def pick(runs: list[Run], mode: str, sim: bool = False) -> Run | None:
    """
    Løpet det skal måles mot. Løp i testmodus brukes bare i testmodus. «Beste» er det raskeste som fullførte
    ruta. «Forrige» er det siste som fullførte. Har ingen fullført ennå, brukes det siste uansett.
    """
    if mode not in (LAST, BEST):
        return None
    usable = [r for r in runs if sim or not r.sim]
    if not usable:
        return None
    whole = [r for r in usable if r.complete]
    if not whole:
        return max(usable, key=lambda r: r.start)
    return min(whole, key=lambda r: r.seconds) if mode == BEST else max(whole, key=lambda r: r.start)


def gap(run: Run, t: float, d: float) -> tuple[float | None, float]:
    """
    (sekunder, meter) mot et tidligere løp etter t sekunder og d meter. Negative sekunder og positive meter
    betyr at du ligger foran. Sekundene er None når det tidligere løpet aldri kom så langt som du er nå.
    """
    then = run.time_at(d)
    return (None if then is None else t - then), d - run.dist_at(t)


def finish_time(track: list, total: float) -> float | None:
    """Tiden da ruta var løpt ferdig (total meter), eller None hvis løpet ikke kom så langt."""
    prev = (0.0, 0.0)
    for row in track:
        t, d = float(row[0]), float(row[1])
        if d >= total:
            span = d - prev[1]
            return prev[0] + (t - prev[0]) * ((total - prev[1]) / span if span > 0 else 1.0)
        prev = (t, d)
    return None


def km_times(track: list, upto: float | None = None) -> list[float]:
    """Tiden (sekunder fra start) da hver hele kilometer ble passert. track: rader med (sekunder, meter)."""
    if len(track) < 2:
        return []
    end = float(track[-1][1]) if upto is None else min(upto, float(track[-1][1]))
    out, i, km = [], 0, 1
    while km * 1000.0 <= end + 1e-6:
        d = km * 1000.0
        while i < len(track) - 2 and float(track[i + 1][1]) < d:
            i += 1
        (t0, d0), (t1, d1) = track[i][:2], track[i + 1][:2]
        out.append(t0 + (t1 - t0) * ((d - d0) / (d1 - d0) if d1 > d0 else 1.0))
        km += 1
    return out
