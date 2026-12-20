"""Siden «Familie»: ukas tavle, den felles reisen og merkene til løperen som er valgt."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QScrollArea, QVBoxLayout, QWidget

from .. import game as GM
from .. import profiles as P
from . import dialogs
from . import theme as T
from .fun import paint_emoji, paint_flame, paint_medal, paint_star
from .journeydialog import JourneyDialog
from .pages import page_layout
from .profiledialog import paint_avatar
from .theme import Icon, font, mix, qc
from .widgets import Button, Card, label

ROW_H = 62
BADGE_W, BADGE_H = 172, 86


def km_text(km: float, decimals: int = 1) -> str:
    return f"{km:.{decimals}f}".replace(".", ",") + " km"


class BoardView(QWidget):
    """Ukas tavle: én linje per løper, rangert etter egen forbedring."""

    def __init__(self):
        super().__init__()
        self.rows: list[GM.BoardRow] = []
        self.current = ""
        self.setMinimumHeight(ROW_H)

    def set_rows(self, rows: list, current: str) -> None:
        self.rows, self.current = rows, current
        self.setMinimumHeight(max(1, len(rows)) * ROW_H)
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        for n, row in enumerate(self.rows):
            who = row.who
            r = QRectF(0, n * ROW_H, w, ROW_H - 6)
            ran = row.km > 0
            p.setPen(QPen(qc(who.color, 0.55) if who.id == self.current else qc("#ffffff", 0.06), 1))
            p.setBrush(qc(who.color, 0.10 if ran else 0.04))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
            place = QRectF(r.left() + 8, r.top() + 12, 32, 32)
            if ran and n < 3:
                paint_medal(p, place, GM.MEDALS[n])
            else:
                p.setFont(font(15, 700, "display"))
                p.setPen(QColor(T.TEXT3))
                p.drawText(place, Qt.AlignCenter, str(n + 1) if ran else "–")
            paint_avatar(p, QRectF(r.left() + 48, r.top() + 9, 38, 38), who, flame=row.streak)
            x = r.left() + 100
            change = GM.change_text(row)
            col = T.TEXT2 if row.change is None else T.GREEN if row.change > 0.5 else T.UP if row.change < -0.5 \
                else T.TEXT
            p.setFont(font(19 if row.change is not None else 13, 700 if row.change is not None else 500, "display"))
            cw = QFontMetricsF(p.font()).horizontalAdvance(change) if change else 0
            p.setPen(QColor(col))
            p.drawText(QRectF(r.left(), r.top() + 6, r.width() - 14, 26), Qt.AlignRight | Qt.AlignVCenter, change)
            p.setFont(font(11.5, 500))
            p.setPen(QColor(T.TEXT3))
            usual = f"pleier {km_text(row.usual)}" if row.change is not None else ""
            p.drawText(QRectF(r.left(), r.top() + 31, r.width() - 14, 18), Qt.AlignRight | Qt.AlignVCenter, usual)
            room = r.right() - 22 - max(cw, 84) - x
            p.setFont(font(15, 600))
            p.setPen(QColor(T.TEXT if ran else T.TEXT2))
            p.drawText(QRectF(x, r.top() + 7, room, 22), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(who.name, Qt.ElideRight, room))
            p.setFont(font(12.5, 500))
            p.setPen(QColor(T.TEXT2 if ran else T.TEXT3))
            sub = f"{km_text(row.km)}  ·  {row.runs} løp" if ran else "Ingen løp denne uka ennå"
            p.drawText(QRectF(x, r.top() + 30, room, 20), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(sub, Qt.ElideRight, room))


class TripView(QWidget):
    """Den felles reisen: veien fra start til mål med etappene, og hvor langt familien er kommet."""

    def __init__(self):
        super().__init__()
        self.trip: GM.Trip | None = None
        self.setFixedHeight(168)

    def set_trip(self, trip: GM.Trip) -> None:
        self.trip = trip
        self.update()

    def paintEvent(self, _) -> None:
        trip = self.trip
        if not trip:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        stops = trip.journey.stops
        n = len(stops)
        left, right, cy = 46.0, self.width() - 46.0, 92.0
        wave = 9 if n <= 9 else 5           # mange steder: slakere svinger
        pts = [QPointF(left + (right - left) * i / (n - 1), cy + wave * math.sin(i * 1.9)) for i in range(n)]

        def road(points: list) -> QPainterPath:
            path = QPainterPath(points[0])
            for a, b in zip(points, points[1:]):
                mid = (a.x() + b.x()) / 2
                path.cubicTo(QPointF(mid, a.y()), QPointF(mid, b.y()), b)
            return path

        # hvor på veien familien er: mellom stedet som er nådd og det neste
        at = trip.at
        if at + 1 < n:
            a, b = stops[at][1], stops[at + 1][1]
            f = (trip.km - a) / (b - a) if b > a else 0.0
        else:
            f = 0.0
        whole = road(pts)
        pen = QPen(qc("#ffffff", 0.12), 9)
        pen.setCapStyle(Qt.RoundCap)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawPath(whole)
        pen = QPen(qc("#ffffff", 0.30), 1.4, Qt.DashLine)
        p.setPen(pen)
        p.drawPath(whole)
        here = pts[at]
        if at + 1 < n:
            seg = road([pts[at], pts[at + 1]])
            here = seg.pointAtPercent(max(0.0, min(1.0, f)))
        done = road(pts[:at + 1]) if at > 0 else QPainterPath(pts[0])
        if at + 1 < n and f > 0:
            part = QPainterPath(pts[at])
            for s in range(1, 13):
                part.lineTo(seg.pointAtPercent(min(1.0, f) * s / 12))
            done.addPath(part)
        g = QLinearGradient(left, 0, right, 0)
        g.setColorAt(0, QColor(T.ACCENT))
        g.setColorAt(1, QColor(T.INC))
        pen = QPen(g, 6)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawPath(done)

        wide = max(56.0, min(120.0, 2 * (right - left) / (n - 1) - 10))    # navnene står annenhver oppe og nede
        for i, ((name, dist), pt) in enumerate(zip(stops, pts)):
            got = i <= at
            up = i % 2 == 0
            if got:
                p.setPen(QPen(QColor("#3a2a00"), 1.6))
                p.setBrush(QColor(T.INC))
                p.drawEllipse(pt, 8, 8)
            else:
                p.setPen(QPen(qc("#ffffff", 0.40), 1.6))
                p.setBrush(QColor("#1a1e27"))
                p.drawEllipse(pt, 7, 7)
            nxt = i == at + 1
            p.setFont(font(12, 600 if got or nxt else 500))
            p.setPen(QColor(T.TEXT if got else T.ACCENT2 if nxt else T.TEXT3))
            box = QRectF(pt.x() - wide / 2, pt.y() - 46 if up else pt.y() + 14, wide, 16)
            align = Qt.AlignHCenter
            if box.left() < 0:
                box, align = QRectF(2, box.top(), wide, 16), Qt.AlignLeft
            elif box.right() > self.width():
                box, align = QRectF(self.width() - wide - 2, box.top(), wide, 16), Qt.AlignRight
            p.drawText(box, align | Qt.AlignVCenter, QFontMetricsF(p.font()).elidedText(name, Qt.ElideRight, wide))
            p.setFont(font(10.5, 500))
            p.setPen(QColor(T.TEXT3))
            p.drawText(box.translated(0, 15), align | Qt.AlignVCenter, f"{dist:g} km" if dist else "start")

        # familien: figurene til de som har bidratt mest, på en liten vogn
        faces = [who for who, _ in trip.shares[:3]]
        if faces:
            size, step = 26.0, 17.0
            total = size + step * (len(faces) - 1)
            x0 = max(2.0, min(self.width() - total - 2.0, here.x() - total / 2))
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.setBrush(QColor(T.ACCENT2))
            p.drawEllipse(here, 5.5, 5.5)
            for i, who in reversed(list(enumerate(faces))):
                paint_avatar(p, QRectF(x0 + i * step, here.y() - size / 2, size, size), who, ring=i == 0)
        else:
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.setBrush(QColor(T.ACCENT2))
            p.drawEllipse(here, 6.5, 6.5)


class StatsStrip(QWidget):
    """Tallene til løperen som er valgt: løp, kilometer, stjerner, medaljer og rekke."""

    def __init__(self):
        super().__init__()
        self.who: P.Profile | None = None
        self.stats = GM.Stats()
        self.streak = 0
        self.setFixedHeight(64)

    def set(self, who: P.Profile, stats: GM.Stats, streak: int) -> None:
        self.who, self.stats, self.streak = who, stats, streak
        self.update()

    def paintEvent(self, _) -> None:
        if not self.who:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.stats
        paint_avatar(p, QRectF(2, 8, 48, 48), self.who, flame=self.streak)
        cells = [(None, str(s.runs), "løp"), (None, km_text(s.meters / 1000), "til sammen"),
                 ("star", str(s.stars), "stjerner"),
                 (GM.GOLD, str(s.medals[GM.GOLD]), "gull"), (GM.SILVER, str(s.medals[GM.SILVER]), "sølv"),
                 (GM.BRONZE, str(s.medals[GM.BRONZE]), "bronse"),
                 ("flame", str(self.streak), "uke på rad" if self.streak == 1 else "uker på rad")]
        x = 66.0
        shares = (1.0, 1.7, 1.3, 1.0, 1.0, 1.0, 1.4)       # kilometerne og stjernene trenger mest plass
        unit = (self.width() - x) / sum(shares)
        for (icon, value, text), share in zip(cells, shares):
            room = unit * share
            tx = x
            if icon == "star":
                paint_star(p, QPointF(x + 11, 23), 10)
                tx += 27
            elif icon == "flame":
                paint_flame(p, QRectF(x + 2, 10, 18, 24), number=False)
                tx += 27
            elif icon:
                paint_medal(p, QRectF(x - 2, 8, 28, 28), icon)
                tx += 29
            p.setFont(font(20, 700, "display"))
            p.setPen(QColor(T.TEXT))
            p.drawText(QRectF(tx, 8, room - (tx - x), 28), Qt.AlignLeft | Qt.AlignVCenter, value)
            p.setFont(font(11.5, 500))
            p.setPen(QColor(T.TEXT3))
            p.drawText(QRectF(x, 38, room, 18), Qt.AlignLeft | Qt.AlignVCenter, text)
            x += room


class BadgeGrid(QWidget):
    """Alle merkene. De som er tatt lyser, de andre viser hvor langt det er igjen."""

    def __init__(self):
        super().__init__()
        self.stats = GM.Stats()
        self.setMinimumHeight(BADGE_H)

    def set(self, stats: GM.Stats) -> None:
        self.stats = stats
        self.update()

    def columns(self) -> int:
        return max(2, int(self.width() // BADGE_W))

    def resizeEvent(self, _) -> None:
        self.setMinimumHeight(math.ceil(len(GM.BADGES) / self.columns()) * BADGE_H)

    def cell(self, n: int) -> QRectF:
        cols = self.columns()
        w = self.width() / cols
        return QRectF((n % cols) * w, (n // cols) * BADGE_H, w - 8, BADGE_H - 8)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.stats
        for n, b in enumerate(GM.BADGES):
            r = self.cell(n)
            got = b.earned(s)
            p.setPen(QPen(qc(T.INC, 0.55) if got else qc("#ffffff", 0.07), 1))
            p.setBrush(mix("#1b1f28", T.INC, 0.10) if got else QColor("#171a21"))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
            paint_emoji(p, QRectF(r.left() + 8, r.top() + 10, 38, 38), b.icon, 1.0 if got else 0.30)
            x = r.left() + 54
            room = r.right() - 8 - x
            p.setFont(font(13.5, 650))
            p.setPen(QColor(T.TEXT if got else T.TEXT2))
            fm = QFontMetricsF(p.font())
            p.drawText(QRectF(x, r.top() + 9, room, 20), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(b.title, Qt.ElideRight, room))
            p.setFont(font(11.5, 500))
            p.setPen(QColor(T.TEXT2 if got else T.TEXT3))
            p.drawText(QRectF(x, r.top() + 28, room, 30), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, b.text)
            if not got:                     # hvor langt det er igjen
                bar = QRectF(r.left() + 10, r.bottom() - 12, r.width() - 20, 4)
                p.setPen(Qt.NoPen)
                p.setBrush(qc("#ffffff", 0.08))
                p.drawRoundedRect(bar, 2, 2)
                f = b.progress(s)
                if f > 0:
                    p.setBrush(qc(T.ACCENT2, 0.85))
                    p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4.0, bar.width() * f), 4), 2, 2)


class FamilyPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = page_layout(self, "Familie", "Ukas tavle, den felles reisen og merkene til løperen som er valgt.")
        inner = QWidget()               # siden ruller når vinduet er lavt
        body = QHBoxLayout(inner)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inner)
        scroll.viewport().setAutoFillBackground(False)
        inner.setAutoFillBackground(False)
        v.addWidget(scroll, 1)

        left = QVBoxLayout()
        left.setSpacing(14)
        board = Card(pad=18, spacing=10)
        board.setFixedWidth(390)
        board.box.addWidget(label("Ukas tavle", "subtitle"))
        self.lbl_week = label("", "caption", wrap=True)
        board.box.addWidget(self.lbl_week)
        self.board = BoardView()
        board.box.addWidget(self.board)
        note = label("Prosenten er ukas kilometer mot ditt eget snitt de fire ukene før. Den som forbedrer seg "
                     "mest, leder – så alle kan vinne.", "caption", wrap=True)
        board.box.addWidget(note)
        self.btn_who = Button("Bytt løper", height=34)
        self.btn_who.clicked.connect(lambda: app.choose_profile())
        board.box.addWidget(self.btn_who)
        left.addWidget(board)
        left.addStretch(1)
        body.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(14)
        trip = Card(pad=18, spacing=10)
        trip.box.addWidget(label("Felles reise", "subtitle"))
        head = QHBoxLayout()
        head.setSpacing(8)
        self.btn_journey = Button("", Icon.CHEVRON, height=32,
                                  tip="Velg løpemål. Alle kilometerne familien løper legges sammen langs reisen")
        self.btn_journey.clicked.connect(lambda: self._journey_menu())
        head.addWidget(self.btn_journey)
        self.btn_edit = Button("Endre", Icon.EDIT, kind="subtle", height=32, tip="Endre steder og avstander, eller slett")
        self.btn_edit.clicked.connect(lambda: self.edit_journey())
        head.addWidget(self.btn_edit)
        head.addStretch(1)
        self.btn_new = Button("Nytt løpemål", Icon.ADD, height=32,
                              tip="Lag en egen reise, f.eks. hjemmefra til et sted dere vil nå")
        self.btn_new.clicked.connect(lambda: self.new_journey())
        head.addWidget(self.btn_new)
        trip.box.addLayout(head)
        self.trip = TripView()
        trip.box.addWidget(self.trip)
        self.lbl_trip = label("")
        self.lbl_trip.setStyleSheet(f"color: {T.TEXT}; font-size: 16px; font-weight: 600;")
        trip.box.addWidget(self.lbl_trip)
        foot = QHBoxLayout()
        self.lbl_shares = label("", "caption", wrap=True)
        foot.addWidget(self.lbl_shares, 1)
        self.btn_restart = Button("Start på nytt", kind="subtle", tip="Begynn reisen fra start igjen, fra og med nå",
                                  height=30)
        self.btn_restart.clicked.connect(lambda: self.restart())
        foot.addWidget(self.btn_restart, 0, Qt.AlignBottom)
        trip.box.addLayout(foot)
        right.addWidget(trip)

        badges = Card(pad=18, spacing=10)
        head = QHBoxLayout()
        self.lbl_badges = label("Merker", "subtitle")
        head.addWidget(self.lbl_badges, 1)
        self.btn_log = Button("Løpslogg", Icon.LIST, tip="Se alle løpene til løperen, og slett de du ikke vil ha med",
                              height=32)
        self.btn_log.clicked.connect(lambda: app.open_log())
        head.addWidget(self.btn_log)
        badges.box.addLayout(head)
        self.strip = StatsStrip()
        badges.box.addWidget(self.strip)
        self.grid = BadgeGrid()
        badges.box.addWidget(self.grid)
        right.addWidget(badges)
        right.addStretch(1)
        body.addLayout(right, 1)
        self.refresh()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    def _journey_menu(self) -> None:
        app = self.app
        menu = QMenu(self)
        now = app.journey()
        for j in app.journeys:
            a = QAction(f"{j.name}   ·   {km_text(j.km, 0)}", menu, checkable=True)
            a.setChecked(j.id == now.id)
            a.triggered.connect(lambda _=False, jid=j.id: app.set_journey(jid))
            menu.addAction(a)
        menu.addSeparator()
        a = QAction("Nytt løpemål …", menu)
        a.triggered.connect(lambda: self.new_journey())
        menu.addAction(a)
        menu.exec(self.btn_journey.mapToGlobal(QPoint(0, self.btn_journey.height() + 4)))

    def new_journey(self) -> None:
        app = self.app
        dlg = JourneyDialog(self, app)
        if not dlg.exec() or not dlg.journey:
            return
        run = sum(km for _, km in app.trip().shares)        # det familien alt har løpt siden forrige start
        if not app.save_journey(dlg.journey):
            return
        if run > 0:
            self.ask_from_now(dlg.journey, run)
        app.toast(f"Løpemålet {dlg.journey.name} er lagret.", "ok")

    def ask_from_now(self, journey: GM.Journey, run: float) -> None:
        """Et nytt løpemål begynner helst på null, men familien kan også ta med det de alt har løpt."""
        if dialogs.ask(self, "Starte fra null?",
                       f"Dere har alt løpt {km_text(run)}. Skal «{journey.name}» begynne på null nå, "
                       "eller skal kilometerne dere har, telle med?",
                       [("now", "Start fra null", "accent"), ("keep", "Ta med kilometerne", "standard")],
                       cancel="keep") == "now":
            self.restart(ask=False)

    def edit_journey(self) -> None:
        app = self.app
        now = app.journey()
        dlg = JourneyDialog(self, app, now)
        if not dlg.exec():
            return
        if dlg.deleted:
            if app.delete_journey(now.id):
                app.toast(f"Løpemålet {now.name} er slettet.", "ok")
        elif dlg.journey:
            app.save_journey(dlg.journey)

    def restart(self, ask: bool = True) -> None:
        if ask and dialogs.ask(self, "Starte reisen på nytt?",
                               "Reisen begynner fra start igjen, og bare løp fra nå av teller. Løpene, merkene og "
                               "rekordene til hver løper blir som de er.",
                               [("ok", "Start på nytt", "accent"), ("cancel", "Avbryt", "standard")],
                               cancel="cancel") != "ok":
            return
        self.app.settings["journey_from"] = time.time()
        self.app.save_settings()
        self.refresh()

    def refresh(self) -> None:
        app = self.app
        people = app.family()
        now = time.time()
        week = time.strftime("%V", time.localtime(now)).lstrip("0")
        test = "  ·  testmodus: løp i testmodus telles med" if app.sim_mode() else ""
        self.lbl_week.setText(f"Uke {week}, mandag til søndag{test}")
        self.board.set_rows(GM.board(people, now), app.profile.id)
        self.btn_who.setVisible(len(app.profiles) > 1)

        trip = app.trip(people)
        if self.btn_journey.text() != trip.journey.name:
            self.btn_journey.set_content(trip.journey.name, Icon.CHEVRON, "standard")
        self.trip.set_trip(trip)
        if trip.done:
            self.lbl_trip.setText(f"Framme i {trip.journey.stops[-1][0]}! Hele reisen på {km_text(trip.journey.km, 0)} "
                                  "er løpt. Velg en ny reise, eller start på nytt.")
        elif trip.km <= 0:
            self.lbl_trip.setText(f"Reisen starter i {trip.journey.stops[0][0]}. Første etappe: "
                                  f"{km_text(trip.next_km)} til {trip.next_name}.")
        else:
            self.lbl_trip.setText(f"{km_text(trip.km)} av {km_text(trip.journey.km, 0)}  ·  "
                                  f"{km_text(trip.next_km)} igjen til {trip.next_name}")
        shares = "  ·  ".join(f"{who.name} {km_text(km)}" for who, km in trip.shares)
        since = app.settings.get("journey_from") or 0
        self.lbl_shares.setText((shares or "Hver kilometer noen i familien løper, flytter dere framover.")
                                + (f"\nTeller løp fra {P.day(since)}." if since else ""))

        entries = app.entries_of(app.profile)
        stats = GM.stats(entries)
        got = len(GM.earned(stats))
        self.lbl_badges.setText(f"Merker  ·  {app.profile.name} har {got} av {len(GM.BADGES)}")
        self.strip.set(app.profile, stats, GM.week_streak(entries, now))
        self.grid.set(stats)
