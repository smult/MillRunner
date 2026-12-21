"""
Fullskjermvisning av ruta mens den løpes: kartet med hvor du er, tallene fra mølla, høydeprofilen,
kilometertidene og et tidligere løp av samme rute å måle seg mot («ghost»).

Vinduet tegner alt selv, omtrent 30 ganger i sekundet, ut fra statusen motoren holder. Det styrer ingenting:
lukkes det, går løpet videre med det vanlige overlayet.
"""

from __future__ import annotations

import bisect
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFontMetricsF, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .. import game as GM
from .. import ghost as G
from .. import live as L
from .. import street as S
from .. import units as U
from . import theme as T
from .fun import Confetti, paint_emoji, paint_flame, paint_medal, paint_star
from .mapview import MIN_ZOOM, SOURCES, Tiles, to_world
from .profiledialog import paint_avatar
from .streetview import StreetFeed
from .theme import Icon, mix, qc
from .widgets import Button, Segmented, label

FPS_MS = 33
GLASS = "#0c0f15"
GHOST_NAME = {G.LAST: "Forrige løp", G.BEST: "Beste løp"}
GRADE_STOPS = ((-6.0, "#4aa8ff"), (-1.0, "#3fd6c0"), (1.0, "#5ee08a"), (4.0, "#ffd24a"), (8.0, "#ff9345"),
               (12.0, "#ff5c6c"))
FOLLOW_ZOOM = 16
PHASE_TEXT = {"connecting": "Kobler til mølla …", "starting": "Mølla starter …"}


def grade_color(g: float) -> QColor:
    """Blå nedover, grønn flatt, gul og rød jo brattere det går oppover."""
    if g <= GRADE_STOPS[0][0]:
        return QColor(GRADE_STOPS[0][1])
    for (g0, c0), (g1, c1) in zip(GRADE_STOPS, GRADE_STOPS[1:]):
        if g <= g1:
            return mix(c0, c1, (g - g0) / (g1 - g0))
    return QColor(GRADE_STOPS[-1][1])


def ghost_path(r: QRectF) -> QPainterPath:
    """Et lite spøkelse: rundt hode og bølget kant nederst."""
    w, h = r.width(), r.height()
    path = QPainterPath()
    path.moveTo(r.left(), r.bottom())
    path.lineTo(r.left(), r.top() + w / 2)
    path.arcTo(QRectF(r.left(), r.top(), w, w), 180, -180)
    path.lineTo(r.right(), r.bottom())
    bump = w / 3
    for n in range(3):
        x = r.right() - n * bump
        path.quadTo(x - bump * 0.25, r.bottom() - h * 0.26, x - bump * 0.5, r.bottom() - h * 0.13)
        path.quadTo(x - bump * 0.75, r.bottom(), x - bump, r.bottom())
    path.closeSubpath()
    return path


def paint_ghost(p: QPainter, r: QRectF, color: QColor, eyes: QColor | None = None) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPath(ghost_path(r))
    p.setBrush(eyes or QColor("#10131a"))
    w = r.width()
    for dx in (-0.19, 0.19):
        p.drawEllipse(QPointF(r.center().x() + dx * w, r.top() + w * 0.46), w * 0.085, w * 0.115)


def meters(m: float) -> str:
    return f"{L.km(m)} km" if m >= 1000 else f"{max(0, round(m))} m"


class Controls(QWidget):
    """Knappene øverst. Vises når musa flyttes og går bort igjen av seg selv."""

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(qc("#ffffff", 0.12), 1))
        p.setBrush(qc(GLASS, 0.94))
        p.drawRoundedRect(r, 14, 14)


class RunView(QWidget):
    closed = Signal()
    stop_requested = Signal()
    ghost_changed = Signal(str)     # brukeren byttet ghost
    view_changed = Signal()         # kartet følger eller viser hele ruta, eller zoomen er endret

    def __init__(self, state, course: L.Course, tiles: Tiles, source: str = "topo", runs: list | None = None,
                 mode: str = G.LAST, sim: bool = False, follow: bool = True, zoom: int = FOLLOW_ZOOM,
                 street: StreetFeed | None = None, street_on: bool = False, runner: str = "",
                 own: list | None = None, rival: str = "", lead: float = 0.0, kid: bool = False, who=None,
                 streak: int = 0):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.runner = runner                    # navnet på løperen, når det er flere å velge mellom
        self.rival = rival                      # løperen ghosten tilhører, når den ikke er din egen
        self.lead = float(lead) if rival else 0.0   # ditt forsprang på ghosten i meter (negativt: ghostens)
        self.kid = bool(kid)                    # barnevisning: større figur og færre tall
        self.who = who                          # løperen (profiles.Profile), til figuren i kartet
        self.streak = int(streak)               # uker på rad med minst to løp
        self.star_pos = GM.star_positions(course.total)
        self._star_world: dict[int, list] = {}
        self._star_pms: dict = {}               # stjerna tegnet én gang per størrelse
        self._stars_seen: int | None = None
        self._pops: list[tuple] = []            # stjerner som nettopp ble plukket: (nummer, når)
        self.confetti = Confetti()
        self.rewards: list[tuple] = []          # belønningene for løpet: (ikon, tekst, farge)
        self._done_seen = False
        self._street_box: QRectF | None = None  # der gatebildet ligger nå: konfettien holdes unna
        self.state = state
        self.course = course
        self.tiles = tiles
        self.source = source if source in SOURCES else "topo"
        self.sim = sim
        self.options = {m: G.handicap(G.pick(runs or [], m, sim), self.lead) for m in (G.LAST, G.BEST)}
        best = G.pick((own if rival else runs) or [], G.BEST, sim)
        self.best_own = best if best and best.complete else None    # det medaljene måles mot
        self.mode = mode if mode in G.MODES else G.LAST
        self.ghost: G.Run | None = None
        self.follow = bool(follow)
        self.zoom = max(MIN_ZOOM, min(SOURCES[self.source][3], int(zoom)))
        self.shown_d: float | None = None       # distansen som tegnes: glir etter den virkelige
        self.last_frame = time.monotonic()
        self.frame_ms = 0.0                     # hvor lang tid ett bilde tar å tegne
        self.frame_avg = 0.0                    # det samme, jevnet ut over de siste bildene
        self._world: dict[int, list] = {}
        self._prof_pm: QPixmap | None = None
        self._prof_key = None
        self._base_pm: QPixmap | None = None    # kartet med hele ruta: tegnes bare på nytt når utsnittet flytter seg
        self._base_key = None
        self._mini_pm: QPixmap | None = None
        self._mini_key = None
        self._panels: dict = {}                 # bakgrunnen til panelene
        self._splits: list = []
        self._splits_at = -1
        self._fonts: dict = {}
        self._closing = False
        self.street = street                    # gatebilder langs ruta (krever brukerens Google-nøkkel)
        self.street_on = bool(street_on) and street is not None
        self._street_id: tuple | None = None    # bildet som vises nå (stedet og størrelsen det er tegnet i)
        self._street_pm: QPixmap | None = None
        self._street_prev: QPixmap | None = None    # bildet før: tones ut når et nytt kommer
        self._street_at = 0.0

        self.setWindowTitle("MillRunner rute")
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(640, 400)

        self.bar = Controls(self)
        h = QHBoxLayout(self.bar)
        h.setContentsMargins(14, 10, 14, 10)
        h.setSpacing(10)
        self.seg_map = Segmented([("Følg meg", True), ("Hele ruta", False)], self.follow)
        self.seg_map.setToolTip("Hva kartet viser (M)")
        self.seg_map.changed.connect(self.set_follow)
        self.seg_ghost = Segmented([("Av", G.OFF), ("Forrige", G.LAST), ("Beste", G.BEST)], self.mode)
        self.seg_ghost.setToolTip("Tidligere løp av samme rute å måle seg mot (G)")
        self.seg_ghost.changed.connect(self.set_ghost)
        self.btn_stop = Button("Stopp", Icon.STOP, "danger", "Stopp mølla og avslutt løpet", height=34)
        self.btn_stop.clicked.connect(lambda: self.stop_requested.emit())
        self.btn_close = Button("Lukk", Icon.CANCEL, tip="Lukk fullskjermvisningen (Esc). Løpet går videre",
                                height=34)
        self.btn_close.clicked.connect(lambda: self.close())
        h.addWidget(label("Kart", "label"))
        h.addWidget(self.seg_map)
        h.addSpacing(8)
        h.addWidget(label("Ghost", "label"))
        h.addWidget(self.seg_ghost)
        h.addSpacing(8)
        self.seg_street = Segmented([("Av", False), ("På", True)], self.street_on)
        self.seg_street.setToolTip("Gatebilder fra Google Street View der du er i ruta (S)")
        self.seg_street.changed.connect(self.set_street)
        if street is not None:
            h.addWidget(label("Gatebilde", "label"))
            h.addWidget(self.seg_street)
            h.addSpacing(8)
            street.changed.connect(self.update)
        else:
            self.seg_street.setParent(self.bar)
            self.seg_street.hide()
        self.seg_kid = Segmented([("Alle tall", False), ("Barn", True)], self.kid)
        self.seg_kid.setToolTip("Barnevisning: større figur og færre tall (B)")
        self.seg_kid.changed.connect(self.set_kid)
        h.addWidget(label("Visning", "label"))
        h.addWidget(self.seg_kid)
        h.addSpacing(8)
        h.addWidget(self.btn_stop)
        h.addWidget(self.btn_close)
        self.bar.adjustSize()
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(3500)
        self.hide_timer.timeout.connect(self._hide_bar)

        self.set_ghost(self.mode, quiet=True)
        self.tiles.changed.connect(self.update)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    # ------------------------------------------------------------ valg
    def set_ghost(self, mode: str, quiet: bool = False) -> None:
        self.mode = mode if mode in G.MODES else G.OFF
        self.ghost = self.options.get(self.mode)
        self.state.ghost = self.ghost
        self.state.ghost_name = self.ghost_word()
        self._splits_at = -1
        if self.seg_ghost.value() != self.mode:
            self.seg_ghost.set_value(self.mode)
        if not quiet:
            self.ghost_changed.emit(self.mode)
        self.update()

    def ghost_word(self) -> str:
        """Hva ghosten kalles: «Forrige løp», «Beste løp» eller navnet på løperen den tilhører."""
        return self.rival or GHOST_NAME.get(self.mode, "")

    def set_kid(self, on: bool) -> None:
        self.kid = bool(on)
        if self.seg_kid.value() != self.kid:
            self.seg_kid.set_value(self.kid)
        self.view_changed.emit()
        self.update()

    def celebrate(self, rows: list[tuple]) -> None:
        """Belønningene for løpet, hver som (ikon, tekst, farge). De vises under «Ferdig!», med konfetti."""
        self.rewards = list(rows)
        if rows:
            self.confetti.burst(time.monotonic(), 200)
        self.update()

    def set_follow(self, on: bool) -> None:
        self.follow = bool(on)
        if self.seg_map.value() != self.follow:
            self.seg_map.set_value(self.follow)
        self.view_changed.emit()
        self.update()

    def set_street(self, on: bool) -> None:
        self.street_on = bool(on) and self.street is not None
        if self.seg_street.value() != self.street_on:
            self.seg_street.set_value(self.street_on)
        self.view_changed.emit()
        self.update()

    def zoom_by(self, d: int) -> None:
        zoom = max(MIN_ZOOM + 6, min(SOURCES[self.source][3], self.zoom + d))
        if zoom != self.zoom:
            self.zoom = zoom
            if not self.follow:
                self.set_follow(True)
            self.view_changed.emit()
            self.update()

    # ------------------------------------------------------------ vindu
    def open(self, screen=None) -> None:
        if screen is not None:
            self.setScreen(screen)
            self.setGeometry(screen.geometry())
        self.showFullScreen()
        T.style_window(self)
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.timer.start(FPS_MS)
        self._show_bar()

    def closeEvent(self, e) -> None:
        self.timer.stop()
        self.hide_timer.stop()
        try:
            self.tiles.changed.disconnect(self.update)
            if self.street is not None:
                self.street.changed.disconnect(self.update)
        except (RuntimeError, TypeError):
            pass
        e.accept()
        if not self._closing:
            self._closing = True
            self.closed.emit()

    def resizeEvent(self, _) -> None:
        self.bar.adjustSize()
        self.bar.move((self.width() - self.bar.width()) // 2, 18)
        self._prof_pm = None

    def keyPressEvent(self, e) -> None:
        key = e.key()
        if key in (Qt.Key_Escape, Qt.Key_F11):
            self.close()
        elif key == Qt.Key_M:
            self.set_follow(not self.follow)
        elif key == Qt.Key_S and self.street is not None:
            self.set_street(not self.street_on)
        elif key == Qt.Key_B:
            self.set_kid(not self.kid)
        elif key == Qt.Key_G:
            have = [m for m in G.MODES if m == G.OFF or self.options.get(m)]
            self.set_ghost(have[(have.index(self.mode) + 1) % len(have)] if self.mode in have else G.OFF)
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_by(1)
        elif key == Qt.Key_Minus:
            self.zoom_by(-1)
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e) -> None:
        if e.angleDelta().y():
            self.zoom_by(1 if e.angleDelta().y() > 0 else -1)

    def mouseMoveEvent(self, _) -> None:
        self._show_bar()

    def mouseDoubleClickEvent(self, _) -> None:
        self.set_follow(not self.follow)

    def _show_bar(self) -> None:
        self.btn_stop.setVisible(not self.state.finished)
        self.bar.adjustSize()
        self.bar.move((self.width() - self.bar.width()) // 2, 18)
        self.bar.show()
        self.unsetCursor()
        self.hide_timer.start()

    def _hide_bar(self) -> None:
        if self.bar.underMouse():
            self.hide_timer.start()
            return
        self.bar.hide()
        self.setCursor(Qt.BlankCursor)

    def _tick(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.update()
        # store skjermer tar lengre tid å tegne: da tegnes det sjeldnere, så maskinen ikke går varm
        self.timer.setInterval(round(max(FPS_MS, min(200.0, self.frame_avg * 2.5))))

    # ------------------------------------------------------------ hjelpere for tegning
    def _font(self, px: float, weight: int = 500, kind: str = "text"):
        key = (round(px), weight, kind)
        f = self._fonts.get(key)
        if f is None:
            f = self._fonts[key] = T.font(px, weight, kind)
        return f

    def _text(self, p: QPainter, r: QRectF, text: str, px: float, weight: int = 500, color=T.TEXT,
              align=Qt.AlignLeft | Qt.AlignVCenter, kind: str = "text") -> None:
        p.setFont(self._font(px, weight, kind))
        p.setPen(QColor(color) if isinstance(color, str) else color)
        p.drawText(r, int(align) | int(Qt.TextSingleLine), text)

    def _width(self, text: str, px: float, weight: int = 500, kind: str = "text") -> float:
        return QFontMetricsF(self._font(px, weight, kind)).horizontalAdvance(text)

    def _elide(self, text: str, px: float, weight: int, width: float, kind: str = "text") -> str:
        return QFontMetricsF(self._font(px, weight, kind)).elidedText(text, Qt.ElideRight, width)

    def _layer(self, w: float, h: float) -> QPixmap:
        """Et gjennomsiktig bilde i skjermens oppløsning, til det som ikke endrer seg fra bilde til bilde."""
        dpr = self.devicePixelRatioF()
        pm = QPixmap(math.ceil(w * dpr), math.ceil(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        return pm

    def _glass(self, p: QPainter, r: QRectF, k: float, alpha: float = 0.80, tint: str | None = None,
               strength: float = 0.0) -> None:
        """Bakgrunnen til et panel. Den tegnes én gang og hentes fram igjen, for skyggene koster."""
        r = QRectF(round(r.left()), round(r.top()), round(r.width()), round(r.height()))
        key = (r.width(), r.height(), round(k, 3), alpha, tint, strength, self.devicePixelRatioF())
        pm = self._panels.get(key)
        edge = math.ceil(16 * k)
        if pm is None:
            if len(self._panels) > 80:
                self._panels.clear()
            pm = self._panels[key] = self._layer(r.width() + 2 * edge, r.height() + 2 * edge)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            self._paint_glass(q, QRectF(edge + 0.5, edge + 0.5, r.width() - 1, r.height() - 1), k, alpha, tint,
                              strength)
            q.end()
        p.drawPixmap(QPointF(r.left() - edge, r.top() - edge), pm)

    @staticmethod
    def _paint_glass(p: QPainter, r: QRectF, k: float, alpha: float, tint: str | None, strength: float) -> None:
        rad = 18 * k
        p.setPen(Qt.NoPen)
        for n in range(4, 0, -1):       # myk skygge
            g = n * 3.0 * k
            p.setBrush(QColor(0, 0, 0, 12))
            p.drawRoundedRect(r.adjusted(-g, -g + 2 * k, g, g + 2 * k), rad + g, rad + g)
        base = mix(GLASS, tint, strength) if tint else QColor(GLASS)
        top, bottom = mix(base, "#ffffff", 0.05), QColor(base)
        top.setAlphaF(alpha)
        bottom.setAlphaF(min(1.0, alpha + 0.08))
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, top)
        g.setColorAt(1, bottom)
        p.setBrush(g)
        edge = mix("#ffffff", tint, 0.7) if tint else QColor("#ffffff")
        edge.setAlphaF(0.10 + strength * 0.7)
        p.setPen(QPen(edge, max(1.0, 1.1 * k)))
        p.drawRoundedRect(r, rad, rad)

    def _points(self, zoom: int) -> list:
        pts = self._world.get(zoom)
        if pts is None:
            pts = self._world[zoom] = [to_world(a[0], a[1], zoom) for a in self.course.route.points]
        return pts

    def _at(self, zoom: int, d: float) -> tuple[float, float, int]:
        """Hvor i verdenskartet d meter ut i ruta er, og hvilket punkt i ruta som ligger rett før."""
        pts, cd = self._points(zoom), self.course.cd
        d = min(max(d, 0.0), cd[-1])
        i = min(len(cd) - 2, max(0, bisect.bisect_right(cd, d) - 1))
        span = cd[i + 1] - cd[i]
        t = (d - cd[i]) / span if span else 0.0
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, i

    @staticmethod
    def _poly(points: list, ox: float, oy: float, view: QRectF | None) -> QPainterPath:
        """Linja gjennom punktene. Med «view» tas bare det som er i nærheten av skjermen med."""
        path = QPainterPath()
        if len(points) < 2:
            return path
        if view is None or len(points) <= 400:
            path.moveTo(points[0][0] - ox, points[0][1] - oy)
            for x, y in points[1:]:
                path.lineTo(x - ox, y - oy)
            return path
        m = 300.0
        x0, y0, x1, y1 = ox + view.left() - m, oy + view.top() - m, ox + view.right() + m, oy + view.bottom() + m
        prev, prev_in, down = None, False, False
        for x, y in points:
            inside = x0 <= x <= x1 and y0 <= y <= y1
            if prev is not None and (inside or prev_in):
                if not down:
                    path.moveTo(prev[0] - ox, prev[1] - oy)
                    down = True
                path.lineTo(x - ox, y - oy)
            else:
                down = False
            prev, prev_in = (x, y), inside
        return path

    def _fit(self, r: QRectF, pad: float, top: int = 17) -> tuple[int, float, float]:
        """(zoom, ox, oy) som viser hele ruta midt i feltet r."""
        pts = self.course.route.points
        lats, lons = [a[0] for a in pts], [a[1] for a in pts]
        for zoom in range(min(top, SOURCES[self.source][3]), MIN_ZOOM - 1, -1):
            x0, y0 = to_world(max(lats), min(lons), zoom)
            x1, y1 = to_world(min(lats), max(lons), zoom)
            if x1 - x0 <= r.width() - 2 * pad and y1 - y0 <= r.height() - 2 * pad:
                break
        return zoom, (x0 + x1) / 2 - r.center().x(), (y0 + y1) / 2 - r.center().y()

    # ------------------------------------------------------------ tegning
    def paintEvent(self, _) -> None:
        began = time.perf_counter()
        p = QPainter(self)
        try:
            self.paint(p)
        except Exception as e:  # noqa: BLE001  visningen skal aldri stoppe løpet
            print(f"\n[rutevisning] {type(e).__name__}: {e}")
        p.end()
        self.frame_ms = (time.perf_counter() - began) * 1000
        self.frame_avg += (self.frame_ms - self.frame_avg) * 0.15

    def paint(self, p: QPainter) -> None:
        """Tegner hele bildet slik løpet står akkurat nå."""
        st = self.state
        now = time.monotonic()
        dt, self.last_frame = min(0.5, now - self.last_frame), now
        live = L.snapshot(st, self.course, self.ghost)
        if self.shown_d is None or abs(live.done - self.shown_d) > 400:
            self.shown_d = live.done
        else:
            self.shown_d += (live.done - self.shown_d) * (1 - math.exp(-dt / 0.22))
        d = self.shown_d

        w, h = self.width(), self.height()
        k = max(0.5, min(w / 1920, h / 1080))
        m = 26 * k
        prof = QRectF(m, h - m - 178 * k, w - 2 * m, 178 * k)
        col_h = prof.top() - 14 * k - m
        left = QRectF(m, m, 410 * k, col_h)
        right = QRectF(w - m - 384 * k, m, 384 * k, col_h)
        free = QRectF(left.right(), 0, right.left() - left.right(), prof.top())

        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#0b0d12"))
        self._map(p, live, d, free, k, now)
        self._street_box = None
        if self.street_on:
            self._street(p, d, free, k, now)
        self._left(p, live, left, k)
        self._right(p, live, d, right, k)
        self._profile(p, live, d, prof, k)
        self._phase(p, live, free, k, now)
        if st.phase == "done" and not self._done_seen:
            self._done_seen = True
            self.confetti.burst(now, 140)
        if self.confetti.bits:
            p.save()
            if self._street_box is not None:    # aldri oppå gatebildet
                clip = QPainterPath()
                clip.addRect(QRectF(self.rect()))
                hole = QPainterPath()
                hole.addRect(self._street_box)
                p.setClipPath(clip.subtracted(hole))
            self.confetti.paint(p, w, h, k, now)
            p.restore()

    # ---- kart
    def _map(self, p: QPainter, live: L.Live, d: float, free: QRectF, k: float, now: float) -> None:
        if len(self.course.cd) < 2:
            return
        if self.follow:
            zoom = self.zoom
            x, y, _ = self._at(zoom, d)
            ox, oy = x - free.center().x(), y - free.center().y()
        else:
            zoom, ox, oy = self._fit(free, 70 * k)
        ox, oy = round(ox), round(oy)
        p.drawPixmap(0, 0, self._base(zoom, ox, oy, k))

        x, y, i = self._at(zoom, d)
        pts = self._points(zoom)
        done = self._poly(pts[:i + 1] + [(x, y)], ox, oy, QRectF(self.rect()))
        p.setBrush(Qt.NoBrush)
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor(T.ACCENT2))
        g.setColorAt(1, QColor(T.ACCENT))
        for brush, width in ((qc(T.ACCENT2, 0.30), 17 * k), (QColor(10, 12, 20, 190), 9.5 * k), (QBrush(g), 6 * k)):
            self._stroke(p, done, brush, width)
        self._stars(p, zoom, ox, oy, d, k, now)
        self._km_marks(p, zoom, ox, oy, k)
        for (px, py), col in ((pts[-1], T.RED), (pts[0], T.GREEN)):
            p.setPen(QPen(QColor("#ffffff"), 2.4 * k))
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(px - ox, py - oy), 8 * k, 8 * k)
        pos = QPointF(x - ox, y - oy)
        if self.ghost and live.ghost_at is not None:
            gx, gy, _ = self._at(zoom, live.ghost_at)
            self._ghost_marker(p, QPointF(gx - ox, gy - oy), k, now)
        self._runner(p, pos, live, d, k, now)

    # ---- gatebilde
    def _street(self, p: QPainter, d: float, free: QRectF, k: float, now: float) -> None:
        """Gatebildet der løperen er, i feltet mellom kolonnene. Finnes det ikke noe bilde, vises kartet."""
        feed = self.street
        m = 26 * k
        box = QRectF(free.left() + 14 * k, m, free.width() - 28 * k, free.height() - m - 14 * k)
        pad, foot = 8 * k, 30 * k
        area = QRectF(box.left() + pad, box.top() + pad, box.width() - 2 * pad, box.height() - 2 * pad - foot)
        if area.width() < 80 or area.height() < 60:
            return
        if feed.size is None:
            feed.size = S.image_size(area.width(), area.height())
        feed.update(d)
        img, pano = feed.picture(d)
        if img is None:
            self._street_id = None
            text = feed.blocked or ("Henter gatebilde …" if feed.waiting(d) else "Ingen gatebilder akkurat her")
            px = 15 * k
            text = self._elide(text, px, 500, box.width() - 60 * k)
            tw = self._width(text, px, 500) + 44 * k
            chip = QRectF(box.center().x() - tw / 2, box.bottom() - 46 * k, tw, 38 * k)
            self._glass(p, chip, k, 0.90, T.INC if feed.blocked else None, 0.10 if feed.blocked else 0.0)
            self._text(p, chip, text, px, 500, T.INC if feed.blocked else T.TEXT2, Qt.AlignCenter)
            return
        dpr = self.devicePixelRatioF()
        key = (pano.id, round(area.width()), round(area.height()), dpr)
        if key != self._street_id:
            # hele bildet, uten å skjære bort noe (Google-merket skal synes). Forstørres én gang, ikke per bilde
            self._street_prev = self._street_pm if self._street_id and self._street_id[1:] == key[1:] else None
            pm = QPixmap.fromImage(img.scaled(round(area.width() * dpr), round(area.height() * dpr),
                                              Qt.KeepAspectRatio, Qt.SmoothTransformation))
            pm.setDevicePixelRatio(dpr)
            self._street_pm, self._street_id, self._street_at = pm, key, now
        self._glass(p, box, k, 0.94)
        self._street_box = box
        p.fillRect(area, QColor("#05070a"))

        def place(pm: QPixmap) -> QPointF:
            size = pm.deviceIndependentSize()
            return QPointF(round(area.center().x() - size.width() / 2), round(area.center().y() - size.height() / 2))

        fade = min(1.0, (now - self._street_at) / 0.45)
        if self._street_prev is not None and fade < 1.0:
            p.drawPixmap(place(self._street_prev), self._street_prev)
            p.setOpacity(fade)
        else:
            self._street_prev = None
        p.drawPixmap(place(self._street_pm), self._street_pm)
        p.setOpacity(1.0)
        line = QRectF(area.left() + 6 * k, area.bottom() + 2 * k, area.width() - 12 * k, foot)
        self._text(p, line, "Gatebilde" + (f"  ·  tatt {pano.taken}" if pano.taken else ""), 13 * k, 500, T.TEXT2)
        self._text(p, line, pano.copyright or "© Google", 13 * k, 500, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)

    @staticmethod
    def _stroke(p: QPainter, path: QPainterPath, brush, width: float) -> None:
        pen = QPen(brush, width)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPath(path)

    def _base(self, zoom: int, ox: int, oy: int, k: float) -> QPixmap:
        """Kartet, dempet, med hele ruta. Det som er løpt og merkene langs ruta tegnes oppå etterpå."""
        w, h = self.width(), self.height()
        key = (w, h, self.devicePixelRatioF(), zoom, ox, oy, self.source, self.tiles.loaded, self.tiles.errors)
        if self._base_pm is not None and self._base_key == key:
            return self._base_pm
        pm = self._layer(w, h)
        pm.fill(QColor("#0b0d12"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        self.tiles.paint(p, self.source, zoom, ox, oy, w, h)
        p.fillRect(QRectF(0, 0, w, h), QColor(8, 10, 16, 84))      # demper kartet, så ruta og tallene lyser
        pts = self._points(zoom)
        route = self._poly(pts, ox, oy, QRectF(0, 0, w, h))
        p.setBrush(Qt.NoBrush)
        self._stroke(p, route, QColor(10, 12, 20, 150), 9.5 * k)
        self._stroke(p, route, qc("#ffffff", 0.95), 4.6 * k)
        self._shade(p, w, h, k)
        p.end()
        self._base_pm, self._base_key = pm, key
        return pm

    def _km_marks(self, p: QPainter, zoom: int, ox: float, oy: float, k: float) -> None:
        total = self.course.cd[-1]
        if total < 1000:
            return
        lat = self.course.route.points[0][0]
        px_per_km = 1000 / (156543.03 * math.cos(math.radians(lat)) / 2 ** zoom)
        every = next((n for n in (1, 2, 5, 10, 20, 50) if n * px_per_km >= 46 * k), 100)
        f = self._font(12 * k, 700)
        p.setFont(f)
        fm = QFontMetricsF(f)
        for n in range(every, int(total // 1000) + 1, every):
            x, y, _ = self._at(zoom, n * 1000.0)
            x, y = x - ox, y - oy
            if not (-40 <= x <= self.width() + 40 and -40 <= y <= self.height() + 40):
                continue
            bw = max(22.0 * k, fm.horizontalAdvance(str(n)) + 11 * k)
            box = QRectF(x - bw / 2, y - 11 * k, bw, 22 * k)
            p.setPen(QPen(QColor("#22183f"), 1.4 * k))
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(box, 11 * k, 11 * k)
            p.setPen(QColor("#22183f"))
            p.drawText(box, Qt.AlignCenter, str(n))

    def _stars(self, p: QPainter, zoom: int, ox: float, oy: float, d: float, k: float, now: float) -> None:
        """Stjernene som ligger igjen i løypa, og de som nettopp ble plukket."""
        pos = self.star_pos
        if not pos or len(self.course.cd) < 2:
            return
        taken = min(len(pos), GM.stars(d))
        if self._stars_seen is None or taken < self._stars_seen:
            self._stars_seen = taken
        elif taken > self._stars_seen:
            self._pops += [(n, now) for n in range(max(self._stars_seen, taken - 4), taken)]
            self._stars_seen = taken
        world = self._star_world.get(zoom)
        if world is None:
            world = self._star_world[zoom] = [self._at(zoom, s)[:2] for s in pos]
        lat = self.course.route.points[0][0]
        between = GM.STAR_EVERY / (156543.03 * math.cos(math.radians(lat)) / 2 ** zoom)    # piksler mellom to
        size = (12.5 if self.kid else 8.5) * k
        if between < size * 2.6:            # hele ruta på skjermen: da står de for tett, så vi viser færre
            size *= 0.75
        every = max(1, math.ceil(size * 2.6 / max(0.01, between)))
        w, h = self.width(), self.height()
        for n in range(taken, len(pos)):
            if (n + 1) % every:
                continue
            x, y = world[n][0] - ox, world[n][1] - oy
            if -30 <= x <= w + 30 and -30 <= y <= h + 30:
                pm, side = self._star_pm(size, n - taken < 2)
                half = side / 2 * (1.0 + 0.10 * math.sin(now * 3.2 + n * 1.7)) / 1.1    # stjerna puster
                p.drawPixmap(QRectF(x - half, y - half, 2 * half, 2 * half), pm, QRectF(pm.rect()))
        self._pops = [(n, t) for n, t in self._pops if now - t < 0.8]
        for n, t in self._pops:             # plukket: stjerna flyr opp og blir borte
            f = (now - t) / 0.8
            x, y = world[n][0] - ox, world[n][1] - oy
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qc(T.INC, 0.8 * (1 - f)), 3 * k))
            p.drawEllipse(QPointF(x, y), (10 + 36 * f) * k, (10 + 36 * f) * k)
            paint_star(p, QPointF(x, y - 58 * k * f), size * (1.2 + 1.1 * f), alpha=1 - f)

    def _star_pm(self, size: float, glow: bool) -> tuple[QPixmap, float]:
        """(bilde, sidekant) av ei stjerne på sitt største. Tegnes én gang, for det er mange av dem i hvert bilde."""
        key = (round(size * 4), glow, self.devicePixelRatioF())
        got = self._star_pms.get(key)
        if got is None:
            side = math.ceil(size * 1.1 * (4.4 if glow else 2.4)) + 2
            pm = self._layer(side, side)
            q = QPainter(pm)
            paint_star(q, QPointF(side / 2, side / 2), size * 1.1, glow=glow)
            q.end()
            got = self._star_pms[key] = (pm, float(side))
        return got

    def _runner(self, p: QPainter, pos: QPointF, live: L.Live, d: float, k: float, now: float) -> None:
        moving = live.phase == "running"
        big = 2.0 if self.kid and self.who is not None else 1.0
        p.setBrush(Qt.NoBrush)
        if moving:
            for shift in (0.0, 0.5):        # to ringer som brer seg utover
                t = (now / 1.8 + shift) % 1.0
                p.setPen(QPen(qc(T.ACCENT2, 0.55 * (1 - t)), 3 * k))
                p.drawEllipse(pos, (16 + 44 * t) * k * big, (16 + 44 * t) * k * big)
        glow = QRadialGradient(pos, 34 * k * big)
        glow.setColorAt(0, qc(T.ACCENT2, 0.55))
        glow.setColorAt(1, qc(T.ACCENT2, 0.0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(pos, 34 * k * big, 34 * k * big)
        if big > 1.0:                       # barnevisning: løperens egen figur, som hopper i takt
            rad = 31 * k
            hop = abs(math.sin(now * 7.5)) * 5 * k if moving else 0.0
            p.setBrush(QColor(0, 0, 0, 90))
            p.drawEllipse(QPointF(pos.x(), pos.y() + rad * 0.96), rad * (0.78 - hop / (rad * 2)), rad * 0.20)
            paint_avatar(p, QRectF(pos.x() - rad, pos.y() - rad - hop, 2 * rad, 2 * rad), self.who, ring=True,
                         flame=self.streak)
            return
        head = self.course.heading(d)
        if head is not None:                # pil i løpsretningen
            p.save()
            p.translate(pos)
            p.rotate(head)
            arrow = QPolygonF([QPointF(0, -27 * k), QPointF(8.5 * k, -15 * k), QPointF(-8.5 * k, -15 * k)])
            p.setPen(QPen(QColor(10, 12, 20, 200), 2 * k))
            p.setBrush(QColor("#ffffff"))
            p.drawPolygon(arrow)
            p.restore()
        p.setPen(QPen(QColor("#ffffff"), 3.4 * k))
        p.setBrush(QColor(T.ACCENT2))
        p.drawEllipse(pos, 11.5 * k, 11.5 * k)

    def _ghost_marker(self, p: QPainter, pos: QPointF, k: float, now: float) -> None:
        bob = math.sin(now * 2.4) * 2.5 * k
        size = 34 * k
        p.setPen(QPen(qc("#ffffff", 0.9), 2 * k))
        p.setBrush(qc("#ffffff", 0.35))
        p.drawEllipse(pos, 6 * k, 6 * k)
        r = QRectF(pos.x() - size / 2, pos.y() - size * 1.38 + bob, size, size * 1.1)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 12, 20, 90))
        p.drawPath(ghost_path(r.adjusted(-2.5 * k, -2.5 * k, 2.5 * k, 3 * k)))
        paint_ghost(p, r, qc("#ffffff", 0.90))
        text = self.ghost_word() or "Ghost"
        px = 13 * k
        tw = self._width(text, px, 600) + 16 * k
        box = QRectF(pos.x() - tw / 2, r.top() - 26 * k, tw, 21 * k)
        p.setBrush(qc(GLASS, 0.86))
        p.drawRoundedRect(box, 10.5 * k, 10.5 * k)
        self._text(p, box, text, px, 600, "#ffffff", Qt.AlignCenter)

    def _shade(self, p: QPainter, w: float, h: float, k: float) -> None:
        """Mørkere mot kantene, så panelene står rolig mot kartet."""
        for x0, x1 in ((0.0, 470 * k), (w, w - 440 * k)):
            g = QLinearGradient(x0, 0, x1, 0)
            g.setColorAt(0, QColor(6, 8, 12, 150))
            g.setColorAt(1, QColor(6, 8, 12, 0))
            p.fillRect(QRectF(min(x0, x1), 0, abs(x1 - x0), h), g)
        g = QLinearGradient(0, h, 0, h - 260 * k)
        g.setColorAt(0, QColor(6, 8, 12, 170))
        g.setColorAt(1, QColor(6, 8, 12, 0))
        p.fillRect(QRectF(0, h - 260 * k, w, 260 * k), g)

    # ---- venstre: navn, fart og nøkkeltall
    def _left(self, p: QPainter, live: L.Live, r: QRectF, k: float) -> None:
        gap = 12 * k
        head = QRectF(r.left(), r.top(), r.width(), 122 * k)
        self._glass(p, head, k)
        pad = 20 * k
        # hvem som løper, om det er testmodus, og klokka
        clock_txt = " · ".join(t for t in (self.runner, "Test" if self.sim else "", time.strftime("%H:%M")) if t)
        cw = self._width(clock_txt, 17 * k, 500)
        top = QRectF(head.left() + pad, head.top() + 14 * k, head.width() - 2 * pad, 30 * k)
        if self.streak > 0:                 # rekka: flammen står foran navnet
            fh = 26 * k
            paint_flame(p, QRectF(top.right() - cw - 7 * k - fh * 0.8, top.top() + 1 * k, fh * 0.8, fh), self.streak)
            cw += fh * 0.8 + 9 * k
        name = self._elide(self.course.name, 23 * k, 600, head.width() - 2 * pad - cw - 14 * k, "display")
        self._text(p, top, name, 23 * k, 600, T.TEXT, kind="display")
        self._text(p, top, clock_txt, 17 * k, 500, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)
        big = L.km(live.done)
        base = QRectF(head.left() + pad, head.top() + 46 * k, head.width() - 2 * pad, 46 * k)
        self._text(p, base, big, 40 * k, 700, T.TEXT, Qt.AlignLeft | Qt.AlignBottom, "display")
        bw = self._width(big, 40 * k, 700, "display")
        self._text(p, base.adjusted(bw + 8 * k, 0, 0, -5 * k), f"/ {L.km(live.total)} km", 19 * k, 500, T.TEXT2,
                   Qt.AlignLeft | Qt.AlignBottom)
        self._text(p, base.adjusted(0, 0, 0, -5 * k), f"{live.frac * 100:.0f} %", 19 * k, 600, T.ACCENT2,
                   Qt.AlignRight | Qt.AlignBottom)
        track = QRectF(head.left() + pad, head.bottom() - 20 * k, head.width() - 2 * pad, 7 * k)
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#ffffff", 0.10))
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        if live.frac > 0:
            fill = QRectF(track.left(), track.top(), max(track.height(), track.width() * live.frac), track.height())
            g = QLinearGradient(track.topLeft(), track.topRight())
            g.setColorAt(0, QColor(T.ACCENT))
            g.setColorAt(1, QColor(T.ACCENT2))
            p.setBrush(g)
            p.drawRoundedRect(fill, track.height() / 2, track.height() / 2)

        gauge = QRectF(r.left(), head.bottom() + gap, r.width(), 268 * k)
        self._glass(p, gauge, k)
        self._gauge(p, live, gauge, k)

        tiles = self._tiles(live)
        rows = (len(tiles) + 1) // 2
        top = gauge.bottom() + gap
        th = min((158 if self.kid else 98) * k, (r.bottom() - top - gap * (rows - 1)) / rows)
        tw = (r.width() - gap) / 2
        for n, tile in enumerate(tiles):
            wide = n == len(tiles) - 1 and len(tiles) % 2 == 1
            box = QRectF(r.left() + (n % 2) * (tw + gap), top + (n // 2) * (th + gap), r.width() if wide else tw, th)
            self._tile(p, box, k, *tile)

    def _gauge(self, p: QPainter, live: L.Live, r: QRectF, k: float) -> None:
        """Fartsmåler: bue som fylles og skifter farge med farten, med tallet i midten."""
        top_speed = max(12.0, math.ceil(live.target * 1.8 / 4) * 4)
        c = QPointF(r.center().x(), r.top() + 146 * k)
        rad = 108 * k
        arc = QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad)
        start, sweep = 215.0, 250.0
        pen = QPen(qc("#ffffff", 0.09), 15 * k)
        pen.setCapStyle(Qt.RoundCap)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawArc(arc, round(start * 16), round(-sweep * 16))
        f = max(0.0, min(1.0, live.speed / top_speed))
        if f > 0.004:
            lead = 30.0                 # sømmen i fargehjulet legges litt før buen begynner
            g = QConicalGradient(c, start + lead)
            g.setColorAt(1, T.speed_color(0))
            for n in range(11):         # fargen følger buen med klokka
                g.setColorAt(1 - (lead + sweep * n / 10) / 360, T.speed_color(top_speed * n / 10))
            g.setColorAt(0, T.speed_color(top_speed))
            for width, alpha in ((27 * k, 0.16), (15 * k, 1.0)):
                pen = QPen(QBrush(g), width)
                pen.setCapStyle(Qt.RoundCap)
                p.setOpacity(alpha)
                p.setPen(pen)
                p.drawArc(arc, round(start * 16), round(-sweep * f * 16))
            p.setOpacity(1.0)

        def point(frac: float, radius: float) -> QPointF:
            a = math.radians(start - sweep * frac)
            return QPointF(c.x() + radius * math.cos(a), c.y() - radius * math.sin(a))

        step = 2 if top_speed <= 16 else 4
        v = 0.0
        while v <= top_speed + 1e-6:
            major = v % (2 * step) == 0
            p.setPen(QPen(qc("#ffffff", 0.5 if major else 0.22), (2 if major else 1.4) * k))
            p.drawLine(point(v / top_speed, rad - 14 * k), point(v / top_speed, rad - (23 if major else 19) * k))
            if major:
                pt = point(v / top_speed, rad + 24 * k)
                self._text(p, QRectF(pt.x() - 20 * k, pt.y() - 10 * k, 40 * k, 20 * k), f"{v:g}", 12 * k, 500,
                           T.TEXT3, Qt.AlignCenter)
            v += step
        if 0 < live.target <= top_speed:    # farten ruta ble startet med: hvit strek tvers over buen
            pen = QPen(QColor("#ffffff"), 3 * k)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(point(live.target / top_speed, rad - 10 * k), point(live.target / top_speed, rad + 10 * k))

        col = T.speed_color(live.speed) if live.speed > 0 else QColor(T.TEXT3)
        value = U.fmt(live.speed, True) if live.speed > 0 else "–"
        self._text(p, QRectF(r.left(), c.y() - 60 * k, r.width(), 88 * k), value, 76 * k, 700,
                   mix(col, "#ffffff", 0.55), Qt.AlignCenter, "display")
        self._text(p, QRectF(r.left(), c.y() + 30 * k, r.width(), 24 * k), U.unit(), 17 * k, 500, T.TEXT2,
                   Qt.AlignCenter)
        other = "" if live.speed <= 0 else (f"{U.kmh_text(live.speed, True)} km/t" if U.is_pace()
                                            else f"{U.pace_text(live.speed)} min/km")
        self._text(p, QRectF(r.left(), c.y() + 58 * k, r.width(), 26 * k), other, 19 * k, 600, T.TEXT,
                   Qt.AlignCenter)
        pad = 20 * k
        foot = QRectF(r.left() + pad, r.bottom() - 50 * k, r.width() - 2 * pad, 40 * k)
        self._text(p, QRectF(foot.left(), foot.top(), foot.width(), 16 * k), "SNITT", 11.5 * k, 600, T.TEXT3)
        self._text(p, QRectF(foot.left(), foot.top() + 16 * k, foot.width(), 24 * k),
                   U.text(live.avg, True) if live.avg > 0 else "–", 17 * k, 600, T.TEXT)
        self._text(p, QRectF(foot.left(), foot.top(), foot.width(), 16 * k), "SATT", 11.5 * k, 600, T.TEXT3,
                   Qt.AlignRight | Qt.AlignVCenter)
        self._text(p, QRectF(foot.left(), foot.top() + 16 * k, foot.width(), 24 * k), U.text(live.target, True),
                   17 * k, 600, T.TEXT, Qt.AlignRight | Qt.AlignVCenter)

    def _tiles(self, live: L.Live) -> list[tuple]:
        """(ledetekst, verdi, undertekst, farge, ikon) for hver rute med tall."""
        best = self.best_own.seconds if self.best_own else None
        medal = GM.medal(live.finish, best)     # medaljen løperen ligger an til
        hint = GM.medal_hint(medal, best, L.clock)
        clock = ("TID", L.clock(live.elapsed), f"igjen {L.clock(live.left)}", T.ACCENT2, Icon.STOPWATCH)
        stars = ("STJERNER", str(min(len(self.star_pos), GM.stars(live.done))), f"av {len(self.star_pos)}", T.INC,
                 "★")
        if self.kid:
            return [clock, stars,
                    ("MÅL", meters(max(0.0, live.total - live.done)), "igjen", T.GREEN, Icon.FLAG),
                    ("MEDALJE", GM.MEDAL_NAME[medal], hint, GM.MEDAL_COLOR[medal], "medal:" + medal)]
        out = [clock,
               ("ANTATT SLUTTID", L.clock(live.finish), hint, T.ACCENT, "medal:" + medal),
               ("STIGNING", f"{L.num(live.incline)} %", f"terreng {live.grade:+.1f} %".replace(".", ","), T.INC, "◢")]
        if live.next:
            inc, dist = live.next
            steeper = inc > live.incline + 0.01
            out.append(("NESTE", f"{L.num(inc)} %", f"om {meters(dist)}", T.UP if steeper else T.DOWN,
                        "▲" if steeper else "▼"))
        else:
            out.append(("MÅL", meters(max(0.0, live.total - live.done)), "igjen", T.GREEN, Icon.FLAG))
        c = self.course
        out.append(("HØYDE", f"{live.ele:.0f} moh.", f"{c.lowest:.0f}–{c.highest:.0f} moh. i ruta", T.ACCENT2,
                    Icon.CHART))
        out.append(("HØYDEMETER", f"{live.climbed:.0f} m", f"av {live.ascent:.0f} m", T.UP, Icon.UP))
        out.append(stars)
        if live.pulse:
            out.append(("PULS", str(live.pulse), "slag/min", T.RED, "♥"))
        if live.kcal is not None:
            out.append(("ENERGI", f"{live.kcal:.0f}", "kcal", T.INC, "●"))
        return out

    def _tile(self, p: QPainter, r: QRectF, k: float, caption: str, value: str, sub: str, color: str,
              glyph: str) -> None:
        self._glass(p, r, k)
        pad = 16 * k
        tight = r.height() < 84 * k
        big = r.height() > 130 * k          # barnevisning: få, store ruter
        k2 = k * 1.45 if big else k         # teksten i ruta
        self._text(p, QRectF(r.left() + pad, r.top() + (8 if tight else 11) * k2, r.width() - 2 * pad, 16 * k2),
                   caption, 11.5 * k2, 600, T.TEXT3)
        mark = QRectF(r.right() - pad - 20 * k2, r.top() + (8 if tight else 11) * k2, 20 * k2, 18 * k2)
        if glyph.startswith("medal:"):
            paint_medal(p, mark.adjusted(-6 * k2, -3 * k2, 4 * k2, 9 * k2), glyph[6:])
        elif glyph == "★":
            paint_star(p, mark.center(), 10.5 * k2)
        elif glyph in "◢▲▼●♥":
            self._shape(p, glyph, mark, QColor(color))
        else:
            self._text(p, mark, glyph, 16 * k2, 400, color, Qt.AlignCenter, "icon")
        px = (26 if tight else 31) * k2
        while px > 14 * k and self._width(value, px, 650, "display") > r.width() - 2 * pad:
            px -= 2 * k
        self._text(p, QRectF(r.left() + pad, r.top() + (24 if tight else 29) * k2, r.width() - 2 * pad, 38 * k2),
                   value, px, 650, T.TEXT, kind="display")
        if sub:
            px = (15.5 if big else 13.5) * k
            self._text(p, QRectF(r.left() + pad, r.bottom() - (24 if tight else 29) * k - (4 * k if big else 0),
                                 r.width() - 2 * pad, 22 * k),
                       self._elide(sub, px, 500, r.width() - 2 * pad), px, 500, T.TEXT2)

    @staticmethod
    def _shape(p: QPainter, sym: str, r: QRectF, col: QColor) -> None:
        s = min(r.width(), r.height())
        r = QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s)
        left, right, top, bottom, mid = r.left(), r.right(), r.top(), r.bottom(), r.center().x()
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        if sym == "●":
            p.drawEllipse(r.center(), s * 0.34, s * 0.34)
            return
        if sym == "♥":
            path = QPainterPath()
            path.moveTo(mid, bottom - s * 0.05)
            path.cubicTo(left - s * 0.25, top + s * 0.45, left + s * 0.2, top - s * 0.15, mid, top + s * 0.28)
            path.cubicTo(right - s * 0.2, top - s * 0.15, right + s * 0.25, top + s * 0.45, mid, bottom - s * 0.05)
            p.drawPath(path)
            return
        pts = {"▲": [(mid, top + s * 0.1), (right, bottom - s * 0.08), (left, bottom - s * 0.08)],
               "▼": [(left, top + s * 0.1), (right, top + s * 0.1), (mid, bottom - s * 0.08)],
               "◢": [(right, top + s * 0.08), (right, bottom - s * 0.06), (left, bottom - s * 0.06)]}[sym]
        pen = QPen(col, s * 0.12)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        shape = QPolygonF([QPointF(x, y) for x, y in pts])
        p.save()
        p.translate(r.center())
        p.scale(0.84, 0.84)
        p.translate(-r.center())
        p.drawPolygon(shape)
        p.restore()

    # ---- høyre: ghost, oversiktskart og kilometertider
    def _right(self, p: QPainter, live: L.Live, d: float, r: QRectF, k: float) -> None:
        gap = 12 * k
        y = r.top()
        box = QRectF(r.left(), y, r.width(), (226 if self.ghost else 104) * k)
        self._ghost_panel(p, live, box, k)
        y = box.bottom() + gap
        if self.follow and r.bottom() - y > 330 * k:
            mini = QRectF(r.left(), y, r.width(), 232 * k)
            self._mini(p, live, d, mini, k)
            y = mini.bottom() + gap
        if not self.kid and r.bottom() - y > 96 * k:
            rows = max(3, len(self._split_rows()))
            self._split_panel(p, QRectF(r.left(), y, r.width(), min(r.bottom() - y, (50 + 30 * rows) * k)), k)

    def _ghost_panel(self, p: QPainter, live: L.Live, r: QRectF, k: float) -> None:
        pad = 20 * k
        ghost = self.ghost
        ahead = None
        if ghost and live.elapsed > 0:
            ahead = (live.ghost_dt < 0) if live.ghost_dt is not None and abs(live.ghost_dt) >= 0.5 else \
                (live.ghost_dm > 0 if abs(live.ghost_dm or 0.0) >= 1.0 else None)
        col = T.GREEN if ahead else T.UP if ahead is False else T.TEXT
        self._glass(p, r, k, tint=col if ahead is not None else None, strength=0.10 if ahead is not None else 0.0)
        icon = QRectF(r.left() + pad, r.top() + 15 * k, 20 * k, 22 * k)
        paint_ghost(p, icon, qc("#ffffff", 0.92 if ghost else 0.4))
        line = QRectF(icon.right() + 9 * k, r.top() + 14 * k, r.right() - pad - icon.right() - 9 * k, 24 * k)
        if not ghost:
            any_runs = any(self.options.values())
            self._text(p, line, "GHOST ER AV" if any_runs else "GHOST", 11.5 * k, 600, T.TEXT3)
            text = (("Trykk G for å løpe mot et tidligere løp av ruta.",) if any_runs else
                    ("Ingen tidligere løp av denne ruta.", "Dette løpet blir ghost neste gang."))
            for n, row in enumerate(text):
                self._text(p, QRectF(r.left() + pad, r.top() + (44 + n * 22) * k, r.width() - 2 * pad, 22 * k), row,
                           14.5 * k, 500, T.TEXT2)
            return
        was = ghost.plain                   # løpet slik det ble løpt, uten forsprang
        result = L.clock(was.seconds) if was.complete else f"stoppet på {meters(was.meters)}"
        name = f"{self.rival} · {GHOST_NAME[self.mode].split()[0]}" if self.rival else GHOST_NAME[self.mode]
        what = self._elide(f"{name.upper()}  ·  {L.day(ghost.start)}", 11.5 * k, 600,
                           line.width() - self._width(result, 13.5 * k, 600) - 8 * k)
        self._text(p, line, what, 11.5 * k, 600, T.TEXT3)
        self._text(p, line, result, 13.5 * k, 600, T.TEXT2, Qt.AlignRight | Qt.AlignVCenter)

        mid = QRectF(r.left() + pad, r.top() + 44 * k, r.width() - 2 * pad, 76 * k)
        if live.elapsed <= 0:
            if self.lead:
                text = (f"Du starter {self.lead:.0f} m foran" if self.lead > 0
                        else f"Ghosten starter {-self.lead:.0f} m foran")
                self._text(p, mid, self._elide(text, 22 * k, 650, mid.width(), "display"), 22 * k, 650, T.TEXT2,
                           kind="display")
            else:
                self._text(p, mid, "Starter likt", 30 * k, 650, T.TEXT2, kind="display")
        else:
            has_time = live.ghost_dt is not None
            big = L.signed(live.ghost_dt) if has_time else f"{abs(live.ghost_dm):.0f} m"
            self._text(p, mid, big, 62 * k, 700, col, Qt.AlignLeft | Qt.AlignVCenter, "display")
            word = "foran" if ahead else "bak" if ahead is False else "likt"
            self._text(p, QRectF(mid.left(), mid.top() + 6 * k, mid.width(), 30 * k), word, 22 * k, 650, col,
                       Qt.AlignRight | Qt.AlignVCenter)
            small = f"{abs(live.ghost_dm):.0f} m" if has_time else "ghosten kom ikke lenger"
            self._text(p, QRectF(mid.left(), mid.top() + 38 * k, mid.width(), 26 * k), small, 16 * k, 500, T.TEXT2,
                       Qt.AlignRight | Qt.AlignVCenter)
        self._duel(p, live, QRectF(r.left() + pad, r.bottom() - 84 * k, r.width() - 2 * pad, 66 * k), col, k)

    def _duel(self, p: QPainter, live: L.Live, r: QRectF, col: str, k: float) -> None:
        """Ghosten står i midten. Du ligger til høyre når du er foran og til venstre når du er bak."""
        dm = live.ghost_dm or 0.0
        span = next((s for s in (25, 50, 100, 200, 400, 800, 1600, 3200) if abs(dm) <= s * 0.9), 6400)
        y = r.top() + 26 * k
        track = QRectF(r.left(), y - 3 * k, r.width(), 6 * k)
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#ffffff", 0.10))
        p.drawRoundedRect(track, 3 * k, 3 * k)
        cx = r.center().x()
        x = cx + max(-1.0, min(1.0, dm / span)) * (r.width() / 2 - 12 * k)
        if abs(x - cx) > 1:
            g = QLinearGradient(cx, 0, x, 0)
            g.setColorAt(0, qc(col, 0.15))
            g.setColorAt(1, qc(col, 0.95))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(min(cx, x), y - 3 * k, abs(x - cx), 6 * k), 3 * k, 3 * k)
        for frac in (-1.0, -0.5, 0.5, 1.0):
            tx = cx + frac * (r.width() / 2 - 12 * k)
            p.setPen(QPen(qc("#ffffff", 0.22), 1.2 * k))
            p.drawLine(QPointF(tx, y + 7 * k), QPointF(tx, y + 12 * k))
        gs = 22 * k
        paint_ghost(p, QRectF(cx - gs / 2, y - gs * 0.62, gs, gs * 1.1), qc("#ffffff", 0.88))
        p.setPen(QPen(QColor("#ffffff"), 2.6 * k))
        p.setBrush(QColor(T.ACCENT2))
        p.drawEllipse(QPointF(x, y), 9 * k, 9 * k)
        for frac, txt, align in ((-1.0, f"{span} m bak", Qt.AlignLeft), (1.0, f"{span} m foran", Qt.AlignRight)):
            self._text(p, QRectF(r.left(), y + 16 * k, r.width(), 18 * k), txt, 11.5 * k, 500, T.TEXT3,
                       align | Qt.AlignVCenter)

    def _mini(self, p: QPainter, live: L.Live, d: float, r: QRectF, k: float) -> None:
        """Hele ruta i et lite kart, så du ser hvor i løypa du er."""
        self._glass(p, r, k)
        inner = r.adjusted(5 * k, 5 * k, -5 * k, -5 * k)
        inner = QRectF(round(inner.left()), round(inner.top()), round(inner.width()), round(inner.height()))
        zoom, ox, oy = self._fit(QRectF(0, 0, inner.width(), inner.height()), 22 * k, 15)
        ox, oy = round(ox), round(oy)
        pts = self._points(zoom)
        key = (inner.width(), inner.height(), self.devicePixelRatioF(), zoom, ox, oy, self.source,
               self.tiles.loaded, self.tiles.errors)
        if self._mini_pm is None or self._mini_key != key:
            self._mini_pm, self._mini_key = self._layer(inner.width(), inner.height()), key
            q = QPainter(self._mini_pm)
            q.setRenderHint(QPainter.Antialiasing)
            q.setRenderHint(QPainter.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, inner.width(), inner.height()), 14 * k, 14 * k)
            q.setClipPath(clip)
            self.tiles.paint(q, self.source, zoom, ox, oy, inner.width(), inner.height())
            q.fillRect(QRectF(0, 0, inner.width(), inner.height()), QColor(8, 10, 16, 120))
            q.setBrush(Qt.NoBrush)
            self._stroke(q, self._poly(pts, ox, oy, None), qc("#ffffff", 0.85), 2.6 * k)
            q.end()
        p.save()
        p.translate(inner.topLeft())
        p.drawPixmap(0, 0, self._mini_pm)
        x, y, i = self._at(zoom, d)
        p.setBrush(Qt.NoBrush)
        self._stroke(p, self._poly(pts[:i + 1] + [(x, y)], ox, oy, None), QColor(T.ACCENT2), 3.4 * k)
        if self.ghost and live.ghost_at is not None:
            gx, gy, _ = self._at(zoom, live.ghost_at)
            gs = 15 * k
            paint_ghost(p, QRectF(gx - ox - gs / 2, gy - oy - gs * 0.9, gs, gs * 1.1), qc("#ffffff", 0.95))
        p.setPen(QPen(QColor("#ffffff"), 2.2 * k))
        p.setBrush(QColor(T.ACCENT2))
        p.drawEllipse(QPointF(x - ox, y - oy), 6 * k, 6 * k)
        p.restore()
        credit = SOURCES[self.source][2]
        cw = self._width(credit, 10.5 * k, 500) + 12 * k
        box = QRectF(inner.right() - cw - 5 * k, inner.bottom() - 21 * k, cw, 16 * k)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(GLASS, 0.7))
        p.drawRoundedRect(box, 8 * k, 8 * k)
        self._text(p, box, credit, 10.5 * k, 500, T.TEXT2, Qt.AlignCenter)

    def _split_rows(self) -> list:
        track = self.state.track
        if len(track) != self._splits_at:       # motoren logger omtrent en gang i sekundet
            self._splits_at = len(track)
            self._splits = L.splits(list(track), self.ghost.plain if self.ghost else None)
        return self._splits

    def _split_panel(self, p: QPainter, r: QRectF, k: float) -> None:
        self._glass(p, r, k)
        pad = 20 * k
        head = QRectF(r.left() + pad, r.top() + 12 * k, r.width() - 2 * pad, 20 * k)
        self._text(p, head, "KILOMETER", 11.5 * k, 600, T.TEXT3)
        if self.ghost:
            self._text(p, head, "MOT GHOST", 11.5 * k, 600, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)
        rows = self._split_rows()
        row_h = 30 * k
        room = int((r.bottom() - head.bottom() - 12 * k) // row_h)
        if not rows:
            self._text(p, QRectF(r.left() + pad, head.bottom() + 6 * k, r.width() - 2 * pad, row_h),
                       "Tidene kommer etter hvert som du løper.", 14 * k, 500, T.TEXT2)
            return
        rows = rows[-room:] if room > 0 else []
        whole = [s.seconds for s in rows if not s.open]
        fast = min(whole) if whole else 0.0
        span = max(max(whole) - fast, 20.0) if whole else 1.0       # små forskjeller skal se små ut
        y = head.bottom() + 6 * k
        for s in rows:
            line = QRectF(r.left() + pad, y, r.width() - 2 * pad, row_h)
            dim = T.TEXT2 if s.open else T.TEXT
            self._text(p, QRectF(line.left(), y, 34 * k, row_h), str(s.km), 16 * k, 650, T.TEXT3 if s.open else T.TEXT2)
            self._text(p, QRectF(line.left() + 34 * k, y, 70 * k, row_h), L.clock(s.seconds), 17 * k, 650, dim,
                       kind="display")
            bar = QRectF(line.left() + 108 * k, y + row_h / 2 - 3 * k, line.width() - 108 * k - 74 * k, 6 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.07))
            p.drawRoundedRect(bar, 3 * k, 3 * k)
            if s.open:
                frac, col = s.meters / 1000.0, qc(T.ACCENT2, 0.55)
            else:                               # raskeste kilometer fyller hele feltet
                frac = 1.0 - 0.55 * (s.seconds - fast) / span
                col = mix(T.ACCENT, T.ACCENT2, frac)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(bar.height(), bar.width() * frac), bar.height()),
                              3 * k, 3 * k)
            if s.open:
                self._text(p, line, f"{s.meters:.0f} m", 13.5 * k, 500, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)
            elif s.delta is not None:
                col = T.GREEN if s.delta < -0.5 else T.UP if s.delta > 0.5 else T.TEXT2
                self._text(p, line, L.signed(s.delta), 16 * k, 650, col, Qt.AlignRight | Qt.AlignVCenter)
            y += row_h

    # ---- nederst: høydeprofilen
    def _profile_pixmap(self, size, k: float) -> QPixmap:
        """Terrenget farget etter hvor bratt det er, med stigningen mølla får som trappelinje øverst."""
        dpr = self.devicePixelRatioF()
        key = (round(size.width()), round(size.height()), round(k, 3), dpr)
        if self._prof_pm is not None and self._prof_key == key:
            return self._prof_pm
        w, h = size.width(), size.height()
        pm = QPixmap(round(w * dpr), round(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        prof, total = self.course.prof, self.course.total
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        lane = 24 * k
        base = h - 20 * k
        top = lane + 12 * k
        if len(prof.dist) >= 2 and total > 0:
            lo, hi = min(prof.ele), max(prof.ele)
            if hi - lo < 20:        # flate ruter skal ikke se ut som fjell
                lo, hi = (hi + lo) / 2 - 10, (hi + lo) / 2 + 10

            def y_of(e: float) -> float:
                return base - 4 * k - (e - lo) / (hi - lo) * (base - 4 * k - top)

            stride = max(1, round(len(prof.dist) / max(40.0, w / 2.5)))
            idx = list(range(0, len(prof.dist) - 1, stride)) + [len(prof.dist) - 1]
            line = QPainterPath()
            p.setPen(Qt.NoPen)
            for a, b in zip(idx, idx[1:]):
                x0, x1 = prof.dist[a] / total * w, prof.dist[b] / total * w
                y0, y1 = y_of(prof.ele[a]), y_of(prof.ele[b])
                col = grade_color(prof.grade_at((prof.dist[a] + prof.dist[b]) / 2, 80.0))
                g = QLinearGradient(0, min(y0, y1), 0, base)
                g.setColorAt(0, QColor(col.red(), col.green(), col.blue(), 225))
                g.setColorAt(1, QColor(col.red(), col.green(), col.blue(), 40))
                p.setBrush(g)
                p.drawPolygon(QPolygonF([QPointF(x0, y0), QPointF(x1 + 0.6, y1), QPointF(x1 + 0.6, base),
                                         QPointF(x0, base)]))
                if a == 0:
                    line.moveTo(x0, y0)
                line.lineTo(x1, y1)
            pen = QPen(qc("#ffffff", 0.92), 2 * k)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.drawPath(line)
        parts = self.course.parts
        if parts and total > 0:
            peak = max(1.0, max(inc for _, _, inc in parts))
            steps = QPainterPath()
            for n, (a, b, inc) in enumerate(parts):
                y = lane - inc / peak * (lane - 5 * k)
                if n == 0:
                    steps.moveTo(a / total * w, y)
                else:
                    steps.lineTo(a / total * w, y)
                steps.lineTo(min(b, total) / total * w, y)
            under = QPainterPath(steps)
            under.lineTo(w, lane + 1)
            under.lineTo(0, lane + 1)
            under.closeSubpath()
            p.fillPath(under, qc(T.INC, 0.16))
            pen = QPen(QColor(T.INC), 2 * k)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.drawPath(steps)
        p.setPen(QPen(qc("#ffffff", 0.16), 1))
        p.drawLine(QPointF(0, base + 0.5), QPointF(w, base + 0.5))
        if total > 0:
            every = next((s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50) if total / 1000 / s <= 12), 100)
            p.setFont(self._font(11.5 * k, 500))
            n = 1
            while n * every * 1000 < total - 1:
                x = n * every * 1000 / total * w
                p.setPen(QPen(qc("#ffffff", 0.18), 1))
                p.drawLine(QPointF(x, base), QPointF(x, base + 4 * k))
                p.setPen(QColor(T.TEXT3))
                p.drawText(QRectF(x - 30 * k, base + 4 * k, 60 * k, 16 * k), Qt.AlignCenter,
                           f"{round(n * every, 2):g}".replace(".", ","))
                n += 1
        p.end()
        self._prof_pm, self._prof_key = pm, key
        return pm

    def _profile(self, p: QPainter, live: L.Live, d: float, r: QRectF, k: float) -> None:
        self._glass(p, r, k)
        side = 86 * k
        plot = QRectF(r.left() + side, r.top() + 12 * k, r.width() - side - 22 * k, r.height() - 20 * k)
        pm = self._profile_pixmap(plot.size(), k)
        lane = 24 * k
        peak = max([1.0] + [inc for _, _, inc in self.course.parts])
        self._text(p, QRectF(r.left(), plot.top(), side - 10 * k, lane), f"mølle {L.num(peak)} %", 11.5 * k, 600,
                   T.INC, Qt.AlignRight | Qt.AlignVCenter)
        c = self.course
        self._text(p, QRectF(r.left(), plot.top() + lane + 8 * k, side - 10 * k, 18 * k), f"{c.highest:.0f} moh.",
                   11.5 * k, 500, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)
        self._text(p, QRectF(r.left(), plot.bottom() - 40 * k, side - 10 * k, 18 * k), f"{c.lowest:.0f} moh.",
                   11.5 * k, 500, T.TEXT3, Qt.AlignRight | Qt.AlignVCenter)
        self._text(p, QRectF(r.left(), plot.bottom() - 18 * k, side - 10 * k, 16 * k), "km", 11.5 * k, 500, T.TEXT3,
                   Qt.AlignRight | Qt.AlignVCenter)
        total = c.total or 1.0
        x = plot.left() + min(1.0, max(0.0, d / total)) * plot.width()
        p.setOpacity(0.36)
        p.drawPixmap(plot.topLeft(), pm)
        p.setOpacity(1.0)
        p.save()
        p.setClipRect(QRectF(plot.left(), plot.top(), x - plot.left(), plot.height()))
        p.drawPixmap(plot.topLeft(), pm)
        p.restore()

        base = plot.bottom() - 20 * k
        top = plot.top() + lane + 12 * k
        lo, hi = c.lowest, c.highest
        if hi - lo < 20:
            lo, hi = (hi + lo) / 2 - 10, (hi + lo) / 2 + 10

        def y_of(dist: float) -> float:
            return base - 4 * k - (c.prof.ele_at(dist) - lo) / (hi - lo) * (base - 4 * k - top)

        if self.ghost and live.ghost_at is not None:
            gx = plot.left() + min(1.0, live.ghost_at / total) * plot.width()
            gy = y_of(live.ghost_at)
            p.setPen(QPen(qc("#ffffff", 0.45), 1.4 * k, Qt.DashLine))
            p.drawLine(QPointF(gx, gy), QPointF(gx, base))
            gs = 20 * k
            paint_ghost(p, QRectF(gx - gs / 2, gy - gs * 1.25, gs, gs * 1.1), qc("#ffffff", 0.92))
        y = y_of(d)
        p.setPen(QPen(QColor("#ffffff"), 2 * k))
        p.drawLine(QPointF(x, plot.top() + 2 * k), QPointF(x, base))
        glow = QRadialGradient(QPointF(x, y), 18 * k)
        glow.setColorAt(0, qc(T.ACCENT2, 0.6))
        glow.setColorAt(1, qc(T.ACCENT2, 0.0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(x, y), 18 * k, 18 * k)
        p.setPen(QPen(QColor("#ffffff"), 2.6 * k))
        p.setBrush(QColor(T.ACCENT2))
        p.drawEllipse(QPointF(x, y), 7.5 * k, 7.5 * k)

    # ---- midt på: nedtelling, ferdig og feil
    def _phase(self, p: QPainter, live: L.Live, free: QRectF, k: float, now: float) -> None:
        st = self.state
        ph = st.phase
        if ph == "running":
            return
        c = QPointF(free.center().x(), free.center().y() - 10 * k)
        if ph == "countdown":
            p.fillRect(self.rect(), QColor(6, 8, 12, 110))
            rad = 150 * k
            p.setPen(Qt.NoPen)
            p.setBrush(qc(GLASS, 0.82))
            p.drawEllipse(c, rad + 26 * k, rad + 26 * k)
            ring = QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad)
            pen = QPen(qc("#ffffff", 0.10), 10 * k)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.drawEllipse(ring)
            part = st.countdown - math.floor(st.countdown - 1e-6)     # hvert sekund tømmer ringen
            pen = QPen(QColor(T.GREEN), 10 * k)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, 90 * 16, round(360 * 16 * min(1.0, max(0.0, part))))
            self._text(p, QRectF(c.x() - rad, c.y() - rad + 34 * k, 2 * rad, 30 * k), "Starter om", 20 * k, 500,
                       T.TEXT2, Qt.AlignCenter)
            self._text(p, QRectF(c.x() - rad, c.y() - 82 * k, 2 * rad, 170 * k), str(math.ceil(st.countdown)),
                       150 * k, 700, T.GREEN, Qt.AlignCenter, "display")
            first = st.segs[0]
            self._text(p, QRectF(c.x() - rad, c.y() + rad - 66 * k, 2 * rad, 28 * k),
                       f"{U.text(first.speed, True)}  ·  {L.num(first.incline or 0.0)} %", 18 * k, 600, T.TEXT,
                       Qt.AlignCenter)
            return
        if ph in PHASE_TEXT:
            self._card(p, c, k, [(PHASE_TEXT[ph], 30, 650, T.TEXT)], T.GREEN if ph == "starting" else None)
            return
        rows = []
        tint = None
        stats = (f"{L.clock(live.elapsed)}  ·  {L.km(live.done)} km  ·  {U.text(live.avg, True)}"
                 if live.elapsed > 0 else "")
        if ph == "done":
            tint = T.GREEN
            rows.append(("Ferdig!", 56, 700, T.GREEN))
            rows.append((stats, 24, 600, T.TEXT))
            rows += self._verdict(st)
            shown = self.rewards[:6]
            rows += [(text, 20, 600, col, icon) for icon, text, col in shown]
            if len(self.rewards) > len(shown):
                rows.append((f"og {len(self.rewards) - len(shown)} til", 16, 500, T.TEXT2))
        elif ph == "stopped":
            rows.append(("Løpet er stoppet", 40, 700, T.TEXT))
            if stats:
                rows.append((stats, 22, 600, T.TEXT2))
        elif ph == "lost":
            tint = T.RED
            rows.append(("Mistet forbindelsen", 40, 700, T.RED))
            rows.append(("Mølla går videre. Styr den med knappene på mølla.", 20, 500, T.TEXT))
        else:
            tint = T.RED
            rows.append(("Feil", 40, 700, T.RED))
            rows.append(((st.message or "Ukjent feil")[:90], 18, 500, T.TEXT))
        rows.append(("Esc lukker visningen", 15, 500, T.TEXT3))
        self._card(p, c, k, rows, tint)

    def _verdict(self, st) -> list[tuple]:
        """Hvordan løpet gikk: medaljen mot din egen bestetid, og hvem som kom først av deg og ghosten."""
        best = self.best_own
        mine = G.finish_time(st.track, self.course.total) or st.elapsed
        medal = ("medal", GM.medal(mine, best.seconds if best else None))
        mate = self.ghost if self.rival and self.ghost and self.ghost.complete else None
        if best is None:
            rows = [("Første fullførte løp av denne ruta", 20, 600, T.TEXT2, medal)]
        elif mine < best.seconds - 0.5:
            rows = [(f"Ny bestetid! {L.clock(best.seconds - mine)} raskere enn den forrige beste", 22, 650, T.INC,
                     medal)]
        else:
            ref, name = (self.ghost, GHOST_NAME[self.mode].lower()) \
                if self.ghost and self.ghost.complete and not self.rival else (best, "beste løp")
            diff = mine - ref.seconds
            if abs(diff) < 0.5:
                rows = [(f"Akkurat like fort som {name}", 22, 650, T.TEXT, medal)]
            else:
                rows = [(f"{L.clock(abs(diff))} {'raskere' if diff < 0 else 'saktere'} enn {name}", 22, 650,
                         T.GREEN if diff < 0 else T.UP, medal)]
        if mate:                            # mot en annen løper: hvem kom først, forspranget medregnet
            diff = mine - mate.seconds
            text = (f"Likt med {self.rival} i mål" if abs(diff) < 0.5 else
                    f"Du slo {self.rival} med {L.clock(-diff)}" if diff < 0 else
                    f"{self.rival} kom {L.clock(diff)} før deg i mål")
            if self.lead:
                text += f" ({abs(self.lead):.0f} m forsprang til {'deg' if self.lead > 0 else self.rival})"
            rows.append((text, 20, 600, T.GREEN if diff < -0.5 else T.TEXT2, ("ghost",)))
        return rows

    def _icon(self, p: QPainter, r: QRectF, icon: tuple) -> None:
        """Det lille bildet foran ei linje på «Ferdig!»: medalje, stjerne, flamme, ghost eller en figur."""
        kind = icon[0]
        side = min(r.width(), r.height())
        if kind == "medal":
            paint_medal(p, r, icon[1])
        elif kind == "star":
            paint_star(p, r.center(), side * 0.46)
        elif kind == "flame":
            paint_flame(p, QRectF(r.center().x() - side * 0.38, r.center().y() - side * 0.5, side * 0.76, side),
                        icon[1], number=False)
        elif kind == "ghost":
            paint_ghost(p, QRectF(r.center().x() - side * 0.36, r.center().y() - side * 0.42, side * 0.72,
                                  side * 0.80), qc("#ffffff", 0.92))
        elif kind == "emoji":
            paint_emoji(p, r, icon[1])

    def _card(self, p: QPainter, c: QPointF, k: float, rows: list[tuple], tint: str | None) -> None:
        """Kortet midt på skjermen. Hver linje er (tekst, størrelse, vekt, farge) og kanskje et ikon foran."""
        rows = [(tuple(r) + (None,))[:5] for r in rows if r[0]]
        heights = [px * 1.5 * k for _, px, _, _, _ in rows]

        def lead(px: float, icon) -> float:
            return px * 1.6 * k if icon else 0.0

        widths = [self._width(t, px * k, wt, "display") for t, px, wt, _, _ in rows]
        width = max(tw + lead(px, icon) for tw, (_, px, _, _, icon) in zip(widths, rows)) + 90 * k
        height = sum(heights) + 56 * k
        box = QRectF(c.x() - width / 2, c.y() - height / 2, width, height)
        self._glass(p, box, k, 0.90, tint, 0.14 if tint else 0.0)
        y = box.top() + 28 * k
        for (text, px, weight, col, icon), rh, tw in zip(rows, heights, widths):
            x = c.x() - (tw + lead(px, icon)) / 2
            if icon:
                self._icon(p, QRectF(x, y + rh * 0.06, px * 1.3 * k, rh * 0.88), icon)
            self._text(p, QRectF(x + lead(px, icon), y, tw + 6 * k, rh), text, px * k, weight, col, kind="display")
            y += rh
