"""Høydeprofilen for ei rute, med stigningen mølla får (gul trappelinje) og hvor langt økta har kommet."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..route import Profile
from . import theme as T
from .theme import font, qc
from .widgets import fmt_num

LANE = 20   # feltet øverst for stigningen på mølla


def nice_step(span: float, max_ticks: int, steps=(1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000)) -> float:
    return next((s for s in steps if span / s <= max_ticks), steps[-1])


class ElevationChart(QWidget):
    hovered = Signal(object)   # meter fra start, eller None når musa forlater grafen

    def __init__(self, parent=None):
        super().__init__(parent)
        self.prof = Profile()
        self.plan: list = []
        self.progress: float | None = None   # meter tilbakelagt
        self.message = ""
        self._hover: float | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(110)

    def set_data(self, prof: Profile, plan: list, message: str = "") -> None:
        self.prof, self.plan, self.message = prof, plan, message
        self._hover = None
        self.update()

    def set_progress(self, meters: float | None) -> None:
        if meters != self.progress:
            self.progress = meters
            self.update()

    def _plot(self) -> QRectF:
        left, right, top, bottom = 44, 34, LANE + 26, 22
        return QRectF(left, top, max(10, self.width() - left - right), max(10, self.height() - top - bottom))

    def mouseMoveEvent(self, e) -> None:
        plot = self._plot()
        total = self.prof.total
        if total <= 0:
            return
        t = (e.position().x() - plot.left()) / plot.width()
        self._hover = max(0.0, min(1.0, t)) * total if -0.02 <= t <= 1.02 else None
        self.hovered.emit(self._hover)
        self.update()

    def leaveEvent(self, _) -> None:
        self._hover = None
        self.hovered.emit(None)
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        prof, total = self.prof, self.prof.total
        if total <= 0:
            p.setPen(QColor(T.TEXT3))
            p.setFont(font(14))
            p.drawText(self.rect(), Qt.AlignCenter, self.message or "Åpne en GPX-fil eller tegn ei rute i kartet")
            return
        plot = self._plot()
        lo, hi = min(prof.ele), max(prof.ele)
        if hi - lo < 20:    # flate ruter skal ikke se ut som fjell
            mid = (hi + lo) / 2
            lo, hi = mid - 10, mid + 10
        pad = (hi - lo) * 0.08
        lo, hi = lo - pad, hi + pad

        def x_of(d: float) -> float:
            return plot.left() + d / total * plot.width()

        def y_of(e: float) -> float:
            return plot.bottom() - (e - lo) / (hi - lo) * plot.height()

        # rutenett
        small = font(11)
        p.setFont(small)
        step = nice_step(hi - lo, 4)
        v = (int(lo // step) + 1) * step
        while v < hi:
            y = round(y_of(v)) + 0.5
            p.setPen(QPen(qc("#ffffff", 0.055), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(T.TEXT3))
            p.drawText(QRectF(0, y - 9, plot.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, f"{v:g}")
            v += step
        p.setPen(QColor(T.TEXT3))
        p.drawText(QRectF(0, plot.top() - 22, plot.left() - 8, 14), Qt.AlignRight | Qt.AlignVCenter, "moh.")
        p.setPen(QPen(qc("#ffffff", 0.14), 1))
        p.drawLine(QPointF(plot.left(), plot.bottom() + 0.5), QPointF(plot.right(), plot.bottom() + 0.5))
        km_step = nice_step(total / 1000, 9, (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50))
        p.setPen(QColor(T.TEXT3))
        n = 0
        while n * km_step * 1000 <= total + 1:
            p.drawText(QRectF(x_of(n * km_step * 1000) - 30, plot.bottom() + 5, 60, 16), Qt.AlignCenter,
                       f"{fmt_num(round(n * km_step, 2))} km" if n else "0")
            n += 1

        # terrenget
        line = QPainterPath()
        line.moveTo(x_of(prof.dist[0]), y_of(prof.ele[0]))
        for d, e in zip(prof.dist[1:], prof.ele[1:]):
            line.lineTo(x_of(d), y_of(e))
        area = QPainterPath(line)
        area.lineTo(plot.right(), plot.bottom())
        area.lineTo(plot.left(), plot.bottom())
        area.closeSubpath()

        def terrain(dim: float) -> None:
            g = QLinearGradient(0, plot.top(), 0, plot.bottom())
            g.setColorAt(0, qc(T.ACCENT2, 0.6 * dim))
            g.setColorAt(1, qc(T.ACCENT, 0.12 * dim))
            p.fillPath(area, g)
            pen = QPen(qc(T.ACCENT2, min(1.0, dim + 0.15)), 2)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.drawPath(line)

        done_x = None if self.progress is None else x_of(max(0.0, min(total, self.progress)))
        if done_x is None:
            terrain(1.0)
        else:
            for rect, dim in ((QRectF(done_x, 0, self.width() - done_x, self.height()), 0.4),
                              (QRectF(0, 0, done_x, self.height()), 1.0)):
                p.save()
                p.setClipRect(rect)
                terrain(dim)
                p.restore()

        # stigningen mølla får
        if self.plan:
            top = max(1.0, max(s.incline or 0 for s in self.plan))
            lane = QRectF(plot.left(), 3, plot.width(), LANE)
            steps, d = QPainterPath(), 0.0
            for n, s in enumerate(self.plan):
                y = lane.bottom() - (s.incline or 0) / top * (lane.height() - 3)
                if n == 0:
                    steps.moveTo(x_of(d), y)
                else:
                    steps.lineTo(x_of(d), y)
                d += s.length
                steps.lineTo(x_of(min(d, total)), y)
            under = QPainterPath(steps)
            under.lineTo(lane.right(), lane.bottom() + 1)
            under.lineTo(lane.left(), lane.bottom() + 1)
            under.closeSubpath()
            p.fillPath(under, qc(T.INC, 0.13))
            pen = QPen(QColor(T.INC), 2)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.drawPath(steps)
            p.setFont(small)
            p.setPen(QColor(T.INC))
            p.drawText(QRectF(0, lane.top(), plot.left() - 8, lane.height()), Qt.AlignRight | Qt.AlignVCenter, "mølle")
            p.drawText(QRectF(lane.right() + 6, lane.top() - 4, 40, 16), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{fmt_num(top)} %")
            p.drawText(QRectF(lane.right() + 6, lane.bottom() - 10, 40, 16), Qt.AlignLeft | Qt.AlignVCenter, "0")

        if done_x is not None:
            y = y_of(prof.ele_at(self.progress))
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(QPointF(done_x, plot.top() - 4), QPointF(done_x, plot.bottom()))
            p.setPen(QPen(QColor(T.SURFACE), 2))
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(done_x, y), 5, 5)

        if self._hover is not None:
            self._tooltip(p, plot, x_of(self._hover), y_of(prof.ele_at(self._hover)))

    def _incline_at(self, d: float) -> float | None:
        acc = 0.0
        for s in self.plan:
            acc += s.length
            if d <= acc:
                return s.incline
        return self.plan[-1].incline if self.plan else None

    def _tooltip(self, p: QPainter, plot: QRectF, x: float, y: float) -> None:
        d = self._hover
        p.setPen(QPen(qc("#ffffff", 0.45), 1))
        p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        p.setPen(QPen(QColor(T.SURFACE), 2))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x, y), 4.5, 4.5)
        line1 = f"{d / 1000:.2f} km  ·  {self.prof.ele_at(d):.0f} moh.".replace(".", ",", 1)
        line2 = f"terreng {self.prof.grade_at(d, 100):+.1f} %".replace(".", ",")
        inc = self._incline_at(d)
        if inc is not None:
            line2 += f"  ·  mølle {fmt_num(inc)} %"
        f1, f2 = font(13, 600), font(12)
        w = max(QFontMetricsF(f1).horizontalAdvance(line1), QFontMetricsF(f2).horizontalAdvance(line2)) + 24
        bx = min(max(4.0, x - w / 2), self.width() - w - 4)
        by = y - 64 if y - 64 > 2 else y + 14
        r = QRectF(bx, by, w, 50)
        p.setPen(QPen(qc("#ffffff", 0.12), 1))
        p.setBrush(qc("#262b36", 0.97))
        p.drawRoundedRect(r, 8, 8)
        p.setPen(QColor(T.TEXT))
        p.setFont(f1)
        p.drawText(QRectF(bx + 12, by + 7, w - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, line1)
        p.setPen(QColor(T.TEXT2))
        p.setFont(f2)
        p.drawText(QRectF(bx + 12, by + 26, w - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, line2)
