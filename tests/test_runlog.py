"""Tester løpsloggen: alle løpene til en løper samlet, og sletting fra både loggen og ghost-lageret."""
import os
import tempfile
import time
import unittest
from unittest import mock

from millrunner import app as appmod
from millrunner import game as GM
from millrunner import ghost as G
from millrunner import profiles as P
from millrunner import runlog as RL
from millrunner.ui import logdialog
from millrunner.ui.logdialog import LogDialog
from tests.test_ghost import even, qapp, straight
from tests.test_profiles import AppCase


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "lop", "l1")
        self.journal = P.Journal(P.journal_path(os.path.join(self.tmp.name, "lop"), "l1"))
        self.route = straight(600.0)
        self.history = G.find(self.folder, self.route)

    def tearDown(self):
        self.tmp.cleanup()

    def add_route(self, speed: float, start: float, sim: bool = False, stop: float | None = None,
                  logged: bool = True) -> G.Run:
        run = even(speed, 600.0, start=start, sim=sim, stop=stop)
        self.history.add(run)
        self.history.save()
        if logged:
            self.journal.entries.append(P.Entry(run.start + 0.04, P.ROUTE, "Rett fram", P.route_key(self.history.path),
                                                run.seconds, run.meters, run.complete, sim, GM.stars(run.meters),
                                                GM.BRONZE if run.complete else ""))
            self.journal.save()
        return run

    def add_workout(self, start: float, sim: bool = False, complete: bool = True) -> P.Entry:
        e = P.Entry(start, P.WORKOUT, "3 x 8 min", "okt-a", 1200, 3000, complete, sim, 30)
        self.journal.entries.append(e)
        self.journal.save()
        return e

    def test_empty(self):
        self.assertEqual(RL.collect(self.journal, self.folder), [])
        self.assertEqual(RL.collect(self.journal, os.path.join(self.tmp.name, "finnes-ikke")), [])
        self.assertEqual(RL.remove(self.journal, self.folder, []), 0)

    def test_runs_from_both_places_are_one_list_newest_first(self):
        self.add_route(10.0, 1000.0, logged=False)              # fra før loggen kom: bare ghosten kjenner det
        self.add_route(11.0, 5000.0, sim=True)
        self.add_workout(3000.0)
        self.add_route(9.0, 7000.0, stop=300.0)
        items = RL.collect(P.Journal(self.journal.path), self.folder)     # slik det står på disken
        self.assertEqual([(i.start > 6999, i.kind, i.complete, i.sim, bool(i.entry), bool(i.path)) for i in items],
                         [(True, P.ROUTE, False, False, True, True),
                          (False, P.ROUTE, True, True, True, True),
                          (False, P.WORKOUT, True, False, True, False),
                          (False, P.ROUTE, True, False, False, True)])
        old = items[-1]
        self.assertEqual((old.name, old.medal, old.stars, round(old.seconds)), ("Rett fram", "", 0, 216))
        self.assertEqual((items[1].medal, items[1].stars), (GM.BRONZE, 6))
        self.assertAlmostEqual(items[1].speed, 11.0, places=1)
        self.assertEqual(RL.result(items[2]), "3,00 km  ·  20:00")

    def test_removing_takes_the_run_out_of_the_log_and_the_ghost_file(self):
        self.add_route(10.0, 1000.0, logged=False)
        test = self.add_route(11.0, 5000.0, sim=True)
        work = self.add_workout(3000.0)
        self.add_route(9.0, 7000.0, stop=300.0)
        items = RL.collect(self.journal, self.folder)
        gone = [i for i in items if i.sim or not i.complete]
        self.assertEqual(RL.remove(self.journal, self.folder, gone), 2)
        self.assertEqual(self.journal.entries, [work])
        self.assertEqual(P.Journal(self.journal.path).entries, [work])          # og på disken
        left = G.load(self.history.path).runs
        self.assertEqual([(r.start, r.sim) for r in left], [(1000.0, False)])
        self.assertNotIn(round(test.start), [r.start for r in left])

        items = RL.collect(self.journal, self.folder)
        self.assertEqual(len(items), 2)
        self.assertEqual(RL.remove(self.journal, self.folder, items), 2)        # det siste løpet av ruta: fila går
        self.assertFalse(os.path.exists(self.history.path))
        self.assertEqual(P.Journal(self.journal.path).entries, [])
        self.assertEqual(RL.collect(self.journal, self.folder), [])
        self.assertEqual(RL.remove(self.journal, self.folder, items), 0)        # alt er alt borte

    def test_two_runs_of_the_same_route_are_kept_apart(self):
        self.add_route(10.0, 1000.0)
        self.add_route(10.0, 2000.0)
        self.add_route(10.0, 2000.0, sim=True)                  # samme tid, men i testmodus
        items = RL.collect(self.journal, self.folder)
        self.assertEqual(len(items), 3)
        self.assertTrue(all(i.entry and i.path for i in items))
        self.assertEqual(RL.remove(self.journal, self.folder, [i for i in items if i.sim]), 1)
        self.assertEqual(sorted((r.start, r.sim) for r in G.load(self.history.path).runs),
                         [(1000.0, False), (2000.0, False)])

    def test_never_touches_files_outside_the_runners_folder(self):
        other = os.path.join(self.tmp.name, "lop", "l2")
        theirs = G.find(other, self.route)
        theirs.add(even(10.0, 600.0, start=1000.0))
        theirs.save()
        item = RL.Item(1000.0, P.ROUTE, "Rett fram", 216, 600, True, False, path=theirs.path)
        self.assertEqual(RL.remove(self.journal, self.folder, [item]), 0)
        self.assertEqual(len(G.load(theirs.path).runs), 1)

    def test_when(self):
        now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
        self.assertEqual(RL.when(time.mktime((2026, 12, 3, 7, 5, 0, 0, 0, -1)), now), "3. des. kl. 07:05")
        self.assertEqual(RL.when(time.mktime((2025, 5, 17, 18, 30, 0, 0, 0, -1)), now), "17. mai 2025 kl. 18:30")

    def test_histories(self):
        self.assertEqual(G.histories(self.folder), [])
        self.add_route(10.0, 1000.0)
        with open(os.path.join(self.folder, "rute-tull.json"), "w", encoding="utf-8") as f:
            f.write("ikke json")
        self.assertEqual([h.path for h in G.histories(self.folder)], [self.history.path])
        self.assertIsNone(G.load(os.path.join(self.folder, "rute-tull.json")))


class LogAppTests(AppCase):
    def dialog(self) -> LogDialog:
        d = LogDialog(self.app, self.app)
        self.addCleanup(d.deleteLater)
        return d

    def test_delete_test_runs_and_everything_follows(self):
        a = self.app
        self.open_route()
        self.run_route(10.0)                                    # 3:36 i testmodus
        self.run_route(12.0)                                    # 3:00, gull
        self.run_workout(9.0)
        a.page_route.show_history()
        self.assertIn("2 løp av denne ruta", a.page_route.lbl_ghost.text())
        self.assertEqual((len(a.journal.entries), a.streak()), (3, 1))
        self.assertTrue(a.lbl_record.text().startswith("Rekord"))

        d = self.dialog()
        self.assertEqual([(r.item.kind, r.item.sim) for r in d.rows],
                         [(P.WORKOUT, True), (P.ROUTE, True), (P.ROUTE, True)])
        self.assertEqual((d.lbl_count.text(), d.btn_delete.isEnabled()), ("3 løp, 3 i testmodus", False))
        self.assertTrue(d.btn_test.isVisibleTo(d))
        self.assertFalse(d.btn_part.isVisibleTo(d))
        d.resize(1200, 800)
        d.grab()

        d.rows[2].click()                                       # det første ruteløpet
        self.assertEqual((d.lbl_count.text(), d.btn_delete.text()), ("3 løp, 3 i testmodus  ·  1 valgt", "Slett 1 løp"))
        with mock.patch.object(logdialog.dialogs, "ask", return_value="cancel") as ask:
            d.delete()
        ask.assert_called_once()
        self.assertEqual(len(a.journal.entries), 3)             # angret: ingenting er slettet
        with mock.patch.object(logdialog.dialogs, "ask", return_value="ok"):
            d.delete()
        self.assertEqual(len(d.rows), 2)
        self.assertEqual(self.toasts[-1], ("1 løp er slettet.", "ok"))
        self.assertIn("1 løp av denne ruta", a.page_route.lbl_ghost.text())
        self.assertIn("3:00", a.page_route.lbl_ghost.text())

        d.select(lambda i: i.sim)                               # «Velg testløp»
        self.assertEqual(len(d.chosen()), 2)
        d.select(None)
        self.assertEqual(d.chosen(), [])
        d.btn_test.click()
        d.delete(ask=False)
        self.assertEqual((d.rows, a.journal.entries), ([], []))
        self.assertTrue(d.lbl_empty.isVisibleTo(d))
        self.assertEqual(os.listdir(a.ghost_dir()), [])
        self.assertEqual(P.Journal(a.journal.path).entries, [])
        a.page_route.show_history()
        self.assertIn("Ingen tidligere løp", a.page_route.lbl_ghost.text())
        self.assertEqual((a.streak(), a.chip.flame, a.lbl_record.text()), (0, 0, ""))
        self.assertEqual(a.page_family.strip.stats.runs, 0)
        self.assertEqual(a.trip().km, 0.0)
        a.nav.set_current(appmod.PAGE_ROUTE)
        self.assertEqual(self.run_route(9.0), "Første bestetid på denne ruta: 4:00.")   # ruta er som ny

    def test_test_runs_are_listed_outside_test_mode_too(self):
        a = self.app
        self.run_workout(9.0)
        a.sw_sim.setChecked(False)
        self.assertEqual(a.page_family.strip.stats.runs, 0)     # tallene teller ikke testløp nå
        self.assertEqual([(i.sim, i.kind) for i in a.run_items()], [(True, P.WORKOUT)])     # men loggen viser dem
        self.assertEqual(a.delete_runs(a.run_items()), 1)
        self.assertEqual(a.run_items(), [])

    def test_only_the_chosen_runners_runs(self):
        a = self.app
        far = a.profile
        self.run_workout(9.0)
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        self.assertEqual(a.run_items(), [])
        self.run_workout(8.0)
        self.assertEqual(a.delete_runs(a.run_items()), 1)
        a.set_profile(far.id)
        self.assertEqual(len(a.run_items()), 1)                 # fars løp er urørt
        self.assertIn(far.name, self.dialog().findChildren(type(a.lbl_record))[0].text() + far.name)

    def test_not_while_running(self):
        a = self.app
        self.run_workout(9.0)
        items = a.run_items()
        a.start_run()
        self.wait(lambda: a.state.phase == "running")
        with mock.patch.object(appmod, "LogDialog") as dlg:
            a.open_log()
        dlg.assert_not_called()
        self.assertIn("mens en økt går", self.toasts[-1][0])
        self.assertEqual(a.delete_runs(items), 0)
        self.assertEqual(len(a.journal.entries), 1)
        a.stop_run()
        self.wait(lambda: a.state.finished)
        with mock.patch.object(appmod, "LogDialog") as dlg:     # knappen på siden Familie
            a.page_family.btn_log.click()
        dlg.assert_called_once_with(a, a)
        dlg.return_value.exec.assert_called_once()


if __name__ == "__main__":
    unittest.main()
