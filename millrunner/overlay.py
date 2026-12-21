"""
Overlay-vindu som viser økta mens den kjører.

Ligger alltid øverst (også over Netflix/YouTube i fullskjerm i nettleser eller app),
slipper musklikk gjennom til programmet under og tar aldri fokus.

Visninger:
  minimert   liten stripe: del, fart, tid igjen
  varsel     stor: nedtelling til skifte og hva som kommer (pil opp/ned, farge)
  skiftet    stor i noen sekunder etter skifte: ny fart
  status     tilkobling, nedtelling til start, ferdig, feil

Vinduet er gjennomsiktig og større enn panelet, så panelet kan endre størrelse mykt uten at
selve vinduet flyttes eller blafrer.
"""

from __future__ import annotations

import ctypes
import math
import sys
import textwrap
import time
from ctypes import wintypes
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPolygonF)
from PySide6.QtWidgets import QWidget

from . import ghost as G
from . import live as L
from . import units as U
from .ui import theme as T
from .ui.theme import font, mix, qc

BG_TOP = "#1c2029"
BG_BOTTOM = "#12151b"
FG = "#f4f6fa"
DIM = "#9aa2b0"
UP, DOWN, INC, GREEN, RED = T.UP, T.DOWN, T.INC, T.GREEN, T.RED

IS_WIN = sys.platform == "win32"
SHAPES = "▲▼◢●▶"     # tegnes som figurer, ikke som tekst
PROFILE_H = 58        # høyden på høydeprofilen i rutevisningen
MARGIN = 16           # avstand til skjermkanten
SHADOW = 22           # plass til skyggen rundt panelet


def pct(v: float) -> str:
    return f"{v:g}".replace(".", ",")


def mmss(secs: float) -> str:
    secs = max(0, math.ceil(secs - 1e-6))
    return f"{secs // 60}:{secs % 60:02d}"


def meters(m: float) -> str:
    return f"{m / 1000:.2f} km".replace(".", ",") if m >= 1000 else f"{max(0, round(m))} m"


def change(prev, seg):
    """(farge, symbol, tekst) for skiftet fra prev til seg."""
    if seg.speed > prev.speed + 0.01:
        return UP, "▲", U.text(seg.speed, True)
    if seg.speed < prev.speed - 0.01:
        return DOWN, "▼", U.text(seg.speed, True)
    if seg.incline is not None and seg.incline != prev.incline:
        return INC, "◢", f"{pct(seg.incline)} %"
    return FG, "●", U.text(seg.speed, True)


@dataclass
class Panel:
    """Det som skal vises: rader av (tekst, skriftstørrelse S/M/B/X, farge)."""
    rows: list
    tint: str | None = None      # farge som blandes inn i bakgrunn og kant
    strength: float = 0.0        # hvor mye
    bar: tuple | None = None     # (andel, farge)
    profile: tuple | None = None  # (høydeprofil 0..1, andel tilbakelagt): rute
    min_w: float = 0.0
    lines: list = field(default_factory=list)   # fylles av Painter.measure


def build(s, alert_secs: float) -> Panel:
    """Velger visning ut fra status. Ren funksjon av State, så den kan testes uten vindu."""
    segs = s.segs
    ph = s.phase
    if ph == "connecting":
        return Panel([[("Kobler til mølla …", "M", DIM)]])
    if ph == "countdown":
        first = segs[0]
        return Panel([[("Starter om", "M", DIM)],
                      [(str(math.ceil(s.countdown)), "X", GREEN)],
                      [(f"{first.name} · {U.text(first.speed, True)}", "M", FG)]], tint=GREEN, strength=0.10, min_w=300)
    if ph == "starting":
        first = segs[0]
        return Panel([[("Mølla starter …", "M", GREEN)],
                      [(f"{first.name} · {U.text(first.speed, True)}", "M", FG)]], tint=GREEN, strength=0.10, min_w=300)
    if ph == "done":
        return Panel([[("Ferdig!", "B", GREEN)],
                      [(f"{mmss(s.elapsed)} · {s.distance / 1000:.2f} km".replace(".", ","), "M", FG)]],
                     tint=GREEN, strength=0.12)
    if ph == "lost":
        return Panel([[("Mistet forbindelsen", "B", RED)],
                      [("Mølla går videre – styr den manuelt", "M", FG)]], tint=RED, strength=0.16)
    if ph == "stopped":
        return Panel([[("Økta stoppet", "B", FG)]])
    if ph == "error":
        msg = textwrap.wrap(s.message or "Ukjent feil", 56)[:3]
        return Panel([[("Feil", "B", RED)]] + [[(m, "S", FG)] for m in msg], tint=RED, strength=0.16)

    # ---- running
    i = min(s.idx, len(segs) - 1)
    seg = segs[i]
    prev = segs[i - 1] if i > 0 else None
    nxt = segs[i + 1] if i + 1 < len(segs) else None
    if s.route:
        return build_route(s, seg, nxt)
    left, elapsed = s.seg_left, s.seg_elapsed
    dist = s.seg_left_m is not None
    left_txt = meters(s.seg_left_m) if dist else mmss(left)
    incl = f" · {pct(seg.incline)} %" if seg.incline is not None else ""

    if 0 < left <= alert_secs:
        if nxt:
            col, sym, txt = change(seg, nxt)
            final = left <= 5
            flash = final and int(left * 2) % 2 == 0
            rows = [[("Neste om", "S", DIM), (f"nå {U.text(seg.speed, True)}{incl}", "S", DIM)]
                    + ([(f"≈ {mmss(left)}", "S", DIM)] if dist else []),
                    [(left_txt, "X" if final else "B", col if final else FG), (sym, "B", col), (txt, "B", col)],
                    [(nxt.name, "M", FG)]]
            if nxt.incline is not None and nxt.incline != seg.incline and col != INC:
                rows.append([(f"Stigning → {pct(nxt.incline)} %", "S", INC)])
            return Panel(rows, tint=col, strength=0.38 if flash else 0.10, bar=(left / alert_secs, col), min_w=380)
        # siste del
        return Panel([[("Ferdig om", "S", DIM)], [(left_txt, "B", GREEN)],
                      [(f"{seg.name} · {U.text(seg.speed, True)}", "S", FG)]],
                     tint=GREEN, strength=0.10, bar=(left / alert_secs, GREEN), min_w=300)

    if elapsed < 6:
        col, sym, _ = change(prev, seg) if prev else (GREEN, "▶", "")
        rows = [[("NÅ", "S", DIM), (seg.name, "M", FG)],
                [(sym, "B", col), (U.text(seg.speed, True), "B", col)]
                + ([(f"{pct(seg.incline)} %", "M", INC)] if seg.incline is not None else []),
                [(f"{left_txt} på denne delen", "S", DIM)]]
        return Panel(rows, tint=col, strength=0.10, bar=(1 - s.seg_frac, col), min_w=380)

    # minimert
    rows = [[(seg.name, "S", DIM), (f"{U.text(seg.speed, True)}{incl}", "M", FG), (left_txt, "M", FG)]]
    actual = s.data.get("fart_kmh")
    if elapsed > 8 and actual is not None and abs(actual - seg.speed) > 0.3:  # mølla følger ikke etter
        rows.append([(f"Mølla går {U.text(actual, True)}", "S", INC)])
    return Panel(rows, bar=(1 - s.seg_frac, DIM))


def build_route(s, seg, nxt) -> Panel:
    """Rute: rolig panel med stigning nå, hva som kommer, og høydeprofilen med hvor du er."""
    r = s.route
    done = min(max(s.distance, 0.0), r.meters)
    inc = seg.incline or 0.0
    actual = s.data.get("fart_kmh")
    speed = actual if actual and actual > 0.5 else seg.speed
    km = f"{done / 1000:.2f} / {r.meters / 1000:.2f} km".replace(".", ",")
    rows = [[(r.name[:26], "S", DIM), (km, "S", DIM)],
            [("◢", "M", INC), (f"{pct(inc)} %", "M", INC), (U.text(speed, True), "M", FG),
             (mmss(s.total_left), "M", FG)]]
    if nxt:
        steeper = (nxt.incline or 0.0) > inc
        col = UP if steeper else DOWN
        rows.append([("▲" if steeper else "▼", "S", col),
                     (f"{pct(nxt.incline or 0.0)} % om {meters(s.seg_left_m or 0.0)}", "S", col)])
    else:
        rows.append([(f"Mål om {meters(r.meters - done)}", "S", GREEN)])
    if s.ghost and s.elapsed > 0:       # et tidligere løp av samme rute å måle seg mot
        dt, dm = G.gap(s.ghost, s.elapsed, done)
        ahead = dt < 0 if dt is not None else dm > 0
        col = GREEN if ahead else UP
        rows.append(([(L.signed(dt), "S", col)] if dt is not None else [])
                    + [(f"{abs(dm):.0f} m {'foran' if ahead else 'bak'} {ghost_word(s.ghost_name)}",
                        "S", col if dt is None else DIM)])
    return Panel(rows, profile=(r.shape, done / r.meters if r.meters else 0.0), min_w=400)


def ghost_word(name: str) -> str:
    """«forrige løp» og «beste løp» midt i ei setning, eller navnet på løperen ghosten tilhører."""
    return name.lower() if name in ("Forrige løp", "Beste løp") else (name or "ghost")


class Painter:
    """Måler og tegner et panel i en gitt skala."""

    def __init__(self, k: float):
        self.k = k
        self.fonts = {"S": font(18 * k, 500), "M": font(24 * k, 600),
                      "B": font(46 * k, 700, "display"), "X": font(84 * k, 700, "display")}
        self.fm = {key: QFontMetricsF(f) for key, f in self.fonts.items()}

    def _width(self, text: str, key: str) -> float:
        fm = self.fm[key]
        return fm.capHeight() * 0.92 if text in SHAPES else fm.horizontalAdvance(text)

    def measure(self, panel: Panel) -> tuple[float, float]:
        k = self.k
        pad_x, pad_y, gap, sep = 22 * k, 13 * k, 2 * k, 12 * k
        panel.lines = []
        for row in panel.rows:
            w = sum(self._width(t, key) for t, key, _ in row) + sep * (len(row) - 1)
            asc = max(self.fm[key].ascent() for _, key, _ in row)
            # tall og store bokstaver stikker ikke ned, så store rader trenger lite plass under linja
            desc = max(self.fm[key].descent() * (0.45 if key in "BX" else 1.0) for _, key, _ in row)
            panel.lines.append((row, w, asc, desc))
        width = max([panel.min_w * k] + [w for _, w, _, _ in panel.lines]) + 2 * pad_x
        height = sum(a + d for _, _, a, d in panel.lines) + gap * (len(panel.lines) - 1) + 2 * pad_y
        if panel.bar:
            height += 7 * k
        if panel.profile:
            height += PROFILE_H * k
        return math.ceil(width), math.ceil(height)

    def paint(self, p: QPainter, r: QRectF, panel: Panel) -> None:
        """Tegner panelet i r. measure() må være kalt først."""
        k = self.k
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        rad = 18 * k
        p.setPen(Qt.NoPen)
        for n in range(7, 0, -1):  # myk skygge
            g = n * 2.6 * k
            p.setBrush(QColor(0, 0, 0, 9))
            p.drawRoundedRect(r.adjusted(-g, -g + 3 * k, g, g + 3 * k), rad + g, rad + g)

        tint, t = panel.tint or BG_TOP, panel.strength if panel.tint else 0.0
        bg = QLinearGradient(r.topLeft(), r.bottomLeft())
        top, bottom = mix(BG_TOP, tint, t), mix(BG_BOTTOM, tint, t * 0.8)
        top.setAlphaF(0.95)
        bottom.setAlphaF(0.95)
        bg.setColorAt(0, top)
        bg.setColorAt(1, bottom)
        shape = QPainterPath()
        shape.addRoundedRect(r, rad, rad)
        p.fillPath(shape, bg)
        p.setClipPath(shape)

        if panel.bar:
            frac, col = panel.bar
            frac = max(0.0, min(1.0, frac))
            h = 5 * k
            track = QRectF(r.left(), r.bottom() - h, r.width(), h)
            p.fillRect(track, qc("#ffffff", 0.09))
            fill = QRectF(track.left(), track.top(), track.width() * frac, h)
            g = QLinearGradient(fill.topLeft(), fill.topRight())
            g.setColorAt(0, mix(col, "#ffffff", 0.0))
            g.setColorAt(1, mix(col, "#ffffff", 0.3))
            p.fillRect(fill, g)

        pad_x, pad_y, gap, sep = 22 * k, 13 * k, 2 * k, 12 * k
        y = r.top() + pad_y
        for row, _, asc, desc in panel.lines:
            x, base = r.left() + pad_x, y + asc
            for text, key, col in row:
                w = self._width(text, key)
                if text in SHAPES:
                    self._shape(p, text, QRectF(x, base - w, w, w), QColor(col))
                else:
                    p.setFont(self.fonts[key])
                    p.setPen(QColor(col))
                    p.drawText(QPointF(x, base), text)
                x += w + sep
            y += asc + desc + gap

        if panel.profile:
            self._profile(p, QRectF(r.left() + pad_x, y + 6 * k, r.width() - 2 * pad_x, (PROFILE_H - 8) * k),
                          *panel.profile)

        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        edge = mix("#ffffff", tint, 0.6 if t else 0.0)
        edge.setAlphaF(0.16 + t * 0.9)
        p.setPen(QPen(edge, max(1.0, 1.2 * k)))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
        p.restore()

    def _profile(self, p: QPainter, r: QRectF, shape: list, frac: float) -> None:
        """Høydeprofilen som fylt kurve: det som er løpt lyser, resten er dempet, og en prikk viser hvor du er."""
        if len(shape) < 2:
            return
        k = self.k
        frac = max(0.0, min(1.0, frac))
        top, base = r.top() + 4 * k, r.bottom()

        def y_of(v: float) -> float:
            return base - 3 * k - v * (base - 3 * k - top)

        pts = [QPointF(r.left() + r.width() * n / (len(shape) - 1), y_of(v)) for n, v in enumerate(shape)]
        area = QPainterPath()
        area.moveTo(r.left(), base)
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(r.right(), base)
        area.closeSubpath()
        x = r.left() + r.width() * frac
        p.save()
        p.setClipRect(QRectF(x, r.top() - 8 * k, r.right() - x + 1, r.height() + 10 * k))
        p.fillPath(area, qc("#ffffff", 0.13))
        p.restore()
        p.save()
        p.setClipRect(QRectF(r.left() - 1, r.top() - 8 * k, x - r.left() + 1, r.height() + 10 * k))
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(T.ACCENT2, 0.95))
        g.setColorAt(1, qc(T.ACCENT, 0.55))
        p.fillPath(area, g)
        p.restore()
        pos = frac * (len(shape) - 1)
        n = min(len(shape) - 2, int(pos))
        y = y_of(shape[n] + (shape[n + 1] - shape[n]) * (pos - n))
        p.setPen(QPen(qc("#ffffff", 0.75), max(1.0, 1.4 * k)))
        p.drawLine(QPointF(x, y), QPointF(x, base))
        p.setPen(QPen(QColor(BG_BOTTOM), 2 * k))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x, y), 4.5 * k, 4.5 * k)

    @staticmethod
    def _shape(p: QPainter, sym: str, r: QRectF, col: QColor) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        r = r.adjusted(r.width() * 0.04, r.height() * 0.06, -r.width() * 0.04, -r.height() * 0.02)
        left, right, top, bottom, mid = r.left(), r.right(), r.top(), r.bottom(), r.center().x()
        if sym == "●":
            d = r.width() * 0.62
            p.drawEllipse(r.center(), d / 2, d / 2)
            return
        pts = {"▲": [(mid, top), (right, bottom), (left, bottom)],
               "▼": [(left, top), (right, top), (mid, bottom)],
               "◢": [(right, top), (right, bottom), (left, bottom)],
               "▶": [(left, top), (right, r.center().y()), (left, bottom)]}[sym]
        path = QPainterPath()
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        path.closeSubpath()
        pen = QPen(col, r.width() * 0.14)   # avrunder hjørnene
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        inner = r.width() * 0.07
        p.save()
        p.translate(r.center())
        p.scale(1 - 2 * inner / r.width(), 1 - 2 * inner / r.height())
        p.translate(-r.center())
        p.drawPath(path)
        p.restore()


def render(state, alert_secs: float = 20, scale: float = 1.0) -> QImage:
    """Tegner panelet for en gitt status til et bilde (for testing og dokumentasjon)."""
    painter = Painter(scale)
    panel = build(state, alert_secs)
    w, h = painter.measure(panel)
    img = QImage(w + 2 * SHADOW, h + 2 * SHADOW, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    painter.paint(p, QRectF(SHADOW, SHADOW, w, h), panel)
    p.end()
    return img


class Overlay(QWidget):
    def __init__(self, state, position="topright", alert_secs=20, on_close=None, scale=1.0, grace=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.state = state
        self.position = position
        self.alert_secs = alert_secs
        self.on_close = on_close
        self.grace = grace or {"done": 15, "error": 20, "lost": 30}
        self.finish_at = None
        self.painter = Painter(scale)
        self.panel: Panel | None = None
        self.size_now: list[float] | None = None    # panelets størrelse akkurat nå (glir mot målet)
        self.size_goal = (0, 0)
        self.box = None
        self.last_top = 0.0
        self.hidden = False     # fullskjermvisningen er framme, så overlayet trengs ikke

        self.setWindowTitle("MillRunner økt")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    # ----------------------------------------------------------- Windows
    def _win_setup(self) -> None:
        if not IS_WIN:
            return
        u = ctypes.windll.user32
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        hwnd = int(self.winId())
        style = u.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        # LAYERED | TRANSPARENT (klikk går gjennom) | TOOLWINDOW (ikke på oppgavelinja) | NOACTIVATE | TOPMOST
        style |= 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000 | 0x00000008
        u.SetWindowLongW(hwnd, -20, style)

    def _topmost(self) -> None:
        if IS_WIN:
            # HWND_TOPMOST, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
            ctypes.windll.user32.SetWindowPos(int(self.winId()), wintypes.HWND(-1), 0, 0, 0, 0,
                                              0x0002 | 0x0001 | 0x0010 | 0x0040)
        else:
            self.raise_()

    # ----------------------------------------------------------- plassering
    def _place(self) -> None:
        """Vinduet dekker hele feltet panelet kan vokse i; selve panelet tegnes inni."""
        k = self.painter.k
        w = max(round(720 * k), self.size_goal[0]) + 2 * SHADOW
        h = max(round(340 * k), self.size_goal[1]) + 2 * SHADOW
        scr = QGuiApplication.primaryScreen().geometry()
        m = MARGIN - SHADOW
        x = {"topright": scr.right() + 1 - w - m, "top": scr.left() + (scr.width() - w) // 2,
             "topleft": scr.left() + m}[self.position]
        box = (x, scr.top() + m, w, h)
        if box != self.box:
            self.box = box
            self.setGeometry(*box)

    def _panel_rect(self) -> QRectF:
        w, h = self.size_now
        x = {"topright": self.width() - SHADOW - w, "top": (self.width() - w) / 2, "topleft": SHADOW}[self.position]
        return QRectF(x, SHADOW, w, h)

    def paintEvent(self, _) -> None:
        if self.panel is None or self.size_now is None:
            return
        p = QPainter(self)
        self.painter.paint(p, self._panel_rect(), self.panel)

    # ----------------------------------------------------------- løkke
    def tick(self) -> None:
        s = self.state
        now = time.monotonic()
        if s.finished and self.finish_at is None:
            self.finish_at = now + self.grace.get(s.phase, 4)
        if self.finish_at and now >= self.finish_at:
            self.finish()
            return
        moving = False
        try:
            panel = build(s, self.alert_secs)
            self.size_goal = self.painter.measure(panel)
            self.panel = panel
            if self.size_now is None:
                self.size_now = list(self.size_goal)
            for n in (0, 1):  # gli mot ny størrelse
                d = self.size_goal[n] - self.size_now[n]
                if abs(d) > 0.6:
                    self.size_now[n] += d * 0.3
                    moving = True
                else:
                    self.size_now[n] = self.size_goal[n]
            self._place()
            self.update()
        except Exception as e:  # noqa: BLE001  overlay skal aldri stoppe økta
            print(f"\n[overlay] {type(e).__name__}: {e}")
        if now - self.last_top > 1.0 and not self.hidden:
            self.last_top = now
            self._topmost()
        self.timer.setInterval(16 if moving else 100)

    def set_hidden(self, on: bool) -> None:
        """Skjuler overlayet uten å stoppe det, og tar det fram igjen."""
        if on == self.hidden:
            return
        self.hidden = on
        if on:
            self.hide()
        else:
            self.show()
            self._win_setup()
            self._topmost()

    def start(self) -> None:
        self.size_goal = self.painter.measure(build(self.state, self.alert_secs))
        self._place()
        self.show()
        self._win_setup()
        self.tick()
        self.timer.start(100)

    def finish(self, notify: bool = True) -> None:
        self.timer.stop()
        self.close()
        self.deleteLater()
        cb, self.on_close = self.on_close, None
        if cb and notify:
            cb()
