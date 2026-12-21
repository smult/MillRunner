"""Oppstartsbildet: vises mens programmet lastes, med en framdriftslinje som følger det som faktisk skjer.

Bildet (assets/splash.jpg) og den lille løperen (assets/splash-runner.png) lages av tools/make_splash.py fra
assets/MillRunner.jpg. Der er den påmalte linja, løperen og teksten fjernet; her tegnes de på nytt på samme sted,
så linja kan vokse og løperen følge enden av den. Alle mål under er piksler i originalbildet (1512 x 2688).

Modulen importerer bare Qt, så den kan vises før resten av programmet er lastet (se millrunner/start.py).
"""
import os
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import QWidget

SRC_W, SRC_H = 1512, 2688
OUT_W = 1080                            # bredden på assets/splash.jpg
IMAGE, RUNNER = "splash.jpg", "splash-runner.png"
ERASE = (220, 2296, 1292, 2566)         # feltet med den påmalte linja, løperen og teksten (x0, y0, x1, y1)
RUNNER_SRC = (725, 2312, 950, 2410)     # løperen med fartsstripene bak seg
TRACK = (268, 2425, 1236, 2465)         # rammen rundt linja
FILL = (280, 2437, 1224, 2458)          # selve linja når den er full
TIP_SRC = 935                           # der den påmalte linja sluttet: løperen står like over dette punktet
TEXT_Y = 2528                           # midten av teksten under linja
VERSION_Y = 2634

C_TRACK, C_EDGE = QColor(23, 40, 58), QColor(54, 109, 139)
C_FROM, C_TO = QColor(36, 149, 193), QColor(97, 254, 223)
C_TEXT, C_FAINT = QColor(150, 172, 184), QColor(86, 108, 124)


def assets_dir() -> str:
    base = getattr(sys, "_MEIPASS", None)
    return os.path.join(base or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "assets")


def create(version: str = "", folder: str | None = None, **kw) -> "Splash | None":
    """Oppstartsbildet, eller None når bildefilene mangler (da starter programmet uten)."""
    folder = folder or assets_dir()
    image, runner = QImage(os.path.join(folder, IMAGE)), QImage(os.path.join(folder, RUNNER))
    if image.isNull() or runner.isNull():
        return None
    return Splash(image, runner, version, **kw)


class Splash(QWidget):
    MIN_TIME = 1.5      # sekunder bildet minst står framme, så det ikke bare blinker forbi på en rask PC
    FRAME = 16          # ms mellom bildene når linja glir det siste stykket og bildet tones ut
    FADE = 0.14         # så mye gjennomsiktigere per bilde når det tones ut

    def __init__(self, image: QImage, runner: QImage, version: str = "", min_time: float | None = None,
                 height: int | None = None):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)      # for de avrundede hjørnene
        self.setWindowTitle("MillRunner")
        self.version = version
        self.min_time = self.MIN_TIME if min_time is None else min_time
        self.target = 0.0       # så langt oppstarten er kommet (0–1)
        self.shown = 0.0        # så langt linja er tegnet
        self.text = ""
        self.done = None        # kalles når linja er framme, like før bildet tones ut
        self.finished = False
        self.started = time.monotonic()
        self._opacity = 1.0
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME)
        self._timer.timeout.connect(self._tick)

        # skjermen pekeren står på: der ble programmet startet, og der skal både bildet og hovedvinduet komme
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.home = screen
        area = screen.availableGeometry() if screen else None
        if height is None:
            height = int(min(area.height() * 0.8, 880)) if area else 720
        width = round(height * SRC_W / SRC_H)
        self.setFixedSize(width, height)
        if area:
            self.move(area.x() + (area.width() - width) // 2, area.y() + (area.height() - height) // 2)
        ratio = screen.devicePixelRatio() if screen else self.devicePixelRatioF()
        big = image.scaled(round(width * ratio), round(height * ratio), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._pix = QPixmap.fromImage(big)
        self._pix.setDevicePixelRatio(ratio)
        self._runner = QPixmap.fromImage(runner)

    # ------------------------------------------------------------ framdrift
    def set(self, fraction: float, text: str | None = None) -> None:
        """Oppstarten er kommet så langt (0–1). Tegnes med en gang, også mens resten av programmet lastes."""
        self.target = max(self.target, min(1.0, max(0.0, float(fraction))))     # linja går aldri bakover
        self.shown = self.target
        if text is not None:
            self.text = text
        if self.isVisible():
            self.repaint()

    def finish(self, done=None) -> None:
        """Lar linja gli helt fram, kaller done (som viser hovedvinduet) og toner så bildet ut over det."""
        self.done = done
        self.target = 1.0
        self.text = "Klar"
        if not self.isVisible():
            self._close()
            return
        self.update()
        self._timer.start()

    def _tick(self) -> None:
        if self.shown < 1.0:
            self.shown = min(1.0, self.shown + max(0.012, (1.0 - self.shown) * 0.16))
            self.update()
        elif time.monotonic() - self.started < self.min_time:
            pass
        elif self.done:         # hovedvinduet kommer fram under bildet, så det ikke blir tomt et øyeblikk imellom
            done, self.done = self.done, None
            done()
            self.raise_()
        else:
            self._opacity -= self.FADE
            if self._opacity <= 0:
                self._close()
            else:
                self.setWindowOpacity(self._opacity)

    def _close(self) -> None:
        if self.finished:
            return
        self.finished = True
        self._timer.stop()
        self.shown = 1.0
        self.hide()
        done, self.done = self.done, None
        if done:
            done()
        self.deleteLater()

    def center(self, win, title: int = 32) -> None:
        """Legger hovedvinduet midt på skjermen bildet ble vist på, så de to ikke havner på hver sin skjerm."""
        if not self.home:
            return
        area = self.home.availableGeometry()
        win.move(area.x() + max(0, (area.width() - win.width()) // 2),
                 area.y() + max(0, (area.height() - win.height() - title) // 2))

    # ------------------------------------------------------------ tegning
    def bar(self) -> tuple[QRectF, QRectF]:
        """Rammen og den fylte delen av linja, i vinduets egne mål."""
        s = self.width() / SRC_W
        track = QRectF(TRACK[0] * s, TRACK[1] * s, (TRACK[2] - TRACK[0]) * s, (TRACK[3] - TRACK[1]) * s)
        h = (FILL[3] - FILL[1]) * s
        w = max(h, (FILL[2] - FILL[0]) * s * self.shown) if self.shown > 0 else 0.0
        return track, QRectF(FILL[0] * s, FILL[1] * s, w, h)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        s = self.width() / SRC_W
        frame = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(frame, 18, 18)
        p.setClipPath(clip)
        p.drawPixmap(0, 0, self._pix)

        track, fill = self.bar()
        p.setPen(QPen(C_EDGE, max(1.0, 2.4 * s)))
        p.setBrush(C_TRACK)
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        tip = fill.right()
        if fill.width() > 0:
            p.setPen(Qt.NoPen)
            for grow, alpha in ((9, 16), (6, 26), (3, 40)):     # skinnet rundt linja
                g = grow * s
                halo = fill.adjusted(-g, -g, g, g)
                glow = QColor(C_TO)
                glow.setAlpha(alpha)
                p.setBrush(glow)
                p.drawRoundedRect(halo, halo.height() / 2, halo.height() / 2)
            grad = QLinearGradient(fill.left(), 0, max(fill.right(), fill.left() + 1), 0)
            grad.setColorAt(0, C_FROM)
            grad.setColorAt(1, C_TO)
            p.setBrush(grad)
            p.drawRoundedRect(fill, fill.height() / 2, fill.height() / 2)
            spark = QRadialGradient(QPointF(tip - fill.height() / 2, fill.center().y()), 46 * s)
            lit = QColor(C_TO)
            lit.setAlpha(90)
            spark.setColorAt(0, lit)
            lit = QColor(C_TO)
            lit.setAlpha(0)
            spark.setColorAt(1, lit)
            p.setBrush(spark)
            p.drawEllipse(QPointF(tip - fill.height() / 2, fill.center().y()), 46 * s, 46 * s)
        else:
            tip = fill.left()

        # løperen står like over enden av linja, som i originalbildet
        left = tip - (TIP_SRC - RUNNER_SRC[0]) * s
        p.drawPixmap(QRectF(left, RUNNER_SRC[1] * s, (RUNNER_SRC[2] - RUNNER_SRC[0]) * s,
                            (RUNNER_SRC[3] - RUNNER_SRC[1]) * s), self._runner, QRectF(self._runner.rect()))

        font = QFont("Segoe UI")
        font.setPixelSize(max(10, round(50 * s)))
        p.setFont(font)
        p.setPen(C_TEXT)
        p.drawText(QRectF(0, (TEXT_Y - 50) * s, self.width(), 100 * s), Qt.AlignCenter, self.text)
        if self.version:
            font.setPixelSize(max(8, round(32 * s)))
            p.setFont(font)
            p.setPen(C_FAINT)
            p.drawText(QRectF(0, (VERSION_Y - 30) * s, self.width(), 60 * s), Qt.AlignCenter, f"versjon {self.version}")

        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawRoundedRect(frame.adjusted(0.5, 0.5, -0.5, -0.5), 18, 18)
        p.end()
