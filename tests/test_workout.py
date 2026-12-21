import asyncio
import os
import tempfile
import unittest

from millrunner.engine import State, run_workout
from millrunner.ftms import SimulatedTreadmill, decode_treadmill_data
from millrunner.workout import Repeat, Step, Workout, load_txt, parse_minutes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class WorkoutTests(unittest.TestCase):
    def test_parse_minutes(self):
        self.assertEqual(parse_minutes("5"), 5)
        self.assertEqual(parse_minutes("5,5"), 5.5)
        self.assertEqual(parse_minutes("5:30"), 5.5)
        self.assertEqual(parse_minutes("90s"), 1.5)

    def test_repeat_flattening_and_summary(self):
        w = Workout("x", [Step("Opp", "min", 5, 8),
                          Repeat(3, [Step("Løp", "min", 8, 10), Step("Gå", "m", 200, 6)]),
                          Step("Ned", "min", 5, 8)])
        segs = w.segments()
        self.assertEqual(len(segs), 1 + 3 * 2 + 1)
        self.assertEqual(segs[1].name, "Løp 1/3")
        self.assertEqual(segs[6].name, "Gå 3/3")
        secs, meters = w.summary()
        self.assertAlmostEqual(secs, 600 + 3 * (480 + 120) + 0, delta=1)  # 200 m i 6 km/t = 120 s
        self.assertAlmostEqual(meters, 8 / 3.6 * 600 + 3 * (10 / 3.6 * 480 + 200), delta=1)

    def test_json_roundtrip(self):
        w = Workout("Test", [Repeat(2, [Step("A", "m", 400, 13, 2.5)]), Step("B", "min", 1.5, 6)])
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.millrunner.json")
            w.save(p)
            self.assertEqual(Workout.load(p), w)

    def test_examples_load(self):
        d = os.path.join(ROOT, "eksempler")
        files = [f for f in os.listdir(d) if f.endswith(".millrunner.json")]
        self.assertGreaterEqual(len(files), 15)
        for f in files:
            w = Workout.load(os.path.join(d, f))
            self.assertTrue(w.segments(), f)

    def test_old_txt_format(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "okt.txt")
            with open(p, "w", encoding="utf-8-sig") as f:
                f.write("# kommentar\n5:00 8 Oppvarming\n8:00 10,2 2% Løp 1\n")
            w = load_txt(p)
        self.assertEqual(w.items, [Step("Oppvarming", "min", 5, 8, None), Step("Løp 1", "min", 8, 10.2, 2)])

    def test_decode(self):
        d = decode_treadmill_data(bytes.fromhex("0c00f40164000014000b00"))
        self.assertEqual(d, {"fart_kmh": 5.0, "distanse_m": 100, "stigning_pct": 2.0})


class EngineTests(unittest.TestCase):
    def test_simulated_run(self):
        w = Workout("x", [Step("Opp", "min", 0.5, 8), Repeat(2, [Step("Drag", "m", 100, 12, 2)])])
        segs = w.segments()
        state = State(segs=segs)
        mill = SimulatedTreadmill(log=lambda m: None)
        asyncio.run(run_workout(mill, segs, state, delay=0, timescale=50, log=lambda m: None))
        self.assertEqual(state.phase, "done")
        self.assertAlmostEqual(state.distance, 8 / 3.6 * 30 + 200, delta=15)
        self.assertEqual(mill.data["stigning_pct"], 2)
        self.assertEqual(mill.data["fart_kmh"], 0)  # stoppet til slutt


if __name__ == "__main__":
    unittest.main()
