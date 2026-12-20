"""Tegning til leken: stjerner, medaljer, flammen for rekka og konfetti."""

from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

from .. import game as GM
from . import theme as T
from .theme import font, mix, qc

CONFETTI = ("#ffd24a", "#ff5c6c", "#4cc2ff", "#5ee08a", "#b48cff", "#ff8ad1", "#ff9345", "#ffffff")


def star_path(c: QPointF, r: float, inner: float = 0.47) -> QPainterPath:
    path = QPainterPath()
    for n in range(10):
        a = math.radians(-90 + n * 36)
        rad = r if n % 2 == 0 else r * inner
        pt = QPointF(c.x() + rad * math.cos(a), c.y() + rad * math.sin(a))
        if n == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    path.closeSubpath()
    return path


def paint_star(p: QPainter, c: QPointF, r: float, color: str = T.INC, alpha: float = 1.0, edge: bool = True,
               glow: bool = False) -> None:
    """En femtagget stjerne med sentrum i c."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setOpacity(p.opacity() * alpha)
    if glow:
        g = QRadialGradient(c, r * 2.1)
        g.setColorAt(0, qc(color, 0.45))
        g.setColorAt(1, qc(color, 0.0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(c, r * 2.1, r * 2.1)
    path = star_path(c, r)
    g = QLinearGradient(c.x(), c.y() - r, c.x(), c.y() + r)
    g.setColorAt(0, mix(color, "#ffffff", 0.45))
    g.setColorAt(1, QColor(color))
    pen = QPen(QColor(40, 26, 0, 210), max(1.0, r * 0.16)) if edge else QPen(Qt.NoPen)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(g)
    p.drawPath(path)
    p.restore()


def paint_medal(p: QPainter, r: QRectF, kind: str, alpha: float = 1.0) -> None:
    """Medalje med bånd: gull, sølv eller bronse."""
    color = GM.MEDAL_COLOR.get(kind, GM.MEDAL_COLOR[GM.BRONZE])
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setOpacity(p.opacity() * alpha)
    side = min(r.width(), r.height())
    x, y = r.center().x() - side / 2, r.center().y() - side / 2
    rad = side * 0.33
    c = QPointF(x + side / 2, y + side - rad - side * 0.02)
    p.setPen(Qt.NoPen)
    for dx, col in ((-1, "#ff5c6c"), (1, "#4c8dff")):       # båndet
        top = x + side / 2 + dx * side * 0.30
        p.setBrush(QColor(col))
        p.drawPolygon(QPolygonF([QPointF(top - side * 0.11, y), QPointF(top + side * 0.11, y),
                                 QPointF(c.x() + dx * side * 0.02 + side * 0.10, c.y() - rad * 0.55),
                                 QPointF(c.x() + dx * side * 0.02 - side * 0.10, c.y() - rad * 0.55)]))
    g = QRadialGradient(QPointF(c.x() - rad * 0.35, c.y() - rad * 0.4), rad * 1.6)
    g.setColorAt(0, mix(color, "#ffffff", 0.6))
    g.setColorAt(0.55, QColor(color))
    g.setColorAt(1, mix(color, "#000000", 0.35))
    p.setPen(QPen(mix(color, "#000000", 0.45), max(1.0, side * 0.035)))
    p.setBrush(g)
    p.drawEllipse(c, rad, rad)
    p.setPen(QPen(mix(color, "#ffffff", 0.5), max(0.8, side * 0.022)))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(c, rad * 0.74, rad * 0.74)
    p.setPen(Qt.NoPen)
    p.setBrush(mix(color, "#000000", 0.30))
    p.drawPath(star_path(c, rad * 0.46))
    p.restore()


def flame_path(r: QRectF) -> QPainterPath:
    x, y, w, h = r.left(), r.top(), r.width(), r.height()

    def pt(a: float, b: float) -> QPointF:
        return QPointF(x + a * w, y + b * h)

    path = QPainterPath()
    path.moveTo(pt(0.50, 0.00))
    path.cubicTo(pt(0.55, 0.22), pt(0.97, 0.38), pt(0.97, 0.66))
    path.cubicTo(pt(0.97, 0.88), pt(0.75, 1.00), pt(0.50, 1.00))
    path.cubicTo(pt(0.25, 1.00), pt(0.03, 0.88), pt(0.03, 0.66))
    path.cubicTo(pt(0.03, 0.50), pt(0.16, 0.40), pt(0.25, 0.28))
    path.cubicTo(pt(0.29, 0.38), pt(0.35, 0.43), pt(0.40, 0.41))
    path.cubicTo(pt(0.36, 0.26), pt(0.42, 0.10), pt(0.50, 0.00))
    return path


def flame_scale(weeks: int) -> float:
    """Flammen vokser for hver uke rekka varer, opp til åtte uker."""
    return 0.55 + 0.45 * min(max(weeks, 1), 8) / 8


def paint_flame(p: QPainter, r: QRectF, weeks: int = 0, number: bool = True) -> None:
    """Flammen for rekka. Med «number» står antall uker i den, når det er plass til å lese det."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(r.center().x(), r.top(), r.center().x(), r.bottom())
    g.setColorAt(0, QColor("#ff5c3a"))
    g.setColorAt(1, QColor("#ff9a2e"))
    p.setPen(QPen(QColor(60, 16, 0, 200), max(1.0, r.height() * 0.05)))
    p.setBrush(g)
    p.drawPath(flame_path(r))
    inner = QRectF(r.left() + r.width() * 0.24, r.top() + r.height() * 0.44, r.width() * 0.52, r.height() * 0.52)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffe07a"))
    p.drawPath(flame_path(inner))
    if number and weeks > 0 and r.height() >= 20:
        p.setFont(font(r.height() * (0.40 if weeks < 10 else 0.32), 800, "display"))
        p.setPen(QColor("#5a1600"))
        p.drawText(QRectF(r.left(), r.top() + r.height() * 0.40, r.width(), r.height() * 0.58), Qt.AlignCenter,
                   str(weeks))
    p.restore()


def paint_emoji(p: QPainter, r: QRectF, text: str, alpha: float = 1.0) -> None:
    p.save()
    p.setOpacity(p.opacity() * alpha)
    f = QFont("Segoe UI Emoji")
    f.setPixelSize(max(8, round(min(r.width(), r.height()) * 0.78)))
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(r, Qt.AlignCenter, text)
    p.restore()


class Confetti:
    """Papirbiter som drysser ned over skjermen. Hver bit regnes ut fra alderen sin, så ingenting må huskes."""
    LIFE = 5.0

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.bits: list[tuple] = []

    def burst(self, now: float, count: int = 140) -> None:
        self.bits = [b for b in self.bits if now - b[0] < self.LIFE][-400:]
        r = self.rng
        for _ in range(count):
            self.bits.append((now + r.uniform(0.0, 0.9), r.random(), r.uniform(-0.10, 0.10), r.uniform(0.22, 0.50),
                              r.uniform(0, 6.28), r.uniform(-7, 7), r.choice(CONFETTI), r.uniform(7, 14),
                              r.uniform(0.6, 1.6), r.random() < 0.3))

    def active(self, now: float) -> bool:
        return any(now - b[0] < self.LIFE for b in self.bits)

    def paint(self, p: QPainter, w: float, h: float, k: float, now: float) -> None:
        if not self.bits:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        alive = []
        for b in self.bits:
            born, x0, vx, vy, spin0, spin, color, size, sway, round_ = b
            age = now - born
            if age >= self.LIFE:
                continue
            alive.append(b)
            if age < 0:
                continue
            x = (x0 + vx * age) * w + math.sin(age * 2.2 * sway + spin0) * 26 * k
            y = -30 * k + (vy * age + 0.11 * age * age) * h
            if y > h + 30 * k:
                continue
            p.save()
            p.translate(x, y)
            p.rotate(math.degrees(spin0 + spin * age))
            p.setOpacity(min(1.0, (self.LIFE - age) / 0.8))
            p.setBrush(QColor(color))
            s = size * k
            flip = abs(math.cos(age * 5 * sway + spin0))      # biten vender seg i fallet
            if round_:
                p.drawEllipse(QPointF(0, 0), s * 0.45, s * 0.45 * max(0.25, flip))
            else:
                p.drawRect(QRectF(-s / 2, -s * 0.3 * max(0.2, flip), s, s * 0.6 * max(0.2, flip)))
            p.restore()
        self.bits = alive
        p.restore()
