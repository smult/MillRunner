"""Tester at farten faktisk kommer fram til ei mølle som oppfører seg som en ekte (treg start, tapte kommandoer)."""
import asyncio
import unittest
from unittest import mock

from millrunner import engine
from millrunner.engine import State, run_workout
from millrunner.workout import Segment


class RealisticMill:
    """
    Som mange FTMS-møller: etter Start teller den ned selv, starter beltet på laveste fart, og fart som sendes
    før beltet går (eller rett etterpå) blir borte.

    countdown   sekunder fra Start til beltet går (None: det starter aldri)
    deaf        sekunder etter at beltet går der fartskommandoer fortsatt ikke virker
    answer_ok   hva mølla svarer på en kommando den ikke utfører (noen svarer OK likevel)
    """
    simulated = False

    def __init__(self, countdown: float | None = 0.3, deaf: float = 0.0, answer_ok: bool = True,
                 obeys: bool = True):
        self.countdown, self.deaf, self.answer_ok, self.obeys = countdown, deaf, answer_ok, obeys
        self.data = {"fart_kmh": 0.0}
        self.connected = True
        self.sent: list[tuple[float, bool]] = []   # (fart, utført)
        self.inclines: list[float] = []
        self.top = 0.0
        self.belt_at: float | None = None

    async def connect(self): pass
    async def speed_range(self): return (1.0, 20.0)
    async def incline_range(self): return (0.0, 12.0, 0.5)
    async def request_control(self): return True
    async def disconnect(self): pass

    async def start(self):
        loop = asyncio.get_running_loop()
        if self.countdown is not None:
            loop.call_later(self.countdown, self._go, loop)
        return True

    def _go(self, loop) -> None:
        self.belt_at = loop.time()
        self.data["fart_kmh"] = 1.0

    async def set_speed(self, kmh):
        now = asyncio.get_running_loop().time()
        done = self.obeys and self.belt_at is not None and now - self.belt_at >= self.deaf
        self.sent.append((kmh, done))
        if done:
            self.data["fart_kmh"] = kmh
            self.top = max(self.top, kmh)
        return done or self.answer_ok

    async def set_incline(self, pct):
        self.inclines.append(pct)
        return True

    async def stop(self):
        self.data["fart_kmh"] = 0.0


def run(mill, segs, hold_speed=False, state=None):
    logs: list[str] = []
    state = state or State(segs=segs)
    with mock.patch.object(engine, "BELT_WAIT", 1.0), mock.patch.object(engine, "RETRY_SECS", 0.2), \
            mock.patch.object(engine, "RETRIES", 3):
        asyncio.run(run_workout(mill, segs, state, delay=0, log=logs.append, hold_speed=hold_speed))
    return state, logs


SHORT = [Segment("Oppvarming", "min", 0.02, 8.0, None)]      # 1,2 sekunder


class SpeedArrivesTests(unittest.TestCase):
    def test_waits_for_belt_before_sending_speed(self):
        mill = RealisticMill(countdown=0.3)
        state, logs = run(mill, SHORT)
        self.assertEqual(state.phase, "done")
        self.assertEqual(mill.sent, [(8.0, True)])            # sendt én gang, etter at beltet gikk
        self.assertEqual(mill.top, 8.0)

    def test_resends_when_mill_says_ok_but_ignores(self):
        mill = RealisticMill(countdown=0.1, deaf=0.3)
        state, logs = run(mill, SHORT)
        self.assertEqual(mill.top, 8.0)
        self.assertEqual(mill.sent[0], (8.0, False))
        self.assertEqual(mill.sent[-1], (8.0, True))
        self.assertTrue(any("Sender på nytt" in m for m in logs))

    def test_resends_when_mill_rejects(self):
        mill = RealisticMill(countdown=0.1, deaf=0.3, answer_ok=False)
        run(mill, SHORT)
        self.assertEqual(mill.top, 8.0)

    def test_route_speed_arrives_and_is_then_left_alone(self):
        """Rute: farten settes bare ved start. Den skal fram selv om første forsøk blir borte, men ikke mases om."""
        segs = [Segment("Flatt", "m", 2.0, 8.0, 0.0), Segment("Bakke", "m", 2.0, 8.0, 3.0)]
        mill = RealisticMill(countdown=0.1, deaf=0.3)
        state, _ = run(mill, segs, hold_speed=True)
        self.assertEqual(state.phase, "done")
        self.assertEqual(mill.top, 8.0)
        self.assertEqual(sum(1 for _, done in mill.sent if done), 1)
        self.assertEqual(mill.inclines, [0.0, 3.0])

    def test_manual_change_on_mill_is_not_overridden(self):
        mill = RealisticMill(countdown=0.05)
        segs = [Segment("Løp", "min", 0.03, 8.0, None)]

        async def go():
            state = State(segs=segs)
            task = asyncio.create_task(run_workout(mill, segs, state, delay=0, log=lambda m: None))
            await asyncio.sleep(0.6)
            mill.data["fart_kmh"] = 6.0          # løperen trykker ned farten på mølla
            await task

        with mock.patch.object(engine, "RETRY_SECS", 0.2):
            asyncio.run(go())
        self.assertEqual(mill.sent, [(8.0, True)])

    def test_gives_up_and_says_so(self):
        mill = RealisticMill(countdown=0.05, obeys=False)
        state, logs = run(mill, SHORT)
        self.assertEqual(state.phase, "done")
        self.assertEqual(len(mill.sent), 4)                    # første forsøk + 3 nye
        self.assertTrue(any("følger ikke farten 8 km/t" in m and "går 1 km/t" in m for m in logs))

    def test_belt_never_starts(self):
        mill = RealisticMill(countdown=None)
        state, logs = run(mill, SHORT)
        self.assertEqual(state.phase, "done")
        self.assertTrue(any("Trykk Start på mølla" in m for m in logs))

    def test_each_interval_gets_its_speed(self):
        segs = [Segment("Rolig", "min", 0.01, 8.0, None), Segment("Drag", "min", 0.01, 12.0, 1.0),
                Segment("Rolig", "min", 0.01, 6.0, None)]
        mill = RealisticMill(countdown=0.1)
        run(mill, segs)
        self.assertEqual(mill.sent, [(8.0, True), (12.0, True), (6.0, True)])

    def test_overlay_and_status_know_the_starting_phase(self):
        from millrunner.overlay import build
        panel = build(State(segs=SHORT, phase="starting"), 20)
        self.assertIn("Mølla starter", " | ".join(t for row in panel.rows for t, _, _ in row))


class SkipTests(unittest.TestCase):
    SEGS = [Segment("Rolig", "min", 0.05, 8.0, None), Segment("Drag", "min", 0.05, 12.0, 1.0),
            Segment("Rolig", "min", 0.05, 6.0, None)]        # 3 sekunder hver

    def drive(self, segs, presses, hold_speed=False):
        """Kjører økta og «trykker» hopp på de oppgitte tidspunktene (sekunder etter start)."""
        from millrunner.ftms import SimulatedTreadmill
        mill = SimulatedTreadmill(log=lambda m: None)
        state = State(segs=segs)
        logs: list[str] = []
        seen = []

        async def go():
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            task = asyncio.create_task(run_workout(mill, segs, state, delay=0, log=logs.append,
                                                   hold_speed=hold_speed))
            for at in presses:
                await asyncio.sleep(max(0.0, t0 + at - loop.time()))
                state.skip = True
                await asyncio.sleep(0.25)
                seen.append(state.idx)
            await task
            return loop.time() - t0

        return state, asyncio.run(go()), seen, logs

    def test_skip_jumps_to_next_part(self):
        state, took, seen, logs = self.drive(self.SEGS, [0.5])
        self.assertEqual(seen, [1])                           # var i del 0, er nå i del 1
        self.assertEqual(state.phase, "done")
        self.assertLess(took, 7.5)                            # 0,5 + 3 + 3 i stedet for 9
        self.assertGreater(took, 6.0)
        self.assertTrue(any("Hopper over resten av «Rolig»" in m for m in logs))
        self.assertEqual([i for i, _, _ in state.laps], [0, 1, 2])
        self.assertAlmostEqual(state.laps[1][1], 0.5, delta=0.3)   # del 2 startet da vi hoppet

    def test_skip_on_last_part_ends_the_workout(self):
        state, took, _, _ = self.drive(self.SEGS[:1], [0.5])
        self.assertEqual(state.phase, "done")
        self.assertLess(took, 1.5)

    def test_skip_does_nothing_on_a_route(self):
        segs = [Segment("Flatt", "m", 5.0, 8.0, 0.0), Segment("Bakke", "m", 3.0, 8.0, 3.0)]
        state, took, seen, _ = self.drive(segs, [0.3], hold_speed=True)
        self.assertEqual(seen, [0])
        self.assertFalse(state.skip)
        self.assertAlmostEqual(state.distance, 8.0, delta=0.5)


class StartTimingTests(unittest.TestCase):
    def timeline(self, mill, delay, lead):
        """(når Start ble sendt, når økta begynte å gå), sekunder etter at nedtellingen startet."""
        state = State(segs=SHORT)
        marks = {}
        real_start = mill.start

        async def go():
            loop = asyncio.get_running_loop()
            t0 = loop.time()

            async def start():
                marks["start"] = loop.time() - t0
                return await real_start()

            mill.start = start
            task = asyncio.create_task(run_workout(mill, SHORT, state, delay=delay, log=lambda m: None, lead=lead))
            while state.phase != "running" and not task.done():
                await asyncio.sleep(0.01)
            marks["running"] = loop.time() - t0
            await task

        asyncio.run(go())
        return marks["start"], marks["running"]

    def test_without_lead_the_mill_counts_down_after_ours(self):
        start, running = self.timeline(RealisticMill(countdown=0.4), delay=0.8, lead=0)
        self.assertAlmostEqual(start, 0.8, delta=0.15)
        self.assertAlmostEqual(running, 1.2, delta=0.2)

    def test_lead_sends_start_early_so_both_reach_zero_together(self):
        start, running = self.timeline(RealisticMill(countdown=0.4), delay=0.8, lead=0.4)
        self.assertAlmostEqual(start, 0.4, delta=0.15)
        self.assertAlmostEqual(running, 0.8, delta=0.2)

    def test_belt_running_early_ends_the_countdown(self):
        start, running = self.timeline(RealisticMill(countdown=0.1), delay=1.0, lead=0.6)
        self.assertAlmostEqual(start, 0.4, delta=0.15)
        self.assertAlmostEqual(running, 0.6, delta=0.2)      # ikke 1,0: beltet gikk allerede

    def test_lead_longer_than_countdown_starts_at_once(self):
        start, _ = self.timeline(RealisticMill(countdown=0.2), delay=0.3, lead=3)
        self.assertLess(start, 0.15)


if __name__ == "__main__":
    unittest.main()
