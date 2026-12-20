"""
Gatebilder fra Google Street View til fullskjermvisningen av ei rute.

Her lages adressene og svarene tolkes; selve hentingen ligger i ui/streetview.py. Bildene hentes med brukerens
egen nøkkel fra Google Maps Platform (Street View Static API). Google tar betalt per bilde over en gratis
månedskvote, så programmet teller bildene selv og stopper ved en grense brukeren setter. Oppslaget som sier om
det finnes et bilde et sted («metadata») er gratis og brukes til å unngå å hente samme bilde to ganger.

Bildene lagres aldri på disk: Googles vilkår tillater ikke det.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from urllib.parse import urlencode

IMAGE_URL = "https://maps.googleapis.com/maps/api/streetview"
META_URL = IMAGE_URL + "/metadata"
CONSOLE_URL = "https://console.cloud.google.com/google/maps-apis/credentials"
MAX_SIDE = 640              # største bilde tjenesten gir
FOV = 90                    # synsfelt i grader
RADIUS = 30                 # så langt fra ruta kan bildet være tatt (meter)
STEPS = (10, 20, 40)        # meter mellom bildene: tett, vanlig, sjelden
STEP = 20
FREE_PER_MONTH = 10000      # så mange bilder gir Google gratis hver måned
LIMIT = 9500                # programmets egen grense, om ikke brukeren velger en annen
MAX_SIM = 5.0               # i testmodus raskere enn dette hentes ingen bilder: de ville brukt opp kvoten
PRICE = 0.007               # dollar per bilde over gratiskvoten

OK, NONE, DENIED, QUOTA, FAILED = "OK", "ZERO_RESULTS", "REQUEST_DENIED", "OVER_QUERY_LIMIT", "UNKNOWN_ERROR"
MONTHS = ("januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
          "november", "desember")


@dataclass(frozen=True)
class Pano:
    """Et sted det finnes gatebilde fra."""
    id: str
    lat: float
    lon: float
    date: str = ""          # «2019-06» eller bare «2019»
    copyright: str = ""

    @property
    def taken(self) -> str:
        """«juni 2019», eller tomt når Google ikke sier når bildet ble tatt."""
        year, _, month = self.date.partition("-")
        if not year.isdigit():
            return ""
        return f"{MONTHS[int(month) - 1]} {year}" if month.isdigit() and 1 <= int(month) <= 12 else year


def image_size(width: float, height: float) -> tuple[int, int]:
    """Størst mulig bilde med samme form som feltet det skal vises i."""
    if width <= 0 or height <= 0:
        return MAX_SIDE, 400
    scale = MAX_SIDE / max(width, height)
    return max(120, round(width * scale)), max(120, round(height * scale))


def meta_url(key: str, lat: float, lon: float, radius: int = RADIUS) -> str:
    """Spør om det finnes et bilde ved punktet. Gratis, og teller ikke på kvoten."""
    return META_URL + "?" + urlencode({"location": f"{lat:.6f},{lon:.6f}", "radius": radius, "source": "outdoor",
                                       "key": key})


def image_url(key: str, pano: str, heading: float, size: tuple[int, int], fov: int = FOV) -> str:
    """Bildet fra et kjent sted, sett i retningen ruta går."""
    return IMAGE_URL + "?" + urlencode({"pano": pano, "size": f"{size[0]}x{size[1]}", "heading": f"{heading % 360:.0f}",
                                        "fov": fov, "pitch": 0, "return_error_code": "true", "key": key})


def parse_meta(body: bytes) -> tuple[str, Pano | None, str]:
    """(status, stedet, feilmelding fra Google). Status er FAILED når svaret ikke lar seg lese."""
    try:
        d = json.loads(body)
        status = str(d["status"])
    except (ValueError, KeyError, TypeError):
        return FAILED, None, ""
    message = str(d.get("error_message") or "")[:200]
    if status != OK:
        return status, None, message
    try:
        loc = d["location"]
        return OK, Pano(str(d["pano_id"]), float(loc["lat"]), float(loc["lng"]), str(d.get("date") or ""),
                        str(d.get("copyright") or "")), ""
    except (KeyError, TypeError, ValueError):
        return FAILED, None, ""


def stops(total: float, step: float = STEP) -> list[float]:
    """Hvor i ruta (meter fra start) det skal vises et nytt bilde."""
    if total <= 0 or step <= 0:
        return []
    return [n * step for n in range(int(total // step) + 1)]


def status_text(status: str) -> str:
    """Forklaring til brukeren når Google ikke gir bilder."""
    return {
        DENIED: "Google godtok ikke nøkkelen. Sjekk at «Street View Static API» er slått på for prosjektet "
                "og at betaling er satt opp.",
        QUOTA: "Kvoten hos Google er brukt opp for nå.",
        "INVALID_REQUEST": "Google forsto ikke spørsmålet.",
        FAILED: "Fikk ikke svar fra Google.",
    }.get(status, f"Google svarte «{status}».")


# ---------------------------------------------------------------- telling

class Budget:
    """Teller bildene som er hentet denne måneden på denne PC-en, så det aldri hentes flere enn grensen."""

    def __init__(self, path: str, limit: int = LIMIT, now=time.localtime):
        self.path, self.limit, self._now = path, int(limit), now
        self.month, self.used = self._this_month(), 0
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("month") == self.month:
                self.used = max(0, int(d.get("images", 0)))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _this_month(self) -> str:
        return time.strftime("%Y-%m", self._now())

    def _roll(self) -> None:
        month = self._this_month()
        if month != self.month:         # ny måned, ny kvote
            self.month, self.used = month, 0

    @property
    def left(self) -> int:
        self._roll()
        return max(0, self.limit - self.used)

    def take(self) -> bool:
        """Bruker ett bilde av månedens kvote. False når grensen er nådd."""
        if self.left <= 0:
            return False
        self.used += 1
        self.save()
        return True

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"month": self.month, "images": self.used}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def text(self) -> str:
        self._roll()
        return f"Brukt {self.used} av {self.limit} bilder denne måneden (talt på denne PC-en)."


# ---------------------------------------------------------------- nøkkelen

def save_key(path: str, key: str) -> None:
    """Nøkkelen krypteres med Windows, så bare den innloggede brukeren på denne PC-en kan lese den."""
    from .strava import _dpapi
    key = key.strip()
    if not key:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"protected": base64.b64encode(_dpapi(key.encode("utf-8"), True)).decode()}, f)
    os.replace(tmp, path)


def load_key(path: str) -> str:
    """Tåler at fila mangler, er ødelagt eller kommer fra en annen PC (da må nøkkelen limes inn på nytt)."""
    from .strava import _dpapi
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return _dpapi(base64.b64decode(data["protected"]), False).decode("utf-8").strip()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""
