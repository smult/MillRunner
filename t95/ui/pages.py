"""Sidene «Mølle» (finn, test og velg) og «Innstillinger» (overlay og om programmet)."""

from __future__ import annotations

import asyncio
import os
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetricsF, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QScrollArea, QSlider, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import __version__, ftms
from .. import street as SV
from .. import units as U
from .. import update as UP
from . import theme as T
from .streetview import check_key
from .theme import Icon, font, qc
from .widgets import (Button, Card, Segmented, Spinner, Stepper, Switch, accent_gradient, fmt_num, hline, label,
                      paint_logo)

ABOUT = ("Lag intervalløkter eller løp ruter med ekte høydeprofil på en tredemølle med Bluetooth FTMS (f.eks. Master Fitness T95). "
         "Mens økta går vises et overlay øverst på skjermen, også over video i fullskjerm.")
SAFETY = "Mølla sin stoppknapp og sikkerhetsnøkkel virker alltid."


def friendly_error(e: BaseException) -> str:
    name = type(e).__name__
    if name == "BleakBluetoothNotAvailableError":
        return "Fant ingen Bluetooth-adapter på denne PC-en."
    if name == "BleakDeviceNotFoundError":
        return "Fant ikke mølla. Er den slått på, og er andre apper koblet fra?"
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return "Tidsavbrudd mot mølla. Er den slått på og i nærheten?"
    return str(e) or name


def page_layout(page: QWidget, title: str, caption: str) -> QVBoxLayout:
    v = QVBoxLayout(page)
    v.setContentsMargins(24, 20, 24, 14)
    v.setSpacing(14)
    head = QVBoxLayout()
    head.setSpacing(2)
    head.addWidget(label(title, "title"))
    head.addWidget(label(caption, "body2", wrap=True))
    v.addLayout(head)
    return v


def log_box(placeholder: str) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setPlaceholderText(placeholder)
    box.setFrameShape(QFrame.NoFrame)
    return box


# ====================================================================== mølle

class _DeviceDelegate(QStyledItemDelegate):
    def __init__(self, page: "DevicePage"):
        super().__init__(page)
        self.page = page

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, 58)

    def paint(self, p: QPainter, option, index) -> None:
        addr, name, rssi, ftms_ok = self.page.rows[index.row()]
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect)
        box = r.adjusted(6, 2, -6, -2)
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

        tile = QRectF(box.left() + 14, box.center().y() - 18, 36, 36)
        col = T.ACCENT2 if ftms_ok else T.TEXT3
        p.setPen(Qt.NoPen)
        p.setBrush(qc(col, 0.14))
        p.drawRoundedRect(tile, 9, 9)
        p.setPen(QColor(col))
        p.setFont(font(17, 400, "icon"))
        p.drawText(tile, Qt.AlignCenter, Icon.BLUETOOTH)

        x = tile.right() + 12
        f = font(14, 600)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        shown = name or "(uten navn)"
        p.drawText(QRectF(x, box.top() + 8, box.width() - 260, 20), Qt.AlignLeft | Qt.AlignVCenter, shown)
        nx = x + QFontMetricsF(f).horizontalAdvance(shown) + 10
        for text, c in ((("FTMS", T.GREEN),) if ftms_ok else ()) + (
                (("VALGT", T.ACCENT2),) if addr == self.page.app.settings.get("address") else ()):
            fb = font(10, 700)
            bw = QFontMetricsF(fb).horizontalAdvance(text) + 14
            br = QRectF(nx, box.top() + 9, bw, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(c, 0.18))
            p.drawRoundedRect(br, 9, 9)
            p.setPen(QColor(c))
            p.setFont(fb)
            p.drawText(br, Qt.AlignCenter, text)
            nx += bw + 6
        p.setPen(QColor(T.TEXT3))
        p.setFont(font(12, 400, "mono"))
        p.drawText(QRectF(x, box.top() + 29, 260, 18), Qt.AlignLeft | Qt.AlignVCenter, addr)

        # signalstyrke
        bars = 4 if rssi > -60 else 3 if rssi > -72 else 2 if rssi > -84 else 1
        bx = box.right() - 16 - 4 * 7
        for n in range(4):
            h = 6 + n * 4
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.TEXT if n < bars else "#3a4150"))
            p.drawRoundedRect(QRectF(bx + n * 7, box.center().y() + 9 - h, 4, h), 1.5, 1.5)
        p.setPen(QColor(T.TEXT3))
        p.setFont(font(12))
        p.drawText(QRectF(bx - 82, box.top(), 72, box.height()), Qt.AlignRight | Qt.AlignVCenter, f"{rssi} dBm")
        p.restore()


class DevicePage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.rows: list[tuple] = []
        self.scanned = False
        self.busy = False
        v = page_layout(self, "Mølle",
                        "Slå på mølla og lukk andre apper (Kinomap, Zwift, mobil) som er koblet til den.")
        body = QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body, 1)

        # enheter
        card = Card(pad=0, spacing=0)
        head = QHBoxLayout()
        head.setContentsMargins(18, 14, 14, 10)
        head.setSpacing(10)
        head.addWidget(label("Enheter i nærheten", "subtitle"))
        head.addStretch(1)
        self.spinner = Spinner()
        head.addWidget(self.spinner)
        self.btn_scan = Button("Søk", Icon.SEARCH)
        self.btn_scan.clicked.connect(self.scan)
        head.addWidget(self.btn_scan)
        card.box.addLayout(head)
        self.lbl = label("Trykk Søk for å lete etter mølla.", "caption")
        self.lbl.setContentsMargins(18, 0, 18, 8)
        card.box.addWidget(self.lbl)
        self.list = QListWidget()
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(Qt.WA_Hover)
        self.list.setItemDelegate(_DeviceDelegate(self))
        self.list.itemDoubleClicked.connect(lambda _: self.choose())
        card.box.addWidget(self.list, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(14, 10, 14, 14)
        foot.setSpacing(8)
        self.btn_test = Button("Test valgt mølle", Icon.CHART)
        self.btn_test.clicked.connect(self.test)
        self.btn_use = Button("Bruk valgt mølle", Icon.CHECK, "tonal")
        self.btn_use.clicked.connect(self.choose)
        foot.addWidget(self.btn_test)
        foot.addStretch(1)
        foot.addWidget(self.btn_use)
        card.box.addLayout(foot)
        body.addWidget(card, 5)

        right = QVBoxLayout()
        right.setSpacing(14)
        body.addLayout(right, 4)
        cur = Card(spacing=4)
        cur.box.addWidget(label("VALGT MØLLE", "caption"))
        self.lbl_name = label("", "subtitle")
        self.lbl_addr = label("", "caption")
        self.lbl_addr.setStyleSheet(f'font-family: "{T.family("mono")}";')
        cur.box.addWidget(self.lbl_name)
        cur.box.addWidget(self.lbl_addr)
        right.addWidget(cur)
        rep = Card(spacing=8)
        rep.box.addWidget(label("Testrapport", "subtitle"))
        self.report = log_box("Marker mølla og trykk «Test valgt mølle» for å se om den tar imot styring "
                              "av fart og stigning.")
        rep.box.addWidget(self.report, 1)
        right.addWidget(rep, 3)
        logc = Card(spacing=8)
        logc.box.addWidget(label("Logg", "subtitle"))
        self.log = log_box("Her kommer meldinger fra økta.")
        logc.box.addWidget(self.log, 1)
        right.addWidget(logc, 2)
        self.refresh_device()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self.scanned:
            QTimer.singleShot(150, self.scan)

    # ------------------------------------------------------------ hjelpere
    def _wait(self, fut, done) -> None:
        if fut.done():
            try:
                try:
                    res, err = fut.result(), None
                except Exception as e:  # noqa: BLE001
                    res, err = None, e
                done(res, err)
            except RuntimeError:  # vinduet ble lukket mens vi ventet
                pass
            return
        QTimer.singleShot(200, lambda: self._wait(fut, done))

    def _busy(self, on: bool) -> None:
        self.busy = on
        self.btn_scan.setEnabled(not on)
        self.btn_test.setEnabled(not on)
        (self.spinner.start if on else self.spinner.stop)()

    def add_log(self, msg: str) -> None:
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S')}  {msg}")

    def refresh_device(self) -> None:
        a = self.app.settings.get("address")
        self.lbl_name.setText((self.app.settings.get("device_name") or "Mølle") if a else "Ingen valgt")
        self.lbl_addr.setText(a or "Søk, marker mølla i lista og trykk «Bruk valgt mølle».")
        self.list.viewport().update()

    def _selected(self):
        row = self.list.currentRow()
        if row < 0 or not self.list.selectedItems():
            self.app.toast("Velg en enhet i lista først.", "warn")
            return None
        return self.rows[row][0], self.rows[row][1]

    # ------------------------------------------------------------ handlinger
    def scan(self) -> None:
        if self.busy:
            return
        self.scanned = True
        self._busy(True)
        self.lbl.setText("Søker i 8 sekunder …")
        self.list.clear()
        self.rows = []

        def done(rows, err):
            self._busy(False)
            if err:
                self.lbl.setText(friendly_error(err))
                return
            self.rows = list(rows)
            for _ in rows:
                QListWidgetItem(self.list)
            first = next((n for n, r in enumerate(rows) if r[3]), None)
            if first is not None:
                self.list.setCurrentRow(first)
            n_ftms = sum(1 for r in rows if r[3])
            self.lbl.setText(f"Fant {len(rows)} enheter, {n_ftms} med FTMS (treningsapparat).")

        self._wait(self.app.worker.submit(ftms.scan(8)), done)

    def test(self) -> None:
        s = self._selected()
        if not s or self.busy:
            return
        self._busy(True)
        self.report.setPlainText("Kobler til og leser hva mølla støtter …")

        def done(lines, err):
            self._busy(False)
            self.report.setPlainText("\n".join(lines) if lines else f"Feil: {friendly_error(err)}")

        self._wait(self.app.worker.submit(ftms.inspect(s[0])), done)

    def choose(self) -> None:
        s = self._selected()
        if not s:
            return
        self.app.settings["address"], self.app.settings["device_name"] = s
        self.app.save_settings()
        self.app.update_device()
        self.app.toast(f"Bruker {s[1] or 'mølla'} ({s[0]}).", "ok")


# ====================================================================== innstillinger

class ScreenPreview(QWidget):
    """Liten skjerm som viser hvor overlayet havner. Klikk til venstre, i midten eller til høyre for å flytte det."""
    clicked = Signal(str)

    def __init__(self, position: str, scale: float, parent=None):
        super().__init__(parent)
        self.position, self.scale = position, scale
        self.setMinimumHeight(170)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Klikk der overlayet skal ligge")

    def set(self, position: str, scale: float) -> None:
        self.position, self.scale = position, scale
        self.update()

    def _screen(self) -> QRectF:
        w = min(self.width() - 8.0, (self.height() - 26) * 16 / 9)
        h = w * 9 / 16
        return QRectF((self.width() - w) / 2, 4, w, h)

    def mousePressEvent(self, e) -> None:
        s = self._screen()
        t = (e.position().x() - s.left()) / max(1.0, s.width())
        self.clicked.emit("topleft" if t < 1 / 3 else "top" if t < 2 / 3 else "topright")

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self._screen()
        g = QLinearGradient(s.topLeft(), s.bottomRight())   # «video» i bakgrunnen
        g.setColorAt(0, QColor("#2a2145"))
        g.setColorAt(0.55, QColor("#16314a"))
        g.setColorAt(1, QColor("#0f1a26"))
        p.setPen(QPen(QColor("#3a4150"), 2))
        p.setBrush(g)
        p.drawRoundedRect(s, 8, 8)
        c, d = s.center(), s.height() * 0.11
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#ffffff", 0.16))
        p.drawPolygon(QPolygonF([QPointF(c.x() - d * 0.8, c.y() - d), QPointF(c.x() + d, c.y()),
                                 QPointF(c.x() - d * 0.8, c.y() + d)]))
        # fot
        p.setBrush(QColor("#3a4150"))
        p.drawRoundedRect(QRectF(c.x() - 34, s.bottom() + 8, 68, 5), 2.5, 2.5)
        p.drawRect(QRectF(c.x() - 5, s.bottom() + 1, 10, 8))
        # overlayet
        k = s.width() / 1920
        w, h = max(26.0, 330 * k * self.scale), max(7.0, 64 * k * self.scale)
        m = 16 * k + 3
        x = {"topleft": s.left() + m, "top": c.x() - w / 2, "topright": s.right() - m - w}[self.position]
        r = QRectF(x, s.top() + m, w, h)
        p.setPen(QPen(qc("#ffffff", 0.35), 1))
        p.setBrush(QColor("#161920"))
        p.drawRoundedRect(r, min(5.0, h / 2), min(5.0, h / 2))
        bar = QRectF(r.left() + 3, r.bottom() - 3, (r.width() - 6) * 0.6, 1.6)
        p.setPen(Qt.NoPen)
        p.setBrush(accent_gradient(bar))
        p.drawRect(bar)


class SettingsPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        s = app.settings
        v = page_layout(self, "Innstillinger", "Endringene lagres med en gang og gjelder fra neste økt.")
        inner = QWidget()               # siden ruller når vinduet er lavt
        column = QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 0, 0)
        body = QHBoxLayout()
        body.setSpacing(14)
        column.addLayout(body)
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inner)
        scroll.viewport().setAutoFillBackground(False)
        inner.setAutoFillBackground(False)
        v.addWidget(scroll, 1)

        card = Card(pad=0, spacing=0)
        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 12)
        top.setSpacing(2)
        top.addWidget(label("Overlay", "subtitle"))
        top.addWidget(label("Vises øverst på skjermen mens økta går. Klikk går rett gjennom til programmet under.",
                            "body2", wrap=True))
        card.box.addLayout(top)

        self.seg_pos = Segmented([("Venstre", "topleft"), ("Midten", "top"), ("Høyre", "topright")], s["position"])
        self.seg_pos.changed.connect(lambda _: self._changed())
        self._row(card, "Plassering", "Hvor øverst på skjermen overlayet ligger", self.seg_pos)

        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        self.sl_scale = QSlider(Qt.Horizontal)
        self.sl_scale.setRange(2, 12)                 # × 0,25
        self.sl_scale.setPageStep(1)
        self.sl_scale.setValue(round(s["scale"] / 0.25))
        self.sl_scale.setFixedWidth(180)
        self.sl_scale.valueChanged.connect(lambda _: self._changed())
        self.lbl_scale = label("")
        self.lbl_scale.setFixedWidth(52)
        self.lbl_scale.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.sl_scale)
        h.addWidget(self.lbl_scale)
        self._row(card, "Størrelse", "Større er lettere å lese på avstand", box)

        self.st_alert = Stepper(fmt_num(s["alert"]), step=5, lo=5, hi=60)
        self.st_alert.changed.connect(self._changed)
        self._row(card, "Varsel før skifte", "Sekunder med stor nedtelling før farten endres", self.st_alert)
        self.st_delay = Stepper(fmt_num(s["delay"]), step=5, lo=0, hi=60)
        self.st_delay.changed.connect(self._changed)
        self._row(card, "Nedtelling før start", "Sekunder fra du trykker Start til mølla går", self.st_delay)
        self.st_lead = Stepper(fmt_num(s["mill_countdown"]), step=1, lo=0, hi=15)
        self.st_lead.changed.connect(self._changed)
        self._row(card, "Møllas egen nedtelling", "Sekunder mølla teller ned selv. Start sendes så mye tidligere",
                  self.st_lead)
        self.sw_min = Switch(bool(s["minimize"]))
        self.sw_min.toggled.connect(lambda _: self._changed())
        self._row(card, "Minimer vinduet under økta", "Programmet kommer tilbake når økta er ferdig", self.sw_min)
        left = QVBoxLayout()
        left.setSpacing(14)
        left.addWidget(card)
        show = Card(pad=0, spacing=0)
        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 12)
        top.addWidget(label("Økter", "subtitle"))
        show.box.addLayout(top)
        self.seg_unit = Segmented([("km/t", U.KMH), ("min/km", U.PACE)], U.mode)
        self.seg_unit.changed.connect(app.set_speed_unit)
        self._row(show, "Fart vises som", "Gjelder økter, ruter og overlayet. Mølla styres likt uansett",
                  self.seg_unit)
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        self.btn_folder = Button("Åpne mappa", Icon.OPEN, tip="Mappa der øktene lagres")
        self.btn_folder.clicked.connect(self._open_folder)
        self.sw_save = Switch(bool(s["save_activity"]))
        self.sw_save.toggled.connect(lambda _: self._changed())
        h.addWidget(self.btn_folder)
        h.addWidget(self.sw_save)
        self._row(show, "Lagre økta som FIT-fil", "For Strava og Garmin Connect. Testmodus lagres ikke", box)
        left.addWidget(show)

        street = Card(pad=0, spacing=0)
        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 12)
        top.setSpacing(2)
        top.addWidget(label("Gatebilder", "subtitle"))
        top.addWidget(label("Google Street View i fullskjermvisningen av ei rute. Du trenger din egen nøkkel fra "
                            "Google Maps Platform med «Street View Static API» slått på. Når gatebilder er på, "
                            "sendes stedene langs ruta til Google.", "body2", wrap=True))
        street.box.addLayout(top)
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.ed_key = QLineEdit(app.google_key)
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText("Lim inn nøkkelen")
        self.ed_key.setFixedWidth(200)
        self.ed_key.editingFinished.connect(self._key_changed)
        self.btn_key = Button("Test", tip="Prøver nøkkelen med ett gratis oppslag hos Google")
        self.btn_key.clicked.connect(lambda: self._test_key())
        h.addWidget(self.ed_key)
        h.addWidget(self.btn_key)
        self._row(street, "Google-nøkkel", "Lagres kryptert på denne PC-en", box)
        self.btn_cloud = Button("Åpne Google Cloud", Icon.GLOBE, tip=SV.CONSOLE_URL)
        self.btn_cloud.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SV.CONSOLE_URL)))
        self._row(street, "Skaffe nøkkel", "Lag et prosjekt, slå på API-et og lag en API-nøkkel", self.btn_cloud)
        self.seg_step = Segmented([(f"{m} m", m) for m in SV.STEPS], s["street_step"])
        self.seg_step.changed.connect(lambda _: self._changed())
        self._row(street, "Nytt bilde hver", "Tettere bilder bruker mer av kvoten", self.seg_step)
        self.st_limit = Stepper(fmt_num(s["street_limit"]), step=500, lo=0, hi=1000000, width=72)
        self.st_limit.changed.connect(self._changed)
        self.lbl_limit = self._row(street, "Maks bilder per måned", "", self.st_limit)
        left.addWidget(street)
        left.addStretch(1)
        body.addLayout(left, 5)
        self._key_check = None
        self.show_budget()

        right = QVBoxLayout()
        right.setSpacing(14)
        body.addLayout(right, 4)
        prev = Card(spacing=12)
        self.preview = ScreenPreview(s["position"], s["scale"])
        self.preview.clicked.connect(lambda pos: self.seg_pos.set_value(pos, emit=True))
        prev.box.addWidget(self.preview, 1)
        self.btn_preview = Button("Forhåndsvis overlay", Icon.EYE, "tonal", height=36)
        self.btn_preview.setToolTip("Kjører en kort prøveøkt uten mølle, så du ser plassering og størrelse")
        self.btn_preview.clicked.connect(lambda: app.start_run(demo=True))
        prev.box.addWidget(self.btn_preview)
        right.addWidget(prev, 1)

        about = Card(spacing=10)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(_Logo())
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("T95 Intervall", "subtitle"))
        names.addWidget(label(f"Versjon {__version__}", "caption"))
        row.addLayout(names, 1)
        about.box.addLayout(row)
        about.box.addWidget(label(ABOUT, "body2", wrap=True))
        safe = label(SAFETY, wrap=True)
        safe.setStyleSheet(f"color: {T.INC}; font-size: 13px;")
        about.box.addWidget(safe)
        right.addWidget(about)

        upd = Card(pad=0, spacing=0)
        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 12)
        top.addWidget(label("Oppdatering", "subtitle"))
        upd.box.addLayout(top)
        self.sw_update = Switch(bool(s["auto_update"]))
        self.sw_update.toggled.connect(lambda _: self._changed())
        self._row(upd, "Oppdater automatisk", "Ser etter ny versjon ved start og laster den ned", self.sw_update)
        self.btn_update = Button("Se etter ny versjon", Icon.REFRESH)
        self.btn_update.clicked.connect(lambda: self._update_clicked())
        self.lbl_update = self._row(upd, f"Du har versjon {__version__}", "", self.btn_update)
        right.addWidget(upd)
        self.show_update()
        self._show_scale()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.show_budget()

    def show_update(self) -> None:
        """Hva oppdateringen holder på med, og hva knappen gjør nå."""
        u = self.app.updater
        v = u.release.version if u.release else ""
        text, button, glyph, kind = {
            UP.OFF: ("Gjelder exe-utgaven av programmet", "Se etter ny versjon", Icon.REFRESH, "standard"),
            UP.IDLE: ("Ikke sjekket ennå", "Se etter ny versjon", Icon.REFRESH, "standard"),
            UP.CHECKING: ("Ser etter ny versjon …", "Se etter ny versjon", Icon.REFRESH, "standard"),
            UP.DOWNLOADING: (f"Laster ned versjon {v} … {u.progress * 100:.0f} %", "Se etter ny versjon", Icon.REFRESH,
                             "standard"),
            UP.READY: (f"Versjon {v} er klar og installeres når du lukker", "Oppdater nå", Icon.CHECK, "accent"),
            UP.CURRENT: ("Du har siste versjon", "Se etter ny versjon", Icon.REFRESH, "standard"),
            UP.MANUAL: (f"Versjon {v} finnes, men må lastes ned for hånd", "Åpne nedlasting", Icon.GLOBE, "standard"),
            UP.ERROR: (u.error or "Noe gikk galt", "Prøv igjen", Icon.REFRESH, "standard"),
        }[u.state]
        if text != self.lbl_update.text():
            self.lbl_update.setText(text)
        if (button, kind) != (self.btn_update.text(), self.btn_update.kind):
            self.btn_update.set_content(button, glyph, kind)
        self.btn_update.setEnabled(u.state != UP.OFF and not u.busy)

    def _update_clicked(self) -> None:
        u = self.app.updater
        if u.state == UP.READY:
            self.app.install_update()
        elif u.state == UP.MANUAL and u.release:
            QDesktopServices.openUrl(QUrl(u.release.page))
        else:
            self.app.check_update()

    def show_budget(self) -> None:
        b = self.app.street_budget
        free = f"{SV.FREE_PER_MONTH:,}".replace(",", " ")
        self.lbl_limit.setText(f"Google gir {free} gratis. Brukt {b.used} denne måneden (talt på denne PC-en)"
                               if b.left or not b.limit else "Grensen er nådd for denne måneden")

    def _key_changed(self) -> None:
        self.app.set_google_key(self.ed_key.text())

    def _test_key(self) -> None:
        key = self.ed_key.text().strip()
        self._key_changed()
        if not key:
            self.app.toast("Lim inn nøkkelen først.", "warn")
            return
        self.btn_key.setEnabled(False)

        def done(ok: bool, text: str) -> None:
            self.btn_key.setEnabled(True)
            self.app.toast(text, "ok" if ok else "warn")

        self._key_check = check_key(key, done, self)

    @staticmethod
    def _row(card: Card, title: str, caption: str, control: QWidget) -> QWidget:
        card.box.addWidget(hline())
        row = QHBoxLayout()
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(label(title))
        cap = label(caption, "caption")
        text.addWidget(cap)
        row.addLayout(text, 1)
        row.addWidget(control, 0, Qt.AlignVCenter)
        card.box.addLayout(row)
        return cap

    def _open_folder(self) -> None:
        folder = self.app.activity_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            self.app.toast(f"Kunne ikke åpne mappa: {e}", "warn")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _show_scale(self) -> None:
        self.lbl_scale.setText(f"{round(self.sl_scale.value() * 25)} %")

    def _changed(self) -> None:
        s = self.app.settings
        s["position"] = self.seg_pos.value()
        s["scale"] = self.sl_scale.value() * 0.25
        s["minimize"] = self.sw_min.isChecked()
        s["save_activity"] = self.sw_save.isChecked()
        s["auto_update"] = self.sw_update.isChecked()
        s["street_step"] = self.seg_step.value()
        for key, st, lo, hi in (("alert", self.st_alert, 1, 600), ("delay", self.st_delay, 0, 600),
                                ("mill_countdown", self.st_lead, 0, 15), ("street_limit", self.st_limit, 0, 1000000)):
            v = st.number()
            if v is not None and lo <= v <= hi:
                s[key] = v
        self.app.street_budget.limit = int(s["street_limit"])
        self.show_budget()
        self._show_scale()
        self.preview.set(s["position"], s["scale"])
        self.app.save_settings()


class _Logo(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(44, 44)

    def paintEvent(self, _) -> None:
        paint_logo(QPainter(self), QRectF(0, 0, 44, 44))
