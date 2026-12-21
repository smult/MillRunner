"""
Økt-modell: steg med lengde i minutter eller meter, og blokker som gjentas.

Lagres som JSON (.millrunner.json):
{
  "name": "3 x 8 min",
  "items": [
    {"type": "step", "name": "Oppvarming", "unit": "min", "length": 5, "speed": 8, "incline": null},
    {"type": "repeat", "count": 3, "items": [
        {"type": "step", "name": "Løp", "unit": "min", "length": 8, "speed": 10, "incline": 1},
        {"type": "step", "name": "Gå", "unit": "m", "length": 300, "speed": 6, "incline": null}
    ]}
  ]
}
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

UNITS = ("min", "m")


@dataclass
class Step:
    name: str = "Løp"
    unit: str = "min"          # "min" eller "m"
    length: float = 5.0        # minutter eller meter
    speed: float = 8.0         # km/t
    incline: float | None = None  # prosent, None = behold

    @property
    def seconds(self) -> float:
        """Varighet (beregnet ut fra målfart for meter-steg)."""
        if self.unit == "min":
            return self.length * 60
        return self.length / (self.speed / 3.6) if self.speed > 0 else 0

    @property
    def meters(self) -> float:
        if self.unit == "m":
            return self.length
        return self.speed / 3.6 * self.length * 60

    def length_text(self) -> str:
        if self.unit == "m":
            return f"{self.length:g} m"
        return fmt_time(self.length * 60)

    def to_dict(self) -> dict:
        return {"type": "step", "name": self.name, "unit": self.unit, "length": self.length,
                "speed": self.speed, "incline": self.incline}

    @staticmethod
    def from_dict(d: dict) -> "Step":
        unit = d.get("unit", "min")
        if unit not in UNITS:
            raise ValueError(f"ukjent enhet «{unit}»")
        inc = d.get("incline")
        return Step(str(d.get("name", "")), unit, float(d["length"]), float(d["speed"]),
                    None if inc is None else float(inc))


@dataclass
class Repeat:
    count: int = 2
    items: list[Step] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"type": "repeat", "count": self.count, "items": [s.to_dict() for s in self.items]}

    @staticmethod
    def from_dict(d: dict) -> "Repeat":
        return Repeat(int(d.get("count", 2)), [Step.from_dict(x) for x in d.get("items", [])])


Item = Step | Repeat


@dataclass
class Workout:
    name: str = "Ny økt"
    items: list[Item] = field(default_factory=list)

    # ---------------------------------------------------- lagring
    def to_dict(self) -> dict:
        return {"name": self.name, "items": [i.to_dict() for i in self.items]}

    @staticmethod
    def from_dict(d: dict) -> "Workout":
        items: list[Item] = []
        for x in d.get("items", []):
            items.append(Repeat.from_dict(x) if x.get("type") == "repeat" else Step.from_dict(x))
        return Workout(str(d.get("name", "Økt")), items)

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @staticmethod
    def load(path: str) -> "Workout":
        if path.lower().endswith(".txt"):
            return load_txt(path)
        with open(path, encoding="utf-8-sig") as f:
            return Workout.from_dict(json.load(f))

    # ---------------------------------------------------- utflating
    def segments(self) -> list["Segment"]:
        out: list[Segment] = []
        for item in self.items:
            if isinstance(item, Step):
                out.append(Segment.of(item, item.name))
            else:
                for k in range(1, item.count + 1):
                    for s in item.items:
                        out.append(Segment.of(s, f"{s.name} {k}/{item.count}"))
        return out

    def summary(self) -> tuple[float, float]:
        """(sekunder, meter) totalt."""
        segs = self.segments()
        return sum(s.seconds for s in segs), sum(s.meters for s in segs)


@dataclass
class Segment:
    """Ett steg slik det kjøres (etter at gjentakelser er flatet ut)."""
    name: str
    unit: str
    length: float
    speed: float
    incline: float | None

    @staticmethod
    def of(step: Step, name: str) -> "Segment":
        return Segment(name or "Del", step.unit, step.length, step.speed, step.incline)

    @property
    def seconds(self) -> float:
        return Step(self.name, self.unit, self.length, self.speed, self.incline).seconds

    @property
    def meters(self) -> float:
        return Step(self.name, self.unit, self.length, self.speed, self.incline).meters

    @property
    def target_seconds(self) -> float | None:
        return self.length * 60 if self.unit == "min" else None

    @property
    def target_meters(self) -> float | None:
        return self.length if self.unit == "m" else None


# -------------------------------------------------------- hjelpere

def fmt_time(secs: float) -> str:
    secs = max(0, int(round(secs)))
    h, rest = divmod(secs, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_minutes(text: str) -> float:
    """'5', '5,5', '5:30', '90s' -> minutter."""
    t = text.strip().lower().replace(",", ".")
    if ":" in t:
        m, s = t.split(":", 1)
        return int(m or 0) + int(s or 0) / 60
    if t.endswith("s"):
        return float(t[:-1]) / 60
    return float(t.rstrip("min").strip())


def parse_float(text: str) -> float:
    return float(re.sub(r"(km/t|km/h|%|m)$", "", text.strip().lower()).replace(",", ".").strip())


def load_txt(path: str) -> Workout:
    """Gammelt tekstformat: 'tid fart [stigning] [navn]' per linje."""
    items: list[Item] = []
    with open(path, encoding="utf-8-sig") as f:
        for n, line in enumerate(f, 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            toks = line.split()
            try:
                minutes = parse_minutes(toks[0])
                speed = parse_float(toks[1])
            except (ValueError, IndexError):
                raise ValueError(f"linje {n}: forstår ikke «{line}»")
            rest, incline = toks[2:], None
            if rest:
                try:
                    incline = parse_float(rest[0])
                    rest = rest[1:]
                except ValueError:
                    pass
            items.append(Step(" ".join(rest) or f"Del {len(items) + 1}", "min", minutes, speed, incline))
    return Workout(re.sub(r"\.txt$", "", path.replace("\\", "/").split("/")[-1], flags=re.I), items)
