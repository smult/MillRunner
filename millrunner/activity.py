"""
Den fullførte økta som FIT-fil.

FIT er Garmins filformat for aktiviteter. Fila kan importeres i Garmin Connect (og de fleste andre
treningstjenester). Intervalløkter lagres som løp på mølle med én runde per del. Ruter lagres som
virtuelt løp med posisjon og høyde fra ruta, og én runde per kilometer.

Ingenting her bruker nett eller grensesnitt.
"""

from __future__ import annotations

import os
import struct
import time
from dataclasses import dataclass, field

FIT_EPOCH = 631065600          # 31.12.1989 00:00 UTC i Unix-tid
MIN_SECONDS, MIN_METERS = 30, 50   # kortere enn dette er ikke en økt verdt å lagre
RUNNING, TREADMILL, VIRTUAL = 1, 1, 58

# (kode i fila, struct-format)
ENUM, UINT8, SINT16, UINT16, SINT32, UINT32, UINT32Z = (
    (0x00, "B"), (0x02, "B"), (0x83, "h"), (0x84, "H"), (0x85, "i"), (0x86, "I"), (0x8C, "I"))
CRC_TABLE = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
             0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)


@dataclass
class Sample:
    t: float                    # sekunder fra start
    dist: float                 # meter fra start
    speed: float                # km/t
    incline: float              # prosent
    lat: float | None = None
    lon: float | None = None
    alt: float | None = None    # meter over havet


@dataclass
class Lap:
    name: str
    t0: float
    d0: float
    t1: float
    d1: float


@dataclass
class Activity:
    name: str
    start: float                # klokkeslett (time.time()) ved start
    samples: list[Sample] = field(default_factory=list)
    laps: list[Lap] = field(default_factory=list)
    virtual: bool = False       # rute med posisjoner

    @property
    def seconds(self) -> float:
        return self.samples[-1].t if self.samples else 0.0

    @property
    def meters(self) -> float:
        return self.samples[-1].dist if self.samples else 0.0

    def ascent(self, t0: float = 0.0, t1: float = float("inf")) -> float:
        """Høydemeter mølla har gitt: distanse ganger stigning, bare oppover."""
        up = 0.0
        for a, b in zip(self.samples, self.samples[1:]):
            if t0 <= a.t and b.t <= t1 and b.incline > 0:
                up += (b.dist - a.dist) * b.incline / 100
        return up

    def max_speed(self, t0: float = -1.0, t1: float = float("inf")) -> float:
        return max((s.speed for s in self.samples if t0 < s.t <= t1), default=0.0)


def _time_at(samples: list[Sample], dist: float) -> float:
    """Når (sekunder fra start) distansen ble passert."""
    for a, b in zip(samples, samples[1:]):
        if b.dist >= dist:
            span = b.dist - a.dist
            return a.t + (b.t - a.t) * ((dist - a.dist) / span if span > 0 else 0.0)
    return samples[-1].t


def from_state(state, name: str) -> Activity | None:
    """Lager aktiviteten av det motoren har logget. None hvis økta ble for kort til å være noe."""
    if state.started is None or len(state.track) < 2:
        return None
    samples = [Sample(*row) for row in state.track]
    if samples[-1].t < MIN_SECONDS or samples[-1].dist < MIN_METERS:
        return None
    act = Activity(name, state.started, samples)
    end_t, end_d = samples[-1].t, samples[-1].dist
    r = state.route
    if r and r.points and r.prof and r.prof.total:
        from .route import Route
        route = Route(r.name, r.points)
        cd = route.cumdist()
        for s in samples:
            s.lat, s.lon = route.position_at(s.dist, cd)
            s.alt = r.prof.ele_at(s.dist)
        act.virtual = True
        km = 0
        while km * 1000.0 < end_d:      # én runde per kilometer
            d0, d1 = km * 1000.0, min((km + 1) * 1000.0, end_d)
            act.laps.append(Lap(f"km {km + 1}", _time_at(samples, d0), d0,
                                end_t if d1 >= end_d else _time_at(samples, d1), d1))
            km += 1
    else:
        marks = list(state.laps) + [(None, end_t, end_d)]
        for (i, t0, d0), (_, t1, d1) in zip(marks, marks[1:]):
            if t1 - t0 >= 1.0:          # deler som ble hoppet over med en gang blir ikke egne runder
                act.laps.append(Lap(state.segs[i].name, t0, d0, t1, d1))
    if not act.laps:
        act.laps.append(Lap(name, 0.0, 0.0, end_t, end_d))
    return act


# ---------------------------------------------------------------- FIT

def crc16(data: bytes, crc: int = 0) -> int:
    for byte in data:
        tmp = CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc ^= tmp ^ CRC_TABLE[byte & 0xF]
        tmp = CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc ^= tmp ^ CRC_TABLE[(byte >> 4) & 0xF]
    return crc


class _Writer:
    """Skriver FIT-meldinger. Hver ny kombinasjon av felter får sin egen definisjon først."""

    def __init__(self):
        self.body = bytearray()
        self.known: dict[tuple, int] = {}

    def message(self, number: int, fields: list[tuple]) -> None:
        """fields: (feltnummer, type, verdi)."""
        key = (number, tuple((f, t) for f, t, _ in fields))
        local = self.known.get(key)
        if local is None:
            local = self.known[key] = len(self.known)
            if local > 15:
                raise ValueError("for mange meldingstyper i FIT-fila")
            self.body += struct.pack("<BBBHB", 0x40 | local, 0, 0, number, len(fields))
            for f, (code, fmt), _ in fields:
                self.body += struct.pack("<BBB", f, struct.calcsize(fmt), code)
        self.body += struct.pack("<B" + "".join(fmt for _, (_, fmt), _ in fields), local,
                                 *(int(round(v)) for _, _, v in fields))

    def file(self) -> bytes:
        head = struct.pack("<BBHI4s", 14, 0x10, 2140, len(self.body), b".FIT")
        head += struct.pack("<H", crc16(head))
        data = head + bytes(self.body)
        return data + struct.pack("<H", crc16(data))


def _semicircles(deg: float) -> int:
    return round(deg * 2 ** 31 / 180)


def _speed(meters: float, seconds: float) -> float:
    """m/s ganger 1000, slik FIT lagrer fart."""
    return min(65534, meters / seconds * 1000) if seconds > 0 else 0


def fit_bytes(act: Activity) -> bytes:
    t0 = int(act.start) - FIT_EPOCH

    def stamp(t: float) -> int:
        return t0 + int(round(t))

    def ms(t: float) -> int:
        return int(round(t * 1000))

    sub = VIRTUAL if act.virtual else TREADMILL
    w = _Writer()
    w.message(0, [(0, ENUM, 4), (1, UINT16, 255), (2, UINT16, 1), (3, UINT32Z, 7495), (4, UINT32, t0)])   # file_id
    w.message(21, [(253, UINT32, t0), (0, ENUM, 0), (1, ENUM, 0)])                           # timer start

    laps = iter(enumerate(act.laps))
    lap_n, lap = next(laps)
    last = -1

    def close_lap(n: int, lp: Lap) -> None:
        secs, m = lp.t1 - lp.t0, lp.d1 - lp.d0
        w.message(19, [(254, UINT16, n), (253, UINT32, stamp(lp.t1)), (0, ENUM, 9), (1, ENUM, 1),
                       (2, UINT32, stamp(lp.t0)), (7, UINT32, ms(secs)), (8, UINT32, ms(secs)),
                       (9, UINT32, m * 100), (13, UINT16, _speed(m, secs)),
                       (14, UINT16, min(65534, act.max_speed(lp.t0, lp.t1) / 3.6 * 1000)),
                       (21, UINT16, act.ascent(lp.t0, lp.t1)), (24, ENUM, 2 if act.virtual else 0),
                       (25, ENUM, RUNNING), (39, ENUM, sub)])

    for n, s in enumerate(act.samples):
        while s.t > lap.t1 + 1e-6 and lap_n < len(act.laps) - 1:      # runden er ferdig før denne målingen
            close_lap(lap_n, lap)
            lap_n, lap = next(laps)
        ts = stamp(s.t)
        if ts <= last:
            if n < len(act.samples) - 1:
                continue                      # to målinger i samme sekund: den første holder
            ts = last + 1
        last = ts
        fields = [(253, UINT32, ts)]
        if s.lat is not None:
            fields += [(0, SINT32, _semicircles(s.lat)), (1, SINT32, _semicircles(s.lon)),
                       (2, UINT16, (min(max(s.alt, -500.0), 12000.0) + 500) * 5)]
        fields += [(5, UINT32, s.dist * 100), (6, UINT16, min(65534, s.speed / 3.6 * 1000)),
                   (9, SINT16, min(max(s.incline, -300.0), 300.0) * 100)]
        w.message(20, fields)                                                                # record
    close_lap(lap_n, lap)
    for lap_n, lap in laps:               # runder uten egne målinger helt til slutt
        close_lap(lap_n, lap)

    secs, m = act.seconds, act.meters
    end = stamp(secs)
    w.message(21, [(253, UINT32, end), (0, ENUM, 0), (1, ENUM, 4)])                          # timer stop_all
    w.message(18, [(254, UINT16, 0), (253, UINT32, end), (0, ENUM, 8), (1, ENUM, 1), (2, UINT32, t0),
                   (5, ENUM, RUNNING), (6, ENUM, sub), (7, UINT32, ms(secs)), (8, UINT32, ms(secs)),
                   (9, UINT32, m * 100), (14, UINT16, _speed(m, secs)),
                   (15, UINT16, min(65534, act.max_speed() / 3.6 * 1000)), (22, UINT16, act.ascent()),
                   (25, UINT16, 0), (26, UINT16, len(act.laps)), (28, ENUM, 0)])             # session
    offset = time.localtime(act.start).tm_gmtoff or 0
    w.message(34, [(253, UINT32, end), (0, UINT32, ms(secs)), (1, UINT16, 1), (2, ENUM, 0), (3, ENUM, 26),
                   (4, ENUM, 1), (5, UINT32, end + offset)])                                 # activity
    return w.file()


def file_name(act: Activity) -> str:
    safe = "".join(ch for ch in act.name if ch not in '<>:"/\\|?*').strip() or "økt"
    return f"{time.strftime('%Y-%m-%d %H%M', time.localtime(act.start))} {safe[:60]}.fit"


def save(act: Activity, folder: str) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, file_name(act))
    with open(path, "wb") as f:
        f.write(fit_bytes(act))
    return path
