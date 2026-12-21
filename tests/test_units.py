"""Tester visning og innskriving av fart som km/t eller min/km."""
import argparse
import os
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from millrunner import app as appmod
from millrunner import units as U
from millrunner.engine import State
from millrunner.overlay import build
from millrunner.ui import theme
from millrunner.workout import Segment, Step, Workout

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)


class PureTests(unittest.TestCase):
    def tearDown(self):
        U.set_mode(U.KMH)

    def test_kmh(self):
        self.assertEqual(U.text(8), "8 km/t")
        self.assertEqual(U.text(8, True), "8,0 km/t")
        self.assertEqual(U.fmt(10.5), "10,5")
        self.assertEqual(U.parse("10,5"), 10.5)
        self.assertEqual(U.other_text(8), "7:30 min/km")

    def test_pace(self):
        U.set_mode(U.PACE)
        self.assertEqual(U.text(8), "7:30 min/km")
        self.assertEqual(U.text(12, True), "5:00 min/km")
        self.assertEqual(U.other_text(12), "12 km/t")
        self.assertEqual(U.parse("7:30"), 8.0)
        self.assertEqual(U.parse("7,5"), 8.0)
        self.assertEqual(U.parse("5:00 min/km"), 12.0)
        self.assertEqual(U.fmt(0), "–")
        for bad in ("", "abc", "0", "-5"):
            with self.assertRaises(ValueError):
                U.parse(bad)

    def test_every_pace_survives_a_round_trip(self):
        U.set_mode(U.PACE)
        for secs in range(150, 3601):                    # 2:30 til 60:00 min/km
            txt = f"{secs // 60}:{secs % 60:02d}"
            self.assertEqual(U.fmt(U.parse(txt)), txt)

    def test_steps(self):
        self.assertEqual(U.pace_text(U.bump_pace(8.0, 1, 0.5, 25)), "7:35")     # + gir større tall (roligere)
        self.assertEqual(U.pace_text(U.bump_pace(8.0, -1, 0.5, 25)), "7:25")
        self.assertEqual(U.pace_text(U.bump_pace(3600 / 452, 1, 0.5, 25)), "7:35")   # 7:32 -> nærmeste hele trinn
        self.assertEqual(U.pace_text(U.bump_pace(25.0, -1, 0.5, 25)), "2:24")   # stopper på raskeste tillatte

    def test_overlay_follows_unit(self):
        segs = [Segment("Rolig", "min", 5, 8.0, None), Segment("Drag", "min", 2, 12.0, None)]
        s = State(segs=segs, phase="running", idx=0, seg_left=10, seg_elapsed=290)
        text = " | ".join(t for row in build(s, 20).rows for t, _, _ in row)
        self.assertIn("12,0 km/t", text)
        U.set_mode(U.PACE)
        text = " | ".join(t for row in build(s, 20).rows for t, _, _ in row)
        self.assertIn("5:00 min/km", text)
        self.assertIn("nå 7:30 min/km", text)
        self.assertNotIn("km/t", text)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name)]
        for p in self.patches:
            p.start()
        self.app = self.new_app()
        self.app.workout = Workout("t", [Step("A", "min", 10, 8), Step("B", "min", 2, 12)])
        self.app.dirty = False
        self.app.refresh_all([(0,)])
        qapp.processEvents()

    def new_app(self):
        return appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))

    def close(self, app):
        app.timer.stop()
        app.closing = True
        app.close()
        app.deleteLater()
        qapp.processEvents()

    def tearDown(self):
        self.close(self.app)
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()
        U.set_mode(U.KMH)

    def test_switching_converts_fields_but_not_the_workout(self):
        a = self.app
        self.assertEqual(a.st_speed.text(), "8")
        a.set_speed_unit(U.PACE)
        self.assertEqual(a.st_speed.text(), "7:30")
        self.assertEqual(a.btn_unit.text(), "min/km")
        self.assertEqual(a.page_route.st_speed.text(), "7:30")
        self.assertEqual(a.page_route.btn_unit.text(), "min/km")
        self.assertEqual(a.page_settings.seg_unit.value(), U.PACE)
        self.assertEqual([s.speed for s in a.workout.items], [8, 12])
        self.assertFalse(a.dirty)
        self.assertIn("8 km/t", a.lbl_info.text())            # den andre enheten vises som hjelp
        a.btn_unit.click()                                    # knappen ved feltet bytter tilbake
        self.assertEqual(a.st_speed.text(), "8")
        self.assertIn("7:30 min/km", a.lbl_info.text())

    def test_typing_pace_changes_the_step(self):
        a = self.app
        a.set_speed_unit(U.PACE)
        a.st_speed.setText("6:00")
        self.assertEqual(a.workout.items[0].speed, 10.0)
        a.st_speed.bump(1)
        self.assertEqual(a.st_speed.text(), "6:05")
        self.assertAlmostEqual(a.workout.items[0].speed, 3600 / 365, places=3)
        a.st_speed.setText("1:00")                            # 60 km/t: utenfor
        self.assertIn("Tempoet må være mellom 2:24 og 120:00 min/km", a.lbl_err.text())
        self.assertAlmostEqual(a.workout.items[0].speed, 3600 / 365, places=3)

    def test_min_and_metres_still_convert_in_pace_mode(self):
        a = self.app
        a.set_speed_unit(U.PACE)                              # A: 10 min i 7:30 min/km = 1333 m
        a.seg_unit.set_value("m", emit=True)
        self.assertEqual(a.ed_len.text(), "1333")

    def test_route_speed_in_pace(self):
        a = self.app
        a.set_speed_unit(U.PACE)
        a.page_route.st_speed.setText("5:00")
        self.assertEqual(a.page_route.speed(), 12.0)
        self.assertEqual(a.settings["route_speed"], 12.0)     # lagres alltid som km/t

    def test_choice_is_remembered(self):
        self.app.page_settings.seg_unit.set_value(U.PACE, emit=True)
        self.assertEqual(self.app.settings["speed_unit"], U.PACE)
        U.set_mode(U.KMH)
        other = self.new_app()
        try:
            self.assertTrue(U.is_pace())
            self.assertEqual(other.btn_unit.text(), "min/km")
            self.assertEqual(other.st_speed.text(), "7:30")
        finally:
            self.close(other)


if __name__ == "__main__":
    unittest.main()
