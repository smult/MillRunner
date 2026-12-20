"""
Henter gatebilder langs ruta mens den løpes, ett om gangen og litt i forkant, og holder dem i minnet.

Først spørres det (gratis) om det finnes et bilde ved neste punkt i ruta. Finnes det, og det ikke er det samme
bildet som allerede vises, hentes det. Hvert hentet bilde telles mot månedsgrensen i street.Budget.
"""

from __future__ import annotations

import time
from collections import OrderedDict

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from .. import street as S
from .mapview import USER_AGENT

AHEAD = 60.0        # så langt foran løperen sjekkes det om det finnes bilder (meter)
KEEP = 8            # bilder i minnet
RETRY_SECS = 15.0   # så lenge ventes det før et mislykket oppslag prøves igjen
RETRIES = 3
NO_KEY = "Legg inn Google-nøkkelen under Innstillinger for å få gatebilder."
TOO_FAST = "Gatebilder hentes ikke når testmodus går fortere enn ×5."
SPENT = "Månedens grense for gatebilder er nådd."


class StreetFeed(QObject):
    """Gatebildene for ett løp."""
    changed = Signal()

    def __init__(self, key: str, course, budget: S.Budget, step: float = S.STEP, parent=None, blocked: str = ""):
        super().__init__(parent)
        self.key, self.course, self.budget = key, course, budget
        self.step = float(step)
        self.stops = S.stops(course.total, self.step)
        self.size: tuple[int, int] | None = None    # settes av visningen når den vet hvor stort feltet er
        self.blocked = blocked or ("" if key else NO_KEY)   # hvorfor det ikke hentes bilder (tomt: alt i orden)
        self.meta: dict[int, S.Pano | None] = {}    # punkt i ruta → stedet det finnes bilde fra, eller None
        self.images: OrderedDict[str, QImage] = OrderedDict()
        self.dead: set[str] = set()                 # steder Google likevel ikke hadde bilde fra
        self.fetched = 0                            # bilder hentet i dette løpet
        self._meta_pending: set[int] = set()
        self._image_pending: set[str] = set()
        self._tries: dict = {}                      # (hva, hvilken) → (antall forsøk, når sist)
        self.nam = QNetworkAccessManager(self)

    # ------------------------------------------------------------ hva visningen spør om
    def index(self, d: float) -> int:
        """Punktet i ruta som ligger nærmest d meter fra start."""
        if not self.stops:
            return -1
        return min(len(self.stops) - 1, max(0, int(d / self.step + 0.5)))

    def update(self, d: float) -> None:
        """Sørger for at bildet der løperen er, og det neste, er hentet eller på vei."""
        if self.blocked or not self.stops or self.size is None:
            return
        i = self.index(d)
        last = min(len(self.stops) - 1, i + max(1, round(AHEAD / self.step)))
        for n in range(i, last + 1):
            if n not in self.meta and n not in self._meta_pending and self._may_try(("meta", n)):
                self._ask_meta(n)
        wanted = []
        for n in range(i, last + 1):                # bildet nå, og det første som er et annet
            if n not in self.meta:
                break
            pano = self.meta[n]
            if pano and pano.id not in wanted:
                wanted.append(pano.id)
                self._want_image(n, pano)
            if len(wanted) == 2:
                break

    def picture(self, d: float) -> tuple[QImage | None, S.Pano | None]:
        """Bildet som hører til der løperen er. Mens et nytt bilde lastes, vises det forrige."""
        i = self.index(d)
        for n in range(i, max(-1, i - 3), -1):
            if n not in self.meta:
                continue
            pano = self.meta[n]
            if pano is None:
                if n == i:
                    break       # her finnes det ikke noe bilde: da skal kartet vises
                continue
            img = self.images.get(pano.id)
            if img is not None:
                return img, pano
        return None, None

    def waiting(self, d: float) -> bool:
        """Sant mens det ennå ikke er avklart om det finnes et bilde der løperen er."""
        i = self.index(d)
        if self.blocked or i < 0:
            return False
        if i not in self.meta:
            return True
        pano = self.meta[i]
        return bool(pano) and pano.id not in self.images and pano.id not in self.dead

    # ------------------------------------------------------------ henting
    def _may_try(self, what: tuple) -> bool:
        count, when = self._tries.get(what, (0, 0.0))
        return count == 0 or (count < RETRIES and time.monotonic() - when >= RETRY_SECS)

    def _tried(self, what: tuple) -> bool:
        """Noterer et mislykket forsøk. True når det er verdt å prøve igjen senere."""
        count = self._tries.get(what, (0, 0.0))[0] + 1
        self._tries[what] = (count, time.monotonic())
        return count < RETRIES

    def _fetch(self, url: str, done) -> None:
        """Henter adressen og kaller done(http-status, innhold). Status 0 betyr at nettet sviktet."""
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(12000)
        reply = self.nam.get(req)

        def finished(r: QNetworkReply = reply) -> None:
            status = r.attribute(QNetworkRequest.HttpStatusCodeAttribute)
            body = bytes(r.readAll())
            r.deleteLater()
            done(int(status) if status else 0, body)

        reply.finished.connect(finished)

    def _block(self, text: str) -> None:
        self.blocked = text
        self.changed.emit()

    def _ask_meta(self, n: int) -> None:
        pos = self.course.position(self.stops[n])
        if not pos:
            self.meta[n] = None
            return
        self._meta_pending.add(n)
        self._fetch(S.meta_url(self.key, pos[0], pos[1]), lambda status, body, n=n: self._meta_done(n, status, body))

    def _meta_done(self, n: int, http: int, body: bytes) -> None:
        self._meta_pending.discard(n)
        status, pano, message = S.parse_meta(body)
        if status == S.OK:
            self.meta[n] = pano
        elif status in (S.DENIED, S.QUOTA):
            self._block(S.status_text(status) + (f" ({message})" if message else ""))
            return
        elif status == S.FAILED or status == "UNKNOWN_ERROR":
            if not self._tried(("meta", n)):
                self.meta[n] = None     # gir opp dette punktet
        else:                           # ZERO_RESULTS og liknende: ikke noe bilde her
            self.meta[n] = None
        self.changed.emit()

    def _want_image(self, n: int, pano: S.Pano) -> None:
        if pano.id in self.images:
            self.images.move_to_end(pano.id)
            return
        if pano.id in self._image_pending or pano.id in self.dead or not self._may_try(("image", pano.id)):
            return
        if not self.budget.take():
            self._block(SPENT)
            return
        self.fetched += 1
        self._image_pending.add(pano.id)
        heading = self.course.heading(self.stops[n], 30.0) or 0.0
        self._fetch(S.image_url(self.key, pano.id, heading, self.size),
                    lambda status, body, pano=pano: self._image_done(pano, status, body))

    def _image_done(self, pano: S.Pano, http: int, body: bytes) -> None:
        self._image_pending.discard(pano.id)
        img = QImage()
        if http == 200 and img.loadFromData(body):
            self.images[pano.id] = img
            while len(self.images) > KEEP:
                self.images.popitem(last=False)
        elif http == 403:
            self._block(S.status_text(S.DENIED))
            return
        elif http == 429:
            self._block(S.status_text(S.QUOTA))
            return
        elif http in (400, 404) or not self._tried(("image", pano.id)):
            self.dead.add(pano.id)
            for n, known in list(self.meta.items()):    # disse punktene har likevel ikke noe bilde
                if known and known.id == pano.id:
                    self.meta[n] = None
        self.changed.emit()


def check_key(key: str, done, parent: QObject) -> StreetFeed:
    """Prøver nøkkelen med ett gratis oppslag og kaller done(ok, tekst). Stedet er Karl Johans gate i Oslo."""

    class _Spot:
        total = 1.0

        @staticmethod
        def position(_d):
            return 59.9133, 10.7389

    feed = StreetFeed(key, _Spot(), S.Budget(""), parent=parent)

    def answer(http: int, body: bytes) -> None:
        status, _pano, message = S.parse_meta(body)
        if status in (S.OK, S.NONE):
            done(True, "Nøkkelen virker.")
        elif http == 0 and status == S.FAILED:
            done(False, "Fikk ikke kontakt med Google. Sjekk nettet og prøv igjen.")
        else:
            done(False, S.status_text(status) + (f" Google sier: {message}" if message else ""))

    feed._fetch(S.meta_url(key, 59.9133, 10.7389), answer)
    return feed
