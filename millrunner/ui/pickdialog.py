"""Dialogen for å velge blant det som følger med programmet: eksempeløkter og løypene til kjente løp."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QWidget)

from . import theme as T
from .dialogs import SmokeDialog
from .theme import Icon, font, qc
from .widgets import Button, Card, accent_gradient, label


@dataclass
class Row:
    title: str
    sub: str            # linja under tittelen
    right: str          # tallet til høyre (lengde eller varighet)
    right_sub: str = ""
    glyph: str = Icon.RUN
    color: str = T.GREEN
    payload: object = None


class _Delegate(QStyledItemDelegate):
    def __init__(self, dialog: "PickDialog"):
        super().__init__(dialog)
        self.dialog = dialog

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, 60)

    def paint(self, p: QPainter, option, index) -> None:
        row: Row = self.dialog.rows[index.row()]
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(option.rect).adjusted(6, 2, -6, -2)
        sel = bool(option.state & QStyle.State_Selected)
        if sel or option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.085 if sel else 0.04))
            p.drawRoundedRect(box, 7, 7)
        if sel:
            ind = QRectF(box.left(), box.center().y() - 10, 3, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(accent_gradient(ind))
            p.drawRoundedRect(ind, 1.5, 1.5)

        tile = QRectF(box.left() + 14, box.center().y() - 17, 34, 34)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(row.color, 0.14))
        p.drawRoundedRect(tile, 9, 9)
        p.setPen(QColor(row.color))
        p.setFont(font(16, 400, "icon"))
        p.drawText(tile, Qt.AlignCenter, row.glyph)

        fd, fs = font(15, 600), font(12)
        dw = max(QFontMetricsF(fd).horizontalAdvance(row.right), QFontMetricsF(fs).horizontalAdvance(row.right_sub))
        right = QRectF(box.right() - 16 - dw, box.top(), dw, box.height())
        p.setFont(fd)
        p.setPen(QColor(T.TEXT))
        if row.right_sub:
            p.drawText(QRectF(right.left(), box.top() + 8, dw, 20), Qt.AlignVCenter | Qt.AlignRight, row.right)
            p.setFont(fs)
            p.setPen(QColor(T.TEXT3))
            p.drawText(QRectF(right.left(), box.top() + 30, dw, 18), Qt.AlignVCenter | Qt.AlignRight, row.right_sub)
        else:
            p.drawText(right, Qt.AlignVCenter | Qt.AlignRight, row.right)

        x = tile.right() + 12
        w = right.left() - 14 - x
        fn = font(14, 600)
        p.setFont(fn)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(x, box.top() + 8, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(fn).elidedText(row.title, Qt.ElideRight, w))
        p.setFont(fs)
        p.setPen(QColor(T.TEXT3))
        p.drawText(QRectF(x, box.top() + 30, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(fs).elidedText(row.sub, Qt.ElideRight, w))
        p.restore()


class PickDialog(SmokeDialog):
    """Ei liste å velge fra. picked er det valgte (Row.payload) når dialogen lukkes med Åpne, ellers None."""

    def __init__(self, parent: QWidget, title: str, intro: str, rows: list[Row], action: str = "Åpne",
                 note: str = ""):
        super().__init__(parent)
        self.rows = rows
        self.picked = None

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedSize(640, 600)
        head = QHBoxLayout()
        head.setContentsMargins(26, 20, 16, 2)
        lbl = label(title, "subtitle")
        lbl.setStyleSheet("font-size: 20px;")
        head.addWidget(lbl)
        head.addStretch(1)
        close = Button("", Icon.CANCEL, "subtle", tip="Lukk (Esc)")
        close.clicked.connect(self.reject)
        head.addWidget(close)
        card.box.addLayout(head)
        if intro:
            text = label(intro, "body2", wrap=True)
            text.setContentsMargins(26, 0, 26, 8)
            card.box.addWidget(text)

        self.list = QListWidget()
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setStyleSheet("QListWidget { background: transparent; }")
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(Qt.WA_Hover)
        self.list.setItemDelegate(_Delegate(self))
        for row in rows:
            item = QListWidgetItem()
            item.setToolTip(f"{row.title}\n{row.sub}")
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda _: self._pick())
        card.box.addWidget(self.list, 1)

        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }"
                           " QLabel { background: transparent; border: 0; }")
        bar = QHBoxLayout(foot)
        bar.setContentsMargins(26, 14, 26, 14)
        bar.setSpacing(14)
        bar.addWidget(label(note, "caption", wrap=True), 1)
        self.btn_pick = Button(action, Icon.CHECK, "accent", height=36)
        self.btn_pick.setMinimumWidth(130)
        self.btn_pick.clicked.connect(self._pick)
        self.btn_pick.setEnabled(bool(rows))
        bar.addWidget(self.btn_pick)
        card.box.addWidget(foot)
        self.set_card(card)
        if rows:
            self.list.setCurrentRow(0)
        self._default = self.list

    def _pick(self) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self.rows):
            self.picked = self.rows[i].payload
            self.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._pick()
        else:
            super().keyPressEvent(e)
