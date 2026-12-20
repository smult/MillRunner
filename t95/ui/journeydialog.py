"""Dialogen «Nytt løpemål»: skriv start og mål, få forslag til vei og etapper, og rett på det som trengs."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .. import game as GM
from .. import places as PL
from .. import routing as RT
from . import dialogs
from . import theme as T
from .dialogs import SmokeDialog
from .theme import Icon
from .widgets import Button, Card, Stepper, fmt_num, label

ROW_H = 40


class Finder(QObject):
    """Slår opp steder, vei og stedsnavn i en egen tråd, så vinduet ikke fryser mens vi venter på nettet."""
    told = Signal(str)                      # hva som skjer nå
    done = Signal(object, object, str)      # veien (kan gjenbrukes), stedene (navn, km), feilmelding

    def __init__(self, parent=None, services=RT.SERVICES):
        super().__init__(parent)
        self.services = services
        self.cancelled = False
        self.thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def start(self, start: str, end: str, stages: int | None, road: PL.Road | None = None) -> None:
        self.cancelled = False
        self.thread = threading.Thread(target=self._run, args=(start, end, stages, road), name="reise", daemon=True)
        self.thread.start()

    def cancel(self) -> None:
        self.cancelled = True

    def _send(self, signal, *args) -> None:
        if self.cancelled:
            return
        try:
            signal.emit(*args)
        except RuntimeError:                # dialogen er lukket i mellomtiden
            pass

    def _run(self, start: str, end: str, stages: int | None, road: PL.Road | None) -> None:
        tell = lambda text: self._send(self.told, text)     # noqa: E731
        try:
            if road is None:
                road = PL.find_road(start, end, PL.get, PL.wait, tell, self.services)
            stops = PL.name_stops(road, stages, PL.get, PL.wait, tell, lambda: self.cancelled)
        except PL.PlaceError as e:
            self._send(self.done, road, None, str(e))
            return
        except Exception as e:  # noqa: BLE001 (en feil i tråden skal ikke bli hengende som «Finner …»)
            self._send(self.done, road, None, f"Noe gikk galt: {type(e).__name__}")
            return
        self._send(self.done, road, stops, "")


class _StopRow(QWidget):
    """Ett sted på reisen: navn og kilometer fra start."""
    remove = Signal(object)

    def __init__(self, name: str, km):
        super().__init__()
        self.setFixedHeight(ROW_H)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 8, 2)
        h.setSpacing(8)
        self.ed_name = QLineEdit(name)
        self.ed_name.setMaxLength(GM.MAX_PLACE)
        self.ed_name.setPlaceholderText("Stedsnavn")
        self.ed_km = QLineEdit(fmt_num(km) if km is not None else "")
        self.ed_km.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.ed_km.setFixedWidth(76)
        self.lbl_km = label("km", "label")
        self.btn_del = Button(glyph=Icon.DELETE, kind="subtle", tip="Fjern stedet")
        self.btn_del.setFocusPolicy(Qt.NoFocus)
        self.btn_del.clicked.connect(lambda: self.remove.emit(self))
        h.addWidget(self.ed_name, 1)
        h.addWidget(self.ed_km)
        h.addWidget(self.lbl_km)
        h.addWidget(self.btn_del)

    def km(self) -> float | None:
        try:
            return float(self.ed_km.text().strip().replace(",", ".").replace(" ", ""))
        except ValueError:
            return None


class JourneyDialog(SmokeDialog):
    """Lag et nytt løpemål, eller endre et som finnes. Resultatet ligger i journey (lagret) eller deleted."""

    def __init__(self, parent: QWidget, app, journey: GM.Journey | None = None):
        super().__init__(parent)
        self.app, self.original = app, journey
        self.journey: GM.Journey | None = None
        self.deleted = False
        self.rows: list[_StopRow] = []
        self.road: PL.Road | None = None        # veien fra siste forslag, og hvilke steder den gjelder
        self.road_for: tuple = ()
        self.finder = Finder(self, RT.services(app.settings.get("route_osrm_url")))
        self.finder.told.connect(self._told)
        self.finder.done.connect(self._found)

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedWidth(620)
        body = QVBoxLayout()
        body.setContentsMargins(26, 22, 26, 16)
        body.setSpacing(10)
        title = label("Endre løpemål" if journey else "Nytt løpemål", "subtitle")
        title.setStyleSheet("font-size: 22px;")
        body.addWidget(title)
        sub = label("Skriv hvor reisen starter og slutter, så finner programmet veien og deler den i etapper med "
                    "stedsnavn underveis. Alt kan rettes for hånd etterpå.", wrap=True)
        sub.setStyleSheet(f"color: {T.TEXT2}; font-size: 13.5px;")
        body.addWidget(sub)

        ends = QHBoxLayout()
        ends.setSpacing(8)
        self.ed_from = QLineEdit(journey.stops[0][0] if journey else "")
        self.ed_from.setPlaceholderText("Fra, f.eks. Lillehammer")
        self.ed_to = QLineEdit(journey.stops[-1][0] if journey else "")
        self.ed_to.setPlaceholderText("Til, f.eks. Trondheim")
        for ed in (self.ed_from, self.ed_to):
            ed.setMaxLength(60)
            ed.returnPressed.connect(self.suggest)
        ends.addWidget(self.ed_from, 1)
        ends.addWidget(label("→", "label"))
        ends.addWidget(self.ed_to, 1)
        body.addLayout(ends)

        ask = QHBoxLayout()
        ask.setSpacing(10)
        ask.addWidget(label("Etapper", "label"))
        self.st_count = Stepper("", step=1, lo=1, hi=GM.MAX_STOPS - 1, width=58)
        self.st_count.edit.setPlaceholderText("auto")
        self.st_count.setToolTip("La feltet stå tomt, så velger programmet et passende antall ut fra lengden")
        ask.addWidget(self.st_count)
        ask.addStretch(1)
        self.btn_suggest = Button("Foreslå etapper", Icon.GLOBE, "tonal", height=34,
                                  tip="Slår opp stedene, veien og stedsnavn underveis hos OpenStreetMap")
        self.btn_suggest.clicked.connect(lambda: self.suggest())
        ask.addWidget(self.btn_suggest)
        body.addLayout(ask)
        self.lbl_status = label("", "caption", wrap=True)
        self.lbl_status.setMinimumHeight(18)
        body.addWidget(self.lbl_status)

        self.inner = QWidget()
        self.list = QVBoxLayout(self.inner)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.list.addStretch(1)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.inner)
        scroll.viewport().setAutoFillBackground(False)
        self.inner.setAutoFillBackground(False)             # setWidget slår det på: da blir bakgrunnen svart
        scroll.setFixedHeight(6 * ROW_H + 8)
        self.scroll = scroll
        body.addWidget(scroll)

        more = QHBoxLayout()
        more.setSpacing(10)
        self.btn_add = Button("Legg til sted", Icon.ADD, height=32, tip="Nytt sted før målet")
        self.btn_add.clicked.connect(lambda: self.add_stop())
        more.addWidget(self.btn_add)
        self.lbl_total = label("", "caption")
        more.addWidget(self.lbl_total, 1)
        body.addLayout(more)

        name = QHBoxLayout()
        name.setSpacing(10)
        name.addWidget(label("Navn", "label"))
        self.ed_name = QLineEdit(journey.name if journey else "")
        self.ed_name.setMaxLength(2 * GM.MAX_PLACE + 1)
        self.ed_name.setPlaceholderText("Start–mål hvis feltet står tomt")
        name.addWidget(self.ed_name, 1)
        body.addLayout(name)
        credit = label(PL.CREDIT, "caption")
        credit.setStyleSheet(f"color: {T.TEXT3}; font-size: 11.5px;")
        body.addWidget(credit)
        card.box.addLayout(body)

        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }")
        row = QHBoxLayout(foot)
        row.setContentsMargins(26, 16, 26, 16)
        row.setSpacing(8)
        self.btn_delete = Button("Slett løpemålet", Icon.DELETE, height=34)
        self.btn_delete.clicked.connect(lambda: self.delete())
        self.btn_delete.setVisible(bool(journey))
        self.btn_delete.setEnabled(len(app.journeys) > 1)
        if journey and len(app.journeys) < 2:
            self.btn_delete.setToolTip("Det siste løpemålet kan ikke slettes")
        row.addWidget(self.btn_delete)
        row.addStretch(1)
        cancel = Button("Avbryt", height=34)
        cancel.setMinimumWidth(110)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.btn_save = Button("Lagre", kind="accent", height=34)
        self.btn_save.setMinimumWidth(130)
        self.btn_save.clicked.connect(lambda: self.save())
        row.addWidget(self.btn_save)
        card.box.addWidget(foot)
        self.set_card(card)
        self._default = self.ed_from

        if journey:
            self.set_stops(journey.stops)
        else:
            self.set_stops([("", 0), ("", None)])
        for ed in (self.ed_from, self.ed_to):
            ed.textEdited.connect(self._ends_edited)

    # ------------------------------------------------------------ stedene
    def set_stops(self, stops) -> None:
        for r in self.rows:
            self.list.removeWidget(r)
            r.deleteLater()
        self.rows = []
        for name, km in stops:
            self._insert(len(self.rows), name, km)
        self._show_rows()

    def _insert(self, at: int, name: str, km) -> _StopRow:
        row = _StopRow(name, km)
        row.remove.connect(self._remove)
        row.ed_km.textChanged.connect(lambda _: self._show_total())
        self.list.insertWidget(at, row)
        self.rows.insert(at, row)
        return row

    def _show_rows(self) -> None:
        """Start står alltid på 0 km, og verken start eller mål kan fjernes."""
        for n, r in enumerate(self.rows):
            first, last = n == 0, n == len(self.rows) - 1
            r.ed_km.setEnabled(not first)
            if first:
                r.ed_km.setText("0")
            r.btn_del.setEnabled(not first and not last)
            r.ed_name.setPlaceholderText("Start" if first else "Mål" if last else "Stedsnavn")
        self.btn_add.setEnabled(len(self.rows) < GM.MAX_STOPS)
        self._show_total()

    def _show_total(self) -> None:
        km = self.rows[-1].km() if self.rows else None
        n = len(self.rows) - 1
        self.lbl_total.setText(f"{n} etappe{'r' if n != 1 else ''}"
                               + (f", {fmt_num(km)} km til sammen" if km else ""))

    def add_stop(self) -> None:
        if len(self.rows) >= GM.MAX_STOPS:
            return
        at = len(self.rows) - 1
        before, after = self.rows[at - 1].km(), self.rows[at].km()
        km = round((before + after) / 2) if before is not None and after is not None and after - before >= 2 else None
        row = self._insert(at, "", km)
        self._show_rows()
        row.ed_name.setFocus()
        self.scroll.ensureWidgetVisible(row)

    def _remove(self, row: _StopRow) -> None:
        if row in self.rows[1:-1]:
            self.rows.remove(row)
            self.list.removeWidget(row)
            row.deleteLater()
            self._show_rows()

    def stops(self) -> list[tuple]:
        """Det som står i feltene. ValueError når en kilometer ikke er et tall."""
        out = []
        for n, r in enumerate(self.rows):
            km = r.km()
            if km is None:
                raise ValueError(f"Skriv hvor mange kilometer det er til {r.ed_name.text().strip() or f'sted {n + 1}'}.")
            out.append((r.ed_name.text(), km))
        return out

    def _ends_edited(self) -> None:
        """Start og mål skrives øverst, og navnene følger med ned i lista."""
        for ed, row in ((self.ed_from, self.rows[0]), (self.ed_to, self.rows[-1])):
            row.ed_name.setText(ed.text().strip()[:GM.MAX_PLACE])

    # ------------------------------------------------------------ forslag fra nettet
    def suggest(self) -> None:
        if self.finder.busy:
            return
        start, end = self.ed_from.text().strip(), self.ed_to.text().strip()
        if not start or not end:
            self._status("Skriv både hvor reisen starter og hvor den slutter.", True)
            return
        n = self.st_count.number()
        stages = int(n) if n is not None and 1 <= n <= GM.MAX_STOPS - 1 else None
        road = self.road if self.road_for == (start.casefold(), end.casefold()) else None
        self.road_for = (start.casefold(), end.casefold())
        self.btn_suggest.setEnabled(False)
        self.btn_save.setEnabled(False)
        self._status("Finner stedene …")
        self.finder.start(start, end, stages, road)

    def _told(self, text: str) -> None:
        self._status(text)

    def _found(self, road, stops, error: str) -> None:
        self.btn_suggest.setEnabled(True)
        self.btn_save.setEnabled(True)
        self.road = road
        if stops is None:
            self._status(error, True)
            return
        self.set_stops(stops)
        missing = sum(1 for name, _ in stops if name.startswith("Etappe "))
        text = (f"{road.start.label} → {road.end.label}: {fmt_num(round(road.km))} km til fots, "
                f"{len(stops) - 1} etapper.")
        if missing:
            text += " Noen steder fikk ikke navn. Skriv dem inn selv."
        self._status(text)

    def _status(self, text: str, problem: bool = False) -> None:
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"color: {T.INC if problem else T.TEXT2}; font-size: 12.5px;")

    # ------------------------------------------------------------ lagre og slette
    def save(self) -> None:
        others = [j for j in self.app.journeys if not self.original or j.id != self.original.id]
        try:
            self.journey = GM.make_journey(self.ed_name.text(), self.stops(), others,
                                           self.original.id if self.original else None)
        except ValueError as e:
            self._status(str(e), True)
            return
        self.finder.cancel()
        self.accept()

    def delete(self, ask: bool = True) -> None:
        if not self.original or len(self.app.journeys) < 2:
            return
        if ask and dialogs.ask(self, f"Slette «{self.original.name}»?",
                               "Løpemålet fjernes fra lista. Løpene, merkene og rekordene blir som de er.",
                               [("ok", "Slett", "danger"), ("cancel", "Avbryt", "standard")], cancel="cancel") != "ok":
            return
        self.deleted = True
        self.finder.cancel()
        self.accept()

    def reject(self) -> None:
        self.finder.cancel()
        super().reject()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            pass                            # Enter i et felt skal ikke lagre og lukke
        else:
            super().keyPressEvent(e)
