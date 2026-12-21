"""Tester ghost (tidligere løp av samme rute), tallene til fullskjermvisningen, og visningen selv.

Ingen ekte nett brukes: kartflisene er slått av, og løpene går i testmodus.
"""
import argparse
import json
import math
import os
import struct
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication

from millrunner import app as appmod
from millrunner import ghost as G
from millrunner import live as L
from millrunner import route as R
from millrunner import units as U
from millrunner.engine import State
from millrunner.ftms import decode_treadmill_data
from millrunner.hotkey import GlobalHotkey
from millrunner.overlay import DIM, GREEN, UP, build
from millrunner.route import Route
from millrunner.ui import runview, theme
from millrunner.ui.mapview import Tiles
from millrunner.ui.runview import RunView

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)

LAT_M = 1 / 111_195            # grader breddegrad per meter


def straight(meters: float = 3000.0, step: float = 20.0, lat: float = 59.90, lon: float = 10.70,
             ele=lambda d: 50.0 + d * 0.02) -> Route:
    """Ei rett løype nordover med jevn stigning (2 %)."""
    n = round(meters / step)
    return Route("Rett fram", [(lat + k * step * LAT_M, lon, ele(k * step)) for k in range(n + 1)])


def even(speed: float, meters: float, start: float = 1000.0, sim: bool = False, stop: float | None = None) -> G.Run:
    """Et løp i jevn fart (km/t). stop: løpet ble avbrutt etter så mange meter."""
    v = speed / 3.6
    end = (stop or meters) / v
    track = [(float(t), t * v) for t in range(0, int(end), 5)] + [(end, stop or meters)]
    return G.Run(start, end, stop or meters, stop is None, sim, track)


def rows(speed: float, seconds: float, step: float = 1.0) -> list:
    """Det motoren logger: (sekunder, meter, km/t, stigning)."""
    v = speed / 3.6
    n = int(seconds / step)
    return [(k * step, k * step * v, speed, 0.0) for k in range(n + 1)]


class RunTests(unittest.TestCase):
    def test_distance_and_time_are_interpolated(self):
        run = G.Run(0, 100, 300, True, False, [(0, 0), (50, 100), (100, 300)])
        self.assertAlmostEqual(run.dist_at(25), 50)
        self.assertAlmostEqual(run.dist_at(75), 200)
        self.assertAlmostEqual(run.time_at(200), 75)
        self.assertEqual(run.dist_at(-5), 0)
        self.assertEqual(run.time_at(0), 0)

    def test_after_the_end_it_stands_still_and_was_never_further(self):
        run = even(10, 3000, stop=1000)
        self.assertAlmostEqual(run.dist_at(run.seconds + 600), 1000)
        self.assertIsNone(run.time_at(1500))
        self.assertAlmostEqual(run.time_at(1000), run.seconds, places=3)

    def test_time_where_the_distance_stood_still(self):
        run = G.Run(0, 40, 100, True, False, [(0, 0), (10, 50), (20, 50), (40, 100)])   # pause på mølla
        self.assertAlmostEqual(run.time_at(50), 10)
        self.assertAlmostEqual(run.time_at(75), 30)
        self.assertAlmostEqual(run.dist_at(15), 50)

    def test_short_runs_are_not_kept(self):
        self.assertIsNone(G.from_track(rows(10, 30), 0, 3000))                 # 30 sekunder
        self.assertIsNone(G.from_track([(0, 0), (90, 120)], 0, 3000))          # 120 meter
        self.assertIsNone(G.from_track([], 0, 3000))
        self.assertIsNotNone(G.from_track(rows(10, 90), 0, 3000))

    def test_track_is_thinned_and_ends_where_the_run_ended(self):
        run = G.from_track(rows(12, 300), 1234.0, 3000)
        self.assertEqual(run.start, 1234.0)
        self.assertFalse(run.complete)
        self.assertAlmostEqual(run.meters, 1000.0, places=3)
        self.assertEqual(run.track[0], (0.0, 0.0))
        self.assertEqual(run.track[-1][0], 300.0)
        gaps = [b[0] - a[0] for a, b in zip(run.track, run.track[1:-1])]
        self.assertTrue(all(g >= G.STEP for g in gaps))
        self.assertLess(len(run.track), 65)
        self.assertAlmostEqual(run.dist_at(151.5), 505.0, places=3)

    def test_finish_time_is_where_the_route_ends(self):
        track = rows(12, 310)                       # 1033 m, men ruta er 1000 m: beltet gikk litt for langt
        run = G.from_track(track, 0, 1000.0)
        self.assertTrue(run.complete)
        self.assertAlmostEqual(run.seconds, 300.0, places=3)
        self.assertAlmostEqual(run.meters, 1000.0)
        self.assertEqual(run.track[-1], (run.seconds, 1000.0))
        self.assertAlmostEqual(G.finish_time(track, 1000.0), 300.0, places=3)
        self.assertIsNone(G.finish_time(track, 2000.0))
        self.assertTrue(G.from_track(rows(12, 299), 0, 1000.0).complete)       # 997 m av 1000 regnes som i mål
        self.assertFalse(G.from_track(rows(12, 290), 0, 1000.0).complete)

    def test_json_roundtrip_and_bad_data(self):
        run = G.from_track(rows(11, 200), 1700000000.4, 5000, sim=True)
        back = G.Run.from_json(json.loads(json.dumps(run.to_json())))
        self.assertEqual((back.start, back.sim, back.complete, len(back.track)), (1700000000, True, False,
                                                                                 len(run.track)))
        self.assertAlmostEqual(back.dist_at(100), run.dist_at(100), places=0)
        for bad in ({"start": 1, "seconds": 2, "meters": 3, "track": [[0, 0]]},
                    {"start": 1, "seconds": 2, "meters": 3, "track": [[0, 0], [10, 50], [5, 60]]},
                    {"start": 1, "seconds": 2, "meters": 3, "track": [[0, 0], [10, 50], [20, 40]]},
                    {"seconds": 2, "meters": 3, "track": [[0, 0], [10, 50]]}):
            with self.assertRaises((ValueError, KeyError)):
                G.Run.from_json(bad)

    def test_km_times(self):
        self.assertEqual(G.km_times([]), [])
        times = G.km_times(rows(12, 700))           # 2333 m
        self.assertEqual(len(times), 2)
        self.assertAlmostEqual(times[0], 300.0, places=3)
        self.assertAlmostEqual(times[1], 600.0, places=3)
        self.assertEqual(len(G.km_times(rows(12, 700), upto=1500)), 1)


class CourseMatchTests(unittest.TestCase):
    def test_same_route_saved_differently_is_the_same_course(self):
        route = straight(3000)
        thin = Route("Annet navn", R.thin(route.points, 45.0))
        dense = Route("x", R.densify(route.points, 7.0))
        for other in (thin, dense):
            self.assertTrue(G.same_course(G.signature(route), route.meters, G.signature(other), other.meters))
        self.assertEqual(len(G.signature(route)), G.SAMPLES + 1)

    def test_other_routes_are_not(self):
        route = straight(3000)
        sig, m = G.signature(route), route.meters
        back = Route("Tilbake", list(reversed(route.points)))
        longer = straight(3200)
        moved = straight(3000, lon=10.7040)          # 220 m lenger øst
        for other in (back, longer, moved):
            self.assertFalse(G.same_course(sig, m, G.signature(other), other.meters), other.name)
        self.assertFalse(G.same_course(sig, m, [], 0.0))
        self.assertEqual(G.signature(Route("tom", [])), [])

    def test_a_loop_the_other_way_is_another_course(self):
        pts = [(59.9 + 0.004 * math.sin(a), 10.7 + 0.008 * math.cos(a), 0.0)
               for a in (2 * math.pi * k / 200 for k in range(201))]
        loop, other = Route("Rundt", pts), Route("Rundt", list(reversed(pts)))
        self.assertFalse(G.same_course(G.signature(loop), loop.meters, G.signature(other), other.meters))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "lop")

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_time_gives_an_empty_history_and_writes_nothing(self):
        h = G.find(self.dir, straight())
        self.assertEqual((h.runs, h.name), ([], "Rett fram"))
        self.assertFalse(os.path.exists(self.dir))

    def test_runs_are_found_again_for_the_same_course_only(self):
        route = straight(3000)
        h = G.find(self.dir, route)
        h.add(even(10, 3000, start=5000))
        h.save()
        again = G.find(self.dir, Route("Nytt navn", R.thin(route.points, 45.0)))
        self.assertEqual(again.path, h.path)
        self.assertEqual(len(again.runs), 1)
        self.assertAlmostEqual(again.runs[0].seconds, 1080.0)
        other = G.find(self.dir, straight(4000))
        self.assertNotEqual(other.path, h.path)
        self.assertEqual(other.runs, [])
        other.add(even(9, 4000))
        other.save()
        self.assertEqual(len(os.listdir(self.dir)), 2)
        self.assertEqual(len(G.find(self.dir, route).runs), 1)
        self.assertFalse([n for n in os.listdir(self.dir) if n.endswith(".tmp")])

    def test_broken_files_and_broken_runs_are_skipped(self):
        route = straight(3000)
        h = G.find(self.dir, route)
        h.add(even(10, 3000, start=1))
        h.add(even(11, 3000, start=2))
        h.save()
        with open(h.path, encoding="utf-8") as f:
            data = json.load(f)
        data["runs"][0]["track"] = [[0, 0], [10, 50], [5, 60]]       # tiden går bakover
        with open(h.path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        for name, text in (("aaa.json", "ikke json"), ("bbb.json", "{}"), ("ccc.txt", "x")):
            with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
                f.write(text)
        again = G.find(self.dir, route)
        self.assertEqual(again.path, h.path)
        self.assertEqual([r.start for r in again.runs], [2])

    def test_old_runs_go_but_never_the_best(self):
        h = G.find(self.dir, straight(3000))
        h.add(even(14, 3000, start=1))                     # det beste, og det eldste
        h.add(even(15, 3000, start=2, sim=True))           # det beste i testmodus
        for n in range(3, 12):
            h.add(even(10, 3000, start=n))
        self.assertEqual(len(h.runs), 11)
        for n in range(12, 20):
            h.add(even(10, 3000, start=n), keep=10)
        self.assertEqual(len(h.runs), 10)
        starts = [r.start for r in h.runs]
        self.assertEqual(starts[:2], [1, 2])
        self.assertEqual(starts[-1], 19)
        self.assertEqual(starts, sorted(starts))


class PickTests(unittest.TestCase):
    def test_last_and_best_are_among_the_finished(self):
        slow, fast, late = even(9, 3000, start=10), even(12, 3000, start=20), even(10, 3000, start=30)
        aborted = even(15, 3000, start=40, stop=800)
        runs = [slow, fast, late, aborted]
        self.assertIs(G.pick(runs, G.LAST), late)
        self.assertIs(G.pick(runs, G.BEST), fast)
        self.assertIsNone(G.pick(runs, G.OFF))
        self.assertIsNone(G.pick(runs, "tull"))
        self.assertIsNone(G.pick([], G.LAST))

    def test_without_a_finished_run_the_latest_is_used(self):
        a, b = even(10, 3000, start=10, stop=900), even(10, 3000, start=20, stop=500)
        self.assertIs(G.pick([a, b], G.LAST), b)
        self.assertIs(G.pick([a, b], G.BEST), b)

    def test_test_mode_runs_only_count_in_test_mode(self):
        real, sim = even(9, 3000, start=10), even(14, 3000, start=20, sim=True)
        self.assertIs(G.pick([real, sim], G.BEST), real)
        self.assertIs(G.pick([real, sim], G.LAST), real)
        self.assertIs(G.pick([real, sim], G.BEST, sim=True), sim)
        self.assertIs(G.pick([real, sim], G.LAST, sim=True), sim)
        self.assertIsNone(G.pick([sim], G.LAST))

    def test_gap(self):
        ghost = even(10, 3000)                      # 2,78 m/s
        dt, dm = G.gap(ghost, 360, 1100)            # ghosten var på 1000 m etter 360 s
        self.assertAlmostEqual(dm, 100, delta=0.5)
        self.assertAlmostEqual(dt, -36, delta=0.5)
        dt, dm = G.gap(ghost, 360, 900)
        self.assertAlmostEqual(dm, -100, delta=0.5)
        self.assertAlmostEqual(dt, 36, delta=0.5)
        dt, dm = G.gap(even(10, 3000, stop=500), 300, 900)     # ghosten stoppet på 500 m
        self.assertIsNone(dt)
        self.assertAlmostEqual(dm, 400, delta=0.5)


class CourseCase(unittest.TestCase):
    """Ei rute på 3 km som stiger 6 % den første kilometeren og faller 3 % den siste."""

    def setUp(self):
        self.route = straight(3000, ele=lambda d: 50 + min(d, 1000) * 0.06 - max(0.0, d - 2000) * 0.03)
        self.prof = self.route.profile()
        self.segs = R.plan(self.route, 10.0, prof=self.prof)
        self.course = L.Course.of(R.RouteRun.of(self.route, self.prof), self.segs)

    def state(self, meters: float, speed: float = 10.0, phase: str = "running") -> State:
        st = State(segs=self.segs, route=R.RouteRun.of(self.route, self.prof))
        st.phase, st.distance = phase, meters
        st.elapsed = meters / (speed / 3.6)
        st.total_left = (self.course.total - meters) / (speed / 3.6)
        st.idx = self.course.part_at(meters)
        st.data = {"fart_kmh": speed, "stigning_pct": self.segs[st.idx].incline}
        st.track = rows(speed, st.elapsed)
        return st


class LiveTests(CourseCase):
    def test_course_knows_the_route(self):
        c = self.course
        self.assertAlmostEqual(c.total, 3000, delta=1)
        self.assertAlmostEqual(c.ascent, 60, delta=3)
        self.assertAlmostEqual(c.climbed(500), 30, delta=3)
        self.assertAlmostEqual(c.climbed(2500), c.ascent, delta=0.01)
        self.assertEqual(c.climbed(-10), 0.0)
        self.assertAlmostEqual(c.heading(1500), 0.0, delta=0.5)            # rett nordover
        lat, lon = c.position(1500)
        self.assertAlmostEqual(lat, 59.90 + 1500 * LAT_M, places=5)
        self.assertEqual(sum(b - a for a, b, _ in c.parts), sum(s.length for s in self.segs))
        self.assertGreater(c.highest, c.lowest)

    def test_the_clock_stops_where_the_route_ends(self):
        # i testmodus går båndet litt forbi mål: tiden og avstanden til ghosten regnes der ruta slutter
        st = self.state(self.course.total + 60, phase="done")
        ghost = G.from_track(rows(10.0, 1200), 0.0, self.course.total)
        live = L.snapshot(st, self.course, ghost)
        end = self.course.total / (10.0 / 3.6)
        self.assertAlmostEqual(live.elapsed, end, delta=0.5)
        self.assertLess(live.elapsed, st.elapsed - 10)
        self.assertAlmostEqual(live.ghost_dt, 0.0, delta=0.5)
        self.assertAlmostEqual(live.avg, 10.0, delta=0.05)

    def test_next_change_of_incline(self):
        c = self.course
        inc, dist = c.next_change(10.0)
        first = self.segs[0]
        self.assertEqual(inc, self.segs[1].incline)
        self.assertAlmostEqual(dist, first.length - 10.0)
        self.assertIsNone(c.next_change(c.total - 1))                      # siste del
        self.assertEqual(c.part_at(0), 0)
        self.assertEqual(c.part_at(c.total + 50), len(c.parts) - 1)

    def test_snapshot_while_running(self):
        st = self.state(500.0, speed=11.0)
        live = L.snapshot(st, self.course)
        self.assertAlmostEqual(live.done, 500.0)
        self.assertEqual(live.speed, 11.0)
        self.assertEqual(live.target, 10.0)
        self.assertAlmostEqual(live.avg, 11.0, places=3)
        self.assertAlmostEqual(live.grade, 6.0, delta=0.6)
        self.assertEqual(live.incline, self.segs[st.idx].incline)
        self.assertAlmostEqual(live.ele, 80, delta=3)
        self.assertAlmostEqual(live.climbed, 30, delta=3)
        self.assertAlmostEqual(live.frac, 1 / 6, places=3)
        self.assertAlmostEqual(live.finish, st.elapsed + st.total_left)
        self.assertIsNone(live.pulse)
        self.assertIsNone(live.kcal)
        self.assertIsNone(live.ghost_dt)
        self.assertIsNone(live.ghost_at)

    def test_snapshot_uses_planned_speed_when_the_mill_reports_nothing(self):
        st = self.state(500.0)
        st.data = {}
        live = L.snapshot(st, self.course)
        self.assertEqual(live.speed, 10.0)
        self.assertEqual(live.incline, self.segs[st.idx].incline)
        st.data = {"fart_kmh": 0.0}                 # beltet har ikke kommet i gang
        self.assertEqual(L.snapshot(st, self.course).speed, 10.0)

    def test_snapshot_before_start_and_after(self):
        st = self.state(0.0, phase="countdown")
        st.elapsed, st.total_left, st.track = 0.0, 0.0, []
        live = L.snapshot(st, self.course)
        self.assertEqual(live.speed, 0.0)
        self.assertAlmostEqual(live.left, 3000 / (10 / 3.6), delta=1)       # planlagt tid
        self.assertEqual(live.avg, 0.0)
        st = self.state(3000.0, phase="done")
        st.total_left = 0.0
        live = L.snapshot(st, self.course)
        self.assertEqual((live.speed, live.left), (0.0, 0.0))
        self.assertAlmostEqual(live.frac, 1.0, places=5)
        self.assertIsNone(live.next)

    def test_snapshot_with_pulse_energy_and_ghost(self):
        st = self.state(1100.0)                     # 396 s
        st.data.update(puls=152, kcal=87)
        ghost = even(9.0, 3000)                     # saktere: vi ligger foran
        live = L.snapshot(st, self.course, ghost)
        self.assertEqual((live.pulse, live.kcal), (152, 87))
        self.assertAlmostEqual(live.ghost_at, 990, delta=1)
        self.assertAlmostEqual(live.ghost_dm, 110, delta=1)
        self.assertAlmostEqual(live.ghost_dt, -44, delta=1)
        self.assertFalse(live.ghost_done)
        st.data.update(puls=None, kcal=None)
        live = L.snapshot(st, self.course, even(9.0, 3000, stop=600))
        self.assertIsNone(live.pulse)
        self.assertTrue(live.ghost_done)
        self.assertIsNone(live.ghost_dt)
        self.assertAlmostEqual(live.ghost_dm, 500, delta=1)

    def test_splits(self):
        self.assertEqual(L.splits([]), [])
        mine = rows(12, 700)                        # 2333 m: to hele kilometer og 333 m
        got = L.splits(mine)
        self.assertEqual([(s.km, s.open) for s in got], [(1, False), (2, False), (3, True)])
        self.assertAlmostEqual(got[0].seconds, 300, places=3)
        self.assertAlmostEqual(got[2].seconds, 100, places=3)
        self.assertAlmostEqual(got[2].meters, 333.3, delta=0.1)
        self.assertIsNone(got[0].delta)
        got = L.splits(mine, even(10, 3000))        # ghosten brukte 360 s per km
        self.assertAlmostEqual(got[0].delta, -60, delta=0.5)
        self.assertAlmostEqual(got[1].delta, -60, delta=0.5)
        self.assertIsNone(got[2].delta)
        got = L.splits(mine, even(10, 3000, stop=1500))    # ghosten stoppet før 2 km
        self.assertIsNotNone(got[0].delta)
        self.assertIsNone(got[1].delta)
        self.assertEqual(len(L.splits(rows(12, 300))), 1)   # nøyaktig 1000 m: ingen åpen kilometer

    def test_texts(self):
        self.assertEqual(L.clock(0), "0:00")
        self.assertEqual(L.clock(59.6), "1:00")
        self.assertEqual(L.clock(3723), "1:02:03")
        self.assertEqual(L.signed(-12.2), "−0:12")
        self.assertEqual(L.signed(65), "+1:05")
        self.assertEqual(L.signed(0.3), "0:00")
        self.assertEqual(L.km(3456), "3,46")
        self.assertEqual(L.num(5.25), "5,2")
        stamp = time.mktime((2026, 12, 14, 18, 30, 0, 0, 0, -1))
        self.assertEqual(L.day(stamp), "14. des.")


class TreadmillDataTests(unittest.TestCase):
    def test_energy_and_pulse_are_decoded_when_the_mill_sends_them(self):
        flags = 0x0004 | 0x0008 | 0x0010 | 0x0020 | 0x0040 | 0x0080 | 0x0100 | 0x0400
        data = struct.pack("<HH", flags, 1050) + (1234).to_bytes(3, "little") + struct.pack("<hh", 35, 20) \
            + struct.pack("<HH", 120, 0) + struct.pack("<BB", 57, 58) + struct.pack("<HHB", 245, 600, 10) \
            + struct.pack("<B", 148) + struct.pack("<H", 900)
        self.assertEqual(decode_treadmill_data(data), {"fart_kmh": 10.5, "distanse_m": 1234, "stigning_pct": 3.5,
                                                       "kcal": 245, "puls": 148})

    def test_missing_values_clear_the_old_ones(self):
        flags = 0x0080 | 0x0100
        data = struct.pack("<HH", flags, 800) + struct.pack("<HHB", 0xFFFF, 0xFFFF, 0xFF) + struct.pack("<B", 0)
        self.assertEqual(decode_treadmill_data(data), {"fart_kmh": 8.0, "kcal": None, "puls": None})

    def test_short_messages_give_what_is_there(self):
        self.assertEqual(decode_treadmill_data(struct.pack("<HH", 0x0100, 950)), {"fart_kmh": 9.5})
        self.assertEqual(decode_treadmill_data(struct.pack("<HHB", 0x0004, 950, 7)), {"fart_kmh": 9.5})
        self.assertEqual(decode_treadmill_data(b"\x00"), {})
        self.assertEqual(decode_treadmill_data(struct.pack("<H", 0x0001)), {})      # «mer kommer»: ingen fart


class OverlayGhostTests(CourseCase):
    def test_overlay_says_how_far_ahead_or_behind(self):
        st = self.state(1100.0)
        st.seg_left_m = 40.0
        plain = build(st, 20)
        st.ghost, st.ghost_name = even(9.0, 3000), "Forrige løp"
        panel = build(st, 20)
        self.assertEqual(len(panel.rows), len(plain.rows) + 1)
        self.assertEqual(panel.rows[-1], [("−0:44", "S", GREEN), ("110 m foran forrige løp", "S", DIM)])
        st.ghost, st.ghost_name = even(11.0, 3000), "Beste løp"
        text = build(st, 20).rows[-1]
        self.assertEqual(text[0], ("+0:36", "S", UP))
        self.assertEqual(text[1][0], "110 m bak beste løp")
        st.ghost = even(11.0, 3000, stop=800)        # ghosten kom ikke så langt: bare meter
        self.assertEqual(build(st, 20).rows[-1], [("300 m foran beste løp", "S", GREEN)])

    def test_no_ghost_row_before_the_belt_moves(self):
        st = self.state(0.0)
        st.elapsed, st.ghost = 0.0, even(9.0, 3000)
        self.assertFalse(any("forrige" in t.lower() or "ghost" in t.lower() for row in build(st, 20).rows
                             for t, _, _ in row))


class RunViewTests(CourseCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.no_net = mock.patch.object(Tiles, "get", return_value=None)     # ingen kartfliser fra nettet
        self.no_net.start()
        self.tiles = Tiles(self.tmp.name)
        self.views = []

    def tearDown(self):
        for v in self.views:
            v.close()
            v.deleteLater()
        self.tiles.deleteLater()
        qapp.processEvents()
        self.no_net.stop()
        self.tmp.cleanup()

    def view(self, st: State, runs=(), mode=G.LAST, size=(1280, 720), **kw) -> RunView:
        v = RunView(st, self.course, self.tiles, "topo", list(runs), mode, **kw)
        v.setAttribute(Qt.WA_DontShowOnScreen)
        v.resize(*size)
        self.views.append(v)
        return v

    def draw(self, v: RunView) -> QImage:
        img = QImage(v.width(), v.height(), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.black)
        p = QPainter(img)
        v.paint(p)                                  # feil i tegningen kommer ut her
        p.end()
        return img

    @staticmethod
    def key(v: RunView, key) -> None:
        v.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))

    def test_every_phase_can_be_drawn(self):
        runs = [even(9.0, 3000, start=time.time() - 86400), even(11.0, 3000, start=time.time() - 9 * 86400)]
        for phase, meters in (("connecting", 0), ("countdown", 0), ("starting", 0), ("running", 1), ("running", 1450),
                              ("running", 2990), ("done", 3000), ("stopped", 700), ("lost", 700), ("error", 700)):
            st = self.state(float(meters), phase=phase)
            st.countdown, st.message = 2.4, "Mølla ga ikke kontroll."
            if phase in ("connecting", "countdown", "starting"):
                st.elapsed, st.track = 0.0, []
            for mode, follow in ((G.LAST, True), (G.BEST, False), (G.OFF, True)):
                with self.subTest(phase=phase, meters=meters, mode=mode):
                    v = self.view(st, runs, mode, follow=follow)
                    img = self.draw(v)
                    self.assertNotEqual(img.pixelColor(40, 40).name(), "#000000")
                    self.assertEqual(st.ghost is not None, mode != G.OFF)

    def test_small_window_pace_and_extra_numbers(self):
        st = self.state(1450.0)
        st.data.update(puls=150, kcal=120)
        U.set_mode(U.PACE)
        try:
            for size in ((640, 400), (1024, 600), (2560, 1440)):
                with self.subTest(size=size):
                    self.draw(self.view(st, [even(9.0, 3000)], size=size))
            v = self.view(st, [])
            captions = [t[0] for t in v._tiles(L.snapshot(st, self.course))]
            self.assertIn("PULS", captions)
            self.assertIn("ENERGI", captions)
        finally:
            U.set_mode(U.KMH)
        st.data.update(puls=None, kcal=None)
        self.assertNotIn("PULS", [t[0] for t in v._tiles(L.snapshot(st, self.course))])

    def test_route_without_heights_or_with_two_points(self):
        flat = Route("Kort", [(59.9, 10.7, 12.0), (59.9 + 300 * LAT_M, 10.7, 12.0)])
        prof = flat.profile()
        segs = R.plan(flat, 9.0, prof=prof)
        run = R.RouteRun.of(flat, prof)
        st = State(segs=segs, route=run)
        st.phase, st.distance, st.elapsed, st.data = "running", 120.0, 48.0, {}
        v = RunView(st, L.Course.of(run, segs), self.tiles, "finnes-ikke")
        v.setAttribute(Qt.WA_DontShowOnScreen)
        v.resize(1280, 720)
        self.views.append(v)
        self.assertEqual(v.source, "topo")
        self.draw(v)

    def test_ghost_choice_follows_what_exists(self):
        st = self.state(500.0)
        real, sim = even(9.0, 3000, start=10), even(13.0, 3000, start=20, sim=True)
        v = self.view(st, [real, sim], G.BEST)
        self.assertIs(v.ghost, real)                 # testløp teller ikke i et vanlig løp
        self.assertIs(st.ghost, real)
        self.assertEqual(st.ghost_name, "Beste løp")
        v = self.view(st, [real, sim], G.BEST, sim=True)
        self.assertIs(v.ghost, sim)
        v = self.view(st, [], G.LAST)
        self.assertIsNone(v.ghost)
        self.assertIsNone(st.ghost)
        v = self.view(st, [real], "tull")
        self.assertEqual(v.mode, G.LAST)

    def test_keys(self):
        st = self.state(500.0)
        v = self.view(st, [even(9.0, 3000, start=10), even(11.0, 3000, start=5)], G.OFF)
        seen, closed, moved = [], [], []
        v.ghost_changed.connect(seen.append)
        v.closed.connect(lambda: closed.append(1))
        v.view_changed.connect(lambda: moved.append(1))
        for _ in range(3):
            self.key(v, Qt.Key_G)
        self.assertEqual(seen, [G.LAST, G.BEST, G.OFF])
        self.assertIsNone(st.ghost)
        self.assertEqual(v.seg_ghost.value(), G.OFF)
        self.assertTrue(v.follow)
        self.key(v, Qt.Key_M)
        self.assertFalse(v.follow)
        self.assertFalse(v.seg_map.value())
        zoom = v.zoom
        self.key(v, Qt.Key_Plus)
        self.assertEqual(v.zoom, zoom + 1)
        self.assertTrue(v.follow)                    # zoom gjelder kartet som følger deg
        for _ in range(30):
            self.key(v, Qt.Key_Plus)
        self.assertEqual(v.zoom, 18)                 # så langt går kartet fra Kartverket
        for _ in range(30):
            self.key(v, Qt.Key_Minus)
        self.assertEqual(v.zoom, 9)
        self.assertGreaterEqual(len(moved), 3)
        v.show()
        self.key(v, Qt.Key_Escape)
        qapp.processEvents()
        self.assertEqual(closed, [1])
        self.assertFalse(v.isVisible())
        v.close()
        self.assertEqual(closed, [1])                # sier fra én gang

    def test_g_skips_choices_without_runs(self):
        st = self.state(500.0)
        v = self.view(st, [], G.LAST)
        seen = []
        v.ghost_changed.connect(seen.append)
        self.key(v, Qt.Key_G)
        self.assertEqual(seen, [G.OFF])
        self.key(v, Qt.Key_G)
        self.assertEqual(seen, [G.OFF, G.OFF])

    def test_stop_button_asks_the_app(self):
        st = self.state(500.0)
        v = self.view(st)
        asked = []
        v.stop_requested.connect(lambda: asked.append(1))
        v.btn_stop.click()
        self.assertEqual(asked, [1])
        self.assertEqual(st.phase, "running")        # visningen stopper ingenting selv

    def test_verdict_after_the_run(self):
        st = self.state(3000.0, speed=10.0, phase="done")       # 1080 s
        st.track = rows(10.0, 1080.0)
        v = self.view(st, [])
        self.assertIn("Første fullførte", v._verdict(st)[0][0])
        v = self.view(st, [even(9.0, 3000, start=10, stop=900)])          # bare et avbrutt løp fra før
        self.assertIn("Første fullførte", v._verdict(st)[0][0])
        v = self.view(st, [even(9.0, 3000, start=10)])                    # 1200 s
        self.assertEqual(v._verdict(st)[0][0], "Ny bestetid! 2:00 raskere enn den forrige beste")
        v = self.view(st, [even(12.0, 3000, start=10), even(9.5, 3000, start=20)], G.LAST)
        self.assertEqual(v._verdict(st)[0][0], "0:57 raskere enn forrige løp")
        v = self.view(st, [even(12.0, 3000, start=10), even(9.5, 3000, start=20)], G.BEST)
        self.assertEqual(v._verdict(st)[0][0], "3:00 saktere enn beste løp")
        v = self.view(st, [even(12.0, 3000, start=10)], G.OFF)
        self.assertEqual(v._verdict(st)[0][0], "3:00 saktere enn beste løp")

    def test_panels_are_drawn_once_and_reused(self):
        st = self.state(1450.0)
        v = self.view(st, [even(9.0, 3000)])
        self.draw(v)
        count, base = len(v._panels), v._base_pm
        self.assertGreater(count, 5)
        self.draw(v)
        self.assertEqual(len(v._panels), count)
        self.assertIs(v._base_pm, base)              # kartet tegnes ikke på nytt når ingenting har flyttet seg
        self.tiles.loaded += 1                       # en ny flis er kommet
        self.draw(v)
        self.assertIsNot(v._base_pm, base)


class AppTests(unittest.TestCase):
    """Hele veien: start ei rute i testmodus, se at visningen kommer, og at løpet huskes til neste gang."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        shown = []

        def fake_open(view, screen=None):           # ikke ekte fullskjerm mens testene går
            view.setAttribute(Qt.WA_DontShowOnScreen)
            view.resize(1280, 720)
            view.show()
            shown.append(view)

        self.shown = shown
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
        self.app = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.app.toast = lambda *a, **k: None
        self.gpx = os.path.join(self.tmp.name, "Rett fram.gpx")
        R.save_gpx(straight(600.0), self.gpx)
        self.assertTrue(self.app.page_route.open_file(self.gpx))
        self.app.nav.set_current(appmod.PAGE_ROUTE)
        self.app.sw_sim.setChecked(True)                    # testmodus
        self.app.settings.update(sim_factor=60, delay=0, minimize=False, route_speed=12.0,
                                 activity_dir=os.path.join(self.tmp.name, "akt"))
        self.app.page_route.st_speed.set_speed(12.0)

    def tearDown(self):
        a = self.app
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
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def wait(self, cond, secs=20.0):
        end = time.monotonic() + secs
        while not cond() and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.01)
        self.assertTrue(cond())

    def finish(self):
        a = self.app
        self.wait(lambda: a.state.finished, 40)
        a._poll()

    def history(self) -> dict:
        folder = self.app.ghost_dir()
        self.assertEqual(os.path.dirname(folder), os.path.join(self.tmp.name, "lop"))
        names = os.listdir(folder)
        self.assertEqual(len(names), 1)
        with open(os.path.join(folder, names[0]), encoding="utf-8") as f:
            return json.load(f)

    def test_overlay_is_the_default_and_the_view_can_be_opened_while_running(self):
        a = self.app
        self.assertEqual(a.settings["route_view"], "overlay")
        self.assertTrue(a.btn_full.isHidden())
        a.start_run()
        self.assertIsNone(a.runview)
        self.assertFalse(a.overlay.hidden)
        self.wait(lambda: a.state.phase == "running")
        a._poll()
        self.assertFalse(a.btn_full.isHidden())
        a.btn_full.click()                                  # knappen i bunnlinja
        self.assertIsNotNone(a.runview)
        self.assertTrue(a.overlay.hidden)
        self.assertFalse(a.overlay.isVisible())
        a.toggle_runview()                                  # F11
        self.assertIsNone(a.runview)
        self.assertFalse(a.overlay.hidden)
        self.assertTrue(a.overlay.isVisible())
        self.finish()
        self.assertTrue(a.btn_full.isHidden())
        a.toggle_runview()                                  # ingenting å vise når løpet er over
        self.assertIsNone(a.runview)

    def test_fullscreen_choice_opens_the_view_and_the_run_is_remembered(self):
        a = self.app
        page = a.page_route
        page.seg_view.set_value("full", emit=True)
        self.assertEqual(a.settings["route_view"], "full")
        page.show_history()
        self.assertIn("Ingen tidligere løp", page.lbl_ghost.text())
        a.start_run()
        v = a.runview
        self.assertEqual(self.shown, [v])
        self.assertTrue(a.overlay.hidden)
        self.assertIsNone(v.ghost)
        self.assertTrue(v.sim)
        self.assertEqual(v.course.name, "Rett fram")
        self.finish()
        self.assertEqual(a.state.phase, "done")
        data = self.history()
        run = data["runs"][0]
        self.assertEqual((run["complete"], run["sim"]), (True, True))
        self.assertAlmostEqual(run["meters"], 600, delta=1)
        self.assertAlmostEqual(run["seconds"], 180, delta=8)
        self.assertEqual(data["name"], "Rett fram")
        self.assertIn("1 løp av denne ruta", page.lbl_ghost.text())
        self.assertFalse(os.path.exists(a.activity_dir()))  # testmodus gir fortsatt ingen FIT-fil

        v.close()                                           # Esc
        self.assertIsNone(a.runview)
        if a.overlay:
            a.overlay.finish(notify=False)
        page.st_speed.set_speed(14.0)
        a.start_run()                                       # løp nummer to: nå finnes en ghost
        v2 = a.runview
        self.assertIsNot(v2, v)
        self.assertIsNotNone(v2.ghost)
        self.assertIs(a.state.ghost, v2.ghost)
        self.assertEqual(a.state.ghost_name, "Forrige løp")
        self.assertAlmostEqual(v2.ghost.seconds, run["seconds"], delta=0.1)
        self.finish()
        self.assertEqual(len(self.history()["runs"]), 2)
        self.assertIn("Ny bestetid", v2._verdict(a.state)[0][0])
        self.assertIn("2 løp av denne ruta", page.lbl_ghost.text())
        a.sw_sim.setChecked(False)                          # uten testmodus teller ikke testløpene
        self.assertIn("Ingen tidligere løp", page.lbl_ghost.text())

    def test_choices_made_in_the_view_are_kept(self):
        a = self.app
        a.settings["route_view"] = "full"
        a.start_run()
        v = a.runview
        v.set_ghost(G.BEST)
        self.assertEqual(a.settings["ghost"], G.BEST)
        self.assertEqual(a.page_route.seg_ghost.value(), G.BEST)
        v.set_follow(False)
        v.zoom_by(-2)
        self.assertEqual((a.settings["run_follow"], a.settings["run_zoom"]), (True, 14))
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["ghost"], G.BEST)
        v.btn_stop.click()                                  # Stopp i visningen stopper løpet
        self.finish()
        self.assertEqual(a.state.phase, "stopped")
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "lop")))    # for kort til å huskes

    def test_summary_waits_until_the_view_is_closed(self):
        a = self.app
        a.settings["route_view"] = "full"
        a.show()
        try:
            with mock.patch.object(a, "_should_save", return_value=True), \
                    mock.patch.object(a, "_show_summary") as summary:
                a.start_run()
                self.finish()
                self.assertIsNotNone(a.summary)
                for _ in range(3):
                    a._poll()
                    qapp.processEvents()
                summary.assert_not_called()
                a.runview.close()
                a._poll()
                qapp.processEvents()
                summary.assert_called_once()
        finally:
            a.hide()

    def test_workouts_and_preview_have_no_view_and_no_ghost(self):
        a = self.app
        a.settings["route_view"] = "full"
        a.start_run(demo=True)
        self.assertIsNone(a.runview)
        self.assertIsNone(a.history)
        a.stop_run()
        self.wait(lambda: not a.running)
        a.overlay.finish(notify=False)
        a.nav.set_current(appmod.PAGE_EDIT)
        a.start_run()
        self.assertIsNone(a.runview)
        self.assertIsNone(a.state.ghost)
        a._poll()
        self.assertTrue(a.btn_full.isHidden())

    def test_settings_edited_by_hand_fall_back(self):
        with open(appmod.SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump({"route_view": "kino", "ghost": 7, "run_zoom": 99}, f)
        s = self.app._load_settings()
        self.assertEqual((s["route_view"], s["ghost"], s["run_zoom"]), ("overlay", G.LAST, 19))


if __name__ == "__main__":
    unittest.main()
