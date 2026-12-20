"""Egne kontroller i Windows 11-stil: knapper, brytere, segmentvalg, kort, varsler."""

from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import units as U
from . import theme as T
from .theme import Icon, font, mix, qc

INK = "#090b10"  # tekst på lyse/fargede flater


class Fade:
    """En verdi som glir mykt mot et mål og tegner eieren på nytt underveis."""

    def __init__(self, widget: QWidget, ms: int = 140, start: float = 0.0):
        self.v = start
        self._w = widget
        self._a = QVariantAnimation(widget)
        self._a.setDuration(ms)
        self._a.setEasingCurve(QEasingCurve.OutCubic)
        self._a.valueChanged.connect(self._set)

    def _set(self, v) -> None:
        self.v = float(v)
        self._w.update()

    def to(self, target: float) -> None:
        self._a.stop()
        self._a.setStartValue(float(self.v))
        self._a.setEndValue(float(target))
        self._a.start()

    def jump(self, target: float) -> None:
        self._a.stop()
        self.v = float(target)
        self._w.update()


def accent_gradient(rect: QRectF) -> QLinearGradient:
    g = QLinearGradient(rect.topLeft(), rect.bottomRight())
    g.setColorAt(0, QColor(T.ACCENT))
    g.setColorAt(1, QColor(T.ACCENT2))
    return g


def label(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    return lb


# ---------------------------------------------------------------- logo

def paint_logo(p: QPainter, r: QRectF) -> None:
    """Avrundet rute med fiolett-til-cyan-gradient og tre søyler (rolig, drag, rolig)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(accent_gradient(r))
    s = r.width()
    p.drawRoundedRect(r, s * 0.24, s * 0.24)
    p.setBrush(QColor("#ffffff"))
    base, bw = r.top() + s * 0.76, s * 0.15
    for i, h in enumerate((0.26, 0.52, 0.36)):
        x = r.left() + s * (0.2 + i * 0.225)
        p.drawRoundedRect(QRectF(x, base - s * h, bw, s * h), s * 0.045, s * 0.045)
    p.restore()


def logo_pixmap(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_logo(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def logo_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        icon.addPixmap(logo_pixmap(s))
    return icon


# ---------------------------------------------------------------- kort

class Card(QFrame):
    def __init__(self, parent=None, radius: float = 10, color: str = T.SURFACE, pad: int = 16, spacing: int = 12):
        super().__init__(parent)
        self.radius, self.color = radius, color
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(pad, pad, pad, pad)
        self.box.setSpacing(spacing)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(qc("#ffffff", 0.07), 1))
        p.setBrush(QColor(self.color))
        p.drawRoundedRect(r, self.radius, self.radius)


# ---------------------------------------------------------------- knapp

class Button(QAbstractButton):
    """kind: accent (gradient), tonal (dempet aksent), standard, subtle (gjennomsiktig), danger."""

    def __init__(self, text: str = "", glyph: str = "", kind: str = "standard", tip: str = "", height: int = 32,
                 parent=None):
        super().__init__(parent)
        self.glyph, self.kind, self._h = glyph, kind, height
        self.setText(text)
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self._hover = Fade(self, 130)
        self._key_focus = False
        if not text:
            self.setFixedWidth(height)

    def set_content(self, text: str, glyph: str, kind: str) -> None:
        if bool(text) != bool(self.text()):   # bare ikon <-> ikon og tekst
            self.setMinimumWidth(0 if text else self._h)
            self.setMaximumWidth(16777215 if text else self._h)
        self.setText(text)
        self.glyph, self.kind = glyph, kind
        self.updateGeometry()
        self.update()

    def _font(self):
        return font(15 if self._h >= 40 else 14, 600 if self.kind in ("accent", "danger", "tonal") else 500)

    def _glyph_px(self) -> float:
        return 16 if self._h >= 40 else 14

    def sizeHint(self) -> QSize:
        if not self.text():
            return QSize(self._h, self._h)
        pad = 20 if self._h >= 40 else 14
        w = QFontMetricsF(self._font()).horizontalAdvance(self.text()) + 2 * pad
        if self.glyph:
            w += self._glyph_px() + 9
        return QSize(math.ceil(w), self._h)

    minimumSizeHint = sizeHint

    def enterEvent(self, e) -> None:
        self._hover.to(1)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover.to(0)
        super().leaveEvent(e)

    def focusInEvent(self, e) -> None:
        self._key_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self._key_focus = False
        super().focusOutEvent(e)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.38)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = 8 if self._h >= 40 else 6
        h, down = self._hover.v, self.isDown()
        fg = QColor(T.TEXT)
        if self.kind == "accent":
            p.setPen(Qt.NoPen)
            p.setBrush(accent_gradient(r))
            p.drawRoundedRect(r, rad, rad)
            p.setBrush(qc("#000000", 0.18) if down else qc("#ffffff", 0.16 * h))
            p.drawRoundedRect(r, rad, rad)
            fg = QColor(INK)
        elif self.kind == "danger":
            p.setPen(Qt.NoPen)
            p.setBrush(mix(T.RED, "#ffffff", 0.14 * h) if not down else mix(T.RED, "#000000", 0.15))
            p.drawRoundedRect(r, rad, rad)
            fg = QColor(INK)
        elif self.kind == "tonal":
            p.setPen(QPen(qc(T.ACCENT, 0.55 + 0.3 * h), 1))
            p.setBrush(qc(T.ACCENT, 0.16 if down else 0.2 + 0.1 * h))
            p.drawRoundedRect(r, rad, rad)
            fg = mix(T.ACCENT, "#ffffff", 0.78)
        elif self.kind == "subtle":
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.04 if down else 0.075 * h))
            p.drawRoundedRect(r, rad, rad)
            fg = mix(T.TEXT2, T.TEXT, h)
        else:
            p.setPen(QPen(mix(T.STROKE, "#4a5263", h), 1))
            p.setBrush(mix(T.SURFACE2, T.SURFACE3, 0.0 if down else h))
            p.drawRoundedRect(r, rad, rad)
        if self._key_focus and self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), rad - 1, rad - 1)
        if down:
            fg.setAlphaF(0.75)

        p.setPen(fg)
        text, gpx = self.text(), self._glyph_px()
        if not text:
            p.setFont(font(gpx + 1, 400, "icon"))
            p.drawText(r, Qt.AlignCenter, self.glyph)
            return
        f = self._font()
        tw = QFontMetricsF(f).horizontalAdvance(text)
        total = tw + (gpx + 9 if self.glyph else 0)
        x = r.left() + (r.width() - total) / 2
        if self.glyph:
            p.setFont(font(gpx, 400, "icon"))
            p.drawText(QRectF(x, r.top(), gpx, r.height()), Qt.AlignCenter, self.glyph)
            x += gpx + 9
        p.setFont(f)
        p.drawText(QRectF(x, r.top() - 0.5, tw + 2, r.height()), Qt.AlignVCenter | Qt.AlignLeft, text)


# ---------------------------------------------------------------- bryter

class Switch(QAbstractButton):
    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(42, 22)
        self._pos = Fade(self, 160, 1.0 if checked else 0.0)
        self._hover = Fade(self, 120)
        self.setChecked(checked)
        self.toggled.connect(lambda on: self._pos.to(1 if on else 0))

    def enterEvent(self, e) -> None:
        self._hover.to(1)

    def leaveEvent(self, e) -> None:
        self._hover.to(0)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        t, h = self._pos.v, self._hover.v
        p.setPen(QPen(mix(T.TEXT3, "#00000000", t), 1.2))
        p.setBrush(mix(T.SURFACE2, T.SURFACE3, h))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        if t > 0:
            p.setOpacity(p.opacity() * t)
            p.setPen(Qt.NoPen)
            p.setBrush(accent_gradient(r))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setOpacity(p.opacity() / t)
        rad = 5.5 + 1.2 * h
        cx = r.left() + r.height() / 2 + (r.width() - r.height()) * t
        p.setPen(Qt.NoPen)
        p.setBrush(mix(T.TEXT2, INK, t))
        p.drawEllipse(QPointF(cx, r.center().y()), rad, rad)


# ---------------------------------------------------------------- segmentvalg

class Segmented(QWidget):
    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object]], value=None, height: int = 32, parent=None):
        super().__init__(parent)
        self.options = options
        self._i = max(0, next((n for n, (_, v) in enumerate(options) if v == value), 0))
        self._pos = Fade(self, 180, float(self._i))
        self._hover = -1
        self.setFixedHeight(height)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def value(self):
        return self.options[self._i][1]

    def set_value(self, value, emit: bool = False) -> None:
        i = next((n for n, (_, v) in enumerate(self.options) if v == value), None)
        if i is None or i == self._i:
            return
        self._i = i
        self._pos.to(i)
        if emit:
            self.changed.emit(self.value())

    def sizeHint(self) -> QSize:
        fm = QFontMetricsF(font(13, 600))
        w = max(fm.horizontalAdvance(t) for t, _ in self.options) + 26
        return QSize(math.ceil(w * len(self.options)) + 6, self.height())

    minimumSizeHint = sizeHint

    def _index_at(self, x: float) -> int:
        return max(0, min(len(self.options) - 1, int((x - 3) / ((self.width() - 6) / len(self.options)))))

    def mouseMoveEvent(self, e) -> None:
        i = self._index_at(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, _) -> None:
        self._hover = -1
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.isEnabled():
            self.set_value(self.options[self._index_at(e.position().x())][1], emit=True)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(T.STROKE), 1))
        p.setBrush(QColor("#12151b"))
        p.drawRoundedRect(r, 7, 7)
        w = (r.width() - 5) / len(self.options)
        pill = QRectF(r.left() + 2.5 + self._pos.v * w, r.top() + 2.5, w, r.height() - 5)
        p.setPen(QPen(qc("#ffffff", 0.08), 1))
        p.setBrush(QColor("#2b313d"))
        p.drawRoundedRect(pill, 5, 5)
        for i, (text, _) in enumerate(self.options):
            sel = i == self._i
            p.setFont(font(13, 600 if sel else 500))
            p.setPen(QColor(T.TEXT if sel or i == self._hover else T.TEXT2))
            p.drawText(QRectF(r.left() + 2.5 + i * w, r.top(), w, r.height()), Qt.AlignCenter, text)


# ---------------------------------------------------------------- tallfelt med − og +

def fmt_num(v: float) -> str:
    return f"{round(v, 3):g}".replace(".", ",")


class Stepper(QWidget):
    """Tekstfelt med − og +. Teksten tolkes av den som bruker feltet; knappene går i hele trinn."""
    changed = Signal()

    def __init__(self, text: str = "", step: float = 1, lo: float = 0, hi: float = 100, width: int = 64,
                 parent=None):
        super().__init__(parent)
        self.step, self.lo, self.hi = step, lo, hi
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.minus = Button(glyph=Icon.MINUS, tip="Ned")
        self.plus = Button(glyph=Icon.PLUS, tip="Opp")
        self.edit = QLineEdit(text)
        self.edit.setAlignment(Qt.AlignCenter)
        self.edit.setFixedWidth(width)
        for b, d in ((self.minus, -1), (self.plus, 1)):
            b.setAutoRepeat(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, d=d: self.bump(d))
        lay.addWidget(self.minus)
        lay.addWidget(self.edit)
        lay.addWidget(self.plus)
        self.edit.textChanged.connect(lambda _: self.changed.emit())
        self.edit.installEventFilter(self)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:
        if text != self.edit.text():
            self.edit.setText(text)

    def number(self) -> float | None:
        try:
            return float(self.edit.text().strip().replace(",", "."))
        except ValueError:
            return None

    def bump(self, d: int) -> None:
        v = self.number()
        if v is None:
            v = self.lo
        q = v / self.step
        q = math.floor(q + 1e-6) + 1 if d > 0 else math.ceil(q - 1e-6) - 1
        self.edit.setText(fmt_num(min(self.hi, max(self.lo, q * self.step))))

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.bump(1 if e.key() == Qt.Key_Up else -1)
            return True
        return super().eventFilter(obj, e)


class SpeedStepper(Stepper):
    """Fart, skrevet som km/t eller min/km etter valgt enhet. speed() gir alltid km/t."""

    def __init__(self, kmh: float, step: float = 0.5, lo: float = 0.5, hi: float = 25, width: int = 58,
                 parent=None):
        super().__init__(U.fmt(kmh), step, lo, hi, width, parent)
        self.show_unit()

    def show_unit(self) -> None:
        self.edit.setToolTip("Tempo kan skrives 7:30 eller 7,5" if U.is_pace() else "")

    def speed(self) -> float | None:
        try:
            v = U.parse(self.edit.text())
        except ValueError:
            return None
        return v if v > 0 else None

    def set_speed(self, kmh: float) -> None:
        self.setText(U.fmt(kmh))

    def bump(self, d: int) -> None:
        if not U.is_pace():
            super().bump(d)
            return
        v = self.speed()
        self.edit.setText(U.fmt(U.bump_pace(v, d, self.lo, self.hi) if v else self.lo))


def unit_button(app) -> Button:
    """Enheten ved siden av et fartsfelt. Klikk bytter mellom km/t og min/km."""
    b = Button(U.unit(), kind="subtle", tip="Bytt mellom km/t og min/km", height=28)
    b.clicked.connect(lambda: app.set_speed_unit(U.KMH if U.is_pace() else U.PACE))
    return b


# ---------------------------------------------------------------- nøkkeltall

class Stat(QWidget):
    """Ikon i farget rute, med verdi og liten ledetekst."""

    def __init__(self, glyph: str, caption: str, color: str, parent=None):
        super().__init__(parent)
        self.glyph, self.caption, self.color, self.value = glyph, caption, color, "–"
        self.setFixedHeight(44)

    def set(self, value: str, caption: str | None = None) -> None:
        caption = self.caption if caption is None else caption
        if value != self.value or caption != self.caption:
            self.value, self.caption = value, caption
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:
        w = max(QFontMetricsF(font(20, 600, "display")).horizontalAdvance(self.value),
                QFontMetricsF(font(12)).horizontalAdvance(self.caption))
        return QSize(math.ceil(40 + 12 + w + 4), 44)

    minimumSizeHint = sizeHint

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tile = QRectF(0, 2, 40, 40)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(self.color, 0.14))
        p.drawRoundedRect(tile, 10, 10)
        p.setPen(QColor(self.color))
        p.setFont(font(18, 400, "icon"))
        p.drawText(tile, Qt.AlignCenter, self.glyph)
        p.setPen(QColor(T.TEXT))
        p.setFont(font(20, 600, "display"))
        p.drawText(QRectF(52, 0, self.width() - 52, 26), Qt.AlignLeft | Qt.AlignVCenter, self.value)
        p.setPen(QColor(T.TEXT3))
        p.setFont(font(12))
        p.drawText(QRectF(52, 26, self.width() - 52, 16), Qt.AlignLeft | Qt.AlignVCenter, self.caption)


# ---------------------------------------------------------------- navigasjon

class NavRail(QWidget):
    """Smal meny til venstre med logo, ikon og tekst per side."""
    changed = Signal(int)
    ITEM_H, TOP = 62, 72

    def __init__(self, items: list[tuple[str, str]], bottom: int = 1, parent=None):
        super().__init__(parent)
        self.items, self.bottom = items, bottom      # de siste «bottom» ligger nederst
        self._i, self._hover = 0, -1
        self._extra: QWidget | None = None
        self._y = Fade(self, 220, 0.0)
        self.setFixedWidth(76)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def _rect(self, i: int) -> QRectF:
        n = len(self.items)
        if i >= n - self.bottom:
            y = self.height() - 10 - (n - i) * self.ITEM_H
        else:
            y = self.TOP + i * self.ITEM_H
        return QRectF(6, y, self.width() - 12, self.ITEM_H - 4)

    def current(self) -> int:
        return self._i

    def set_current(self, i: int) -> None:
        if i != self._i:
            self._i = i
            self._y.to(self._rect(i).top())
            self.changed.emit(i)
        self.update()

    def set_extra(self, widget: QWidget) -> None:
        """En egen knapp som ligger rett over de nederste valgene (løperen som er valgt)."""
        self._extra = widget
        widget.setParent(self)
        self._place_extra()
        widget.show()

    def _place_extra(self) -> None:
        if self._extra:
            y = self.height() - 10 - self.bottom * self.ITEM_H - self._extra.height() - 4
            self._extra.move((self.width() - self._extra.width()) // 2, max(self.TOP, y))

    def resizeEvent(self, _) -> None:
        self._y.jump(self._rect(self._i).top())
        self._place_extra()

    def _at(self, pos) -> int:
        return next((i for i in range(len(self.items)) if self._rect(i).contains(pos)), -1)

    def mouseMoveEvent(self, e) -> None:
        i = self._at(e.position())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, _) -> None:
        self._hover = -1
        self.update()

    def mousePressEvent(self, e) -> None:
        i = self._at(e.position())
        if i >= 0 and e.button() == Qt.LeftButton:
            self.set_current(i)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        paint_logo(p, QRectF((self.width() - 36) / 2, 18, 36, 36))
        for i, (glyph, text) in enumerate(self.items):
            r = self._rect(i)
            sel = i == self._i
            if sel or i == self._hover:
                p.setPen(Qt.NoPen)
                p.setBrush(qc("#ffffff", 0.07 if sel else 0.04))
                p.drawRoundedRect(r, 8, 8)
            p.setPen(QColor(T.ACCENT2 if sel else T.TEXT2))
            p.setFont(font(20, 400, "icon"))
            p.drawText(QRectF(r.left(), r.top() + 8, r.width(), 26), Qt.AlignCenter, glyph)
            p.setPen(QColor(T.TEXT if sel else T.TEXT2))
            p.setFont(font(11, 600 if sel else 400))
            p.drawText(QRectF(r.left(), r.top() + 34, r.width(), 18), Qt.AlignCenter, text)
        ind = QRectF(6, self._y.v + (self.ITEM_H - 4 - 20) / 2, 3, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(accent_gradient(ind))
        p.drawRoundedRect(ind, 1.5, 1.5)


# ---------------------------------------------------------------- venteindikator

class Spinner(QWidget):
    def __init__(self, size: int = 18, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._a = 0
        self._t = QTimer(self)
        self._t.setInterval(16)
        self._t.timeout.connect(self._step)
        self.hide()

    def _step(self) -> None:
        self._a = (self._a + 7) % 360
        self.update()

    def start(self) -> None:
        self.show()
        self._t.start()

    def stop(self) -> None:
        self._t.stop()
        self.hide()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.setPen(QPen(qc("#ffffff", 0.1), 2.4))
        p.drawEllipse(r)
        pen = QPen(QColor(T.ACCENT2), 2.4)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self._a * 16, 100 * 16)


# ---------------------------------------------------------------- kort beskjed nederst

class Toast(QWidget):
    """Beskjed som glir inn nederst i vinduet og forsvinner av seg selv."""
    COLORS = {"info": T.ACCENT2, "ok": T.GREEN, "warn": T.INC, "error": T.RED}
    GLYPHS = {"info": Icon.INFO, "ok": Icon.CHECK, "warn": Icon.WARNING, "error": Icon.WARNING}

    def __init__(self, parent: QWidget, bottom: int = 96):
        super().__init__(parent)
        self.text, self.kind, self.bottom = "", "info", bottom
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(180)
        self._fade.valueChanged.connect(lambda v: self._fx.setOpacity(float(v)))
        self._fade.finished.connect(lambda: self.hide() if self._fx.opacity() < 0.01 else None)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self._go(0.0))
        self.hide()

    def _go(self, to: float) -> None:
        self._fade.stop()
        self._fade.setStartValue(self._fx.opacity())
        self._fade.setEndValue(to)
        self._fade.start()

    def show_message(self, text: str, kind: str = "info", ms: int = 4200) -> None:
        self.text, self.kind = text, kind
        self.place()
        self.show()
        self.raise_()
        self._go(1.0)
        self._timer.start(ms)

    def place(self) -> None:
        par = self.parentWidget()
        fm = QFontMetricsF(font(14))
        max_w = max(200, par.width() - 160)
        tw = min(fm.horizontalAdvance(self.text), max_w - 62)
        lines = math.ceil(fm.horizontalAdvance(self.text) / max(1.0, tw))
        w, h = math.ceil(tw + 62), 28 + math.ceil(fm.lineSpacing() * lines)
        self.setGeometry((par.width() - w) // 2, par.height() - self.bottom - h, w, h)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        col = self.COLORS.get(self.kind, T.ACCENT2)
        p.setPen(QPen(mix(T.STROKE, col, 0.45), 1))
        p.setBrush(mix("#232833", col, 0.06))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor(col))
        p.setFont(font(16, 400, "icon"))
        p.drawText(QRectF(14, 0, 20, self.height()), Qt.AlignCenter, self.GLYPHS.get(self.kind, Icon.INFO))
        p.setPen(QColor(T.TEXT))
        p.setFont(font(14))
        p.drawText(QRectF(46, 0, self.width() - 60, self.height()), Qt.AlignVCenter | Qt.TextWordWrap, self.text)


class ProgressLine(QWidget):
    """Tynn fremdriftslinje."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.value: float | None = None
        self.setFixedHeight(4)

    def set(self, value: float | None) -> None:
        if value != self.value:
            self.value = value
            self.update()

    def paintEvent(self, _) -> None:
        if self.value is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#ffffff", 0.09))
        p.drawRoundedRect(r, 2, 2)
        fill = QRectF(r.left(), r.top(), r.width() * max(0.0, min(1.0, self.value)), r.height())
        if fill.width() >= 4:
            p.setBrush(accent_gradient(r))
            p.drawRoundedRect(fill, 2, 2)


class ElideLabel(QLabel):
    """Tekst på én linje som kuttes med … når det blir trangt, i stedet for å presse vinduet bredere."""

    def __init__(self, text: str = "", role: str = "", parent=None):
        super().__init__(text, parent)
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        fm = self.fontMetrics()
        p.drawText(self.rect(), self.alignment() | Qt.AlignVCenter,
                   fm.elidedText(self.text(), Qt.ElideRight, self.width()))


def hline() -> QFrame:
    ln = QFrame()
    ln.setFixedHeight(1)
    ln.setStyleSheet(f"background: {T.STROKE};")
    return ln


def clip_round(p: QPainter, r: QRectF, radius: float) -> None:
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    p.setClipPath(path)
