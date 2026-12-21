"""Siden «Rute»: åpne GPX eller tegn ei løype i kartet, se høydeprofilen, og la mølla følge bakkene."""

from __future__ import annotations

import json
import os
import time
from urllib.parse import quote

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import examples as EX
from .. import ghost as G
from .. import live as L
from .. import route as R
from .. import routing as RT
from .. import units as U
from ..route import Profile, Route, RouteRun
from ..workout import fmt_time
from . import theme as T
from .elevation import ElevationChart
from .mapview import SOURCES, USER_AGENT, MapView
from .streetview import NO_KEY
from .theme import Icon
from .widgets import Button, Card, Segmented, SpeedStepper, Stat, Stepper, fmt_num, label, unit_button

FILTER_GPX = "GPX-løype (*.gpx);;Alle filer (*.*)"
SCALES = [("50 %", 0.5), ("75 %", 0.75), ("100 %", 1.0)]
FAR = 150.0     # si fra når nærmeste vei eller sti lå lenger enn dette fra klikket (m)
GUTTER = 14     # plass til rullefeltet ved siden av kortene til høyre


class ElevationFetcher(QObject):
    """
    Henter høyde for punkter: Kartverket først (nøyaktig, bare Norge), ellers Open-Meteo (hele verden, grovere).
    Svaret kommer til done(høyder eller None, kilde eller feilmelding).
    """
    PROVIDERS = (("Kartverket", 50), ("Open-Meteo", 100))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.job = 0

    def cancel(self) -> None:
        self.job += 1

    def fetch(self, points: list[tuple], done) -> None:
        self.job += 1
        self._batch(self.job, [(p[0], p[1]) for p in points], done, 0, [])

    def _url(self, provider: int, pts: list[tuple]) -> str:
        if provider == 0:
            body = "[" + ",".join(f"[{lon:.6f},{lat:.6f}]" for lat, lon in pts) + "]"
            return "https://ws.geonorge.no/hoydedata/v1/punkt?koordsys=4258&punkter=" + quote(body)
        return ("https://api.open-meteo.com/v1/elevation?latitude=" + ",".join(f"{lat:.6f}" for lat, _ in pts)
                + "&longitude=" + ",".join(f"{lon:.6f}" for _, lon in pts))

    def _batch(self, job: int, pts: list[tuple], done, provider: int, out: list) -> None:
        size = self.PROVIDERS[provider][1]
        req = QNetworkRequest(QUrl.fromEncoded(self._url(provider, pts[len(out):len(out) + size]).encode()))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(15000)
        reply = self.nam.get(req)
        reply.finished.connect(lambda: self._reply(reply, job, pts, done, provider, out))

    def _reply(self, reply: QNetworkReply, job: int, pts: list[tuple], done, provider: int, out: list) -> None:
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        raw = bytes(reply.readAll()) if ok else b""
        reply.deleteLater()
        if job != self.job:   # det er bedt om noe nytt i mellomtiden
            return
        got: list | None = None
        try:
            data = json.loads(raw)
            got = [p["z"] for p in data["punkter"]] if provider == 0 else list(data["elevation"])
            if any(v is None for v in got):
                got = None
        except (ValueError, KeyError, TypeError):
            got = None
        if got is None:
            if provider + 1 < len(self.PROVIDERS):   # prøv neste kilde fra start
                self._batch(job, pts, done, provider + 1, [])
            else:
                done(None, "Fikk ikke hentet høyder. Sjekk nettforbindelsen.")
            return
        out = out + [float(v) for v in got]
        if len(out) >= len(pts):
            done(out[:len(pts)], self.PROVIDERS[provider][0])
        else:
            self._batch(job, pts, done, provider, out)


class RouteFinder(QObject):
    """
    Finner vei eller sti til fots mellom to punkter. Den første tjenesten spørres først. Svarer den ikke, eller
    finner den ingen vei, prøves den neste. Svaret kommer til done(punkter eller None, tjeneste eller feilmelding).
    Det går én forespørsel om gangen, og høyst én i sekundet til hver tjeneste (det er det de ber om).
    """
    GAP_MS = 1000
    TIMEOUT_MS = {RT.OSRM: 12000, RT.BROUTER: 25000}   # BRouter regner lenger, og er bare reserve
    REST = 300.0      # en tjeneste som ikke svarer hoppes over så mange sekunder

    def __init__(self, parent=None, services: tuple = RT.SERVICES):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.services = tuple(services)
        self.gap_ms = self.GAP_MS
        self.job = 0
        self.busy = False
        self._last: dict[int, float] = {}    # når hver tjeneste sist ble spurt
        self._down: dict[int, float] = {}    # tjenester som hviler, og til når

    def cancel(self) -> None:
        self.job += 1
        self.busy = False

    def warm(self) -> None:
        """Kobler til på forhånd, så det første punktet ikke må vente på at forbindelsen settes opp."""
        url = QUrl(self.services[0][2])
        if url.scheme() == "https" and time.monotonic() >= self._down.get(0, 0.0):
            self.nam.connectToHostEncrypted(url.host(), url.port(443))

    def find(self, a: tuple, b: tuple, done) -> None:
        self.job += 1
        self.busy = True
        now = time.monotonic()
        every = list(range(len(self.services)))
        order = [n for n in every if now >= self._down.get(n, 0.0)] or every
        self._ask(self.job, a, b, done, order, False)

    def _ask(self, job: int, a: tuple, b: tuple, done, order: list, answered: bool) -> None:
        if job != self.job:
            return
        n = order[0]
        wait = self.gap_ms - (time.monotonic() - self._last[n]) * 1000 if n in self._last else 0
        if wait > 0:
            QTimer.singleShot(int(wait) + 1, self, lambda: self._ask(job, a, b, done, order, answered))
            return
        self._last[n] = time.monotonic()
        _, kind, base = self.services[n]
        req = QNetworkRequest(QUrl.fromEncoded(RT.url(kind, base, a, b).encode()))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(self.TIMEOUT_MS[kind])
        reply = self.nam.get(req)
        reply.finished.connect(lambda: self._reply(reply, job, a, b, done, order, answered))

    def _reply(self, reply: QNetworkReply, job: int, a: tuple, b: tuple, done, order: list, answered: bool) -> None:
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        raw = bytes(reply.readAll())
        reply.deleteLater()
        if job != self.job:   # avbrutt, eller det er bedt om noe nytt
            return
        n = order[0]
        name, kind, _ = self.services[n]
        points = None
        if status == 200:
            try:
                points = RT.parse(kind, raw)
            except ValueError:
                points = None
        if points:
            self.busy = False
            done(points, name)
            return
        if status is None or status >= 500 or status == 429:
            self._down[n] = time.monotonic() + self.REST    # nede eller overbelastet: la den være i fred en stund
        else:
            answered = True                                 # tjenesten svarte, men fant ingen vei
        if len(order) > 1:
            self._ask(job, a, b, done, order[1:], answered)
            return
        self.busy = False
        done(None, "Fant ingen vei eller sti hit." if answered else "Fikk ikke kontakt med rutetjenesten.")


class RoutePage(QWidget):
    def __init__(self, app, data_dir: str, cache_dir: str):
        super().__init__()
        self.app = app
        self.data_dir = data_dir
        self.strava_dir = os.path.join(data_dir, "strava")     # ruter hentet fra Strava
        self.race_dir = os.path.join(data_dir, "kjente-lop")   # løypene til kjente løp som er åpnet herfra
        self.strava = None                # opprettes første gang dialogen åpnes
        s = app.settings
        self.route = Route("", [])
        self.prof = Profile()
        self.vertices: list[tuple] = []   # klikkede punkter når ruta er tegnet
        self.legs: list = []              # strekningen fra punkt n til n+1. None mens det letes etter vei
        self.leg_snap: list[bool] = []    # om strekningen skal følge vei og sti
        self.snap = bool(s.get("route_snap", True))
        self.finding: int | None = None   # strekningen rutetjenesten jobber med nå
        self.fetching = False             # høyder er på vei
        self.drawn = False                # tegnet i kartet (ikke lest fra GPX)
        self.path: str | None = None
        self.source = ""                  # hvor høydene kom fra
        self.loading = False
        self.known: dict = {}             # høyder vi har hentet, per punkt
        self.fetcher = ElevationFetcher(self)
        self.finder = RouteFinder(self, RT.services(s.get("route_osrm_url")))
        self.fetch_timer = QTimer(self)
        self.fetch_timer.setSingleShot(True)
        self.fetch_timer.setInterval(600)
        self.fetch_timer.timeout.connect(self._fetch)
        self.history_timer = QTimer(self)       # tidligere løp slås opp når ruta har stått i ro litt
        self.history_timer.setSingleShot(True)
        self.history_timer.setInterval(350)
        self.history_timer.timeout.connect(self.show_history)

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 14, 24 - GUTTER, 14)
        v.setSpacing(12)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, GUTTER, 0)
        head.setSpacing(6)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.ed_name = QLineEdit()
        self.ed_name.setProperty("role", "title")
        self.ed_name.setPlaceholderText("Navn på ruta")
        self.ed_name.setMaximumWidth(620)
        self.ed_name.textChanged.connect(self._name_changed)
        self.lbl_file = label("Ingen rute ennå", "caption")
        self.lbl_file.setContentsMargins(10, 0, 0, 0)
        names.addWidget(self.ed_name)
        names.addWidget(self.lbl_file)
        head.addLayout(names, 10)
        head.addStretch(1)
        for text, glyph, tip, cmd in (("Kjente løp", Icon.FLAG, "Løp løypa til et kjent maraton eller halvmaraton",
                                       self.race_dialog),
                                      ("Hent fra Strava", Icon.DOWNLOAD, "Hent ei av rutene dine fra Strava",
                                       self.strava_dialog),
                                      ("Åpne GPX", Icon.OPEN, "Åpne ei løype fra en GPX-fil", self.open_dialog),
                                      ("Lagre GPX", Icon.SAVE, "Lagre ruta som GPX-fil", self.save_dialog)):
            b = Button(text, glyph, tip=tip)
            b.clicked.connect(lambda _=False, c=cmd: c())
            head.addWidget(b, 0, Qt.AlignTop)
        v.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(14)
        body.addLayout(left, 1)

        # ---- kart
        self.map = MapView(os.path.join(cache_dir, "kart"), s.get("map_source", "topo"), s.get("map_view"))
        self.map.clicked.connect(self._map_clicked)
        self.map.view_changed.connect(lambda: s.__setitem__("map_view", self.map.view()))
        self.seg_source = Segmented([(SOURCES[k][0], k) for k in SOURCES], self.map.source, height=30, parent=self.map)
        self.seg_source.move(12, 12)
        self.seg_source.resize(self.seg_source.sizeHint())
        self.seg_source.changed.connect(self._source_changed)
        left.addWidget(self.map, 6)

        # ---- høydeprofil
        prof = Card(pad=16, spacing=6)
        stats = QHBoxLayout()
        stats.setSpacing(26)
        self.stat_dist = Stat(Icon.RULER, "Distanse", T.GREEN)
        self.stat_up = Stat(Icon.UP, "Stigning", T.UP)
        self.stat_top = Stat(Icon.FLAG, "Høyeste punkt", T.ACCENT)
        self.stat_time = Stat(Icon.STOPWATCH, "Tid", T.ACCENT2)
        for st in (self.stat_dist, self.stat_up, self.stat_top, self.stat_time):
            stats.addWidget(st)
        stats.addStretch(1)
        prof.box.addLayout(stats)
        self.chart = ElevationChart()
        self.chart.hovered.connect(self.map.set_hover)
        prof.box.addWidget(self.chart, 1)
        left.addWidget(prof, 4)

        # ---- til høyre: kortene kan rulles når vinduet er for lavt til alle
        side = QWidget()
        right = QVBoxLayout(side)
        right.setContentsMargins(0, 0, GUTTER, 0)
        right.setSpacing(14)
        scroll = QScrollArea()
        scroll.setWidget(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(326 + GUTTER)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        scroll.viewport().setAutoFillBackground(False)
        side.setAutoFillBackground(False)
        body.addWidget(scroll)
        mill = Card(pad=18, spacing=10)
        mill.setFixedWidth(326)
        mill.box.addWidget(label("På mølla", "subtitle"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.st_speed = SpeedStepper(s.get("route_speed", 8), step=0.5, lo=1, hi=25)
        self.btn_unit = unit_button(app)
        self.st_max = Stepper(fmt_num(s.get("route_max", 12)), step=1, lo=1, hi=25, width=58)
        self.st_max.setToolTip("Brattere bakker enn dette kjøres med denne stigningen")
        scale = s.get("route_scale", 1.0)
        self.seg_scale = Segmented(SCALES, scale if scale in (0.5, 0.75, 1.0) else 1.0)
        self.seg_scale.setToolTip("Hvor mye av den virkelige stigningen mølla skal ta")
        self.lbl_speed = label(U.word(), "label")
        head = QHBoxLayout()            # enheten står ved ledeteksten: «min/km» får ikke plass etter feltet
        head.setSpacing(2)
        head.addWidget(self.lbl_speed)
        head.addWidget(self.btn_unit)
        head.addStretch(1)
        grid.addLayout(head, 0, 0)
        grid.addWidget(self.st_speed, 0, 1, Qt.AlignLeft)
        grid.addWidget(label("Maks stigning", "label"), 1, 0)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.st_max)
        row.addWidget(label("%", "label"))
        row.addStretch(1)
        grid.addLayout(row, 1, 1)
        grid.addWidget(label("Bakker", "label"), 2, 0)
        grid.addWidget(self.seg_scale, 2, 1)
        mill.box.addLayout(grid)
        self.lbl_plan = label("", "caption", wrap=True)
        mill.box.addWidget(self.lbl_plan)
        self.st_speed.changed.connect(self._run_settings_changed)
        self.st_max.changed.connect(self._run_settings_changed)
        self.seg_scale.changed.connect(self._run_settings_changed)
        right.addWidget(mill)

        show = Card(pad=18, spacing=10)
        show.setFixedWidth(326)
        show.box.addWidget(label("Under løpet", "subtitle"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.seg_view = Segmented([("Overlay", "overlay"), ("Fullskjerm", "full")], s.get("route_view", "overlay"))
        self.seg_view.setToolTip("Overlay: en liten stripe øverst, oppå det du ellers ser på.\n"
                                 "Fullskjerm: kartet med hvor du er, alle tallene, høydeprofilen og ghost.")
        self.seg_ghost = Segmented([("Av", G.OFF), ("Forrige", G.LAST), ("Beste", G.BEST)], s.get("ghost", G.LAST))
        self.seg_ghost.setToolTip("Løp mot et tidligere løp av samme rute, og se hvor langt foran eller bak du er")
        grid.addWidget(label("Visning", "label"), 0, 0)
        grid.addWidget(self.seg_view, 0, 1)
        grid.addWidget(label("Ghost", "label"), 1, 0)
        grid.addWidget(self.seg_ghost, 1, 1)
        self.seg_street = Segmented([("Av", False), ("På", True)], bool(s.get("street")))
        self.seg_street.setToolTip("Gatebilder fra Google Street View der du er i ruta. Vises i fullskjerm,\n"
                                   "og krever din egen Google-nøkkel (se Innstillinger).")
        # hvem sin ghost: din egen, eller en annen løpers. Da kan den som er tregest få et forsprang
        self.lbl_rival = label("Mot", "label")
        self.btn_rival = Button("Meg selv", Icon.CHEVRON, tip="Løp mot dine egne løp, eller mot en annen løpers "
                                                              "løp av samme rute", height=32)
        self.btn_rival.clicked.connect(lambda: self._rival_menu())
        lead = float(s.get("ghost_lead") or 0)
        self.lbl_lead = label("Forsprang", "label")
        self.row_lead = QWidget()
        row = QHBoxLayout(self.row_lead)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.st_lead = Stepper(fmt_num(abs(lead)), step=50, lo=0, hi=5000, width=58)
        self.st_lead.setToolTip("Hvor mange meter forsprang den ene får på den andre")
        row.addWidget(self.st_lead)
        row.addWidget(label("m", "label"))
        row.addStretch(1)
        self.lbl_lead_to = label("Til", "label")
        self.seg_lead_to = Segmented([("Meg", 1), ("Ghosten", -1)], -1 if lead < 0 else 1)
        self.seg_lead_to.setToolTip("Hvem som får forspranget. Ghosten starter så langt bak deg, eller foran deg")
        self.seg_kid = Segmented([("Av", False), ("På", True)], bool(s.get("kid_view")))
        self.seg_kid.setToolTip("Barnevisning i fullskjerm: større figur, færre tall og medaljen du ligger an til")
        grid.addWidget(self.lbl_rival, 2, 0)
        grid.addWidget(self.btn_rival, 2, 1, Qt.AlignLeft)
        grid.addWidget(self.lbl_lead, 3, 0)
        grid.addWidget(self.row_lead, 3, 1)
        grid.addWidget(self.lbl_lead_to, 4, 0)
        grid.addWidget(self.seg_lead_to, 4, 1)
        grid.addWidget(label("Gatebilde", "label"), 5, 0)
        grid.addWidget(self.seg_street, 5, 1)
        grid.addWidget(label("Barnevisning", "label"), 6, 0)
        grid.addWidget(self.seg_kid, 6, 1)
        show.box.addLayout(grid)
        self.lbl_ghost = label("", "caption", wrap=True)
        show.box.addWidget(self.lbl_ghost)
        self.lbl_street = label("", "caption", wrap=True)
        show.box.addWidget(self.lbl_street)
        self.seg_view.changed.connect(self._run_settings_changed)
        self.seg_ghost.changed.connect(self._run_settings_changed)
        self.seg_street.changed.connect(self._street_changed)
        self.st_lead.changed.connect(self._run_settings_changed)
        self.seg_lead_to.changed.connect(self._run_settings_changed)
        self.seg_kid.changed.connect(self._run_settings_changed)
        self.show_street()
        self.show_rival()
        right.addWidget(show)

        make = Card(pad=18, spacing=10)
        make.setFixedWidth(326)
        make.box.addWidget(label("Tegn rute", "subtitle"))
        self.btn_draw = Button("Tegn i kartet", Icon.EDIT, "tonal", height=36)
        self.btn_draw.clicked.connect(lambda: self.set_draw(not self.map.draw_mode))
        make.box.addWidget(self.btn_draw)
        self.seg_snap = Segmented([("Følg vei og sti", True), ("Rett linje", False)], self.snap)
        self.seg_snap.setToolTip("Hvordan ruta går fra forrige punkt til det neste du klikker")
        self.seg_snap.changed.connect(self._snap_changed)
        make.box.addWidget(self.seg_snap)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_undo = Button("Angre punkt", Icon.UNDO, tip="Fjern det siste punktet (Ctrl+Z)")
        self.btn_undo.clicked.connect(lambda: self.undo())
        self.btn_clear = Button("Tøm", tip="Fjern hele ruta")
        self.btn_clear.clicked.connect(lambda: self.clear())
        row.addWidget(self.btn_undo, 1)
        row.addWidget(self.btn_clear)
        make.box.addLayout(row)
        self.lbl_src = label("", "caption", wrap=True)
        make.box.addWidget(self.lbl_src)
        right.addWidget(make)
        tip = label("Nedoverbakker kjøres som 0 %. Farten settes ved start, og du kan justere den på mølla underveis. "
                    "Programmet regner hvor langt du har kommet ut fra farten mølla faktisk holder.",
                    "caption", wrap=True)
        tip.setContentsMargins(4, 0, 4, 0)
        tip.setFixedWidth(326)
        right.addWidget(tip)
        right.addStretch(1)

        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.undo, context=Qt.WidgetWithChildrenShortcut)
        last = s.get("last_route")
        if last and os.path.exists(last):
            self.open_file(last, quiet=True)
        self.refresh()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.map.setFocus()   # ellers havner markøren i navnefeltet

    # ------------------------------------------------------------ innstillinger for kjøring
    def speed(self) -> float | None:
        v = self.st_speed.speed()
        return v if v is not None and 0.5 <= v <= 25 else None

    def max_incline(self) -> float:
        v = self.st_max.number()
        return v if v is not None and 0 < v <= 40 else 12.0

    def _run_settings_changed(self, *_) -> None:
        if self.loading:
            return
        s = self.app.settings
        if self.speed():
            s["route_speed"] = self.speed()
        s["route_max"] = self.max_incline()
        s["route_scale"] = self.seg_scale.value()
        s["route_view"] = self.seg_view.value()
        s["ghost"] = self.seg_ghost.value()
        s["kid_view"] = bool(self.seg_kid.value())
        lead = self.st_lead.number()
        if lead is not None and 0 <= lead <= 5000:
            s["ghost_lead"] = lead * self.seg_lead_to.value()
        self.app.save_settings()
        self.show_street()
        self.refresh()

    def load_run_settings(self) -> None:
        """Viser farten og valgene på nytt etter at de er byttet ut (en annen løper er valgt)."""
        s = self.app.settings
        self.loading = True
        try:
            self.st_speed.set_speed(float(s["route_speed"]))
            self.st_max.setText(fmt_num(s["route_max"]))
            self.seg_scale.set_value(s["route_scale"] if s["route_scale"] in (0.5, 0.75, 1.0) else 1.0)
            self.seg_ghost.set_value(s["ghost"])
            self.seg_kid.set_value(bool(s.get("kid_view")))
            lead = float(s.get("ghost_lead") or 0)
            self.st_lead.setText(fmt_num(abs(lead)))
            self.seg_lead_to.set_value(-1 if lead < 0 else 1)
        finally:
            self.loading = False
        self.show_rival()
        self.refresh()
        self.show_history()

    # ------------------------------------------------------------ hvem sin ghost
    def show_rival(self) -> None:
        """Viser hvem det løpes mot. Valget finnes bare når det er flere løpere."""
        app = self.app
        rival = app.rival()
        many = len(app.profiles) > 1
        self.btn_rival.set_content(rival.name if rival else "Meg selv", Icon.CHEVRON, "standard")
        for w in (self.lbl_rival, self.btn_rival):
            w.setVisible(many)
        for w in (self.lbl_lead, self.row_lead, self.lbl_lead_to, self.seg_lead_to):
            w.setVisible(many and rival is not None)

    def set_rival(self, pid: str) -> None:
        """Velger hvem sin ghost det løpes mot: en annen løper, eller tom tekst for ens egne løp."""
        self.app.settings["ghost_of"] = pid
        self.app.save_settings()
        self.show_rival()
        self.show_history()

    def _rival_menu(self) -> None:
        app = self.app
        menu = QMenu(self)
        now = app.rival()
        for p in [None] + [p for p in app.profiles if p is not app.profile]:
            a = QAction(p.name if p else "Meg selv", menu, checkable=True)
            a.setChecked(p is now)
            a.triggered.connect(lambda _=False, p=p: self.set_rival(p.id if p else ""))
            menu.addAction(a)
        menu.exec(self.btn_rival.mapToGlobal(QPoint(0, self.btn_rival.height() + 4)))

    def _street_changed(self, on) -> None:
        if self.loading:
            return
        self.app.settings["street"] = bool(on)
        self.app.save_settings()
        self.show_street()
        if on and not self.app.google_key:
            self.app.toast(NO_KEY, "warn")

    def show_street(self) -> None:
        """Sier fra når gatebilder er valgt, men noe mangler for at de skal komme."""
        s = self.app.settings
        text = ""
        if s.get("street"):
            if not self.app.google_key:
                text = NO_KEY
            elif s.get("route_view") != "full":
                text = "Gatebildene vises i fullskjerm."
        self.lbl_street.setText(text)
        self.lbl_street.setVisible(bool(text))

    def _source_changed(self, source: str) -> None:
        self.map.set_source(source)
        self.app.settings["map_source"] = source
        self.app.save_settings()

    def _name_changed(self) -> None:
        if not self.loading:
            self.route.name = self.ed_name.text().strip()
            if self.drawn:
                self._autosave()

    # ------------------------------------------------------------ plan og visning
    def plan(self) -> list:
        """Bitene mølla skal kjøre, eller tom liste hvis ruta ikke er klar."""
        if not self.prof.total or not self.speed():
            return []
        return R.plan(self.route, self.speed(), self.max_incline(), self.seg_scale.value(), prof=self.prof)

    def run_info(self) -> RouteRun:
        return RouteRun.of(self.route, self.prof)

    def refresh(self, fit: bool = False) -> None:
        self.prof = self.route.profile()
        st = self.route.stats(self.prof)
        plan = self.plan()
        has = len(self.route.points) > 1
        self.stat_dist.set(f"{st.meters / 1000:.2f} km".replace(".", ",") if has else "–")
        self.stat_up.set(f"{st.ascent:.0f} m" if self.prof.total else "–")
        self.stat_top.set(f"{st.highest:.0f} moh." if self.prof.total else "–")
        secs = st.meters / (self.speed() / 3.6) if has and self.speed() else 0
        self.stat_time.set(fmt_time(secs) if secs else "–")
        waiting = has and not self.prof.total
        self.chart.set_data(self.prof, plan, "Henter høyder …" if waiting else "")
        self.map.set_route(self.route if has else None, fit)
        self.map.set_vertices(self.vertices)
        self.map.set_pending(self.vertices[self.legs.index(None):] if None in self.legs else [])
        self.loading = True
        if self.ed_name.text().strip() != self.route.name:
            self.ed_name.setText(self.route.name)
        self.loading = False
        if not has:
            self.lbl_file.setText("Ingen rute ennå. Hent fra Strava, åpne en GPX-fil eller tegn i kartet.")
        else:
            kind = ("Tegnet i kartet" if self.drawn else "Hentet fra Strava" if self._from_strava(self.path)
                    else os.path.basename(self.path or ""))
            self.lbl_file.setText(kind + (f"  ·  høyder fra {self.source}" if self.source and self.prof.total else ""))
        if plan:
            top = max(s.incline or 0 for s in plan)
            self.lbl_plan.setText(f"Mølla endrer stigning {len(plan) - 1} ganger, opptil {fmt_num(top)} %. "
                                  f"Bratteste bakke i terrenget er {st.steepest:.0f} %.")
        else:
            self.lbl_plan.setText("Feltene gjelder neste gang du starter ruta.")
        self.btn_undo.setEnabled(self.map.draw_mode and bool(self.vertices))
        self.btn_clear.setEnabled(has or bool(self.vertices))
        how = ("Ruta følger vei og sti mellom punktene (kartdata " + RT.CREDIT + ")" if self.snap
               else "Ruta går i rett linje mellom punktene")
        self.lbl_src.setText(f"Klikk punkt for punkt. {how}. Høyden hentes fra Kartverket (Norge) eller Open-Meteo.")
        self.history_timer.start()
        self.app.route_changed()

    def show_history(self) -> None:
        """Sier hvilke tidligere løp av denne ruta som finnes å måle seg mot."""
        if not self.prof.total:
            self.lbl_ghost.setText("Hvert løp av ei rute huskes, så neste løp kan måles mot det.")
            return
        sim = bool(self.app.settings.get("simulate"))
        rival = self.app.rival()
        folder = os.path.join(self.app.lop_dir(), rival.id) if rival else self.app.ghost_dir()
        runs = [r for r in G.find(folder, self.route).runs if sim or not r.sim]
        last, best = G.pick(runs, G.LAST, sim), G.pick(runs, G.BEST, sim)
        if not last:
            self.lbl_ghost.setText(f"{rival.name} har ikke løpt denne ruta ennå, så det blir ingen ghost."
                                   if rival else
                                   "Ingen tidligere løp av denne ruta. Det første løpet blir ghost neste gang.")
            return

        def result(r: G.Run) -> str:
            return L.clock(r.seconds) if r.complete else f"stoppet etter {L.km(r.meters)} km"

        text = (f"{rival.name} har løpt ruta {len(runs)} {'gang' if len(runs) == 1 else 'ganger'}."
                if rival else f"{len(runs)} løp av denne ruta.") + f" Forrige ({L.day(last.start)}): {result(last)}."
        if best and best.complete and best is not last:
            text += f" Beste ({L.day(best.start)}): {result(best)}."
        lead = float(self.app.settings.get("ghost_lead") or 0)
        if rival and lead:
            text += (f" Du starter {fmt_num(lead)} m foran." if lead > 0
                     else f" {rival.name} starter {fmt_num(-lead)} m foran.")
        self.lbl_ghost.setText(text)

    def set_progress(self, meters: float | None) -> None:
        self.chart.set_progress(meters)
        self.map.set_marker(meters)

    # ------------------------------------------------------------ filer
    def _initial_dir(self) -> str:
        d = self.app.settings.get("route_dir")
        return d if d and os.path.isdir(d) else self.app._initial_dir()

    def open_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Åpne løype", self._initial_dir(), FILTER_GPX)
        if p:
            self.open_file(os.path.normpath(p))

    @property
    def autosave(self) -> str:
        """Fila med den tegnede ruta til løperen som er valgt. Hver løper har si egen."""
        return os.path.join(self.data_dir, f"siste-rute-{self.app.profile.id}.gpx")

    def _is_drawn(self, path: str) -> bool:
        """Ei rute som er tegnet her: løperens egen, eller den felles fila fra før hver løper fikk si."""
        name = os.path.basename(path).lower()
        return os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(
            os.path.abspath(self.data_dir)) and name.startswith("siste-rute") and name.endswith(".gpx")

    def remember(self) -> None:
        """Før løperen byttes: den tegnede ruta lagres, også om høydene ikke er kommet ennå."""
        if self.drawn and len(self.route.points) > 1:
            self._autosave()

    def forget(self, pid: str) -> None:
        """Løperen er slettet: den tegnede ruta går med."""
        try:
            os.remove(os.path.join(self.data_dir, f"siste-rute-{pid}.gpx"))
        except OSError:
            pass

    def show_last(self, path: str | None) -> None:
        """Løperen som nå er valgt får opp ruta si. None: løperen har ingen ennå, og beholder den som vises."""
        if path is None:
            if self.drawn:                  # ei tegnet rute blir løperens egen kopi
                self.app.settings["last_route"] = ""
                if len(self.route.points) > 1:
                    self._autosave()
            return
        if path and self.path and not self.drawn and os.path.normcase(path) == os.path.normcase(self.path):
            return
        if path and os.path.exists(path) and self.open_file(path, quiet=True):
            return
        self.set_draw(False)                # ingen rute, eller fila er borte: blankt kart
        self._new_drawn()
        self.app.settings["last_route"] = ""
        self.refresh()

    def open_file(self, path: str, quiet: bool = False) -> bool:
        try:
            route = R.load_gpx(path)
        except (OSError, ValueError) as e:
            if not quiet:
                self.app.toast(f"Kunne ikke åpne løypa: {e}", "error")
            return False
        self.set_draw(False)
        self._stop_lookups()
        self.drawn = self._is_drawn(path)
        self.path = path
        self.vertices, self.legs, self.leg_snap = [], [], []
        if self.drawn:
            self._adopt(route)
        strava, race = self._from_strava(path), self._from_race(path)
        self.source = ("Strava" if strava else "fila") if route.has_elevation else ""
        if not self.drawn and not race:     # løypene som følger med er tynnet på forhånd, uten å korte dem
            route.points = R.thin(route.points)
        self.route = route
        self.app.settings["last_route"] = path
        if not self.drawn and not strava and not race:
            self.app.settings["route_dir"] = os.path.dirname(path)
        self.app.save_settings()
        self.refresh(fit=True)
        if not route.has_elevation:
            self._fetch()
        return True

    def _from_strava(self, path: str | None) -> bool:
        return bool(path) and os.path.normcase(os.path.dirname(path)) == os.path.normcase(self.strava_dir)

    def _from_race(self, path: str | None) -> bool:
        return bool(path) and os.path.normcase(os.path.dirname(path)) == os.path.normcase(self.race_dir)

    def race_dialog(self) -> None:
        """Lar brukeren velge løypa til et av løpene som følger med, og åpner den som ei vanlig rute."""
        from .pickdialog import PickDialog, Row
        found = EX.races(self.app.examples_dir())
        if not found:
            self.app.toast("Fant ingen løyper i programmet.", "warn")
            return
        colors = {"Maraton": T.ACCENT, "Halvmaraton": T.GREEN}
        rows = [Row(r.name, "  ·  ".join(t for t in (", ".join(x for x in (r.place, r.country) if x),
                                                     f"{r.ascent:.0f} m stigning", r.source) if t),
                    f"{r.km:.1f} km".replace(".", ","), r.kind, Icon.FLAG, colors.get(r.kind, T.INC), r)
                for r in found]
        dlg = PickDialog(self, "Kjente løp", "Løp løypa til et kjent løp. Mølla følger høydeprofilen, og du ser "
                         "hvor i løypa du er underveis.", rows, "Åpne løypa",
                         "Løypene er fra arrangørenes GPX-filer og OpenStreetMap. MillRunner har ingen "
                         "tilknytning til arrangørene.")
        dlg.exec()
        race = dlg.picked
        if not race:
            return
        try:
            path = EX.keep(race, self.race_dir)
        except OSError as e:
            self.app.toast(f"Kunne ikke hente fram løypa: {e}", "error")
            return
        if self.open_file(path):
            self.app.toast(f"Åpnet «{self.route.name}»", "ok")

    def strava_client(self):
        """Samtalen med Strava. Den deles med dialogen etter økta, så en bare kobler til ett sted."""
        if self.strava is None:
            from .stravadialog import StravaClient
            self.strava = StravaClient(os.path.join(self.data_dir, "strava.json"), self)
        return self.strava

    def strava_dialog(self) -> None:
        """Lar brukeren velge ei av rutene sine på Strava, og åpner den som om det var en GPX-fil."""
        from .stravadialog import StravaDialog, strava_file
        dlg = StravaDialog(self, self.strava_client())
        dlg.exec()
        if not dlg.picked:
            return
        info, data = dlg.picked
        path = strava_file(self.strava_dir, info)
        try:
            os.makedirs(self.strava_dir, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            self.app.toast(f"Kunne ikke lagre ruta fra Strava: {e}", "error")
            return
        if self.open_file(path):
            self.app.toast(f"Hentet «{self.route.name}» fra Strava", "ok")

    def save_dialog(self) -> None:
        if len(self.route.points) < 2:
            self.app.toast("Det er ingen rute å lagre ennå.", "warn")
            return
        safe = "".join(ch for ch in self.route.name if ch not in '<>:"/\\|?*').strip() or "rute"
        p, _ = QFileDialog.getSaveFileName(self, "Lagre løype", os.path.join(self._initial_dir(), f"{safe}.gpx"),
                                           FILTER_GPX)
        if not p:
            return
        p = os.path.normpath(p)
        if "." not in os.path.basename(p):
            p += ".gpx"
        try:
            R.save_gpx(self.route, p)
        except OSError as e:
            self.app.toast(f"Kunne ikke lagre: {e}", "error")
            return
        self.path, self.drawn = p, False
        self.app.settings["last_route"] = p
        self.app.settings["route_dir"] = os.path.dirname(p)
        self.app.save_settings()
        self.refresh()
        self.app.toast(f"Lagret {os.path.basename(p)}", "ok")

    def _autosave(self) -> None:
        """Ei tegnet rute huskes til neste gang, uten at den må lagres først."""
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            R.save_gpx(self.route, self.autosave, waypoints=True)
            self.app.settings["last_route"] = self.autosave
            self.app.save_settings()
        except OSError:
            pass

    # ------------------------------------------------------------ tegning
    def set_draw(self, on: bool) -> None:
        if on == self.map.draw_mode:
            return
        if on and not self.drawn and len(self.route.points) > 1:
            self._new_drawn()      # GPX-fila røres ikke; vi starter ei ny rute
        self.map.set_draw_mode(on)
        if on and self.snap:
            self.finder.warm()
        self.btn_draw.set_content("Ferdig med å tegne" if on else "Tegn i kartet",
                                  Icon.CHECK if on else Icon.EDIT, "accent" if on else "tonal")
        self.refresh()

    def _stop_lookups(self) -> None:
        """Det vi venter på fra nettet gjelder ei rute som er byttet ut."""
        self.fetch_timer.stop()
        self.fetcher.cancel()
        self.finder.cancel()
        self.fetching, self.finding = False, None

    def _new_drawn(self) -> None:
        self._stop_lookups()
        self.route, self.drawn, self.path, self.source = Route("Ny rute", []), True, None, ""
        self.vertices, self.legs, self.leg_snap = [], [], []

    def _adopt(self, route: Route) -> None:
        """Ei tegnet rute fra forrige gang: finn igjen strekningene, så den kan tegnes videre og angres."""
        legs = R.split(route.points, route.waypoints)
        if legs is None:     # punktene ligger ikke på ruta: hele ruta blir én strekning
            legs = [list(route.points)]
            route.waypoints = [route.points[0][:2], route.points[-1][:2]]
        self.vertices = [(w[0], w[1]) for w in route.waypoints]
        self.legs, self.leg_snap = legs, [self.snap] * len(legs)
        self.known.update({self._key(p): p[2] for p in route.points if p[2] is not None})

    def _snap_changed(self, on) -> None:
        """Gjelder strekningene som tegnes fra nå av. De som alt er tegnet blir som de er."""
        self.snap = bool(on)
        self.app.settings["route_snap"] = self.snap
        self.app.save_settings()
        if self.snap and self.map.draw_mode:
            self.finder.warm()
        self.refresh()

    def _map_clicked(self, lat: float, lon: float) -> None:
        if not self.drawn:
            self._new_drawn()
        self.vertices.append((lat, lon))
        if len(self.vertices) > 1:
            self.legs.append(None)
            self.leg_snap.append(self.snap)
        self._legs_changed()

    def _legs_changed(self) -> None:
        """Punkter er lagt til eller fjernet, eller en strekning er funnet."""
        self._start_legs()
        ready = self.legs.index(None) if None in self.legs else len(self.legs)
        self.route.name = self.route.name or "Ny rute"
        self.route.points = R.join(self.legs[:ready]) if ready else [(v[0], v[1], None) for v in self.vertices[:1]]
        self.route.waypoints = list(self.vertices[:ready + 1])   # punkter som venter på vei lagres ikke
        self._apply_known()                                      # høydene vi alt har hentet brukes om igjen
        self.refresh()
        if len(self.route.points) < 2:
            return
        if self.route.has_elevation:
            self._autosave()
        elif not self.fetching:
            self.fetch_timer.start()

    def _start_legs(self) -> None:
        """
        Strekningene tas i rekkefølge, for hver av dem begynner der den forrige endte. Rette linjer er klare
        med en gang. Vei og sti må rutetjenesten finne, og da venter resten til svaret er kommet.
        """
        while None in self.legs and self.finding is None:
            i = self.legs.index(None)
            start = self.legs[i - 1][-1][:2] if i else self.vertices[0]
            end = self.vertices[i + 1]
            if not self.leg_snap[i]:
                self.legs[i] = R.leg([start, end])
                continue
            self.finding = i
            self.finder.find(start, end, lambda pts, info, i=i, a=start, b=end: self._found(i, a, b, pts, info))

    def _found(self, i: int, start: tuple, end: tuple, points: list | None, info: str) -> None:
        self.finding = None
        if points is None:
            self.legs[i] = R.leg([start, end])
            self.app.toast(f"{info} Bruker rett linje.", "warn")
        else:
            part = R.leg(points, start if i else None)
            if Route("", part).meters < 1.0:      # klikket ble festet der vi alt står
                del self.vertices[i + 1], self.legs[i], self.leg_snap[i]
                self.app.toast("Punktet havnet på samme sted som det forrige.", "info")
            else:
                self.legs[i] = part
                self.vertices[i + 1] = part[-1][:2]     # punktet flyttes inn på veien, som i kartet
                if i == 0:
                    self.vertices[0] = part[0][:2]
                off = R.haversine(end, part[-1])
                if off > FAR:
                    self.app.toast(f"Nærmeste vei eller sti lå {off:.0f} m fra punktet. "
                                   "Velg «Rett linje» for å tegne utenom.", "info")
        self._legs_changed()

    @staticmethod
    def _key(p: tuple) -> tuple:
        return round(p[0], 6), round(p[1], 6)

    def _apply_known(self) -> None:
        self.route.points = [(p[0], p[1], self.known.get(self._key(p))) for p in self.route.points]

    def undo(self) -> None:
        if not self.vertices:
            return
        self.vertices.pop()
        if self.legs:
            self.legs.pop()
            self.leg_snap.pop()
            if self.finding == len(self.legs):    # rutetjenesten holdt på med akkurat denne
                self.finder.cancel()
                self.finding = None
        self._legs_changed()

    def clear(self) -> None:
        self._new_drawn()
        self.app.settings["last_route"] = ""
        self.app.save_settings()
        self.refresh()

    # ------------------------------------------------------------ høyder
    def _fetch(self) -> None:
        if self.fetching or len(self.route.points) < 2 or self.route.has_elevation:
            return
        route = self.route
        missing = [p for p in route.points if p[2] is None]
        self.fetching = True

        def done(heights, info):
            self.fetching = False
            if route is not self.route:   # ruta er byttet ut mens vi ventet
                return
            if heights is None:
                self.app.toast(info, "error")
                self.chart.set_data(self.prof, [], "Mangler høyder. Sjekk nettet og prøv igjen.")
                return
            self.known.update({self._key(p): h for p, h in zip(missing, heights)})
            self._apply_known()
            self.source = info
            if self.drawn and self.route.has_elevation:
                self._autosave()
            self.refresh()
            if len(self.route.points) > 1 and not self.route.has_elevation:
                self.fetch_timer.start()    # ruta har fått flere strekninger mens vi ventet

        self.fetcher.fetch(missing, done)
