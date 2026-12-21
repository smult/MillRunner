"""Ser etter ny versjon på GitHub, laster den ned og bytter ut programmet.

Flyten: check() spør GitHub om siste utgivelse. Er den nyere enn programmet som kjører, lastes fila for denne
typen program (enkeltfil eller mappe) ned til %LOCALAPPDATA%\\MillRunner\\oppdatering og kontrolleres mot størrelsen og
sjekksummen GitHub oppgir. Selve byttet gjøres av den NYE utgaven: den startes fra nedlastingsmappa med
--finish-update, venter til den gamle har avsluttet, legger seg selv på plass og starter programmet igjen.
Går noe galt, blir det gamle programmet stående urørt.

Ingenting her bruker Qt, så alt kan testes uten vindu. Kjøres programmet fra kildekoden (ikke som exe),
er det ingenting å bytte ut, og da spørres det heller ikke.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass

from . import __version__
from . import rename as RN

REPO = "smult/MillRunner"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"     # bare filer herfra lastes ned
PAGE = f"https://github.com/{REPO}/releases/latest"
ONEFILE, FOLDER = "enkeltfil", "mappe"
ASSETS = {ONEFILE: "MillRunner-enkeltfil.exe", FOLDER: "MillRunner.zip"}    # navnene på filene i en utgivelse
# 2.12 og 2.13 (da programmet het T95 Intervall) leter etter disse navnene. build.ps1 lager dem også, så de
# utgavene finner fram til en utgivelse med det nye navnet. Selve byttet gjøres av den nye utgaven (finish).
OLD_ASSETS = {ONEFILE: "T95-enkeltfil.exe", FOLDER: "T95.zip"}
USER_AGENT = "desktop-app-updater"
MAX_BYTES = 500 * 1024 * 1024
MARK, FAILED = "klar.json", "feilet.txt"
ROOT, INNER, EXE = "MillRunner", "_internal", "MillRunner.exe"  # slik mappeutgaven ser ut i pakka

# tilstandene til Updater
IDLE, CHECKING, DOWNLOADING, READY, CURRENT, MANUAL, ERROR, OFF = \
    "idle", "checking", "downloading", "ready", "current", "manual", "error", "off"


class UpdateError(Exception):
    pass


# ---------------------------------------------------------------- versjoner

def parse(text) -> tuple[int, ...] | None:
    """«v2.11.0» -> (2, 11, 0). None for alt som ikke er rene tall med punktum mellom."""
    t = str(text or "").strip()
    if t[:1] in ("v", "V"):
        t = t[1:]
    parts = t.split(".")
    if not 1 <= len(parts) <= 4 or not all(p.isdigit() and len(p) <= 6 for p in parts):
        return None
    return tuple(int(p) for p in parts)


def newer(tag, current) -> bool:
    a, b = parse(tag), parse(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def text(version) -> str:
    v = parse(version)
    return ".".join(str(n) for n in v) if v else str(version)


# ---------------------------------------------------------------- programmet som kjører

@dataclass
class Install:
    kind: str       # ONEFILE eller FOLDER
    exe: str        # exe-fila som kjører
    folder: str     # mappa den ligger i


def install() -> Install | None:
    """Hva slags program som kjører. None når det kjøres fra kildekoden."""
    if not getattr(sys, "frozen", False):
        return None
    exe = os.path.abspath(sys.executable)
    folder = os.path.dirname(exe)
    home = os.path.normcase(os.path.abspath(getattr(sys, "_MEIPASS", "") or ""))
    kind = FOLDER if home == os.path.normcase(os.path.join(folder, INNER)) else ONEFILE
    return Install(kind, exe, folder)


def writable(folder: str) -> bool:
    """Kan vi legge filer i mappa? (Ligger programmet under Program Files, kan vi ikke bytte det ut.)"""
    probe = os.path.join(folder, f".millrunner-skriv-{os.getpid()}")
    try:
        with open(probe, "w"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def clean_env() -> dict:
    """Miljøet til et annet exe-program vi starter: det skal ikke arve noe fra pakkingen av dette."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_") and k != "_MEIPASS2"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


# ---------------------------------------------------------------- utgivelsen

@dataclass
class Release:
    tag: str
    name: str       # navnet på fila
    url: str
    size: int
    sha256: str     # tom når GitHub ikke oppgir den
    page: str = PAGE

    @property
    def version(self) -> str:
        return text(self.tag)


def pick(data, kind: str, current: str = __version__, downloads: str = DOWNLOADS) -> Release | None:
    """Leser svaret fra GitHub. None når utgivelsen ikke er nyere. UpdateError når fila vi trenger mangler."""
    if not isinstance(data, dict):
        raise UpdateError("Uventet svar fra GitHub.")
    tag = data.get("tag_name")
    if parse(tag) is None:
        raise UpdateError("Utgivelsen har ikke noe versjonsnummer.")
    if data.get("draft") or data.get("prerelease") or not newer(tag, current):
        return None
    want = ASSETS[kind]
    for a in data.get("assets") or []:
        if not isinstance(a, dict) or a.get("name") != want:
            continue
        url, size = str(a.get("browser_download_url") or ""), a.get("size")
        if not url.startswith(downloads) or not isinstance(size, int) or not 0 < size <= MAX_BYTES:
            raise UpdateError("Utgivelsen har ei fil vi ikke kan bruke.")
        digest = str(a.get("digest") or "")
        sha = digest[7:].lower() if digest.startswith("sha256:") else ""
        if sha and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
            raise UpdateError("Utgivelsen har en sjekksum vi ikke kan lese.")
        page = str(data.get("html_url") or "")
        return Release(str(tag), want, url, size, sha, page if page.startswith("https://github.com/") else PAGE)
    raise UpdateError(f"Utgivelsen {text(tag)} mangler fila {want}.")


def _open(url: str, timeout: float, accept: str = "*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    return urllib.request.urlopen(req, timeout=timeout)     # noqa: S310 (adressene er faste)


def check(kind: str, current: str = __version__, api: str = API, downloads: str = DOWNLOADS,
          timeout: float = 10.0) -> Release | None:
    """Spør GitHub om siste utgivelse. None når vi alt har den. UpdateError når vi ikke får svar."""
    try:
        with _open(api, timeout, "application/vnd.github+json") as r:
            raw = r.read(2 * 1024 * 1024)
        data = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 404:
            return None                 # ingen utgivelser ennå
        raise UpdateError(f"GitHub svarte {e.code}.") from e
    except (OSError, ValueError) as e:
        raise UpdateError("Fikk ikke kontakt med GitHub.") from e
    return pick(data, kind, current, downloads)


def download(rel: Release, folder: str, progress=None, stop=None, downloads: str = DOWNLOADS,
             timeout: float = 30.0) -> str:
    """Laster ned fila til mappa og kontrollerer størrelse og sjekksum. Returnerer hvor den ligger."""
    if not rel.url.startswith(downloads):
        raise UpdateError("Fila ligger et annet sted enn den skal.")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, rel.name)
    part = path + ".del"
    sha, got = hashlib.sha256(), 0
    try:
        with _open(rel.url, timeout) as r, open(part, "wb") as f:
            while True:
                if stop is not None and stop():
                    raise UpdateError("Avbrutt.")
                block = r.read(256 * 1024)
                if not block:
                    break
                got += len(block)
                if got > rel.size:
                    raise UpdateError("Fila er større enn GitHub oppga.")
                sha.update(block)
                f.write(block)
                if progress:
                    progress(got / rel.size)
        if got != rel.size:
            raise UpdateError("Nedlastingen ble ikke fullført.")
        if rel.sha256 and sha.hexdigest() != rel.sha256:
            raise UpdateError("Fila stemmer ikke med sjekksummen fra GitHub.")
        os.replace(part, path)
    except (OSError, ValueError) as e:
        if isinstance(e, urllib.error.HTTPError):
            e.close()
        _remove(part)
        raise UpdateError("Nedlastingen feilet. Sjekk nettet.") from e
    except UpdateError:
        _remove(part)
        raise
    return path


def unpack(archive: str, folder: str) -> str:
    """Pakker ut mappeutgaven (MillRunner/…) i mappa og returnerer exe-fila. Ingenting får havne utenfor mappa."""
    root = os.path.join(folder, ROOT)
    shutil.rmtree(root, ignore_errors=True)
    try:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                parts = name.split("/")
                if parts[0] != ROOT or name.startswith("/") or ":" in name or ".." in parts:
                    raise UpdateError("Pakka inneholder noe uventet.")
            if sum(i.file_size for i in z.infolist()) > 4 * MAX_BYTES:
                raise UpdateError("Pakka er for stor.")
            z.extractall(folder)
    except (OSError, zipfile.BadZipFile) as e:
        shutil.rmtree(root, ignore_errors=True)
        raise UpdateError("Pakka kunne ikke pakkes ut.") from e
    exe = os.path.join(root, EXE)
    if not os.path.isfile(exe) or not os.path.isdir(os.path.join(root, INNER)):
        shutil.rmtree(root, ignore_errors=True)
        raise UpdateError("Pakka mangler programfilene.")
    return exe


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------- det som ligger klart fra før

def ready(base: str, rel: Release, kind: str) -> str | None:
    """Er akkurat denne utgivelsen alt lastet ned og kontrollert? Returnerer i så fall exe-fila som bytter."""
    try:
        with open(os.path.join(base, MARK), encoding="utf-8") as f:
            d = json.load(f)
        parts = str(d["exe"]).split("/")
        exe = os.path.join(base, *parts)
        ok = d["tag"] == rel.tag and d["kind"] == kind and ".." not in parts and os.path.isfile(exe)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return exe if ok else None


def staging(exe: str, default: str) -> str:
    """Nedlastingsmappa en utgave startet med --finish-update kjører fra: mappa der merket (klar.json) ligger.

    Den som startet oss kan ha en annen nedlastingsmappe enn vår egen (programmet het noe annet før 2.14)."""
    folder = os.path.dirname(os.path.abspath(exe))
    for base in (folder, os.path.dirname(folder)):
        if os.path.isfile(os.path.join(base, MARK)):
            return base
    return default


def stage(rel: Release, kind: str, base: str, progress=None, stop=None, downloads: str = DOWNLOADS) -> str:
    """Laster ned og gjør klar. Returnerer exe-fila som skal startes med --finish-update."""
    clear(base)
    path = download(rel, base, progress, stop, downloads)
    if kind == FOLDER:
        exe = unpack(path, base)
        _remove(path)
    else:
        exe = path
    with open(os.path.join(base, MARK), "w", encoding="utf-8") as f:
        json.dump({"tag": rel.tag, "kind": kind, "exe": os.path.relpath(exe, base).replace("\\", "/")}, f)
    return exe


def clear(base: str) -> None:
    """Tømmer nedlastingsmappa. Det som er i bruk akkurat nå, blir liggende til neste gang."""
    try:
        names = os.listdir(base)
    except OSError:
        return
    for n in names:
        if n == FAILED:
            continue
        p = os.path.join(base, n)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            _remove(p)


def failed_tag(base: str) -> str:
    """Utgivelsen som ikke lot seg installere sist. Den prøver vi ikke på nytt av oss selv."""
    try:
        with open(os.path.join(base, FAILED), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def mark_failed(base: str, tag: str) -> None:
    try:
        os.makedirs(base, exist_ok=True)
        _remove(os.path.join(base, MARK))
        with open(os.path.join(base, FAILED), "w", encoding="utf-8") as f:
            f.write(tag)
    except OSError:
        pass


def staged_tag(base: str) -> str:
    try:
        with open(os.path.join(base, MARK), encoding="utf-8") as f:
            return str(json.load(f)["tag"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


# ---------------------------------------------------------------- byttet

def launch(staged: str, target: str, restart: bool, start=None) -> None:
    """Starter den nye utgaven, som bytter ut target når dette programmet har avsluttet."""
    start = start or subprocess.Popen
    args = [staged, "--finish-update", target, "--old-pid", str(os.getpid())]
    if restart:
        args.append("--restart")
    start(args, cwd=os.path.dirname(staged), env=clean_env(), close_fds=True, creationflags=_detached())


def _detached() -> int:
    return (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) \
        if sys.platform == "win32" else 0


def wait_gone(pid: int, secs: float) -> bool:
    """Venter til prosessen har avsluttet. True når den er borte (eller aldri fantes)."""
    if pid <= 0 or sys.platform != "win32":
        return True
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, int(pid))    # SYNCHRONIZE
    if not h:
        return True
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), int(secs * 1000)) == 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _retry(fn, secs: float) -> None:
    """Filer som nettopp var i bruk kan være låst et øyeblikk til. Prøver til det går, eller tiden er ute."""
    end = time.monotonic() + secs
    while True:
        try:
            fn()
            return
        except OSError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.25)


def finish(target: str, source: str, kind: str, old_pid: int = 0, wait: float = 60.0) -> None:
    """Legger den nye utgaven (source er exe-fila som kjører fra nedlastingsmappa) der target ligger.

    Det gamle programmet blir stående hvis noe går galt (OSError)."""
    wait_gone(old_pid, wait)
    target = os.path.abspath(target)
    folder = os.path.dirname(target)
    new_exe = target + ".ny"
    if kind == ONEFILE:
        try:
            shutil.copy2(source, new_exe)
            _retry(lambda: os.replace(new_exe, target), wait)
        except OSError:
            _remove(new_exe)
            raise
        return
    src = os.path.dirname(os.path.abspath(source))
    inner, new_inner, old_inner = (os.path.join(folder, INNER + s) for s in ("", ".ny", ".gammel"))
    old_exe = target + ".gammel"
    for leftover in (new_inner, old_inner):
        shutil.rmtree(leftover, ignore_errors=True)
    _remove(old_exe)
    try:
        shutil.copytree(os.path.join(src, INNER), new_inner)    # alt det nye ligger klart før noe gammelt røres
        shutil.copy2(source, new_exe)
        _retry(lambda: os.rename(inner, old_inner), wait)
    except OSError:
        shutil.rmtree(new_inner, ignore_errors=True)
        _remove(new_exe)
        raise
    try:
        os.rename(new_inner, inner)
        _retry(lambda: os.replace(target, old_exe), 10.0)
        try:
            os.replace(new_exe, target)
        except OSError:
            os.replace(old_exe, target)
            raise
    except OSError:                                             # tilbake til slik det var
        if os.path.isdir(old_inner):
            if os.path.isdir(inner):
                os.rename(inner, new_inner)                     # det nye ut igjen
            os.rename(old_inner, inner)
        shutil.rmtree(new_inner, ignore_errors=True)
        _remove(new_exe)
        raise
    shutil.rmtree(old_inner, ignore_errors=True)
    _remove(old_exe)
    _add_missing(os.path.join(src, "eksempler"), os.path.join(folder, "eksempler"))


def _add_missing(src: str, dst: str) -> None:
    """Nye eksempeløkter og løyper følger med. De som ligger der fra før (kanskje endret) røres ikke.

    Eksemplene het noe.t95.json før 2.14. Et gammelt eksempel som er helt likt det nye, fjernes."""
    try:
        os.makedirs(dst, exist_ok=True)
        for n in os.listdir(src):
            if os.path.isdir(os.path.join(src, n)):         # undermappa med løyper (eksempler/ruter)
                _add_missing(os.path.join(src, n), os.path.join(dst, n))
                continue
            if os.path.isfile(os.path.join(src, n)) and not os.path.exists(os.path.join(dst, n)):
                shutil.copy2(os.path.join(src, n), os.path.join(dst, n))
            if n.endswith(RN.EXT):
                old = os.path.join(dst, n[:-len(RN.EXT)] + RN.OLD_EXT)
                if os.path.isfile(old) and _same(old, os.path.join(src, n)):
                    _remove(old)
    except OSError:
        pass


def _same(a: str, b: str) -> bool:
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read(1024 * 1024) == fb.read(1024 * 1024)
    except OSError:
        return False


def finish_cli(target: str, old_pid: int, restart: bool, base: str, start=None, tell=None) -> int:
    """Det den nye utgaven gjør når den er startet med --finish-update. Returnerer avslutningskoden."""
    start = start or subprocess.Popen
    inst = install()
    code = 0
    try:
        if inst is None:
            raise OSError("kan bare kjøres som exe")
        finish(target, inst.exe, inst.kind, old_pid)
    except Exception as e:  # noqa: BLE001 (uansett hva som skjer skal det gamle programmet kunne starte igjen)
        code = 1
        mark_failed(base, staged_tag(base))
        (tell or _message)("Oppdateringen kunne ikke fullføres, så programmet er som før.\n\n"
                           f"{type(e).__name__}: {e}\n\nDu kan laste ned den nye versjonen selv fra\n{PAGE}")
    if restart and os.path.isfile(target):
        try:
            start([target], cwd=os.path.dirname(target), env=clean_env(), close_fds=True,
                  creationflags=_detached())
        except OSError:
            code = 1
    return code


def _message(body: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, body, "MillRunner", 0x30)


# ---------------------------------------------------------------- det programmet bruker

class Updater:
    """Sjekker og laster ned i en egen tråd. Programmet leser state og kaller take() når noe er nytt."""

    def __init__(self, base: str, current: str = __version__, inst: Install | None = None,
                 api: str = API, downloads: str = DOWNLOADS):
        self.base, self.current, self.inst = base, current, inst
        self.api, self.downloads = api, downloads
        self.state = IDLE if inst else OFF
        self.release: Release | None = None
        self.staged: str | None = None      # exe-fila som bytter, når state er READY
        self.error = ""
        self.progress = 0.0
        self.manual = False                 # siste sjekk ble bedt om av brukeren
        self.launched = False
        self._thread: threading.Thread | None = None
        self._stop = False
        self._news = False

    @property
    def busy(self) -> bool:
        return self.state in (CHECKING, DOWNLOADING)

    def start(self, manual: bool = False) -> bool:
        """Starter en sjekk. False når det ikke er noe å gjøre (kjører fra kildekoden, eller er alt i gang)."""
        if self.inst is None or self.busy or self.launched:
            return False
        if self.state == READY:             # ligger alt klar: si fra på nytt
            self.manual, self._news = manual, True
            return True
        self.manual, self.error, self.progress, self._stop = manual, "", 0.0, False
        self.state = CHECKING
        self._thread = threading.Thread(target=self._work, name="oppdatering", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop = True

    def join(self, secs: float = 10.0) -> None:
        if self._thread:
            self._thread.join(secs)

    def take(self) -> bool:
        """True én gang hver gang tilstanden har endret seg til noe programmet bør vise."""
        news, self._news = self._news, False
        return news

    def _set(self, state: str, error: str = "") -> None:
        self.error, self.state, self._news = error, state, True

    def _progress(self, part: float) -> None:
        self.progress = part

    def _work(self) -> None:
        inst = self.inst
        try:
            rel = check(inst.kind, self.current, self.api, self.downloads)
            if rel is None:
                self.release = None
                clear(self.base)            # rester etter forrige oppdatering
                _remove(os.path.join(self.base, FAILED))
                self._set(CURRENT)
                return
            self.release = rel
            if not writable(inst.folder) or (failed_tag(self.base) == rel.tag and not self.manual):
                self._set(MANUAL)           # vi kan ikke bytte selv: brukeren må laste ned
                return
            staged = ready(self.base, rel, inst.kind)
            if staged is None:
                self.state = DOWNLOADING
                staged = stage(rel, inst.kind, self.base, self._progress, lambda: self._stop, self.downloads)
            self.staged = staged
            self._set(READY)
        except UpdateError as e:
            self._set(ERROR, str(e))
        except OSError as e:
            self._set(ERROR, f"Kunne ikke lagre oppdateringen: {e}")

    def apply(self, restart: bool, start=None) -> bool:
        """Starter byttet. Programmet må avslutte rett etterpå. False når ingenting ligger klart."""
        if self.state != READY or not self.staged or self.inst is None or self.launched:
            return False
        try:
            launch(self.staged, self.inst.exe, restart, start)
        except OSError as e:
            self._set(ERROR, f"Kunne ikke starte oppdateringen: {e}")
            return False
        self.launched = True
        return True
