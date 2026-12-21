"""Tester leken: stjerner, medaljer, merker, rekker, familietavla, den felles reisen, ghost med forsprang og
barnevisningen."""
import os
import time
import unittest

from PySide6.QtGui import QImage, QPainter
from PySide6.QtCore import Qt

from millrunner import app as appmod
from millrunner import game as GM
from millrunner import ghost as G
from millrunner import live as L
from millrunner import profiles as P
from millrunner.ui.familypage import FamilyPage
from millrunner.ui.fun import Confetti
from tests.test_ghost import RunViewTests, even, qapp, rows
from tests.test_profiles import AppCase

NOW = time.mktime((2026, 12, 17, 18, 0, 0, 0, 0, -1))       # en torsdag


def day(back: int, hour: int = 12) -> float:
    """Klokkeslett «back» dager før torsdagen testene regner som i dag."""
    t = time.localtime(NOW)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday - back, hour, 0, 0, 0, 0, -1))


def run(back: int, km: float = 2.0, minutes: float = 12.0, kind: str = P.WORKOUT, key: str = "okt-a",
        complete: bool = True, medal: str = "", sim: bool = False, climb: float = 0.0) -> P.Entry:
    return P.Entry(day(back), kind, "Løp", key, minutes * 60, km * 1000, complete, sim, GM.stars(km * 1000), medal,
                   climb)


class StarAndMedalTests(unittest.TestCase):
    def test_one_star_every_hundred_meters(self):
        self.assertEqual([GM.stars(m) for m in (0, 99.9, 100, 250, 3000)], [0, 0, 1, 2, 30])
        self.assertEqual(GM.star_positions(350), [100.0, 200.0, 300.0])
        self.assertEqual(GM.star_positions(80), [])
        self.assertEqual(len(GM.star_positions(3000)), 30)

    def test_medal_is_measured_against_own_best(self):
        self.assertEqual(GM.medal(900, None), GM.BRONZE)        # første gang: tiden settes
        self.assertEqual(GM.medal(880, 900), GM.GOLD)
        self.assertEqual(GM.medal(900, 900), GM.SILVER)         # like fort er ikke ny bestetid
        self.assertEqual(GM.medal(944, 900), GM.SILVER)         # innenfor 5 %
        self.assertEqual(GM.medal(946, 900), GM.BRONZE)
        self.assertEqual(GM.medal_limits(900), (900, 945.0))
        self.assertIsNone(GM.medal_limits(None))
        self.assertIn("bronse", GM.medal_hint(GM.BRONZE, None, L.clock))
        self.assertEqual(GM.medal_hint(GM.SILVER, 900, L.clock), "gull under 15:00")
        self.assertEqual(GM.medal_hint(GM.BRONZE, 900, L.clock), "sølv under 15:45")

    def test_climb_from_the_incline_of_the_belt(self):
        track = [(0, 0, 8, 0.0), (60, 100, 8, 5.0), (120, 300, 8, None), (180, 500, 8, 2.0), (240, 600, 8, 2.0)]
        self.assertAlmostEqual(GM.climb_of_track(track), 0 + 200 * 0.05 + 0 + 100 * 0.02)
        self.assertEqual(GM.climb_of_track([]), 0.0)

    def test_old_journals_without_the_new_fields_still_load(self):
        old = {"start": 5.0, "kind": "rute", "name": "A", "key": "rute-x", "seconds": 600, "meters": 2000,
               "complete": True}
        e = P.Entry.from_json(old)
        self.assertEqual((e.stars, e.medal, e.climb), (0, "", 0.0))
        new = P.Entry.from_json(run(0, 3.0, medal=GM.GOLD, climb=41.26).to_json())
        self.assertEqual((new.stars, new.medal, new.climb), (30, GM.GOLD, 41.3))


class StreakTests(unittest.TestCase):
    def test_weeks_in_a_row_with_two_runs(self):
        this_week = [run(0), run(2)]                            # torsdag og tirsdag
        last_week = [run(5), run(9)]                            # lørdag og tirsdag uka før
        before = [run(12), run(13)]
        self.assertEqual(GM.week_streak([], NOW), 0)
        self.assertEqual(GM.week_streak(this_week, NOW), 1)
        self.assertEqual(GM.week_streak(this_week[:1], NOW), 0)
        self.assertEqual(GM.week_streak(this_week + last_week + before, NOW), 3)
        self.assertEqual(GM.week_streak(this_week[:1] + last_week + before, NOW), 2)    # uka er ikke over ennå
        self.assertEqual(GM.week_streak(last_week + before, NOW), 2)
        self.assertEqual(GM.week_streak(this_week + before, NOW), 1)                    # hull i forrige uke
        self.assertEqual(GM.week_streak(before, NOW), 0)                                # rekka er brutt
        self.assertEqual(GM.best_week_streak(this_week + before + [run(19), run(20)]), 2)

    def test_week_runs_monday_to_sunday(self):
        self.assertEqual(time.localtime(NOW).tm_wday, 3)
        monday, sunday, last_sunday = day(3, 1), day(-3, 23), day(4, 23)
        self.assertEqual(GM.week_number(monday), GM.week_number(sunday))
        self.assertEqual(GM.week_number(last_sunday), GM.week_number(monday) - 1)
        start, end = GM.week_bounds(NOW)
        self.assertTrue(start <= monday < sunday < end)
        self.assertLess(last_sunday, start)

    def test_days_in_a_row(self):
        self.assertEqual(GM.days_in_row([]), 0)
        self.assertEqual(GM.days_in_row([run(0), run(0, key="b")]), 1)
        self.assertEqual(GM.days_in_row([run(0), run(1), run(2), run(5), run(6)]), 3)


class BadgeTests(unittest.TestCase):
    def test_every_badge_has_its_own_id_and_can_be_reached(self):
        self.assertEqual(len({b.id for b in GM.BADGES}), len(GM.BADGES))
        top = GM.Stats(1000, 1e7, 1e6, 1e5, 400, 60, 50, 1e5, 100000, {GM.GOLD: 99, GM.SILVER: 0, GM.BRONZE: 0})
        self.assertEqual(GM.earned(top), list(GM.BADGES))
        self.assertEqual(GM.earned(GM.Stats()), [])
        for b in GM.BADGES:
            self.assertEqual(b.progress(GM.Stats()), 0.0)
            self.assertEqual(b.progress(top), 1.0)

    def test_stats_and_new_badges(self):
        entries = [run(0, 2.0), run(1, 3.2, kind=P.ROUTE, key="rute-a", medal=GM.BRONZE, climb=40),
                   run(2, 1.0, kind=P.ROUTE, key="rute-a", complete=False),
                   run(3, 1.5, kind=P.ROUTE, key="rute-b", medal=GM.GOLD, climb=20)]
        s = GM.stats(entries)
        self.assertEqual((s.runs, s.meters, s.longest, s.days_row, s.routes, s.climb, s.stars),
                         (4, 7700.0, 3200.0, 4, 2, 60.0, 77))
        self.assertEqual(s.medals, {GM.GOLD: 1, GM.SILVER: 0, GM.BRONZE: 1})
        got = {b.id for b in GM.earned(s)}
        self.assertEqual(got, {"start", "one3", "days3", "gold1"})
        more = entries + [run(4, 5.0)]
        new = GM.new_badges(s, GM.stats(more))
        self.assertEqual([b.id for b in new], ["runs5", "one5", "sum10", "stars100"])
        self.assertEqual(GM.new_badges(GM.stats(more), GM.stats(more)), [])
        ten = next(b for b in GM.BADGES if b.id == "runs10")
        self.assertAlmostEqual(ten.progress(GM.stats(more)), 0.5)


class BoardTests(unittest.TestCase):
    def test_ranked_by_own_improvement_so_the_children_can_win(self):
        far, emma, ny, lat = (P.Profile(i, n) for i, n in (("f", "Far"), ("e", "Emma"), ("n", "Ny"), ("l", "Lat")))
        people = [
            (far, [run(0, 10), run(1, 10)] + [run(7 * w + 1, 10) for w in range(1, 5)] * 2),   # 20 km mot 20
            (emma, [run(0, 1.5), run(2, 1.5)] + [run(7 * w + 1, 2) for w in range(1, 5)]),       # 3 km mot 2
            (ny, [run(1, 1.0)]),                                                                 # første uke
            (lat, [run(7 * w + 1, 4) for w in range(1, 5)]),                                     # ikke løpt
        ]
        board = GM.board(people, NOW)
        self.assertEqual([r.who.name for r in board], ["Emma", "Far", "Ny", "Lat"])
        e, f, n, lazy = board
        self.assertAlmostEqual(e.change, 50.0)
        self.assertAlmostEqual(f.change, 0.0)
        self.assertEqual((f.km, f.runs, f.usual), (20.0, 2, 20.0))
        self.assertEqual((n.change, n.km), (None, 1.0))
        self.assertAlmostEqual(lazy.change, -100.0)
        self.assertEqual([GM.change_text(r) for r in board], ["+50 %", "+0 %", "første uke", "−100 %"])
        self.assertEqual(e.streak, 1)
        self.assertEqual(GM.change_text(GM.board([(far, [])], NOW)[0]), "")


class TripTests(unittest.TestCase):
    def test_journeys_start_at_zero_and_only_go_forward(self):
        self.assertEqual(len(GM.JOURNEY), len(GM.JOURNEYS))
        for j in GM.JOURNEYS:
            dist = [d for _, d in j.stops]
            self.assertEqual(dist[0], 0)
            self.assertEqual(dist, sorted(set(dist)))
            self.assertEqual(j.km, dist[-1])

    def test_everyones_kilometers_are_added_up(self):
        far, emma = P.Profile("f", "Far"), P.Profile("e", "Emma")
        j = GM.JOURNEY["bergen"]
        trip = GM.trip(j, [(far, []), (emma, [])])
        self.assertEqual((trip.km, trip.at, trip.next_name, trip.next_km, trip.done, trip.shares),
                         (0.0, 0, "Hønefoss", 57.0, False, []))
        people = [(emma, [run(1, 20), run(30, 10)]), (far, [run(2, 40)])]
        trip = GM.trip(j, people)
        self.assertEqual((trip.km, trip.at, trip.next_name, trip.next_km), (70.0, 1, "Flå", 50.0))
        self.assertEqual([(w.name, km) for w, km in trip.shares], [("Far", 40.0), ("Emma", 30.0)])
        self.assertAlmostEqual(trip.frac, 70 / 495)
        trip = GM.trip(j, people, since=day(10))                # reisen ble startet på nytt for ti dager siden
        self.assertEqual((trip.km, trip.at), (60.0, 1))
        trip = GM.trip(j, [(far, [run(1, 600)])])
        self.assertEqual((trip.km, trip.done, trip.next_name, trip.at), (495.0, True, "", len(j.stops) - 1))

    def test_stops_reached_by_a_run(self):
        j = GM.JOURNEY["bergen"]
        self.assertEqual(GM.reached(j, 50, 56.9), [])
        self.assertEqual(GM.reached(j, 50, 57), ["Hønefoss"])
        self.assertEqual(GM.reached(j, 57, 60), [])
        self.assertEqual(GM.reached(j, 0, 125), ["Hønefoss", "Flå"])
        self.assertEqual(GM.reached(j, 490, 495), ["Bergen"])


class HandicapTests(unittest.TestCase):
    def test_my_head_start_puts_the_ghost_behind_the_line(self):
        dad = even(12.0, 3000)                                  # 900 s
        g = G.handicap(dad, 300)
        self.assertIs(g.plain, dad)
        self.assertIs(dad.plain, dad)
        self.assertAlmostEqual(g.dist_at(0), -300)
        self.assertAlmostEqual(g.time_at(0), 90, delta=0.5)     # så lenge bruker ghosten på å nå startstreken
        self.assertAlmostEqual(g.seconds, 990, delta=0.5)       # og den må løpe 300 m lenger
        self.assertAlmostEqual(g.dist_at(990), 3000, delta=0.5)
        self.assertTrue(g.complete)
        dt, dm = G.gap(g, 0.0, 0.0)
        self.assertAlmostEqual(dm, 300)
        self.assertAlmostEqual(dt, -90, delta=0.5)
        kid = 3000 / 940                                        # barnet løper på 15:40 og vinner med forspranget
        dt, dm = G.gap(g, 470, 470 * kid)
        self.assertLess(dt, 0)
        self.assertGreater(dm, 0)

    def test_the_ghosts_head_start_puts_it_out_on_the_course(self):
        kid = even(6.0, 3000)                                   # 1800 s
        g = G.handicap(kid, -500)
        self.assertAlmostEqual(g.dist_at(0), 500)
        self.assertAlmostEqual(g.seconds, 1500, delta=0.5)
        self.assertAlmostEqual(g.dist_at(1500), 3000, delta=0.5)
        self.assertEqual(g.dist_at(5000), 3000)
        self.assertAlmostEqual(g.time_at(1000), 300, delta=0.5)
        self.assertTrue(all(b[0] >= a[0] and b[1] >= a[1] for a, b in zip(g.track, g.track[1:])))

    def test_nothing_to_shift(self):
        r = even(10.0, 3000)
        self.assertIs(G.handicap(r, 0), r)
        self.assertIsNone(G.handicap(None, 200))
        stopped = even(10.0, 3000, stop=800)
        g = G.handicap(stopped, 200)
        self.assertFalse(g.complete)
        self.assertAlmostEqual(g.track[-1][1], 600)
        self.assertNotIn("src", r.to_json())
        self.assertIs(G.handicap(G.handicap(r, 200), 100).plain, r)


class FunViewTests(RunViewTests):
    """Fullskjermvisningen med stjerner, medaljer, barnevisning og en annen løpers ghost."""

    def test_every_phase_can_be_drawn(self):
        pass                                                    # dekket i test_ghost

    test_small_window_pace_and_extra_numbers = test_route_without_heights_or_with_two_points = \
        test_verdict_after_the_run = test_panels_are_drawn_once_and_reused = test_every_phase_can_be_drawn

    def test_stars_are_counted_and_picked(self):
        st = self.state(1450.0)
        v = self.view(st, [])
        self.assertEqual(len(v.star_pos), 30)
        tiles = {t[0]: t for t in v._tiles(L.snapshot(st, self.course))}
        self.assertEqual(tiles["STJERNER"][1:3], ("14", "av 30"))
        self.draw(v)
        self.assertEqual((v._stars_seen, v._pops), (14, []))    # åpnet midt i løpet: ingen av dem spretter
        st.distance = 1620.0
        v.shown_d = 1620.0
        self.draw(v)
        self.assertEqual(v._stars_seen, 16)
        self.assertEqual([n for n, _ in v._pops], [14, 15])
        for follow in (True, False):                            # hele ruta: færre og mindre stjerner
            v.set_follow(follow)
            self.draw(v)

    def test_medal_the_runner_is_heading_for(self):
        st = self.state(1500.0, speed=10.0)                     # antatt sluttid 18:00
        for runs, medal, hint in (([], GM.BRONZE, "første løp gir bronse"),
                                  ([even(9.0, 3000)], GM.GOLD, "foran bestetiden 20:00"),
                                  ([even(10.2, 3000)], GM.SILVER, "gull under 17:39"),
                                  ([even(12.0, 3000)], GM.BRONZE, "sølv under 15:45")):
            v = self.view(st, runs)
            tile = next(t for t in v._tiles(L.snapshot(st, self.course)) if t[0] == "ANTATT SLUTTID")
            self.assertEqual((tile[2], tile[4]), (hint, "medal:" + medal))
            self.draw(v)

    def test_medal_on_the_finish_card(self):
        st = self.state(3000.0, speed=10.0, phase="done")       # 1080 s
        st.track = rows(10.0, 1080.0)
        for runs, medal in (([], GM.BRONZE), ([even(9.0, 3000)], GM.GOLD), ([even(10.2, 3000)], GM.SILVER),
                            ([even(12.0, 3000)], GM.BRONZE)):
            v = self.view(st, runs)
            self.assertEqual(v._verdict(st)[0][4], ("medal", medal))
            self.draw(v)

    def test_kid_view_has_few_big_numbers_and_the_runners_own_figure(self):
        st = self.state(1450.0)
        emma = P.Profile("e", "Emma", P.COLORS[2], "🦊")
        v = self.view(st, [even(9.0, 3000)], kid=True, who=emma, streak=3)
        self.assertEqual([t[0] for t in v._tiles(L.snapshot(st, self.course))], ["TID", "STJERNER", "MÅL", "MEDALJE"])
        kid = self.draw(v)
        seen = []
        v.view_changed.connect(lambda: seen.append(v.kid))
        self.key(v, Qt.Key_B)
        self.assertEqual((v.kid, v.seg_kid.value(), seen), (False, False, [False]))
        self.assertIn("HØYDEMETER", [t[0] for t in v._tiles(L.snapshot(st, self.course))])
        self.assertNotEqual(self.draw(v), kid)
        v.seg_kid.set_value(True, emit=True)
        self.assertTrue(v.kid)
        for size in ((640, 400), (2560, 1440)):
            self.draw(self.view(st, [], size=size, kid=True, who=emma))
        self.draw(self.view(st, [], kid=True))                  # uten figur: prikken som ellers

    def test_racing_another_runner_with_a_head_start(self):
        dad = [even(12.0, 3000, start=time.time() - 86400)]     # 15:00
        mine = [even(8.0, 3000, start=time.time() - 3 * 86400)]     # egen bestetid 22:30
        st = self.state(1500.0, speed=10.0)
        v = self.view(st, dad, G.BEST, own=mine, rival="Far", lead=600)
        self.assertEqual((v.ghost_word(), st.ghost_name), ("Far", "Far"))
        self.assertIs(v.ghost.plain, dad[0])
        self.assertEqual(v.best_own, mine[0])
        live = L.snapshot(st, self.course, v.ghost)
        self.assertAlmostEqual(live.ghost_at, 540 * 12 / 3.6 - 600, delta=1)        # 1200 m: ghosten ligger bak
        self.assertGreater(live.ghost_dm, 0)
        self.draw(v)
        self.assertAlmostEqual(v._split_rows()[0].delta, 360 - 300)     # mot løpet slik det var, uten forsprang
        for phase in ("countdown", "done"):
            st2 = self.state(3000.0 if phase == "done" else 0.0, speed=10.0, phase=phase)
            if phase == "done":
                st2.track = rows(10.0, 1080.0)
            else:
                st2.elapsed, st2.track, st2.countdown = 0.0, [], 3.0
            v = self.view(st2, dad, G.BEST, own=mine, rival="Far", lead=600)
            self.draw(v)
        verdict = v._verdict(st2)
        self.assertEqual(verdict[0][0], "Ny bestetid! 4:30 raskere enn den forrige beste")
        self.assertEqual(verdict[1][0], "Likt med Far i mål (600 m forsprang til deg)")     # 15:00 + 600 m = 18:00

    def test_rival_verdicts(self):
        dad = [even(12.0, 3000, start=10)]                      # 15:00
        st = self.state(3000.0, speed=10.0, phase="done")       # 18:00
        st.track = rows(10.0, 1080.0)
        for lead, text in ((0, "Far kom 3:00 før deg i mål"),
                           (800, "Du slo Far med 1:00 (800 m forsprang til deg)"),
                           (-300, "Far kom 4:30 før deg i mål (300 m forsprang til Far)")):
            v = self.view(st, dad, G.BEST, own=[], rival="Far", lead=lead)
            rows_ = v._verdict(st)
            self.assertEqual(rows_[0][0], "Første fullførte løp av denne ruta")
            self.assertEqual(rows_[1][0], text)
        v = self.view(st, dad, G.BEST, lead=500)                # uten en annen løper gjelder ikke forspranget
        self.assertEqual((v.lead, len(v._verdict(st))), (0.0, 1))

    def test_rewards_and_confetti_on_the_finish_card(self):
        st = self.state(3000.0, speed=10.0, phase="done")
        st.track = rows(10.0, 1080.0)
        v = self.view(st, [])
        self.assertFalse(v.confetti.bits)
        self.draw(v)
        first = len(v.confetti.bits)
        self.assertGreater(first, 50)                           # i mål: konfetti
        self.draw(v)
        self.assertEqual(len(v.confetti.bits), first)           # bare én gang
        rewards = [(("star",), "30 stjerner plukket", "#ffd24a"), (("emoji", "👟"), "Nytt merke: I gang", "#fff"),
                   (("flame", 2), "Rekka er 2 uker på rad", "#ff9a2e"), (("emoji", "📍"), "Framme i Hønefoss", "#fff")]
        v.celebrate(rewards * 2)
        self.assertGreater(len(v.confetti.bits), first)
        self.assertEqual(len(v.rewards), 8)
        self.draw(v)
        for size in ((640, 400), (2560, 1440)):
            v2 = self.view(st, [], size=size)
            v2.celebrate(rewards)
            self.draw(v2)

    def test_confetti_falls_and_ends(self):
        c = Confetti(seed=1)
        self.assertFalse(c.active(0.0))
        c.burst(10.0, 50)
        self.assertTrue(c.active(10.0))
        img = QImage(400, 300, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.black)
        p = QPainter(img)
        c.paint(p, 400, 300, 1.0, 12.0)
        p.end()
        self.assertTrue(any(img.pixelColor(x, y).name() != "#000000" for x in range(0, 400, 2)
                            for y in range(0, 300, 2)))
        self.assertFalse(c.active(10.0 + Confetti.LIFE + 1.0))
        p = QPainter(img)
        c.paint(p, 400, 300, 1.0, 30.0)
        p.end()
        self.assertEqual(c.bits, [])


class FamilyAppTests(AppCase):
    def fill(self, profile: P.Profile, entries: list) -> None:
        j = P.Journal(P.journal_path(self.app.lop_dir(), profile.id))
        j.entries = entries
        j.save()
        if profile is self.app.profile:
            self.app.journal = j

    def test_a_route_gives_stars_medals_and_badges(self):
        a = self.app
        self.open_route()                                       # 600 m
        self.assertEqual(self.run_route(10.0), "Første bestetid på denne ruta: 3:36.")
        e = a.journal.entries[-1]
        self.assertEqual((e.stars, e.medal, e.kind), (6, GM.BRONZE, P.ROUTE))
        self.assertAlmostEqual(e.climb, 12.0, delta=1.0)        # 2 % av 600 m
        lines = a.reward_note.split("\n")
        self.assertEqual(lines[:3], ["Medalje: bronse.", "6 stjerner plukket – 6 til sammen.",
                                     "Nytt merke: I gang – første løp."])
        self.assertIn("Ett løp til denne uka, så tennes flammen.", lines)
        self.assertEqual([icon[0] for icon, _, _ in a.run_rewards], ["star", "emoji", "flame"])

        self.run_route(12.0)                                    # raskere: gull, og uka har to løp
        self.assertEqual(a.journal.entries[-1].medal, GM.GOLD)
        lines = a.reward_note.split("\n")
        self.assertEqual(lines[0], "Medalje: gull.")
        self.assertIn("Nytt merke: Første gull – ny bestetid på ei rute.", lines)
        self.assertIn("Rekka er 1 uke på rad.", lines)
        self.assertEqual((a.streak(), a.chip.flame), (1, 1))

        self.run_route(11.9)                                    # like bak: sølv
        self.assertEqual((a.journal.entries[-1].medal, a.reward_note.split("\n")[0]), (GM.SILVER, "Medalje: sølv."))
        self.run_route(8.0)
        self.assertEqual(a.journal.entries[-1].medal, GM.BRONZE)
        self.assertEqual(GM.stats(a.journal.entries).medals, {GM.GOLD: 1, GM.SILVER: 1, GM.BRONZE: 2})
        saved = P.Journal(a.journal.path)                       # alt står i loggen på disken
        self.assertEqual([x.medal for x in saved.entries], [GM.BRONZE, GM.GOLD, GM.SILVER, GM.BRONZE])
        self.assertEqual(sum(x.stars for x in saved.entries), 24)

    def test_a_stopped_route_gives_stars_but_no_medal(self):
        a = self.app
        self.open_route(3000.0)
        a.page_route.st_speed.set_speed(12.0)
        a.start_run()
        self.wait(lambda: a.state.phase == "running" and a.state.distance > 450)
        a.stop_run()
        self.wait(lambda: a.state.finished)
        a._run_ended(a.state)
        a.run_closed = True
        e = a.journal.entries[-1]
        self.assertEqual((e.medal, e.complete), ("", False))
        self.assertGreaterEqual(e.stars, 4)
        self.assertNotIn("Medalje", a.reward_note)

    def test_a_workout_gives_stars_and_climb(self):
        a = self.app
        self.run_workout(9.0)                                   # 300 m
        e = a.journal.entries[-1]
        self.assertEqual((e.stars, e.medal, e.kind), (3, "", P.WORKOUT))
        self.assertIn("3 stjerner plukket – 3 til sammen.", a.reward_note.split("\n"))
        self.assertEqual(self.toasts, [])
        a.show()
        a._poll()                                               # vinduet er framme: gladmeldingen vises
        self.assertEqual(len(self.toasts), 1)
        self.assertIn("Første rekord på denne økta", self.toasts[0][0])
        self.assertIn("3 stjerner plukket", self.toasts[0][0])
        self.assertEqual((a.record_note, a.reward_note), ("", ""))

    def test_fullscreen_celebrates_when_the_run_is_done(self):
        a = self.app
        self.open_route()
        a.page_route.seg_view.set_value("full", emit=True)
        a.page_route.st_speed.set_speed(12.0)
        a.start_run()
        view = a.runview
        self.assertIsNotNone(view)
        self.assertEqual((view.who, view.kid, view.rival, view.streak), (a.profile, False, "", 0))
        self.wait(lambda: a.state.finished, 40)
        a._poll()
        self.assertEqual([icon[0] for icon, _, _ in view.rewards], ["star", "emoji", "flame"])
        self.assertTrue(view.confetti.bits)
        view.repaint()
        qapp.processEvents()

    def test_kid_view_is_remembered_per_runner(self):
        a = self.app
        far = a.profile
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        self.assertFalse(a.settings["kid_view"])
        a.page_route.seg_kid.set_value(True, emit=True)
        self.assertTrue(a.settings["kid_view"])
        a.set_profile(far.id)                                   # far har ikke valgt barnevisning
        self.assertEqual((a.settings["kid_view"], a.page_route.seg_kid.value()), (False, False))
        a.set_profile(emma.id)
        self.assertEqual((a.settings["kid_view"], a.page_route.seg_kid.value()), (True, True))

        self.open_route()
        a.page_route.seg_view.set_value("full", emit=True)
        a.page_route.st_speed.set_speed(12.0)
        a.start_run()
        view = a.runview
        self.assertEqual((view.kid, view.who, view.runner), (True, emma, "Emma"))
        view.set_kid(False)                                     # byttet i fullskjerm: huskes for Emma
        self.assertEqual((a.settings["kid_view"], a.page_route.seg_kid.value()), (False, False))
        a.stop_run()
        self.wait(lambda: a.state.finished)

    def test_running_against_another_runners_ghost(self):
        a = self.app
        far = a.profile
        a.edit_profile(far.id, "Far", far.color, far.avatar)
        self.open_route()
        route = a.page_route
        self.assertFalse(route.btn_rival.isVisibleTo(route))    # én løper: ingen å velge
        self.run_route(12.0)                                    # far: 3:00
        emma = a.add_profile("Emma")
        a.set_profile(emma.id)
        self.assertTrue(route.btn_rival.isVisibleTo(route))
        self.assertFalse(route.st_lead.isVisibleTo(route))
        self.assertIsNone(a.rival())

        route.set_rival(far.id)
        self.assertEqual((a.rival(), route.btn_rival.text()), (far, "Far"))
        self.assertTrue(route.st_lead.isVisibleTo(route))
        self.assertIn("Far har løpt ruta 1 gang", route.lbl_ghost.text())
        route.st_lead.setText("200")
        self.assertEqual(a.settings["ghost_lead"], 200)
        route.show_history()
        self.assertIn("Du starter 200 m foran", route.lbl_ghost.text())
        route.seg_lead_to.set_value(-1, emit=True)
        self.assertEqual(a.settings["ghost_lead"], -200)
        route.show_history()
        self.assertIn("Far starter 200 m foran", route.lbl_ghost.text())
        route.seg_lead_to.set_value(1, emit=True)

        route.seg_view.set_value("full", emit=True)
        route.st_speed.set_speed(10.0)                          # 3:36 mot fars 3:00 + 200 m = 4:00
        a.start_run()
        st, view = a.state, a.runview
        self.assertEqual((st.ghost_name, a.run_rival, a.run_lead), ("Far", far, 200.0))
        self.assertAlmostEqual(st.ghost.dist_at(0), -200)
        self.assertEqual((view.rival, view.lead, view.best_own), ("Far", 200.0, None))
        self.assertAlmostEqual(view.ghost.plain.seconds, 180, delta=1)
        self.wait(lambda: st.finished, 40)
        a._poll()
        verdict = view._verdict(st)
        self.assertEqual(verdict[0][0], "Første fullførte løp av denne ruta")       # Emmas første: egen medalje
        self.assertRegex(verdict[1][0], r"^Du slo Far med 0:2\d \(200 m forsprang til deg\)$")
        view.repaint()
        view.close()
        self.assertEqual(len(G.find(os.path.join(a.lop_dir(), far.id), route.route).runs), 1)   # fars løp er urørt
        self.assertEqual(len(G.find(a.ghost_dir(), route.route).runs), 1)

        a.set_profile(far.id)                                   # far løper mot seg selv, som før
        self.assertIsNone(a.rival())
        self.assertFalse(route.st_lead.isVisibleTo(route))
        a.set_profile(emma.id)
        self.assertEqual((a.rival(), a.settings["ghost_lead"]), (far, 200.0))
        a.delete_profile(far.id)                                # løperen finnes ikke lenger
        self.assertIsNone(a.rival())
        self.assertFalse(route.btn_rival.isVisibleTo(route))

    def test_family_page_shows_board_trip_and_badges(self):
        a = self.app
        far = a.profile
        a.edit_profile(far.id, "Far", far.color, far.avatar)
        emma = a.add_profile("Emma")
        now = time.time()
        week = GM.week_bounds(now)[0]

        def at(days_before_monday: float, km: float) -> P.Entry:
            return P.Entry(week - days_before_monday * 86400, P.WORKOUT, "Løp", "okt-a", 600, km * 1000, True, True,
                           GM.stars(km * 1000))

        self.fill(far, [at(-0.1, 30), at(3, 30), at(10, 30), at(17, 30), at(24, 30)])     # 30 km mot 30
        self.fill(emma, [at(-0.1, 4), at(3, 2), at(10, 2), at(17, 2), at(24, 2)])         # 4 km mot 2
        page = a.page_family
        self.assertIsInstance(page, FamilyPage)
        a.nav.set_current(appmod.PAGE_FAMILY)
        self.assertIs(a.pages.currentWidget(), page)
        page.refresh()
        self.assertEqual([(r.who.name, round(r.change)) for r in page.board.rows], [("Emma", 100), ("Far", 0)])
        trip = page.trip.trip
        self.assertEqual((trip.journey.id, trip.km, trip.next_name), ("bergen", 162.0, "Gol"))
        self.assertIn("162,0 km av 495 km", page.lbl_trip.text())
        self.assertIn("28,0 km igjen til Gol", page.lbl_trip.text())
        self.assertIn("Far 150,0 km", page.lbl_shares.text())
        self.assertIn("Far har", page.lbl_badges.text())
        self.assertEqual(page.strip.stats.runs, 5)
        page.resize(1100, 700)
        page.grab()                                             # hele siden lar seg tegne

        a.set_journey("lillehammer")
        self.assertEqual(a.settings["journey"], "lillehammer")
        self.assertEqual((page.trip.trip.at, page.trip.trip.next_name), (3, "Lillehammer"))
        a.set_journey("norge")
        page.grab()
        page.restart(ask=False)                                 # fra nå av: ingen kilometer ennå
        self.assertGreater(a.settings["journey_from"], now - 5)
        self.assertEqual(page.trip.trip.km, 0.0)
        self.assertIn("Reisen starter i Lindesnes", page.lbl_trip.text())
        self.assertEqual(len(page.strip.stats.medals), 3)       # løpene og merkene er som før
        self.assertEqual(page.strip.stats.runs, 5)

        a.set_profile(emma.id)
        self.assertIn("Emma har", page.lbl_badges.text())
        a.sw_sim.setChecked(False)                              # utenfor testmodus telles ikke testløpene
        page.refresh()
        self.assertEqual(page.strip.stats.runs, 0)
        self.assertEqual([r.km for r in page.board.rows], [0.0, 0.0])

    def test_reaching_a_stop_on_the_trip_is_celebrated(self):
        a = self.app
        a.settings["journey"] = "lillehammer"
        self.fill(a.profile, [P.Entry(time.time() - 40 * 86400, P.WORKOUT, "Lang", "okt-x", 9000, 47800, True, True,
                                      478)])
        self.assertEqual(a.trip().next_name, "Gardermoen")
        self.run_workout(9.0)                                   # 300 m til: forbi 48 km
        self.assertIn("Framme i Gardermoen på reisen Oslo–Lillehammer.", a.reward_note.split("\n"))
        self.assertEqual(a.trip().at, 1)

    def test_streak_flame_follows_the_runner(self):
        a = self.app
        far = a.profile
        emma = a.add_profile("Emma")
        week = GM.week_bounds(time.time())[0]
        runs = [P.Entry(week - d * 86400, P.WORKOUT, "Løp", "okt-a", 600, 2000, True, True) for d in (2, 3, 9, 10)]
        self.fill(emma, runs)
        self.assertEqual((a.streak(emma), a.streak(far), a.chip.flame), (2, 0, 0))
        a.set_profile(emma.id)
        self.assertEqual(a.chip.flame, 2)
        self.assertIn("Rekke: 2 uker", a.chip.toolTip())
        a.chip.grab()
        a.set_profile(far.id)
        self.assertEqual(a.chip.flame, 0)


if __name__ == "__main__":
    unittest.main()
