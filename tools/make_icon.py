"""Lager assets/millrunner.ico (programikonet) fra logoen som tegnes i millrunner/ui/widgets.py."""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from millrunner.ui.widgets import logo_pixmap  # noqa: E402

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841  trengs for å tegne
    blobs = []
    for s in SIZES:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        logo_pixmap(s).save(buf, "PNG")
        blobs.append(bytes(buf.data()))
    path = os.path.join(ROOT, "assets", "millrunner.ico")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(SIZES)))
        offset = 6 + 16 * len(SIZES)
        for s, b in zip(SIZES, blobs):
            f.write(struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(b), offset))
            offset += len(b)
        for b in blobs:
            f.write(b)
    print(f"Skrev {path}")


if __name__ == "__main__":
    main()
