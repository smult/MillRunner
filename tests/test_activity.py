"""Tester lagring av økta som FIT-fil, hopp-knappen og innstillingene rundt start."""
import argparse
import asyncio
import ctypes
import math
import os
import struct
import sys
import tempfile
import time
import unittest
from ctypes import wintypes
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

from millrunner import activity as A
from millrunner import app as appmod
from millrunner import route as R
from millrunner.engine import State, run_workout
from millrunner.ftms import SimulatedTreadmill
from millrunner.hotkey import WM_HOTKEY, GlobalHotkey
from millrunner.ui import theme
from millrunner.workout import Repeat, Step, Workout

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)

SIZES = {0x00: "B", 0x02: "B", 0x83: "h", 0x84: "H", 0x85: "i", 0x86: "I", 0x8C: "I"}


def read_fit(data: bytes) -> dict[int, list[dict]]:
    """Liten, uavhengig FIT-leser: {meldingsnummer: [{feltnummer: verdi}]}. Sjekker hode og begge kontrollsummer."""
    size, _proto, _profile, length, magic = struct.unpack_from("<BBHI4s", data, 0)
    assert size == 14 and magic == b".FIT" and len(data) == 14 + length + 2
    assert struct.unpack_from("<H", data, 12)[0] == A.crc16(data[:12])
    assert struct.unpack_from("<H", data, len(data) - 2)[0] == A.crc16(data[:-2])
    out: dict[int, list[dict]] = {}
    defs: dict[int, tuple] = {}
    pos, end = 14, 14 + length
    while pos < end:
        head = data[pos]
        pos += 1
        if head & 0x40:
            _, arch, number, count = struct.unpack_from("<BBHB", data, pos)
            assert arch == 0
            pos += 5
            fields = [struct.unpack_from("<BBB", data, pos + 3 * k) for k in range(count)]
            pos += 3 * count
            for _, width, code in fields:
                assert struct.calcsize(SIZES[code]) == width
            defs[head & 0x0F] = (number, fields)
        else:
            number, fields = defs[head & 0x0F]
            fmt = "<" + "".join(SIZES[code] for _, _, code in fields)
            values = struct.unpack_from(fmt, data, pos)
            pos += struct.calcsize(fmt)
            out.setdefault(number, []).append({f: v for (f, _, _), v in zip(fields, values)})
    assert pos == end
    return out


def run_sim(segs, route=None, timescale=40, skip_at=None):
    state = State(segs=segs, route=route)

    async def go():
        task = asyncio.create_task(run_workout(SimulatedTreadmill(log=lambda m: None), segs, state, delay=0,
                                               timescale=timescale, log=lambda m: None,
                                               hold_speed=route is not None))
        if skip_at is not None:
            while state.idx < skip_at and not task.done():
                await asyncio.sleep(0.01)
            state.skip = True
        await task

    asyncio.run(go())
    return state


class ActivityTests(unittest.TestCase):
    def workout(self):
        w = Workout("3 x 1", [Step("Oppvarming", "min", 1, 8, 1),
                              Repeat(3, [Step("Løp", "min", 1, 12, 2), Step("Gå", "m", 100, 6, None)]),
                              Step("Nedløp", "min", 1, 8, 0)])
        return w, w.segments()

    def test_interval_workout_becomes_treadmill_run_with_a_lap_per_part(self):
        w, segs = self.workout()
        state = run_sim(segs)
        act = A.from_state(state, w.name)
        self.assertEqual([lap.name for lap in act.laps], [s.name for s in segs])
        self.assertAlmostEqual(act.seconds, sum(s.seconds for s in segs), delta=8)
        self.assertAlmostEqual(act.meters, sum(s.meters for s in segs), delta=25)
        self.assertFalse(act.virtual)

        fit = read_fit(A.fit_bytes(act))
        self.assertEqual(fit[0][0][0], 4)                                  # file_id: aktivitet
        self.assertEqual((fit[18][0][5], fit[18][0][6]), (A.RUNNING, A.TREADMILL))
        session = fit[18][0]
        self.assertAlmostEqual(session[7] / 1000, act.seconds, delta=0.01)
        self.assertAlmostEqual(session[9] / 100, act.meters, delta=0.01)
        self.assertAlmostEqual(session[14] / 1000, act.meters / act.seconds, delta=0.01)   # snittfart m/s
        self.assertAlmostEqual(session[15] / 1000, 12 / 3.6, delta=0.01)                   # toppfart
        self.assertEqual(session[26], len(segs))
        self.assertEqual(len(fit[19]), len(segs))                          # runder
        self.assertEqual([lap[254] for lap in fit[19]], list(range(len(segs))))
        self.assertAlmostEqual(fit[19][1][9] / 100, 200, delta=8)          # 1 min i 12 km/t
        self.assertAlmostEqual(fit[19][1][13] / 1000, 12 / 3.6, delta=0.05)
        self.assertAlmostEqual(sum(lap[9] for lap in fit[19]) / 100, act.meters, delta=1)
        records = fit[20]
        self.assertNotIn(0, records[0])                                    # ingen posisjon på mølle
        stamps = [r[253] for r in records]
        self.assertEqual(stamps, sorted(set(stamps)))                      # hvert sekund bare én gang, stigende
        self.assertEqual(stamps[0], int(act.start) - A.FIT_EPOCH)
        self.assertAlmostEqual(records[-1][5] / 100, act.meters, delta=0.01)
        self.assertEqual({r[9] for r in records}, {0, 100, 200})           # stigning 0, 1 og 2 %
        self.assertEqual([e[1] for e in fit[21]], [0, 4])                  # start og stopp
        self.assertEqual(fit[34][0][1], 1)
        # høydemeter: 133 m i 1 % + 3 × (200 m + 100 m) i 2 %
        self.assertAlmostEqual(act.ascent(), 1.33 + 3 * 6, delta=1.5)
        self.assertAlmostEqual(session[22], act.ascent(), delta=1)

    def test_skipped_part_gets_a_short_lap_and_instant_skips_none(self):
        w, segs = self.workout()
        state = run_sim(segs, skip_at=1)                                   # hopper ut av første «Løp»
        act = A.from_state(state, w.name)
        self.assertLess(act.seconds, sum(s.seconds for s in segs) - 30)
        self.assertEqual(len(read_fit(A.fit_bytes(act))[19]), len(act.laps))
        self.assertLessEqual(len(act.laps), len(segs))

    def test_route_becomes_virtual_run_with_position_and_km_laps(self):
        pts = [(59.9755 + 0.0020 * math.cos(a), 10.7285 + 0.0034 * math.sin(a), 190 + 12 * math.sin(a * 2))
               for a in (2 * math.pi * k / 240 for k in range(241))]
        r = R.Route("Runde", pts)
        prof = r.profile()
        segs = R.plan(r, 12, prof=prof)
        state = run_sim(segs, route=R.RouteRun.of(r, prof))
        act = A.from_state(state, r.name)
        self.assertTrue(act.virtual)
        self.assertEqual(len(act.laps), math.ceil(act.meters / 1000))
        self.assertGreater(act.meters, 1100)
        self.assertAlmostEqual(act.laps[0].t1, 300, delta=3)               # 1 km i 12 km/t
        fit = read_fit(A.fit_bytes(act))
        self.assertEqual(fit[18][0][6], A.VIRTUAL)
        first, mid = fit[20][0], fit[20][len(fit[20]) // 2]
        self.assertAlmostEqual(first[0] * 180 / 2 ** 31, pts[0][0], places=5)
        self.assertAlmostEqual(first[1] * 180 / 2 ** 31, pts[0][1], places=5)
        self.assertAlmostEqual(first[2] / 5 - 500, prof.ele_at(0), delta=0.2)
        self.assertNotAlmostEqual(mid[0] * 180 / 2 ** 31, pts[0][0], places=3)   # posisjonen flytter seg
        self.assertEqual([lap[9] for lap in fit[19][:-1]], [100000] * (len(act.laps) - 1))

    def test_too_short_or_never_started_gives_nothing(self):
        segs = self.workout()[1][:1]
        self.assertIsNone(A.from_state(State(segs=segs), "x"))
        st = State(segs=segs, started=time.time(), track=[(0, 0, 8, 0), (10, 22, 8, 0)], laps=[(0, 0, 0)])
        self.assertIsNone(A.from_state(st, "x"))                           # 10 sekunder
        st.track.append((60, 133, 8, 0))
        self.assertIsNotNone(A.from_state(st, "x"))

    def test_file_name_and_save(self):
        act = A.Activity('4x4: "hardt"/rolig?', time.mktime((2026, 12, 18, 21, 30, 0, 0, 0, -1)),
                         [A.Sample(0, 0, 8, 0), A.Sample(60, 133, 8, 0)], [A.Lap("x", 0, 0, 60, 133)])
        self.assertEqual(A.file_name(act), "2026-12-18 2130 4x4 hardtrolig.fit")
        with tempfile.TemporaryDirectory() as tmp:
            path = A.save(act, os.path.join(tmp, "ny", "mappe"))
            with open(path, "rb") as f:
                self.assertEqual(len(read_fit(f.read())[20]), 2)


class HotkeyTests(unittest.TestCase):
    def test_filter_reacts_only_to_its_own_hotkey(self):
        hits = []
        hk = GlobalHotkey("N", lambda: hits.append(1), ident=77)
        msg = wintypes.MSG()
        for message, wparam in ((WM_HOTKEY, 78), (0x0100, 77), (WM_HOTKEY, 77)):
            msg.message, msg.wParam = message, wparam
            handled, _ = hk.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
            self.assertEqual(handled, (message, wparam) == (WM_HOTKEY, 77))
        self.assertEqual(hits, [1])
        self.assertEqual(hk.nativeEventFilter(b"xcb_generic_event_t", ctypes.addressof(msg)), (False, 0))

    @unittest.skipUnless(sys.platform == "win32", "bare Windows")
    def test_registered_hotkey_reaches_the_callback(self):
        hits = []
        win = QWidget()
        hk = GlobalHotkey("J", lambda: hits.append(1), ident=0x7ABC)
        if not hk.register(int(win.winId())):
            self.skipTest("Ctrl+Alt+J er opptatt på denne maskinen")
        try:
            self.assertTrue(hk.active)
            ctypes.windll.user32.PostMessageW(wintypes.HWND(int(win.winId())), WM_HOTKEY, hk.ident, 0)
            qapp.processEvents()
            self.assertEqual(hits, [1])
        finally:
            hk.unregister()
        self.assertFalse(hk.active)
        ctypes.windll.user32.PostMessageW(wintypes.HWND(int(win.winId())), WM_HOTKEY, hk.ident, 0)
        qapp.processEvents()
        self.assertEqual(hits, [1])                                        # filteret er fjernet
        win.deleteLater()


class AppRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name),
                        mock.patch.object(GlobalHotkey, "register", return_value=True),
                        mock.patch.object(GlobalHotkey, "unregister")]
        for p in self.patches:
            p.start()
        self.app = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.app.workout = Workout("Prøve", [Step("A", "min", 2, 8), Step("B", "min", 2, 12), Step("C", "min", 2, 8)])
        self.app.refresh_all()
        self.app.settings.update(simulate=True, sim_factor=60, delay=0, minimize=False,
                                 activity_dir=os.path.join(self.tmp.name, "akt"))

    def tearDown(self):
        self.app.stop_run()
        self.wait(lambda: not self.app.running)
        self.app.timer.stop()
        self.app.closing = True
        if self.app.overlay:
            self.app.overlay.finish(notify=False)
        self.app.close()
        self.app.deleteLater()
        qapp.processEvents()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def wait(self, cond, secs=15.0):
        end = time.monotonic() + secs
        while not cond() and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.01)
        self.assertTrue(cond())

    def test_skip_button_and_hotkey_jump_to_next_part(self):
        a = self.app
        self.assertTrue(a.btn_skip.isHidden())
        a.start_run()
        GlobalHotkey.register.assert_called_once()
        self.wait(lambda: a.state.phase == "running")
        a._poll()
        self.assertFalse(a.btn_skip.isHidden())
        a.btn_skip.click()                                   # knappen
        self.wait(lambda: a.state.idx == 1)
        a.hotkey.callback()                                  # Ctrl+Alt+N
        self.wait(lambda: a.state.idx == 2)
        self.wait(lambda: a.state.finished)
        a._poll()
        self.assertTrue(a.btn_skip.isHidden())
        GlobalHotkey.unregister.assert_called()
        self.assertLess(a.state.elapsed, 6 * 60 - 60)        # to deler ble kortet ned

    def test_skip_is_ignored_when_nothing_runs(self):
        self.app.skip_part()                                 # skal bare ikke feile
        self.assertIsNone(self.app.state)

    def test_test_mode_is_not_saved(self):
        a = self.app
        a.start_run()
        self.wait(lambda: a.state.finished, 30)
        a._poll()
        self.assertIsNone(a.summary)
        self.assertFalse(os.path.exists(a.activity_dir()))

    def test_finished_run_is_saved_and_summary_is_shown(self):
        a = self.app
        with mock.patch.object(a, "_should_save", return_value=True):
            a.start_run()
            self.wait(lambda: a.state.finished, 30)
            a._poll()
        act, path = a.summary
        self.assertTrue(path.startswith(a.activity_dir()) and path.endswith("Prøve.fit"))
        with open(path, "rb") as f:
            fit = read_fit(f.read())
        self.assertEqual(len(fit[19]), 3)
        secs = fit[18][0][7] / 1000                          # i hurtig testmodus blir et lite hikk mange sekunder
        self.assertTrue(352 <= secs <= 450, secs)
        self.assertIsNone(a.page_route.strava)               # Strava er ikke rørt før dialogen kommer
        with mock.patch.object(appmod, "SummaryDialog") as dialog:
            a._show_summary(act, path)
        dialog.assert_called_once_with(a, act, path, a.page_route.strava, note="")
        dialog.return_value.exec.assert_called_once()
        self.assertEqual(a.page_route.strava.path, os.path.join(self.tmp.name, "strava.json"))

    def test_saving_can_be_turned_off_and_lead_is_a_setting(self):
        a = self.app
        page = a.page_settings
        self.assertEqual(a.settings["mill_countdown"], 3)
        page.st_lead.setText("5")
        self.assertEqual(a.settings["mill_countdown"], 5)
        page.st_lead.setText("99")                           # utenfor: beholdes
        self.assertEqual(a.settings["mill_countdown"], 5)
        page.sw_save.setChecked(False)
        self.assertFalse(a.settings["save_activity"])
        a.demo, a.run_sim = False, False
        self.assertFalse(a._should_save())
        page.sw_save.setChecked(True)
        self.assertTrue(a._should_save())
        a.run_sim = True
        self.assertFalse(a._should_save())

    def test_lead_is_passed_to_the_engine(self):
        a = self.app
        a.settings["mill_countdown"] = 4
        seen = {}

        async def fake(mill, segs, state, delay, factor, log, hold_speed=False, lead=0.0):
            seen.update(lead=lead, delay=delay)

        with mock.patch.object(appmod, "run_workout", fake):
            a.start_run()
            self.wait(lambda: a.state.finished)
        self.assertEqual(seen, {"lead": 4.0, "delay": 0})


if __name__ == "__main__":
    unittest.main()
