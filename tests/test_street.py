"""Tester gatebildene: adressene, tolkingen av svarene, tellingen mot månedsgrensen og hentingen underveis.

Ingen ekte nett brukes: «Google» er en liten etterligning som svarer med ferdige svar.
"""
import argparse
import json
import os
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QBuffer, QEvent, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter

from millrunner import app as appmod
from millrunner import live as L
from millrunner import route as R
from millrunner import street as S
from millrunner.hotkey import GlobalHotkey
from millrunner.ui import runview, streetview
from millrunner.ui.mapview import Tiles
from millrunner.ui.runview import RunView
from millrunner.ui.streetview import NO_KEY, SPENT, TOO_FAST, StreetFeed
from tests.test_ghost import CourseCase, qapp, straight

LAT_M = 1 / 111_195


def picture(color: str = "#3366aa", size=(64, 40)) -> bytes:
    img = QImage(size[0], size[1], QImage.Format_RGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class FakeGoogle:
    """Svarer som Street View: ett bilde for hver «every» meter nordover fra 59,90, unntatt i «gaps» (meter)."""

    def __init__(self, every: float = 40.0, gaps=(), meta_status: str = "OK", image_http: int = 200, net: bool = True):
        self.every, self.gaps = every, gaps
        self.meta_status, self.image_http, self.net = meta_status, image_http, net
        self.meta_calls: list[dict] = []
        self.image_calls: list[dict] = []

    def fetch(self, _feed, url: str, done) -> None:
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        if "/metadata" in url:
            self.meta_calls.append(q)
            if not self.net:
                return done(0, b"")
            if self.meta_status != "OK":
                return done(200, json.dumps({"status": self.meta_status, "error_message": "Nei."}).encode())
            lat, lon = (float(v) for v in q["location"].split(","))
            meters = (lat - 59.90) / LAT_M
            if any(a <= meters < b for a, b in self.gaps):
                return done(200, b'{"status": "ZERO_RESULTS"}')
            n = int(meters / self.every + 0.5)
            return done(200, json.dumps({"status": "OK", "pano_id": f"p{n}", "date": "2021-06",
                                         "copyright": "© Google", "location":
                                             {"lat": 59.90 + n * self.every * LAT_M, "lng": lon}}).encode())
        self.image_calls.append(q)
        if not self.net:
            return done(0, b"")
        done(self.image_http, picture() if self.image_http == 200 else b"")


class PureTests(unittest.TestCase):
    def test_image_size_keeps_the_shape_within_640(self):
        self.assertEqual(S.image_size(1280, 800), (640, 400))
        self.assertEqual(S.image_size(500, 1000), (320, 640))
        self.assertEqual(S.image_size(0, 0), (640, 400))
        w, h = S.image_size(1040, 836)
        self.assertEqual(w, 640)
        self.assertAlmostEqual(w / h, 1040 / 836, delta=0.01)

    def test_urls(self):
        q = parse_qs(urlparse(S.meta_url("KEY", 59.9123456, 10.7, 30)).query)
        self.assertEqual(q, {"location": ["59.912346,10.700000"], "radius": ["30"], "source": ["outdoor"],
                             "key": ["KEY"]})
        self.assertTrue(S.meta_url("KEY", 1, 2).startswith("https://maps.googleapis.com/maps/api/streetview/metadata?"))
        url = S.image_url("KEY", "abc", 371.4, (640, 500))
        self.assertTrue(url.startswith("https://maps.googleapis.com/maps/api/streetview?"))
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        self.assertEqual(q, {"pano": "abc", "size": "640x500", "heading": "11", "fov": "90", "pitch": "0",
                             "return_error_code": "true", "key": "KEY"})

    def test_parse_meta(self):
        body = (b'{"copyright": "\\u00a9 Google", "date": "2019-06", "location": {"lat": 59.9, "lng": 10.7},'
                b' "pano_id": "xyz", "status": "OK"}')
        status, pano, msg = S.parse_meta(body)
        self.assertEqual((status, msg), ("OK", ""))
        self.assertEqual(pano, S.Pano("xyz", 59.9, 10.7, "2019-06", "© Google"))
        self.assertEqual(pano.taken, "juni 2019")
        self.assertEqual(S.Pano("a", 0, 0, "2015").taken, "2015")
        self.assertEqual(S.Pano("a", 0, 0).taken, "")
        self.assertEqual(S.parse_meta(b'{"status": "ZERO_RESULTS"}'), ("ZERO_RESULTS", None, ""))
        self.assertEqual(S.parse_meta(b'{"status": "REQUEST_DENIED", "error_message": "Nope"}'),
                         ("REQUEST_DENIED", None, "Nope"))
        for junk in (b"", b"<html>", b"[]", b'{"status": "OK"}', b'{"status": "OK", "pano_id": "a", "location": 3}'):
            self.assertEqual(S.parse_meta(junk)[:2], (S.FAILED, None))

    def test_stops(self):
        self.assertEqual(S.stops(100, 20), [0, 20, 40, 60, 80, 100])
        self.assertEqual(S.stops(95, 40), [0, 40, 80])
        self.assertEqual(S.stops(0, 20), [])

    def test_every_status_has_a_text(self):
        for status in (S.DENIED, S.QUOTA, S.FAILED, "INVALID_REQUEST", "NOE_NYTT"):
            self.assertTrue(S.status_text(status))


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "gatebilder.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts_and_stops_at_the_limit(self):
        b = S.Budget(self.path, 3)
        self.assertEqual([b.take() for _ in range(5)], [True, True, True, False, False])
        self.assertEqual((b.used, b.left), (3, 0))
        again = S.Budget(self.path, 3)              # tallet overlever en omstart
        self.assertEqual(again.used, 3)
        self.assertFalse(again.take())
        again.limit = 5                             # brukeren hever grensen
        self.assertTrue(again.take())
        self.assertIn("4 av 5", again.text())

    def test_new_month_starts_from_zero(self):
        now = [time.struct_time((2026, 12, 31, 23, 0, 0, 0, 0, 0))]
        b = S.Budget(self.path, 2, now=lambda: now[0])
        self.assertTrue(b.take() and b.take())
        self.assertFalse(b.take())
        now[0] = time.struct_time((2027, 1, 1, 0, 5, 0, 0, 0, 0))
        self.assertEqual(b.left, 2)
        self.assertTrue(b.take())
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"month": "2027-01", "images": 1})
        self.assertEqual(S.Budget(self.path, 2, now=lambda: now[0]).used, 1)
        self.assertEqual(S.Budget(self.path, 2).used, 0)        # fila gjelder en annen måned enn nå

    def test_broken_file_counts_as_empty(self):
        os.makedirs(os.path.dirname(self.path))
        for junk in ("", "[1, 2]", '{"month": 5, "images": "x"}'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(junk)
            self.assertEqual(S.Budget(self.path).used, 0)

    def test_zero_limit_takes_nothing(self):
        self.assertFalse(S.Budget(self.path, 0).take())


class KeyTests(unittest.TestCase):
    def test_key_is_stored_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "google.json")
            self.assertEqual(S.load_key(path), "")
            S.save_key(path, "  AIzaHemmelig123  ")
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("AIzaHemmelig123", f.read())
            self.assertEqual(S.load_key(path), "AIzaHemmelig123")
            S.save_key(path, "")                    # tom nøkkel fjerner fila
            self.assertFalse(os.path.exists(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"protected": "ikke-base64"}')
            self.assertEqual(S.load_key(path), "")


class FeedCase(CourseCase):
    """Rute på 3 km rett nordover, og en etterligning av Google."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.budget = S.Budget(os.path.join(self.tmp.name, "b.json"), 100)
        self.feeds = []

    def tearDown(self):
        for f in self.feeds:
            f.deleteLater()
        qapp.processEvents()
        self.tmp.cleanup()

    def feed(self, google: FakeGoogle, key: str = "KEY", size=(640, 400), **kw) -> StreetFeed:
        f = StreetFeed(key, self.course, self.budget, 20.0, **kw)
        f._fetch = lambda url, done: google.fetch(f, url, done)
        f.size = size
        self.feeds.append(f)
        return f


class FeedTests(FeedCase):
    def test_nothing_is_asked_before_the_size_is_known(self):
        g = FakeGoogle()
        f = self.feed(g, size=None)
        f.update(0.0)
        self.assertEqual((g.meta_calls, g.image_calls), ([], []))
        self.assertEqual(f.picture(0.0), (None, None))

    def test_fetches_the_picture_here_and_the_next_one(self):
        g = FakeGoogle(every=40.0)
        f = self.feed(g)
        f.update(0.0)
        self.assertEqual(len(g.meta_calls), 4)                      # 0, 20, 40 og 60 m
        self.assertEqual([q["pano"] for q in g.image_calls], ["p0", "p1"])
        self.assertEqual({q["size"] for q in g.image_calls}, {"640x400"})
        self.assertEqual({q["heading"] for q in g.image_calls}, {"0"})      # ruta går rett nordover
        self.assertEqual((self.budget.used, f.fetched), (2, 2))
        img, pano = f.picture(0.0)
        self.assertEqual((pano.id, img.width()), ("p0", 64))
        self.assertFalse(f.waiting(0.0))
        f.update(5.0)                                               # samme punkt: ingenting nytt hentes
        self.assertEqual((len(g.meta_calls), len(g.image_calls)), (4, 2))

    def test_the_same_place_is_never_fetched_twice(self):
        g = FakeGoogle(every=40.0)
        f = self.feed(g)
        for d in range(0, 401, 5):
            f.update(float(d))
        panos = [q["pano"] for q in g.image_calls]
        self.assertEqual(len(panos), len(set(panos)))
        self.assertEqual(panos[:4], ["p0", "p1", "p2", "p3"])
        self.assertLessEqual(len(panos), 13)                        # 400 m med bilde hver 40. meter
        self.assertEqual(self.budget.used, len(panos))
        self.assertEqual(f.picture(400.0)[1].id, "p10")
        self.assertLessEqual(len(f.images), streetview.KEEP)

    def test_stretch_without_pictures_shows_nothing(self):
        g = FakeGoogle(every=20.0, gaps=[(90, 210)])
        f = self.feed(g)
        for d in range(0, 261, 5):
            f.update(float(d))
        self.assertIsNotNone(f.picture(60.0)[0])
        self.assertEqual(f.picture(140.0), (None, None))            # da er det kartet som vises
        self.assertFalse(f.waiting(140.0))
        self.assertEqual(f.picture(240.0)[1].id, "p12")
        self.assertEqual(f.blocked, "")

    def test_refused_key_stops_everything(self):
        g = FakeGoogle(meta_status="REQUEST_DENIED")
        f = self.feed(g)
        seen = []
        f.changed.connect(lambda: seen.append(1))
        f.update(0.0)
        self.assertIn("godtok ikke nøkkelen", f.blocked)
        self.assertIn("Nei.", f.blocked)
        self.assertTrue(seen)
        calls = len(g.meta_calls)
        f.update(100.0)
        self.assertEqual((len(g.meta_calls), g.image_calls), (calls, []))
        self.assertEqual(self.budget.used, 0)

    def test_stops_at_the_monthly_limit(self):
        self.budget.limit = 3
        g = FakeGoogle(every=20.0)
        f = self.feed(g)
        for d in range(0, 201, 5):
            f.update(float(d))
        self.assertEqual((len(g.image_calls), self.budget.used), (3, 3))
        self.assertEqual(f.blocked, SPENT)
        self.assertEqual(f.picture(200.0), (None, None))

    def test_missing_picture_is_not_asked_for_again(self):
        g = FakeGoogle(every=40.0, image_http=404)
        f = self.feed(g)
        for _ in range(5):
            f.update(0.0)
        panos = [q["pano"] for q in g.image_calls]
        self.assertEqual(panos[:2], ["p0", "p1"])
        self.assertEqual(len(panos), len(set(panos)))               # hvert sted prøves bare én gang
        self.assertLessEqual(len(panos), 3)                         # og bare de som ligger rett foran
        self.assertEqual(f.dead, set(panos))
        self.assertEqual(f.picture(0.0), (None, None))
        self.assertFalse(f.waiting(0.0))
        self.assertEqual(f.blocked, "")

    def test_forbidden_picture_means_the_key_is_wrong(self):
        f = self.feed(FakeGoogle(image_http=403))
        f.update(0.0)
        self.assertIn("godtok ikke nøkkelen", f.blocked)

    def test_network_trouble_is_retried_a_few_times(self):
        g = FakeGoogle(net=False)
        f = self.feed(g)
        with mock.patch.object(streetview, "RETRY_SECS", 0.0):
            for _ in range(10):
                f.update(0.0)
        self.assertEqual(len([q for q in g.meta_calls if q["location"].startswith("59.900000")]), streetview.RETRIES)
        self.assertEqual(f.picture(0.0), (None, None))
        self.assertFalse(f.waiting(0.0))                            # ga opp: kartet vises
        self.assertEqual(f.blocked, "")
        g2 = FakeGoogle(net=False)
        f2 = self.feed(g2)
        f2.update(0.0)
        f2.update(0.0)                                              # for tidlig til å prøve igjen
        self.assertEqual(len(g2.meta_calls), 4)
        self.assertTrue(f2.waiting(0.0))

    def test_blocked_from_the_start(self):
        g = FakeGoogle()
        fast = self.feed(g, blocked=TOO_FAST)
        fast.update(0.0)
        nokey = self.feed(g, key="")
        nokey.update(0.0)
        self.assertEqual((fast.blocked, nokey.blocked), (TOO_FAST, NO_KEY))
        self.assertEqual((g.meta_calls, g.image_calls), ([], []))


class ViewTests(FeedCase):
    def setUp(self):
        super().setUp()
        self.no_net = mock.patch.object(Tiles, "get", return_value=None)
        self.no_net.start()
        self.tiles = Tiles(self.tmp.name)
        self.views = []

    def tearDown(self):
        for v in self.views:
            v.close()
            v.deleteLater()
        self.tiles.deleteLater()
        self.no_net.stop()
        super().tearDown()

    def view(self, feed, on=True, meters=500.0) -> RunView:
        v = RunView(self.state(meters), self.course, self.tiles, "topo", [], street=feed, street_on=on)
        v.setAttribute(Qt.WA_DontShowOnScreen)
        v.resize(1280, 720)
        self.views.append(v)
        return v

    @staticmethod
    def draw(v: RunView) -> QImage:
        img = QImage(v.width(), v.height(), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.black)
        p = QPainter(img)
        v.paint(p)
        p.end()
        return img

    def test_picture_is_drawn_where_the_map_was(self):
        g = FakeGoogle()
        f = self.feed(g, size=None)
        v = self.view(f)
        img = self.draw(v)
        self.assertEqual(f.size[0], 640)                            # visningen bestemte bildestørrelsen
        self.assertTrue(g.image_calls)
        v._street_at -= 5                                           # inntoningen er over
        img = self.draw(v)
        self.assertEqual(QColor(img.pixel(640, 300)).name(), "#3366aa")
        self.assertEqual(v._street_id[0], "p13")

        v.set_street(False)
        self.assertNotEqual(QColor(self.draw(v).pixel(640, 300)).name(), "#3366aa")

    def test_without_pictures_the_map_stays(self):
        for google, blocked in ((FakeGoogle(gaps=[(0, 5000)]), ""), (FakeGoogle(meta_status="OVER_QUERY_LIMIT"), "x")):
            f = self.feed(google)
            v = self.view(f)
            img = self.draw(v)
            self.assertIsNone(v._street_id)
            self.assertNotEqual(QColor(img.pixel(640, 300)).name(), "#3366aa")
            self.assertEqual(bool(f.blocked), bool(blocked))

    def test_toggle_with_key_and_button(self):
        f = self.feed(FakeGoogle())
        v = self.view(f, on=False)
        changed = []
        v.view_changed.connect(lambda: changed.append(v.street_on))
        v.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.NoModifier))
        self.assertTrue(v.street_on and v.seg_street.value())
        v.seg_street.set_value(False, emit=True)
        self.assertEqual(changed, [True, False])
        self.assertFalse(v.seg_street.isHidden())

    def test_no_key_means_no_button(self):
        v = self.view(None, on=True)
        self.assertFalse(v.street_on)
        self.assertTrue(v.seg_street.isHidden())
        v.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.NoModifier))
        self.assertFalse(v.street_on)
        self.draw(v)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.google = FakeGoogle()

        def fake_open(view, screen=None):
            view.setAttribute(Qt.WA_DontShowOnScreen)
            view.resize(1280, 720)
            view.show()

        google = self.google
        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name),
                        mock.patch.object(GlobalHotkey, "register", return_value=True),
                        mock.patch.object(GlobalHotkey, "unregister"),
                        mock.patch.object(Tiles, "get", return_value=None),
                        mock.patch.object(runview.RunView, "open", fake_open),
                        mock.patch.object(StreetFeed, "_fetch", lambda feed, url, done: google.fetch(feed, url, done)),
                        mock.patch.object(appmod, "keep_awake")]
        for p in self.patches:
            p.start()
        self.app = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.toasts = []
        self.app.toast = lambda text, kind="info": self.toasts.append((text, kind))
        gpx = os.path.join(self.tmp.name, "Rett fram.gpx")
        R.save_gpx(straight(600.0), gpx)
        self.assertTrue(self.app.page_route.open_file(gpx))
        self.app.nav.set_current(appmod.PAGE_ROUTE)
        self.app.sw_sim.setChecked(True)
        self.app.settings.update(sim_factor=1, delay=0, minimize=False, route_view="full",
                                 activity_dir=os.path.join(self.tmp.name, "akt"))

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

    def test_without_a_key_there_are_no_pictures(self):
        a = self.app
        self.assertEqual(a.google_key, "")
        a.page_route.seg_street.set_value(True, emit=True)
        self.assertTrue(a.settings["street"])
        self.assertEqual(self.toasts[-1], (NO_KEY, "warn"))
        self.assertEqual(a.page_route.lbl_street.text(), NO_KEY)
        a.start_run()
        self.wait(lambda: a.runview is not None)
        self.assertIsNone(a.runview.street)
        self.assertEqual(self.google.meta_calls, [])

    def test_key_is_saved_and_pictures_follow_the_run(self):
        a = self.app
        page = a.page_settings
        page.ed_key.setText("AIzaTest")
        page._key_changed()
        self.assertEqual(a.google_key, "AIzaTest")
        with open(a.key_path(), encoding="utf-8") as f:
            self.assertNotIn("AIzaTest", f.read())
        self.assertEqual(S.load_key(a.key_path()), "AIzaTest")
        a.page_route.seg_street.set_value(True, emit=True)
        self.assertTrue(a.page_route.lbl_street.isHidden())

        a.start_run()
        self.wait(lambda: a.runview is not None)
        v = a.runview
        self.assertTrue(v.street_on and v.street is not None and v.street.blocked == "")
        self.wait(lambda: bool(self.google.image_calls))
        self.assertEqual({q["key"] for q in self.google.image_calls + self.google.meta_calls}, {"AIzaTest"})
        self.assertEqual(a.street_budget.used, len(self.google.image_calls))
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "gatebilder.json")))

        v.set_street(False)                         # valget i visningen huskes og vises på Rute-siden
        self.assertFalse(a.settings["street"])
        self.assertFalse(a.page_route.seg_street.value())

    def test_fast_test_mode_fetches_nothing(self):
        a = self.app
        a.set_google_key("AIzaTest")
        a.settings.update(street=True, sim_factor=30)
        a.start_run()
        self.wait(lambda: a.runview is not None)
        self.assertEqual(a.runview.street.blocked, TOO_FAST)
        self.wait(lambda: a.state.phase == "running")
        qapp.processEvents()
        self.assertEqual((self.google.meta_calls, self.google.image_calls), ([], []))

    def test_settings_for_step_and_limit(self):
        a = self.app
        page = a.page_settings
        page.seg_step.set_value(40, emit=True)
        page.st_limit.setText("250")
        self.assertEqual((a.settings["street_step"], a.settings["street_limit"], a.street_budget.limit), (40, 250, 250))
        self.assertIn("Brukt 0", page.lbl_limit.text())
        a.set_google_key("AIzaTest")
        feed = a.street_feed(L.Course.of(a.page_route.run_info(), a.page_route.plan()))
        self.assertEqual(feed.step, 40.0)
        feed.deleteLater()

    def test_key_test_reports_the_answer(self):
        page = self.app.page_settings
        page._test_key()
        self.assertEqual(self.toasts[-1], ("Lim inn nøkkelen først.", "warn"))
        page.ed_key.setText("AIzaTest")
        page._test_key()
        self.assertEqual(self.toasts[-1], ("Nøkkelen virker.", "ok"))
        self.google.meta_status = "REQUEST_DENIED"
        page._test_key()
        text, kind = self.toasts[-1]
        self.assertEqual(kind, "warn")
        self.assertIn("godtok ikke nøkkelen", text)
        self.assertIn("Nei.", text)
        self.assertTrue(page.btn_key.isEnabled())


if __name__ == "__main__":
    unittest.main()
