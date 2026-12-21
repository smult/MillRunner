"""Oppstartsbildet (ui/splash.py, start.py, tools/make_splash.py) og oppføringen blant installerte programmer."""
import argparse
import contextlib
import importlib.util
import io
import os
import tempfile
import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from millrunner import installed, start
from millrunner.ui import splash as SP
from tests.test_profiles import AppCase, appmod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
app = QApplication.instance() or QApplication([])


def tool():
    spec = importlib.util.spec_from_file_location("make_splash", os.path.join(ROOT, "tools", "make_splash.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def new_splash(**kw):
    s = SP.create("1.2.3", height=640, **kw)
    s.setAttribute(Qt.WA_DontShowOnScreen)
    return s


class StartTests(unittest.TestCase):
    def test_splash_is_shown_on_a_normal_start(self):
        self.assertTrue(start.wants_splash([]))
        self.assertTrue(start.wants_splash(["--open", "okt.millrunner.json"]))
        self.assertTrue(start.wants_splash(["--simulate", "60"]))

    def test_no_splash_when_the_program_only_does_a_job(self):
        for argv in (["--finish-update", "x.exe", "--old-pid", "5"], ["--selftest", "fil"], ["--selftest=fil"],
                     ["--autostart"], ["--no-splash"], ["--help"]):
            self.assertFalse(start.wants_splash(argv), argv)

    def test_the_parser_knows_no_splash_and_takes_no_abbreviations(self):
        self.assertTrue(appmod.parser().parse_args(["--no-splash"]).no_splash)
        self.assertFalse(appmod.parser().parse_args([]).no_splash)
        # «--finish» må ikke bli til --finish-update bak ryggen på start.py, som da ville vist bildet
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            appmod.parser().parse_args(["--finish", "x.exe"])


class AssetTests(unittest.TestCase):
    def test_images_are_in_place_with_the_expected_size(self):
        image = QImage(os.path.join(SP.assets_dir(), SP.IMAGE))
        runner = QImage(os.path.join(SP.assets_dir(), SP.RUNNER))
        self.assertEqual((image.width(), image.height()), (SP.OUT_W, round(SP.SRC_H * SP.OUT_W / SP.SRC_W)))
        self.assertTrue(runner.hasAlphaChannel())
        self.assertGreater(runner.width(), runner.height())

    def test_measures_are_inside_the_picture(self):
        for x0, y0, x1, y1 in (SP.ERASE, SP.RUNNER_SRC, SP.TRACK, SP.FILL):
            self.assertTrue(0 <= x0 < x1 <= SP.SRC_W and 0 <= y0 < y1 <= SP.SRC_H)
        # linja og løperen tegnes der de påmalte ble fjernet
        for inner in (SP.TRACK, SP.FILL, SP.RUNNER_SRC):
            self.assertTrue(SP.ERASE[0] <= inner[0] and inner[2] <= SP.ERASE[2])
            self.assertTrue(SP.ERASE[1] <= inner[1] and inner[3] <= SP.ERASE[3])
        self.assertTrue(SP.ERASE[1] < SP.TEXT_Y < SP.ERASE[3])

    def test_missing_images_give_no_splash(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(SP.create("1.0", folder=tmp))


class SplashTests(unittest.TestCase):
    def test_progress_never_goes_backwards_and_is_clamped(self):
        s = new_splash()
        s.set(0.4, "Laster")
        s.set(0.2)
        self.assertEqual((s.target, s.shown, s.text), (0.4, 0.4, "Laster"))
        s.set(7, "Ferdig")
        self.assertEqual((s.target, s.text), (1.0, "Ferdig"))
        s.set(-1)
        self.assertEqual(s.target, 1.0)

    def test_bar_grows_with_progress_and_stays_inside_the_track(self):
        s = new_splash()
        scale = s.width() / SP.SRC_W
        track, fill = s.bar()
        self.assertEqual(fill.width(), 0)
        widths = []
        for f in (0.05, 0.3, 0.6, 1.0):
            s.set(f)
            track, fill = s.bar()
            widths.append(fill.width())
            self.assertTrue(track.left() < fill.left() and fill.right() < track.right())
            self.assertTrue(track.top() < fill.top() and fill.bottom() < track.bottom())
        self.assertEqual(widths, sorted(widths))
        self.assertAlmostEqual(fill.right(), SP.FILL[2] * scale, places=3)

    def test_keeps_the_proportions_of_the_picture(self):
        s = new_splash()
        self.assertEqual(s.height(), 640)
        self.assertEqual(s.width(), round(640 * SP.SRC_W / SP.SRC_H))

    def test_paints_a_longer_bar_when_further(self):
        def lit(s):     # antall lyse piksler i høyre halvdel av linja
            img = s.grab().toImage()
            _track, _fill = s.bar()
            ratio = img.width() / s.width()
            y = round((SP.FILL[1] + SP.FILL[3]) / 2 * s.width() / SP.SRC_W * ratio)
            xs = range(round(img.width() * 0.5), round(SP.FILL[2] * s.width() / SP.SRC_W * ratio))
            return sum(1 for x in xs if img.pixelColor(x, y).green() > 120)
        s = new_splash()
        s.set(0.3)
        few = lit(s)
        s.set(0.95)
        self.assertEqual(few, 0)
        self.assertGreater(lit(s), 20)

    def test_finish_runs_to_the_end_then_shows_the_window_once(self):
        s = new_splash(min_time=0)
        s.show()
        s.set(0.5)
        calls = []
        s.finish(lambda: calls.append(s.shown))
        end = time.monotonic() + 5
        while not s.finished and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        self.assertTrue(s.finished)
        self.assertEqual(calls, [1.0])      # vinduet kommer først når linja er helt framme
        self.assertFalse(s.isVisible())

    def test_finish_waits_for_the_minimum_time(self):
        s = new_splash(min_time=0.4)
        s.show()
        calls = []
        s.finish(lambda: calls.append(time.monotonic() - s.started))
        end = time.monotonic() + 5
        while not s.finished and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        self.assertEqual(len(calls), 1)
        self.assertGreaterEqual(calls[0], 0.4)

    def test_finish_without_being_shown_calls_back_at_once(self):
        s = new_splash()
        calls = []
        s.finish(lambda: calls.append(1))
        self.assertEqual(calls, [1])
        self.assertTrue(s.finished)

    def test_center_puts_the_window_on_the_same_screen(self):
        s = new_splash()
        w = QWidget()
        w.resize(400, 300)
        s.center(w)
        area = s.home.availableGeometry()
        self.assertTrue(area.contains(w.geometry().center()))
        self.assertAlmostEqual(w.geometry().center().x(), area.center().x(), delta=2)


class AppProgressTests(AppCase):
    def new_app(self):
        self.steps = []
        a = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False),
                       lambda fraction, text=None: self.steps.append((fraction, text)))
        self.toasts = []
        return a

    def tearDown(self):
        self.app.timer.stop()
        self.app.closing = True
        self.app.close()
        self.app.deleteLater()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_the_window_reports_real_progress_while_it_is_built(self):
        fractions = [f for f, _t in self.steps]
        self.assertGreaterEqual(len(fractions), 6)
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(0.4 < fractions[0] and fractions[-1] < 1.0)     # resten tar start.py og avslutningen seg av
        texts = [t for _f, t in self.steps if t]
        self.assertIn("Bygger vinduet …", texts)
        self.assertIn("Åpner økta …", texts)

    def test_the_window_can_still_be_built_without_a_splash(self):
        a = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        a.timer.stop()
        a.closing = True
        a.close()
        a.deleteLater()


class ToolTests(unittest.TestCase):
    def test_erase_fills_the_field_with_the_surrounding_background(self):
        mk = tool()
        w, h, stride = 120, 80, 360
        buf = bytearray(bytes((14, 24, 40)) * (w * h))
        for y in range(30, 50):                     # en lys «linje» midt i feltet
            for x in range(35, 85):
                buf[y * stride + 3 * x: y * stride + 3 * x + 3] = bytes((90, 250, 220))
        mk.erase(buf, stride, (25, 20, 95, 60))
        for y in range(h):
            for x in range(w):
                px = buf[y * stride + 3 * x: y * stride + 3 * x + 3]
                for got, want in zip(px, (14, 24, 40)):
                    self.assertLessEqual(abs(got - want), 3, (x, y))

    def test_erase_follows_a_gradient_in_the_background(self):
        mk = tool()
        w, h, stride = 100, 80, 300
        buf = bytearray(w * h * 3)
        for y in range(h):
            for x in range(w):
                buf[y * stride + 3 * x: y * stride + 3 * x + 3] = bytes((x // 2, y, 50))
        want = bytes(buf)
        for y in range(36, 44):                     # godt innenfor kanten, der originalen får skinne gjennom
            for x in range(36, 64):
                buf[y * stride + 3 * x: y * stride + 3 * x + 3] = bytes((255, 255, 255))
        mk.erase(buf, stride, (22, 22, 78, 58))
        worst = max(abs(a - b) for a, b in zip(buf, want))
        self.assertLessEqual(worst, 6)

    def test_sprite_is_transparent_where_the_background_was(self):
        mk = tool()
        w, h, stride = 60, 40, 180
        buf = bytearray(bytes((14, 24, 40)) * (w * h))
        for y in range(15, 25):
            for x in range(20, 40):
                buf[y * stride + 3 * x: y * stride + 3 * x + 3] = bytes((60, 230, 210))
        img = mk.sprite(buf, stride, (10, 5, 50, 35))
        self.assertEqual((img.width(), img.height()), (40, 30))
        self.assertEqual(img.pixelColor(0, 0).alpha(), 0)
        inside = img.pixelColor(20, 15)
        self.assertEqual(inside.alpha(), 255)
        self.assertGreater(inside.green(), 200)


class FakeRegistry:
    def __init__(self, **values):
        self.values = dict(values)
        self.writes = []

    def read(self, name):
        return self.values.get(name)

    def write(self, name, value):
        self.writes.append((name, value))
        self.values[name] = value


class InstalledTests(unittest.TestCase):
    EXE = r"C:\Users\test\AppData\Local\Programs\MillRunner\MillRunner.exe"
    HOME = "C:\\Users\\test\\AppData\\Local\\Programs\\MillRunner\\"       # Inno Setup skriver med skråstrek til slutt

    def test_version_is_corrected_after_the_program_has_updated_itself(self):
        reg = FakeRegistry(InstallLocation=self.HOME, DisplayVersion="2.15.0")
        self.assertTrue(installed.sync_version(self.EXE, "2.16.0", reg))
        self.assertEqual(reg.writes, [("DisplayVersion", "2.16.0")])

    def test_the_numbers_the_setup_wrote_follow_the_version(self):
        reg = FakeRegistry(InstallLocation=self.HOME, DisplayVersion="2.15.0", MajorVersion="2", MinorVersion="15",
                           VersionMajor="2", VersionMinor="15")
        self.assertTrue(installed.sync_version(self.EXE, "3.1.4", reg))
        self.assertEqual(reg.values["DisplayVersion"], "3.1.4")
        self.assertEqual([reg.values[n] for n in ("MajorVersion", "VersionMajor", "MinorVersion", "VersionMinor")],
                         [3, 3, 1, 1])

    def test_nothing_is_written_when_the_version_is_right(self):
        reg = FakeRegistry(InstallLocation=self.HOME, DisplayVersion="2.15.0")
        self.assertFalse(installed.sync_version(self.EXE, "2.15.0", reg))
        self.assertEqual(reg.writes, [])

    def test_another_copy_of_the_program_does_not_touch_the_entry(self):
        reg = FakeRegistry(InstallLocation=self.HOME, DisplayVersion="2.15.0")
        self.assertFalse(installed.sync_version(r"D:\Nedlastinger\MillRunner\MillRunner.exe", "2.16.0", reg))
        self.assertEqual(reg.writes, [])

    def test_not_installed_means_nothing_to_do(self):
        reg = FakeRegistry()
        self.assertFalse(installed.sync_version(self.EXE, "2.16.0", reg))
        self.assertEqual(reg.writes, [])

    def test_folder_is_compared_without_regard_to_case(self):
        reg = FakeRegistry(InstallLocation=self.HOME.upper(), DisplayVersion="2.15.0")
        self.assertTrue(installed.sync_version(self.EXE, "2.16.0", reg))

    def test_a_registry_that_refuses_is_not_a_problem(self):
        class Locked(FakeRegistry):
            def write(self, name, value):
                raise PermissionError("nei")
        reg = Locked(InstallLocation=self.HOME, DisplayVersion="2.15.0")
        self.assertFalse(installed.sync_version(self.EXE, "2.16.0", reg))

    def test_app_id_is_the_one_in_the_setup_script(self):
        with open(os.path.join(ROOT, "installer", "MillRunner.iss"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("AppId={" + installed.APP_ID, text)


if __name__ == "__main__":
    unittest.main()
