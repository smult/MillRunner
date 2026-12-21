"""MillRunner: lag intervalløkter og kjør dem på tredemølla med overlay."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import queue
import sys
import threading

from PySide6.QtCore import QPoint, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen, QRadialGradient, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QMainWindow, QMenu,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import activity, editing, ftms, installed
from . import examples as EX
from . import game as GM
from . import ghost as G
from . import live as L
from . import profiles as P
from . import rename as RN
from . import runlog as RL
from . import street as SV
from . import units as U
from . import update as UP
from . import __version__
from .awake import keep_awake
from .engine import State, run_workout
from .hotkey import GlobalHotkey
from .overlay import Overlay
from .start import set_app_id
from .ui import dialogs
from .ui import theme as T
from .ui.chart import ProfileChart
from .ui.familypage import FamilyPage
from .ui.logdialog import LogDialog
from .ui.pages import DevicePage, SettingsPage, friendly_error
from .ui.profiledialog import ProfileChip, ProfileDialog
from .ui.routepage import RoutePage
from .ui.runview import GHOST_NAME, RunView
from .ui.steplist import StepList
from .ui.streetview import TOO_FAST, StreetFeed
from .ui.summary import SummaryDialog
from .ui.theme import Icon, qc
from .ui.widgets import (Button, Card, ElideLabel, NavRail, ProgressLine, Segmented, SpeedStepper, Stat, Stepper,
                         Switch, Toast, fmt_num, label, logo_icon, unit_button)
from .workout import UNITS, Repeat, Segment, Step, Workout, fmt_time, parse_float, parse_minutes

APP = "MillRunner"
_ROAMING, _LOCAL = os.environ.get("APPDATA") or os.path.expanduser("~"), os.environ.get("LOCALAPPDATA")
SETTINGS_DIR = os.path.join(_ROAMING, APP)
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")
CACHE_DIR = os.path.join(_LOCAL or SETTINGS_DIR, APP)   # kartfliser (kan slettes)
# mappene under navnet programmet hadde før (se rename.py)
OLD_SETTINGS_DIR = os.path.join(_ROAMING, RN.OLD)
OLD_CACHE_DIR = os.path.join(_LOCAL, RN.OLD) if _LOCAL else ""
DEFAULTS = {"address": "", "device_name": "", "last_file": "", "last_dir": "",
            "position": "topright", "scale": 1.0, "alert": 20, "delay": 10,
            "simulate": False, "sim_factor": 1, "minimize": True,
            "last_route": "", "route_dir": "", "route_speed": 8.0, "route_max": 12.0, "route_scale": 1.0,
            "map_source": "topo", "map_view": None, "speed_unit": U.KMH,
            "mill_countdown": 3, "save_activity": True, "activity_dir": "",
            "route_view": "overlay", "ghost": G.LAST, "run_follow": True, "run_zoom": 16,
            "street": False, "street_step": SV.STEP, "street_limit": SV.LIMIT,
            "profiles": [], "profile": "",
            "ghost_of": "", "ghost_lead": 0, "kid_view": False, "journey": "bergen", "journey_from": 0,
            "auto_update": True, "version": "", "journeys": None}
LIMITS = {"scale": (0.5, 3.0), "alert": (1, 600), "delay": (0, 600), "sim_factor": (1, 600),
          "mill_countdown": (0, 15), "run_zoom": (9, 19), "street_limit": (0, 1000000),
          "route_speed": (0.5, 25), "route_max": (1, 40), "route_scale": (0.1, 1.0),
          "ghost_lead": (-5000, 5000), "journey_from": (0, 1e11)}
TEMPOS = (1, 5, 10, 30, 60)
FILTER_OPEN = ("MillRunner-økt (*.millrunner.json *.t95.json);;JSON (*.json);;Tekstfil, gammelt format (*.txt);;"
               "Alle filer (*.*)")       # .t95.json: øktene fra da programmet het T95 Intervall
FILTER_SAVE = "MillRunner-økt (*.millrunner.json);;JSON (*.json)"
PAGE_EDIT, PAGE_ROUTE, PAGE_FAMILY, PAGE_DEVICE, PAGE_SETTINGS = 0, 1, 2, 3, 4
SKIP_KEY = "N"      # Ctrl+Alt+N hopper til neste del, også når et annet program ligger fremst

# kort prøveøkt for «Forhåndsvis overlay»
DEMO = [Segment("Oppvarming", "min", 0.2, 8.0, 1.0), Segment("Drag 1/3", "min", 0.2, 12.0, None)]


def documents() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or os.path.expanduser("~")


def migrate() -> None:
    """Flytter innstillinger, løp, aktiviteter og mellomlager fra mappene programmet brukte da det het T95.

    Kalles når programmet starter. Etter første gang er det ingenting igjen å flytte."""
    global SETTINGS_DIR, SETTINGS_PATH
    moves = []
    if RN.move(OLD_SETTINGS_DIR, SETTINGS_DIR, 2.0):
        moves.append((OLD_SETTINGS_DIR, SETTINGS_DIR))
    elif os.path.isdir(OLD_SETTINGS_DIR) and not os.path.lexists(SETTINGS_DIR):
        # i bruk akkurat nå: bruk mappa der den ligger denne gangen, og prøv igjen neste gang programmet starter
        SETTINGS_DIR = OLD_SETTINGS_DIR
        SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")
    docs = documents()
    old_docs = os.path.join(docs, RN.OLD)
    if RN.move(os.path.join(old_docs, "Aktiviteter"), os.path.join(docs, APP, "Aktiviteter")):
        moves.append((os.path.join(old_docs, "Aktiviteter"), os.path.join(docs, APP, "Aktiviteter")))
        try:
            os.rmdir(old_docs)          # bare når den er tom: annet du har lagt der, blir liggende
        except OSError:
            pass
    if moves:
        RN.fix_settings(SETTINGS_PATH, moves)
    RN.move_cache(OLD_CACHE_DIR, CACHE_DIR, 3.0)


def resource_dir() -> str:
    base = getattr(sys, "_MEIPASS", None)
    return base if base else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AsyncWorker:
    """Egen tråd med asyncio-løkke for Bluetooth, så GUI-et aldri fryser."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


class Backdrop(QWidget):
    """Bakgrunnen i vinduet: mørk flate med et svakt fargeskjær i to hjørner."""

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.BG))
        for cx, cy, rad, col, a in ((self.width() * 0.2, -120, self.width() * 0.75, T.ACCENT, 0.17),
                                    (self.width() * 1.02, self.height() + 80, self.width() * 0.55, T.ACCENT2, 0.10)):
            g = QRadialGradient(cx, cy, rad)
            g.setColorAt(0, qc(col, a))
            g.setColorAt(1, qc(col, 0))
            p.fillRect(self.rect(), g)


class Bar(QWidget):
    """Feltet nederst med mølle, testmodus og Start."""

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), qc("#10131a", 0.9))
        p.setPen(QPen(qc("#ffffff", 0.08), 1))
        p.drawLine(0, 0, self.width(), 0)


class Rail(QWidget):
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), qc("#0a0c11", 0.55))
        p.setPen(QPen(qc("#ffffff", 0.06), 1))
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())


# ====================================================================== hovedvindu

class App(QMainWindow):
    def __init__(self, args, progress=None):
        super().__init__()
        self.args = args
        self._step = progress or (lambda *_a: None)     # melder framdrift til oppstartsbildet (ui/splash.py)
        self._step(0.48, "Leser innstillinger …")
        self.settings = self._load_settings()
        U.set_mode(self.settings["speed_unit"])
        known = self.settings.get("profiles")
        self.profiles = P.load(known)   # løperne: hver har sine egne løp og rekorder
        self.profile = next((p for p in self.profiles if p.id == self.settings.get("profile")), self.profiles[0])
        P.migrate(self.lop_dir(), self.profiles[0].id)
        self.journal = P.Journal(P.journal_path(self.lop_dir(), self.profile.id))
        self.journeys = GM.journeys(self.settings.get("journeys"))      # løpemålene: de innebygde og egne
        if self.settings.get("journey") not in [j.id for j in self.journeys]:
            self.settings["journey"] = self.journeys[0].id
        self.record_note = ""           # gladmelding om ny rekord som venter på å bli vist
        self.run_rival: P.Profile | None = None     # løperen ghosten tilhører i løpet som går
        self.run_lead = 0.0             # forspranget på ghosten i det løpet (meter)
        self.rival_runs: list = []
        self.run_rewards: list = []     # det siste løpet ga: (ikon, tekst, farge)
        self.reward_note = ""           # det samme som tekst, til det blir vist
        if known != [p.to_json() for p in self.profiles]:
            self.save_settings()        # den første løperen må huskes, ellers finner vi ikke løpene igjen
        self.worker = AsyncWorker()
        self.workout = Workout()
        self.path: str | None = None
        self.dirty = False
        self.loading = False
        self.logq: queue.Queue = queue.Queue()
        self.state: State | None = None
        self.overlay: Overlay | None = None
        self.run_task = None
        self.run_stop: threading.Event | None = None
        self.run_segs: list = []
        self.demo = False
        self.run_target = "workout"     # hva Start-knappen starter: "workout" eller "route"
        self.minimized_by_run = False
        self.closing = False
        self.updater = UP.Updater(os.path.join(CACHE_DIR, "oppdatering"), inst=UP.install())
        self.update_asked = False       # spørsmålet om å oppdatere nå er stilt
        before = self.settings.get("version") or ""
        self.update_note = f"Oppdatert til versjon {__version__}." if UP.newer(__version__, before) else ""
        self.settings["version"] = __version__
        self.run_sim = False
        self.run_name = ""
        self.run_closed = True          # økta er avsluttet og tatt hånd om (lagret, hurtigtast frigitt)
        self.summary = None             # (aktivitet, fil) som skal vises når vinduet er framme
        self.runview: RunView | None = None     # fullskjermvisningen av ruta
        self.history: G.History | None = None   # tidligere løp av ruta som kjøres nå
        self.run_factor = 1.0           # tempoet i testmodus for økta som kjøres
        self.google_key = SV.load_key(self.key_path())      # brukerens egen nøkkel til gatebilder
        self.street_budget = SV.Budget(os.path.join(SETTINGS_DIR, "gatebilder.json"),
                                       int(self.settings["street_limit"]))
        self.hotkey = GlobalHotkey(SKIP_KEY, self.skip_part)

        self.setWindowTitle(APP)
        self.setWindowIcon(logo_icon())
        self.resize(1200, 800)
        self.setMinimumSize(1060, 690)
        self._step(0.55, "Bygger vinduet …")
        self._build_ui()
        self._bind_keys()
        T.style_window(self)

        self._step(0.90, "Åpner økta …")
        start = args.open or RN.renamed(self.settings.get("last_file"))
        if start and os.path.exists(start):
            self.open_file(start)
        else:
            ex = os.path.join(resource_dir(), "eksempler", "3x8min.millrunner.json")
            if os.path.exists(ex):
                self.workout = Workout.load(ex)
                self.path = None
        self.refresh_all([(0,)] if self.workout.items else None)
        self._step(0.97)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(150)
        QTimer.singleShot(4000, self._auto_update)
        self.list.setFocus()
        if args.autostart:
            QTimer.singleShot(800, self.start_run)

    # ------------------------------------------------------------ innstillinger
    def _load_settings(self) -> dict:
        s = dict(DEFAULTS)
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                s.update(json.load(f))
        except (OSError, ValueError):
            pass
        for key, (lo, hi) in LIMITS.items():   # tåler at fila er redigert for hånd
            try:
                s[key] = min(hi, max(lo, float(s[key])))
            except (TypeError, ValueError):
                s[key] = DEFAULTS[key]
        if s["position"] not in ("topleft", "top", "topright"):
            s["position"] = DEFAULTS["position"]
        if s["speed_unit"] not in (U.KMH, U.PACE):
            s["speed_unit"] = U.KMH
        if s["route_view"] not in ("overlay", "full"):
            s["route_view"] = "overlay"
        if s["ghost"] not in G.MODES:
            s["ghost"] = G.LAST
        if s["street_step"] not in SV.STEPS:
            s["street_step"] = SV.STEP
        s["ghost_of"] = s["ghost_of"] if isinstance(s["ghost_of"], str) else ""
        s["kid_view"] = bool(s["kid_view"])
        view = s.get("map_view")
        if not (isinstance(view, list) and len(view) == 3 and all(isinstance(v, (int, float)) for v in view)):
            s["map_view"] = None
        return s

    def save_settings(self) -> None:
        self.profile.prefs = {k: self.settings[k] for k in P.PREFS}
        self.settings["profiles"] = [p.to_json() for p in self.profiles]
        self.settings["profile"] = self.profile.id
        try:
            os.makedirs(SETTINGS_DIR, exist_ok=True)
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------ oppbygging
    def _build_ui(self) -> None:
        root = Backdrop()
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        rail = Rail()
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(0, 0, 0, 0)
        self.nav = NavRail([(Icon.RUN, "Økt"), (Icon.MAP, "Rute"), (Icon.PEOPLE, "Familie"),
                            (Icon.BLUETOOTH, "Mølle"), (Icon.SETTINGS, "Innstillinger")])
        rv.addWidget(self.nav)
        self.chip = ProfileChip()
        self.chip.clicked.connect(lambda: self.choose_profile())
        self.show_chip()
        self.nav.set_extra(self.chip)
        h.addWidget(rail)

        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        h.addLayout(main, 1)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_editor())
        self._step(0.64)
        self.page_route = RoutePage(self, SETTINGS_DIR, CACHE_DIR)
        self._step(0.72)
        self.page_family = FamilyPage(self)
        self._step(0.79)
        self.page_device = DevicePage(self)
        self.page_settings = SettingsPage(self)
        self._step(0.86)
        self.pages.addWidget(self.page_route)
        self.pages.addWidget(self.page_family)
        self.pages.addWidget(self.page_device)
        self.pages.addWidget(self.page_settings)
        self.nav.changed.connect(self._page_changed)
        main.addWidget(self.pages, 1)
        main.addWidget(self._build_runbar())
        self._toast = Toast(root)

    def _build_editor(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(24, 14, 24, 14)
        v.setSpacing(12)

        # ---- navn og filknapper
        head = QHBoxLayout()
        head.setSpacing(6)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.ed_name = QLineEdit()
        self.ed_name.setProperty("role", "title")
        self.ed_name.setPlaceholderText("Navn på økta")
        self.ed_name.setMaximumWidth(620)
        self.ed_name.textChanged.connect(self._name_changed)
        self.lbl_file = label("", "caption")
        self.lbl_file.setContentsMargins(10, 0, 0, 0)
        self.lbl_record = label("", "caption")      # løperens rekord på økta
        self.lbl_record.setStyleSheet(f"color: {T.INC};")
        self.lbl_record.setToolTip("Beste gjennomføring av denne økta: de samme stegene, uansett fart.\n"
                                   "Øk farten på stegene for å slå den.")
        under = QHBoxLayout()
        under.setSpacing(14)
        under.addWidget(self.lbl_file)
        under.addWidget(self.lbl_record)
        under.addStretch(1)
        names.addWidget(self.ed_name)
        names.addLayout(under)
        head.addLayout(names, 10)
        head.addStretch(1)
        for text, glyph, tip, cmd in (("Eksempler", Icon.LIST, "Ferdige intervalløkter å velge blant",
                                       self.example_dialog),
                                      ("Ny", Icon.NEW, "Ny økt (Ctrl+N)", self.new_file),
                                      ("Åpne", Icon.OPEN, "Åpne økt (Ctrl+O)", self.open_dialog),
                                      ("Lagre", Icon.SAVE, "Lagre (Ctrl+S)", self.save),
                                      ("", Icon.SAVE_AS, "Lagre som … (Ctrl+Shift+S)", self.save_as)):
            b = Button(text, glyph, "standard" if text else "subtle", tip)
            b.clicked.connect(lambda _=False, c=cmd: c())
            head.addWidget(b, 0, Qt.AlignTop)
        v.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(14)
        body.addLayout(left, 1)

        # ---- profil
        prof = Card(pad=16, spacing=6)
        stats = QHBoxLayout()
        stats.setSpacing(26)
        self.stat_time = Stat(Icon.STOPWATCH, "Varighet", T.ACCENT2)
        self.stat_dist = Stat(Icon.RULER, "Distanse", T.GREEN)
        self.stat_avg = Stat(Icon.SPEED, "Snittfart", T.UP)
        self.stat_parts = Stat(Icon.LIST, "Deler", T.ACCENT)
        for s in (self.stat_time, self.stat_dist, self.stat_avg, self.stat_parts):
            stats.addWidget(s)
        stats.addStretch(1)
        prof.box.addLayout(stats)
        self.chart = ProfileChart()
        self.chart.clicked.connect(self._chart_clicked)
        prof.box.addWidget(self.chart, 1)
        left.addWidget(prof, 5)

        # ---- steg
        steps = Card(pad=0, spacing=0)
        steps.box.setContentsMargins(6, 10, 6, 6)
        bar = QHBoxLayout()
        bar.setContentsMargins(14, 0, 8, 4)
        bar.setSpacing(2)
        bar.addWidget(label("Steg", "subtitle"))
        bar.addStretch(1)
        self.btn_dup = Button(glyph=Icon.COPY, kind="subtle", tip="Dupliser (Ctrl+D)")
        self.btn_del = Button(glyph=Icon.DELETE, kind="subtle", tip="Slett (Delete)")
        self.btn_up = Button(glyph=Icon.UP, kind="subtle", tip="Flytt opp (Alt+pil opp)")
        self.btn_down = Button(glyph=Icon.DOWN, kind="subtle", tip="Flytt ned (Alt+pil ned)")
        for b, cmd in ((self.btn_dup, self.duplicate), (self.btn_del, self.delete),
                       (self.btn_up, lambda: self.move_step(-1)), (self.btn_down, lambda: self.move_step(1))):
            b.clicked.connect(lambda _=False, c=cmd: c())
            bar.addWidget(b)
        steps.box.addLayout(bar)
        self.list = StepList()
        self.list.selection_changed.connect(self.on_select)
        self.list.itemDoubleClicked.connect(lambda _: (self.ed_sname.setFocus(), self.ed_sname.selectAll()))
        steps.box.addWidget(self.list, 1)
        left.addWidget(steps, 6)

        # ---- redigering til høyre
        right = QVBoxLayout()
        right.setSpacing(14)
        body.addLayout(right)
        ed = Card(pad=18, spacing=10)
        ed.setFixedWidth(326)
        self.lbl_edit = label("Nytt steg", "subtitle")
        ed.box.addWidget(self.lbl_edit)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.ed_sname = QLineEdit("Løp")
        self.ed_len = QLineEdit("5")
        self.ed_len.setToolTip("Minutter kan skrives 5, 5,5 eller 5:30")
        self.seg_unit = Segmented([("min", "min"), ("m", "m")], "min")
        self.st_speed = SpeedStepper(8.0, step=0.5, lo=0.5, hi=25)
        self.btn_unit = unit_button(self)
        self.sw_inc = Switch(False)
        self.sw_inc.setToolTip("Av: mølla beholder stigningen fra forrige steg")
        self.st_inc = Stepper("0", step=0.5, lo=-10, hi=25, width=58)
        self.st_inc.setEnabled(False)
        grid.addWidget(label("Navn", "label"), 0, 0)
        grid.addWidget(self.ed_sname, 0, 1, 1, 2)
        grid.addWidget(label("Lengde", "label"), 1, 0)
        grid.addWidget(self.ed_len, 1, 1)
        grid.addWidget(self.seg_unit, 1, 2)
        self.lbl_speed = label(U.word(), "label")
        grid.addWidget(self.lbl_speed, 2, 0)
        grid.addWidget(label("Stigning", "label"), 3, 0)
        for n, (stepper, unit, extra) in enumerate(((self.st_speed, self.btn_unit, None),
                                                    (self.st_inc, label("%", "label"), self.sw_inc))):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(stepper)
            row.addWidget(unit)
            row.addStretch(1)
            if extra:
                row.addWidget(extra)
            grid.addLayout(row, 2 + n, 1, 1, 2)
        ed.box.addLayout(grid)
        self.lbl_info = label("", "caption")
        self.lbl_err = label("", "error", wrap=True)
        self.lbl_err.hide()
        ed.box.addWidget(self.lbl_info)
        ed.box.addWidget(self.lbl_err)
        self.btn_add = Button("Legg til steg", Icon.ADD, "tonal", height=36)
        self.btn_add.clicked.connect(lambda: self.add_step())
        ed.box.addWidget(self.btn_add)
        self.ed_sname.textChanged.connect(self._editor_changed)
        self.ed_len.textChanged.connect(self._editor_changed)
        self.seg_unit.changed.connect(self._unit_changed)
        self.st_speed.changed.connect(self._editor_changed)
        self.sw_inc.toggled.connect(self._editor_changed)
        self.st_inc.changed.connect(self._editor_changed)
        right.addWidget(ed)

        rp = Card(pad=18, spacing=10)
        rp.setFixedWidth(326)
        rp.box.addWidget(label("Gjentakelse", "subtitle"))
        row = QHBoxLayout()
        row.addWidget(label("Antall ganger", "label"))
        row.addStretch(1)
        self.st_count = Stepper("2", step=1, lo=2, hi=99, width=52)
        self.st_count.changed.connect(self._count_changed)
        row.addWidget(self.st_count)
        rp.box.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_group = Button("Gjenta markerte", Icon.REPEAT, tip="Lag en gjentakelse av de markerte stegene")
        self.btn_group.clicked.connect(lambda: self.group())
        self.btn_ungroup = Button("Løs opp", tip="Fjern gjentakelsen og behold stegene én gang")
        self.btn_ungroup.clicked.connect(lambda: self.ungroup())
        row.addWidget(self.btn_group, 1)
        row.addWidget(self.btn_ungroup)
        rp.box.addLayout(row)
        right.addWidget(rp)
        tip = label("Marker et steg i lista for å endre det. Marker flere etter hverandre (Shift) for å gjenta dem.",
                    "caption", wrap=True)
        tip.setContentsMargins(4, 0, 4, 0)
        tip.setFixedWidth(326)
        right.addWidget(tip)
        right.addStretch(1)
        return page

    def _build_runbar(self) -> QWidget:
        bar = Bar()
        bar.setFixedHeight(72)
        h = QHBoxLayout(bar)
        h.setContentsMargins(24, 0, 24, 0)
        h.setSpacing(12)
        self.btn_dev = Button("Velg mølle", Icon.BLUETOOTH, tip="Finn, test og velg mølle", height=40)
        self.btn_dev.clicked.connect(lambda: self.nav.set_current(PAGE_DEVICE))
        h.addWidget(self.btn_dev)
        h.addSpacing(10)
        self.sw_sim = Switch(bool(self.settings["simulate"]))
        self.sw_sim.setToolTip("Prøv økta og overlayet uten Bluetooth")
        self.sw_sim.toggled.connect(self._sim_changed)
        h.addWidget(self.sw_sim)
        h.addWidget(label("Testmodus uten mølle"))
        self.btn_tempo = Button("Tempo ×1", tip="Hvor fort tiden går i testmodus")
        self.btn_tempo.clicked.connect(self._tempo_menu)
        h.addWidget(self.btn_tempo)
        h.addSpacing(10)
        mid = QVBoxLayout()
        mid.setSpacing(6)
        mid.addStretch(1)
        self.lbl_status = ElideLabel("", "body2")
        self.lbl_status.setAlignment(Qt.AlignRight)
        self.progress = ProgressLine()
        mid.addWidget(self.lbl_status)
        mid.addWidget(self.progress)
        mid.addStretch(1)
        h.addLayout(mid, 1)
        h.addSpacing(6)
        self.btn_skip = Button("Neste del", Icon.NEXT, height=44,
                               tip=f"Hopp over resten av delen som går nå (Ctrl+Alt+{SKIP_KEY}, virker også "
                                   "når et annet program ligger fremst)")
        self.btn_skip.clicked.connect(lambda: self.skip_part())
        self.btn_skip.hide()
        h.addWidget(self.btn_skip)
        self.btn_full = Button("Fullskjerm", Icon.SCREEN, height=44,
                               tip="Vis ruta i fullskjerm med kart, tall og ghost (F11)")
        self.btn_full.clicked.connect(lambda: self.toggle_runview())
        self.btn_full.hide()
        h.addWidget(self.btn_full)
        self.btn_run = Button("Start økt", Icon.PLAY, "accent", height=44)
        self.btn_run.setMinimumWidth(170)
        self.btn_run.clicked.connect(lambda: self.stop_run() if self.running else self.start_run())
        h.addWidget(self.btn_run)
        self._show_sim()
        return bar

    def _bind_keys(self) -> None:
        for seq, cmd in (("Ctrl+N", self.new_file), ("Ctrl+O", self.open_dialog), ("Ctrl+S", self.save),
                         ("Ctrl+Shift+S", self.save_as), ("Ctrl+D", self.duplicate), ("F11", self.toggle_runview)):
            QShortcut(QKeySequence(seq), self, activated=lambda c=cmd: c())
        for seq, cmd in (("Delete", self.delete), ("Alt+Up", lambda: self.move_step(-1)),
                         ("Alt+Down", lambda: self.move_step(1))):
            sc = QShortcut(QKeySequence(seq), self.list, activated=lambda c=cmd: c())
            sc.setContext(Qt.WidgetWithChildrenShortcut)

    def _page_changed(self, i: int) -> None:
        self.pages.setCurrentIndex(i)
        if i in (PAGE_EDIT, PAGE_ROUTE):    # Start gjelder det du ser på; på de andre sidene beholdes valget
            self.run_target = "route" if i == PAGE_ROUTE else "workout"
            if not self.running:
                self._show_running(False)
                self.state = None
                self.progress.set(None)
                self._idle_status()

    def route_changed(self) -> None:
        if hasattr(self, "btn_run"):
            self._idle_status()

    def toast(self, text: str, kind: str = "info") -> None:
        self._toast.show_message(text, kind)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._toast.isVisible():
            self._toast.place()

    # ------------------------------------------------------------ modell <-> visning
    def selected_paths(self) -> list[tuple]:
        return self.list.selected_paths()

    def refresh_all(self, select=None) -> None:
        self.loading = True
        self.ed_name.setText(self.workout.name)
        self.loading = False
        self.list.rebuild(self.workout, select)
        self.refresh_summary()
        self.update_device()

    def refresh_summary(self) -> None:
        segs = self.workout.segments()
        secs, meters = sum(s.seconds for s in segs), sum(s.meters for s in segs)
        avg = meters / secs * 3.6 if secs else 0
        self.stat_time.set(fmt_time(secs))
        self.stat_dist.set(f"{meters / 1000:.2f} km".replace(".", ","))
        self.stat_avg.set(U.text(avg, True) if avg else "–", "Snittempo" if U.is_pace() else "Snittfart")
        self.stat_parts.set(str(len(segs)))
        name = os.path.basename(self.path) if self.path else "Ikke lagret"
        self.lbl_file.setText(name + ("  ·  endret" if self.dirty and self.path else ""))
        self.setWindowTitle(f"{self.workout.name}{' *' if self.dirty else ''} – {APP}")
        self.draw_profile(segs)
        self.show_record(segs)

    def show_record(self, segs: list | None = None) -> None:
        """Rekorden løperen har på økta som står i vinduet."""
        segs = self.workout.segments() if segs is None else segs
        text = ""
        if segs:
            key, form = P.workout_key(segs)
            best = self.journal.best(key, bool(self.settings["simulate"]))
            if best:
                who = f"{self.profile.name} sin rekord" if len(self.profiles) > 1 else "Rekord"
                text = f"{who}: {P.result_text(best, form)}  ·  {P.day(best.start)}"
        self.lbl_record.setText(text)

    def draw_profile(self, segs: list | None = None) -> None:
        segs = self.workout.segments() if segs is None else segs
        sel = set(self.selected_paths())
        mask = [p in sel or p[:1] in sel for p in editing.segment_paths(self.workout)]
        self.chart.set_data(segs, mask)

    def mark_dirty(self) -> None:
        self.dirty = True
        self.refresh_summary()

    def _chart_clicked(self, n: int) -> None:
        paths = editing.segment_paths(self.workout)
        if n < len(paths):
            self.list.select([paths[n]])
            self.list.setFocus()

    # ------------------------------------------------------------ redigering
    def on_select(self) -> None:
        if self.loading:
            return
        paths = self.selected_paths()
        self.loading = True
        try:
            step = rep = None
            if len(paths) == 1:
                it = editing.item_at(self.workout, paths[0])
                if isinstance(it, Step):
                    step = it
                if isinstance(it, Repeat):
                    rep = it
                elif len(paths[0]) == 2:
                    rep = self.workout.items[paths[0][0]]
            if step:
                self.ed_sname.setText(step.name)
                self.ed_len.setText(fmt_num(step.length) if step.unit == "m" else self._min_text(step.length))
                self.seg_unit.set_value(step.unit)
                self.st_speed.set_speed(step.speed)
                self.sw_inc.setChecked(step.incline is not None)
                self.st_inc.setText(fmt_num(step.incline) if step.incline is not None else "0")
            self.st_inc.setEnabled(self.sw_inc.isChecked())
            self.st_count.setEnabled(bool(rep))
            if rep:
                self.st_count.setText(str(rep.count))
            self._show_error("")
            self.lbl_edit.setText("Rediger steg" if step else "Nytt steg")
            self.btn_add.setToolTip("Legger et nytt steg med disse verdiene etter det markerte"
                                    if paths else "Legger et nytt steg med disse verdiene sist i økta")
        finally:
            self.loading = False
        tops = [p for p in paths if len(p) == 1 and isinstance(editing.item_at(self.workout, p), Step)]
        self.btn_dup.setEnabled(len(paths) == 1)
        self.btn_del.setEnabled(bool(paths))
        self.btn_up.setEnabled(len(paths) == 1)
        self.btn_down.setEnabled(len(paths) == 1)
        self.btn_group.setEnabled(bool(tops) and len(tops) == len(paths))
        self.btn_ungroup.setEnabled(bool(rep))
        self._show_info(self.editor_step(quiet=True))
        self.draw_profile()

    @staticmethod
    def _min_text(minutes: float) -> str:
        secs = round(minutes * 60)
        return f"{secs // 60}:{secs % 60:02d}" if secs % 60 else str(secs // 60)

    def _show_error(self, text: str) -> None:
        self.lbl_err.setText(text)
        self.lbl_err.setVisible(bool(text))
        self.lbl_info.setVisible(not text)

    def _show_info(self, step: Step | None) -> None:
        if step:
            extra = (f"{step.meters / 1000:.2f} km".replace(".", ",") if step.unit == "min"
                     else fmt_time(step.seconds))
            self.lbl_info.setText(f"{U.other_text(step.speed)}  ·  ≈ {extra}")

    def editor_step(self, quiet: bool = False) -> Step | None:
        """Steget slik det står i feltene, eller None (med feilmelding) hvis noe er ugyldig."""
        try:
            name = self.ed_sname.text().strip() or "Steg"
            unit = self.seg_unit.value()
            if unit not in UNITS:
                raise ValueError("Velg min eller m")
            length = parse_minutes(self.ed_len.text()) if unit == "min" else parse_float(self.ed_len.text())
            if length <= 0:
                raise ValueError("Lengden må være større enn 0")
            speed = U.parse(self.st_speed.text())
            if not 0.5 <= speed <= 25:
                raise ValueError(U.range_error(0.5, 25))
            inc = None
            if self.sw_inc.isChecked():
                inc = parse_float(self.st_inc.text())
                if not -10 <= inc <= 25:
                    raise ValueError("Stigningen må være mellom -10 og 25 %")
            if not quiet:
                self._show_error("")
            return Step(name, unit, length, speed, inc)
        except ValueError as e:
            if not quiet:
                msg = str(e)
                self._show_error(msg if msg[:1].isupper() else "Ugyldig tall")
            return None

    def _unit_changed(self, unit: str) -> None:
        """Bytte mellom min og m regner om lengden ut fra farten, så steget varer like lenge som før."""
        try:
            speed = U.parse(self.st_speed.text())
            old = parse_float(self.ed_len.text()) if unit == "min" else parse_minutes(self.ed_len.text())
        except ValueError:
            speed = old = 0.0
        if speed > 0 and old > 0:   # ellers lar vi tallet stå, og feilen vises som vanlig
            if unit == "m":
                text = fmt_num(max(1, round(speed / 3.6 * old * 60)))
            else:
                text = self._min_text(max(1 / 60, old / (speed / 3.6) / 60))
            self.loading = True
            self.ed_len.setText(text)
            self.loading = False
        self._editor_changed()

    def _editor_changed(self, *_) -> None:
        self.st_inc.setEnabled(self.sw_inc.isChecked())
        if self.loading:
            return
        new = self.editor_step()
        self._show_info(new)
        paths = self.selected_paths()
        if new is None or len(paths) != 1:
            return
        old = editing.item_at(self.workout, paths[0])
        if not isinstance(old, Step):
            return
        old.name, old.unit, old.length, old.speed, old.incline = new.name, new.unit, new.length, new.speed, new.incline
        self.list.refresh()
        self.mark_dirty()

    def _count_changed(self) -> None:
        if self.loading:
            return
        paths = self.selected_paths()
        if len(paths) != 1:
            return
        rep = self.workout.items[paths[0][0]]
        if not isinstance(rep, Repeat):
            return
        try:
            n = int(self.st_count.text())
        except ValueError:
            return
        if 1 <= n <= 99 and n != rep.count:
            rep.count = n
            self.list.refresh()
            self.mark_dirty()

    def _name_changed(self) -> None:
        if self.loading:
            return
        self.workout.name = self.ed_name.text()
        self.mark_dirty()

    # ------------------------------------------------------------ operasjoner
    def _changed(self, select: list[tuple] | None) -> None:
        self.mark_dirty()
        self.list.rebuild(self.workout, select)

    def add_step(self) -> None:
        new = self.editor_step() or Step()
        self._changed([editing.add_step(self.workout, self.selected_paths(), new)])

    def duplicate(self) -> None:
        paths = self.selected_paths()
        if len(paths) == 1:
            self._changed([editing.duplicate(self.workout, paths[0])])

    def delete(self) -> None:
        paths = self.selected_paths()
        if paths:
            sel = editing.delete(self.workout, paths)
            self._changed([sel] if sel else None)

    def move_step(self, d: int) -> None:
        paths = self.selected_paths()
        if len(paths) != 1:
            return
        sel = editing.move(self.workout, paths[0], d)
        if sel:
            self._changed([sel])

    def group(self) -> None:
        paths = self.selected_paths()
        err = editing.group_error(self.workout, paths)
        if err:
            self.toast(err, "warn")
            return
        self._changed([editing.group(self.workout, paths, 2)])
        self.st_count.edit.setFocus()
        self.st_count.edit.selectAll()

    def ungroup(self) -> None:
        paths = self.selected_paths()
        if len(paths) != 1 or not isinstance(self.workout.items[paths[0][0]], Repeat):
            self.toast("Marker en gjentakelse først.", "warn")
            return
        i = paths[0][0]
        rep = self.workout.items[i]
        if rep.count > 1 and dialogs.ask(
                self, f"Løse opp «Gjenta {rep.count} ×»?", "Stegene blir liggende én gang i økta.",
                [("ok", "Løs opp", "accent"), ("cancel", "Avbryt", "standard")], cancel="cancel") != "ok":
            return
        self._changed(editing.ungroup(self.workout, i))

    # ------------------------------------------------------------ filer
    def confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = dialogs.ask(self, "Lagre endringene?", f"«{self.workout.name}» har endringer som ikke er lagret.",
                        [("save", "Lagre", "accent"), ("discard", "Ikke lagre", "standard"),
                         ("cancel", "Avbryt", "standard")], cancel="cancel")
        if r == "cancel":
            return False
        return self.save() if r == "save" else True

    def new_file(self) -> None:
        if not self.confirm_discard():
            return
        self.workout = Workout("Ny økt", [Step("Oppvarming", "min", 5, 8)])
        self.path = None
        self.dirty = False
        self.refresh_all([(0,)])
        self.nav.set_current(PAGE_EDIT)

    def examples_dir(self) -> str:
        """Eksemplene som følger med programmet: økter her, og løyper i undermappa ruter."""
        return os.path.join(resource_dir(), "eksempler")

    def example_dialog(self) -> None:
        """Lar brukeren velge en av eksempeløktene. Den åpnes som en ny økt som ikke er lagret noe sted."""
        from .ui.pickdialog import PickDialog, Row
        found = EX.workouts(self.examples_dir())
        if not found:
            self.toast("Fant ingen eksempeløkter.", "warn")
            return
        if not self.confirm_discard():
            return
        rows = [Row(e.name, e.description, fmt_time(e.seconds), f"{e.meters / 1000:.1f} km".replace(".", ","),
                    Icon.STOPWATCH, T.ACCENT, e) for e in found]
        dlg = PickDialog(self, "Eksempeløkter", "Ferdige økter du kan løpe som de er, eller tilpasse og lagre som dine "
                         "egne.", rows, "Åpne økta",
                         "Fartene er forslag. Juster dem til ditt eget nivå før du starter.")
        dlg.exec()
        if dlg.picked:
            self.open_example(dlg.picked.path)

    def open_example(self, p: str) -> bool:
        """Åpner ei eksempeløkt som mal: den får ikke noe filnavn, så Lagre spør hvor den skal ligge."""
        try:
            self.workout = Workout.load(p)
        except (OSError, ValueError, KeyError) as e:
            dialogs.ask(self, "Kunne ikke åpne eksempelet", f"{p}\n\n{e}")
            return False
        self.path = None
        self.dirty = False
        self.refresh_all([(0,)] if self.workout.items else None)
        self.nav.set_current(PAGE_EDIT)
        return True

    def _initial_dir(self) -> str:
        d = self.settings.get("last_dir")
        if d and os.path.isdir(d):
            return d
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        return docs if os.path.isdir(docs) else os.path.expanduser("~")

    def open_dialog(self) -> None:
        if not self.confirm_discard():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Åpne økt", self._initial_dir(), FILTER_OPEN)
        if p:
            self.open_file(os.path.normpath(p))

    def open_file(self, p: str, quiet: bool = False) -> bool:
        """quiet: løperen er byttet og får opp økta si. Da sier vi ikke fra om feil og bytter ikke side."""
        try:
            self.workout = Workout.load(p)
        except (OSError, ValueError, KeyError) as e:
            if not quiet:
                dialogs.ask(self, "Kunne ikke åpne fila", f"{p}\n\n{e}")
            return False
        self.path = None if p.lower().endswith(".txt") else p
        self.dirty = p.lower().endswith(".txt")
        if self.path:
            self.settings["last_file"] = p
        self.settings["last_dir"] = os.path.dirname(p)
        self.save_settings()
        self.refresh_all([(0,)] if self.workout.items else None)
        if not quiet:
            self.nav.set_current(PAGE_EDIT)
        return True

    def own_workout(self, p: P.Profile) -> str | None:
        """Økta løperen brukte sist, hvis det er ei annen enn den som vises. None: den som vises blir stående."""
        last = RN.renamed(p.prefs.get("last_file"))
        if not isinstance(last, str) or not last or not os.path.exists(last):
            return None
        return None if self.path and os.path.normcase(last) == os.path.normcase(self.path) else last

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        try:
            self.workout.save(self.path)
        except OSError as e:
            dialogs.ask(self, "Kunne ikke lagre", str(e))
            return False
        self.dirty = False
        self.settings["last_file"] = self.path
        self.save_settings()
        self.refresh_summary()
        self.toast(f"Lagret {os.path.basename(self.path)}", "ok")
        return True

    def save_as(self) -> bool:
        safe = "".join(ch for ch in self.workout.name if ch not in '<>:"/\\|?*').strip() or "okt"
        p, _ = QFileDialog.getSaveFileName(self, "Lagre økt", os.path.join(self._initial_dir(), f"{safe}.millrunner.json"),
                                           FILTER_SAVE)
        if not p:
            return False
        p = os.path.normpath(p)
        if "." not in os.path.basename(p):
            p += ".millrunner.json"
        self.path = p
        self.settings["last_dir"] = os.path.dirname(p)
        return self.save()

    # ------------------------------------------------------------ mølle og testmodus
    def update_device(self) -> None:
        a = self.settings.get("address")
        self.btn_dev.set_content((self.settings.get("device_name") or "Mølle") if a else "Velg mølle",
                                 Icon.BLUETOOTH, "standard")
        self.btn_dev.setToolTip(f"{a}\nKlikk for å finne, teste eller bytte mølle" if a
                                else "Finn, test og velg mølle")
        self.page_device.refresh_device()
        self._idle_status()

    def set_speed_unit(self, mode: str) -> None:
        """Bytter mellom km/t og min/km overalt. Økta selv endres ikke."""
        if mode == U.mode or mode not in (U.KMH, U.PACE):
            return
        fields = (self.st_speed, self.page_route.st_speed)
        speeds = [f.speed() for f in fields]      # leses i gammel enhet
        U.set_mode(mode)
        self.settings["speed_unit"] = U.mode
        self.save_settings()
        self.loading = self.page_route.loading = True
        try:
            for f, v in zip(fields, speeds):
                f.show_unit()
                if v:
                    f.set_speed(v)
        finally:
            self.loading = self.page_route.loading = False
        for b in (self.btn_unit, self.page_route.btn_unit):
            b.set_content(U.unit(), "", "subtle")
        for lb in (self.lbl_speed, self.page_route.lbl_speed):
            lb.setText(U.word())
        self.page_settings.seg_unit.set_value(U.mode)
        self.list.refresh()
        self.refresh_summary()
        self._show_info(self.editor_step(quiet=True))

    def _sim_changed(self, *_) -> None:
        self.settings["simulate"] = self.sw_sim.isChecked()
        self.save_settings()
        self._show_sim()
        self.page_route.show_history()      # løp i testmodus regnes bare med i testmodus
        self.show_record()
        self.show_chip()
        self.page_family.refresh()

    def _show_sim(self) -> None:
        self.btn_tempo.set_content(f"Tempo ×{fmt_num(self.settings['sim_factor'])}", "", "standard")
        self.btn_tempo.setVisible(self.sw_sim.isChecked())
        self._idle_status()

    def _tempo_menu(self) -> None:
        menu = QMenu(self)
        for f in TEMPOS:
            a = QAction("Sanntid (×1)" if f == 1 else f"×{f}", menu, checkable=True)
            a.setChecked(float(self.settings["sim_factor"]) == f)
            a.triggered.connect(lambda _=False, f=f: (self.settings.__setitem__("sim_factor", f), self._sim_changed()))
            menu.addAction(a)
        menu.exec(self.btn_tempo.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 6)))

    def _idle_status(self) -> None:
        if not hasattr(self, "lbl_status") or self.running:
            return
        route = self.run_target == "route"
        if route and not self.page_route.plan():
            txt = "Hent fra Strava, åpne GPX eller tegn ei rute"
        elif self.settings["simulate"]:
            txt = f"Testmodus: {'ruta' if route else 'økta'} kjøres uten mølle"
        elif not self.settings.get("address"):
            txt = "Velg mølla først, eller slå på testmodus"
        else:
            txt = "Klar. Mølla starter etter nedtellingen"
        if self.state is None:
            self.lbl_status.setText(txt)

    # ------------------------------------------------------------ kjøring
    @property
    def running(self) -> bool:
        return self.state is not None and not self.state.finished

    def start_run(self, demo: bool = False) -> None:
        if self.running:
            self.toast("En økt kjører allerede. Stopp den først.", "warn")
            return
        s = dict(self.settings)
        route = None
        if demo:
            segs = list(DEMO)
            s.update(simulate=True, sim_factor=1.0, delay=3, alert=4, minimize=False)
        else:
            if self.run_target == "route":
                segs = self.page_route.plan()
                if not segs:
                    self.toast("Ruta er ikke klar. Åpne en GPX-fil eller tegn ei rute, og sjekk farten.", "warn")
                    self.nav.set_current(PAGE_ROUTE)
                    return
                route = self.page_route.run_info()
            else:
                segs = self.workout.segments()
            if not segs:
                self.toast("Økta er tom. Legg til minst ett steg.", "warn")
                return
            if self.args.simulate:
                s["simulate"], s["sim_factor"] = True, self.args.simulate
            if not s["simulate"] and not self.settings.get("address"):
                self.toast("Velg mølla først, eller slå på testmodus.", "warn")
                self.nav.set_current(PAGE_DEVICE)
                return
            what = ("Mølla vil starte og endre stigning automatisk etter ruta." if route
                    else "Mølla vil starte og endre fart automatisk.")
            if not s["simulate"] and dialogs.ask(
                    self, "Starte ruta på mølla?" if route else "Starte økta på mølla?",
                    f"{what}\n\nStå på sidekantene og fest sikkerhetsnøkkelen. Mølla sin stoppknapp virker hele tiden.",
                    [("ok", "Start rute" if route else "Start økt", "accent"), ("cancel", "Avbryt", "standard")],
                    cancel="cancel") != "ok":
                return
        if self.overlay:  # forrige økt vises fortsatt
            self.overlay.finish(notify=False)

        if self.runview:
            self.runview.close()
        state = State(segs=segs, route=route)
        self.history, self.run_rival, self.run_lead, self.rival_runs, self.run_rewards = None, None, 0.0, [], []
        if route and not demo:      # tidligere løp av samme rute, til ghost
            self.history = G.find(self.ghost_dir(), self.page_route.route)
            runs, rival = self.history.runs, self.rival()
            if rival:               # en annen løpers ghost, kanskje med forsprang
                self.run_rival, self.run_lead = rival, float(s["ghost_lead"])
                self.rival_runs = runs = G.find(os.path.join(self.lop_dir(), rival.id), self.page_route.route).runs
            state.ghost = G.handicap(G.pick(runs, s["ghost"], bool(s["simulate"])), self.run_lead)
            state.ghost_name = rival.name if rival else GHOST_NAME.get(s["ghost"], "")
        self.state, self.run_segs, self.demo = state, segs, demo
        self.run_sim, self.run_name = bool(s["simulate"]), (route.name if route else self.workout.name)
        self.run_closed, self.summary, self.record_note, self.reward_note = False, None, "", ""
        if not route and not demo and not self.hotkey.register(int(self.winId())):
            self._log(f"Hurtigtasten Ctrl+Alt+{SKIP_KEY} er opptatt av et annet program. Bruk knappen «Neste del».")
        log = self._log_threadsafe
        mill = ftms.SimulatedTreadmill(log) if s["simulate"] else ftms.Treadmill(self.settings["address"], log)
        factor = float(s["sim_factor"]) if s["simulate"] else 1.0
        self.run_factor = factor

        stop = threading.Event()
        self.run_task, self.run_stop = None, stop

        async def runner():
            self.run_task = asyncio.current_task()
            try:
                if stop.is_set():       # stoppet før vi kom i gang
                    raise asyncio.CancelledError
                await run_workout(mill, segs, state, s["delay"], factor, log, hold_speed=route is not None,
                                  lead=float(s["mill_countdown"]))
            except asyncio.CancelledError:
                state.phase = "stopped"
            except Exception as e:  # noqa: BLE001
                state.phase, state.message = "error", friendly_error(e)
                log(f"Feil: {state.message}")
            finally:
                state.finished = True

        self.worker.submit(runner())
        self.overlay = Overlay(state, position=s["position"], alert_secs=s["alert"], on_close=self._overlay_closed,
                               scale=s["scale"], grace={"done": 4, "stopped": 2} if demo else None)
        self.overlay.start()
        if route and not demo and s["route_view"] == "full":
            self.open_runview()
        self._show_running(True)
        name = ("forhåndsvisning av overlayet" if demo else f"ruta «{route.name}»" if route
                else f"«{self.workout.name}»")
        self._log(f"Starter {name}" + (" i testmodus" if s["simulate"] and not demo else ""))
        self.minimized_by_run = bool(s["minimize"])
        if s["minimize"]:
            QTimer.singleShot(500, lambda: self.showMinimized() if self.running else None)

    def stop_run(self) -> None:
        if self.run_stop:               # når løpet ikke har rukket å starte ennå, ser det dette først
            self.run_stop.set()
        task = self.run_task
        if task and not task.done():
            self.worker.loop.call_soon_threadsafe(task.cancel)

    # ------------------------------------------------------------ fullskjerm og ghost
    @staticmethod
    def lop_dir() -> str:
        return os.path.join(SETTINGS_DIR, "lop")

    def ghost_dir(self) -> str:
        """Ruteløpene til løperen som er valgt."""
        return os.path.join(self.lop_dir(), self.profile.id)

    # ------------------------------------------------------------ løpere
    def profile_totals(self, p: P.Profile) -> str:
        j = self.journal if p is self.profile else P.Journal(P.journal_path(self.lop_dir(), p.id))
        count, meters, _ = j.totals(bool(self.settings["simulate"]))
        return P.totals_text(count, meters)

    def sim_mode(self) -> bool:
        return bool(self.settings["simulate"]) or bool(getattr(self.args, "simulate", None))

    def entries_of(self, p: P.Profile, sim: bool | None = None) -> list:
        """Løpene til en løper. Løp i testmodus telles bare med i testmodus."""
        j = self.journal if p is self.profile else P.Journal(P.journal_path(self.lop_dir(), p.id))
        return j.usable(self.sim_mode() if sim is None else sim)

    def family(self, sim: bool | None = None) -> list[tuple]:
        """(løper, løpene) for alle løperne."""
        return [(p, self.entries_of(p, sim)) for p in self.profiles]

    def streak(self, p: P.Profile | None = None) -> int:
        """Rekka til en løper: uker på rad med minst to løp."""
        return GM.week_streak(self.entries_of(p or self.profile))

    def trip(self, people: list | None = None, sim: bool | None = None) -> GM.Trip:
        """Hvor langt familien er kommet på den felles reisen."""
        return GM.trip(self.journey(), self.family(sim) if people is None else people,
                       float(self.settings.get("journey_from") or 0))

    def journey(self) -> GM.Journey:
        """Løpemålet som er valgt."""
        return next((j for j in self.journeys if j.id == self.settings.get("journey")), self.journeys[0])

    def set_journey(self, jid: str) -> None:
        if any(j.id == jid for j in self.journeys):
            self.settings["journey"] = jid
            self.save_settings()
            self.page_family.refresh()

    def save_journey(self, journey: GM.Journey) -> bool:
        """Et nytt løpemål legges sist og velges. Et som finnes fra før (samme id) byttes ut."""
        ids = [j.id for j in self.journeys]
        if journey.id in ids:
            self.journeys[ids.index(journey.id)] = journey
        elif len(self.journeys) < GM.MAX_JOURNEYS:
            self.journeys.append(journey)
            self.settings["journey"] = journey.id
        else:
            self.toast(f"Det er plass til {GM.MAX_JOURNEYS} løpemål. Slett et først.", "warn")
            return False
        self._store_journeys()
        return True

    def delete_journey(self, jid: str) -> bool:
        """Det siste løpemålet kan ikke slettes."""
        if len(self.journeys) < 2 or not any(j.id == jid for j in self.journeys):
            return False
        self.journeys = [j for j in self.journeys if j.id != jid]
        if self.settings.get("journey") == jid:
            self.settings["journey"] = self.journeys[0].id
        self._store_journeys()
        return True

    def _store_journeys(self) -> None:
        self.settings["journeys"] = [GM.journey_json(j) for j in self.journeys]
        self.save_settings()
        self.page_family.refresh()

    def rival(self) -> P.Profile | None:
        """Løperen som er valgt å løpe mot på rutene, eller None når det er ens egne løp."""
        pid = self.settings.get("ghost_of")
        return next((p for p in self.profiles if p.id == pid and p is not self.profile), None)

    def show_chip(self) -> None:
        self.chip.set_profile(self.profile, self.streak())

    # ------------------------------------------------------------ løpsloggen
    def run_items(self) -> list:
        """Alle løpene til løperen som er valgt, nyeste først. Løp i testmodus er alltid med her."""
        return RL.collect(self.journal, self.ghost_dir())

    def open_log(self) -> None:
        """Viser løpene til løperen, så de som ikke skal være med kan slettes."""
        if self.running:
            self.toast("Løpene kan ikke endres mens en økt går.", "warn")
            return
        LogDialog(self, self).exec()

    def delete_runs(self, items: list) -> int:
        """Sletter løpene fra loggen og ghost-lageret til løperen. Returnerer hvor mange som ble slettet."""
        if self.running or not items:
            return 0
        try:
            count = RL.remove(self.journal, self.ghost_dir(), items)
        except OSError as e:
            self.toast(f"Kunne ikke slette løpene: {e}", "warn")
            count = 0
        self.history = None
        self.show_record()
        self.show_chip()
        self.page_family.refresh()
        self.page_route.show_history()
        if count:
            self.toast(f"{count} løp er slettet.", "ok")
        return count

    def choose_profile(self) -> None:
        """Hvem skal løpe?"""
        if self.running:
            self.toast("Løperen kan ikke byttes mens en økt går.", "warn")
            return
        ProfileDialog(self, self).exec()

    def ask_runner(self) -> None:
        """Ved oppstart: er det flere løpere, spør vi hvem som skal løpe."""
        if len(self.profiles) > 1 and not self.running and not self.args.autostart:
            self.choose_profile()

    def _activate(self, p: P.Profile, discard: bool = False) -> None:
        """discard: økta som vises kan byttes ut selv om den har endringer som ikke er lagret."""
        self.profile = p
        for k in ("ghost_of", "ghost_lead", "kid_view"):    # dette arves ikke fra løperen før
            self.settings[k] = DEFAULTS[k]
        for k, v in p.prefs.items():        # løperens egen fart og valg på rutene
            if k in LIMITS:
                try:
                    self.settings[k] = min(LIMITS[k][1], max(LIMITS[k][0], float(v)))
                except (TypeError, ValueError):
                    pass
            elif k == "ghost" and v in G.MODES:
                self.settings[k] = v
            elif k == "ghost_of" and isinstance(v, str):
                self.settings[k] = v
            elif k == "kid_view":
                self.settings[k] = bool(v)
        self.journal = P.Journal(P.journal_path(self.lop_dir(), p.id))
        last = p.prefs.get("last_route")
        self.page_route.show_last(last if isinstance(last, str) else None)      # løperens egen sist brukte rute
        own = self.own_workout(p)                                               # og løperens egen sist brukte økt
        if not (own and (discard or not self.dirty) and self.open_file(own, quiet=True)):
            self.settings["last_file"] = self.path or ""                        # ingen egen: den som vises blir stående
        self.save_settings()
        self.show_chip()
        self.page_family.refresh()
        self.page_route.load_run_settings()
        self.show_record()
        self._idle_status()

    def set_profile(self, pid: str) -> bool:
        p = next((x for x in self.profiles if x.id == pid), None)
        if p is None:
            return False
        if p is self.profile:
            return True
        if self.running:
            self.toast("Løperen kan ikke byttes mens en økt går.", "warn")
            return False
        if self.own_workout(p) and not self.confirm_discard():      # økta som vises byttes ut med løperens egen
            return False
        self.page_route.remember()
        self.save_settings()                # det den forrige løperen hadde valgt, huskes
        self._activate(p, discard=True)
        return True

    def add_profile(self, name: str, color: str | None = None, avatar: str | None = None) -> P.Profile | None:
        if len(self.profiles) >= P.MAX_PROFILES:
            return None
        p = P.make(name, self.profiles)
        if color in P.COLORS:
            p.color = color
        if avatar is not None and (avatar in P.AVATARS or avatar == ""):
            p.avatar = avatar
        self.profiles.append(p)
        self.save_settings()
        self.show_record()
        self.page_route.show_rival()
        self.page_family.refresh()
        return p

    def edit_profile(self, pid: str, name: str, color: str, avatar: str) -> None:
        p = next((x for x in self.profiles if x.id == pid), None)
        if p is None:
            return
        p.name = P.clean_name(name) or p.name
        if color in P.COLORS:
            p.color = color
        if avatar in P.AVATARS or avatar == "":
            p.avatar = avatar
        self.save_settings()
        self.show_chip()
        self.show_record()
        self.page_route.show_rival()
        self.page_family.refresh()

    def delete_profile(self, pid: str) -> bool:
        """Fjerner løperen og alt som er lagret om den. Den siste løperen kan ikke slettes."""
        p = next((x for x in self.profiles if x.id == pid), None)
        if p is None or len(self.profiles) < 2:
            return False
        if self.running:
            self.toast("Løpere kan ikke slettes mens en økt går.", "warn")
            return False
        self.profiles.remove(p)
        P.remove_data(self.lop_dir(), p.id)
        self.page_route.forget(p.id)
        if p is self.profile:
            self._activate(self.profiles[0])
        else:
            self.save_settings()
            self.show_record()
            self.page_route.show_rival()
            self.page_family.refresh()
        return True

    def open_runview(self) -> None:
        """Viser ruta som kjøres i fullskjerm. Overlayet hviler så lenge."""
        st = self.state
        if self.runview or not st or not st.route:
            return
        s = self.settings
        course = L.Course.of(st.route, st.segs)
        feed = self.street_feed(course)
        rival, own = self.run_rival, self.history.runs if self.history else []
        view = RunView(st, course, self.page_route.map.tiles, self.page_route.map.source,
                       self.rival_runs if rival else own, s["ghost"], self.run_sim,
                       bool(s["run_follow"]), int(s["run_zoom"]), feed, bool(s["street"]),
                       self.profile.name if len(self.profiles) > 1 else "",
                       own=own, rival=rival.name if rival else "", lead=self.run_lead, kid=bool(s["kid_view"]),
                       who=self.profile, streak=self.streak())
        view.rewards = list(self.run_rewards)
        if feed:
            feed.setParent(view)
        view.closed.connect(self._runview_closed)
        view.stop_requested.connect(self.stop_run)
        view.ghost_changed.connect(self._ghost_changed)
        view.view_changed.connect(self._runview_changed)
        self.runview = view
        if self.overlay:
            self.overlay.set_hidden(True)
        view.open(self.screen())

    # ------------------------------------------------------------ gatebilder
    @staticmethod
    def key_path() -> str:
        return os.path.join(SETTINGS_DIR, "google.json")

    def set_google_key(self, key: str) -> None:
        key = key.strip()
        if key == self.google_key:
            return
        try:
            SV.save_key(self.key_path(), key)
        except OSError as e:
            self.toast(f"Kunne ikke lagre nøkkelen: {e}", "warn")
            return
        self.google_key = key
        self.page_route.show_street()

    def street_feed(self, course) -> StreetFeed | None:
        """Gatebilder til løpet som går nå. None når brukeren ikke har lagt inn noen nøkkel."""
        if not self.google_key:
            return None
        self.street_budget.limit = int(self.settings["street_limit"])
        blocked = TOO_FAST if self.run_sim and self.run_factor > SV.MAX_SIM else ""
        return StreetFeed(self.google_key, course, self.street_budget, self.settings["street_step"], blocked=blocked)

    def toggle_runview(self) -> None:
        if self.runview:
            self.runview.close()
        elif self.state and self.state.route and not self.demo and (self.running or not self.run_closed):
            self.open_runview()

    def _runview_closed(self) -> None:
        view, self.runview = self.runview, None
        if view:
            view.deleteLater()
        if self.overlay:
            self.overlay.set_hidden(False)
        elif not self.closing:      # løpet er over og overlayet borte: da skal programmet fram igjen
            self._restore_window()

    def _runview_changed(self) -> None:
        if self.runview:
            self.settings["run_follow"], self.settings["run_zoom"] = self.runview.follow, self.runview.zoom
            if self.settings["kid_view"] != self.runview.kid:
                self.settings["kid_view"] = self.runview.kid
                self.page_route.seg_kid.set_value(self.runview.kid)
            if self.runview.street is not None:
                self.settings["street"] = self.runview.street_on
                self.page_route.seg_street.set_value(self.runview.street_on)
            self.save_settings()

    def _ghost_changed(self, mode: str) -> None:
        self.settings["ghost"] = mode
        self.save_settings()
        self.page_route.seg_ghost.set_value(mode)

    def _save_ghost(self, st: State) -> tuple:
        """
        Løpet huskes, så neste løp av samme rute kan måles mot det. Returnerer (løpet, det beste fullførte løpet
        fra før), begge None når det ikke var noe å huske.
        """
        if not st.route or self.demo or not self.history or st.started is None:
            return None, None
        run = G.from_track(st.track, st.started, st.route.meters, self.run_sim)
        if not run:
            return None, None
        best = G.pick(self.history.runs, G.BEST, self.run_sim)
        best = best if best and best.complete else None
        try:
            self.history.add(run)
            self.history.save()
        except OSError as e:
            self._log(f"Kunne ikke huske løpet til neste gang: {e}")
            return run, best
        self.page_route.show_history()
        return run, best

    def _log_run(self, st: State, run, best) -> str:
        """
        Fører løpet i loggen til løperen, og deler ut det løpet ga: stjerner, medalje, merker, rekke og etapper på
        den felles reisen (se run_rewards og reward_note). Returnerer en gladmelding når det ble ny rekord, ellers
        tom tekst.
        """
        if self.demo:
            return ""
        sim, notes, medal = self.run_sim, [], ""
        who = f" for {self.profile.name}" if len(self.profiles) > 1 else ""
        before, km_before = self.journal.usable(sim), self.trip(sim=sim).km
        if st.route:
            if not run or not self.history:
                return ""
            medal = GM.medal(run.seconds, best.seconds if best else None) if run.complete else ""
            entry = P.Entry(run.start, P.ROUTE, self.run_name, P.route_key(self.history.path), run.seconds,
                            run.meters, run.complete, sim, GM.stars(run.meters), medal,
                            L.Course.of(st.route, st.segs).climbed(run.meters))
            self.journal.entries.append(entry)
            if run.complete and best is None:
                notes.append(f"Første bestetid{who} på denne ruta: {L.clock(run.seconds)}.")
            elif run.complete and run.seconds < best.seconds - 0.5:
                notes.append(f"Ny bestetid{who}! {L.clock(run.seconds)} – {L.clock(best.seconds - run.seconds)} "
                             "raskere enn før.")
        else:
            key, form = P.workout_key(st.segs)
            entry = P.entry_of(P.WORKOUT, self.run_name, key, st, sim, st.phase == "done" and not st.skipped)
            if not entry:
                return ""
            entry.stars, entry.climb = GM.stars(entry.meters), GM.climb_of_track(st.track)
            had = self.journal.best(key, sim)
            old = self.journal.add(entry)
            if old:
                notes.append(f"Ny rekord{who}! {P.result_text(entry, form)} – {P.gain_text(entry, old, form)}.")
            elif entry.complete and had is None:
                notes.append(f"Første rekord{who} på denne økta: {P.result_text(entry, form)}.")
        try:
            self.journal.save()
        except OSError as e:
            self._log(f"Kunne ikke føre løpet i loggen: {e}")
        self.run_rewards = self._rewards(entry, before, km_before)
        self.reward_note = "\n".join(([f"Medalje: {GM.MEDAL_NAME[medal].lower()}."] if medal else [])
                                     + [text + "." for _, text, _ in self.run_rewards])
        self.show_record()
        self.show_chip()
        self.page_family.refresh()
        if self.runview and st.phase == "done":
            self.runview.celebrate(self.run_rewards)
        return "\n".join(notes)

    def _rewards(self, entry: P.Entry, before: list, km_before: float) -> list[tuple]:
        """Det løpet ga, som (ikon, tekst, farge): stjerner, nye merker, rekka og etapper på den felles reisen."""
        sim = self.run_sim
        after = self.journal.usable(sim)
        rows = []
        if entry.stars:
            total = sum(e.stars for e in after)
            rows.append((("star",), f"{entry.stars} {'stjerne' if entry.stars == 1 else 'stjerner'} plukket – "
                                    f"{total} til sammen", T.INC))
        for b in GM.new_badges(GM.stats(before), GM.stats(after)):
            rows.append((("emoji", b.icon), f"Nytt merke: {b.title} – {b.text[:1].lower()}{b.text[1:]}", T.TEXT))
        was, now = GM.week_streak(before, entry.start), GM.week_streak(after, entry.start)
        this_week = sum(1 for e in after if GM.week_number(e.start) == GM.week_number(entry.start))
        if now > was:
            rows.append((("flame", now), f"Rekka er {now} {'uke' if now == 1 else 'uker'} på rad", "#ff9a2e"))
        elif this_week == 1:
            rows.append((("flame", max(1, was)),
                         f"Ett løp til denne uka, så {'vokser' if was else 'tennes'} flammen", T.TEXT2))
        trip = self.trip(sim=sim)
        for name in GM.reached(trip.journey, km_before, trip.km):
            if name == trip.journey.stops[-1][0]:
                rows.append((("emoji", "🏁"), f"Reisen {trip.journey.name} er fullført – framme i {name}", T.ACCENT2))
            else:
                rows.append((("emoji", "📍"), f"Framme i {name} på reisen {trip.journey.name}", T.ACCENT2))
        return rows

    def skip_part(self) -> None:
        """Hopper over resten av delen som går nå. Gjelder økter, ikke ruter."""
        st = self.state
        if st and self.running and st.phase == "running" and not st.route:
            st.skip = True

    # ------------------------------------------------------------ økta etterpå
    def activity_dir(self) -> str:
        new, old = (os.path.join(documents(), name, "Aktiviteter") for name in (APP, RN.OLD))
        # den gamle mappa brukes bare hvis den ikke lot seg flytte da programmet byttet navn
        return self.settings.get("activity_dir") or (old if os.path.isdir(old) and not os.path.isdir(new) else new)

    def _should_save(self) -> bool:
        return not self.demo and not self.run_sim and bool(self.settings["save_activity"])

    def _run_ended(self, st: State) -> None:
        self.hotkey.unregister()
        self.record_note = self._log_run(st, *self._save_ghost(st))
        if not self._should_save():
            return
        act = activity.from_state(st, self.run_name)
        if not act:
            return
        try:
            path = activity.save(act, self.activity_dir())
        except OSError as e:
            self._log(f"Kunne ikke lagre økta: {e}")
            return
        self._log(f"Økta er lagret: {path}")
        self.summary = (act, path)

    def _show_summary(self, act, path: str, note: str = "") -> None:
        """Økta er lagret: tilbyr å sende den til Strava eller importere den i Garmin Connect."""
        SummaryDialog(self, act, path, self.page_route.strava_client(), note=note).exec()

    def _show_running(self, on: bool) -> None:
        if on:
            self.btn_run.set_content("Stopp", Icon.STOP, "danger")
        else:
            self.btn_run.set_content("Start rute" if self.run_target == "route" else "Start økt", Icon.PLAY, "accent")
        self.page_settings.btn_preview.setEnabled(not on)

    def _overlay_closed(self) -> None:
        self.overlay = None
        if not self.runview:        # med fullskjermvisningen framme venter vi til den lukkes
            self._restore_window()

    def _restore_window(self) -> None:
        if self.minimized_by_run and self.isMinimized() and not self.closing:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    # ------------------------------------------------------------ logg/status
    def _log_threadsafe(self, msg: str) -> None:
        self.logq.put(msg)

    def _log(self, msg: str) -> None:
        self.page_device.add_log(msg)

    # ------------------------------------------------------------ ny versjon
    def _auto_update(self) -> None:
        """Litt etter start: se etter ny versjon. Aldri mens en økt går."""
        if self.closing:
            return
        if self.update_note:
            self.toast(self.update_note, "ok")
            self.update_note = ""
        if not self.settings["auto_update"]:
            return
        if self.running:
            QTimer.singleShot(60000, self._auto_update)
            return
        self.updater.start()
        self.page_settings.show_update()

    def check_update(self) -> None:
        """Knappen i Innstillinger."""
        u = self.updater
        if u.state == UP.OFF:
            self.toast("Oppdatering gjelder exe-utgaven av programmet.", "info")
        elif u.busy:
            self.toast("Ser alt etter ny versjon …", "info")
        elif u.start(manual=True):
            self.update_asked = False
        self.page_settings.show_update()

    def _poll_update(self) -> None:
        u = self.updater
        if u.state == UP.OFF:
            return
        if u.busy:
            self.page_settings.show_update()        # framdriften
        if u.take():
            self.page_settings.show_update()
            if u.state == UP.CURRENT and u.manual:
                self.toast("Du har siste versjon.", "ok")
            elif u.state == UP.ERROR and u.manual:
                self.toast(u.error, "warn")
            elif u.state == UP.MANUAL:
                self.toast(f"Versjon {u.release.version} finnes, men kan ikke installeres automatisk her. "
                           "Last den ned fra Innstillinger.", "info")
        if u.state == UP.READY and not self.update_asked and not u.launched and not self.closing \
                and not self.running and self.run_closed and self.isVisible() and not self.isMinimized() \
                and not self.runview and not (self.summary or self.record_note or self.reward_note) \
                and not QApplication.activeModalWidget():
            self.update_asked = True
            QTimer.singleShot(0, self.ask_update)

    def ask_update(self) -> None:
        u = self.updater
        if u.state != UP.READY or u.launched or self.running or self.closing:
            return
        r = dialogs.ask(self, f"Versjon {u.release.version} er klar",
                        f"Du har versjon {__version__}. Programmet lukkes og starter igjen med den nye versjonen. "
                        "Velger du Senere, oppdateres det når du lukker programmet.",
                        [("ok", "Oppdater nå", "accent"), ("later", "Senere", "standard")], cancel="later")
        if r == "ok":
            self.install_update()
        else:
            self.toast("Programmet oppdateres når du lukker det.", "info")

    def install_update(self) -> bool:
        """Bytter til den nye versjonen nå: programmet lukkes, og den nye utgaven starter det igjen."""
        u = self.updater
        if self.running:
            self.toast("Programmet kan ikke oppdateres mens en økt går.", "warn")
            return False
        if u.state != UP.READY or not self.confirm_discard():
            return False
        if not u.apply(restart=True):
            self.toast(u.error or "Kunne ikke starte oppdateringen.", "warn")
            self.page_settings.show_update()
            return False
        self.dirty = False
        self._quit_now()
        return True

    def _poll(self) -> None:
        while True:
            try:
                self._log(self.logq.get_nowait())
            except queue.Empty:
                break
        self._poll_update()
        st = self.state
        keep_awake(self.running, bool(self.runview) and self.running)
        if not st:
            return
        if (self.btn_run.kind == "danger") != self.running:
            self._show_running(self.running)
        self.btn_skip.setVisible(self.running and st.phase == "running" and not st.route and not self.demo)
        self.btn_full.setVisible(self.running and bool(st.route) and not self.demo)
        if st.finished and not self.run_closed:
            self.run_closed = True
            self._run_ended(st)
        if (self.summary or self.record_note or self.reward_note) and self.run_closed and self.isVisible() \
                and not self.isMinimized() and not self.runview and not QApplication.activeModalWidget():
            note = "\n".join(t for t in (self.record_note, self.reward_note) if t)
            self.record_note = self.reward_note = ""
            if self.summary:
                (act, path), self.summary = self.summary, None
                QTimer.singleShot(0, lambda: self._show_summary(act, path, note))
            else:                   # ingen oppsummering (testmodus, eller lagring er slått av)
                self.toast("  ".join(note.split("\n")[:3]), "ok")
        txt = {"connecting": "Kobler til …", "countdown": f"Starter om {st.countdown:.0f} s",
               "starting": "Mølla starter …", "done": "Ferdig", "stopped": "Stoppet", "lost": "Mistet forbindelsen",
               "error": f"Feil: {st.message}"}.get(st.phase)
        pos = total = None
        if st.phase == "running" and st.route:
            seg = st.segs[min(st.idx, len(st.segs) - 1)]
            km = f"{min(st.distance, st.route.meters) / 1000:.2f} / {st.route.meters / 1000:.2f} km".replace(".", ",")
            txt = (f"{st.route.name}  ·  {km}  ·  {fmt_num(seg.incline or 0)} %  ·  "
                   f"{fmt_time(st.total_left)} igjen")
            total = st.distance / (st.route.meters or 1)
        elif st.phase == "running":
            i = min(st.idx, len(st.segs) - 1)
            seg = st.segs[i]
            txt = (f"{st.idx + 1}/{len(st.segs)}  {seg.name}  ·  {U.text(seg.speed)}  ·  "
                   f"{fmt_time(st.seg_left)} igjen  ·  totalt {fmt_time(st.total_left)} igjen")
            plan = sum(s.seconds for s in st.segs) or 1
            pos = (sum(s.seconds for s in st.segs[:i]) + min(1.0, st.seg_frac) * seg.seconds) / plan
            total = st.elapsed / ((st.elapsed + st.total_left) or 1)
        elif st.phase == "done":
            total = 1.0
        self.lbl_status.setText(("Forhåndsvisning  ·  " if self.demo and txt else "") + (txt or ""))
        self.progress.set(total)
        # markøren i profilen gir bare mening når det er denne økta som kjører, uendret
        same = pos is not None and not self.demo and self.chart.segs == self.run_segs
        self.chart.set_progress(pos if same else None)
        self.page_route.set_progress(st.distance if st.route and st.phase == "running" else None)

    def closeEvent(self, e) -> None:
        if self.closing:
            e.accept()
            return
        if self.running:
            if dialogs.ask(self, "En økt kjører", "Vil du stoppe mølla og avslutte programmet?",
                           [("ok", "Stopp og avslutt", "danger"), ("cancel", "Fortsett økta", "standard")],
                           cancel="cancel") == "ok":
                self.stop_run()
                QTimer.singleShot(1500, self._quit_now)
            e.ignore()
            return
        if not self.confirm_discard():
            e.ignore()
            return
        self._quit_now()
        e.accept()

    def _quit_now(self) -> None:
        self.closing = True
        self.hotkey.unregister()
        self.save_settings()
        self.updater.stop()
        self.updater.apply(restart=False)   # ligger en ny versjon klar, legges den på plass nå (uten ny start)
        keep_awake(False)
        if self.runview:
            self.runview.close()
        if self.overlay:
            self.overlay.finish(notify=False)
            self.overlay = None
        self.close()


# ====================================================================== main

def parser() -> argparse.ArgumentParser:
    # uten forkortelser: start.py ser på de samme argumentene og må forstå dem likt
    ap = argparse.ArgumentParser(prog="MillRunner", allow_abbrev=False)
    ap.add_argument("--open", help="økt-fil å åpne")
    ap.add_argument("--simulate", type=float, help="kjør i testmodus med dette tempoet")
    ap.add_argument("--autostart", action="store_true", help="start økta med en gang (for testing)")
    ap.add_argument("--no-splash", action="store_true", help="start uten oppstartsbildet")
    ap.add_argument("--selftest", metavar="FIL", help=argparse.SUPPRESS)
    ap.add_argument("--finish-update", metavar="EXE", help=argparse.SUPPRESS)   # se update.py
    ap.add_argument("--old-pid", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--restart", action="store_true", help=argparse.SUPPRESS)
    return ap


def main(argv=None, splash=None) -> None:
    """Starter programmet. splash er oppstartsbildet når start.py alt har vist det (se ui/splash.py)."""
    args = parser().parse_args(argv)
    if args.finish_update:      # vi er den nye utgaven, startet fra nedlastingsmappa for å bytte ut den gamle
        base = UP.staging(sys.executable, os.path.join(CACHE_DIR, "oppdatering"))
        sys.exit(UP.finish_cli(args.finish_update, args.old_pid, args.restart, base))
    if args.selftest:  # sjekker at Bluetooth-biblioteket er med (brukes etter bygging av exe)
        try:
            rows = asyncio.run(ftms.scan(2))
            res = f"OK: {len(rows)} enheter"
        except Exception as e:  # noqa: BLE001
            res = f"{type(e).__name__}: {e}"
        with open(args.selftest, "w", encoding="utf-8") as f:
            f.write(res)
        return
    set_app_id()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP)
    T.apply(app)
    step = splash.set if splash else None
    if step:
        step(0.45, "Leser innstillinger …")
    migrate()
    if getattr(sys, "frozen", False):       # har programmet oppdatert seg selv, skal lista i Windows vise ny versjon
        installed.sync_version(sys.executable, __version__)
    win = App(args, step)

    def show() -> None:
        if splash:
            splash.center(win)
        win.show()
        win.raise_()
        win.activateWindow()
        QTimer.singleShot(250, win.ask_runner)

    if splash:
        splash.finish(show)     # linja glir helt fram og bildet tones ut før vinduet kommer
    else:
        show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
