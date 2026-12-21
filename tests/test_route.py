"""Tester ruter: GPX, høydeprofil, planen mølla får, og kjøring der farten holdes og stigningen følger terrenget."""
import asyncio
import os
import tempfile
import unittest

from millrunner import route as R
from millrunner.engine import State, run_workout
from millrunner.ftms import SimulatedTreadmill
from millrunner.overlay import DOWN, UP, build
from millrunner.route import Route, RouteRun, fit_incline, haversine, plan

LAT_M = 1 / 111_195   # grader breddegrad per meter


def straight(heights: list[float], spacing: float = 100.0) -> Route:
    """Rett nordover med gitt høyde for hvert punkt."""
    return Route("Test", [(60.0 + n * spacing * LAT_M, 10.0, h) for n, h in enumerate(heights)])


def hill() -> Route:
    """1 km flatt, 1 km opp 5 %, 1 km ned 5 %."""
    return straight([100.0] * 11 + [100 + 5 * n for n in range(1, 11)] + [150 - 5 * n for n in range(1, 11)])


class GeometryTests(unittest.TestCase):
    def test_haversine(self):
        self.assertAlmostEqual(haversine((60, 10), (61, 10)), 111_195, delta=50)
        self.assertAlmostEqual(haversine((60, 10), (60, 11)), 111_195 / 2, delta=100)   # cos(60°) = 0,5

    def test_distance_and_position(self):
        r = hill()
        self.assertAlmostEqual(r.meters, 3000, delta=2)
        lat, lon = r.position_at(1500)
        self.assertAlmostEqual(lat, 60 + 1500 * LAT_M, places=5)
        self.assertEqual(r.position_at(99999), (r.points[-1][0], r.points[-1][1]))

    def test_densify_keeps_corners_and_spacing(self):
        pts = R.densify([(60.0, 10.0), (60.0 + 1000 * LAT_M, 10.0), (60.0 + 1000 * LAT_M, 10.01)], 25)
        self.assertEqual((pts[0][:2], pts[-1][:2]), ((60.0, 10.0), (60.0 + 1000 * LAT_M, 10.01)))
        self.assertIn((60.0 + 1000 * LAT_M, 10.0, None), pts)
        self.assertLessEqual(max(haversine(a, b) for a, b in zip(pts, pts[1:])), 25.5)

    def test_thin_limits_point_count(self):
        dense = [(60.0 + n * LAT_M, 10.0, 100.0) for n in range(5000)]   # ett punkt per meter
        out = R.thin(dense, 15, 200)
        self.assertLessEqual(len(out), 200)
        self.assertEqual((out[0], out[-1]), (dense[0], dense[-1]))


class ProfileTests(unittest.TestCase):
    def test_profile_and_stats(self):
        r = hill()
        prof = r.profile()
        self.assertAlmostEqual(prof.total, 3000, delta=2)
        self.assertAlmostEqual(prof.ele_at(500), 100, delta=0.5)
        self.assertAlmostEqual(prof.grade_at(1500), 5, delta=0.3)
        self.assertAlmostEqual(prof.grade_at(2500), -5, delta=0.3)
        st = r.stats(prof)
        self.assertAlmostEqual(st.ascent, 50, delta=4)      # glattingen runder av toppen litt
        self.assertAlmostEqual(st.descent, 50, delta=4)
        self.assertAlmostEqual(st.steepest, 5, delta=0.3)

    def test_smoothing_removes_gps_noise(self):
        noisy = straight([100 + (3 if n % 2 else -3) for n in range(200)], spacing=10)   # flatt, ±3 m støy
        self.assertLess(noisy.stats().ascent, 15)            # rå sum ville vært rundt 600 m
        self.assertLess(noisy.stats().steepest, 2)

    def test_no_elevation_gives_empty_profile(self):
        r = Route("x", [(60.0, 10.0, None), (60.01, 10.0, None)])
        self.assertFalse(r.has_elevation)
        self.assertEqual(r.profile().total, 0)
        self.assertEqual(plan(r, 10), [])


class PlanTests(unittest.TestCase):
    def test_plan_follows_terrain(self):
        segs = plan(hill(), 10)
        self.assertAlmostEqual(sum(s.length for s in segs), 3000, delta=2)
        self.assertTrue(all(s.unit == "m" and s.speed == 10 and s.incline is not None for s in segs))
        self.assertEqual(segs[0].incline, 0)
        self.assertGreater(segs[0].length, 800)              # like biter er slått sammen
        self.assertEqual(max(s.incline for s in segs), 5)
        self.assertEqual(segs[-1].incline, 0)                # nedover kjøres flatt
        self.assertGreater(segs[-1].length, 800)
        self.assertTrue(all(a.incline != b.incline for a, b in zip(segs, segs[1:])))

    def test_max_and_scale(self):
        steep = straight([100 + 20 * n for n in range(11)])  # 20 %
        self.assertEqual({s.incline for s in plan(steep, 8, max_incline=12)}, {12})
        self.assertEqual({s.incline for s in plan(steep, 8, max_incline=15, scale=0.5)}, {10})

    def test_fit_incline(self):
        self.assertEqual(fit_incline(4.5, None), 4.5)
        self.assertEqual(fit_incline(4.5, (0, 12, 1)), 4)    # Python runder 4,5 til nærmeste partall
        self.assertEqual(fit_incline(5.5, (0, 12, 1)), 6)
        self.assertEqual(fit_incline(14, (0, 12, 0.5)), 12)
        self.assertEqual(fit_incline(4.5, (0, 0, 0)), 4.5)   # tullete område fra mølla ignoreres

    def test_run_info_shape(self):
        info = RouteRun.of(hill(), hill().profile(), points=31)
        self.assertEqual(len(info.shape), 31)
        self.assertAlmostEqual(info.shape[0], 0, delta=0.02)
        self.assertGreater(max(info.shape), 0.9)
        flat = straight([100.0] * 11)
        self.assertEqual(max(RouteRun.of(flat, flat.profile()).shape), 0)


class GpxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name: str, text: str | None = None) -> str:
        p = os.path.join(self.tmp.name, name)
        if text is not None:
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        return p

    def test_roundtrip_with_waypoints(self):
        r = Route("Æ & <Ø>", [(60.0, 10.0, 100.0), (60.001, 10.002, 104.5)], [(60.0, 10.0), (60.001, 10.002)])
        p = self.path("a.gpx")
        R.save_gpx(r, p, waypoints=True)
        back = R.load_gpx(p)
        self.assertEqual((back.name, back.points, back.waypoints), (r.name, r.points, r.waypoints))
        R.save_gpx(r, p)
        self.assertEqual(R.load_gpx(p).waypoints, [])

    def test_track_without_namespace_or_elevation(self):
        p = self.path("Morgentur.gpx", '<gpx><trk><trkseg><trkpt lat="60" lon="10"><ele>5</ele></trkpt>'
                                       '<trkpt lat="60.01" lon="10"/></trkseg></trk></gpx>')
        r = R.load_gpx(p)
        self.assertEqual(r.name, "Morgentur")                # navn fra fila når løypa ikke har navn
        self.assertEqual([pt[2] for pt in r.points], [None, None])   # delvis høyde brukes ikke

    def test_route_points_and_errors(self):
        p = self.path("r.gpx", '<gpx xmlns="http://www.topografix.com/GPX/1/1"><rte><name>Plan</name>'
                               '<rtept lat="60" lon="10"/><rtept lat="60.01" lon="10"/></rte></gpx>')
        self.assertEqual((R.load_gpx(p).name, len(R.load_gpx(p).points)), ("Plan", 2))
        with self.assertRaises(ValueError):
            R.load_gpx(self.path("tom.gpx", "<gpx></gpx>"))
        with self.assertRaises(ValueError):
            R.load_gpx(self.path("tull.gpx", "ikke xml"))


class RecordingMill(SimulatedTreadmill):
    def __init__(self):
        super().__init__(log=lambda m: None)
        self.speeds, self.inclines = [], []

    async def incline_range(self):
        return (0.0, 12.0, 1.0)

    async def set_speed(self, kmh):
        self.speeds.append(kmh)
        return await super().set_speed(kmh)

    async def set_incline(self, pct):
        self.inclines.append(pct)
        return await super().set_incline(pct)


class RouteRunTests(unittest.TestCase):
    def test_route_holds_speed_and_follows_incline(self):
        r = straight([100.0] * 4 + [100 + 4.5 * n for n in range(1, 4)] + [113.5] * 3)   # 900 m, bakke på 4,5 %
        prof = r.profile(smooth=0)
        segs = plan(r, 12, prof=prof)
        self.assertEqual([s.incline for s in segs], [0, 4.5, 0])
        state = State(segs=segs, route=RouteRun.of(r, prof))
        mill = RecordingMill()
        asyncio.run(run_workout(mill, segs, state, delay=0, timescale=60, log=lambda m: None, hold_speed=True))
        self.assertEqual(state.phase, "done")
        self.assertEqual(mill.speeds, [12])                  # farten settes én gang
        self.assertEqual(mill.inclines, [0, 4, 0])           # 4,5 % tilpasset mølla sitt trinn på 1 %
        self.assertAlmostEqual(state.distance, 900, delta=25)

    def test_intervals_still_set_speed_every_segment(self):
        r = straight([100.0] * 3 + [110.0, 120.0])
        segs = plan(r, 12, prof=r.profile(smooth=0))
        mill = RecordingMill()
        asyncio.run(run_workout(mill, segs, State(segs=segs), delay=0, timescale=60, log=lambda m: None))
        self.assertEqual(len(mill.speeds), len(segs))
        self.assertEqual(mill.inclines, [s.incline for s in segs])   # uten rute sendes stigningen som planlagt

    def test_overlay_shows_route(self):
        r = hill()
        prof = r.profile()
        segs = plan(r, 10, prof=prof)
        st = State(segs=segs, route=RouteRun.of(r, prof), phase="running", idx=0, distance=400.0,
                   seg_left_m=segs[0].length - 400, total_left=936.0)
        p = build(st, 20)
        text = " | ".join(t for row in p.rows for t, _, _ in row)
        self.assertIn("0,40 / 3,00 km", text)
        self.assertIn("▲", text)                             # neste bit er brattere
        self.assertEqual(p.rows[-1][0][2], UP)
        self.assertAlmostEqual(p.profile[1], 400 / prof.total, places=3)
        st.idx, st.distance = len(segs) - 2, 2000.0
        self.assertEqual(build(st, 20).rows[-1][0][2], DOWN)  # siste bakke går over i flatt
        st.idx = len(segs) - 1
        self.assertIn("Mål om", build(st, 20).rows[-1][0][0])


if __name__ == "__main__":
    unittest.main()
