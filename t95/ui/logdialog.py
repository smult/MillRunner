"""Løpsloggen: alt en løper har løpt, med mulighet til å slette løp man ikke vil ha med."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from .. import profiles as P
from .. import runlog as RL
from .. import units as U
from . import dialogs
from . import theme as T
from .dialogs import SmokeDialog
from .fun import paint_medal, paint_star
from .theme import Icon, font, mix, qc
from .widgets import Button, Card, label

ROW_H = 56


class _Row(QAbstractButton):
    """Ett løp. Klikk for å velge det til sletting."""

    def __init__(self, item: RL.Item):
        super().__init__()
        self.item = item
        self.setCheckable(True)
        self.setFixedHeight(ROW_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.toggled.connect(lambda _: self.update())

    def sizeHint(self) -> QSize:
        return QSize(600, ROW_H)

    def enterEvent(self, _) -> None:
        self.update()

    def leaveEvent(self, _) -> None:
        self.update()

    def paintEvent(self, _) -> None:
        it = self.item
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -4.5)
        on, hot = self.isChecked(), self.underMouse() or self.hasFocus()
        p.setPen(QPen(qc(T.RED, 0.75) if on else qc("#ffffff", 0.14 if hot else 0.07), 1))
        p.setBrush(mix("#1b1f28", T.RED, 0.16) if on else QColor("#20242d" if hot else "#1a1d25"))
        p.drawRoundedRect(r, 9, 9)

        box = QRectF(r.left() + 12, r.center().y() - 10, 20, 20)       # avkrysning
        p.setPen(QPen(QColor(T.RED) if on else qc("#ffffff", 0.35), 1.4))
        p.setBrush(QColor(T.RED) if on else Qt.NoBrush)
        p.drawRoundedRect(box, 5, 5)
        if on:
            p.setFont(font(12, 400, "icon"))
            p.setPen(QColor("#ffffff"))
            p.drawText(box, Qt.AlignCenter, Icon.CHECK)

        p.setFont(font(15, 400, "icon"))
        p.setPen(QColor(T.ACCENT2 if it.kind == P.ROUTE else T.ACCENT))
        p.drawText(QRectF(r.left() + 42, r.top(), 22, r.height()), Qt.AlignCenter,
                   Icon.MAP if it.kind == P.ROUTE else Icon.RUN)

        # til høyre: resultatet, og merkelappene under
        right = r.right() - 14
        speed = U.text(it.speed, True) if it.speed > 0 else ""
        p.setFont(font(14, 600, "display"))
        p.setPen(QColor(T.TEXT))
        text = RL.result(it) + (f"  ·  {speed}" if speed else "")
        tw = QFontMetricsF(p.font()).horizontalAdvance(text)
        p.drawText(QRectF(right - tw, r.top() + 7, tw + 2, 20), Qt.AlignRight | Qt.AlignVCenter, text)
        x = right
        y = r.top() + 30
        tags = [(t, c) for t, c in (("Test", T.INC if it.sim else ""), ("Ikke fullført", "" if it.complete else T.UP))
                if c]
        p.setFont(font(11, 600))
        fm = QFontMetricsF(p.font())
        for t, c in tags:
            w = fm.horizontalAdvance(t) + 14
            chip = QRectF(x - w, y, w, 17)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(c, 0.16))
            p.drawRoundedRect(chip, 8.5, 8.5)
            p.setPen(QColor(c))
            p.drawText(chip, Qt.AlignCenter, t)
            x -= w + 6
        if it.stars:
            t = str(it.stars)
            w = fm.horizontalAdvance(t)
            p.setPen(QColor(T.TEXT2))
            p.drawText(QRectF(x - w, y, w + 1, 17), Qt.AlignRight | Qt.AlignVCenter, t)
            paint_star(p, QRectF(x - w - 17, y, 14, 17).center(), 6.5)
            x -= w + 24
        if it.medal:
            paint_medal(p, QRectF(x - 19, y - 1, 20, 20), it.medal)
            x -= 25

        left = r.left() + 72
        room = max(60.0, min(right - tw, x) - 14 - left)
        p.setFont(font(14.5, 600))
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(left, r.top() + 7, room, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(it.name or "Uten navn", Qt.ElideRight, room))
        p.setFont(font(12, 500))
        p.setPen(QColor(T.TEXT2))
        kind = "Rute" if it.kind == P.ROUTE else "Økt"
        p.drawText(QRectF(left, r.top() + 28, room, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   f"{kind}  ·  {RL.when(it.start)}")


class LogDialog(SmokeDialog):
    """Løpene til løperen som er valgt. Kryss av de som skal bort, og slett dem samlet."""

    def __init__(self, parent: QWidget, app):
        super().__init__(parent)
        self.app = app
        self.rows: list[_Row] = []
        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedWidth(760)
        body = QVBoxLayout()
        body.setContentsMargins(26, 22, 26, 16)
        body.setSpacing(8)
        title = label(f"Løpene til {app.profile.name}", "subtitle")
        title.setStyleSheet("font-size: 22px;")
        body.addWidget(title)
        sub = label("Kryss av løpene du vil slette. Rekorder, bestetider, merker, rekka og ghost regnes ut på nytt "
                    "av løpene som står igjen. Lagrede filer med økter (FIT) og det som er sendt til Strava, røres "
                    "ikke.", wrap=True)
        sub.setStyleSheet(f"color: {T.TEXT2}; font-size: 13.5px;")
        body.addWidget(sub)
        pick = QHBoxLayout()
        pick.setSpacing(8)
        self.btn_test = Button("Velg testløp", height=30)
        self.btn_test.clicked.connect(lambda: self.select(lambda i: i.sim))
        self.btn_part = Button("Velg ufullførte", height=30)
        self.btn_part.clicked.connect(lambda: self.select(lambda i: not i.complete))
        self.btn_none = Button("Fjern valg", kind="subtle", height=30)
        self.btn_none.clicked.connect(lambda: self.select(None))
        pick.addWidget(self.btn_test)
        pick.addWidget(self.btn_part)
        pick.addWidget(self.btn_none)
        pick.addStretch(1)
        body.addSpacing(4)
        body.addLayout(pick)

        self.inner = QWidget()
        self.list = QVBoxLayout(self.inner)
        self.list.setContentsMargins(0, 0, 8, 0)
        self.list.setSpacing(0)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.inner)
        scroll.viewport().setAutoFillBackground(False)
        self.inner.setAutoFillBackground(False)             # setWidget slår det på: da blir bakgrunnen svart
        scroll.setFixedHeight(6 * ROW_H + 10)
        self.scroll = scroll
        self.lbl_empty = label("Ingen løp ennå.", wrap=True)
        self.lbl_empty.setStyleSheet(f"color: {T.TEXT2}; font-size: 14px;")
        body.addWidget(self.lbl_empty)
        body.addWidget(scroll)
        card.box.addLayout(body)

        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }")
        row = QHBoxLayout(foot)
        row.setContentsMargins(26, 16, 26, 16)
        row.setSpacing(8)
        self.lbl_count = label("", "caption")
        self.lbl_count.setStyleSheet(f"color: {T.TEXT2}; font-size: 13px; background: transparent; border: none;")
        row.addWidget(self.lbl_count, 1)
        self.btn_delete = Button("Slett valgte", Icon.DELETE, "danger", height=34)
        self.btn_delete.setMinimumWidth(150)
        self.btn_delete.clicked.connect(lambda: self.delete())
        close = Button("Lukk", height=34)
        close.setMinimumWidth(110)
        close.clicked.connect(self.accept)
        row.addWidget(self.btn_delete)
        row.addWidget(close)
        card.box.addWidget(foot)
        self._default = close
        self.fill()
        self.set_card(card)

    def fill(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.rows = []
        for item in self.app.run_items():
            row = _Row(item)
            row.toggled.connect(lambda _: self.show_count())
            self.list.addWidget(row)
            self.rows.append(row)
        self.list.addStretch(1)
        self.lbl_empty.setVisible(not self.rows)
        self.scroll.setVisible(bool(self.rows))
        self.show_count()

    def chosen(self) -> list[RL.Item]:
        return [r.item for r in self.rows if r.isChecked()]

    def select(self, test) -> None:
        """Krysser av løpene testen slår til på, i tillegg til de som alt er valgt. None fjerner alle kryss."""
        for r in self.rows:
            if test is None:
                r.setChecked(False)
            elif test(r.item):
                r.setChecked(True)

    def show_count(self) -> None:
        items = [r.item for r in self.rows]
        tests, parts = sum(1 for i in items if i.sim), sum(1 for i in items if not i.complete)
        n = len(self.chosen())
        text = f"{len(items)} løp" + (f", {tests} i testmodus" if tests else "") + \
            (f", {parts} ikke fullført" if parts else "")
        self.lbl_count.setText(text + (f"  ·  {n} valgt" if n else ""))
        self.btn_delete.setEnabled(n > 0)
        self.btn_delete.setText(f"Slett {n} løp" if n else "Slett valgte")
        self.btn_delete.updateGeometry()
        self.btn_test.setVisible(tests > 0)
        self.btn_part.setVisible(parts > 0)
        self.btn_none.setVisible(n > 0)

    def delete(self, ask: bool = True) -> None:
        items = self.chosen()
        if not items:
            return
        n = len(items)
        if ask and dialogs.ask(self, f"Slette {n} løp?",
                               "Løpene fjernes fra loggen og fra ghost-lageret. Det kan ikke angres.",
                               [("ok", f"Slett {n} løp", "danger"), ("cancel", "Avbryt", "standard")],
                               cancel="cancel") != "ok":
            return
        self.app.delete_runs(items)
        self.fill()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(e)
