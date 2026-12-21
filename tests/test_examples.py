"""Eksemplene som følger med: intervalløktene, løypene til kjente løp, og velgeren i programmet."""
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from PySide6.QtWidgets import QWidget

from millrunner import examples as EX
from millrunner import route as R
from millrunner.ui.pickdialog import PickDialog, Row
from millrunner.workout import Repeat, Workout
from tests.test_ghost import qapp
from tests.test_profiles import AppCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "eksempler")
app = qapp


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


WORKOUT = ('{"name": "%s", "items": [{"type": "step", "name": "Løp", "unit": "min", "length": 10, "speed": 9, '
           '"incline": null}]}')
GPX = ('<gpx><trk><name>%s</name><trkseg><trkpt lat="60.0" lon="10.0"><ele>5</ele></trkpt>'
       '<trkpt lat="60.01" lon="10.0"><ele>9</ele></trkpt></trkseg></trk></gpx>')


class WorkoutFileTests(unittest.TestCase):
    def setUp(self):
        self.found = EX.workouts(FOLDER)

    def test_every_workout_is_listed_once_and_described(self):
        with open(os.path.join(FOLDER, EX.WORKOUTS), encoding="utf-8") as f:
            listed = [row["file"] for row in json.load(f)]
        on_disk = sorted(n for n in os.listdir(FOLDER) if n.endswith(".millrunner.json"))
        self.assertEqual(sorted(listed), on_disk)
        self.assertEqual(len(set(listed)), len(listed))
        self.assertEqual([os.path.basename(e.path) for e in self.found], listed)    # vises i lista sin rekkefølge
        self.assertGreaterEqual(len(self.found), 15)
        for e in self.found:
            self.assertTrue(20 <= len(e.description) <= 110, e.name)
            self.assertTrue(e.description.endswith("."), e.name)
        names = [e.name for e in self.found]
        self.assertEqual(len(set(names)), len(names))

    def test_the_workouts_are_sensible_to_run(self):
        for e in self.found:
            w = Workout.load(e.path)
            self.assertTrue(15 * 60 <= e.seconds <= 75 * 60, e.name)
            self.assertTrue(2000 <= e.meters <= 12000, e.name)
            steps = [s for it in w.items for s in (it.items if isinstance(it, Repeat) else [it])]
            for s in steps:
                self.assertTrue(s.name, e.name)
                self.assertTrue(4.5 <= s.speed <= 15, (e.name, s.name))
                self.assertTrue(s.incline is None or 0 <= s.incline <= 8, (e.name, s.name))
                self.assertGreaterEqual(s.seconds, 15, (e.name, s.name))
            first = steps[0]
            self.assertLessEqual(first.speed, 8.5, e.name)                       # alle begynner rolig
            self.assertGreaterEqual(first.seconds, 5 * 60, e.name)

    def test_the_default_workout_is_still_there(self):
        self.assertIn("3x8min.millrunner.json", [os.path.basename(e.path) for e in self.found])


class WorkoutListTests(unittest.TestCase):
    def test_order_follows_the_list_and_the_rest_come_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in ("a", "b", "c", "d"):
                write(os.path.join(tmp, f"{n}.millrunner.json"), WORKOUT % n.upper())
            write(os.path.join(tmp, EX.WORKOUTS), json.dumps([{"file": "c.millrunner.json", "description": "Først."},
                                                              {"file": "A.millrunner.json", "description": "Så."},
                                                              {"file": "finnes-ikke.millrunner.json"}]))
            found = EX.workouts(tmp)
        self.assertEqual([(e.name, e.description) for e in found], [("C", "Først."), ("A", "Så."), ("B", ""), ("D", "")])
        self.assertEqual((found[0].seconds, round(found[0].meters)), (600, 1500))

    def test_files_that_are_not_workouts_are_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(os.path.join(tmp, "ok.millrunner.json"), WORKOUT % "Ok")
            write(os.path.join(tmp, "odelagt.millrunner.json"), "{ikke json")
            write(os.path.join(tmp, "feil.millrunner.json"), '{"name": "x", "items": [{"type": "step"}]}')
            write(os.path.join(tmp, "notat.txt"), "hei")
            write(os.path.join(tmp, EX.WORKOUTS), "ikke json")
            os.makedirs(os.path.join(tmp, "mappe.millrunner.json"))
            self.assertEqual([e.name for e in EX.workouts(tmp)], ["Ok"])
        self.assertEqual(EX.workouts(os.path.join(tmp, "borte")), [])


class RaceFileTests(unittest.TestCase):
    LENGTH = {"Maraton": (41.6, 43.0), "Halvmaraton": (20.8, 21.6), "10 km": (9.9, 10.4)}

    def setUp(self):
        self.found = EX.races(FOLDER)

    def test_the_races_asked_for_are_there(self):
        names = [r.name for r in self.found]
        self.assertGreaterEqual(len(names), 8)
        self.assertEqual(len(set(names)), len(names))
        for wanted in ("Oslo Maraton 2026", "Oslo Maraton 2026 – halvmaraton", "Stockholm Marathon 2026",
                       "Göteborgsvarvet 2026"):
            self.assertIn(wanted, names)
        on_disk = sorted(n for n in os.listdir(os.path.join(FOLDER, EX.ROUTES)) if n.endswith(".gpx"))
        self.assertEqual(sorted(os.path.basename(r.path) for r in self.found), on_disk)

    def test_every_course_opens_with_heights_and_the_stated_length(self):
        for race in self.found:
            route = R.load_gpx(race.path)
            self.assertEqual(route.name, race.name)
            self.assertTrue(route.has_elevation, race.name)
            self.assertLessEqual(len(route.points), 1500, race.name)       # programmet trenger ikke tynne den
            self.assertLess(os.path.getsize(race.path), 150_000, race.name)
            stats = route.stats()
            self.assertAlmostEqual(stats.meters / 1000, race.km, delta=0.02, msg=race.name)
            self.assertAlmostEqual(stats.ascent, race.ascent, delta=2, msg=race.name)
            lo, hi = self.LENGTH[race.kind]
            self.assertTrue(lo <= race.km <= hi, (race.name, race.km))
            self.assertLess(stats.steepest, 10, race.name)                 # ingen sprang i høydene
            gaps = [R.haversine(a, b) for a, b in zip(route.points, route.points[1:])]
            self.assertLess(max(gaps), 60, race.name)                      # ingen hull i løypa

    def test_every_file_says_where_the_course_comes_from(self):
        for race in self.found:
            self.assertTrue(race.source and race.url.startswith("https://"), race.name)
            root = ET.parse(race.path).getroot()
            tags = {el.tag.rsplit("}", 1)[-1] for el in root.iter()}
            self.assertEqual(root.get("creator"), "MillRunner")
            self.assertTrue({"metadata", "desc", "link"} <= tags, race.name)
            self.assertFalse(tags & {"time", "author", "email", "extensions"}, race.name)   # bare selve løypa


class RaceListTests(unittest.TestCase):
    def test_only_courses_that_exist_inside_the_folder_are_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(os.path.join(tmp, "ruter", "a.gpx"), GPX % "A")
            write(os.path.join(tmp, "hemmelig.gpx"), GPX % "Utenfor")
            write(os.path.join(tmp, "ruter", EX.INDEX), json.dumps([
                {"file": "a.gpx", "name": "A-løpet", "kind": "Maraton", "place": "Sted", "country": "Land",
                 "km": 42.2, "ascent": 120, "source": "Kilde", "url": "https://example.org/"},
                {"file": "borte.gpx", "name": "Borte", "km": 10},
                {"file": "../hemmelig.gpx", "name": "Utenfor", "km": 1},
                {"file": "a.gpx", "name": "Uten lengde"},
                {"file": "a.txt", "name": "Feil type", "km": 1},
                "tull"]))
            found = EX.races(tmp)
            self.assertEqual([(r.name, r.kind, r.km, r.ascent) for r in found], [("A-løpet", "Maraton", 42.2, 120.0)])
            self.assertEqual(found[0].path, os.path.join(tmp, "ruter", "a.gpx"))

    def test_a_missing_or_broken_list_gives_no_courses(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(EX.races(tmp), [])
            write(os.path.join(tmp, "ruter", EX.INDEX), "{ikke json")
            self.assertEqual(EX.races(tmp), [])
            write(os.path.join(tmp, "ruter", EX.INDEX), '{"file": "a.gpx"}')
            self.assertEqual(EX.races(tmp), [])

    def test_keep_copies_the_course_and_replaces_an_older_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "ruter", "a.gpx")
            write(src, GPX % "Ny")
            race = EX.Race(src, "A", "Maraton", "", "", 42.2, 0, "", "")
            dest = os.path.join(tmp, "mine", "kjente-lop")
            write(os.path.join(dest, "a.gpx"), GPX % "Gammel")
            path = EX.keep(race, dest)
            self.assertEqual(path, os.path.join(dest, "a.gpx"))
            self.assertEqual(R.load_gpx(path).name, "Ny")


class PickDialogTests(unittest.TestCase):
    def test_pick_returns_the_chosen_row(self):
        parent = QWidget()
        dlg = PickDialog(parent, "Tittel", "Forklaring", [Row("En", "første", "1 km", payload="a"),
                                                          Row("To", "andre", "2 km", "halv", payload="b")])
        self.assertEqual((dlg.list.count(), dlg.list.currentRow(), dlg.picked), (2, 0, None))
        dlg.list.setCurrentRow(1)
        dlg._pick()
        self.assertEqual(dlg.picked, "b")
        dlg.grab()                      # radene lar seg tegne

    def test_an_empty_list_cannot_be_picked_from(self):
        parent = QWidget()
        dlg = PickDialog(parent, "Tittel", "", [])
        self.assertFalse(dlg.btn_pick.isEnabled())
        dlg._pick()
        self.assertIsNone(dlg.picked)


class AppExampleTests(AppCase):
    def tearDown(self):
        self.close_app(self.app)
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_an_example_workout_opens_as_an_unsaved_copy(self):
        a = self.app
        a.settings["last_file"] = "min-egen.millrunner.json"
        with mock.patch.object(PickDialog, "exec", lambda dlg: dlg._pick()):
            a.example_dialog()
        first = EX.workouts(FOLDER)[0]
        self.assertEqual(a.workout.name, first.name)
        self.assertEqual((a.path, a.dirty), (None, False))                  # Lagre vil spørre hvor den skal ligge
        self.assertEqual(a.settings["last_file"], "min-egen.millrunner.json")
        self.assertEqual(a.ed_name.text(), first.name)

    def test_closing_the_dialog_changes_nothing(self):
        a = self.app
        before = a.workout.name
        with mock.patch.object(PickDialog, "exec", lambda dlg: None):
            a.example_dialog()
            a.page_route.race_dialog()
        self.assertEqual(a.workout.name, before)
        self.assertEqual(len(a.page_route.route.points), 0)

    def test_a_known_race_opens_from_a_copy_in_the_users_own_folder(self):
        a, page = self.app, self.app.page_route
        a.settings["route_dir"] = "D:\\mine-ruter"
        with mock.patch.object(PickDialog, "exec", lambda dlg: dlg._pick()):
            page.race_dialog()
        first = EX.races(FOLDER)[0]
        self.assertEqual(page.route.name, first.name)
        self.assertTrue(page.route.has_elevation)
        self.assertAlmostEqual(page.route.meters / 1000, first.km, delta=0.02)     # like lang som i lista
        copy = os.path.join(page.race_dir, os.path.basename(first.path))
        self.assertEqual((page.path, a.settings["last_route"]), (copy, copy))
        self.assertTrue(os.path.exists(copy))
        self.assertFalse(page.drawn)
        self.assertEqual(a.settings["route_dir"], "D:\\mine-ruter")         # mappa for egne GPX-filer er urørt
        self.assertIn((f"Åpnet «{first.name}»", "ok"), self.toasts)
        self.assertTrue(page.plan())                                        # mølla får en plan med stigninger


if __name__ == "__main__":
    unittest.main()
