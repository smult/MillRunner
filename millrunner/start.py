"""Oppstarten: viser oppstartsbildet først, og laster så resten av programmet mens linja på bildet vokser.

Her importeres bare det som trengs for å få bildet opp. Alt det tunge (Bluetooth, kart, hele grensesnittet)
hentes inn etterpå, så bildet er framme nesten med en gang programmet startes.
"""
import sys

# Da skal det ikke vises noe bilde: programmet gjør bare en jobb og avslutter, eller startes av en test
QUIET = ("--finish-update", "--selftest", "--autostart", "--no-splash", "-h", "--help")


def wants_splash(argv) -> bool:
    return not any(a.split("=")[0] in QUIET for a in argv)


def set_app_id() -> None:
    """Egen gruppe på oppgavelinja, med programmets eget ikon (ellers havner vi under Python)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MillRunner.App")
    except Exception:  # noqa: BLE001
        pass


def open_splash():
    """Oppstartsbildet, vist og tegnet. None når det ikke lar seg vise (da starter programmet som før)."""
    try:
        from PySide6.QtWidgets import QApplication

        from . import __version__
        from .ui import splash as SP
        set_app_id()
        app = QApplication.instance() or QApplication(sys.argv[:1])
        splash = SP.create(__version__)
        if splash is None:
            return None
        splash.show()
        splash.set(0.06, "Starter …")
        app.processEvents()     # ingenting annet finnes ennå, så her er det trygt å la vinduet komme fram
        return splash
    except Exception:  # noqa: BLE001
        return None


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    splash = open_splash() if wants_splash(argv) else None
    if splash:      # de tyngste delene hver for seg, så linja rekker å flytte seg underveis
        from . import ftms  # noqa: F401
        splash.set(0.22, "Laster Bluetooth …")
        from .ui import widgets  # noqa: F401
        splash.set(0.30, "Laster grensesnittet …")
    from .app import main as run
    if splash:
        splash.set(0.42)
    run(argv, splash)
