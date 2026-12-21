"""Tester at hver løper får opp si egen sist brukte rute og økt, og har si egen tegnede rute."""
import json
import os
import unittest
from unittest import mock

from millrunner import app as appmod
from millrunner import route as R
from millrunner.route import Route
from millrunner.workout import Step, Workout
from tests.test_ghost import straight
from tests.test_profiles import AppCase


class OwnRouteTests(AppCase):
    def gpx(self, name: str, meters: float) -> str:
        path = os.path.join(self.tmp.name, f"{name}.gpx")
        route = straight(meters)
        route.name = name
        R.save_gpx(route, path)
        return path

    def drawn(self, name: str, meters: float = 400.0) -> Route:
        route = straight(meters)
        route.name = name
        route.waypoints = [route.points[0][:2], route.points[-1][:2]]
        return route

    def shown(self) -> tuple:
        page = self.app.page_route
        return page.route.name, len(page.route.points) > 1, page.drawn

    def saved(self) -> dict:
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return {p["name"]: p["prefs"].get("last_route") for p in d["profiles"]}

    def test_each_runner_gets_back_the_route_they_used_last(self):
        a = self.app
        page = a.page_route
        far = a.profile
        lang, kort = self.gpx("Langrunden", 3000), self.gpx("Kortrunden", 600)
        self.assertTrue(page.open_file(lang))
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Langrunden", True, False))     # ingen egen ennå: den som vises blir stående
        self.assertTrue(page.open_file(kort))
        a.set_profile(far.id)
        self.assertEqual(self.shown(), ("Langrunden", True, False))
        self.assertEqual(page.stat_dist.value, "3,00 km")
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Kortrunden", True, False))
        self.assertEqual(os.path.normcase(page.path), os.path.normcase(kort))
        self.assertEqual({k: os.path.basename(v) for k, v in self.saved().items()},
                         {far.name: "Langrunden.gpx", "Emma": "Kortrunden.gpx"})

        self.close_app(a)                                       # neste gang programmet starter
        self.app = a = self.new_app()
        self.assertEqual((a.profile.name, self.shown()), ("Emma", ("Kortrunden", True, False)))
        a.set_profile(a.profiles[0].id)
        self.assertEqual(self.shown(), ("Langrunden", True, False))
        self.assertTrue(a.btn_run.isEnabled())

    def test_ghost_and_times_follow_the_route(self):
        a = self.app
        far = a.profile
        self.open_route()
        self.run_route(10.0)
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        a.page_route.open_file(self.gpx("Kortrunden", 400))
        a.set_profile(far.id)
        a.page_route.show_history()
        self.assertEqual(self.shown()[0], "Rett fram")
        self.assertIn("1 løp av denne ruta", a.page_route.lbl_ghost.text())
        a.set_profile(emma.id)
        a.page_route.show_history()
        self.assertEqual(self.shown()[0], "Kortrunden")
        self.assertIn("Ingen tidligere løp", a.page_route.lbl_ghost.text())

    def test_a_cleared_or_lost_route_gives_an_empty_map(self):
        a = self.app
        page = a.page_route
        far = a.profile
        page.open_file(self.gpx("Langrunden", 3000))
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        page.clear()                                            # Emma vil ikke ha noen rute
        a.set_profile(far.id)
        self.assertEqual(self.shown(), ("Langrunden", True, False))
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Ny rute", False, True))
        self.assertEqual(self.saved()["Emma"], "")
        borte = self.gpx("Borte", 500)
        page.open_file(borte)
        a.set_profile(far.id)
        os.remove(borte)
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Ny rute", False, True))
        a.set_profile(far.id)
        self.assertEqual(self.shown(), ("Langrunden", True, False))

    def test_each_runner_has_their_own_drawn_route(self):
        a = self.app
        page = a.page_route
        far = a.profile
        mine = page.autosave
        self.assertIn(far.id, os.path.basename(mine))
        R.save_gpx(self.drawn("Fars tegning"), mine, waypoints=True)
        self.assertTrue(page.open_file(mine, quiet=True))
        self.assertEqual((self.shown(), len(page.vertices)), (("Fars tegning", True, True), 2))

        emma = a.add_profile("Emma")
        a.set_profile(emma.id)                                  # Emma får en egen kopi å tegne videre på
        hers = page.autosave
        self.assertNotEqual(os.path.normcase(hers), os.path.normcase(mine))
        self.assertTrue(os.path.exists(hers))
        self.assertEqual(os.path.normcase(a.settings["last_route"]), os.path.normcase(hers))
        page.ed_name.setText("Emmas tegning")
        page._name_changed()
        self.assertEqual(R.load_gpx(hers).name, "Emmas tegning")
        self.assertEqual(R.load_gpx(mine).name, "Fars tegning")  # fars er urørt

        a.set_profile(far.id)
        self.assertEqual((self.shown(), len(page.vertices)), (("Fars tegning", True, True), 2))
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Emmas tegning", True, True))
        self.assertTrue(a.delete_profile(emma.id))              # tegningen går med løperen
        self.assertFalse(os.path.exists(hers))
        self.assertEqual(self.shown(), ("Fars tegning", True, True))

    def test_a_drawing_without_heights_survives_the_change(self):
        a = self.app
        page = a.page_route
        far = a.profile
        emma = a.add_profile("Emma")
        page._new_drawn()
        page.route = Route("Uten høyder", [(p[0], p[1], None) for p in straight(400).points])
        page.route.waypoints = [page.route.points[0][:2], page.route.points[-1][:2]]
        page.vertices = list(page.route.waypoints)
        page.legs, page.leg_snap = [list(page.route.points)], [False]
        a.set_profile(emma.id)
        a.page_route.open_file(self.gpx("Kortrunden", 400))
        with mock.patch.object(type(page), "_fetch"):  # ingen nett i testene
            a.set_profile(far.id)
        self.assertEqual(self.shown(), ("Uten høyder", True, True))

    def test_the_old_shared_drawing_still_opens(self):
        a = self.app
        page = a.page_route
        old = os.path.join(self.tmp.name, "siste-rute.gpx")     # slik den het før hver løper fikk si
        R.save_gpx(self.drawn("Gammel tegning"), old, waypoints=True)
        self.assertTrue(page.open_file(old, quiet=True))
        self.assertEqual((self.shown(), len(page.vertices)), (("Gammel tegning", True, True), 2))
        page._name_changed()                                    # første endring: lagres som løperens egen
        self.assertEqual(os.path.normcase(a.settings["last_route"]), os.path.normcase(page.autosave))
        self.assertTrue(os.path.exists(page.autosave))
        other = self.gpx("siste-rute-kopi", 300)                # samme navn i en annen mappe er ei vanlig fil
        sub = os.path.join(self.tmp.name, "mine")
        os.makedirs(sub)
        os.replace(other, os.path.join(sub, "siste-rute.gpx"))
        self.assertTrue(page.open_file(os.path.join(sub, "siste-rute.gpx")))
        self.assertFalse(page.drawn)


class OwnWorkoutTests(AppCase):
    def okt(self, name: str, speed: float = 9.0) -> str:
        path = os.path.join(self.tmp.name, f"{name}.millrunner.json")
        Workout(name, [Step("Løp", "min", 5, speed), Step("Rolig", "min", 2, 6.0)]).save(path)
        return path

    def shown(self) -> tuple:
        a = self.app
        return a.workout.name, os.path.basename(a.path) if a.path else None, a.dirty

    def saved(self) -> dict:
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return {p["name"]: os.path.basename(p["prefs"].get("last_file") or "") for p in d["profiles"]}

    def test_each_runner_gets_back_the_workout_they_used_last(self):
        a = self.app
        far = a.profile
        lang, kort = self.okt("Langintervall"), self.okt("Kortintervall", 7.0)
        a.open_file(lang)
        emma = a.add_profile("Emma")
        a.nav.set_current(appmod.PAGE_FAMILY)
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Langintervall", "Langintervall.millrunner.json", False))  # ingen egen ennå
        self.assertEqual(a.nav.current(), appmod.PAGE_FAMILY)
        a.open_file(kort)
        self.assertEqual(a.nav.current(), appmod.PAGE_EDIT)
        a.nav.set_current(appmod.PAGE_ROUTE)
        a.set_profile(far.id)
        self.assertEqual(self.shown(), ("Langintervall", "Langintervall.millrunner.json", False))
        self.assertEqual(a.nav.current(), appmod.PAGE_ROUTE)            # byttet flytter ikke på siden som vises
        self.assertEqual(a.ed_name.text(), "Langintervall")
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Kortintervall", "Kortintervall.millrunner.json", False))
        self.assertEqual(self.saved(), {far.name: "Langintervall.millrunner.json", "Emma": "Kortintervall.millrunner.json"})

        self.close_app(a)                                               # neste gang programmet starter
        self.app = a = self.new_app()
        self.assertEqual((a.profile.name, self.shown()[0]), ("Emma", "Kortintervall"))
        a.set_profile(a.profiles[0].id)
        self.assertEqual(self.shown()[0], "Langintervall")

    def test_unsaved_changes_are_asked_about_first(self):
        a = self.app
        far = a.profile
        lang, kort = self.okt("Langintervall"), self.okt("Kortintervall")
        a.open_file(lang)
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        a.open_file(kort)
        a.workout.name = "Kortintervall, endret"
        a.dirty = True
        with mock.patch.object(appmod.dialogs, "ask", return_value="cancel") as ask:
            self.assertFalse(a.set_profile(far.id))                     # Avbryt: ingenting skjer
        ask.assert_called_once()
        self.assertEqual((a.profile.name, self.shown()), ("Emma", ("Kortintervall, endret", "Kortintervall.millrunner.json", True)))
        jonas = a.add_profile("Jonas")
        with mock.patch.object(appmod.dialogs, "ask") as ask:           # Jonas har ingen egen: økta blir stående
            self.assertTrue(a.set_profile(jonas.id))
        ask.assert_not_called()
        self.assertEqual(self.shown(), ("Kortintervall, endret", "Kortintervall.millrunner.json", True))
        with mock.patch.object(appmod.dialogs, "ask", return_value="discard"):
            self.assertTrue(a.set_profile(far.id))                      # Ikke lagre: fars økt kommer opp
        self.assertEqual(self.shown(), ("Langintervall", "Langintervall.millrunner.json", False))
        self.assertEqual(Workout.load(kort).name, "Kortintervall")

    def test_a_lost_file_leaves_the_workout_that_is_shown(self):
        a = self.app
        far = a.profile
        lang, kort = self.okt("Langintervall"), self.okt("Kortintervall")
        a.open_file(lang)
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        a.open_file(kort)
        a.set_profile(far.id)
        os.remove(kort)
        a.set_profile(emma.id)
        self.assertEqual(self.shown(), ("Langintervall", "Langintervall.millrunner.json", False))
        with open(lang, "w", encoding="utf-8") as f:
            f.write("ikke ei økt")
        a.new_file()
        a.set_profile(far.id)                                           # fila kan ikke leses: ingen feilmelding
        self.assertEqual(self.shown(), ("Ny økt", None, False))
        self.assertEqual(self.toasts, [])


if __name__ == "__main__":
    unittest.main()
