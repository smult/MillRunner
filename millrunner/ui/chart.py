"""Profilen for økta: fart som søyler over tid, stigning som gul linje, og fremdrift mens økta går."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import units as U
from ..workout import fmt_time
from . import theme as T
from .theme import font, mix, qc, speed_color
from .widgets import fmt_num


LANE = 20    # høyden på feltet for stigning øverst


def _top_round(r: QRectF, rad: float) -> QPainterPath:
    rad = max(0.0, min(rad, r.width() / 2, r.height()))
    path = QPainterPath()
    path.moveTo(r.left(), r.bottom())
    path.lineTo(r.left(), r.top() + rad)
    path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
    path.lineTo(r.right() - rad, r.top())
    path.quadTo(r.right(), r.top(), r.right(), r.top() + rad)
    path.lineTo(r.right(), r.bottom())
    path.closeSubpath()
    return path


class ProfileChart(QWidget):
    clicked = Signal(int)  # nummeret på segmentet det ble klikket på

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segs: list = []
        self.selected: list[bool] = []
        self.progress: float | None = None   # 0..1 av planlagt tid, None når økta ikke går
        self._hover = -1
        self._mouse = QPointF()
        self.setMouseTracking(True)
        self.setMinimumHeight(120)

    def set_data(self, segs: list, selected: list[bool]) -> None:
        self.segs, self.selected = segs, selected
        self._hover = -1
        self.update()

    def set_progress(self, pos: float | None) -> None:
        if pos != self.progress:
            self.progress = pos
            self.update()

    # ------------------------------------------------------------ geometri
    def _plot(self) -> QRectF:
        has_inc = any(s.incline is not None for s in self.segs)
        left, right, top, bottom = 34, (40 if has_inc else 10), (LANE + 30 if has_inc else 20), 22
        return QRectF(left, top, max(10, self.width() - left - right), max(10, self.height() - top - bottom))

    def _spans(self) -> list[tuple[float, float]]:
        """(x0, x1) for hvert segment."""
        plot = self._plot()
        total = sum(s.seconds for s in self.segs) or 1
        out, t = [], 0.0
        for s in self.segs:
            x0 = plot.left() + t / total * plot.width()
            t += s.seconds
            out.append((x0, plot.left() + t / total * plot.width()))
        return out

    def _index_at(self, x: float) -> int:
        for n, (x0, x1) in enumerate(self._spans()):
            if x0 <= x < x1:
                return n
        return -1

    # ------------------------------------------------------------ mus
    def mouseMoveEvent(self, e) -> None:
        self._mouse = e.position()
        i = self._index_at(self._mouse.x())
        self.setCursor(Qt.PointingHandCursor if i >= 0 else Qt.ArrowCursor)
        self._hover = i
        self.update()

    def leaveEvent(self, _) -> None:
        self._hover = -1
        self.update()

    def mousePressEvent(self, e) -> None:
        i = self._index_at(e.position().x())
        if i >= 0 and e.button() == Qt.LeftButton:
            self.clicked.emit(i)

    # ------------------------------------------------------------ tegning
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        segs = self.segs
        total = sum(s.seconds for s in segs)
        if not segs or total <= 0:
            p.setPen(QColor(T.TEXT3))
            p.setFont(font(14))
            p.drawText(self.rect(), Qt.AlignCenter, "Legg til steg for å se profilen")
            return
        plot = self._plot()
        vmax = max(6.0, max(s.speed for s in segs) * 1.16)

        def y_of(v: float) -> float:
            return plot.bottom() - v / vmax * plot.height()

        # rutenett og akser
        small = font(11)
        p.setFont(small)
        for v in range(0, int(vmax) + 1, 2 if vmax <= 13 else 4):
            y = round(y_of(v)) + 0.5
            p.setPen(QPen(qc("#ffffff", 0.14 if v == 0 else 0.055), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(T.TEXT3))
            p.drawText(QRectF(0, y - 9, plot.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, str(v))
        p.drawText(QRectF(0, plot.top() - 22, plot.left() - 8, 14), Qt.AlignRight | Qt.AlignVCenter, "km/t")
        # aksen er alltid km/t (høyere søyle = fortere); tallene over søylene følger valgt enhet
        step = 60 if total <= 720 else 300 if total <= 3600 else 600 if total <= 7200 else 1800
        t = 0
        while t <= total + 0.5:
            x = plot.left() + t / total * plot.width()
            p.drawText(QRectF(x - 30, plot.bottom() + 5, 60, 16), Qt.AlignCenter, fmt_time(t))
            t += step

        # søyler
        spans = self._spans()
        any_sel = any(self.selected)

        def bars(dim: float) -> None:
            for n, (s, (x0, x1)) in enumerate(zip(segs, spans)):
                gap = 2.0 if x1 - x0 > 7 else 0.4
                r = QRectF(x0 + gap / 2, y_of(s.speed), x1 - x0 - gap, plot.bottom() - y_of(s.speed))
                col = speed_color(s.speed)
                sel = n < len(self.selected) and self.selected[n]
                hov = n == self._hover
                top_a, bot_a = (1.0, 0.78) if sel else (1.0, 0.62) if hov else (0.92, 0.46)
                if any_sel and not sel and not hov:
                    top_a, bot_a = top_a * 0.82, bot_a * 0.82
                g = QLinearGradient(0, r.top(), 0, plot.bottom())
                g.setColorAt(0, qc(col.name(), top_a * dim))
                g.setColorAt(1, qc(col.name(), bot_a * dim))
                p.setBrush(g)
                p.setPen(QPen(QColor("#ffffff"), 1.6) if sel else Qt.NoPen)
                p.drawPath(_top_round(r, 5))

        if self.progress is None:
            bars(1.0)
        else:
            px = plot.left() + max(0.0, min(1.0, self.progress)) * plot.width()
            p.save()
            p.setClipRect(QRectF(px, 0, self.width() - px, self.height()))
            bars(0.38)
            p.restore()
            p.save()
            p.setClipRect(QRectF(0, 0, px, self.height()))
            bars(1.0)
            p.restore()

        # fart over søylene
        p.setFont(font(11, 600))
        fm = QFontMetricsF(p.font())
        for s, (x0, x1) in zip(segs, spans):
            txt = U.fmt(s.speed)
            if x1 - x0 >= fm.horizontalAdvance(txt) + 6:
                p.setPen(mix(speed_color(s.speed), "#ffffff", 0.35))
                p.drawText(QRectF(x0, y_of(s.speed) - 17, x1 - x0, 15), Qt.AlignCenter, txt)

        # stigning: trappelinje i eget felt over søylene
        incs = [s.incline for s in segs if s.incline is not None]
        if incs:
            lo, hi = min(incs + [0]), max(incs + [1])
            lane = QRectF(plot.left(), 3, plot.width(), LANE)

            def yi(v: float) -> float:
                return lane.bottom() - (v - lo) / ((hi - lo) or 1) * (lane.height() - 3)

            path, cur = QPainterPath(), 0.0
            for n, (s, (x0, x1)) in enumerate(zip(segs, spans)):
                if s.incline is not None:
                    cur = s.incline
                if n == 0:
                    path.moveTo(x0, yi(cur))
                else:
                    path.lineTo(x0, yi(cur))
                path.lineTo(x1, yi(cur))
            area = QPainterPath(path)
            area.lineTo(lane.right(), lane.bottom() + 1)
            area.lineTo(lane.left(), lane.bottom() + 1)
            area.closeSubpath()
            p.fillPath(area, qc(T.INC, 0.13))
            pen = QPen(QColor(T.INC), 2)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.drawPath(path)
            p.setFont(small)
            p.setPen(QColor(T.INC))
            p.drawText(QRectF(0, lane.top(), plot.left() - 8, lane.height()), Qt.AlignRight | Qt.AlignVCenter, "%")
            p.drawText(QRectF(lane.right() + 6, lane.top() - 4, 40, 16), Qt.AlignLeft | Qt.AlignVCenter, fmt_num(hi))
            if hi - lo > 0 and lane.height() > 16:
                p.drawText(QRectF(lane.right() + 6, lane.bottom() - 10, 40, 16), Qt.AlignLeft | Qt.AlignVCenter,
                           fmt_num(lo))

        # hvor i økta vi er
        if self.progress is not None:
            px = plot.left() + max(0.0, min(1.0, self.progress)) * plot.width()
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(QPointF(px, plot.top() - 4), QPointF(px, plot.bottom()))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(px, plot.top() - 4), 4, 4)

        if 0 <= self._hover < len(segs):
            self._tooltip(p, segs[self._hover])

    def _tooltip(self, p: QPainter, s) -> None:
        km = f"{s.meters / 1000:.2f} km".replace(".", ",")
        line2 = f"{U.text(s.speed)}  ·  {fmt_time(s.seconds)}  ·  {km}"
        if s.incline is not None:
            line2 += f"  ·  {fmt_num(s.incline)} %"
        f1, f2 = font(13, 600), font(12)
        w = max(QFontMetricsF(f1).horizontalAdvance(s.name), QFontMetricsF(f2).horizontalAdvance(line2)) + 24
        h = 50
        x = min(max(4, self._mouse.x() - w / 2), self.width() - w - 4)
        y = self._mouse.y() - h - 14
        if y < 2:
            y = self._mouse.y() + 18
        r = QRectF(x, y, w, h)
        p.setPen(QPen(qc("#ffffff", 0.12), 1))
        p.setBrush(qc("#262b36", 0.97))
        p.drawRoundedRect(r, 8, 8)
        p.setPen(QColor(T.TEXT))
        p.setFont(f1)
        p.drawText(QRectF(x + 12, y + 7, w - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, s.name)
        p.setPen(QColor(T.TEXT2))
        p.setFont(f2)
        p.drawText(QRectF(x + 12, y + 26, w - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, line2)
