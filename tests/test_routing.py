"""Tester tegning langs vei og sti: svarene fra rutetjenestene, strekningene ruta settes sammen av, og kartsiden.

Ingen ekte nett brukes: rutetjenestene er en liten lokal tjener, og på kartsiden er de byttet ut med en etterligning.
"""
import argparse
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from PySide6.QtWidgets import QApplication

from millrunner import app as appmod
from millrunner import route as R
from millrunner import routing as RT
from millrunner.hotkey import GlobalHotkey
from millrunner.route import Route, haversine
from millrunner.ui import theme
from millrunner.ui.routepage import RouteFinder

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)

LAT_M = 1 / 111_195            # grader breddegrad per meter
A, B, C = (59.9170, 10.7300), (59.9200, 10.7400), (59.9230, 10.7350)
OSRM_OK = {"code": "Ok", "routes": [{"distance": 781.2, "geometry": {"type": "LineString", "coordinates": [
    [10.729924, 59.917084], [10.731336, 59.917269], [10.734041, 59.918892], [10.739895, 59.920061]]}}],
    "waypoints": [{"location": [10.729924, 59.917084], "distance": 10.2},
                  {"location": [10.739895, 59.920061], "distance": 9.0}]}
BROUTER_OK = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"track-length": "777"},
              "geometry": {"type": "LineString", "coordinates": [
                  [10.729927, 59.917086, 27.5], [10.732109, 59.917201, 20.25], [10.739895, 59.920061, 27.75]]}}]}


def wait(cond, secs: float = 8.0) -> bool:
    end = time.time() + secs
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def length(points: list) -> float:
    return sum(haversine(a, b) for a, b in zip(points, points[1:]))


class PureTests(unittest.TestCase):
    def test_urls(self):
        name, kind, base = RT.SERVICES[0]
        url = RT.url(kind, base, A, B)
        self.assertTrue(url.startswith("https://routing.openstreetmap.de/routed-foot/route/v1/foot/"))
        self.assertIn("10.730000,59.917000;10.740000,59.920000?", url)      # lengdegrad først
        self.assertIn("overview=full", url)
        self.assertIn("geometries=geojson", url)
        q = parse_qs(urlsplit(RT.url(RT.BROUTER, RT.SERVICES[1][2], A, B)).query)
        self.assertEqual(q["lonlats"], ["10.730000,59.917000|10.740000,59.920000"])
        self.assertEqual((q["format"], q["alternativeidx"]), (["geojson"], ["0"]))
        with self.assertRaises(ValueError):
            RT.url("annet", "https://x/", A, B)

    def test_own_osrm_server(self):
        self.assertEqual(RT.services(None), RT.SERVICES)
        self.assertEqual(RT.services("ftp://x"), RT.SERVICES)               # tull i innstillingene ignoreres
        own = RT.services("https://rute.example/route/v1/foot")
        self.assertEqual(own[0], ("OpenStreetMap", RT.OSRM, "https://rute.example/route/v1/foot/"))
        self.assertEqual(own[1:], RT.SERVICES[1:])

    def test_parse_answers(self):
        pts = RT.parse(RT.OSRM, json.dumps(OSRM_OK).encode())
        self.assertEqual((pts[0], pts[-1], len(pts)), ((59.917084, 10.729924), (59.920061, 10.739895), 4))
        pts = RT.parse(RT.BROUTER, json.dumps(BROUTER_OK).encode())
        self.assertEqual((pts[0], len(pts)), ((59.917086, 10.729927), 3))    # høyden i svaret brukes ikke

    def test_parse_rejects_everything_else(self):
        for kind, body in ((RT.OSRM, b'{"code":"NoRoute","message":"Impossible route between points"}'),
                           (RT.OSRM, b'{"code":"Ok","routes":[]}'),
                           (RT.OSRM, b'{"code":"Ok","routes":[{"geometry":{"coordinates":[[10.7,59.9]]}}]}'),
                           (RT.OSRM, b'{"code":"Ok","routes":[{"geometry":{"coordinates":[[10.7,159.9],[10.8,59.9]]}}]}'),
                           (RT.OSRM, b'{"code":"Ok","routes":[{"geometry":"enkodet"}]}'),
                           (RT.OSRM, b"[1, 2]"), (RT.OSRM, b"<html>502 Bad Gateway</html>"), (RT.OSRM, b""),
                           (RT.BROUTER, b"from-position not mapped in existing datafile"),
                           (RT.BROUTER, b'{"features":[]}'), ("annet", b"{}")):
            with self.assertRaises(ValueError, msg=body):
                RT.parse(kind, body)

    def test_leg_is_thinned_and_filled(self):
        dense = [(60.0 + n * LAT_M, 10.0) for n in range(301)]              # et punkt per meter i 300 m
        part = R.leg(dense)
        self.assertEqual((part[0], part[-1]), ((60.0, 10.0, None), (dense[-1][0], 10.0, None)))
        self.assertLess(len(part), 40)
        sparse = R.leg([(60.0, 10.0), (60.0 + 1000 * LAT_M, 10.0)])        # ett langt, rett strekk
        self.assertLessEqual(max(haversine(a, b) for a, b in zip(sparse, sparse[1:])), 25.5)
        self.assertAlmostEqual(length(sparse), 1000, delta=1)

    def test_leg_starts_where_the_previous_ended(self):
        start = (60.0, 10.0)
        near = R.leg([(60.0 + 0.4 * LAT_M, 10.0), (60.0 + 200 * LAT_M, 10.0)], start)
        self.assertEqual(near[0], (60.0, 10.0, None))                        # samme sted: byttes ut
        self.assertAlmostEqual(length(near), 200, delta=1)
        away = R.leg([(60.0 + 60 * LAT_M, 10.0), (60.0 + 200 * LAT_M, 10.0)], start)
        self.assertEqual(away[0], (60.0, 10.0, None))                        # 60 m unna: ruta går dit først
        self.assertAlmostEqual(length(away), 200, delta=1)

    def test_join_and_split(self):
        one = R.leg([(60.0, 10.0), (60.002, 10.0)])
        two = R.leg([(60.002, 10.001), (60.002, 10.004)], one[-1])
        three = R.leg([(60.002, 10.004), (60.0, 10.0)])                      # tilbake til start
        points = R.join([one, two, three])
        self.assertEqual(len(points), len(one) + len(two) + len(three) - 2)
        self.assertAlmostEqual(length(points), length(one) + length(two) + length(three), delta=0.01)
        vertices = [one[0][:2], one[-1][:2], two[-1][:2], three[-1][:2]]
        self.assertEqual(R.split(points, vertices), [one, two, three])
        self.assertEqual(R.join([]), [])
        self.assertIsNone(R.split(points, vertices[:1]))
        self.assertIsNone(R.split(points, [vertices[0], (61.0, 11.0), vertices[-1]]))   # ligger ikke på ruta
        self.assertIsNone(R.split(points, [vertices[1], vertices[2], vertices[3]]))     # starter et annet sted

    def test_split_survives_the_gpx_file(self):
        legs = [R.leg([(59.917084, 10.729924), (59.918892, 10.734041)]),
                R.leg([(59.918892, 10.734041), (59.920061, 10.739895)])]
        route = Route("Tegnet", [(p[0], p[1], 20.0 + n) for n, p in enumerate(R.join(legs))],
                      [legs[0][0][:2], legs[0][-1][:2], legs[1][-1][:2]])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "siste-rute.gpx")
            R.save_gpx(route, path, waypoints=True)
            back = R.load_gpx(path)
        parts = R.split(back.points, back.waypoints)
        self.assertEqual([len(p) for p in parts], [len(p) for p in legs])
        self.assertEqual(R.join(parts), back.points)


class FakeRouters:
    """To rutetjenester på samme lokale tjener: /osrm/… og /brouter?…"""

    def __init__(self):
        self.mode = {"osrm": "ok", "brouter": "ok"}     # ok, none (finner ingen vei), down eller junk
        self.calls: list[tuple[str, str, float]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                which = "osrm" if url.path.startswith("/osrm/") else "brouter"
                fake.calls.append((which, unquote(self.path), time.monotonic()))
                fake.agent = self.headers.get("User-Agent", "")
                mode = fake.mode[which]
                if mode == "down":
                    return self.reply(503, b"Service Unavailable")
                if mode == "junk":
                    return self.reply(200, b"<html>hei</html>")
                if mode == "none":
                    return self.reply(400, {"code": "NoRoute", "message": "Impossible route between points"}
                                      if which == "osrm" else b"target island detected for section 0")
                self.reply(200, OSRM_OK if which == "osrm" else BROUTER_OK)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        base = f"http://127.0.0.1:{self.httpd.server_port}"
        self.services = (("OpenStreetMap", RT.OSRM, base + "/osrm/"), ("BRouter", RT.BROUTER, base + "/brouter"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def asked(self) -> list[str]:
        return [which for which, _, _ in self.calls]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeRouters()
        self.addCleanup(self.fake.close)
        self.finder = RouteFinder(None, self.fake.services)
        self.finder.gap_ms = 0
        self.addCleanup(self.finder.deleteLater)
        self.got: list[tuple] = []

    def find(self, a=A, b=B, secs: float = 8.0) -> tuple:
        n = len(self.got)
        self.finder.find(a, b, lambda points, info: self.got.append((points, info)))
        self.assertTrue(self.finder.busy)
        self.assertTrue(wait(lambda: len(self.got) > n, secs))
        self.assertFalse(self.finder.busy)
        return self.got[-1]

    def test_first_service_answers(self):
        points, info = self.find()
        self.assertEqual(info, "OpenStreetMap")
        self.assertEqual((points[0], points[-1]), ((59.917084, 10.729924), (59.920061, 10.739895)))
        self.assertEqual(self.fake.asked(), ["osrm"])
        self.assertIn("/osrm/10.730000,59.917000;10.740000,59.920000?", self.fake.calls[0][1])
        self.assertTrue(self.fake.agent.startswith("TreadmillRouteApp/"))     # ingenting som peker på brukeren

    def test_second_service_when_first_finds_no_way(self):
        for mode in ("none", "junk"):
            self.fake.mode["osrm"] = mode
            self.fake.calls.clear()
            points, info = self.find()
            self.assertEqual((info, len(points)), ("BRouter", 3))
            self.assertEqual(self.fake.asked(), ["osrm", "brouter"])
        self.find()
        self.assertEqual(self.fake.asked()[-2:], ["osrm", "brouter"])         # den første spørres like fullt neste gang

    def test_service_that_is_down_is_left_alone_for_a_while(self):
        self.fake.mode["osrm"] = "down"
        self.assertEqual(self.find()[1], "BRouter")
        self.assertEqual(self.find()[1], "BRouter")
        self.assertEqual(self.fake.asked(), ["osrm", "brouter", "brouter"])
        self.fake.mode["osrm"] = "ok"
        self.finder._down = {n: time.monotonic() - 1 for n in self.finder._down}   # hvilen er over
        self.assertEqual(self.find()[1], "OpenStreetMap")

    def test_no_way_found(self):
        self.fake.mode.update(osrm="none", brouter="none")
        self.assertEqual(self.find(), (None, "Fant ingen vei eller sti hit."))
        self.fake.mode["brouter"] = "down"
        self.assertEqual(self.find(), (None, "Fant ingen vei eller sti hit."))   # én av dem svarte

    def test_no_contact(self):
        self.fake.mode.update(osrm="down", brouter="down")
        self.assertEqual(self.find(), (None, "Fikk ikke kontakt med rutetjenesten."))
        self.assertEqual(self.find(), (None, "Fikk ikke kontakt med rutetjenesten."))
        self.assertEqual(self.fake.asked(), ["osrm", "brouter"] * 2)          # når begge hviler, prøves begge igjen

    def test_nobody_listening(self):
        self.fake.close()
        self.fake.close = lambda: None
        # Windows bruker noen sekunder på å gi opp en port ingen lytter på
        self.assertEqual(self.find(secs=30), (None, "Fikk ikke kontakt med rutetjenesten."))

    def test_cancel_and_new_request(self):
        self.finder.find(A, B, lambda *a: self.got.append(("gammel", a)))
        self.finder.cancel()
        self.assertFalse(self.finder.busy)
        self.finder.find(A, B, lambda *a: self.got.append(("avbrutt", a)))
        points, info = self.find(B, C)                                        # en ny forespørsel avløser den forrige
        wait(lambda: False, 0.3)
        self.assertEqual(len(self.got), 1)
        self.assertEqual(info, "OpenStreetMap")

    def test_warm_only_connects(self):
        self.finder.warm()                                                    # den lokale tjeneren er ikke https
        wait(lambda: False, 0.2)
        self.assertEqual(self.fake.calls, [])
        real = RouteFinder()
        self.addCleanup(real.deleteLater)
        real.nam = mock.Mock()
        real.warm()
        real.nam.connectToHostEncrypted.assert_called_once_with("routing.openstreetmap.de", 443)
        real._down[0] = time.monotonic() + 60                                 # en tjeneste som hviler får være i fred
        real.warm()
        self.assertEqual(real.nam.connectToHostEncrypted.call_count, 1)

    def test_at_most_one_request_per_gap(self):
        self.finder.gap_ms = 400
        sent = []
        for _ in range(3):
            self.find()
            sent.append(self.finder._last[0])                                 # da forespørselen ble sendt
        self.assertEqual(len(self.fake.calls), 3)
        self.assertGreaterEqual(min(b - a for a, b in zip(sent, sent[1:])), 0.399)


class FakeFinder:
    """Rutetjenesten slik kartsiden ser den. Testen svarer selv når den vil."""

    def __init__(self):
        self.asked: list[tuple] = []
        self.done = None
        self.cancelled = 0
        self.warmed = 0

    def warm(self):
        self.warmed += 1

    @property
    def busy(self) -> bool:
        return self.done is not None

    def find(self, a, b, done):
        self.asked.append((a, b))
        self.done = done

    def cancel(self):
        self.cancelled += 1
        self.done = None

    def answer(self, points, info="OpenStreetMap"):
        done, self.done = self.done, None
        done(points, info)

    def road(self, shift: float = 20.0):
        """Svarer med en «vei» som ligger «shift» meter nord for klikkene, med en sving på midten."""
        a, b = self.asked[-1]
        up = shift * LAT_M
        mid = ((a[0] + b[0]) / 2 + up + 150 * LAT_M, (a[1] + b[1]) / 2)
        self.answer([(a[0] + up, a[1]), mid, (b[0] + up, b[1])])


class FakeHeights:
    def __init__(self):
        self.asked: list[list] = []
        self.fail = False

    def cancel(self):
        pass

    def fetch(self, points, done):
        self.asked.append(list(points))
        if self.fail:
            done(None, "Fikk ikke hentet høyder. Sjekk nettforbindelsen.")
        else:
            done([100.0 + (p[0] - 59.9) * 1000 for p in points], "Kartverket")


class PageTests(unittest.TestCase):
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
        self.app.toast = mock.Mock()
        self.page = self.app.page_route
        self.finder = self.page.finder = FakeFinder()
        self.heights = self.page.fetcher = FakeHeights()
        self.page.set_draw(True)
        self.page.clear()                 # ei ny, tom tegning
        self.finder.cancelled = 0

    def tearDown(self):
        self.app.timer.stop()
        self.page.fetch_timer.stop()
        self.app.closing = True
        self.app.close()
        self.app.deleteLater()
        qapp.processEvents()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def click(self, at: tuple) -> None:
        self.page._map_clicked(*at)

    def heights_now(self) -> None:
        """Høydene hentes ellers et øyeblikk etter siste endring."""
        if self.page.fetch_timer.isActive():
            self.page.fetch_timer.stop()
            self.page._fetch()

    def check_whole(self) -> None:
        """Ruta henger sammen, og punktene brukeren ser ligger på den i riktig rekkefølge."""
        pts = self.page.route.points
        self.assertLessEqual(max(haversine(a, b) for a, b in zip(pts, pts[1:])), 25.5)
        self.assertIsNotNone(R.split(pts, self.page.route.waypoints))

    def test_route_follows_the_road_between_clicks(self):
        self.assertEqual(self.finder.warmed, 1)                               # koblet til da tegningen ble slått på
        self.click(A)
        self.assertEqual((self.finder.asked, self.page.vertices), ([], [A]))
        self.click(B)
        self.assertEqual(self.finder.asked, [(A, B)])
        self.assertEqual(self.page.map.pending, [A, B])                       # stiplet linje mens vi venter
        self.assertLess(len(self.page.route.points), 2)
        self.finder.road()
        pts = self.page.route.points
        self.assertEqual(self.page.map.pending, [])
        self.assertAlmostEqual(haversine(pts[0], A), 20, delta=0.5)            # begge ender er flyttet inn på veien
        self.assertAlmostEqual(haversine(pts[-1], B), 20, delta=0.5)
        self.assertEqual(self.page.vertices, [pts[0][:2], pts[-1][:2]])
        self.assertEqual(self.page.map.vertices, self.page.vertices)
        self.assertGreater(length(pts), haversine(A, B) + 20)                  # svingen er med
        self.check_whole()
        self.app.toast.assert_not_called()

    def test_heights_are_fetched_and_the_route_is_remembered(self):
        self.click(A)
        self.click(B)
        self.finder.road()
        self.assertFalse(self.page.route.has_elevation)
        self.heights_now()
        self.assertTrue(self.page.route.has_elevation)
        self.assertGreater(self.page.prof.total, 600)
        self.assertEqual(self.page.source, "Kartverket")
        saved = R.load_gpx(self.page.autosave)
        self.assertEqual(len(saved.waypoints), 2)
        self.assertEqual(len(saved.points), len(self.page.route.points))
        self.click(C)
        self.finder.road()
        self.heights_now()
        self.assertEqual(len(self.heights.asked), 2)
        first, second = (set(map(self.page._key, batch)) for batch in self.heights.asked)
        self.assertFalse(first & second)                                      # bare den nye strekningen hentes

    def test_quick_clicks_are_taken_in_order(self):
        for at in (A, B, C):
            self.click(at)
        self.assertEqual(self.finder.asked, [(A, B)])                         # én om gangen
        self.assertEqual(self.page.map.pending, [A, B, C])
        self.finder.road()
        b_on_road = self.page.vertices[1]
        self.assertEqual(self.finder.asked[1], (b_on_road, C))                # neste begynner der forrige endte
        self.assertEqual(self.page.map.pending, [b_on_road, C])
        self.assertEqual(len(self.page.route.waypoints), 2)                   # C lagres ikke før veien dit er funnet
        self.finder.road(shift=0)
        self.assertEqual(len(self.page.legs), 2)
        self.assertNotIn(None, self.page.legs)
        self.check_whole()

    def test_undo(self):
        for at in (A, B, C):
            self.click(at)
        self.page.undo()                                                      # C ventet bare i køen
        self.assertEqual((len(self.page.vertices), self.finder.cancelled), (2, 0))
        self.finder.road()
        whole = list(self.page.route.points)
        self.click(C)
        self.page.undo()                                                      # C var det tjenesten jobbet med
        self.assertEqual(self.finder.cancelled, 1)
        self.assertFalse(self.finder.busy)
        self.assertEqual(self.page.route.points, whole)
        self.click(C)
        self.finder.road()
        self.assertGreater(len(self.page.route.points), len(whole))
        self.page.undo()
        self.assertEqual(self.page.route.points, whole)
        self.page.undo()
        self.assertEqual((len(self.page.vertices), self.page.legs), (1, []))
        self.assertLess(len(self.page.route.points), 2)
        self.page.undo()
        self.page.undo()                                                      # ingenting igjen å angre
        self.assertEqual(self.page.vertices, [])

    def test_straight_line_mode(self):
        self.assertTrue(self.page.snap)
        self.click(A)
        self.click(B)
        self.finder.road()
        self.page.seg_snap.set_value(False, emit=True)
        self.assertFalse(self.app.settings["route_snap"])
        self.assertIn("rett linje", self.page.lbl_src.text())
        b_on_road = self.page.vertices[1]
        self.click(C)
        self.assertEqual(len(self.finder.asked), 1)                           # tjenesten spørres ikke
        self.assertEqual(self.page.vertices[2], C)                            # punktet blir der det ble klikket
        self.assertAlmostEqual(length(self.page.legs[1]), haversine(b_on_road, C), delta=0.5)
        self.check_whole()
        warmed = self.finder.warmed
        self.page.seg_snap.set_value(True, emit=True)
        self.assertEqual(self.finder.warmed, warmed + 1)                      # kobler til før neste klikk
        self.click(A)
        self.assertEqual(self.finder.asked[-1], (C, A))
        self.assertIn("vei og sti", self.page.lbl_src.text())

    def test_straight_leg_waits_for_the_road_before_it(self):
        self.click(A)
        self.click(B)
        self.page.seg_snap.set_value(False, emit=True)
        self.click(C)
        self.assertEqual(self.page.legs, [None, None])
        self.finder.road()
        self.assertNotIn(None, self.page.legs)
        self.assertEqual(self.page.legs[1][0][:2], self.page.vertices[1])     # fra der veien endte, til klikket
        self.assertEqual(self.page.legs[1][-1][:2], C)
        self.check_whole()

    def test_no_way_gives_straight_line(self):
        self.click(A)
        self.click(B)
        self.finder.answer(None, "Fant ingen vei eller sti hit.")
        self.assertEqual(self.page.vertices, [A, B])
        self.assertAlmostEqual(length(self.page.route.points), haversine(A, B), delta=0.5)
        self.app.toast.assert_called_once_with("Fant ingen vei eller sti hit. Bruker rett linje.", "warn")
        self.click(C)
        self.assertEqual(self.finder.asked[-1], (B, C))                       # neste punkt prøver vei igjen

    def test_far_from_any_road(self):
        self.click(A)
        self.click(B)
        self.finder.road(shift=400)
        text, kind = self.app.toast.call_args[0]
        self.assertEqual(kind, "info")
        self.assertIn("400 m fra punktet", text)
        self.assertIn("«Rett linje»", text)

    def test_click_that_lands_where_we_already_are(self):
        self.click(A)
        self.click(B)
        self.finder.road()
        whole = list(self.page.route.points)
        end = self.page.vertices[1]
        self.click((end[0] + 5 * LAT_M, end[1]))
        self.finder.answer([end, end])
        self.assertEqual((len(self.page.vertices), len(self.page.legs)), (2, 1))
        self.assertEqual(self.page.route.points, whole)
        self.assertEqual(self.app.toast.call_args[0][1], "info")

    def test_drawn_route_can_be_continued_next_time(self):
        for at in (A, B, C):
            self.click(at)
        self.finder.road()
        self.finder.road()
        self.heights_now()
        before = (list(self.page.vertices), [len(p) for p in self.page.legs])
        asked = len(self.heights.asked)
        self.page.clear()
        self.assertEqual((self.page.vertices, self.page.legs), ([], []))
        self.assertTrue(self.page.open_file(self.page.autosave, quiet=True))
        self.assertTrue(self.page.drawn)
        self.assertEqual([len(p) for p in self.page.legs], before[1])
        for got, want in zip(self.page.vertices, before[0]):
            self.assertLess(haversine(got, want), 0.2)                        # fila har seks desimaler
        self.page.set_draw(True)
        self.page.undo()
        self.assertEqual(len(self.page.legs), 1)
        self.assertTrue(self.page.route.has_elevation)                        # høydene fra fila brukes om igjen
        self.assertEqual(len(self.heights.asked), asked)
        self.click(C)
        self.assertEqual(self.finder.asked[-1][0], self.page.vertices[1])

    def test_older_drawn_route_becomes_one_stretch(self):
        route = Route("Gammel", [(60.0 + n * 20 * LAT_M, 10.0, 50.0) for n in range(30)],
                      [(60.0, 10.0), (60.5, 10.5), (60.0 + 29 * 20 * LAT_M, 10.0)])   # midtpunktet ligger utenfor
        R.save_gpx(route, self.page.autosave, waypoints=True)
        self.assertTrue(self.page.open_file(self.page.autosave, quiet=True))
        self.assertEqual((len(self.page.vertices), len(self.page.legs)), (2, 1))
        self.assertEqual(len(self.page.route.points), 30)
        self.page.set_draw(True)
        self.click((60.01, 10.0))
        self.assertEqual(self.finder.asked[-1][0], self.page.vertices[1])

    def test_opening_a_file_drops_what_we_waited_for(self):
        self.click(A)
        self.click(B)
        path = os.path.join(self.tmp.name, "tur.gpx")
        R.save_gpx(Route("Tur", [(60.0, 10.0, 5.0), (60.01, 10.0, 9.0)]), path)
        self.assertTrue(self.page.open_file(path))
        self.assertEqual((self.finder.cancelled, self.page.finding), (1, None))
        self.assertEqual((self.page.vertices, self.page.legs, self.page.map.pending), ([], [], []))
        self.assertEqual(self.page.route.name, "Tur")

    def test_heights_missing_then_fetched_on_next_point(self):
        self.heights.fail = True
        self.click(A)
        self.click(B)
        self.finder.road()
        self.heights_now()
        self.assertFalse(self.page.route.has_elevation)
        self.assertEqual(self.app.toast.call_args[0][1], "error")
        self.heights.fail = False
        self.click(C)
        self.finder.road()
        self.heights_now()
        self.assertTrue(self.page.route.has_elevation)                        # også for den første strekningen


if __name__ == "__main__":
    unittest.main()
