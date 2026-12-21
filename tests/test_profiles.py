"""Tester løperne: hver sin logg, hver sine rekorder og ghoster, og byttet mellom dem."""
import argparse
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt

from millrunner import app as appmod
from millrunner import ghost as G
from millrunner import profiles as P
from millrunner import route as R
from millrunner.hotkey import GlobalHotkey
from millrunner.ui import runview
from millrunner.ui.mapview import Tiles
from millrunner.ui.profiledialog import EditProfile, ProfileDialog
from millrunner.ui.summary import SummaryDialog
from millrunner.workout import Segment, Step, Workout
from tests.test_ghost import even, qapp, straight


def entry(meters: float, seconds: float, key: str = "okt-a", start: float = 1000.0, complete: bool = True,
          sim: bool = False) -> P.Entry:
    return P.Entry(start, P.WORKOUT, "Økt", key, seconds, meters, complete, sim)


class ProfileTests(unittest.TestCase):
    def test_always_at_least_one_runner(self):
        for data in (None, [], "tull", [{"name": "Uten id"}], [{"id": "../x", "name": "Slem"}], [3]):
            got = P.load(data)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].name, "Løper 1")
            self.assertTrue(got[0].id.isalnum())

    def test_load_cleans_what_it_reads(self):
        data = [{"id": "l1", "name": "  Emma   Sofie med et veldig langt navn ", "color": "#123456", "avatar": "X",
                 "prefs": {"route_speed": 7, "address": "skal ikke med"}},
                {"id": "l1", "name": "Samme id"}, {"id": "l2", "name": ""},
                {"id": "l3", "name": "Far", "color": P.COLORS[3], "avatar": "", "prefs": "tull"}]
        got = P.load(data)
        self.assertEqual([p.id for p in got], ["l1", "l3"])
        self.assertEqual(got[0].name, "Emma Sofie med et")
        self.assertLessEqual(len(got[0].name), P.MAX_NAME)
        self.assertEqual((got[0].color, got[0].avatar, got[0].prefs), (P.COLORS[0], P.AVATARS[0], {"route_speed": 7}))
        self.assertEqual((got[1].color, got[1].avatar, got[1].prefs, got[1].initial), (P.COLORS[3], "", {}, "F"))
        self.assertEqual(P.load([p.to_json() for p in got]), got)
        many = [{"id": f"l{n}", "name": f"L{n}"} for n in range(30)]
        self.assertEqual(len(P.load(many)), P.MAX_PROFILES)

    def test_new_runner_gets_a_free_color_and_figure(self):
        people = []
        for name in ("Mor", "Far", "Emma", ""):
            people.append(P.make(name, people))
        self.assertEqual(len({p.id for p in people}), 4)
        self.assertEqual(len({p.color for p in people}), 4)
        self.assertEqual(len({p.avatar for p in people}), 4)
        self.assertEqual(people[3].name, "Løper 4")

    def test_old_runs_move_to_the_first_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(P.migrate(os.path.join(tmp, "finnes-ikke"), "l1"), 0)
            for name in ("rute-1.json", "rute-2.json", "annet.txt", "l9.logg.json"):
                with open(os.path.join(tmp, name), "w") as f:
                    f.write("{}")
            os.makedirs(os.path.join(tmp, "rute-mappe.json"))
            self.assertEqual(P.migrate(tmp, "l1"), 2)
            self.assertEqual(sorted(os.listdir(os.path.join(tmp, "l1"))), ["rute-1.json", "rute-2.json"])
            self.assertEqual(sorted(os.listdir(tmp)), ["annet.txt", "l1", "l9.logg.json", "rute-mappe.json"])
            self.assertEqual(P.migrate(tmp, "l1"), 0)
            P.remove_data(tmp, "l9")
            P.remove_data(tmp, "l1")
            self.assertEqual(sorted(os.listdir(tmp)), ["annet.txt", "rute-mappe.json"])


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "lop", "l1.logg.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_steps_at_other_speeds_are_the_same_workout(self):
        slow = [Segment("A", "min", 2, 8.0, None), Segment("B", "min", 1, 12.0, 2.0)]
        fast = [Segment("Varm", "min", 2, 9.0, 1.0), Segment("Drag", "min", 1, 14.0, None)]
        longer = [Segment("A", "min", 2, 8.0, None), Segment("B", "min", 1.5, 12.0, None)]
        self.assertEqual(P.workout_key(slow), P.workout_key(fast))
        self.assertNotEqual(P.workout_key(slow)[0], P.workout_key(longer)[0])
        self.assertEqual(P.workout_key(slow)[1], "min")
        self.assertEqual(P.workout_key([Segment("A", "m", 400, 12, None)])[1], "m")
        self.assertEqual(P.workout_key(slow + [Segment("A", "m", 400, 12, None)])[1], "mix")
        self.assertEqual(P.route_key(os.path.join("x", "rute-20261220-101500.json")), "rute-rute-20261220-101500")

    def test_add_tells_which_record_was_beaten(self):
        j = P.Journal(self.path)
        self.assertIsNone(j.add(entry(3000, 1200)))                 # det første slår ingen
        self.assertIsNone(j.add(entry(2900, 1200, start=2000)))     # dårligere
        self.assertIsNone(j.add(entry(3500, 1200, start=3000, complete=False)))     # ikke fullført
        self.assertIsNone(j.add(entry(9000, 1200, key="okt-b", start=3500)))        # en annen økt
        old = j.add(entry(3100, 1200, start=4000))
        self.assertEqual(old.meters, 3000)
        self.assertEqual(j.best("okt-a").meters, 3100)
        self.assertEqual(j.count("okt-a"), 4)
        self.assertIsNone(j.best("okt-finnes-ikke"))
        self.assertEqual(j.totals(), (5, 21500, 6000))

    def test_test_mode_runs_only_count_in_test_mode(self):
        j = P.Journal(self.path)
        j.add(entry(4000, 1200, sim=True))
        j.add(entry(3000, 1200, start=2000))
        self.assertEqual(j.best("okt-a").meters, 3000)
        self.assertEqual(j.best("okt-a", sim=True).meters, 4000)
        self.assertEqual(j.totals()[0], 1)
        self.assertEqual(j.totals(sim=True)[0], 2)
        self.assertEqual(j.add(entry(3200, 1200, start=3000)).meters, 3000)        # ekte løp slår ekte rekord
        self.assertIsNone(j.add(entry(3500, 1200, start=4000, sim=True)))           # i testmodus gjelder 4000

    def test_survives_restart_and_broken_files(self):
        j = P.Journal(self.path)
        j.add(entry(3000, 1200))
        j.add(entry(1000.26, 300.04, key="okt-b", complete=False, sim=True))
        j.save()
        again = P.Journal(self.path)
        self.assertEqual(again.entries, [entry(3000, 1200), entry(1000.3, 300.0, key="okt-b", complete=False, sim=True)])
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"entries": [{"start": 1}, again.entries[0].to_json(), "tull"]}, f)
        self.assertEqual(len(P.Journal(self.path).entries), 1)
        for junk in ("", "[]", "{"):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(junk)
            self.assertEqual(P.Journal(self.path).entries, [])

    def test_too_short_runs_are_not_logged(self):
        st = SimpleNamespace(started=None, elapsed=600.0, distance=1500.0)
        self.assertIsNone(P.entry_of(P.WORKOUT, "Økt", "k", st, False, True))
        st.started = 1000.0
        self.assertEqual(P.entry_of(P.WORKOUT, "Økt", "k", st, False, True).meters, 1500.0)
        st.elapsed = 59.0
        self.assertIsNone(P.entry_of(P.WORKOUT, "Økt", "k", st, False, True))
        st.elapsed, st.distance = 600.0, 199.0
        self.assertIsNone(P.entry_of(P.WORKOUT, "Økt", "k", st, False, True))

    def test_texts(self):
        new, old = entry(3120, 1200), entry(3000, 1200)
        self.assertEqual(P.result_text(new, "min"), "3,12 km")
        self.assertEqual(P.gain_text(new, old, "min"), "120 m lenger enn før")
        new, old = entry(3000, 1108), entry(3000, 1120)
        self.assertEqual(P.result_text(new, "m"), "18:28")
        self.assertEqual(P.gain_text(new, old, "m"), "0:12 raskere enn før")
        self.assertEqual(P.result_text(new, "mix"), "3,00 km på 18:28")
        self.assertIn("km/t", P.gain_text(new, old, "mix"))
        self.assertEqual(P.clock(3725), "1:02:05")
        self.assertEqual(P.totals_text(0, 0), "Ingen løp ennå")
        self.assertEqual(P.totals_text(12, 43210), "12 løp  ·  43,2 km")


class AppCase(unittest.TestCase):
    settings: dict | None = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

        def fake_open(view, screen=None):
            view.setAttribute(Qt.WA_DontShowOnScreen)
            view.resize(1280, 720)
            view.show()

        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name),
                        mock.patch.object(GlobalHotkey, "register", return_value=True),
                        mock.patch.object(GlobalHotkey, "unregister"),
                        mock.patch.object(Tiles, "get", return_value=None),
                        mock.patch.object(runview.RunView, "open", fake_open),
                        mock.patch.object(appmod, "keep_awake")]
        for p in self.patches:
            p.start()
        self.prepare()
        self.app = self.new_app()

    def prepare(self) -> None:
        """Det som skal ligge på disken før programmet starter."""

    def new_app(self):
        a = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.toasts = []
        a.toast = lambda text, kind="info": self.toasts.append((text, kind))
        a.sw_sim.setChecked(True)
        a.settings.update(sim_factor=60, delay=0, minimize=False, activity_dir=os.path.join(self.tmp.name, "akt"))
        return a

    def close_app(self, a) -> None:
        a.stop_run()
        self.wait(lambda: not a.running)
        a.timer.stop()
        a.closing = True
        if a.runview:
            a.runview.close()
        if a.overlay:
            a.overlay.finish(notify=False)
        a.close()
        a.deleteLater()
        qapp.processEvents()

    def tearDown(self):
        self.close_app(self.app)
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def wait(self, cond, secs=20.0):
        end = time.monotonic() + secs
        while not cond() and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.01)
        self.assertTrue(cond())

    def run_workout(self, speed: float, skip: bool = False) -> str:
        """Kjører ei økt på to minutter i testmodus og returnerer meldingen om rekord."""
        a = self.app
        a.workout = Workout("Toer", [Step("Løp", "min", 1, speed), Step("Mer", "min", 1, speed)])
        a.refresh_all()
        a.nav.set_current(appmod.PAGE_EDIT)
        a.start_run()
        if skip:
            self.wait(lambda: a.state.phase == "running")
            a.skip_part()
        self.wait(lambda: a.state.finished, 40)
        self.toasts.clear()
        a._run_ended(a.state) if not a.run_closed else None
        a.run_closed = True
        return a.record_note

    def open_route(self, meters: float = 600.0) -> None:
        gpx = os.path.join(self.tmp.name, "Rett fram.gpx")
        R.save_gpx(straight(meters), gpx)
        self.assertTrue(self.app.page_route.open_file(gpx))
        self.app.nav.set_current(appmod.PAGE_ROUTE)

    def run_route(self, speed: float) -> str:
        a = self.app
        a.page_route.st_speed.set_speed(speed)
        a.start_run()
        self.wait(lambda: a.state.finished, 40)
        a._run_ended(a.state) if not a.run_closed else None
        a.run_closed = True
        return a.record_note


class FirstStartTests(AppCase):
    def prepare(self):
        folder = os.path.join(self.tmp.name, "lop")         # løp fra før løperne kom
        h = G.find(folder, straight(600.0))
        h.add(even(10.0, 600.0, start=time.time() - 86400, sim=True))
        h.save()

    def test_one_runner_is_made_and_gets_the_old_runs(self):
        a = self.app
        self.assertEqual(len(a.profiles), 1)
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual((saved["profile"], [p["id"] for p in saved["profiles"]]), (a.profile.id, [a.profile.id]))
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "lop")), [a.profile.id])
        self.open_route()
        a.page_route.show_history()
        self.assertIn("1 løp av denne ruta", a.page_route.lbl_ghost.text())
        self.assertEqual(a.chip.profile, a.profile)

        first = a.profile.id                                # neste start finner den samme løperen
        self.close_app(a)
        self.app = self.new_app()
        self.assertEqual([p.id for p in self.app.profiles], [first])
        a.ask_runner()                                      # én løper: ingen spør hvem som skal løpe


class RunnerTests(AppCase):
    def test_each_runner_has_own_speed_and_own_ghosts(self):
        a = self.app
        far = a.profile
        self.open_route()
        self.assertEqual(self.run_route(12.0), "Første bestetid på denne ruta: 3:00.")
        self.assertIn("1 løp av denne ruta", a.page_route.lbl_ghost.text())

        emma = a.add_profile("Emma")
        self.assertTrue(a.set_profile(emma.id))
        self.assertEqual((a.profile, a.chip.profile), (emma, emma))
        self.assertIn("Ingen tidligere løp", a.page_route.lbl_ghost.text())     # Emma har ikke løpt den
        self.assertNotEqual(a.ghost_dir(), os.path.join(a.lop_dir(), far.id))
        a.page_route.st_speed.set_speed(7.0)
        a.page_route.seg_ghost.set_value(G.BEST, emit=True)
        self.assertEqual(a.settings["route_speed"], 7.0)

        self.assertTrue(a.set_profile(far.id))              # tilbake: far sin fart og far sine løp
        self.assertEqual(a.settings["route_speed"], 12.0)
        self.assertEqual(a.page_route.st_speed.speed(), 12.0)
        self.assertEqual(a.page_route.seg_ghost.value(), G.LAST)
        self.assertIn("1 løp av denne ruta", a.page_route.lbl_ghost.text())
        self.assertTrue(a.set_profile(emma.id))
        self.assertEqual((a.page_route.st_speed.speed(), a.settings["ghost"]), (7.0, G.BEST))

        note = self.run_route(8.0)
        self.assertEqual(note, "Første bestetid for Emma på denne ruta: 4:30.")
        self.assertEqual(a.runview, None)
        self.assertEqual(sorted(os.listdir(a.lop_dir())),
                         sorted([emma.id, far.id, f"{emma.id}.logg.json", f"{far.id}.logg.json"]))
        note = self.run_route(10.0)
        self.assertEqual(note, "Ny bestetid for Emma! 3:36 – 0:54 raskere enn før.")
        self.assertEqual(self.run_route(9.0), "")           # saktere: ingen rekord
        self.assertEqual(a.profile_totals(emma), "3 løp  ·  1,8 km")
        self.assertEqual(a.profile_totals(far), "1 løp  ·  0,6 km")
        self.assertFalse(a.set_profile("finnes-ikke"))

    def test_workout_records(self):
        a = self.app
        self.assertEqual(a.lbl_record.text(), "")
        note = self.run_workout(9.0)
        self.assertEqual(note, "Første rekord på denne økta: 0,30 km.")
        self.assertTrue(a.lbl_record.text().startswith("Rekord: 0,30 km"))
        self.assertEqual(self.run_workout(8.0), "")                     # saktere
        note = self.run_workout(12.0)                                   # samme steg, høyere fart
        self.assertEqual(note, "Ny rekord! 0,40 km – 100 m lenger enn før.")
        self.assertEqual(self.run_workout(15.0, skip=True), "")         # hoppet over en del: teller ikke
        self.assertTrue(a.lbl_record.text().startswith("Rekord: 0,40 km"))
        key = P.workout_key(a.workout.segments())[0]
        self.assertEqual(a.journal.count(key, True), 4)                 # alle fire er ført, tre av dem fullført
        self.assertEqual(len([e for e in a.journal.entries if e.complete]), 3)

        a.workout = Workout("Annen", [Step("Løp", "min", 3, 9.0)])      # ei anna økt har ingen rekord
        a.refresh_all()
        self.assertEqual(a.lbl_record.text(), "")
        a.sw_sim.setChecked(False)                                      # løp i testmodus gjelder bare der
        a.workout = Workout("Toer", [Step("Løp", "min", 1, 5.0), Step("Mer", "min", 1, 5.0)])
        a.refresh_all()
        self.assertEqual(a.lbl_record.text(), "")
        a.sw_sim.setChecked(True)
        self.assertTrue(a.lbl_record.text().startswith("Rekord: 0,40 km"))

        emma = a.add_profile("Emma")
        self.assertTrue(a.lbl_record.text().startswith(f"{a.profile.name} sin rekord: 0,40 km"))
        a.set_profile(emma.id)
        self.assertEqual(a.lbl_record.text(), "")
        self.assertEqual(self.run_workout(6.0), "Første rekord for Emma på denne økta: 0,20 km.")
        self.assertTrue(a.lbl_record.text().startswith("Emma sin rekord: 0,20 km"))

    def test_record_is_told_when_the_window_is_back(self):
        a = self.app
        a.show()
        self.run_workout(9.0)
        self.assertEqual(self.toasts, [])
        a._poll()
        self.assertEqual(len(self.toasts), 1)                           # rekorden først, så det løpet ga
        self.assertTrue(self.toasts[0][0].startswith("Første rekord på denne økta: 0,30 km.  3 stjerner plukket"))
        self.assertEqual((self.toasts[0][1], a.record_note, a.reward_note), ("ok", "", ""))
        a.hide()

    def test_runner_cannot_change_while_running(self):
        a = self.app
        far, emma = a.profile, a.add_profile("Emma")
        a.workout = Workout("Lang", [Step("Løp", "min", 30, 9.0)])
        a.refresh_all()
        a.settings["sim_factor"] = 1
        a.start_run()
        self.assertFalse(a.set_profile(emma.id))
        self.assertFalse(a.delete_profile(emma.id))
        a.choose_profile()                                  # åpner ikke noe, sier bare fra
        self.assertEqual(len(self.toasts), 3)
        self.assertEqual((a.profile, len(a.profiles)), (far, 2))

    def test_stop_right_after_start_stops_the_run(self):
        a = self.app
        a.workout = Workout("Lang", [Step("Løp", "min", 30, 9.0)])
        a.refresh_all()
        a.settings["sim_factor"] = 1
        for _ in range(5):
            a.start_run()
            a.stop_run()                                    # før løpet har rukket å komme i gang
            self.wait(lambda: not a.running, 5)
            self.assertEqual(a.state.phase, "stopped")

    def test_edit_and_delete(self):
        a = self.app
        far = a.profile
        emma = a.add_profile("Emma", P.COLORS[4], P.AVATARS[5])
        self.assertEqual((emma.color, emma.avatar), (P.COLORS[4], P.AVATARS[5]))
        a.edit_profile(far.id, "  Pappa  ", P.COLORS[2], "")
        self.assertEqual((far.name, far.color, far.avatar), ("Pappa", P.COLORS[2], ""))
        a.edit_profile(far.id, "", "ugyldig", "ugyldig")
        self.assertEqual((far.name, far.color, far.avatar), ("Pappa", P.COLORS[2], ""))

        a.set_profile(emma.id)
        self.open_route()
        self.run_route(10.0)
        self.assertTrue(os.path.isdir(os.path.join(a.lop_dir(), emma.id)))
        self.assertTrue(a.delete_profile(emma.id))          # den valgte slettes: da er det far som løper
        self.assertEqual((a.profile, a.profiles, a.chip.profile), (far, [far], far))
        self.assertEqual([n for n in os.listdir(a.lop_dir()) if n.startswith(emma.id)], [])
        self.assertFalse(a.delete_profile(far.id))          # den siste kan ikke slettes
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            self.assertEqual([p["name"] for p in json.load(f)["profiles"]], ["Pappa"])
        for n in range(20):
            a.add_profile(f"L{n}")
        self.assertEqual(len(a.profiles), P.MAX_PROFILES)

    def test_dialogs(self):
        a = self.app
        far = a.profile
        emma = a.add_profile("Emma")
        dlg = ProfileDialog(a, a)
        self.assertEqual([t.profile for t in dlg.tiles], [far, emma, None])
        self.assertEqual([t.current for t in dlg.tiles], [True, False, False])
        dlg.resize(1200, 800)
        dlg.grab()                                          # tegningen skal ikke feile
        dlg.tiles[1].click()
        self.assertEqual(a.profile, emma)
        self.assertEqual(dlg.result(), ProfileDialog.Accepted)

        new = EditProfile(dlg, a, None)
        new.grab()
        new._save()                                         # uten navn skjer ingenting
        self.assertEqual(len(a.profiles), 2)
        new.ed_name.setText("Jonas")
        color = next(s for s in new.swatches if s.is_color and s.value == P.COLORS[6])
        figure = next(s for s in new.swatches if not s.is_color and s.value == P.AVATARS[9])
        color.click()
        figure.click()
        self.assertEqual([s.value for s in new.swatches if s.isChecked()], [P.AVATARS[9], P.COLORS[6]])
        new._save()
        self.assertEqual([(p.name, p.color, p.avatar) for p in a.profiles][2], ("Jonas", P.COLORS[6], P.AVATARS[9]))

        edit = EditProfile(dlg, a, emma)
        edit.ed_name.setText("Emma S")
        edit._save()
        self.assertEqual(emma.name, "Emma S")
        dlg._fill()
        self.assertEqual(len(dlg.tiles), 4)
        with mock.patch("millrunner.ui.profiledialog.dialogs.ask", return_value="cancel"):
            gone = EditProfile(dlg, a, emma)
            gone._delete()
            self.assertEqual(len(a.profiles), 3)
        with mock.patch("millrunner.ui.profiledialog.dialogs.ask", return_value="ok"):
            gone._delete()
        self.assertTrue(gone.deleted)
        self.assertEqual([p.name for p in a.profiles], [far.name, "Jonas"])
        self.assertEqual(a.profile, far)
        for d in (dlg, new, edit, gone):
            d.deleteLater()

    def test_fullscreen_shows_who_runs(self):
        a = self.app
        self.open_route()
        a.settings["route_view"] = "full"
        a.start_run()
        self.wait(lambda: a.runview is not None)
        self.assertEqual(a.runview.runner, "")              # én løper: navnet trengs ikke
        a.stop_run()
        self.wait(lambda: not a.running)
        a.runview.close()
        a._poll()
        a.set_profile(a.add_profile("Emma").id)
        a.start_run()
        self.wait(lambda: a.runview is not None)
        self.assertEqual(a.runview.runner, "Emma")

    def test_summary_can_carry_the_record(self):
        act = SimpleNamespace(name="Toer", virtual=False, seconds=120.0, meters=400.0, start=time.time())
        client = self.app.page_route.strava_client()
        for note, shown in (("Ny rekord! 0,40 km – 100 m lenger enn før.", True), ("", False)):
            dlg = SummaryDialog(self.app, act, os.path.join(self.tmp.name, "x.fit"), client, note=note)
            self.assertEqual((dlg.lbl_note.text(), not dlg.lbl_note.isHidden()), (note, shown))
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
