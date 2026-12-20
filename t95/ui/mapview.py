"""Kart med rute: flyttes med musa, zoomes med hjulet, og kan brukes til å tegne ei rute punkt for punkt."""

from __future__ import annotations

import math
from collections import OrderedDict

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QWidget

from ..route import Route
from . import theme as T
from .theme import Icon, font, qc
from .widgets import Button

TILE = 256
USER_AGENT = b"TreadmillRouteApp/2.1 (desktop; Qt)"
# navn, adresse, kreditering, høyeste zoom
SOURCES = {
    "topo": ("Topo (Norge)", "https://cache.kartverket.no/v1/wmts/1.0.0/topo/default/webmercator/{z}/{y}/{x}.png",
             "© Kartverket", 18),
    "osm": ("OpenStreetMap", "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "© OpenStreetMap-bidragsytere", 19),
}
MIN_ZOOM = 3
KEEP = 160          # fliser i minnet
PARALLEL = 16       # samtidige nedlastinger


def to_world(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Web Mercator: (lat, lon) -> piksler i verdenskartet på dette zoomnivået."""
    size = TILE * 2 ** zoom
    lat = max(-85.0511, min(85.0511, lat))
    s = math.sin(math.radians(lat))
    return (lon + 180) / 360 * size, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * size


def from_world(x: float, y: float, zoom: int) -> tuple[float, float]:
    size = TILE * 2 ** zoom
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / size))))
    return lat, x / size * 360 - 180


class Tiles(QObject):
    """Kartflisene: hentes fra nettet og huskes på disk og i minnet. Deles av alle kartene i programmet."""
    changed = Signal()

    def __init__(self, cache_dir: str, parent=None):
        super().__init__(parent)
        self.keep = KEEP
        self.errors = 0
        self.loaded = 0
        self._tiles: OrderedDict = OrderedDict()
        self._pending: set = set()
        self.nam = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self)
        cache.setCacheDirectory(cache_dir)
        cache.setMaximumCacheSize(300 * 1024 * 1024)
        self.nam.setCache(cache)

    def reset_counts(self) -> None:
        self.errors = self.loaded = 0

    def get(self, source: str, zoom: int, x: int, y: int) -> QPixmap | None:
        """Flisa hvis vi har den. Ellers bestilles den, og «changed» sier fra når den er kommet."""
        key = (source, zoom, x, y)
        pm = self._tiles.get(key)
        if pm is not None:
            self._tiles.move_to_end(key)
            return pm
        if key not in self._pending and len(self._pending) < PARALLEL:
            self._pending.add(key)
            req = QNetworkRequest(QUrl(SOURCES[source][1].format(z=zoom, x=x, y=y)))
            req.setRawHeader(b"User-Agent", USER_AGENT)
            req.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
            reply = self.nam.get(req)
            reply.finished.connect(lambda r=reply, k=key: self._done(r, k))
        return None

    def _done(self, reply: QNetworkReply, key: tuple) -> None:
        self._pending.discard(key)
        pm = QPixmap()
        if reply.error() == QNetworkReply.NetworkError.NoError and pm.loadFromData(reply.readAll()):
            self._tiles[key] = pm
            self.loaded += 1
        else:
            self.errors += 1
            self._tiles[key] = QPixmap()   # ikke spør på nytt med en gang
        while len(self._tiles) > self.keep:
            self._tiles.popitem(last=False)
        reply.deleteLater()
        self.changed.emit()

    def paint(self, p: QPainter, source: str, zoom: int, ox: int, oy: int, w: float, h: float) -> None:
        """Tegner kartet i feltet (0, 0, w, h). (ox, oy) er hvor i verdenskartet feltets øvre venstre hjørne er."""
        n = 2 ** zoom
        cols = range(ox // TILE, int(ox + w) // TILE + 1)
        rows = range(max(0, oy // TILE), min(n - 1, int(oy + h) // TILE) + 1)
        self.keep = max(self.keep, 3 * len(cols) * len(rows))    # store skjermer trenger flere fliser i minnet
        for ty in rows:
            for tx in cols:
                target = QRectF(tx * TILE - ox, ty * TILE - oy, TILE, TILE)
                pm = self.get(source, zoom, tx % n, ty)
                if pm is not None and not pm.isNull():
                    p.drawPixmap(target, pm, QRectF(pm.rect()))
                    continue
                for dz in range(1, 5):   # vis et grovere utsnitt mens den riktige flisa lastes
                    if zoom - dz < 0:
                        break
                    up = self._tiles.get((source, zoom - dz, (tx % n) >> dz, ty >> dz))
                    if up is not None and not up.isNull():
                        part = TILE / 2 ** dz
                        p.drawPixmap(target, up, QRectF(((tx % n) % 2 ** dz) * part, (ty % 2 ** dz) * part, part, part))
                        break


class MapView(QWidget):
    clicked = Signal(float, float)   # lat, lon: klikk i tegnemodus
    view_changed = Signal()

    def __init__(self, cache_dir: str, source: str = "topo", view: tuple | None = None, parent=None,
                 tiles: Tiles | None = None):
        super().__init__(parent)
        self.source = source if source in SOURCES else "topo"
        lat, lon, zoom = view or (64.5, 13.0, 4)
        self.lat, self.lon, self.zoom = float(lat), float(lon), int(zoom)
        self.route: Route | None = None
        self._cd: list[float] = []
        self.vertices: list[tuple] = []     # punktene brukeren har klikket (tegnemodus)
        self.pending: list[tuple] = []      # strekninger det letes etter vei for: stiplet linje så lenge
        self.draw_mode = False
        self.hover: tuple | None = None     # (lat, lon) fra høydeprofilen
        self.marker: tuple | None = None    # hvor på ruta økta er
        self._press = None
        self._dragging = False
        self._fit_wanted = False
        self.tiles = tiles or Tiles(cache_dir, self)
        self.tiles.changed.connect(self.update)

        self.setMinimumSize(200, 140)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.btn_in = Button(glyph=Icon.PLUS, tip="Zoom inn", parent=self)
        self.btn_out = Button(glyph=Icon.MINUS, tip="Zoom ut", parent=self)
        self.btn_fit = Button(glyph=Icon.FIT, tip="Vis hele ruta", parent=self)
        self.btn_in.clicked.connect(lambda: self.zoom_by(1))
        self.btn_out.clicked.connect(lambda: self.zoom_by(-1))
        self.btn_fit.clicked.connect(self.fit)

    # ------------------------------------------------------------ innhold
    def set_source(self, source: str) -> None:
        if source in SOURCES and source != self.source:
            self.source = source
            self.zoom = min(self.zoom, SOURCES[source][3])
            self.tiles.reset_counts()
            self.update()

    def set_route(self, route: Route | None, fit: bool = False) -> None:
        self.route = route
        self._cd = route.cumdist() if route else []
        if fit:
            self.fit()
        self.update()

    def set_vertices(self, vertices: list[tuple]) -> None:
        self.vertices = list(vertices)
        self.update()

    def set_pending(self, points: list[tuple]) -> None:
        """Punktene (lat, lon) fra enden av ruta og ut til de siste klikkene, mens vi venter på rutetjenesten."""
        points = [(p[0], p[1]) for p in points]
        if points != self.pending:
            self.pending = points
            self.update()

    def set_draw_mode(self, on: bool) -> None:
        self.draw_mode = on
        self.setCursor(Qt.CrossCursor if on else Qt.OpenHandCursor)
        self.update()

    def set_hover(self, meters: float | None) -> None:
        self.hover = self.route.position_at(meters, self._cd) if self.route and meters is not None else None
        self.update()

    def set_marker(self, meters: float | None) -> None:
        self.marker = self.route.position_at(meters, self._cd) if self.route and meters is not None else None
        self.update()

    def view(self) -> list:
        return [round(self.lat, 5), round(self.lon, 5), self.zoom]

    # ------------------------------------------------------------ utsnitt
    def fit(self) -> None:
        """Viser hele ruta med litt luft rundt."""
        pts = self.route.points if self.route and self.route.points else self.vertices
        if not pts:
            return
        if self.width() < 60 or self.height() < 60:   # ikke lagt ut ennå
            self._fit_wanted = True
            return
        self._fit_wanted = False
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        pad = 56
        for zoom in range(min(17, SOURCES[self.source][3]), MIN_ZOOM - 1, -1):
            x0, y0 = to_world(max(lats), min(lons), zoom)
            x1, y1 = to_world(min(lats), max(lons), zoom)
            if x1 - x0 <= self.width() - 2 * pad and y1 - y0 <= self.height() - 2 * pad:
                break
        self.zoom = zoom
        self.lat, self.lon = from_world((x0 + x1) / 2, (y0 + y1) / 2, zoom)
        self.view_changed.emit()
        self.update()

    def zoom_by(self, d: int, at: QPointF | None = None) -> None:
        zoom = max(MIN_ZOOM, min(SOURCES[self.source][3], self.zoom + d))
        if zoom == self.zoom:
            return
        at = at or QPointF(self.width() / 2, self.height() / 2)
        lat, lon = self._latlon(at)               # punktet under musa skal bli liggende
        self.zoom = zoom
        x, y = to_world(lat, lon, zoom)
        self.lat, self.lon = from_world(x - (at.x() - self.width() / 2), y - (at.y() - self.height() / 2), zoom)
        self.view_changed.emit()
        self.update()

    def _origin(self) -> tuple[int, int]:
        cx, cy = to_world(self.lat, self.lon, self.zoom)
        return round(cx - self.width() / 2), round(cy - self.height() / 2)

    def _screen(self, lat: float, lon: float, origin: tuple) -> QPointF:
        x, y = to_world(lat, lon, self.zoom)
        return QPointF(x - origin[0], y - origin[1])

    def _latlon(self, pos: QPointF) -> tuple[float, float]:
        ox, oy = self._origin()
        return from_world(ox + pos.x(), oy + pos.y(), self.zoom)

    # ------------------------------------------------------------ mus
    def resizeEvent(self, _) -> None:
        x = self.width() - 44
        for n, b in enumerate((self.btn_in, self.btn_out, self.btn_fit)):
            b.move(x, 12 + n * 36)
        if self._fit_wanted:
            self.fit()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press = e.position()
            self._dragging = False

    def mouseMoveEvent(self, e) -> None:
        if self._press is None:
            return
        d = e.position() - self._press
        if not self._dragging and abs(d.x()) + abs(d.y()) < 5:
            return
        if not self._dragging:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
        x, y = to_world(self.lat, self.lon, self.zoom)
        self.lat, self.lon = from_world(x - d.x(), y - d.y(), self.zoom)
        self._press = e.position()
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.LeftButton or self._press is None:
            return
        if self._dragging:
            self.view_changed.emit()
        elif self.draw_mode:
            self.clicked.emit(*self._latlon(e.position()))
        self._press = None
        self._dragging = False
        self.setCursor(Qt.CrossCursor if self.draw_mode else Qt.OpenHandCursor)

    def mouseDoubleClickEvent(self, e) -> None:
        if not self.draw_mode:
            self.zoom_by(1, e.position())

    def wheelEvent(self, e) -> None:
        if e.angleDelta().y():
            self.zoom_by(1 if e.angleDelta().y() > 0 else -1, e.position())

    # ------------------------------------------------------------ tegning
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(frame, 10, 10)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor("#12151b"))
        origin = self._origin()
        self.tiles.paint(p, self.source, self.zoom, origin[0], origin[1], self.width(), self.height())

        if self.route and len(self.route.points) > 1:
            pts = [self._screen(a[0], a[1], origin) for a in self.route.points]
            path = QPainterPath()
            path.moveTo(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            p.setBrush(Qt.NoBrush)
            for col, w in ((qc("#ffffff", 0.95), 7.5), (QColor("#5a3df0"), 4.5)):
                pen = QPen(col, w)
                pen.setCapStyle(Qt.RoundCap)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
                p.drawPath(path)
            self._km_marks(p, origin)
            self._dot(p, pts[-1], 7, "#ff5c6c")
            self._dot(p, pts[0], 7, "#22b866")
        if len(self.pending) > 1:
            line = [self._screen(lat, lon, origin) for lat, lon in self.pending]
            p.setBrush(Qt.NoBrush)
            for pen in (QPen(qc("#ffffff", 0.85), 5.5), QPen(QColor("#5a3df0"), 2.6, Qt.CustomDashLine)):
                if pen.style() == Qt.CustomDashLine:
                    pen.setDashPattern([1.6, 2.4])
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawPolyline(line)
        if self.draw_mode:
            for lat, lon in self.vertices:
                self._dot(p, self._screen(lat, lon, origin), 4.5, "#ffffff", "#5a3df0")
        if self.hover:
            self._dot(p, self._screen(*self.hover, origin), 6, "#ffffff", "#5a3df0")
        if self.marker:
            pt = self._screen(*self.marker, origin)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(T.ACCENT2, 0.3))
            p.drawEllipse(pt, 17, 17)
            self._dot(p, pt, 8, T.ACCENT2)

        self._labels(p)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc("#ffffff", 0.1), 1))
        p.drawRoundedRect(frame, 10, 10)

    @staticmethod
    def _dot(p: QPainter, pt: QPointF, r: float, fill: str, edge: str = "#ffffff") -> None:
        p.setPen(QPen(QColor(edge), 2.2))
        p.setBrush(QColor(fill))
        p.drawEllipse(pt, r, r)

    def _km_marks(self, p: QPainter, origin: tuple) -> None:
        """Små merker langs ruta for hver kilometer (sjeldnere når de ellers ville ligget oppå hverandre)."""
        total = self._cd[-1] if self._cd else 0.0
        if total < 1000:
            return
        px_per_km = 1000 / (156543.03 * math.cos(math.radians(self.lat)) / 2 ** self.zoom)
        every = next((n for n in (1, 2, 5, 10, 20, 50) if n * px_per_km >= 34), 100)
        f = font(10, 700)
        p.setFont(f)
        for km in range(every, int(total // 1000) + 1, every):
            pt = self._screen(*self.route.position_at(km * 1000, self._cd), origin)
            w = max(18.0, QFontMetricsF(f).horizontalAdvance(str(km)) + 9)
            box = QRectF(pt.x() - w / 2, pt.y() - 9, w, 18)
            p.setPen(QPen(QColor("#5a3df0"), 1.5))
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(box, 9, 9)
            p.setPen(QColor("#22183f"))
            p.drawText(box, Qt.AlignCenter, str(km))

    def _labels(self, p: QPainter) -> None:
        def pill(text: str, rect_for, col: str = "#ffffff", bg: float = 0.62) -> None:
            f = font(11, 500)
            w = QFontMetricsF(f).horizontalAdvance(text) + 16
            r = rect_for(w)
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#0d0f14", bg))
            p.drawRoundedRect(r, 9, 9)
            p.setPen(QColor(col))
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, text)

        pill(SOURCES[self.source][2], lambda w: QRectF(self.width() - w - 8, self.height() - 26, w, 18))
        if self.draw_mode:
            text = ("Klikk i kartet der ruta skal starte" if not self.vertices
                    else "Finner vei …" if self.pending
                    else "Klikk for neste punkt. Dra for å flytte kartet.")
            pill(text, lambda w: QRectF((self.width() - w - 12) / 2, self.height() - 40, w + 12, 26), bg=0.82)
        elif self.tiles.errors and not self.tiles.loaded:
            pill("Får ikke hentet kartet (sjekk nettet). Ruta vises likevel.",
                 lambda w: QRectF((self.width() - w - 12) / 2, self.height() - 40, w + 12, 26), T.INC, 0.82)
