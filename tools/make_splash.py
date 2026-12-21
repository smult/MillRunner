"""Lager oppstartsbildet programmet viser (assets/splash.jpg og assets/splash-runner.png) fra assets/MillRunner.jpg.

Originalbildet har en påmalt framdriftslinje med en liten løper over og teksten «Laster inn...» under. De tre
fjernes her, så millrunner/ui/splash.py kan tegne en ekte linje på samme sted. Løperen klippes ut som egen figur
med gjennomsiktig bakgrunn og følger enden av den ekte linja.

Samtidig lages build/oppsett.bmp, bildet oppsettprogrammet viser (installer/MillRunner.iss).

Kjør på nytt når assets/MillRunner.jpg byttes ut: .venv\\Scripts\\python tools\\make_splash.py
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

from millrunner.ui import splash as SP  # noqa: E402

SOURCE = os.path.join(ROOT, "assets", "MillRunner.jpg")
EDGE = 4        # så mange piksler utenfor feltet brukes til å lese av bakgrunnen
SMOOTH = 12     # utjevning langs kanten, så JPEG-støy ikke blir til striper innover i feltet
FEATHER = 10    # myk overgang innenfor kanten av feltet
WIZARD = (328, 628)     # bildet i oppsettprogrammet (dobbel størrelse av Inno Setups 164 x 314, for skarpe skjermer)


def pixels(img: QImage) -> tuple[bytearray, int]:
    """Bildet som RGB-byte og antall byte per linje."""
    return bytearray(img.constBits()), img.bytesPerLine()


def _edge(buf, stride, fixed, lo, hi, step, along_x):
    """Snittfargen like utenfor feltet, punkt for punkt langs én kant (utjevnet langs kanten)."""
    raw = []
    for i in range(lo, hi):
        acc = [0, 0, 0]
        for k in range(EDGE):
            x, y = (i, fixed + step * k) if along_x else (fixed + step * k, i)
            o = y * stride + 3 * x
            for c in range(3):
                acc[c] += buf[o + c]
        raw.append([a / EDGE for a in acc])
    out = []
    for i in range(len(raw)):
        a, b = max(0, i - SMOOTH), min(len(raw), i + SMOOTH + 1)
        out.append([sum(r[c] for r in raw[a:b]) / (b - a) for c in range(3)])
    return out


def erase(buf: bytearray, stride: int, rect: tuple[int, int, int, int]) -> None:
    """Fyller feltet med bakgrunnen rundt: en jevn flate som treffer fargene langs alle fire kanter."""
    x0, y0, x1, y1 = rect
    top = _edge(buf, stride, y0 - 1, x0, x1, -1, True)
    bottom = _edge(buf, stride, y1, x0, x1, 1, True)
    left = _edge(buf, stride, x0 - 1, y0, y1, -1, False)
    right = _edge(buf, stride, x1, y0, y1, 1, False)
    # hjørnene: snittet av de to kantene som møtes der
    c00 = [(a + b) / 2 for a, b in zip(top[0], left[0])]
    c10 = [(a + b) / 2 for a, b in zip(top[-1], right[0])]
    c01 = [(a + b) / 2 for a, b in zip(bottom[0], left[-1])]
    c11 = [(a + b) / 2 for a, b in zip(bottom[-1], right[-1])]
    rnd = random.Random(95)     # litt korn, ellers blir den mørke flata stripete når bildet skaleres
    w, h = x1 - x0, y1 - y0
    for j in range(h):
        v = (j + 0.5) / h
        o = (y0 + j) * stride + 3 * x0
        for i in range(w):
            u = (i + 0.5) / w
            near = min(i, j, w - 1 - i, h - 1 - j)
            keep = max(0.0, 1.0 - (near + 0.5) / FEATHER)     # nær kanten: behold litt av originalen
            noise = rnd.uniform(-1.2, 1.2)
            for c in range(3):
                val = ((1 - v) * top[i][c] + v * bottom[i][c] + (1 - u) * left[j][c] + u * right[j][c]
                       - ((1 - u) * (1 - v) * c00[c] + u * (1 - v) * c10[c] + (1 - u) * v * c01[c] + u * v * c11[c]))
                val = keep * buf[o + c] + (1 - keep) * val + noise
                buf[o + c] = 0 if val < 0 else 255 if val > 255 else int(val + 0.5)
            o += 3


def sprite(buf: bytearray, stride: int, rect: tuple[int, int, int, int]) -> QImage:
    """Løperfiguren med gjennomsiktig bakgrunn: jo lysere enn bakgrunnen, jo mer dekkende."""
    x0, y0, x1, y1 = rect
    corners = [(x0, y0), (x1 - 1, y0), (x0, y1 - 1), (x1 - 1, y1 - 1)]
    bg = [sum(buf[y * stride + 3 * x + c] for x, y in corners) / 4 for c in range(3)]
    out = QImage(x1 - x0, y1 - y0, QImage.Format_ARGB32)
    out.fill(0)
    lo, hi = 14.0, 120.0        # så mye lysere enn bakgrunnen må en piksel være for å synes / dekke helt
    for y in range(y0, y1):
        for x in range(x0, x1):
            o = y * stride + 3 * x
            p = [buf[o + c] for c in range(3)]
            diff = max(p[c] - bg[c] for c in range(3))
            a = min(1.0, max(0.0, (diff - lo) / (hi - lo)))
            if a <= 0:
                continue
            # fargen figuren må ha for at «a av figuren + resten bakgrunn» skal gi pikselen i bildet
            col = [min(255, max(0, int(bg[c] + (p[c] - bg[c]) / a + 0.5))) for c in range(3)]
            out.setPixel(x - x0, y - y0, (int(a * 255 + 0.5) << 24) | (col[0] << 16) | (col[1] << 8) | col[2])
    return out


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841  trengs for bildeformatene
    img = QImage(SOURCE)
    if img.isNull():
        raise SystemExit(f"Fant ikke {SOURCE}")
    if (img.width(), img.height()) != (SP.SRC_W, SP.SRC_H):
        raise SystemExit(f"{SOURCE} er {img.width()}x{img.height()}, ventet {SP.SRC_W}x{SP.SRC_H}. "
                         "Målene i millrunner/ui/splash.py må i så fall tilpasses det nye bildet.")
    img = img.convertToFormat(QImage.Format_RGB888)
    buf, stride = pixels(img)
    runner = sprite(buf, stride, SP.RUNNER_SRC)
    erase(buf, stride, SP.ERASE)
    clean = QImage(bytes(buf), img.width(), img.height(), stride, QImage.Format_RGB888)
    wide = round(SP.SRC_H * WIZARD[0] / WIZARD[1])      # litt smalere enn bildet: klipp like mye på hver side
    wizard = clean.copy((SP.SRC_W - wide) // 2, 0, wide, SP.SRC_H).scaled(*WIZARD, Qt.IgnoreAspectRatio,
                                                                          Qt.SmoothTransformation)
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    path = os.path.join(ROOT, "build", "oppsett.bmp")
    if not wizard.save(path, "BMP"):
        raise SystemExit(f"Kunne ikke skrive {path}")
    print(f"Skrev {path}")
    scale = SP.OUT_W / SP.SRC_W
    clean = clean.scaled(SP.OUT_W, round(SP.SRC_H * scale), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    runner = runner.scaled(round(runner.width() * scale), round(runner.height() * scale),
                           Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    for image, name, quality in ((clean, SP.IMAGE, 90), (runner, SP.RUNNER, -1)):
        path = os.path.join(ROOT, "assets", name)
        if not image.save(path, None, quality):
            raise SystemExit(f"Kunne ikke skrive {path}")
        print(f"Skrev {path} ({image.width()}x{image.height()}, {os.path.getsize(path) // 1024} kB)")


if __name__ == "__main__":
    main()
