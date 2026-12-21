"""Tester navnebyttet fra T95 Intervall til MillRunner: flytting av mappene, stiene i innstillingene, og filene
med det gamle navnet som de gamle utgavene trenger for å finne oppdateringen."""
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from millrunner import app as appmod
from millrunner import rename as RN
from millrunner import update as UP
from tests.test_profiles import AppCase
from tools import old_names


def write(root: str, files: dict) -> None:
    for name, data in files.items():
        path = os.path.join(root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))


def tree(root: str) -> list:
    out = []
    for folder, _, names in os.walk(root):
        out += [os.path.relpath(os.path.join(folder, n), root).replace("\\", "/") for n in names]
    return sorted(out)


class TmpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def p(self, *parts: str) -> str:
        return os.path.join(self.tmp, *parts)


class MoveTests(TmpCase):
    def test_a_folder_moves_whole(self):
        write(self.p("T95"), {"settings.json": b"{}", "lop/a/rute-1.json": b"x"})
        self.assertTrue(RN.move(self.p("T95"), self.p("MillRunner")))
        self.assertFalse(os.path.exists(self.p("T95")))
        self.assertEqual(tree(self.p("MillRunner")), ["lop/a/rute-1.json", "settings.json"])
        self.assertFalse(RN.move(self.p("T95"), self.p("MillRunner")))          # ingenting igjen å flytte
        self.assertFalse(RN.move("", self.p("x")))

    def test_never_on_top_of_something_that_is_there(self):
        write(self.p("T95"), {"settings.json": b"gammel"})
        write(self.p("MillRunner"), {"settings.json": b"ny"})
        self.assertFalse(RN.move(self.p("T95"), self.p("MillRunner")))
        self.assertEqual((tree(self.p("T95")), tree(self.p("MillRunner"))), (["settings.json"], ["settings.json"]))
        with open(self.p("MillRunner", "settings.json"), "rb") as f:
            self.assertEqual(f.read(), b"ny")

    def test_a_folder_in_use_stays_where_it_is(self):
        write(self.p("T95"), {"settings.json": b"{}"})
        calls = []

        def locked(a, b):
            calls.append(a)
            raise PermissionError("i bruk")

        with mock.patch.object(RN.os, "rename", locked):
            self.assertFalse(RN.move(self.p("T95"), self.p("MillRunner"), 0.6))
        self.assertGreaterEqual(len(calls), 2)                                  # prøvde flere ganger
        self.assertEqual(tree(self.p("T95")), ["settings.json"])
        self.assertFalse(os.path.exists(self.p("MillRunner")))

    def test_the_cache_is_moved_or_removed(self):
        write(self.p("T95"), {"kart/1/2/3.png": b"x", "oppdatering/klar.json": b"{}"})
        RN.move_cache(self.p("T95"), self.p("MillRunner"))
        self.assertEqual(tree(self.p("MillRunner")), ["kart/1/2/3.png", "oppdatering/klar.json"])
        write(self.p("T95"), {"kart/9.png": b"gammelt"})                        # en gammel utgave har kjørt igjen
        RN.move_cache(self.p("T95"), self.p("MillRunner"))
        self.assertFalse(os.path.exists(self.p("T95")))
        self.assertEqual(tree(self.p("MillRunner")), ["kart/1/2/3.png", "oppdatering/klar.json"])
        write(self.p("A"), {"x.png": b"x"})                                     # i bruk, og ingen ny ennå: står
        with mock.patch.object(RN.os, "rename", side_effect=PermissionError):
            RN.move_cache(self.p("A"), self.p("B"))
        self.assertEqual(tree(self.p("A")), ["x.png"])
        RN.move_cache("", self.p("C"))
        RN.move_cache(self.p("finnes-ikke"), self.p("C"))
        self.assertFalse(os.path.exists(self.p("C")))

    def test_paths_into_a_moved_folder_are_corrected(self):
        old, new = self.p("Roaming", "T95"), self.p("Roaming", "MillRunner")
        moves = [(old, new)]
        s = {"last_route": os.path.join(old, "siste-rute-a.gpx"), "last_dir": old, "name": "T95", "delay": 10,
             "last_file": self.p("Roaming", "T95-annet", "x.json"), "map_view": [1.0, 2.0, 3], "none": None,
             "profiles": [{"id": "a", "prefs": {"last_route": os.path.join(old.upper(), "strava", "r.gpx")}}]}
        fixed = RN.repath(s, moves)
        self.assertEqual(fixed["last_route"], os.path.join(new, "siste-rute-a.gpx"))
        self.assertEqual(fixed["last_dir"], new)
        self.assertEqual(fixed["profiles"][0]["prefs"]["last_route"], os.path.join(new, "strava", "r.gpx"))
        for key in ("name", "delay", "last_file", "map_view", "none"):         # alt annet er urørt
            self.assertEqual(fixed[key], s[key])
        self.assertEqual(RN.repath(s, []), s)

    def test_settings_are_rewritten_only_when_needed(self):
        old, new = self.p("T95"), self.p("MillRunner")
        path = self.p("settings.json")
        write(self.tmp, {"settings.json": {"last_route": os.path.join(old, "a.gpx"), "navn": "Løper æøå"}})
        self.assertTrue(RN.fix_settings(path, [(old, new)]))
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"last_route": os.path.join(new, "a.gpx"), "navn": "Løper æøå"})
        self.assertFalse(RN.fix_settings(path, [(old, new)]))
        self.assertFalse(os.path.exists(path + ".tmp"))
        write(self.tmp, {"settings.json": b"ikke json"})
        self.assertFalse(RN.fix_settings(path, [(old, new)]))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"ikke json")
        self.assertFalse(RN.fix_settings(self.p("mangler.json"), [(old, new)]))

    def test_an_example_that_got_a_new_name_is_found(self):
        write(self.tmp, {"a.millrunner.json": b"{}", "b.t95.json": b"{}", "b.millrunner.json": b"{}"})
        self.assertEqual(RN.renamed(self.p("a.t95.json")), self.p("a.millrunner.json"))
        self.assertEqual(RN.renamed(self.p("b.t95.json")), self.p("b.t95.json"))       # den gamle finnes: bruk den
        self.assertEqual(RN.renamed(self.p("c.t95.json")), self.p("c.t95.json"))
        self.assertEqual(RN.renamed(self.p("a.json")), self.p("a.json"))
        self.assertEqual((RN.renamed(""), RN.renamed(None), RN.renamed(5)), ("", None, 5))


class MigrateTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.old, self.new = self.p("Roaming", "T95"), self.p("Roaming", "MillRunner")
        self.old_cache, self.cache = self.p("Local", "T95"), self.p("Local", "MillRunner")
        self.docs = self.p("Dokumenter")
        for p in (mock.patch.object(appmod, "SETTINGS_DIR", self.new),
                  mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.new, "settings.json")),
                  mock.patch.object(appmod, "CACHE_DIR", self.cache),
                  mock.patch.object(appmod, "OLD_SETTINGS_DIR", self.old),
                  mock.patch.object(appmod, "OLD_CACHE_DIR", self.old_cache),
                  mock.patch.object(appmod, "documents", lambda: self.docs)):
            p.start()
            self.addCleanup(p.stop)

    def seed(self) -> dict:
        acts = os.path.join(self.docs, "T95", "Aktiviteter")
        s = {"profile": "a", "last_route": os.path.join(self.old, "siste-rute-a.gpx"), "activity_dir": acts,
             "last_file": os.path.join(self.docs, "T95", "mine", "lang.t95.json"), "journey": "egen-1",
             "profiles": [{"id": "a", "name": "Far", "prefs": {"last_route": os.path.join(self.old, "strava", "r.gpx")}}]}
        write(self.old, {"settings.json": s, "siste-rute-a.gpx": b"<gpx/>", "strava/r.gpx": b"<gpx/>",
                         "strava.json": b"kryptert", "google.json": b"kryptert", "gatebilder.json": b"{}",
                         "lop/a.logg.json": b"[]", "lop/a/rute-1.json": b"{}"})
        write(self.old_cache, {"kart/1.png": b"x", "oppdatering/klar.json": b"{}"})
        write(os.path.join(self.docs, "T95"), {"Aktiviteter/2026-12-01.fit": b"fit", "mine/lang.t95.json": b"{}"})
        return s

    def settings(self) -> dict:
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)

    def test_everything_follows_to_the_new_name(self):
        s = self.seed()
        appmod.migrate()
        self.assertFalse(os.path.exists(self.old))
        self.assertEqual(tree(self.new), ["gatebilder.json", "google.json", "lop/a.logg.json", "lop/a/rute-1.json",
                                          "settings.json", "siste-rute-a.gpx", "strava.json", "strava/r.gpx"])
        self.assertFalse(os.path.exists(self.old_cache))
        self.assertEqual(tree(self.cache), ["kart/1.png", "oppdatering/klar.json"])
        self.assertEqual(tree(os.path.join(self.docs, "MillRunner")), ["Aktiviteter/2026-12-01.fit"])
        self.assertEqual(tree(os.path.join(self.docs, "T95")), ["mine/lang.t95.json"])     # det som er ditt, står
        got = self.settings()
        self.assertEqual(got["last_route"], os.path.join(self.new, "siste-rute-a.gpx"))
        self.assertEqual(got["profiles"][0]["prefs"]["last_route"], os.path.join(self.new, "strava", "r.gpx"))
        self.assertEqual(got["activity_dir"], os.path.join(self.docs, "MillRunner", "Aktiviteter"))
        self.assertEqual((got["last_file"], got["journey"], got["profile"]), (s["last_file"], "egen-1", "a"))
        for path in (got["last_route"], got["profiles"][0]["prefs"]["last_route"], got["last_file"]):
            self.assertTrue(os.path.isfile(path), path)
        before = self.settings()
        appmod.migrate()                                                        # neste start: ingenting å gjøre
        self.assertEqual(self.settings(), before)
        self.assertEqual((appmod.SETTINGS_DIR, appmod.SETTINGS_PATH), (self.new, os.path.join(self.new, "settings.json")))

    def test_an_empty_old_documents_folder_is_removed(self):
        write(os.path.join(self.docs, "T95"), {"Aktiviteter/a.fit": b"fit"})
        appmod.migrate()
        self.assertEqual(os.listdir(self.docs), ["MillRunner"])

    def test_a_fresh_install_has_nothing_to_move(self):
        appmod.migrate()
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertEqual(appmod.SETTINGS_DIR, self.new)

    def test_data_under_the_new_name_is_never_overwritten(self):
        self.seed()
        write(self.new, {"settings.json": {"profile": "ny"}})
        write(self.cache, {"kart/2.png": b"y"})
        write(os.path.join(self.docs, "MillRunner"), {"Aktiviteter/ny.fit": b"fit"})
        appmod.migrate()
        self.assertEqual(self.settings(), {"profile": "ny"})
        self.assertEqual(tree(self.new), ["settings.json"])
        self.assertIn("lop/a.logg.json", tree(self.old))                        # det gamle ligger der fortsatt
        self.assertEqual(tree(os.path.join(self.docs, "MillRunner")), ["Aktiviteter/ny.fit"])
        self.assertIn("Aktiviteter/2026-12-01.fit", tree(os.path.join(self.docs, "T95")))
        self.assertEqual(tree(self.cache), ["kart/2.png"])
        self.assertFalse(os.path.exists(self.old_cache))                        # mellomlageret kan hentes på nytt

    def test_a_folder_in_use_is_used_where_it_is(self):
        s = self.seed()
        real = os.rename
        with mock.patch.object(RN.os, "rename", side_effect=PermissionError), mock.patch.object(RN.time, "sleep"):
            appmod.migrate()
        self.assertEqual((appmod.SETTINGS_DIR, appmod.SETTINGS_PATH), (self.old, os.path.join(self.old, "settings.json")))
        self.assertEqual(self.settings(), s)                                    # ingenting er rørt
        self.assertFalse(os.path.exists(self.new))
        self.assertTrue(os.path.isdir(self.old_cache))
        self.assertIs(os.rename, real)


class StagingTests(TmpCase):
    def test_the_staging_folder_is_where_the_mark_is(self):
        mine = self.p("Local", "MillRunner", "oppdatering")
        theirs = self.p("Local", "T95", "oppdatering")                          # 2.13 lastet ned hit og startet oss
        write(theirs, {UP.MARK: b"{}", "T95-enkeltfil.exe": b"x", "T95/T95.exe": b"x"})
        self.assertEqual(UP.staging(os.path.join(theirs, "T95-enkeltfil.exe"), mine), theirs)
        self.assertEqual(UP.staging(os.path.join(theirs, "T95", "T95.exe"), mine), theirs)
        self.assertEqual(UP.staging(self.p("Programmer", "MillRunner.exe"), mine), mine)

    def test_a_failed_switch_is_remembered_where_the_old_version_looks(self):
        theirs = self.p("Local", "T95", "oppdatering")
        write(theirs, {UP.MARK: {"tag": "v2.14.0", "kind": "enkeltfil", "exe": "T95-enkeltfil.exe"},
                       "T95-enkeltfil.exe": b"ny"})
        staged = os.path.join(theirs, "T95-enkeltfil.exe")
        told = []
        with mock.patch.object(UP, "install", return_value=UP.Install(UP.ONEFILE, staged, theirs)), \
                mock.patch.object(UP, "finish", side_effect=PermissionError("låst")):
            base = UP.staging(staged, self.p("Local", "MillRunner", "oppdatering"))
            code = UP.finish_cli(self.p("Programmer", "T95-enkeltfil.exe"), 0, False, base, tell=told.append)
        self.assertEqual((code, len(told)), (1, 1))
        self.assertEqual(UP.failed_tag(theirs), "v2.14.0")                      # så 2.13 ikke prøver om og om igjen
        self.assertFalse(os.path.exists(self.p("Local", "MillRunner")))


class OldNameTests(TmpCase):
    def test_old_versions_look_for_the_old_file_names(self):
        self.assertEqual(UP.OLD_ASSETS, {UP.ONEFILE: "T95-enkeltfil.exe", UP.FOLDER: "T95.zip"})
        self.assertEqual(UP.ASSETS, {UP.ONEFILE: "MillRunner-enkeltfil.exe", UP.FOLDER: "MillRunner.zip"})
        url = UP.DOWNLOADS + "v2.14.0/"
        data = {"tag_name": "v2.14.0", "assets": [
            {"name": n, "size": 10 + k, "browser_download_url": url + n}
            for k, n in enumerate(list(UP.OLD_ASSETS.values()) + list(UP.ASSETS.values()))]}
        self.assertEqual(UP.pick(data, UP.ONEFILE, "2.13.0").name, "MillRunner-enkeltfil.exe")
        self.assertEqual(UP.pick(data, UP.FOLDER, "2.13.0").name, "MillRunner.zip")
        data["assets"] = data["assets"][:2]                                     # bare de gamle navnene
        with self.assertRaises(UP.UpdateError) as e:
            UP.pick(data, UP.FOLDER, "2.13.0")
        self.assertIn("MillRunner.zip", str(e.exception))

    def test_the_old_package_looks_the_way_old_versions_expect(self):
        folder = self.p("dist", "MillRunner")
        write(folder, {"MillRunner.exe": b"exe", "_internal/base.dll": b"dll", "_internal/PySide6/qt.dll": b"qt",
                       "eksempler/3x8min.millrunner.json": b"{}"})
        archive = self.p("dist", "T95.zip")
        old_names.old_zip(folder, archive)
        with zipfile.ZipFile(archive) as z:
            names = sorted(z.namelist())
            self.assertEqual(z.read("T95/T95.exe"), b"exe")
        self.assertEqual(names, ["T95/T95.exe", "T95/_internal/PySide6/qt.dll", "T95/_internal/base.dll",
                                 "T95/eksempler/3x8min.millrunner.json"])
        # reglene 2.13 pakker ut etter: alt under T95/, og T95/T95.exe og T95/_internal må finnes
        self.assertTrue(all(n.split("/")[0] == "T95" and ".." not in n and ":" not in n for n in names))

    def test_the_new_version_replaces_a_folder_install_with_the_old_names(self):
        home, stage = self.p("Programmer", "T95"), self.p("oppdatering")
        same = b'{"name": "3 x 8 min"}'
        write(home, {"T95.exe": b"gammel", "_internal/base.dll": b"gammel", "eksempler/3x8min.t95.json": same,
                     "eksempler/6x400m.t95.json": b"endret av meg", "eksempler/min.t95.json": b"min egen"})
        write(stage, {"T95/T95.exe": b"ny", "T95/_internal/base.dll": b"ny", "T95/_internal/ny.dll": b"ny",
                      "T95/eksempler/3x8min.millrunner.json": same, "T95/eksempler/6x400m.millrunner.json": b"{}"})
        UP.finish(os.path.join(home, "T95.exe"), os.path.join(stage, "T95", "T95.exe"), UP.FOLDER)
        self.assertEqual(tree(home), ["T95.exe", "_internal/base.dll", "_internal/ny.dll",
                                      "eksempler/3x8min.millrunner.json",       # det like gamle eksempelet er borte
                                      "eksempler/6x400m.millrunner.json", "eksempler/6x400m.t95.json",
                                      "eksempler/min.t95.json"])
        with open(os.path.join(home, "T95.exe"), "rb") as f:
            self.assertEqual(f.read(), b"ny")                                   # fila heter som før, innholdet er nytt


class RenamedAppTests(AppCase):
    def prepare(self) -> None:
        self.docs = os.path.join(self.tmp.name, "Dokumenter")
        p = mock.patch.object(appmod, "documents", lambda: self.docs)
        p.start()
        self.addCleanup(p.stop)
        ex = os.path.join(self.tmp.name, "eksempler")
        write(ex, {"kort.millrunner.json": {"name": "Kort økt", "items": [
            {"type": "step", "name": "Løp", "unit": "min", "length": 5, "speed": 9.0, "incline": None}]}})
        write(self.tmp.name, {"s.json": {"last_file": os.path.join(ex, "kort.t95.json")}})

    def test_the_program_is_called_millrunner(self):
        a = self.app
        self.assertEqual(appmod.APP, "MillRunner")
        self.assertTrue(a.windowTitle().endswith(" – MillRunner"))
        self.assertIn("*.millrunner.json", appmod.FILTER_SAVE)
        self.assertIn("*.t95.json", appmod.FILTER_OPEN)                         # gamle økter kan fortsatt åpnes

    def test_the_last_workout_is_found_under_its_new_name(self):
        a = self.app
        self.assertEqual((a.workout.name, os.path.basename(a.path)), ("Kort økt", "kort.millrunner.json"))

    def test_activities_go_to_the_new_folder(self):
        a = self.app
        new, old = (os.path.join(self.docs, n, "Aktiviteter") for n in ("MillRunner", "T95"))
        self.assertEqual(a.activity_dir(), a.settings["activity_dir"])          # valgt i innstillingene: den gjelder
        a.settings["activity_dir"] = ""
        self.assertEqual(a.activity_dir(), new)
        os.makedirs(old)                                                        # lot seg ikke flytte: brukes videre
        self.assertEqual(a.activity_dir(), old)
        os.makedirs(new)
        self.assertEqual(a.activity_dir(), new)


if __name__ == "__main__":
    unittest.main()
