"""Lager skjermbildene i docs/skjermbilder, som README viser.

Bildene tegnes fra programmets egne vinduer, ikke fra skjermen, så ingenting annet på PC-en kommer med. Programmet
kjører med egne, tomme innstillinger i en midlertidig mappe, og løperne (Kari, Ola, Emma og Noah) og alle tallene er
oppdiktet. Løpevisningen settes opp med en liksom-tilstand midt i løypa; ingen mølle trengs.

Kartbitene hentes fra Kartverket (Oslo sentrum) og mellomlagres i build/skjermbilder-kart, så neste kjøring går uten
nett. Hovedvinduet vises på skjermen noen sekunder mens bildene tas.

Kjør på nytt når utseendet endres:   .venv\\Scripts\\python tools\\make_screenshots.py
Bare noen av bildene:                .venv\\Scripts\\python tools\\make_screenshots.py rute familie
Navnene er okt, familie, rute, oppsummering, lop, barn, ferdig og overlay (eksempler følger med okt, kjente-lop med rute).
"""
import argparse
import math
import os
import shutil
import sys
import tempfile
import time
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# samme størrelse på bildene uansett skjermen de lages på
os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
os.environ["QT_SCALE_FACTOR"] = "1.25"

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from millrunner import activity, app as appmod, game as GM, ghost as G, live as L, profiles as P, route as R  # noqa: E402
from millrunner.engine import State  # noqa: E402
from millrunner.hotkey import GlobalHotkey  # noqa: E402
from millrunner.overlay import render  # noqa: E402
from millrunner.ui import theme as T  # noqa: E402
from millrunner.ui.mapview import Tiles  # noqa: E402
from millrunner.ui.pickdialog import PickDialog  # noqa: E402
from millrunner.ui.runview import RunView  # noqa: E402
from millrunner.ui.summary import SummaryDialog  # noqa: E402
from millrunner.workout import Segment  # noqa: E402

OUT = os.path.join(ROOT, "docs", "skjermbilder")
CACHE = os.path.join(ROOT, "build", "skjermbilder-kart")
COURSE = os.path.join(ROOT, "eksempler", "ruter", "oslo-10km-2026.gpx")
WINDOW = (1280, 820)        # hovedvinduet (bildet blir 1,25 ganger så stort)
RUN = (1536, 864)           # løpevisningen (bildet blir 1920 x 1080)
JPEG = 90                   # bildene med mye kart lagres som JPEG, ellers blir de flere megabyte
DAY = 86400.0
NAMES = ("okt", "familie", "rute", "oppsummering", "lop", "barn", "ferdig", "overlay")

which: set = set()
tmp = ""


def want(*names: str) -> bool:
    return not which or any(n in which for n in names)


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def save(image, name: str) -> None:
    path = os.path.join(OUT, name)
    if name.endswith(".jpg"):
        image.save(path, "JPG", JPEG)
    else:
        image.save(path)
    print(f"{name}: {image.width()} x {image.height()}, {os.path.getsize(path) // 1024} kB", flush=True)


def over(win, dlg):
    """Hovedvinduet med dialogen (som dekker hele vinduet) tegnet oppå."""
    pm = win.grab()
    p = QPainter(pm)
    p.drawPixmap(0, 0, dlg.grab())
    p.end()
    return pm


def pick_row(name: str, row: int, win):
    """Står inn for PickDialog.exec: viser velgeren, tar bildet og velger raden."""
    def run(dlg):
        dlg.show()
        wait(400)
        dlg.list.setCurrentRow(row)
        wait(150)
        save(over(win, dlg), name)
        dlg._pick()
        dlg.hide()
    return run


def entries(rows: list, now: float) -> list:
    """Radene er (dager siden, slag, navn, nøkkel, minutter, km, medalje, høydemeter)."""
    return [P.Entry(now - d * DAY, kind, name, key, mins * 60, km * 1000, True, False, GM.stars(km * 1000), medal, climb)
            for d, kind, name, key, mins, km, medal, climb in rows]


# ------------------------------------------------------------------ hovedvinduet

def main_window(qapp) -> None:
    with mock.patch.object(appmod, "SETTINGS_DIR", tmp), \
            mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(tmp, "innstillinger.json")), \
            mock.patch.object(appmod, "CACHE_DIR", CACHE), \
            mock.patch.object(GlobalHotkey, "register", return_value=True), mock.patch.object(GlobalHotkey, "unregister"):
        a = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        a.update_asked = True                           # ikke spør om oppdatering midt i bildene
        real = time.time()
        now = GM.week_bounds(real)[1] - 6 * 3600        # søndag kveld denne uka, så tavla har ei hel uke
        kari = a.profile
        a.edit_profile(kari.id, "Kari", P.COLORS[0], P.AVATARS[0])
        ola = a.add_profile("Ola", P.COLORS[3], P.AVATARS[3])
        emma = a.add_profile("Emma", P.COLORS[5], P.AVATARS[1])
        noah = a.add_profile("Noah", P.COLORS[1], P.AVATARS[9])
        a.resize(*WINDOW)
        a.show()
        wait(400)

        with mock.patch.object(PickDialog, "exec", pick_row("eksempler.png", 3, a)):    # «4 x 4 min»
            a.example_dialog()
        wait(300)
        key, _ = P.workout_key(a.workout.segments())
        okt, rute = P.WORKOUT, P.ROUTE
        ti, halv, runde = "Oslo Maraton 2026 – 10 km", "Oslo Maraton 2026 – halvmaraton", "Frognerparken rundt"
        people = [
            (kari, [(0.2, okt, a.workout.name, key, 41, 7.4, "", 0), (2, rute, ti, "rute-a", 52, 10.2, GM.GOLD, 114),
                    (4, okt, "Terskel 3 x 10 min", "okt-b", 48, 8.6, "", 0), (8, rute, ti, "rute-a", 54, 10.2, GM.SILVER, 114),
                    (10, okt, a.workout.name, key, 43, 7.1, "", 0),
                    (15, rute, "Göteborgsvarvet 2026", "rute-b", 118, 21.0, GM.GOLD, 143),
                    (17, okt, "10 x 400 m", "okt-c", 38, 6.5, "", 0), (22, okt, "Tempotur 20 min", "okt-d", 40, 7.0, "", 0),
                    (24, rute, ti, "rute-a", 56, 10.2, GM.BRONZE, 114)]),
            (ola, [(1, rute, halv, "rute-c", 112, 21.4, GM.GOLD, 149), (3, okt, "5 x 1000 m", "okt-e", 45, 8.4, "", 0),
                   (9, okt, "Fartslek 30 min", "okt-f", 30, 5.6, "", 0), (11, rute, ti, "rute-a", 49, 10.2, GM.GOLD, 114),
                   (16, okt, "Pyramide", "okt-g", 44, 7.9, "", 0),
                   (23, rute, "Stockholm Marathon 2026", "rute-d", 236, 42.0, GM.GOLD, 196)]),
            (emma, [(0.3, okt, "Gå og løp", "okt-h", 24, 2.6, "", 0), (2, okt, "30/30", "okt-i", 22, 3.1, "", 0),
                    (5, okt, "Gå og løp", "okt-h", 25, 2.5, "", 0), (9, rute, runde, "rute-e", 21, 3.0, GM.GOLD, 35),
                    (12, okt, "30/30", "okt-i", 23, 3.0, "", 0), (16, rute, runde, "rute-e", 23, 3.0, GM.SILVER, 35),
                    (19, okt, "30/30", "okt-i", 22, 2.8, "", 0), (23, okt, "Gå og løp", "okt-h", 26, 3.0, "", 0),
                    (26, okt, "Gå og løp", "okt-h", 24, 2.5, "", 0)]),
            (noah, [(1, okt, "Gå og løp", "okt-h", 24, 2.2, "", 0), (4, rute, runde, "rute-e", 24, 3.0, GM.GOLD, 35),
                    (13, okt, "10 x 1 min", "okt-j", 26, 3.4, "", 0), (20, okt, "Gå og løp", "okt-h", 24, 2.6, "", 0),
                    (25, okt, "Gå og løp", "okt-h", 23, 2.4, "", 0)]),
        ]
        for who, rows in people:
            j = P.Journal(P.journal_path(a.lop_dir(), who.id))
            j.entries = sorted(entries(rows, now), key=lambda e: e.start)
            j.save()
            if who is a.profile:
                a.journal = j
        a.show_record()
        wait(300)
        if want("okt"):
            save(a.grab(), "okt.png")

        if want("familie"):
            a.nav.set_current(appmod.PAGE_FAMILY)
            wait(500)
            with mock.patch.object(time, "time", return_value=now):     # siden regner uka fra klokka
                a.page_family.refresh()
                qapp.processEvents()
                pm = a.grab()
            save(pm, "familie.png")

        if want("rute"):
            a.nav.set_current(appmod.PAGE_ROUTE)
            wait(400)
            with mock.patch.object(PickDialog, "exec", pick_row("kjente-lop.png", 1, a)):   # halvmaraton i Oslo
                a.page_route.race_dialog()
            tiles = a.page_route.map.tiles
            for n in range(40):                         # kartbitene hentes
                wait(500)
                if n > 8 and not tiles._pending:
                    break
            wait(6000)                                  # til meldingen «Åpnet …» er borte
            save(a.grab(), "rute.png")

        if want("oppsummering"):
            a.nav.set_current(appmod.PAGE_EDIT)
            wait(300)
            samples = [activity.Sample(float(t), t * 2.95 * (1 + 0.1 * math.sin(t / 240)), 10.6, 1.0) for t in range(2461)]
            act = activity.Activity(a.workout.name, real - 2600, samples,
                                    [activity.Lap("Løp", 0, 0, 2460, samples[-1].dist)])
            path = activity.save(act, os.path.join(tmp, "akt"))
            dlg = SummaryDialog(a, act, path, a.page_route.strava_client())
            dlg.show()
            wait(500)
            save(over(a, dlg), "oppsummering.png")
            dlg.close()
        a.timer.stop()
        a.closing = True
        a.close()


# ------------------------------------------------------------------ løpevisningen

def run_views() -> None:
    route = R.load_gpx(COURSE)
    prof = route.profile()
    segs = R.plan(route, 10.0, prof=prof)
    run = R.RouteRun.of(route, prof)
    course = L.Course.of(run, segs)
    total = course.total

    def state(frac: float, speed: float = 10.0, phase: str = "running") -> State:
        """Tilstanden et stykke ut i løpet, med et spor som svinger litt rundt jevn fart."""
        st = State(segs=segs, route=run)
        st.phase = phase
        d = total * frac
        v = speed / 3.6
        st.distance, st.elapsed, st.total_left = d, d / v, (total - d) / v
        acc = 0.0
        for i, s in enumerate(segs):
            if d < acc + s.length:
                st.idx, st.seg_left_m = i, acc + s.length - d
                break
            acc += s.length
        st.data = {"fart_kmh": speed, "stigning_pct": segs[st.idx].incline}
        waves = max(1, round(st.elapsed / 700))
        t = 0.0
        while t <= st.elapsed:
            st.track.append((t, t * v + 18 * math.sin(2 * math.pi * waves * t / st.elapsed), speed, 0.0))
            t += 1.0
        st.track.append((st.elapsed, d, speed, 0.0))
        return st

    def ghost(speed: float, days: float) -> G.Run:
        v = speed / 3.6
        end = total / v
        track = [(t, min(total, max(0.0, t * v + 25 * (math.sin(8 * math.pi * t / end + 1) - math.sin(1)))))
                 for t in range(0, int(end), 5)]
        track.append((end, total))
        return G.Run(time.time() - days * DAY, end, total, True, False, track)

    runs = [ghost(9.7, 6), ghost(10.2, 20)]
    tiles = Tiles(os.path.join(CACHE, "kart"))
    kari = P.Profile("k", "Kari", P.COLORS[0], P.AVATARS[0])
    emma = P.Profile("e", "Emma", P.COLORS[5], P.AVATARS[1])

    def shot(name: str, st: State, mode: str = G.LAST, settle: int = 6000, after=None, **kw) -> None:
        v = RunView(st, course, tiles, "topo", runs, mode, **kw)
        v.setAttribute(Qt.WA_DontShowOnScreen)
        v.resize(*RUN)
        v.show()
        v.timer.start(33)
        wait(settle)                                    # kartbitene hentes, og kartet glir på plass
        if after:
            after(v)
        v.bar.hide()                                    # knappene som bare vises når musa rører seg
        wait(250)
        save(v.grab(), name)
        v.close()
        v.deleteLater()

    if want("lop"):
        shot("lopevisning.jpg", state(0.46), runner="Kari", who=kari, streak=4, follow=False)
    if want("barn"):
        st = state(0.31, 7.4)

        def bump(v) -> None:                            # en stjerne plukkes akkurat idet bildet tas
            st.distance += 30
            v.shown_d = None
            wait(250)
        shot("barnevisning.jpg", st, mode=G.BEST, runner="Emma", who=emma, streak=3, kid=True, own=[ghost(7.0, 9)],
             rival="Ola", lead=400, after=bump)
    if want("ferdig"):
        rewards = [(("star",), "51 stjerner plukket – 412 til sammen", T.INC),
                   (("emoji", "🔟"), "Nytt merke: Tieren – 10 løp", T.TEXT),
                   (("flame", 4), "Rekka er 4 uker på rad", "#ff9a2e"),
                   (("emoji", "📍"), "Framme på Geilo på reisen Oslo–Bergen", T.ACCENT2)]

        def celebrate(v) -> None:
            v.celebrate(rewards)
            wait(1500)
        shot("ferdig.jpg", state(1.0, 10.4, "done"), runner="Kari", who=kari, streak=4, settle=4000, after=celebrate)


# ------------------------------------------------------------------ overlayet

def overlay() -> None:
    """Tre tilstander ved siden av hverandre: nedtelling, steget som går, og varselet før neste steg."""
    segs = [Segment("Oppvarming", "min", 10, 8, 1), Segment("Drag 2/4", "min", 4, 13, 1),
            Segment("Pause 2/4", "min", 3, 7, 1), Segment("Nedjogg", "min", 10, 8, 0)]

    def st(**kw) -> State:
        s = State(segs=segs)
        s.phase = "running"
        for k, v in kw.items():
            setattr(s, k, v)
        return s
    data = {"fart_kmh": 13.0, "stigning_pct": 1.0}
    states = [st(phase="countdown", countdown=7.2),
              st(idx=1, seg_left=142, seg_elapsed=98, seg_frac=0.41, data=data),
              st(idx=1, seg_left=8.4, seg_elapsed=231.6, seg_frac=0.97, data=data)]
    imgs = [render(s, 20, 1.0) for s in states]
    gap = 26
    w = sum(i.width() for i in imgs) + gap * (len(imgs) + 1)
    h = max(i.height() for i in imgs) + 2 * gap
    img = QImage(w, h, QImage.Format_ARGB32)
    p = QPainter(img)
    g = QLinearGradient(0, 0, w, h)                     # en bakgrunn som står for filmen overlayet ligger over
    g.setColorAt(0, QColor("#3b2a4f"))
    g.setColorAt(0.5, QColor("#1f3d52"))
    g.setColorAt(1, QColor("#4a5a3a"))
    p.fillRect(img.rect(), g)
    x = gap
    for i in imgs:
        p.drawImage(x, gap, i)
        x += i.width() + gap
    p.end()
    save(img, "overlay.png")


def main() -> int:
    global tmp
    unknown = [n for n in sys.argv[1:] if n not in NAMES]
    if unknown:
        print("Ukjent bilde: " + ", ".join(unknown) + ". Velg blant: " + ", ".join(NAMES))
        return 2
    which.update(sys.argv[1:])
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)
    qapp = QApplication(sys.argv[:1])
    T.apply(qapp)
    tmp = tempfile.mkdtemp(prefix="millrunner-bilder-")
    try:
        if want("okt", "familie", "rute", "oppsummering"):
            main_window(qapp)
        if want("lop", "barn", "ferdig"):
            run_views()
        if want("overlay"):
            overlay()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("Ferdig: " + OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
