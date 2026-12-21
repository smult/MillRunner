"""Tester redigering i GUI-et (krever skjerm, men viser ikke vinduet)."""
import argparse
import os
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from millrunner import app as appmod
from millrunner.ui import theme
from millrunner.workout import Repeat, Step, Workout

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)


class AppOpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name)]
        for p in self.patches:
            p.start()
        self.app = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.app.workout = Workout("t", [Step("A", "min", 1, 8), Step("B", "min", 2, 10), Step("C", "m", 300, 6)])
        self.app.dirty = False
        self.app.refresh_all()

    def tearDown(self):
        self.app.timer.stop()
        self.app.closing = True
        self.app.close()
        self.app.deleteLater()
        qapp.processEvents()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def select(self, *paths):
        self.app.list.select(list(paths))
        qapp.processEvents()

    def names(self):
        out = []
        for it in self.app.workout.items:
            out.append(it.name if isinstance(it, Step) else (it.count, [s.name for s in it.items]))
        return out

    def test_group_and_count(self):
        self.select((1,), (2,))
        self.app.group()
        self.assertEqual(self.names(), ["A", (2, ["B", "C"])])
        self.assertEqual(self.app.selected_paths(), [(1,)])   # gjentakelsen er markert, så antallet kan endres
        self.app.st_count.setText("3")
        self.assertEqual(self.names(), ["A", (3, ["B", "C"])])
        self.assertEqual(len(self.app.workout.segments()), 1 + 6)
        self.select((1, 0))                                    # også fra et steg inne i gjentakelsen
        self.app.st_count.setText("4")
        self.assertEqual(self.app.workout.items[1].count, 4)
        self.assertTrue(self.app.dirty)

    def test_group_rejects_gaps(self):
        self.select((0,), (2,))
        with mock.patch.object(self.app, "toast") as toast:
            self.app.group()
        toast.assert_called_once()
        self.assertEqual(self.names(), ["A", "B", "C"])

    def test_add_inside_repeat_and_move_out(self):
        self.app.workout.items[1:3] = [Repeat(2, [Step("B", "min", 2, 10), Step("C", "m", 300, 6)])]
        self.app.refresh_all()
        self.select((1, 0))
        self.app.ed_sname.setText("Ny")
        self.app.add_step()
        self.assertEqual(self.names(), ["A", (2, ["Ny", "Ny", "C"])])  # B ble endret til Ny, og en kopi lagt til
        self.select((1, 0))
        self.app.move_step(-1)  # ut av blokka, før den
        self.assertEqual(self.names(), ["A", "Ny", (2, ["Ny", "C"])])
        self.select((2, 1))
        self.app.move_step(1)  # ut av blokka, etter den
        self.assertEqual(self.names(), ["A", "Ny", (2, ["Ny"]), "C"])
        self.select((2, 0))
        self.app.move_step(1)  # siste steg ut: blokka forsvinner
        self.assertEqual(self.names(), ["A", "Ny", "Ny", "C"])
        self.assertEqual(self.app.selected_paths(), [(2,)])

    def test_select_fills_editor(self):
        self.select((2,))
        a = self.app
        self.assertEqual((a.ed_sname.text(), a.ed_len.text(), a.seg_unit.value(), a.st_speed.text()),
                         ("C", "300", "m", "6"))
        self.assertFalse(a.sw_inc.isChecked())
        self.assertFalse(a.dirty)  # å markere et steg skal ikke endre økta

    def test_edit_updates_model(self):
        self.select((1,))
        self.app.ed_len.setText("5:30")
        self.app.st_speed.setText("11,5")
        self.app.sw_inc.setChecked(True)
        self.app.st_inc.setText("2")
        s = self.app.workout.items[1]
        self.assertEqual((s.length, s.speed, s.incline), (5.5, 11.5, 2.0))
        self.app.st_speed.setText("abc")
        self.assertEqual(s.speed, 11.5)
        self.assertTrue(self.app.lbl_err.text())
        self.app.st_speed.bump(1)   # + fra ugyldig tekst: laveste verdi og ett trinn opp
        self.assertEqual(s.speed, 1.0)
        self.assertFalse(self.app.lbl_err.text())

    def test_unit_switch_converts_length(self):
        a = self.app
        self.select((1,))                       # B: 2 min i 10 km/t
        a.ed_len.setText("10")
        a.seg_unit.set_value("m", emit=True)
        s = a.workout.items[1]
        self.assertEqual((a.ed_len.text(), s.unit, s.length), ("1667", "m", 1667))
        self.assertAlmostEqual(s.seconds, 600, delta=0.5)   # varer like lenge som før
        a.seg_unit.set_value("min", emit=True)
        self.assertEqual((a.ed_len.text(), s.unit, s.length), ("10", "min", 10))
        self.select((2,))                       # C: 300 m i 6 km/t = 3 min
        a.seg_unit.set_value("min", emit=True)
        self.assertEqual((a.ed_len.text(), a.workout.items[2].length), ("3", 3))
        a.ed_len.setText("2:30")
        a.seg_unit.set_value("m", emit=True)
        self.assertEqual(a.ed_len.text(), "250")
        a.ed_len.setText("abc")                 # ugyldig lengde: tallet står, feilen vises
        a.seg_unit.set_value("min", emit=True)
        self.assertEqual(a.ed_len.text(), "abc")
        self.assertTrue(a.lbl_err.text())
        self.assertEqual(a.workout.items[2].length, 250)

    def test_stepper_snaps_to_step(self):
        self.select((1,))
        st = self.app.st_speed
        st.setText("10,2")
        st.bump(1)
        self.assertEqual(st.text(), "10,5")
        st.bump(-1)
        st.bump(-1)
        self.assertEqual(st.text(), "9,5")
        self.assertEqual(self.app.workout.items[1].speed, 9.5)

    def test_ungroup_and_delete(self):
        self.app.workout.items[1:3] = [Repeat(2, [Step("B", "min", 2, 10), Step("C", "m", 300, 6)])]
        self.app.refresh_all()
        self.select((1,))
        with mock.patch.object(appmod.dialogs, "ask", return_value="ok"):
            self.app.ungroup()
        self.assertEqual(self.names(), ["A", "B", "C"])
        self.select((0,), (2,))
        self.app.delete()
        self.assertEqual(self.names(), ["B"])

    def test_chart_click_selects_step(self):
        self.app.workout.items[1:3] = [Repeat(2, [Step("B", "min", 2, 10), Step("C", "m", 300, 6)])]
        self.app.refresh_all()
        self.app._chart_clicked(4)   # A, B, C, B, [C]
        self.assertEqual(self.app.selected_paths(), [(1, 1)])
        self.assertEqual(self.app.chart.selected, [False, False, True, False, True])

    def test_save_and_open(self):
        p = os.path.join(self.tmp.name, "x.millrunner.json")
        self.app.path = p
        self.assertTrue(self.app.save())
        self.assertFalse(self.app.dirty)
        self.app.open_file(p)
        self.assertEqual(self.names(), ["A", "B", "C"])

    def test_bad_settings_file_is_tolerated(self):
        with open(appmod.SETTINGS_PATH, "w", encoding="utf-8") as f:
            f.write('{"scale": "stor", "alert": 9999, "position": "midten", "sim_factor": 0}')
        s = self.app._load_settings()
        self.assertEqual((s["scale"], s["alert"], s["position"], s["sim_factor"]), (1.0, 600, "topright", 1))


if __name__ == "__main__":
    unittest.main()
