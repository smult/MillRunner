"""Løperne: figuren i menyen, «Hvem skal løpe?» og dialogen for å lage eller endre en løper."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .. import profiles as P
from . import dialogs
from . import theme as T
from .dialogs import SmokeDialog
from .fun import flame_scale, paint_flame
from .theme import Icon, font, mix, qc
from .widgets import Button, Card, label

COLUMNS = 4


def paint_avatar(p: QPainter, r: QRectF, profile: P.Profile, ring: bool = False, flame: int = 0) -> None:
    """
    Rund figur i løperens farge, med dyret eller forbokstaven i. «flame» er rekka løperen har (uker på rad med
    minst to løp): da brenner en flamme ved figuren, større jo lenger rekka er.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    side = min(r.width(), r.height())
    c = QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side)
    if ring:
        p.setPen(QPen(QColor(profile.color), max(2.0, side * 0.05)))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c.adjusted(-side * 0.09, -side * 0.09, side * 0.09, side * 0.09))
    p.setPen(Qt.NoPen)
    p.setBrush(mix(profile.color, "#10131a", 0.62))
    p.drawEllipse(c)
    p.setPen(QPen(qc(profile.color, 0.85), max(1.2, side * 0.035)))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(c.adjusted(1, 1, -1, -1))
    if profile.avatar:
        f = QFont("Segoe UI Emoji")
        f.setPixelSize(max(8, round(side * 0.54)))
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(c.adjusted(0, side * 0.02, 0, side * 0.02), Qt.AlignCenter, profile.avatar)
    else:
        p.setFont(font(side * 0.46, 700, "display"))
        p.setPen(QColor(profile.color))
        p.drawText(c, Qt.AlignCenter, profile.initial)
    if flame > 0:
        h = side * 0.62 * flame_scale(flame)
        paint_flame(p, QRectF(c.right() - h * 0.56, c.bottom() - h * 0.90, h * 0.80, h), flame)
    p.restore()


class ProfileChip(QAbstractButton):
    """Løperen som er valgt, nederst i menyen. Klikk for å bytte."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.profile: P.Profile | None = None
        self.flame = 0
        self.setFixedSize(64, 64)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def set_profile(self, profile: P.Profile, flame: int = 0) -> None:
        self.profile, self.flame = profile, flame
        streak = f"\nRekke: {flame} {'uke' if flame == 1 else 'uker'} på rad med minst to løp" if flame else ""
        self.setToolTip(f"{profile.name} løper nå. Klikk for å bytte løper{streak}")
        self.update()

    def enterEvent(self, _) -> None:
        self.update()

    def leaveEvent(self, _) -> None:
        self.update()

    def paintEvent(self, _) -> None:
        if not self.profile:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self.underMouse():
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.05))
            p.drawRoundedRect(r, 8, 8)
        paint_avatar(p, QRectF(r.center().x() - 17, 6, 34, 34), self.profile, flame=self.flame)
        p.setFont(font(11, 600))
        p.setPen(QColor(T.TEXT))
        text = QFontMetricsF(p.font()).elidedText(self.profile.name, Qt.ElideRight, r.width() - 4)
        p.drawText(QRectF(2, 42, r.width() - 4, 18), Qt.AlignCenter, text)


class _Tile(QAbstractButton):
    """En løper å velge i «Hvem skal løpe?»."""
    edit = Signal()

    def __init__(self, profile: P.Profile | None, sub: str = "", current: bool = False, flame: int = 0):
        super().__init__()
        self.profile, self.sub, self.current, self.flame = profile, sub, current, flame
        self.setFixedSize(150, 168)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.btn_edit = None
        if profile:
            self.btn_edit = Button(glyph=Icon.EDIT, kind="subtle", tip="Endre navn, figur og farge")
            self.btn_edit.setParent(self)
            self.btn_edit.setFocusPolicy(Qt.NoFocus)
            self.btn_edit.move(self.width() - self.btn_edit.sizeHint().width() - 4, 4)
            self.btn_edit.clicked.connect(lambda: self.edit.emit())

    def sizeHint(self) -> QSize:
        return QSize(150, 168)

    def enterEvent(self, _) -> None:
        self.update()

    def leaveEvent(self, _) -> None:
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        hot = self.underMouse() or self.hasFocus()
        col = self.profile.color if self.profile else T.TEXT2
        p.setPen(QPen(qc(col, 0.9) if self.current else qc("#ffffff", 0.16 if hot else 0.08),
                      2 if self.current else 1))
        p.setBrush(qc(col, 0.12 if hot else 0.07) if self.profile else qc("#ffffff", 0.05 if hot else 0.02))
        p.drawRoundedRect(r, 12, 12)
        if self.profile:
            paint_avatar(p, QRectF(r.center().x() - 38, 22, 76, 76), self.profile, flame=self.flame)
            name = self.profile.name
        else:
            p.setPen(QPen(qc("#ffffff", 0.25), 1.5, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(r.center().x() - 38, 22, 76, 76))
            p.setFont(font(26, 400, "icon"))
            p.setPen(QColor(T.TEXT2))
            p.drawText(QRectF(r.center().x() - 38, 22, 76, 76), Qt.AlignCenter, Icon.ADD)
            name = "Ny løper"
        p.setFont(font(15, 600))
        p.setPen(QColor(T.TEXT))
        name = QFontMetricsF(p.font()).elidedText(name, Qt.ElideRight, r.width() - 16)
        p.drawText(QRectF(r.left() + 8, 106, r.width() - 16, 24), Qt.AlignCenter, name)
        if self.sub:
            p.setFont(font(12, 400))
            p.setPen(QColor(T.TEXT2))
            p.drawText(QRectF(r.left() + 6, 130, r.width() - 12, 20), Qt.AlignCenter, self.sub)


class _Swatch(QAbstractButton):
    """Ett valg av farge eller figur."""

    def __init__(self, value: str, is_color: bool):
        super().__init__()
        self.value, self.is_color = value, is_color
        self.setCheckable(True)
        self.setFixedSize(40, 40)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        on = self.isChecked()
        if self.is_color:
            p.setPen(QPen(QColor("#ffffff"), 2) if on else Qt.NoPen)
            p.setBrush(QColor(self.value))
            p.drawEllipse(r.adjusted(4, 4, -4, -4) if not on else r.adjusted(2, 2, -2, -2))
            return
        p.setPen(QPen(qc(T.ACCENT2, 0.9), 2) if on else QPen(qc("#ffffff", 0.08), 1))
        p.setBrush(qc("#ffffff", 0.10 if on or self.underMouse() else 0.03))
        p.drawRoundedRect(r, 9, 9)
        if self.value:
            f = QFont("Segoe UI Emoji")
            f.setPixelSize(20)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignCenter, self.value)
        else:                       # ingen figur: forbokstaven vises i stedet
            p.setFont(font(15, 700))
            p.setPen(QColor(T.TEXT2))
            p.drawText(r, Qt.AlignCenter, "Aa")


def _foot(card: Card) -> QHBoxLayout:
    foot = QFrame()
    foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                       " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }")
    row = QHBoxLayout(foot)
    row.setContentsMargins(26, 16, 26, 16)
    row.setSpacing(8)
    card.box.addWidget(foot)
    return row


class EditProfile(SmokeDialog):
    """Lag en ny løper, eller endre navn, figur og farge på en som finnes."""

    def __init__(self, parent: QWidget, app, profile: P.Profile | None):
        super().__init__(parent)
        self.app, self.profile = app, profile
        self.deleted = False
        draft = profile or P.make("", app.profiles)
        self.color, self.avatar = draft.color, draft.avatar

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedWidth(430)
        body = QVBoxLayout()
        body.setContentsMargins(26, 22, 26, 22)
        body.setSpacing(12)
        title = label("Endre løper" if profile else "Ny løper", "subtitle")
        title.setStyleSheet("font-size: 20px;")
        body.addWidget(title)
        self.ed_name = QLineEdit(profile.name if profile else "")
        self.ed_name.setPlaceholderText("Navn")
        self.ed_name.setMaxLength(P.MAX_NAME)
        self.ed_name.returnPressed.connect(self._save)
        body.addWidget(self.ed_name)
        self.swatches: list[_Swatch] = []
        for caption, values, is_color in (("Figur", P.AVATARS + ("",), False), ("Farge", P.COLORS, True)):
            body.addWidget(label(caption, "label"))
            grid = QGridLayout()
            grid.setSpacing(6)
            for n, v in enumerate(values):
                sw = _Swatch(v, is_color)
                sw.setChecked(v == (self.color if is_color else self.avatar))
                sw.clicked.connect(lambda _=False, sw=sw: self._pick(sw))
                grid.addWidget(sw, n // 8, n % 8)
                self.swatches.append(sw)
            grid.setColumnStretch(8, 1)
            body.addLayout(grid)
        card.box.addLayout(body)

        row = _foot(card)
        if profile and len(app.profiles) > 1:
            self.btn_delete = Button("Slett løper", Icon.DELETE, height=34, tip="Sletter løperen og alt som er lagret")
            self.btn_delete.clicked.connect(self._delete)
            row.addWidget(self.btn_delete)
        row.addStretch(1)
        cancel = Button("Avbryt", height=34)
        cancel.clicked.connect(self.reject)
        self.btn_save = Button("Lagre" if profile else "Legg til", kind="accent", height=34)
        self.btn_save.setMinimumWidth(110)
        self.btn_save.clicked.connect(self._save)
        row.addWidget(cancel)
        row.addWidget(self.btn_save)
        self._default = self.ed_name
        self.set_card(card)

    def _pick(self, sw: _Swatch) -> None:
        if sw.is_color:
            self.color = sw.value
        else:
            self.avatar = sw.value
        for other in self.swatches:
            if other.is_color == sw.is_color:
                other.setChecked(other is sw)

    def _save(self) -> None:
        name = P.clean_name(self.ed_name.text())
        if not name:
            self.ed_name.setFocus()
            return
        if self.profile:
            self.app.edit_profile(self.profile.id, name, self.color, self.avatar)
        else:
            self.profile = self.app.add_profile(name, self.color, self.avatar)
        self.accept()

    def _delete(self) -> None:
        p = self.profile
        if dialogs.ask(self, f"Slette {p.name}?",
                       "Alle løpene, rekordene og ghostene til denne løperen slettes fra PC-en. Det kan ikke angres.",
                       [("ok", "Slett", "danger"), ("cancel", "Avbryt", "standard")], cancel="cancel") != "ok":
            return
        if self.app.delete_profile(p.id):
            self.deleted = True
            self.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(e)


class ProfileDialog(SmokeDialog):
    """Hvem skal løpe? Velg en løper, eller lag en ny."""

    def __init__(self, parent: QWidget, app):
        super().__init__(parent)
        self.app = app
        self.tiles: list[_Tile] = []
        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        body = QVBoxLayout()
        body.setContentsMargins(26, 22, 26, 22)
        body.setSpacing(6)
        title = label("Hvem skal løpe?", "subtitle")
        title.setStyleSheet("font-size: 22px;")
        body.addWidget(title)
        sub = label("Hver løper har sine egne løp, rekorder og ghoster, og sin egen fart på rutene.", wrap=True)
        sub.setStyleSheet(f"color: {T.TEXT2}; font-size: 14px;")
        body.addWidget(sub)
        body.addSpacing(10)
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        body.addLayout(self.grid)
        card.box.addLayout(body)
        row = _foot(card)
        row.addStretch(1)
        close = Button("Lukk", height=34)
        close.setMinimumWidth(110)
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.card = card
        self._fill()
        self.set_card(card)

    def _fill(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.tiles = []
        app = self.app
        entries = [(p, app.profile_totals(p)) for p in app.profiles]
        if len(app.profiles) < P.MAX_PROFILES:
            entries.append((None, ""))
        for n, (p, sub) in enumerate(entries):
            tile = _Tile(p, sub, p is app.profile, app.streak(p) if p else 0)
            tile.clicked.connect(lambda _=False, p=p: self._chosen(p))
            tile.edit.connect(lambda p=p: self._edit(p))
            self.grid.addWidget(tile, n // COLUMNS, n % COLUMNS)
            self.tiles.append(tile)
            if p is app.profile:
                self._default = tile
        self.card.setFixedWidth(52 + min(COLUMNS, max(2, len(entries))) * 162 - 12)
        self.card.adjustSize()

    def _chosen(self, profile: P.Profile | None) -> None:
        if profile is None:
            dlg = EditProfile(self, self.app, None)
            if dlg.exec() and dlg.profile:
                profile = dlg.profile
            else:
                return
        if self.app.set_profile(profile.id):
            self.accept()

    def _edit(self, profile: P.Profile) -> None:
        EditProfile(self, self.app, profile).exec()
        self._fill()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and isinstance(self.focusWidget(), _Tile):
            self.focusWidget().click()
        else:
            super().keyPressEvent(e)
