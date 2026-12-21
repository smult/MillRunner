"""
Strava: det som trengs for å hente egne ruter som GPX og sende fullførte økter dit.

Strava krever at hver bruker lager sin egen «API-app» (Client ID og Client Secret) og godkjenner den i
nettleseren. Etterpå får programmet et nøkkelpar: en tilgangsnøkkel som varer i seks timer, og en
fornyelsesnøkkel som brukes til å hente en ny. Her ligger alt som ikke trenger nett eller Qt, så det kan testes.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import secrets
import time
from ctypes import wintypes
from dataclasses import dataclass
from html import escape
from urllib.parse import parse_qs, urlencode, urlsplit

AUTH_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
API_URL = "https://www.strava.com/api/v3"
SETUP_URL = "https://www.strava.com/settings/api"
TRAINING_URL = "https://www.strava.com/athlete/training"
WRITE = "activity:write"         # lov til å laste opp økter
SCOPE = "read,read_all," + WRITE          # read_all trengs for private ruter
CALLBACK_PATH = "/strava"
PER_PAGE = 100
KINDS = {1: "Sykkel", 2: "Løp", 3: "Gange", 4: "Fottur", 5: "Terrengløp", 6: "Grussykkel", 7: "Terrengsykkel"}
ON_FOOT = (2, 3, 4, 5)
LOGIN_AGAIN = "Strava godtar ikke lenger tilkoblingen. Koble til på nytt."


# -------------------------------------------------------- konto

@dataclass
class Account:
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    access_token: str = ""
    expires_at: float = 0.0
    athlete_id: int = 0
    athlete_name: str = ""
    scope: str = ""

    @property
    def connected(self) -> bool:
        return bool(self.client_id and self.client_secret and self.refresh_token and self.athlete_id)

    @property
    def scopes(self) -> list[str]:
        return [s for s in self.scope.replace(" ", ",").split(",") if s]

    @property
    def sees_private(self) -> bool:
        return "read_all" in self.scopes

    @property
    def can_upload(self) -> bool:
        return self.connected and WRITE in self.scopes

    def drop_scope(self, name: str) -> None:
        self.scope = ",".join(s for s in self.scopes if s != name)

    def fresh(self, now: float | None = None) -> bool:
        """Tilgangsnøkkelen kan brukes en stund til (med to minutters margin)."""
        return bool(self.access_token) and self.expires_at - 120 > (time.time() if now is None else now)

    def apply_token(self, data: dict) -> None:
        """Tar imot svaret fra Strava etter godkjenning eller fornyelse."""
        if not isinstance(data, dict) or not data.get("access_token") or not data.get("refresh_token"):
            raise ValueError("svaret fra Strava manglet nøkler")
        self.access_token = str(data["access_token"])
        self.refresh_token = str(data["refresh_token"])   # kan være byttet ut; den gamle er da ugyldig
        self.expires_at = float(data.get("expires_at") or 0)
        athlete = data.get("athlete")
        if isinstance(athlete, dict) and athlete.get("id"):
            self.athlete_id = int(athlete["id"])
            self.athlete_name = " ".join(str(athlete.get(k) or "") for k in ("firstname", "lastname")).strip()

    def disconnect(self) -> None:
        """Glemmer nøklene, men beholder Client ID og Secret så det er lett å koble til igjen."""
        self.refresh_token = self.access_token = self.athlete_name = self.scope = ""
        self.expires_at, self.athlete_id = 0.0, 0


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Krypterer med Windows sin DPAPI, så bare den innloggede Windows-brukeren på denne PC-en kan lese det."""
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows kunne ikke " + ("kryptere" if protect else "dekryptere") + " nøklene")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


_SECRET = ("client_secret", "refresh_token", "access_token", "expires_at", "athlete_id", "athlete_name", "scope")


def save_account(acc: Account, path: str) -> None:
    secret = json.dumps({k: getattr(acc, k) for k in _SECRET}).encode("utf-8")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"client_id": acc.client_id, "protected": base64.b64encode(_dpapi(secret, True)).decode()}, f)
    os.replace(tmp, path)


def load_account(path: str) -> Account:
    """Tåler at fila mangler, er ødelagt eller kommer fra en annen PC (da må en koble til på nytt)."""
    acc = Account()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        acc.client_id = str(data.get("client_id") or "")
        secret = json.loads(_dpapi(base64.b64decode(data["protected"]), False))
        for k in _SECRET:
            if k in secret:
                setattr(acc, k, type(getattr(acc, k))(secret[k]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return acc


# -------------------------------------------------------- godkjenning i nettleseren

def authorize_url(client_id: str, redirect_uri: str, state: str, base: str = AUTH_URL, force: bool = False) -> str:
    """force viser godkjenningssiden også for en som har godkjent før (trengs for å få en ny tillatelse)."""
    return base + "?" + urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
                                   "approval_prompt": "force" if force else "auto", "scope": SCOPE, "state": state})


def parse_callback(target: str) -> dict | None:
    """Leser adressen nettleseren ble sendt tilbake til. None hvis det er noe annet (f.eks. /favicon.ico)."""
    parts = urlsplit(target)
    if parts.path.rstrip("/") != CALLBACK_PATH:
        return None
    q = parse_qs(parts.query)
    return {k: q[k][0] for k in ("code", "state", "scope", "error") if q.get(k)}


def token_form(acc: Account, code: str | None = None) -> dict:
    """Skjemaet som bytter en kode (første gang) eller fornyelsesnøkkelen mot en tilgangsnøkkel."""
    form = {"client_id": acc.client_id, "client_secret": acc.client_secret}
    if code:
        form.update(grant_type="authorization_code", code=code)
    else:
        form.update(grant_type="refresh_token", refresh_token=acc.refresh_token)
    return form


def callback_response(ok: bool, text: str, status: str = "200 OK") -> bytes:
    """Hele HTTP-svaret nettleseren får når den kommer tilbake fra Strava."""
    color = "#5ee08a" if ok else "#ff5c6c"
    body = ('<!doctype html><html lang="nb"><meta charset="utf-8"><title>MillRunner</title>'
            '<body style="background:#0d0f14;color:#f3f5f9;font-family:Segoe UI,sans-serif;text-align:center;'
            f'padding-top:18vh"><div style="font-size:54px;color:{color}">{"✓" if ok else "!"}</div>'
            f'<h2 style="font-weight:600">{escape(text)}</h2>'
            '<p style="color:#aab2c0">Du kan lukke denne fanen.</p></body></html>').encode("utf-8")
    head = (f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\nConnection: close\r\n\r\n")
    return head.encode("ascii") + body


# -------------------------------------------------------- ruter

@dataclass
class RouteInfo:
    id: str
    name: str
    meters: float
    gain: float
    kind: int = 0
    private: bool = False
    starred: bool = False
    changed: str = ""        # ÅÅÅÅ-MM-DD

    @property
    def on_foot(self) -> bool:
        return self.kind in ON_FOOT

    @property
    def kind_text(self) -> str:
        return KINDS.get(self.kind, "Rute")

    @property
    def date_text(self) -> str:
        y, m, d = (self.changed.split("-") + ["", ""])[:3]
        return f"{d}.{m}.{y}" if y and m and d else ""


def routes_url(athlete_id: int, page: int, base: str = API_URL) -> str:
    return f"{base}/athletes/{athlete_id}/routes?page={page}&per_page={PER_PAGE}"


def gpx_url(route_id: str, base: str = API_URL) -> str:
    return f"{base}/routes/{route_id}/export_gpx"


def parse_routes(data) -> list[RouteInfo]:
    """Rutene fra ett svar. Elementer som ikke ser ut som ruter hoppes over."""
    if not isinstance(data, list):
        raise ValueError("uventet svar fra Strava")
    out = []
    for r in data:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id_str") or r.get("id") or "")     # id er et 64-bits tall; id_str er trygg
        if not rid.isdigit():
            continue
        when = str(r.get("updated_at") or r.get("created_at") or "")[:10]
        if not when and r.get("timestamp"):
            when = time.strftime("%Y-%m-%d", time.gmtime(float(r["timestamp"])))
        try:
            out.append(RouteInfo(rid, str(r.get("name") or "Uten navn").strip(), float(r.get("distance") or 0),
                                 float(r.get("elevation_gain") or 0), int(r.get("type") or 0),
                                 bool(r.get("private")), bool(r.get("starred")), when))
        except (TypeError, ValueError):
            continue
    return out


def sort_routes(routes: list[RouteInfo]) -> list[RouteInfo]:
    """Nyeste først."""
    return sorted(routes, key=lambda r: r.changed, reverse=True)


# -------------------------------------------------------- sende økter

@dataclass
class Upload:
    """Svaret fra Strava om ei fil som er sendt inn. Aktiviteten finnes først når activity_id er satt."""
    id: str = ""
    activity_id: str = ""
    error: str = ""
    status: str = ""

    @property
    def duplicate(self) -> bool:
        return "duplicate" in self.error.lower()

    @property
    def duplicate_of(self) -> str:
        m = re.search(r"duplicate of.*?(?:activity |activities/)(\d+)", self.error, re.I | re.S)
        return m.group(1) if m else ""

    @property
    def activity(self) -> str:
        """Aktiviteten økta ble til, eller den som lå der fra før."""
        return self.activity_id or self.duplicate_of

    @property
    def link(self) -> str:
        return activity_url(self.activity) if self.activity else TRAINING_URL


def upload_url(base: str = API_URL) -> str:
    return f"{base}/uploads"


def upload_status_url(upload_id: str, base: str = API_URL) -> str:
    return f"{base}/uploads/{upload_id}"


def activity_url(activity_id: str) -> str:
    return f"https://www.strava.com/activities/{activity_id}"


def external_id(start: float) -> str:
    """Et navn på opplastingen som er likt hver gang samme økt sendes."""
    return time.strftime("millrunner-%Y%m%d-%H%M%S", time.localtime(start))


def upload_fields(name: str, start: float, virtual: bool) -> dict:
    """Feltene som følger FIT-fila. Ruter sendes som virtuelt løp, siden posisjonene ikke er løpt ute."""
    return {"data_type": "fit", "name": " ".join(name.split()) or "MillRunner-økt", "external_id": external_id(start),
            "sport_type": "VirtualRun" if virtual else "Run", "trainer": "1"}


def multipart(fields: dict, file_name: str, data: bytes) -> tuple[str, bytes]:
    """Skjema med ei fil (multipart/form-data). Returnerer innholdstypen og innholdet."""
    mark = "millrunner" + secrets.token_hex(16)
    out = bytearray()
    for key, value in fields.items():
        out += f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode("ascii")
        out += str(value).encode("utf-8") + b"\r\n"
    out += (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{file_name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode("ascii")
    out += data + f"\r\n--{mark}--\r\n".encode("ascii")
    return f"multipart/form-data; boundary={mark}", bytes(out)


def parse_upload(body: bytes) -> Upload:
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        raise ValueError("uventet svar fra Strava") from None
    return Upload(str(data.get("id_str") or data.get("id") or ""), str(data.get("activity_id") or ""),
                  str(data.get("error") or ""), str(data.get("status") or ""))


def upload_error(error: str) -> str:
    """Stravas forklaring på hvorfor fila ikke ble til en aktivitet."""
    plain = " ".join(re.sub(r"<[^>]*>", "", error).split())
    return f"Strava kunne ikke bruke økta: {plain}" if plain else "Strava kunne ikke bruke økta."


def error_text(status: int, body: bytes = b"", what: str = "hente fra Strava") -> str:
    """Forklarer et mislykket svar på norsk. status 0 betyr at vi ikke fikk kontakt."""
    if status == 0:
        return "Fikk ikke kontakt med Strava. Sjekk nettforbindelsen."
    if status == 401:
        return LOGIN_AGAIN
    if status == 403:
        return "Strava ga ikke tilgang. MillRunner mangler kanskje en tillatelse. Koble til på nytt."
    if status == 404:
        return "Strava fant ikke ruta. Den kan være slettet."
    if status == 429:
        return "Strava tar ikke imot flere forespørsler akkurat nå. Prøv igjen om et kvarter."
    detail = ""
    try:
        data = json.loads(body)
        detail = str(data.get("message") or "")
        fields = [str(e.get("field") or "") for e in data.get("errors") or [] if isinstance(e, dict)]
        if any(f in ("client_id", "client_secret") for f in fields):
            return "Strava godtok ikke Client ID eller Client Secret. Sjekk at de er limt inn riktig."
        if "code" in fields:
            return "Godkjenningen fra Strava var utløpt. Prøv å koble til en gang til."
    except (ValueError, AttributeError, TypeError):
        pass
    return f"Kunne ikke {what} (feil {status}{': ' + detail if detail else ''})."
