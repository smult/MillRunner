"""Tester oppdateringen: versjoner, svaret fra GitHub, nedlasting med kontroll, og byttet av programfilene."""
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from millrunner import __version__
from millrunner import app as appmod
from millrunner import update as UP
from tests.test_profiles import AppCase


def folder_zip(files: dict) -> bytes:
    """Ei pakke slik mappeutgaven ser ut: MillRunner/MillRunner.exe, MillRunner/_internal/…"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


ONE, EXE = UP.ASSETS[UP.ONEFILE], f"{UP.ROOT}/{UP.EXE}"     # enkeltfila, og exe-fila i pakka til mappeutgaven
NEW_FOLDER = {"MillRunner/MillRunner.exe": b"ny exe", "MillRunner/_internal/base.dll": b"ny dll",
              "MillRunner/_internal/PySide6/qt.dll": b"ny qt",
              "MillRunner/eksempler/3x8min.millrunner.json": b"ny utgave av eksempelet",
              "MillRunner/eksempler/pyramide.millrunner.json": b"nytt"}


class FakeGitHub:
    """Siste utgivelse og filene i den, på en lokal tjener."""

    def __init__(self, tag: str = "v9.1.0"):
        self.tag = tag
        self.files = {UP.ASSETS[UP.ONEFILE]: b"MZ ny enkeltfil " * 4000, UP.ASSETS[UP.FOLDER]: folder_zip(NEW_FOLDER)}
        self.mode = "ok"            # ok, down, junk, none (ingen utgivelser), short (fila kuttes), nosum
        self.wrong_sum = False
        self.calls: list[str] = []
        self.agent = ""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, data, kind="application/json", length=None):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data) if length is None else length))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.calls.append(self.path)
                fake.agent = self.headers.get("User-Agent", "")
                if fake.mode == "down":
                    return self.reply(503, b"nede")
                if self.path == "/api":
                    if fake.mode == "none":
                        return self.reply(404, b"{}")
                    if fake.mode == "junk":
                        return self.reply(200, b"<html>hei</html>")
                    return self.reply(200, json.dumps(fake.release()).encode())
                name = self.path.rsplit("/", 1)[-1]
                if not self.path.startswith("/dl/") or name not in fake.files:
                    return self.reply(404, b"finnes ikke")
                data = fake.files[name]
                if fake.mode == "short":
                    return self.reply(200, data[:len(data) // 2], "application/octet-stream")
                self.reply(200, data, "application/octet-stream")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        self.api, self.downloads = self.base + "/api", self.base + "/dl/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def release(self) -> dict:
        assets = []
        for name, data in self.files.items():
            a = {"name": name, "size": len(data), "browser_download_url": f"{self.downloads}{self.tag}/{name}"}
            if self.mode != "nosum":
                a["digest"] = "sha256:" + ("0" * 64 if self.wrong_sum else hashlib.sha256(data).hexdigest())
            assets.append(a)
        return {"tag_name": self.tag, "draft": False, "prerelease": False, "assets": assets,
                "html_url": "https://github.com/eier/prosjekt/releases/tag/" + self.tag}

    def downloads_made(self) -> int:
        return sum(1 for c in self.calls if c.startswith("/dl/"))

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class VersionTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(UP.parse("v2.11.0"), (2, 11, 0))
        self.assertEqual(UP.parse(" 3.0 "), (3, 0))
        for bad in ("", None, "v", "2.x", "2..1", "1.2.3.4.5", "2.11.0-beta", "-1.0", "1234567.0"):
            self.assertIsNone(UP.parse(bad), bad)
        self.assertEqual(UP.text("v2.11.0"), "2.11.0")

    def test_newer(self):
        self.assertTrue(UP.newer("v2.11.1", "2.11.0"))
        self.assertTrue(UP.newer("2.12", "2.11.9"))
        self.assertTrue(UP.newer("v10.0.0", "9.99.99"))            # tall, ikke tekst
        self.assertFalse(UP.newer("v2.11.0", "2.11.0"))
        self.assertFalse(UP.newer("2.11", "2.11.0"))
        self.assertFalse(UP.newer("2.10.9", "2.11.0"))
        self.assertFalse(UP.newer("tull", "2.11.0"))
        self.assertFalse(UP.newer("2.12.0", ""))
        self.assertIsNotNone(UP.parse(__version__))                 # vårt eget nummer må kunne leses

    def test_this_is_not_an_exe(self):
        self.assertIsNone(UP.install())                             # testene kjører fra kildekoden
        self.assertEqual(UP.Updater("x").state, UP.OFF)
        self.assertFalse(UP.Updater("x").start())

    def test_kind_of_program(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "MillRunner.exe")
            with mock.patch.object(UP.sys, "frozen", True, create=True), mock.patch.object(UP.sys, "executable", exe):
                with mock.patch.object(UP.sys, "_MEIPASS", os.path.join(d, "_internal"), create=True):
                    self.assertEqual(UP.install(), UP.Install(UP.FOLDER, exe, d))
                with mock.patch.object(UP.sys, "_MEIPASS", os.path.join(d, "_MEI1234"), create=True):
                    self.assertEqual(UP.install().kind, UP.ONEFILE)     # pakket ut i samme mappe som exe-fila
            self.assertTrue(UP.writable(d))
            self.assertFalse(UP.writable(os.path.join(d, "finnes-ikke")))
            self.assertEqual(os.listdir(d), [])


class ReleaseTests(unittest.TestCase):
    def data(self, tag="v3.0.0", **over) -> dict:
        url = UP.DOWNLOADS + f"{tag}/"
        d = {"tag_name": tag, "html_url": f"https://github.com/{UP.REPO}/releases/tag/{tag}", "assets": [
            {"name": "MillRunner-enkeltfil.exe", "size": 1000, "browser_download_url": url + "MillRunner-enkeltfil.exe",
             "digest": "sha256:" + "ab" * 32},
            {"name": "MillRunner.zip", "size": 2000, "browser_download_url": url + "MillRunner.zip"}]}
        d.update(over)
        return d

    def test_newer_release_gives_the_file_for_this_kind(self):
        r = UP.pick(self.data(), UP.ONEFILE, "2.11.0")
        self.assertEqual((r.tag, r.version, r.name, r.size, r.sha256), ("v3.0.0", "3.0.0", ONE, 1000,
                                                                       "ab" * 32))
        self.assertTrue(r.url.endswith("/v3.0.0/MillRunner-enkeltfil.exe"))
        r = UP.pick(self.data(), UP.FOLDER, "2.11.0")
        self.assertEqual((r.name, r.size, r.sha256), ("MillRunner.zip", 2000, ""))
        self.assertIn("/releases/tag/v3.0.0", r.page)

    def test_same_or_older_and_unfinished_releases_are_ignored(self):
        self.assertIsNone(UP.pick(self.data("v2.11.0"), UP.ONEFILE, "2.11.0"))
        self.assertIsNone(UP.pick(self.data("v2.0.0"), UP.ONEFILE, "2.11.0"))
        self.assertIsNone(UP.pick(self.data(draft=True), UP.ONEFILE, "2.11.0"))
        self.assertIsNone(UP.pick(self.data(prerelease=True), UP.ONEFILE, "2.11.0"))

    def test_strange_answers_are_refused(self):
        bad = [[], {"tag_name": "siste"}, self.data(assets=[]), self.data(assets="x")]
        elsewhere = self.data()
        elsewhere["assets"][0]["browser_download_url"] = "https://example.com/MillRunner-enkeltfil.exe"
        huge = self.data()
        huge["assets"][0]["size"] = UP.MAX_BYTES + 1
        nosize = self.data()
        nosize["assets"][0]["size"] = "1000"
        badsum = self.data()
        badsum["assets"][0]["digest"] = "sha256:zz"
        for d in bad + [elsewhere, huge, nosize, badsum]:
            with self.assertRaises(UP.UpdateError):
                UP.pick(d, UP.ONEFILE, "2.11.0")
        other = self.data(html_url="https://example.com/x")
        self.assertEqual(UP.pick(other, UP.ONEFILE, "2.11.0").page, UP.PAGE)


class NetCase(unittest.TestCase):
    def setUp(self):
        self.hub = FakeGitHub()
        self.addCleanup(self.hub.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = os.path.join(self.tmp.name, "oppdatering")

    def check(self, kind=UP.ONEFILE, current="2.11.0"):
        return UP.check(kind, current, self.hub.api, self.hub.downloads, timeout=5)

    def wait(self, cond, secs=15.0):
        end = time.monotonic() + secs
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(cond())


class DownloadTests(NetCase):
    def test_check(self):
        r = self.check()
        self.assertEqual((r.tag, r.name, r.size), ("v9.1.0", "MillRunner-enkeltfil.exe", len(self.hub.files[r.name])))
        self.assertEqual(self.hub.agent, UP.USER_AGENT)
        self.assertIsNone(self.check(current="9.1.0"))
        self.hub.mode = "none"
        self.assertIsNone(self.check())                             # ingen utgivelser ennå
        for mode in ("down", "junk"):
            self.hub.mode = mode
            with self.assertRaises(UP.UpdateError):
                self.check()
        self.hub.close()
        with self.assertRaises(UP.UpdateError):
            self.check()

    def test_download_is_checked(self):
        r = self.check()
        seen = []
        path = UP.download(r, self.base, seen.append, downloads=self.hub.downloads)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.hub.files[r.name])
        self.assertEqual((seen[-1], os.listdir(self.base)), (1.0, [r.name]))

        self.hub.wrong_sum = True
        with self.assertRaisesRegex(UP.UpdateError, "sjekksummen"):
            UP.download(self.check(), self.base, downloads=self.hub.downloads)
        self.hub.wrong_sum = False
        self.hub.mode = "short"
        with self.assertRaises(UP.UpdateError):
            UP.download(r, self.base, downloads=self.hub.downloads)
        self.hub.mode = "ok"
        with self.assertRaisesRegex(UP.UpdateError, "Avbrutt"):
            UP.download(r, self.base, stop=lambda: True, downloads=self.hub.downloads)
        bigger = UP.Release(r.tag, r.name, r.url, r.size - 10, "")
        with self.assertRaisesRegex(UP.UpdateError, "større"):
            UP.download(bigger, self.base, downloads=self.hub.downloads)
        with self.assertRaisesRegex(UP.UpdateError, "annet sted"):
            UP.download(r, self.base)                               # bare filer fra utgivelsene våre hentes
        self.assertEqual(os.listdir(self.base), [r.name])           # ingen halve filer ligger igjen
        self.hub.mode = "nosum"
        self.assertEqual(self.check().sha256, "")
        UP.download(self.check(), self.base, downloads=self.hub.downloads)

    def test_unpack(self):
        os.makedirs(self.base)
        z = os.path.join(self.base, "MillRunner.zip")
        with open(z, "wb") as f:
            f.write(self.hub.files["MillRunner.zip"])
        exe = UP.unpack(z, self.base)
        self.assertEqual(os.path.normcase(exe), os.path.normcase(os.path.join(self.base, *EXE.split("/"))))
        self.assertTrue(os.path.isfile(os.path.join(self.base, "MillRunner", "_internal", "PySide6", "qt.dll")))
        for files in ({EXE: b"x", "../ute.txt": b"x"}, {EXE: b"x", "MillRunner/../../ute.txt": b"x"},
                      {"Annet/MillRunner.exe": b"x"}, {EXE: b"x"}, {"MillRunner/_internal/a.dll": b"x"}):
            with open(z, "wb") as f:
                f.write(folder_zip(files))
            with self.assertRaises(UP.UpdateError):
                UP.unpack(z, self.base)
            self.assertFalse(os.path.exists(os.path.join(self.base, "MillRunner")))
        with open(z, "wb") as f:
            f.write(b"ikke ei pakke")
        with self.assertRaises(UP.UpdateError):
            UP.unpack(z, self.base)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "ute.txt")))

    def test_stage_and_find_again(self):
        r = self.check()
        exe = UP.stage(r, UP.ONEFILE, self.base, downloads=self.hub.downloads)
        self.assertEqual(os.path.basename(exe), "MillRunner-enkeltfil.exe")
        self.assertEqual(os.path.normcase(UP.ready(self.base, r, UP.ONEFILE)), os.path.normcase(exe))
        self.assertIsNone(UP.ready(self.base, r, UP.FOLDER))
        self.assertIsNone(UP.ready(self.base, UP.Release("v9.2.0", r.name, r.url, r.size, ""), UP.ONEFILE))
        self.assertEqual(UP.staged_tag(self.base), "v9.1.0")

        rz = self.check(UP.FOLDER)
        exe = UP.stage(rz, UP.FOLDER, self.base, downloads=self.hub.downloads)     # det gamle ryddes bort
        self.assertEqual(sorted(os.listdir(self.base)), ["MillRunner", UP.MARK])
        self.assertEqual(os.path.normcase(UP.ready(self.base, rz, UP.FOLDER)), os.path.normcase(exe))
        os.remove(exe)
        self.assertIsNone(UP.ready(self.base, rz, UP.FOLDER))
        UP.mark_failed(self.base, "v9.1.0")
        self.assertEqual((UP.failed_tag(self.base), UP.staged_tag(self.base)), ("v9.1.0", ""))
        UP.clear(self.base)
        self.assertEqual(os.listdir(self.base), [UP.FAILED])
        UP.clear(os.path.join(self.base, "finnes-ikke"))


class FinishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "Programmer", "MillRunner")        # der programmet ligger
        self.stage = os.path.join(self.tmp.name, "oppdatering")             # der det nye er lastet ned

    def write(self, root: str, files: dict) -> None:
        for name, data in files.items():
            path = os.path.join(root, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)

    def tree(self, root: str) -> dict:
        out = {}
        for folder, _, names in os.walk(root):
            for n in names:
                p = os.path.join(folder, n)
                with open(p, "rb") as f:
                    out[os.path.relpath(p, root).replace("\\", "/")] = f.read()
        return out

    def test_single_file(self):
        self.write(self.home, {"Min MillRunner.exe": b"gammel", "notat.txt": b"mitt"})
        self.write(self.stage, {"MillRunner-enkeltfil.exe": b"ny"})
        target = os.path.join(self.home, "Min MillRunner.exe")              # brukeren har gitt fila et annet navn
        UP.finish(target, os.path.join(self.stage, "MillRunner-enkeltfil.exe"), UP.ONEFILE)
        self.assertEqual(self.tree(self.home), {"Min MillRunner.exe": b"ny", "notat.txt": b"mitt"})

    def test_single_file_that_stays_locked_is_left_alone(self):
        self.write(self.home, {"MillRunner-enkeltfil.exe": b"gammel"})
        self.write(self.stage, {"MillRunner-enkeltfil.exe": b"ny"})
        target = os.path.join(self.home, "MillRunner-enkeltfil.exe")
        with mock.patch.object(UP.os, "replace", side_effect=PermissionError("i bruk")):
            with self.assertRaises(OSError):
                UP.finish(target, os.path.join(self.stage, "MillRunner-enkeltfil.exe"), UP.ONEFILE, wait=0.3)
        self.assertEqual(self.tree(self.home), {"MillRunner-enkeltfil.exe": b"gammel"})

    OLD = {"MillRunner.exe": b"gammel exe", "_internal/base.dll": b"gammel dll",
           "_internal/borte.dll": b"brukes ikke mer",
           "eksempler/3x8min.millrunner.json": b"endret av meg", "eksempler/min.millrunner.json": b"min egen",
           "notat.txt": b"mitt"}

    def new(self) -> str:
        self.write(self.stage, {k: v for k, v in NEW_FOLDER.items()})
        return os.path.join(self.stage, "MillRunner", "MillRunner.exe")

    def test_folder(self):
        self.write(self.home, self.OLD)
        self.write(self.home, {"_internal.gammel/rest.dll": b"rest etter et avbrutt forsok"})
        UP.finish(os.path.join(self.home, "MillRunner.exe"), self.new(), UP.FOLDER)
        self.assertEqual(self.tree(self.home), {
            "MillRunner.exe": b"ny exe", "_internal/base.dll": b"ny dll", "_internal/PySide6/qt.dll": b"ny qt",
            "eksempler/3x8min.millrunner.json": b"endret av meg",          # mine endringer står
            "eksempler/min.millrunner.json": b"min egen", "eksempler/pyramide.millrunner.json": b"nytt",
            "notat.txt": b"mitt"})
        self.assertEqual(self.tree(os.path.join(self.stage, "MillRunner")),
                         {k[len(UP.ROOT) + 1:]: v for k, v in NEW_FOLDER.items()})   # nedlastingen er bare kopiert

    def test_folder_gets_new_courses_in_the_subfolder(self):
        self.write(self.home, self.OLD)
        self.write(self.home, {"eksempler/ruter/oslo.gpx": b"endret av meg"})
        new = self.new()
        self.write(self.stage, {"MillRunner/eksempler/ruter/oslo.gpx": b"ny", "MillRunner/eksempler/ruter/boston.gpx": b"ny",
                                "MillRunner/eksempler/ruter/ruter.json": b"[]"})
        UP.finish(os.path.join(self.home, "MillRunner.exe"), new, UP.FOLDER)
        tree = self.tree(self.home)
        self.assertEqual({k: v for k, v in tree.items() if k.startswith("eksempler/ruter/")},
                         {"eksempler/ruter/oslo.gpx": b"endret av meg", "eksempler/ruter/boston.gpx": b"ny",
                          "eksempler/ruter/ruter.json": b"[]"})

    def test_folder_goes_back_when_the_exe_cannot_be_replaced(self):
        self.write(self.home, self.OLD)
        source = self.new()
        real = os.replace

        def replace(a, b):
            if a.endswith(".ny"):
                raise PermissionError("i bruk")
            return real(a, b)

        with mock.patch.object(UP.os, "replace", side_effect=replace):
            with self.assertRaises(OSError):
                UP.finish(os.path.join(self.home, "MillRunner.exe"), source, UP.FOLDER, wait=0.3)
        self.assertEqual(self.tree(self.home), self.OLD)

    def test_folder_in_use_is_left_alone(self):
        self.write(self.home, self.OLD)
        source = self.new()
        with mock.patch.object(UP.os, "rename", side_effect=PermissionError("i bruk")):
            with self.assertRaises(OSError):
                UP.finish(os.path.join(self.home, "MillRunner.exe"), source, UP.FOLDER, wait=0.3)
        self.assertEqual(self.tree(self.home), self.OLD)

    def test_the_new_program_does_the_change_and_starts_again(self):
        self.write(self.home, {"MillRunner-enkeltfil.exe": b"gammel"})
        self.write(self.stage, {"MillRunner-enkeltfil.exe": b"ny", UP.MARK: b'{"tag": "v9.1.0", "kind": "enkeltfil", '
                                                                      b'"exe": "MillRunner-enkeltfil.exe"}'})
        target = os.path.join(self.home, "MillRunner-enkeltfil.exe")
        me = UP.Install(UP.ONEFILE, os.path.join(self.stage, "MillRunner-enkeltfil.exe"), self.stage)
        started, told = [], []
        start = lambda args, **kw: started.append((args, kw))                 # noqa: E731
        with mock.patch.object(UP, "install", return_value=me):
            self.assertEqual(UP.finish_cli(target, 0, True, self.stage, start, told.append), 0)
        self.assertEqual((self.tree(self.home), told), ({"MillRunner-enkeltfil.exe": b"ny"}, []))
        self.assertEqual(started[0][0], [target])
        self.assertEqual(started[0][1]["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

        started.clear()
        with mock.patch.object(UP, "install", return_value=me):
            self.assertEqual(UP.finish_cli(target, 0, False, self.stage, start, told.append), 0)
        self.assertEqual(started, [])                               # installert ved lukking: ingen ny start

        with mock.patch.object(UP, "install", return_value=me), \
                mock.patch.object(UP, "finish", side_effect=PermissionError("i bruk")):
            self.assertEqual(UP.finish_cli(target, 0, True, self.stage, start, told.append), 1)
        self.assertIn("programmet er som før", told[0])
        self.assertEqual(started[0][0], [target])                   # det gamle programmet starter likevel
        self.assertEqual((UP.failed_tag(self.stage), UP.staged_tag(self.stage)), ("v9.1.0", ""))

    def test_launch(self):
        started = []
        with mock.patch.dict(os.environ, {"_PYI_ARCHIVE_FILE": "x", "_MEIPASS2": "y"}):
            new, old = r"C:\ny\MillRunner.exe", r"C:\der\MillRunner.exe"
            UP.launch(new, old, True, lambda args, **kw: started.append((args, kw)))
            UP.launch(new, old, False, lambda args, **kw: started.append((args, kw)))
        args, kw = started[0]
        self.assertEqual(args, [new, "--finish-update", old, "--old-pid", str(os.getpid()),
                                "--restart"])
        self.assertEqual(kw["cwd"], r"C:\ny")
        self.assertNotIn("_PYI_ARCHIVE_FILE", kw["env"])
        self.assertNotIn("_MEIPASS2", kw["env"])
        self.assertNotIn("--restart", started[1][0])
        self.assertTrue(UP.wait_gone(0, 1))
        self.assertTrue(UP.wait_gone(4_000_000_000, 1))              # finnes ikke

    def test_arguments(self):
        with mock.patch.object(appmod.UP, "finish_cli", return_value=7) as fin:
            with self.assertRaises(SystemExit) as stop:
                appmod.main(["--finish-update", r"C:\der\MillRunner.exe", "--old-pid", "123", "--restart"])
        self.assertEqual(stop.exception.code, 7)
        self.assertEqual(fin.call_args[0][:3], (r"C:\der\MillRunner.exe", 123, True))


class UpdaterTests(NetCase):
    def updater(self, current="2.11.0", kind=UP.ONEFILE) -> UP.Updater:
        home = os.path.join(self.tmp.name, "hjemme")
        os.makedirs(home, exist_ok=True)
        inst = UP.Install(kind, os.path.join(home, "MillRunner.exe"), home)
        return UP.Updater(self.base, current, inst, self.hub.api, self.hub.downloads)

    def run_it(self, u: UP.Updater, manual=False) -> str:
        self.assertTrue(u.start(manual))
        self.assertFalse(u.start())                                 # én om gangen
        u.join()
        self.assertTrue(u.take())
        self.assertFalse(u.take())
        return u.state

    def test_new_version_is_downloaded_once(self):
        u = self.updater()
        self.assertEqual(u.state, UP.IDLE)
        self.assertEqual(self.run_it(u), UP.READY)
        self.assertEqual((u.release.version, u.progress, self.hub.downloads_made()), ("9.1.0", 1.0, 1))
        with open(u.staged, "rb") as f:
            self.assertEqual(f.read(), self.hub.files["MillRunner-enkeltfil.exe"])
        self.assertTrue(u.start(manual=True))                       # ligger klar: sier bare fra på nytt
        self.assertTrue(u.take())
        again = self.updater()                                      # neste gang programmet starter
        self.assertEqual(self.run_it(again), UP.READY)
        self.assertEqual(self.hub.downloads_made(), 1)

        started = []
        self.assertTrue(again.apply(True, lambda args, **kw: started.append(args)))
        self.assertEqual(started[0][:3], [again.staged, "--finish-update", again.inst.exe])
        self.assertFalse(again.apply(True, lambda args, **kw: started.append(args)))    # bare én gang
        self.assertFalse(again.start())

    def test_folder_program_gets_the_package(self):
        u = self.updater(kind=UP.FOLDER)
        self.assertEqual(self.run_it(u), UP.READY)
        self.assertEqual(os.path.normcase(u.staged), os.path.normcase(os.path.join(self.base, *EXE.split("/"))))
        self.assertTrue(os.path.isdir(os.path.join(self.base, "MillRunner", "_internal")))

    def test_up_to_date_cleans_up(self):
        os.makedirs(self.base)
        for name in ("MillRunner-enkeltfil.exe", UP.MARK, UP.FAILED):
            with open(os.path.join(self.base, name), "w") as f:
                f.write("rest")
        u = self.updater(current="9.1.0")
        self.assertEqual(self.run_it(u), UP.CURRENT)
        self.assertEqual((os.listdir(self.base), u.release, self.hub.downloads_made()), ([], None, 0))
        self.assertFalse(u.apply(True))

    def test_cannot_install_here(self):
        u = self.updater()
        with mock.patch.object(UP, "writable", return_value=False):
            self.assertEqual(self.run_it(u), UP.MANUAL)
        self.assertEqual((u.release.version, self.hub.downloads_made()), ("9.1.0", 0))

        UP.mark_failed(self.base, "v9.1.0")                         # byttet feilet sist: ikke prøv av oss selv
        u = self.updater()
        self.assertEqual(self.run_it(u), UP.MANUAL)
        self.assertEqual(self.run_it(u, manual=True), UP.READY)     # men gjerne når brukeren ber om det
        self.hub.tag = "v9.2.0"
        self.assertEqual(self.run_it(self.updater()), UP.READY)     # og en nyere utgivelse prøves som vanlig
        self.assertEqual(UP.staged_tag(self.base), "v9.2.0")

    def test_errors_are_kept_for_the_settings_page(self):
        self.hub.mode = "down"
        u = self.updater()
        self.assertEqual(self.run_it(u), UP.ERROR)
        self.assertIn("GitHub", u.error)
        self.hub.mode = "ok"
        self.hub.wrong_sum = True
        self.assertEqual(self.run_it(u), UP.ERROR)
        self.assertIn("sjekksummen", u.error)
        self.assertIsNone(u.staged)
        self.hub.wrong_sum = False
        self.assertEqual(self.run_it(u), UP.READY)
        with mock.patch.object(UP, "launch", side_effect=OSError("nei")):
            self.assertFalse(u.apply(True))
        self.assertEqual(u.state, UP.ERROR)


class UpdateAppTests(AppCase):
    def setUp(self):
        super().setUp()
        self.hub = FakeGitHub()
        self.addCleanup(self.hub.close)
        self.started: list = []
        popen = mock.patch.object(UP.subprocess, "Popen", side_effect=lambda args, **kw: self.started.append(args))
        popen.start()
        self.addCleanup(popen.stop)

    def exe_app(self, current="2.11.0"):
        """Later som programmet er en exe i en mappe vi kan skrive i."""
        a = self.app
        home = os.path.join(self.tmp.name, "hjemme")
        os.makedirs(home, exist_ok=True)
        a.updater = UP.Updater(os.path.join(self.tmp.name, "oppdatering"), current,
                               UP.Install(UP.ONEFILE, os.path.join(home, "MillRunner.exe"), home),
                               self.hub.api, self.hub.downloads)
        return a

    def settle(self) -> None:
        a = self.app
        self.wait(lambda: not a.updater.busy)
        a._poll_update()

    def test_from_source_nothing_is_checked(self):
        a = self.app
        page = a.page_settings
        self.assertEqual((a.updater.state, a.settings["auto_update"]), (UP.OFF, True))
        a._auto_update()
        self.assertEqual((a.updater.state, self.hub.calls), (UP.OFF, []))
        self.assertFalse(page.btn_update.isEnabled())
        self.assertIn("exe-utgaven", page.lbl_update.text())
        a.check_update()
        self.assertIn("exe-utgaven", self.toasts[-1][0])
        self.assertEqual(a.settings["version"], __version__)
        page.sw_update.setChecked(False)
        self.assertFalse(a.settings["auto_update"])

    def test_new_version_is_fetched_and_offered(self):
        a = self.exe_app()
        page = a.page_settings
        a._auto_update()
        self.assertIn(page.lbl_update.text()[:10], ("Ser etter ny versjon …"[:10], "Laster ned"))
        self.assertFalse(page.btn_update.isEnabled())
        self.settle()
        self.assertEqual(a.updater.state, UP.READY)
        self.assertEqual((page.lbl_update.text(), page.btn_update.text(), page.btn_update.isEnabled()),
                         ("Versjon 9.1.0 er klar og installeres når du lukker", "Oppdater nå", True))
        self.assertEqual(self.toasts, [])                           # vinduet er ikke framme: ingen spør ennå

        with mock.patch.object(appmod.dialogs, "ask", return_value="later") as ask:
            a.ask_update()
        self.assertIn("Versjon 9.1.0 er klar", ask.call_args[0][1])
        self.assertIn(__version__, ask.call_args[0][2])
        self.assertEqual((self.toasts[-1][0], self.started), ("Programmet oppdateres når du lukker det.", []))

        with mock.patch.object(a, "close") as close:                # lukkes programmet, legges den nye på plass
            a._quit_now()
        close.assert_called_once()
        self.assertEqual(self.started[0][:3], [a.updater.staged, "--finish-update", a.updater.inst.exe])
        self.assertNotIn("--restart", self.started[0])
        a.closing = False

    def test_update_now_restarts(self):
        a = self.exe_app()
        a.check_update()
        self.settle()
        a.dirty = True
        with mock.patch.object(appmod.dialogs, "ask", return_value="cancel"), mock.patch.object(a, "close") as close:
            self.assertFalse(a.install_update())                    # ulagret økt: Avbryt stopper oppdateringen
        self.assertEqual((self.started, close.call_count), ([], 0))
        a.dirty = False
        with mock.patch.object(appmod.dialogs, "ask", return_value="ok"), mock.patch.object(a, "close") as close:
            a.ask_update()
        close.assert_called_once()
        self.assertEqual(self.started, [[a.updater.staged, "--finish-update", a.updater.inst.exe, "--old-pid",
                                         str(os.getpid()), "--restart"]])     # startet én gang, ikke igjen ved lukking
        a.closing = False

    def test_not_while_running_and_not_when_switched_off(self):
        a = self.exe_app()
        a.settings["auto_update"] = False
        a._auto_update()
        self.assertEqual((a.updater.state, self.hub.calls), (UP.IDLE, []))
        a.settings["auto_update"] = True
        a.start_run()
        self.wait(lambda: a.state.phase == "running")
        with mock.patch.object(appmod.QTimer, "singleShot") as later:
            a._auto_update()
        self.assertEqual((a.updater.state, later.call_args[0][0]), (UP.IDLE, 60000))     # prøver igjen senere
        a.check_update()
        self.settle()
        self.assertEqual(a.updater.state, UP.READY)
        self.assertFalse(a.install_update())
        self.assertIn("mens en økt går", self.toasts[-1][0])
        with mock.patch.object(appmod.dialogs, "ask") as ask:
            a.ask_update()
        ask.assert_not_called()
        a.stop_run()
        self.wait(lambda: a.state.finished)

    def test_manual_check_tells_what_it_found(self):
        a = self.exe_app(current="9.1.0")
        a.check_update()
        self.settle()
        self.assertEqual((self.toasts[-1], a.page_settings.lbl_update.text()),
                         (("Du har siste versjon.", "ok"), "Du har siste versjon"))
        self.hub.mode = "down"
        a.check_update()
        self.settle()
        self.assertEqual(self.toasts[-1][1], "warn")
        self.assertEqual((a.page_settings.lbl_update.text(), a.page_settings.btn_update.text()),
                         (a.updater.error, "Prøv igjen"))
        self.toasts.clear()
        a._auto_update()                                            # en vanlig sjekk maser ikke om feil
        self.settle()
        self.assertEqual(self.toasts, [])

        self.hub.mode = "ok"
        a = self.exe_app()
        with mock.patch.object(UP, "writable", return_value=False):
            a._auto_update()
            self.settle()
        self.assertIn("kan ikke installeres automatisk", self.toasts[-1][0])
        self.assertEqual(a.page_settings.btn_update.text(), "Åpne nedlasting")
        with mock.patch("millrunner.ui.pages.QDesktopServices.openUrl") as web:
            a.page_settings.btn_update.click()
        self.assertIn("github.com", web.call_args[0][0].toString())

    def test_tells_when_the_program_was_updated(self):
        a = self.app
        self.assertEqual(a.update_note, "")                         # første start: ingenting å si
        a.save_settings()
        with open(appmod.SETTINGS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["version"], __version__)
        d["version"] = "1.0.0"
        self.close_app(a)
        with open(appmod.SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.app = a = self.new_app()
        a._auto_update()
        self.assertEqual(self.toasts[-1], (f"Oppdatert til versjon {__version__}.", "ok"))
        a._auto_update()
        self.assertEqual(len(self.toasts), 1)


if __name__ == "__main__":
    unittest.main()
