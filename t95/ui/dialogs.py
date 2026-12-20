"""Spørsmål som legger seg over vinduet (som ContentDialog i Windows 11) i stedet for løse meldingsbokser."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from . import theme as T
from .widgets import Button, Card, label


class SmokeDialog(QDialog):
    """Et kort midt i vinduet, med et røyklag over resten. Underklassene lager kortet og kaller set_card."""

    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self._smoke = True
        self._default = None
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(140)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))

    def set_card(self, card: QWidget) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)
        mid = QHBoxLayout()
        mid.addStretch(1)
        mid.addWidget(card)
        mid.addStretch(1)
        outer.addLayout(mid)
        outer.addStretch(1)

    def showEvent(self, e) -> None:
        win = self.parentWidget().window()
        self._smoke = win.isVisible()
        if self._smoke:
            self.setGeometry(QRect(win.mapToGlobal(QPoint(0, 0)), win.size()))
        else:   # vinduet er ikke oppe ennå (f.eks. feil ved oppstart): vis bare kortet, midt på skjermen
            size = self.sizeHint()
            self.setGeometry(QRect(QGuiApplication.primaryScreen().availableGeometry().center()
                                   - QPoint(size.width() // 2, size.height() // 2), size))
        self.setWindowOpacity(0.0)
        self._fade.start()
        if self._default:
            self._default.setFocus(Qt.OtherFocusReason)
        super().showEvent(e)

    def paintEvent(self, _) -> None:
        if not self._smoke:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()   # røyklag; avrundet nederst så det følger vinduet i Windows 11
        r = QRectF(self.rect())
        path.moveTo(r.topLeft())
        path.lineTo(r.topRight())
        path.lineTo(r.right(), r.bottom() - 8)
        path.quadTo(r.right(), r.bottom(), r.right() - 8, r.bottom())
        path.lineTo(r.left() + 8, r.bottom())
        path.quadTo(r.left(), r.bottom(), r.left(), r.bottom() - 8)
        path.closeSubpath()
        p.fillPath(path, QColor(0, 0, 0, 140))


class ContentDialog(SmokeDialog):
    def __init__(self, parent: QWidget, title: str, text: str, buttons: list[tuple[str, str, str]],
                 cancel: str | None = None):
        super().__init__(parent)
        self.key, self.cancel = cancel, cancel

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedWidth(460)
        body = QVBoxLayout()
        body.setContentsMargins(26, 24, 26, 24)
        body.setSpacing(12)
        t = label(title, "subtitle", wrap=True)
        t.setStyleSheet("font-size: 20px;")
        body.addWidget(t)
        msg = label(text, wrap=True)
        msg.setStyleSheet(f"color: {T.TEXT2}; font-size: 14px;")
        body.addWidget(msg)
        card.box.addLayout(body)

        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }")
        row = QHBoxLayout(foot)
        row.setContentsMargins(26, 18, 26, 18)
        row.setSpacing(8)
        if len(buttons) == 1:
            row.addStretch(1)
        for k, text_, kind in buttons:
            b = Button(text_, kind=kind, height=34)
            b.setMinimumWidth(130)
            b.setFocusPolicy(Qt.StrongFocus)
            b.clicked.connect(lambda _=False, k=k: self._done(k))
            row.addWidget(b, 0 if len(buttons) == 1 else 1)
            if kind in ("accent", "danger") and self._default is None:
                self._default = b
        card.box.addWidget(foot)

        self.set_card(card)

    def _done(self, key: str) -> None:
        self.key = key
        self.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.key = self.cancel
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            w = self.focusWidget()
            (w if isinstance(w, Button) else self._default or w).click()
        else:
            super().keyPressEvent(e)


def ask(parent: QWidget, title: str, text: str, buttons: list[tuple[str, str, str]] | None = None,
        cancel: str | None = None) -> str | None:
    """Viser spørsmålet og returnerer nøkkelen til knappen som ble valgt (cancel ved Esc).

    buttons: (nøkkel, tekst, type) der type er accent, danger eller standard.
    """
    win = parent.window()
    if win.isMinimized():
        win.showNormal()
    dlg = ContentDialog(parent, title, text, buttons or [("ok", "OK", "accent")], cancel)
    dlg.exec()
    return dlg.key
