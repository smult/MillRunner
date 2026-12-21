"""Tester redigering av økta uten grensesnitt, og hva overlayet velger å vise."""
import unittest

from millrunner import editing
from millrunner.engine import State
from millrunner.overlay import DOWN, GREEN, INC, UP, build
from millrunner.workout import Repeat, Segment, Step, Workout


def workout() -> Workout:
    return Workout("t", [Step("A", "min", 1, 8), Repeat(2, [Step("B", "min", 2, 10), Step("C", "m", 300, 6)]),
                         Step("D", "min", 1, 8)])


class EditingTests(unittest.TestCase):
    def test_segment_paths_follow_segments(self):
        w = workout()
        paths = editing.segment_paths(w)
        self.assertEqual(paths, [(0,), (1, 0), (1, 1), (1, 0), (1, 1), (2,)])
        self.assertEqual(len(paths), len(w.segments()))

    def test_group_error(self):
        w = workout()
        self.assertIsNone(editing.group_error(w, [(0,)]))
        self.assertIn("Marker", editing.group_error(w, []))
        self.assertIn("øverste nivå", editing.group_error(w, [(1, 0)]))
        self.assertIn("øverste nivå", editing.group_error(w, [(0,), (1,)]))
        self.assertIn("etter hverandre", editing.group_error(Workout("x", [Step(), Step(), Step()]), [(0,), (2,)]))

    def test_delete_child_and_parent_together(self):
        w = workout()
        self.assertEqual(editing.delete(w, [(1,), (1, 0)]), (1,))
        self.assertEqual([s.name for s in w.items], ["A", "D"])

    def test_delete_everything(self):
        w = workout()
        self.assertIsNone(editing.delete(w, [(0,), (1,), (2,)]))
        self.assertEqual(w.items, [])

    def test_move_stops_at_edges(self):
        w = workout()
        self.assertIsNone(editing.move(w, (0,), -1))
        self.assertIsNone(editing.move(w, (2,), 1))
        self.assertEqual(editing.move(w, (0,), 1), (1,))
        self.assertIsInstance(w.items[0], Repeat)


SEGS = [Segment("Opp", "min", 5, 8, 1), Segment("Løp", "min", 8, 10, None), Segment("Gå", "m", 300, 6, 0),
        Segment("Ned", "min", 5, 6, 2)]


def running(**kw) -> State:
    s = State(segs=SEGS, phase="running")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def texts(panel) -> str:
    return " | ".join(t for row in panel.rows for t, _, _ in row)


class OverlayTests(unittest.TestCase):
    def test_minimized_is_one_quiet_row(self):
        p = build(running(idx=1, seg_left=200, seg_elapsed=280, seg_frac=0.58), 20)
        self.assertEqual(len(p.rows), 1)
        self.assertIn("10,0 km/t", texts(p))
        self.assertIn("3:20", texts(p))
        self.assertIsNone(p.tint)

    def test_minimized_warns_when_treadmill_lags(self):
        p = build(running(idx=1, seg_left=200, seg_elapsed=280, data={"fart_kmh": 8.4}), 20)
        self.assertIn("Mølla går 8,4 km/t", texts(p))

    def test_alert_shows_what_comes_next(self):
        up = build(running(idx=0, seg_left=12, seg_elapsed=288), 20)
        self.assertEqual(up.tint, UP)
        self.assertIn("▲ | 10,0 km/t | Løp", texts(up))
        down = build(running(idx=1, seg_left=12, seg_elapsed=468), 20)
        self.assertEqual(down.tint, DOWN)
        self.assertIn("Stigning → 0 %", texts(down))      # stigningen endres også
        incline = build(running(idx=2, seg_left=12, seg_left_m=20, seg_elapsed=168), 20)
        self.assertEqual(incline.tint, INC)               # samme fart, bare stigning
        self.assertIn("20 m", texts(incline))
        self.assertAlmostEqual(up.bar[0], 12 / 20)

    def test_alert_flashes_in_final_seconds(self):
        strengths = {build(running(idx=0, seg_left=t, seg_elapsed=290), 20).strength for t in (4.9, 4.4, 3.9, 3.4)}
        self.assertEqual(len(strengths), 2)

    def test_last_segment_counts_down_to_finish(self):
        p = build(running(idx=3, seg_left=9, seg_elapsed=291), 20)
        self.assertIn("Ferdig om", texts(p))
        self.assertEqual(p.tint, GREEN)

    def test_new_segment_is_announced(self):
        p = build(running(idx=1, seg_left=478, seg_elapsed=2), 20)
        self.assertIn("NÅ | Løp", texts(p))
        self.assertEqual(p.tint, UP)

    def test_status_panels(self):
        for phase, word in (("connecting", "Kobler"), ("done", "Ferdig"), ("lost", "Mistet"), ("stopped", "stoppet")):
            self.assertIn(word, texts(build(State(segs=SEGS, phase=phase), 20)))
        long = build(State(segs=SEGS, phase="error", message="x " * 200), 20)
        self.assertEqual(len(long.rows), 4)               # overskrift + høyst tre linjer
        self.assertIn("3", texts(build(State(segs=SEGS, phase="countdown", countdown=2.1), 20)))


if __name__ == "__main__":
    unittest.main()
