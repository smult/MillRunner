"""Lista over steg og gjentakelser. Radene tegnes selv; data leses rett fra økta."""

from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QWidget)

from .. import units as U
from ..editing import item_at
from ..workout import Repeat, Workout, fmt_time
from . import theme as T
from .theme import Icon, font, mix, qc, speed_color
from .widgets import accent_gradient, fmt_num

ROLE_PATH = Qt.UserRole + 1
INDENT = 26          # innrykk for steg i en gjentakelse
COLS = (("TID", 66), ("STIGNING", 84), ("FART", 106), ("LENGDE", 84))   # fra høyre mot venstre
EDGE = 18


def col_rects(width: float, top: float, height: float) -> dict[str, QRectF]:
    out, right = {}, width - EDGE
    for name, w in COLS:
        out[name] = QRectF(right - w, top, w, height)
        right -= w
    out["NAVN"] = QRectF(0, top, right - 8, height)
    return out


def key(path: tuple) -> str:
    return ".".join(map(str, path))


class _Header(QWidget):
    def __init__(self, view: "StepList"):
        super().__init__(view)
        self.view = view

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        f = font(11, 600)
        f.setLetterSpacing(f.SpacingType.AbsoluteSpacing, 0.6)
        p.setFont(f)
        p.setPen(QColor(T.TEXT3))
        cols = col_rects(self.view.viewport().width(), 0, self.height())
        for name, r in cols.items():
            if name == "NAVN":
                p.drawText(r.adjusted(22, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, "STEG")
            else:
                p.drawText(r, Qt.AlignRight | Qt.AlignVCenter, "TEMPO" if name == "FART" and U.is_pace() else name)
        p.setPen(QPen(qc("#ffffff", 0.07), 1))
        p.drawLine(8, self.height() - 1, self.width() - 8, self.height() - 1)


class _Delegate(QStyledItemDelegate):
    def __init__(self, view: "StepList"):
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, 42)

    def paint(self, p: QPainter, option, index) -> None:
        w = self.view.workout
        path = tuple(int(x) for x in index.data(ROLE_PATH).split("."))
        try:
            obj = item_at(w, path)
        except IndexError:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect)
        child = len(path) == 2
        sel = bool(option.state & QStyle.State_Selected)
        hov = bool(option.state & QStyle.State_MouseOver)
        box = r.adjusted(6 + (INDENT if child else 0), 2, -6, -2)

        if child:  # kobling fra gjentakelsen ned til stegene
            last = path[1] == len(w.items[path[0]].items) - 1
            x = r.left() + 6 + 14
            pen = QPen(qc(T.ACCENT, 0.55), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.center().y() if last else r.bottom()))
            p.drawLine(QPointF(x, r.center().y()), QPointF(x + 8, r.center().y()))

        if sel or hov:
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.085 if sel else 0.04))
            p.drawRoundedRect(box, 7, 7)
        if sel:
            ind = QRectF(box.left(), box.center().y() - 9, 3, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(accent_gradient(ind))
            p.drawRoundedRect(ind, 1.5, 1.5)

        cols = col_rects(r.width(), r.top(), r.height())
        x = box.left() + 14
        if isinstance(obj, Repeat):
            p.setPen(QColor(T.ACCENT2))
            p.setFont(font(15, 400, "icon"))
            p.drawText(QRectF(x - 3, r.top(), 18, r.height()), Qt.AlignCenter, Icon.REPEAT)
            f = font(14, 600)
            p.setFont(f)
            p.setPen(QColor(T.TEXT))
            p.drawText(QRectF(x + 24, r.top(), 200, r.height()), Qt.AlignLeft | Qt.AlignVCenter, "Gjenta")
            bx = x + 24 + QFontMetricsF(f).horizontalAdvance("Gjenta") + 10
            badge = f"{obj.count} ×"
            fb = font(12, 700)
            bw = QFontMetricsF(fb).horizontalAdvance(badge) + 16
            br = QRectF(bx, r.center().y() - 11, bw, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(T.ACCENT, 0.28))
            p.drawRoundedRect(br, 11, 11)
            p.setPen(mix(T.ACCENT, "#ffffff", 0.62))
            p.setFont(fb)
            p.drawText(br, Qt.AlignCenter, badge)
            p.setPen(QColor(T.TEXT3))
            p.setFont(font(12))
            n = len(obj.items)
            p.drawText(QRectF(br.right() + 10, r.top(), 120, r.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{n} steg")
            p.setPen(QColor(T.TEXT2))
            p.setFont(font(14, 600))
            secs = sum(s.seconds for s in obj.items) * obj.count
            p.drawText(cols["TID"], Qt.AlignRight | Qt.AlignVCenter, fmt_time(secs))
            p.restore()
            return

        bar = QRectF(x, r.center().y() - 10, 4, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(speed_color(obj.speed))
        p.drawRoundedRect(bar, 2, 2)
        f = font(14, 500)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        name_r = QRectF(x + 16, r.top(), cols["NAVN"].right() - x - 16, r.height())
        p.drawText(name_r, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(f).elidedText(obj.name, Qt.ElideRight, name_r.width()))
        p.setPen(QColor(T.TEXT2))
        p.setFont(font(14))
        p.drawText(cols["LENGDE"], Qt.AlignRight | Qt.AlignVCenter, obj.length_text())
        p.drawText(cols["TID"], Qt.AlignRight | Qt.AlignVCenter, fmt_time(obj.seconds))
        # fart: tallet tydelig, enheten dempet
        unit_f, num_f = font(12), font(14, 600)
        unit = " " + U.unit()
        uw = QFontMetricsF(unit_f).horizontalAdvance(unit)
        fr = cols["FART"]
        p.setFont(unit_f)
        p.setPen(QColor(T.TEXT3))
        p.drawText(fr, Qt.AlignRight | Qt.AlignVCenter, unit)
        p.setFont(num_f)
        p.setPen(QColor(T.TEXT))
        p.drawText(fr.adjusted(0, 0, -uw, 0), Qt.AlignRight | Qt.AlignVCenter, U.fmt(obj.speed))
        if obj.incline is None:
            p.setPen(QColor(T.TEXT3))
            p.setFont(font(14))
            p.drawText(cols["STIGNING"], Qt.AlignRight | Qt.AlignVCenter, "–")
        else:
            p.setPen(QColor(T.INC))
            p.setFont(font(14, 500))
            p.drawText(cols["STIGNING"], Qt.AlignRight | Qt.AlignVCenter, f"{fmt_num(obj.incline)} %")
        p.restore()


class StepList(QListWidget):
    selection_changed = Signal()
    HEAD = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.workout = Workout()
        self.setFrameShape(QFrame.NoFrame)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_Hover)
        self.setItemDelegate(_Delegate(self))
        self.setViewportMargins(0, self.HEAD, 0, 0)
        self._head = _Header(self)
        self.itemSelectionChanged.connect(self.selection_changed.emit)
        self.verticalScrollBar().rangeChanged.connect(lambda *_: self._head.update())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._head.setGeometry(0, 0, self.width(), self.HEAD)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if not self.count():
            p = QPainter(self.viewport())
            p.setPen(QColor(T.TEXT3))
            p.setFont(font(14))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Ingen steg ennå. Fyll inn til høyre og trykk «Legg til steg».")

    # ------------------------------------------------------------ innhold og markering
    def rebuild(self, workout: Workout, select: list[tuple] | None = None) -> None:
        self.workout = workout
        self.blockSignals(True)
        self.clear()
        for i, it in enumerate(workout.items):
            self._add((i,), "Gjenta" if isinstance(it, Repeat) else it.name)
            if isinstance(it, Repeat):
                for j, s in enumerate(it.items):
                    self._add((i, j), s.name)
        self.blockSignals(False)
        self.select(select or [])

    def _add(self, path: tuple, text: str) -> None:
        item = QListWidgetItem(self)
        item.setData(ROLE_PATH, key(path))
        item.setData(Qt.AccessibleTextRole, text)

    def _item(self, path: tuple) -> QListWidgetItem | None:
        k = key(path)
        return next((self.item(n) for n in range(self.count()) if self.item(n).data(ROLE_PATH) == k), None)

    def select(self, paths: list[tuple]) -> None:
        self.blockSignals(True)
        self.clearSelection()
        items = [it for it in map(self._item, paths) if it]
        if items:
            self.setCurrentItem(items[-1], QItemSelectionModel.NoUpdate)
            for it in items:
                it.setSelected(True)
            self.scrollToItem(items[-1])
        self.blockSignals(False)
        self.selection_changed.emit()

    def selected_paths(self) -> list[tuple]:
        return sorted(tuple(int(x) for x in it.data(ROLE_PATH).split(".")) for it in self.selectedItems())

    def refresh(self) -> None:
        self.viewport().update()
        self._head.update()
