"""Tester egne løpemål: antall etapper, stedsøk og vei (med et liksom-nett), dialogen og lagringen."""
import http.server
import json
import threading
import time
import unittest
import urllib.parse
from unittest import mock

from millrunner import app as appmod
from millrunner import game as GM
from millrunner import places as PL
from millrunner import profiles as P
from millrunner import routing as RT
from millrunner.ui import familypage
from millrunner.ui.journeydialog import JourneyDialog
from tests.test_ghost import qapp
from tests.test_profiles import AppCase

START, END = (60.0, 10.0), (61.0, 10.0)        # rett nordover, ca. 111 km


def hit(name: str, lat: float, lon: float, category: str = "place", rest: str = "Bygda, Fylket, 1234, Norge") -> dict:
    return {"name": name, "lat": str(lat), "lon": str(lon), "category": category, "display_name": f"{name}, {rest}"}


class Net:
    """Liksom-nettet: stedsøk, vei og stedsnavn. Husker alt som spørres om."""

    def __init__(self):
        self.places = {"Sørby": [hit("Sørby", *START)], "Nordby": [hit("Nordby", *END)]}
        self.names = lambda lat: [f"Sted {round((lat - 60) * 100)}"]     # navn etter hvor langt nord punktet er
        self.route = "ok"           # ok, ingen (finnes ingen vei), nede (tjenesten svarer ikke)
        self.down = set()           # "search", "reverse"
        self.calls: list[tuple] = []
        self.sleeps: list[float] = []

    def get(self, url: str, timeout: float = 20.0) -> bytes:
        self.calls.append((url, timeout))
        if url.startswith(PL.SEARCH):
            if "search" in self.down:
                raise OSError("nede")
            q = urllib.parse.unquote_plus(url.split("q=")[1].split("&")[0])
            return json.dumps(self.places.get(q, [])).encode()
        if url.startswith(PL.REVERSE):
            if "reverse" in self.down:
                raise OSError("nede")
            lat = float(url.split("lat=")[1].split("&")[0])
            names = self.names(lat)
            return json.dumps({"name": names[0] if names else None,
                               "address": dict(zip(PL.LEVELS, names[1:]))}).encode()
        if self.route == "nede" or (self.route == "bare-brouter" and "brouter" not in url):
            raise OSError("nede")
        if self.route == "ingen":
            return json.dumps({"code": "NoRoute"} if "brouter" not in url else {"features": []}).encode()
        coords = [[10.0, 60.0 + k / 100] for k in range(101)]
        if "brouter" in url:
            return json.dumps({"features": [{"geometry": {"coordinates": coords}}]}).encode()
        return json.dumps({"code": "Ok", "routes": [{"geometry": {"coordinates": coords}}]}).encode()

    def sleep(self, secs: float) -> None:
        self.sleeps.append(secs)

    def kinds(self) -> list[str]:
        return ["search" if u.startswith(PL.SEARCH) else "reverse" if u.startswith(PL.REVERSE) else "route"
                for u, _ in self.calls]


class StageTests(unittest.TestCase):
    def test_a_long_journey_gets_more_stages_than_a_short(self):
        self.assertEqual([GM.stage_count(km) for km in (0, 8, 30, 62, 180, 320, 495, 1000, 2640, 40000)],
                         [2, 2, 2, 4, 6, 8, 10, 12, 12, 12])

    def test_even_marks_are_whole_kilometers_when_the_journey_is_long_enough(self):
        self.assertEqual(GM.even_marks(345.6, 8), [43, 86, 130, 173, 216, 259, 302, 346])
        self.assertEqual(GM.even_marks(3.0, 4), [0.8, 1.5, 2.2, 3.0])
        self.assertEqual(GM.even_marks(0.2, 12), [0.1, 0.2])            # like tall slås sammen
        self.assertEqual(GM.even_marks(100, 1), [100])
        self.assertEqual(len(GM.even_marks(5000, 99)), GM.MAX_STOPS - 1)

    def test_stops_are_cleaned_and_checked(self):
        self.assertEqual(GM.clean_stops([("  Sør   by ", "0"), ("Midt", 12.04), ["Nord", 30.0]]),
                         (("Sør by", 0), ("Midt", 12), ("Nord", 30)))
        self.assertEqual(GM.clean_stops([("A", 0), ("B", 2.55)])[1], ("B", 2.5))
        self.assertEqual(len(GM.clean_stops([("x" * 60, 0), ("B", 1)])[0][0]), GM.MAX_PLACE)
        for rows, text in (([("A", 0)], "både start og mål"),
                           ([("A", 0), ("", 5)], "må ha et navn"),
                           ([("A", 1), ("B", 5)], "starte på 0 km"),
                           ([("A", 0), ("B", 5), ("C", 5)], "C må ligge lenger ut"),
                           ([("A", 0), ("B", "mange")], ""),
                           ([("A", 0), ("B", GM.MAX_KM + 1)], "for lang"),
                           ([(str(n), n) for n in range(GM.MAX_STOPS + 1)], "opptil 12 etapper"),
                           (5, "kunne ikke leses")):
            with self.assertRaises(ValueError) as e:
                GM.clean_stops(rows)
            self.assertIn(text, str(e.exception))

    def test_a_new_journey_gets_its_own_id_and_a_name(self):
        j = GM.make_journey("", [("Sørby", 0), ("Nordby", 111)], GM.JOURNEYS)
        self.assertEqual((j.id, j.name, j.km), ("egen-1", "Sørby–Nordby", 111))
        k = GM.make_journey("  Påsketuren ", [("A", 0), ("B", 5)], list(GM.JOURNEYS) + [j])
        self.assertEqual((k.id, k.name), ("egen-2", "Påsketuren"))
        self.assertEqual(GM.make_journey("", [("A", 0), ("B", 5)], [k], "bergen").id, "bergen")     # endret: samme id

    def test_the_list_survives_saving_and_a_damaged_file(self):
        self.assertEqual(GM.journeys(None), list(GM.JOURNEYS))
        own = GM.make_journey("", [("Sørby", 0), ("Midt", 55.5), ("Nordby", 111)], [])
        data = json.loads(json.dumps([GM.journey_json(j) for j in (own, GM.JOURNEY["bergen"])]))
        self.assertEqual(GM.journeys(data), [own, GM.JOURNEY["bergen"]])
        broken = [{"id": "a"}, "tull", {"id": "b", "stops": [["A", 0]]}, GM.journey_json(own),
                  GM.journey_json(own), {"id": "", "stops": [["A", 0], ["B", 1]]}, None]
        self.assertEqual(GM.journeys(broken), [own])                    # bare den hele, og bare én gang
        self.assertEqual(GM.journeys([{"id": "a"}]), list(GM.JOURNEYS))
        self.assertEqual(GM.journeys([]), list(GM.JOURNEYS))
        many = [{"id": f"j{n}", "stops": [["A", 0], ["B", 1]]} for n in range(GM.MAX_JOURNEYS + 5)]
        self.assertEqual(len(GM.journeys(many)), GM.MAX_JOURNEYS)


class PlaceTests(unittest.TestCase):
    def test_search_prefers_a_place_over_a_boundary(self):
        body = json.dumps([hit("Nordby", 1, 2, "boundary", "Fylket, Norge"), hit("Nordby", 61, 10)]).encode()
        p = PL.parse_search(body, "Nordby")
        self.assertEqual((p.name, p.lat, p.lon, p.label), ("Nordby", 61.0, 10.0, "Nordby, Bygda, Fylket"))
        only = PL.parse_search(json.dumps([hit("Nordby", 1, 2, "boundary", "Fylket, Norge")]).encode(), "Nordby")
        self.assertEqual((only.lat, only.label), (1.0, "Nordby, Fylket, Norge"))
        self.assertIn("q=Nord+by", PL.search_url("Nord by"))
        self.assertIn("format=jsonv2", PL.search_url("x"))
        for body, text in ((b"[]", "Fant ikke stedet «Ingensteds»"), (b"<html>", "Uventet svar"),
                           (b'[{"lat": "x", "lon": "1"}]', "Uventet svar"), (b'{"a": 1}', "Fant ikke"),
                           (json.dumps([hit("X", 95, 10)]).encode(), "Fant ikke")):
            with self.assertRaises(PL.PlaceError) as e:
                PL.parse_search(body, "Ingensteds")
            self.assertIn(text, str(e.exception))

    def test_reverse_gives_the_most_local_name_first(self):
        body = json.dumps({"name": "Lia", "address": {"municipality": "Storkommunen", "village": "Lia",
                                                      "town": "  Byen  ", "road": "Veien"}}).encode()
        self.assertEqual(PL.parse_reverse(body), ["Lia", "Byen", "Storkommunen"])
        self.assertEqual(PL.parse_reverse(b'{"error": "Unable to geocode"}'), [])
        self.assertEqual(PL.parse_reverse(b"tull"), [])
        self.assertEqual(PL.parse_reverse(b"[1]"), [])
        self.assertIn("lat=60.12346&lon=10.00000", PL.reverse_url(60.123456, 10))
        self.assertIn("zoom=13", PL.reverse_url(1, 2))

    def test_points_along_the_road(self):
        road = PL.Road(None, None, [(60.0, 10.0), (60.1, 10.0), (60.3, 10.0)], [])
        road.marks = PL.measure(road.points)
        self.assertAlmostEqual(road.km, 33.36, delta=0.1)
        self.assertEqual(PL.point_at(road, -1), (60.0, 10.0))
        self.assertEqual(PL.point_at(road, 999), (60.3, 10.0))
        lat, lon = PL.point_at(road, road.km / 2)
        self.assertAlmostEqual(lat, 60.15, places=3)
        self.assertEqual(lon, 10.0)
        self.assertEqual(PL.measure([(60.0, 10.0)]), [0.0])

    def test_finds_the_road_between_two_places(self):
        net, told = Net(), []
        road = PL.find_road("Sørby", "Nordby", net.get, net.sleep, told.append)
        self.assertEqual((road.start.name, road.end.name, len(road.points)), ("Sørby", "Nordby", 101))
        self.assertAlmostEqual(road.km, 111.2, delta=0.3)
        self.assertEqual(net.kinds(), ["search", "search", "route"])
        self.assertEqual(net.sleeps, [PL.PAUSE])                        # pause mellom oppslagene hos stedsøket
        self.assertEqual(net.calls[2][1], 90.0)                         # en lang vei tar tid å regne ut
        self.assertIn("10.000000,60.000000;10.000000,61.000000", net.calls[2][0])
        self.assertEqual(told, ["Finner Sørby …", "Finner Nordby …", "Finner veien fra Sørby til Nordby …"])

    def test_the_second_service_takes_over(self):
        net = Net()
        net.route = "bare-brouter"
        road = PL.find_road("Sørby", "Nordby", net.get, net.sleep)
        self.assertEqual(len(road.points), 101)
        self.assertEqual(len(net.calls), 2 + len(RT.SERVICES))

    def test_explains_what_went_wrong(self):
        def fails(change) -> str:
            net = Net()
            change(net)
            with self.assertRaises(PL.PlaceError) as e:
                PL.find_road("Sørby", "Nordby", net.get, net.sleep)
            return str(e.exception)

        self.assertEqual(fails(lambda n: n.places.pop("Nordby")), "Fant ikke stedet «Nordby».")
        self.assertEqual(fails(lambda n: n.down.add("search")), "Fikk ikke kontakt med stedsøket. Sjekk nettet.")
        self.assertEqual(fails(lambda n: n.places.update(Nordby=[hit("Nordby", 60.001, 10.0)])),
                         "Start og mål er samme sted.")
        self.assertEqual(fails(lambda n: setattr(n, "route", "ingen")), "Fant ingen vei fra Sørby til Nordby.")
        self.assertEqual(fails(lambda n: setattr(n, "route", "nede")),
                         "Fikk ikke kontakt med rutetjenesten. Sjekk nettet.")

    def test_names_the_place_where_each_stage_ends(self):
        net, told = Net(), []
        road = PL.find_road("Sørby", "Nordby", net.get, net.sleep)
        net.calls.clear(), net.sleeps.clear()
        stops = PL.name_stops(road, None, net.get, net.sleep, told.append)
        self.assertEqual(GM.stage_count(road.km), 5)
        self.assertEqual(stops, [("Sørby", 0), ("Sted 20", 22), ("Sted 40", 44), ("Sted 60", 67), ("Sted 80", 89),
                                 ("Nordby", 111)])
        self.assertEqual(net.kinds(), ["reverse"] * 4)
        self.assertEqual(net.sleeps, [PL.PAUSE] * 4)                    # aldri to oppslag uten pause
        self.assertEqual((told[0], told[-1]), ("Finner stedsnavn 1 av 4 …", "Finner stedsnavn 4 av 4 …"))
        GM.clean_stops(stops)                                           # forslaget kan lagres som det er
        self.assertEqual([km for _, km in PL.name_stops(road, 2, net.get, net.sleep)], [0, 56, 111])
        self.assertEqual(len(PL.name_stops(road, 12, net.get, net.sleep)), 13)

    def test_names_are_not_repeated_and_missing_ones_can_be_typed(self):
        net = Net()
        road = PL.find_road("Sørby", "Nordby", net.get, net.sleep)
        net.names = lambda lat: ["Sørby", "Dalen", "Storkommunen"] if lat < 60.5 else []
        self.assertEqual([n for n, _ in PL.name_stops(road, 5, net.get, net.sleep)],
                         ["Sørby", "Dalen", "Storkommunen", "Etappe 3", "Etappe 4", "Nordby"])
        net.down.add("reverse")                                         # uten nett: veien er der, navnene skrives selv
        self.assertEqual([n for n, _ in PL.name_stops(road, 3, net.get, net.sleep)],
                         ["Sørby", "Etappe 1", "Etappe 2", "Nordby"])
        with self.assertRaises(PL.PlaceError):
            PL.name_stops(road, 5, net.get, net.sleep, stop=lambda: True)

    def test_requests_say_who_asks_without_saying_who_runs(self):
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.update(agent=self.headers.get("User-Agent"), path=self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"[]")

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_port}/search"
            self.assertEqual(PL.get(PL.search_url("Nordby", base)), b"[]")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen["agent"], PL.USER_AGENT)
        self.assertEqual(seen["agent"], "TreadmillRouteApp/2.1 (desktop; Qt)")
        self.assertTrue(seen["path"].startswith("/search?q=Nordby&"))


class JourneyAppTests(AppCase):
    def setUp(self):
        super().setUp()
        self.net = Net()
        for p in (mock.patch.object(PL, "get", self.net.get), mock.patch.object(PL, "wait", self.net.sleep)):
            p.start()
            self.addCleanup(p.stop)

    def dialog(self, journey=None) -> JourneyDialog:
        dlg = JourneyDialog(self.app, self.app, journey)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def suggest(self, dlg: JourneyDialog) -> None:
        dlg.suggest()
        self.wait(lambda: dlg.btn_suggest.isEnabled())

    def names(self, dlg: JourneyDialog) -> list:
        return [(r.ed_name.text(), r.ed_km.text()) for r in dlg.rows]

    def test_starts_with_the_built_in_journeys(self):
        a = self.app
        self.assertEqual(a.journeys, list(GM.JOURNEYS))
        self.assertIsNone(a.settings["journeys"])
        self.assertEqual(a.journey().id, "bergen")
        self.assertEqual(a.page_family.btn_journey.text(), "Oslo–Bergen")
        a.set_journey("finnes-ikke")
        self.assertEqual(a.journey().id, "bergen")

    def test_suggests_stages_between_two_places(self):
        dlg = self.dialog()
        self.assertEqual(self.names(dlg), [("", "0"), ("", "")])
        dlg.suggest()                                                   # ingenting skrevet ennå
        self.assertIn("Skriv både", dlg.lbl_status.text())
        self.assertEqual(self.net.calls, [])
        dlg.ed_from.setText("Sørby")
        dlg.ed_to.setText("Nordby")
        self.suggest(dlg)
        self.assertEqual(self.names(dlg), [("Sørby", "0"), ("Sted 20", "22"), ("Sted 40", "44"), ("Sted 60", "67"),
                                           ("Sted 80", "89"), ("Nordby", "111")])
        self.assertIn("Sørby, Bygda, Fylket → Nordby, Bygda, Fylket: 111 km til fots, 5 etapper.",
                      dlg.lbl_status.text())
        self.assertEqual(dlg.lbl_total.text(), "5 etapper, 111 km til sammen")
        self.assertEqual(self.net.kinds(), ["search", "search", "route"] + ["reverse"] * 4)

        self.net.calls.clear()                                          # et annet antall: veien slås ikke opp på nytt
        dlg.st_count.setText("3")
        self.suggest(dlg)
        self.assertEqual([km for _, km in self.names(dlg)], ["0", "37", "74", "111"])
        self.assertEqual(self.net.kinds(), ["reverse"] * 2)

        dlg.save()
        j = dlg.journey
        self.assertEqual((j.id, j.name, len(j.stops), j.km), ("egen-1", "Sørby–Nordby", 4, 111))
        self.assertEqual(dlg.result(), 1)

    def test_problems_are_explained_in_the_dialog(self):
        dlg = self.dialog()
        dlg.ed_from.setText("Sørby")
        dlg.ed_to.setText("Ingensteds")
        dlg._ends_edited()
        self.suggest(dlg)
        self.assertEqual(dlg.lbl_status.text(), "Fant ikke stedet «Ingensteds».")
        self.assertEqual(self.names(dlg), [("Sørby", "0"), ("Ingensteds", "")])      # det som sto, står
        dlg.save()
        self.assertIn("hvor mange kilometer det er til Ingensteds", dlg.lbl_status.text())
        self.assertIsNone(dlg.journey)
        self.net.down.add("reverse")
        dlg.ed_to.setText("Nordby")
        self.suggest(dlg)
        self.assertIn("Noen steder fikk ikke navn", dlg.lbl_status.text())
        self.assertEqual(self.names(dlg)[1], ("Etappe 1", "22"))

    def test_everything_can_be_typed_by_hand(self):
        dlg = self.dialog()
        dlg.ed_from.setText("Hjemme")
        dlg.ed_to.setText("Hytta")
        dlg._ends_edited()
        dlg.rows[-1].ed_km.setText("42,5")
        self.assertEqual(dlg.lbl_total.text(), "1 etappe, 42,5 km til sammen")
        dlg.add_stop()
        self.assertEqual(self.names(dlg), [("Hjemme", "0"), ("", "21"), ("Hytta", "42,5")])
        dlg.save()
        self.assertEqual(dlg.lbl_status.text(), "Alle stedene må ha et navn.")
        dlg.rows[1].ed_name.setText("Butikken")
        dlg.rows[1].ed_km.setText("50")
        dlg.save()
        self.assertEqual(dlg.lbl_status.text(), "Hytta må ligge lenger ut enn stedet før.")
        dlg.rows[1].btn_del.click()
        self.assertEqual(len(dlg.rows), 2)
        self.assertFalse(dlg.rows[0].btn_del.isEnabled() or dlg.rows[1].btn_del.isEnabled())    # start og mål blir
        self.assertFalse(dlg.rows[0].ed_km.isEnabled())
        dlg.ed_name.setText("Hytteturen")
        dlg.save()
        self.assertEqual((dlg.journey.name, dlg.journey.stops), ("Hytteturen", (("Hjemme", 0), ("Hytta", 42.5))))
        for _ in range(GM.MAX_STOPS):
            dlg.add_stop()
        self.assertEqual(len(dlg.rows), GM.MAX_STOPS)
        self.assertFalse(dlg.btn_add.isEnabled())
        dlg.resize(900, 700)
        dlg.grab()                                                      # dialogen lar seg tegne

    def test_a_new_journey_is_chosen_and_remembered(self):
        a, page = self.app, self.app.page_family
        own = GM.make_journey("", [("Hjemme", 0), ("Butikken", 4), ("Hytta", 10)], a.journeys)
        asked = []

        class Fake:
            deleted = False

            def __init__(self, parent, app, journey=None):
                self.journey = own

            def exec(self):
                return 1

        me = a.profile
        j = P.Journal(P.journal_path(a.lop_dir(), me.id))
        j.entries = [P.Entry(time.time() - 3600, P.WORKOUT, "Løp", "okt-a", 1800, 6000, True, True, 60)]
        j.save()
        a.journal = j
        with mock.patch.object(familypage, "JourneyDialog", Fake), \
                mock.patch.object(familypage.dialogs, "ask", lambda *args, **kw: asked.append(args[1]) or "keep"):
            page.new_journey()
        self.assertEqual(asked, ["Starte fra null?"])
        self.assertEqual((a.journey(), len(a.journeys), a.settings["journey"]), (own, 4, "egen-1"))
        self.assertEqual(page.btn_journey.text(), "Hjemme–Hytta")
        trip = page.trip.trip
        self.assertEqual((trip.journey.id, trip.km, trip.at, trip.next_name, trip.next_km), ("egen-1", 6.0, 1, "Hytta", 4.0))
        self.assertIn("6,0 km av 10 km", page.lbl_trip.text())
        self.assertEqual(GM.reached(a.journey(), 3.0, 6.0), ["Butikken"])           # stedene gir fortsatt jubel
        self.assertIn(("Løpemålet Hjemme–Hytta er lagret.", "ok"), self.toasts)
        page.resize(1100, 700)
        page.grab()

        with mock.patch.object(familypage, "JourneyDialog", Fake), \
                mock.patch.object(familypage.dialogs, "ask", lambda *args, **kw: "now"):
            own = GM.make_journey("Neste", [("A", 0), ("B", 3)], a.journeys)
            page.new_journey()                                          # denne gangen: start fra null
        self.assertEqual((a.journey().name, page.trip.trip.km), ("Neste", 0.0))
        self.assertGreater(a.settings["journey_from"], time.time() - 5)

        self.close_app(a)                                               # alt står der neste gang programmet starter
        self.app = b = self.new_app()
        self.assertEqual([x.name for x in b.journeys], ["Oslo–Lillehammer", "Oslo–Bergen", "Norge på langs",
                                                        "Hjemme–Hytta", "Neste"])
        self.assertEqual(b.journey().id, "egen-2")
        self.assertEqual(b.page_family.btn_journey.text(), "Neste")

    def test_a_journey_can_be_edited_and_deleted(self):
        a, page = self.app, self.app.page_family
        bergen = a.journey()
        dlg = self.dialog(bergen)
        self.assertEqual((dlg.ed_from.text(), dlg.ed_to.text(), dlg.ed_name.text()), ("Oslo", "Bergen", "Oslo–Bergen"))
        self.assertEqual(len(dlg.rows), 9)
        self.assertTrue(dlg.btn_delete.isEnabled())
        dlg.rows[1].ed_name.setText("Sundvollen")
        dlg.rows[1].ed_km.setText("40")
        dlg.save()
        self.assertEqual((dlg.journey.id, dlg.journey.stops[1]), ("bergen", ("Sundvollen", 40)))
        a.save_journey(dlg.journey)
        self.assertEqual((len(a.journeys), a.journeys[1].stops[1][0]), (3, "Sundvollen"))      # samme plass i lista
        self.assertEqual(page.trip.trip.journey.stops[1], ("Sundvollen", 40))

        class Fake:
            journey = None
            deleted = True

            def __init__(self, parent, app, journey=None):
                pass

            def exec(self):
                return 1

        with mock.patch.object(familypage, "JourneyDialog", Fake):
            page.edit_journey()
        self.assertEqual([j.id for j in a.journeys], ["lillehammer", "norge"])
        self.assertEqual((a.journey().id, page.btn_journey.text()), ("lillehammer", "Oslo–Lillehammer"))
        self.assertIn(("Løpemålet Oslo–Bergen er slettet.", "ok"), self.toasts)
        self.assertTrue(a.delete_journey("norge"))
        self.assertFalse(a.delete_journey("lillehammer"))               # det siste blir stående
        last = self.dialog(a.journey())
        self.assertFalse(last.btn_delete.isEnabled())
        last.delete(ask=False)
        self.assertFalse(last.deleted)
        self.assertEqual(a.settings["journeys"], [GM.journey_json(GM.JOURNEY["lillehammer"])])

    def test_the_list_has_room_for_thirty(self):
        a = self.app
        while len(a.journeys) < GM.MAX_JOURNEYS:
            self.assertTrue(a.save_journey(GM.make_journey("", [("A", 0), ("B", 5)], a.journeys)))
        chosen = a.journey()
        extra = GM.make_journey("", [("A", 0), ("C", 9)], a.journeys)
        self.assertFalse(a.save_journey(extra))
        self.assertEqual((len(a.journeys), a.journey()), (GM.MAX_JOURNEYS, chosen))
        self.assertIn("Slett et først", self.toasts[-1][0])
        again = GM.make_journey("Endret", [("A", 0), ("B", 6)], a.journeys, chosen.id)     # å endre går fortsatt
        self.assertTrue(a.save_journey(again))
        self.assertEqual(a.journey().name, "Endret")

    def test_an_unknown_choice_falls_back_to_the_first(self):
        self.close_app(self.app)
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            s = json.load(f)
        s["journey"] = "egen-9"
        s["journeys"] = [{"id": "x", "name": "", "stops": [["A", 0], ["B", 7]]}, {"id": "ødelagt"}]
        with open(appmod.SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f)
        self.app = a = self.new_app()
        self.assertEqual(([j.name for j in a.journeys], a.journey().id), (["A–B"], "x"))
        self.assertEqual(a.page_family.btn_journey.text(), "A–B")

    def test_closing_the_dialog_drops_a_late_answer(self):
        dlg = self.dialog()
        dlg.ed_from.setText("Sørby")
        dlg.ed_to.setText("Nordby")
        gate = threading.Event()
        self.net.sleep = lambda secs: gate.wait(5)
        with mock.patch.object(PL, "wait", self.net.sleep):
            dlg.suggest()
            self.assertTrue(dlg.finder.busy)
            dlg.suggest()                                               # et nytt trykk mens vi venter gjør ingenting
            dlg.reject()
            gate.set()
            self.wait(lambda: not dlg.finder.busy)
            qapp.processEvents()
        self.assertEqual(self.names(dlg), [("", "0"), ("", "")])


if __name__ == "__main__":
    unittest.main()
