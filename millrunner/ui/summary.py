"""Dialogen etter økta: fila er lagret, og økta kan sendes til Strava eller importeres i Garmin Connect."""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .. import strava as S
from .. import units as U
from ..workout import fmt_time
from . import theme as T
from .dialogs import SmokeDialog
from .theme import Icon, font, qc
from .widgets import Button, Card, ElideLabel, Spinner, label

GARMIN_IMPORT = "https://connect.garmin.com/modern/import-data"

# knappen i Strava-raden: (tekst, ikon, type)
BUTTONS = {"setup": ("Koble til", Icon.GLOBE, "accent"), "grant": ("Gi tilgang", Icon.CHECK, "accent"),
           "ready": ("Send til Strava", Icon.UPLOAD, "accent"), "waiting": ("Avbryt", Icon.CANCEL, "standard"),
           "sending": ("Sender …", "", "standard"), "sent": ("Åpne på Strava", Icon.GLOBE, "standard"),
           "failed": ("Prøv igjen", Icon.REFRESH, "accent")}


def show_in_folder(path: str) -> None:
    """Åpner mappa i Utforsker med fila markert."""
    path = os.path.normpath(path)
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))
    except OSError:
        pass


class _Tile(QWidget):
    def __init__(self, glyph: str, color: str):
        super().__init__()
        self.glyph, self.color = glyph, color
        self.setFixedSize(38, 38)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(self.color, 0.14))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        p.setPen(QColor(self.color))
        p.setFont(font(17, 400, "icon"))
        p.drawText(self.rect(), Qt.AlignCenter, self.glyph)


class _Service(QFrame):
    """Én rad i dialogen: ikon, navn, forklaring og en knapp."""

    def __init__(self, glyph: str, color: str, title: str, button: tuple[str, str, str]):
        super().__init__()
        self.setObjectName("service")
        self.setStyleSheet(f"#service {{ background: {T.SURFACE}; border: 1px solid {T.STROKE}; border-radius: 10px; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 13, 14, 13)
        row.setSpacing(12)
        row.addWidget(_Tile(glyph, color), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        name = label(title)
        name.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.text = label("", wrap=True)
        col.addWidget(name)
        col.addWidget(self.text)
        row.addLayout(col, 1)
        self.spin = Spinner()
        row.addWidget(self.spin)
        self.btn = Button(*button, height=34)
        self.btn.setFixedWidth(168)
        self.btn.setFocusPolicy(Qt.StrongFocus)
        row.addWidget(self.btn)
        self.say("")

    def say(self, text: str, color: str = T.TEXT2) -> None:
        self.text.setStyleSheet(f"color: {color}; font-size: 13px;")
        self.text.setText(text)


class SummaryDialog(SmokeDialog):
    """
    Vises når en økt er lagret. Strava-raden går gjennom: koble til (setup) eller gi lov til å laste opp (grant),
    klar (ready), sender (sending) og sendt (sent). Ingenting sendes før brukeren trykker «Send til Strava».
    """

    def __init__(self, parent: QWidget, act, path: str, client, show_file=show_in_folder, note: str = ""):
        super().__init__(parent)
        self.act, self.path, self.client, self.show_file = act, path, client, show_file
        self.state = ""
        self.upload: S.Upload | None = None
        self.grant_failed = False

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedWidth(560)
        head = QHBoxLayout()
        head.setContentsMargins(26, 20, 16, 0)
        title = label("Økta er lagret", "subtitle")
        title.setStyleSheet("font-size: 20px;")
        head.addWidget(title)
        head.addStretch(1)
        close = Button("", Icon.CANCEL, "subtle", tip="Lukk (Esc)")
        close.clicked.connect(self.reject)
        head.addWidget(close)
        card.box.addLayout(head)

        body = QVBoxLayout()
        body.setContentsMargins(26, 2, 26, 22)
        body.setSpacing(10)
        self.lbl_name = ElideLabel(act.name)
        self.lbl_name.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.lbl_facts = label(self.facts())
        self.lbl_facts.setStyleSheet(f"color: {T.TEXT2}; font-size: 14px;")
        top = QVBoxLayout()
        top.setSpacing(2)
        top.addWidget(self.lbl_name)
        top.addWidget(self.lbl_facts)
        body.addLayout(top)
        self.lbl_note = label(note, wrap=True)      # ny rekord
        self.lbl_note.setStyleSheet(f"color: {T.INC}; font-size: 15px; font-weight: 600;")
        self.lbl_note.setVisible(bool(note))
        body.addWidget(self.lbl_note)
        body.addSpacing(4)
        self.strava = _Service(Icon.UPLOAD, T.UP, "Strava", BUTTONS["ready"])
        self.strava.btn.clicked.connect(self._strava_clicked)
        body.addWidget(self.strava)
        self.garmin = _Service(Icon.DOWNLOAD, T.DOWN, "Garmin Connect", ("Åpne importsiden", Icon.GLOBE, "standard"))
        self.garmin.say("Tar ikke imot økter direkte fra andre programmer. Åpne importsiden og dra inn fila fra "
                        "mappa som åpnes samtidig.")
        self.garmin.btn.clicked.connect(self._garmin_clicked)
        body.addWidget(self.garmin)
        card.box.addLayout(body)

        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }"
                           " QLabel { background: transparent; border: 0; }")
        row = QHBoxLayout(foot)
        row.setContentsMargins(26, 16, 26, 16)
        row.setSpacing(8)
        self.lbl_file = ElideLabel(os.path.basename(path), "caption")
        self.lbl_file.setToolTip(path)
        row.addWidget(self.lbl_file, 1)
        self.btn_show = Button("Vis fila", Icon.OPEN, height=34, tip="Åpner mappa med FIT-fila")
        self.btn_show.setFocusPolicy(Qt.StrongFocus)
        self.btn_show.clicked.connect(lambda: self.show_file(self.path))
        self.btn_close = Button("Lukk", height=34)
        self.btn_close.setMinimumWidth(110)
        self.btn_close.setFocusPolicy(Qt.StrongFocus)
        self.btn_close.clicked.connect(self.accept)
        row.addWidget(self.btn_show)
        row.addWidget(self.btn_close)
        card.box.addWidget(foot)
        self.set_card(card)
        self._default = self.btn_close       # Enter skal lukke, ikke sende noe
        self._refresh()

    def facts(self) -> str:
        a = self.act
        parts = ["Virtuelt løp" if a.virtual else "Løp på mølle", fmt_time(a.seconds),
                 f"{a.meters / 1000:.2f} km".replace(".", ",")]
        if a.seconds > 0:
            parts.append(U.text(a.meters / a.seconds * 3.6, True))
        return "  ·  ".join(parts)

    # ------------------------------------------------------------ Strava
    def _show(self, state: str, text: str, color: str = T.TEXT2) -> None:
        self.state = state
        (self.strava.spin.start if state in ("waiting", "sending") else self.strava.spin.stop)()
        content = BUTTONS[state]
        if state == "sent" and not (self.upload and self.upload.activity):
            content = ("Åpne Strava", Icon.GLOBE, "standard")
        self.strava.btn.set_content(*content)
        self.strava.btn.setEnabled(state != "sending")
        self.strava.say(text, color)

    def _refresh(self) -> None:
        """Viser det som passer til kontoen slik den er nå."""
        acc = self.client.account
        if acc.can_upload:
            who = f"Koblet til som {acc.athlete_name}. " if acc.athlete_name else ""
            kind = "virtuelt løp med ruta på kartet" if self.act.virtual else "løp på mølle"
            self._show("ready", f"{who}Økta sendes som {kind}.")
        elif acc.connected:
            self._show("grant", "MillRunner har bare lov til å lese ruter på Strava. Gi lov til å laste opp også. "
                                "Det godkjennes i nettleseren.")
        else:
            self._show("setup", "Koble til Strava-kontoen din, så kan økta sendes rett dit.")

    def _front(self) -> None:
        win = self.parentWidget().window()
        win.raise_()
        win.activateWindow()
        self.activateWindow()

    def _strava_clicked(self) -> None:
        acc = self.client.account
        if self.state == "waiting":
            self.client.cancel()
            self._refresh()
        elif self.state == "sent":
            self.client.open_url(self.upload.link)
        elif self.state == "sending":
            pass
        elif acc.can_upload:
            self._send()
        elif acc.connected and not self.grant_failed:
            self._show("waiting", "Venter på at du godkjenner i nettleseren …")
            self.client.reauthorize(self._granted)
        else:
            self._setup()

    def _granted(self, ok: bool, text: str) -> None:
        self._front()
        if not ok:      # neste forsøk går via oppsettet, der nøklene kan rettes
            self.grant_failed = True
            self._show("failed", text, T.RED)
        else:
            self._after_connect()

    def _setup(self) -> None:
        from .stravadialog import StravaDialog
        if StravaDialog(self, self.client, connect_only=True).exec():
            self.grant_failed = False
            self._after_connect()
        else:
            self._refresh()

    def _after_connect(self) -> None:
        acc = self.client.account
        if acc.connected and not acc.can_upload:
            self._show("grant", "Strava ga ikke MillRunner lov til å laste opp. Trykk «Gi tilgang» og la haken for "
                                "opplasting stå på.", T.RED)
        else:
            self._refresh()

    def _send(self) -> None:
        try:
            with open(self.path, "rb") as f:
                data = f.read()
        except OSError as e:
            self._show("failed", f"Kunne ikke lese fila: {e}", T.RED)
            return
        self._show("sending", "Sender økta til Strava …")
        a = self.act
        self.client.upload(data, S.upload_fields(a.name, a.start, a.virtual), self._uploaded)

    def _uploaded(self, up: S.Upload | None, error: str) -> None:
        if up is None:
            acc = self.client.account
            self._show("failed" if acc.can_upload else "grant" if acc.connected else "setup", error, T.RED)
            return
        self.upload = up
        if up.duplicate:
            self._show("sent", "Økta lå allerede på Strava.", T.GREEN)
        elif up.activity:
            self._show("sent", "Økta ligger på Strava.", T.GREEN)
        else:
            self._show("sent", "Økta er sendt. Strava behandler den fortsatt, så den dukker opp om litt.", T.GREEN)

    # ------------------------------------------------------------ Garmin og vindu
    def _garmin_clicked(self) -> None:
        self.show_file(self.path)
        self.client.open_url(GARMIN_IMPORT)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            w = self.focusWidget()
            (w if isinstance(w, Button) else self.btn_close).click()
        else:
            super().keyPressEvent(e)

    def done(self, result: int) -> None:
        self.client.cancel()     # ingenting skal svare til en lukket dialog
        super().done(result)
