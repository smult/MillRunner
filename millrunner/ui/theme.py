"""Farger, skrift, ikoner og stilark. Alt utseende som deles av flere vinduer ligger her."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QMenu

# ---------------------------------------------------------------- farger
BG = "#0d0f14"          # vinduet
SURFACE = "#161920"     # kort
SURFACE2 = "#1d212a"    # felt og knapper
SURFACE3 = "#272c37"    # hover
STROKE = "#2a2f3a"
TEXT = "#f3f5f9"
TEXT2 = "#aab2c0"
TEXT3 = "#6e7786"
ACCENT = "#7d6bff"      # fiolett
ACCENT2 = "#3ec6ff"     # cyan (andre enden av gradienten)
UP = "#ff7a45"          # fartsøkning
DOWN = "#4cc2ff"        # fartsreduksjon
INC = "#ffd24a"         # stigning
GREEN = "#5ee08a"
RED = "#ff5c6c"


def qc(color: str, alpha: float = 1.0) -> QColor:
    c = QColor(color)
    c.setAlphaF(alpha)
    return c


def mix(c1: str | QColor, c2: str | QColor, t: float) -> QColor:
    a, b = QColor(c1), QColor(c2)
    t = max(0.0, min(1.0, t))
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t), round(a.alpha() + (b.alpha() - a.alpha()) * t))


SPEED_STOPS = ((4.0, "#4aa8ff"), (6.0, "#39d0e6"), (8.0, "#3fe0a0"), (10.0, "#b4e04e"),
               (12.0, "#ffd24a"), (14.0, "#ff9345"), (17.0, "#ff5c6c"))


def speed_color(v: float) -> QColor:
    """Blå (rolig) -> grønn -> gul -> rød (raskt)."""
    if v <= SPEED_STOPS[0][0]:
        return QColor(SPEED_STOPS[0][1])
    for (v0, c0), (v1, c1) in zip(SPEED_STOPS, SPEED_STOPS[1:]):
        if v <= v1:
            return mix(c0, c1, (v - v0) / (v1 - v0))
    return QColor(SPEED_STOPS[-1][1])


# ---------------------------------------------------------------- skrift
_FAMILIES: dict[str, str] = {}
_WANTED = {
    "text": ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"),
    "display": ("Segoe UI Variable Display", "Segoe UI Variable", "Segoe UI"),
    "icon": ("Segoe Fluent Icons", "Segoe MDL2 Assets"),
    "mono": ("Cascadia Mono", "Cascadia Code", "Consolas"),
}


def family(kind: str) -> str:
    if not _FAMILIES:
        have = set(QFontDatabase.families())
        for k, names in _WANTED.items():
            _FAMILIES[k] = next((n for n in names if n in have), QGuiApplication.font().family())
    return _FAMILIES[kind]


def font(px: float, weight: int = 400, kind: str = "text") -> QFont:
    f = QFont(family(kind))
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight(weight))
    return f


class Icon:
    """Tegn i Segoe Fluent Icons / Segoe MDL2 Assets (samme koder i begge)."""
    ADD = "\uE710"
    DELETE = "\uE74D"
    COPY = "\uE8C8"
    UP = "\uE74A"
    DOWN = "\uE74B"
    CHEVRON = "\uE70D"
    SAVE = "\uE74E"
    SAVE_AS = "\uE792"
    OPEN = "\uED25"
    NEW = "\uE7C3"
    PLAY = "\uE768"
    NEXT = "\uE893"
    STOP = "\uE71A"
    SETTINGS = "\uE713"
    BLUETOOTH = "\uE702"
    REPEAT = "\uE8EE"
    INFO = "\uE946"
    SEARCH = "\uE721"
    CHECK = "\uE73E"
    CANCEL = "\uE711"
    WARNING = "\uE7BA"
    CLOCK = "\uE823"
    STOPWATCH = "\uE916"
    SPEED = "\uEC4A"
    RUN = "\uE726"
    CHART = "\uE9D9"
    RULER = "\uECC6"
    SCREEN = "\uE7F4"
    EYE = "\uE7B3"
    MINUS = "\uE949"
    PLUS = "\uE948"
    LIST = "\uE8BC"
    MAP = "\uE707"
    UNDO = "\uE7A7"
    FIT = "\uE9A6"
    EDIT = "\uE70F"
    FLAG = "\uE7C1"
    DOWNLOAD = "\uE896"
    UPLOAD = "\uE898"
    REFRESH = "\uE72C"
    GLOBE = "\uE774"
    PEOPLE = "\uE716"


# ---------------------------------------------------------------- stilark
def stylesheet() -> str:
    text, mono = family("text"), family("mono")
    return f"""
* {{ font-family: "{text}"; font-size: 14px; color: {TEXT}; outline: 0; }}
QToolTip {{ background: {SURFACE3}; color: {TEXT}; border: 1px solid {STROKE}; border-radius: 6px;
           padding: 5px 9px; font-size: 12px; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-family: "{family('display')}"; font-size: 28px; font-weight: 600; }}
QLabel[role="subtitle"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="caption"] {{ font-size: 12px; color: {TEXT3}; }}
QLabel[role="label"] {{ font-size: 13px; color: {TEXT2}; }}
QLabel[role="body2"] {{ font-size: 13px; color: {TEXT2}; }}
QLabel[role="error"] {{ font-size: 12px; color: {RED}; }}

QLineEdit {{ background: {SURFACE2}; border: 1px solid {STROKE}; border-bottom: 1px solid #485062;
            border-radius: 6px; padding: 0 10px; min-height: 32px; selection-background-color: {ACCENT}; }}
QLineEdit:hover {{ background: #222733; }}
QLineEdit:focus {{ background: #12151b; border-bottom: 2px solid {ACCENT}; }}
QLineEdit:disabled {{ color: {TEXT3}; background: #171a21; border-color: #20242d; }}
QLineEdit[role="title"] {{ font-family: "{family('display')}"; font-size: 28px; font-weight: 600;
            background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 0 8px;
            min-height: 44px; }}
QLineEdit[role="title"]:hover {{ background: {SURFACE}; border-color: {STROKE}; }}
QLineEdit[role="title"]:focus {{ background: #12151b; border-color: {STROKE}; border-bottom: 2px solid {ACCENT}; }}

QPlainTextEdit {{ background: #101318; border: 1px solid {STROKE}; border-radius: 8px; padding: 8px;
                 font-family: "{mono}"; font-size: 12px; color: {TEXT2};
                 selection-background-color: {ACCENT}; }}

QAbstractItemView {{ background: transparent; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3a4150; border-radius: 3px; min-height: 28px; margin: 0 1px; }}
QScrollBar::handle:vertical:hover {{ background: #586174; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #3a4150; border-radius: 3px; min-width: 28px; margin: 1px 0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: #1f232c; border: 1px solid {STROKE}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 28px 7px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {SURFACE3}; }}
QMenu::item:checked {{ color: {ACCENT2}; }}
QMenu::separator {{ height: 1px; background: {STROKE}; margin: 5px 8px; }}

QSlider::groove:horizontal {{ height: 4px; background: #3a4150; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {ACCENT}, stop:1 {ACCENT2});
                               border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -8px 0; border-radius: 10px;
                             background: {ACCENT2}; border: 4px solid #3b4252; }}
QSlider::handle:horizontal:hover {{ border: 3px solid #3b4252; }}
"""


class _RoundPopups(QObject):
    """Gir menyer og verktøytips gjennomsiktig bakgrunn, så de avrundede hjørnene i stilarket blir rene."""

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Polish and obj.isWidgetType():
            if isinstance(obj, QMenu):
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground)
            elif obj.inherits("QTipLabel"):
                obj.setWindowFlags(obj.windowFlags() | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground)
        return False


def apply(app) -> None:
    """Mørkt utseende for hele programmet."""
    app._round_popups = _RoundPopups(app)
    app.installEventFilter(app._round_popups)
    app.setStyle("Fusion")
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except AttributeError:  # eldre Qt
        pass
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.Base, SURFACE), (QPalette.AlternateBase, SURFACE2),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.Button, SURFACE2),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#ffffff"),
                      (QPalette.ToolTipBase, SURFACE3), (QPalette.ToolTipText, TEXT),
                      (QPalette.PlaceholderText, TEXT3)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    app.setFont(font(14))
    app.setStyleSheet(stylesheet())


def style_window(widget, caption: str = BG) -> None:
    """Mørk tittellinje. På Windows 11 får tittellinja i tillegg samme farge som vinduet."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)        # DWMWA_USE_IMMERSIVE_DARK_MODE
        c = QColor(caption)
        ref = ctypes.c_uint(c.red() | c.green() << 8 | c.blue() << 16)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ref), 4)       # DWMWA_CAPTION_COLOR (Win11)
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ref), 4)       # DWMWA_BORDER_COLOR (Win11)
    except Exception:  # noqa: BLE001  ren pynt, skal aldri stoppe programmet
        pass
