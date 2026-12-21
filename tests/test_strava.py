"""Tester Strava-koblingen mot en liten lokal tjener som oppfører seg som Strava (ingen ekte nett brukes)."""
import argparse
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from millrunner import activity
from millrunner import app as appmod
from millrunner import strava as S
from millrunner.ui import theme
from millrunner.ui import theme as T
from millrunner.ui.stravadialog import StravaClient, StravaDialog
from millrunner.ui.summary import GARMIN_IMPORT, SummaryDialog

qapp = QApplication.instance() or QApplication([])
theme.apply(qapp)

SECRET = "h" * 40
GPX = ('<?xml version="1.0" encoding="UTF-8"?><gpx creator="StravaGPX" version="1.1" '
       'xmlns="http://www.topografix.com/GPX/1/1"><metadata><name>Kveldsrunde</name></metadata><trk>'
       '<name>Kveldsrunde</name><type>running</type><trkseg>'
       + "".join(f'<trkpt lat="{59.97 + k * 0.001:.5f}" lon="10.67000"><ele>{400 + k * 6:.1f}</ele></trkpt>'
                 for k in range(8)) + "</trkseg></trk></gpx>").encode("utf-8")


ALL_SCOPES = "read,read_all,activity:write"
ACTIVITY = 16_000_000_555


def read_multipart(ctype: str, raw: bytes) -> dict:
    """Leser et skjema med ei fil slik en tjener ville gjort. Fila havner under "file"."""
    mark = ctype.split("boundary=")[1].encode()
    out = {}
    for part in raw.split(b"--" + mark)[1:-1]:
        head, _, content = part.partition(b"\r\n\r\n")
        content = content[:-2]                               # linjeskiftet før neste skille
        name = re.search(rb' name="([^"]*)"', head).group(1).decode()
        file_name = re.search(rb'filename="([^"]*)"', head)
        if file_name:
            out[name], out["filename"] = content, file_name.group(1).decode()
        else:
            out[name] = content.decode("utf-8")
    return out


class FakeStrava:
    """Svarer på kallene programmet bruker, og husker hva det ble spurt om."""

    def __init__(self):
        self.calls: list[str] = []
        self.tokens = {"tilgang1"}
        self.refresh = "forny1"
        self.renewals = 0
        self.revoked = False
        self.uploads: list[dict] = []     # det som er sendt inn
        self.can_write = True             # tilkoblingen har lov til å laste opp
        self.verdict = "ok"               # ok, duplicate, bad eller never (blir aldri ferdig)
        self.ready_after = 1              # så mange ganger må det spørres før fila er behandlet
        self.polls = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def allowed(self) -> bool:
                return self.headers.get("Authorization", "")[7:] in fake.tokens and not fake.revoked

            def upload(self, raw: bytes):
                fake.calls.append("upload")
                if not self.allowed():
                    return self.reply(401, {"message": "Authorization Error", "errors": []})
                if not fake.can_write:
                    return self.reply(403, {"message": "Authorization Error", "errors": [
                        {"resource": "AccessToken", "field": "activity:write_permission", "code": "missing"}]})
                fields = read_multipart(self.headers["Content-Type"], raw)
                if fields.get("data_type") != "fit" or not fields.get("file"):
                    return self.reply(400, {"message": "Bad Request", "errors": [
                        {"resource": "Upload", "field": "file", "code": "empty"}]})
                fake.uploads.append(fields)
                fake.polls = 0
                self.reply(201, {"id": 9001, "id_str": "9001", "external_id": fields.get("external_id"), "error": None,
                                 "status": "Your activity is still being processed.", "activity_id": None})

            def upload_status(self):
                fake.polls += 1
                answer = {"id": 9001, "id_str": "9001", "external_id": "x.fit", "error": None,
                          "status": "Your activity is still being processed.", "activity_id": None}
                if fake.verdict != "never" and fake.polls >= fake.ready_after:
                    if fake.verdict == "ok":
                        answer.update(status="Your activity is ready.", activity_id=ACTIVITY)
                    else:
                        answer.update(status="There was an error processing your activity.", error={
                            "duplicate": "x.fit duplicate of <a href='/activities/777' target='_blank'>Prøve</a>",
                            "bad": "The file is <b>malformed</b>."}[fake.verdict])
                self.reply(200, answer)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if urlsplit(self.path).path == "/api/v3/uploads":
                    return self.upload(raw)
                form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                fake.calls.append("token:" + form.get("grant_type", ""))
                if form.get("client_id") != "4711" or form.get("client_secret") != SECRET:
                    return self.reply(400, {"message": "Bad Request", "errors": [
                        {"resource": "Application", "field": "client_secret", "code": "invalid"}]})
                if form.get("grant_type") == "authorization_code" and form.get("code") == "kode1":
                    return self.reply(200, {"token_type": "Bearer", "access_token": "tilgang1", "refresh_token": "forny1",
                                            "expires_at": int(time.time()) + 21600, "expires_in": 21600,
                                            "athlete": {"id": 7, "firstname": "Kari", "lastname": "Løper"}})
                if form.get("grant_type") == "refresh_token" and form.get("refresh_token") == fake.refresh \
                        and not fake.revoked:
                    fake.renewals += 1
                    fake.refresh = f"forny{fake.renewals + 1}"
                    fake.tokens = {f"tilgang{fake.renewals + 1}"}
                    return self.reply(200, {"token_type": "Bearer", "access_token": f"tilgang{fake.renewals + 1}",
                                            "refresh_token": fake.refresh, "expires_at": int(time.time()) + 21600,
                                            "expires_in": 21600})
                self.reply(400, {"message": "Bad Request", "errors": [
                    {"resource": "RefreshToken", "field": "refresh_token", "code": "invalid"}]})

            def do_GET(self):
                url = urlsplit(self.path)
                fake.calls.append(self.path)
                if not self.allowed():
                    return self.reply(401, {"message": "Authorization Error", "errors": []})
                if url.path == "/api/v3/uploads/9001":
                    return self.upload_status()
                if url.path == "/api/v3/athletes/7/routes":
                    page = int(parse_qs(url.query)["page"][0])
                    n = S.PER_PAGE if page == 1 else 2 if page == 2 else 0
                    return self.reply(200, [
                        {"id": 3_000_000_000_000_000_000 + page * 1000 + k, "id_str": str(3_000_000_000_000_000_000 + page * 1000 + k),
                         "name": f"Rute {page}-{k}", "distance": 5000.0 + k, "elevation_gain": 80.0,
                         "type": 2 if k % 2 == 0 else 1, "private": k == 1,
                         "updated_at": f"2026-{page:02d}-{k % 28 + 1:02d}T10:00:00Z"} for k in range(n)])
                if url.path.startswith("/api/v3/routes/") and url.path.endswith("/export_gpx"):
                    return self.reply(200, GPX, "application/gpx+xml")
                self.reply(404, {"message": "Record Not Found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def wait(cond, secs: float = 8.0) -> bool:
    end = time.time() + secs
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class PureTests(unittest.TestCase):
    def test_account_is_stored_encrypted(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "under", "strava.json")
            acc = S.Account("4711", SECRET, "forny-hemmelig", "tilgang-hemmelig", 1234.5, 7, "Kari Løper", "read,read_all")
            S.save_account(acc, path)
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            for secret in (SECRET, "forny-hemmelig", "tilgang-hemmelig", "Kari"):
                self.assertNotIn(secret, raw)
            self.assertEqual(S.load_account(path), acc)
            with open(path, "w", encoding="utf-8") as f:      # ødelagt eller flyttet fra en annen PC
                json.dump({"client_id": "4711", "protected": "aGVp"}, f)
            back = S.load_account(path)
            self.assertEqual((back.client_id, back.connected), ("4711", False))
            self.assertFalse(S.load_account(os.path.join(d, "finnes-ikke.json")).connected)

    def test_authorize_url_and_callback(self):
        url = S.authorize_url("4711", "http://127.0.0.1:5000/strava", "abc")
        q = parse_qs(urlsplit(url).query)
        self.assertTrue(url.startswith("https://www.strava.com/oauth/authorize?"))
        self.assertEqual((q["client_id"], q["redirect_uri"], q["response_type"], q["scope"], q["state"]),
                         (["4711"], ["http://127.0.0.1:5000/strava"], ["code"], [ALL_SCOPES], ["abc"]))
        self.assertEqual(q["approval_prompt"], ["auto"])
        again = S.authorize_url("4711", "http://127.0.0.1:5000/strava", "abc", force=True)
        self.assertEqual(parse_qs(urlsplit(again).query)["approval_prompt"], ["force"])
        self.assertEqual(S.parse_callback("/strava?state=abc&code=k1&scope=read,read_all"),
                         {"code": "k1", "state": "abc", "scope": "read,read_all"})
        self.assertEqual(S.parse_callback("/strava?state=abc&error=access_denied"),
                         {"state": "abc", "error": "access_denied"})
        self.assertIsNone(S.parse_callback("/favicon.ico"))

    def test_token_handling(self):
        acc = S.Account("1", "s")
        self.assertFalse(acc.fresh())
        acc.apply_token({"access_token": "a", "refresh_token": "r", "expires_at": 1000,
                         "athlete": {"id": 7, "firstname": "Kari", "lastname": None}})
        self.assertEqual((acc.athlete_id, acc.athlete_name, acc.connected), (7, "Kari", True))
        self.assertTrue(acc.fresh(now=800))
        self.assertFalse(acc.fresh(now=950))                   # under to minutter igjen regnes som utløpt
        acc.apply_token({"access_token": "a2", "refresh_token": "r2", "expires_at": 2000})   # fornyelse: ingen athlete
        self.assertEqual((acc.refresh_token, acc.athlete_id), ("r2", 7))
        self.assertEqual(S.token_form(acc)["grant_type"], "refresh_token")
        self.assertEqual(S.token_form(acc, "k")["code"], "k")
        with self.assertRaises(ValueError):
            acc.apply_token({"message": "Bad Request"})
        acc.disconnect()
        self.assertEqual((acc.connected, acc.client_id, acc.client_secret), (False, "1", "s"))

    def test_parse_routes(self):
        big = 3_141_592_653_589_793_238
        routes = S.parse_routes([
            {"id": big, "id_str": str(big), "name": " Morgen ", "distance": 8421.3, "elevation_gain": 120.4, "type": 2,
             "private": True, "updated_at": "2026-11-12T08:00:00Z"},
            {"id": 12, "name": None, "distance": None, "type": 1, "timestamp": 86400 * 366},
            {"name": "uten id"}, "tull"])
        self.assertEqual(len(routes), 2)
        a, b = S.sort_routes(routes)
        self.assertEqual((a.id, a.name, a.on_foot, a.kind_text, a.date_text, a.private),
                         (str(big), "Morgen", True, "Løp", "12.11.2026", True))
        self.assertEqual((b.id, b.name, b.meters, b.on_foot, b.changed), ("12", "Uten navn", 0.0, False, "1971-01-02"))
        with self.assertRaises(ValueError):
            S.parse_routes({"message": "Authorization Error"})

    def test_upload_permission(self):
        acc = S.Account("1", "s", "r", athlete_id=7, scope="read,read_all")
        self.assertEqual((acc.connected, acc.can_upload), (True, False))
        acc.scope = "read,activity:write,read_all"
        self.assertTrue(acc.can_upload and acc.sees_private)
        acc.drop_scope(S.WRITE)
        self.assertEqual((acc.scope, acc.can_upload), ("read,read_all", False))
        acc.scope = ALL_SCOPES
        acc.disconnect()
        self.assertFalse(acc.can_upload)

    def test_upload_form(self):
        start = time.mktime((2026, 12, 18, 18, 30, 5, 0, 0, -1))
        mill = S.upload_fields("  Pyramide\n4x4 ", start, False)
        self.assertEqual(mill, {"data_type": "fit", "name": "Pyramide 4x4", "external_id": "millrunner-20261218-183005",
                                "sport_type": "Run", "trainer": "1"})
        route = S.upload_fields("", start, True)
        self.assertEqual((route["sport_type"], route["name"]), ("VirtualRun", "MillRunner-økt"))
        data = bytes(range(256)) + b"\r\n--millrunner\r\n" + b"\x00\n\r"      # alt som kan forvirre et skjema
        ctype, body = S.multipart({"name": "Økt «æøå»", "data_type": "fit"}, "millrunner-1.fit", data)
        self.assertTrue(ctype.startswith("multipart/form-data; boundary=millrunner"))
        self.assertEqual(read_multipart(ctype, body),
                         {"name": "Økt «æøå»", "data_type": "fit", "file": data, "filename": "millrunner-1.fit"})
        self.assertNotEqual(S.multipart({}, "a.fit", b"x")[0], ctype)          # nytt skille hver gang

    def test_parse_upload(self):
        big = 16_123_456_789
        up = S.parse_upload(json.dumps({"id": big, "id_str": str(big), "error": None, "activity_id": None,
                                        "status": "Your activity is still being processed."}).encode())
        self.assertEqual((up.id, up.activity, up.error, up.duplicate, up.link), (str(big), "", "", False, S.TRAINING_URL))
        up = S.parse_upload(b'{"id": 5, "activity_id": 42, "status": "Your activity is ready."}')
        self.assertEqual((up.id, up.activity, up.link), ("5", "42", "https://www.strava.com/activities/42"))
        for error in ("Test_Walk.gpx duplicate of activity 21234316",
                      "a.fit duplicate of <a href='/activities/21234316' target='_blank'>Morgentur 5</a>"):
            up = S.parse_upload(json.dumps({"id": 5, "error": error, "activity_id": None}).encode())
            self.assertEqual((up.duplicate, up.activity), (True, "21234316"))
        self.assertTrue(S.Upload(error="Duplicate upload").duplicate)
        self.assertEqual(S.Upload(error="Duplicate upload").link, S.TRAINING_URL)
        self.assertEqual(S.upload_error("The file is <b>malformed</b>."), "Strava kunne ikke bruke økta: The file is malformed.")
        for junk in (b"<html>", b"[1]"):
            with self.assertRaises(ValueError):
                S.parse_upload(junk)

    def test_error_text(self):
        self.assertIn("nettforbindelsen", S.error_text(0))
        self.assertIn("Koble til på nytt", S.error_text(401))
        self.assertIn("kvarter", S.error_text(429))
        self.assertIn("Client Secret", S.error_text(400, b'{"message":"Bad Request","errors":[{"field":"client_secret"}]}'))
        self.assertIn("feil 500", S.error_text(500, b"<html>"))


class ClientBase(unittest.TestCase):
    """En StravaClient som snakker med den lokale tjeneren, og en «nettleser» som godkjenner."""

    def setUp(self):
        self.fake = FakeStrava()
        self.addCleanup(self.fake.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "strava.json")
        self.client = self.make_client()
        self.browser = {"code": "kode1"}       # hva «nettleseren» svarer med
        self.pages: list[tuple[int, str]] = []
        self.opened: list[str] = []

    def make_client(self) -> StravaClient:
        c = StravaClient(self.path, None, self.fake.base + "/oauth/authorize", self.fake.base + "/oauth/token",
                         self.fake.base + "/api/v3")
        c.open_url = self.fake_browser
        self.addCleanup(c.cancel)
        return c

    def fake_browser(self, url: str) -> None:
        """Later som brukeren godkjenner: kaller adressen Strava ville sendt nettleseren tilbake til."""
        self.opened.append(url)
        q = parse_qs(urlsplit(url).query)
        back, state = q["redirect_uri"][0], q["state"][0]
        self.assertTrue(back.startswith("http://127.0.0.1:"))

        def get(target):
            try:
                with urllib.request.urlopen(target, timeout=5) as r:
                    self.pages.append((r.status, r.read().decode()))
            except urllib.error.HTTPError as e:
                with e:
                    self.pages.append((e.code, e.read().decode()))

        def run():
            get(back.rsplit("/", 1)[0] + "/favicon.ico")
            get(back + "?state=feil&code=kode1")               # noen andre som prøver seg
            extra = "error=access_denied" if self.browser.get("deny") else \
                f"code={self.browser['code']}&scope={self.browser.get('scope', ALL_SCOPES)}"
            get(f"{back}?state={state}&{extra}")

        threading.Thread(target=run, daemon=True).start()

    def connect(self, secret: str = SECRET) -> tuple:
        out = []
        self.client.connect_account("4711", secret, lambda ok, text: out.append((ok, text)))
        self.assertTrue(wait(lambda: out), "fikk aldri svar på tilkoblingen")
        return out[0]

    def call(self, fn, *args) -> tuple:
        out = []
        fn(*args, lambda result, error: out.append((result, error)))
        self.assertTrue(wait(lambda: out), "fikk aldri svar")
        return out[0]


class ClientTests(ClientBase):
    def test_connect_list_and_download(self):
        self.assertEqual(self.connect(), (True, ""))
        self.assertEqual([p[0] for p in self.pages], [404, 404, 200])      # bare den riktige forespørselen godtas
        self.assertIn("Strava er koblet til", self.pages[-1][1])
        acc = self.client.account
        self.assertEqual((acc.connected, acc.athlete_name, acc.sees_private), (True, "Kari Løper", True))
        self.assertTrue(S.load_account(self.path).connected)               # huskes til neste gang

        routes, error = self.call(self.client.routes)
        self.assertEqual((len(routes), error), (S.PER_PAGE + 2, ""))       # to sider
        self.assertEqual(routes[0].changed, max(r.changed for r in routes))
        self.assertEqual(len(routes[0].id), 19)                            # store id-er beholdes nøyaktig

        data, error = self.call(self.client.gpx, routes[0].id)
        self.assertEqual((data, error), (GPX, ""))
        self.assertIn(f"/api/v3/routes/{routes[0].id}/export_gpx", self.fake.calls)

    def test_expired_token_is_renewed_and_rotated(self):
        self.connect()
        self.client.account.expires_at = time.time() - 10
        routes, error = self.call(self.client.routes)
        self.assertEqual((len(routes), error), (S.PER_PAGE + 2, ""))
        self.assertEqual((self.fake.renewals, self.client.account.access_token), (1, "tilgang2"))
        self.assertEqual(S.load_account(self.path).refresh_token, "forny2")   # den gamle er ugyldig hos Strava

        fresh = self.make_client()                                          # som etter omstart av programmet
        fresh.account.expires_at = 0
        data, error = self.call(fresh.gpx, "123")
        self.assertEqual((data, self.fake.renewals), (GPX, 2))

    def test_wrong_secret_and_denied(self):
        ok, text = self.connect("x" * 40)
        self.assertFalse(ok)
        self.assertIn("Client Secret", text)
        self.assertFalse(self.client.account.connected)
        self.browser["deny"] = True
        ok, text = self.connect()
        self.assertEqual((ok, text), (False, "Du ga ikke MillRunner tilgang i Strava."))

    def test_revoked_access_forgets_tokens(self):
        self.connect()
        self.fake.revoked = True
        routes, error = self.call(self.client.routes)
        self.assertEqual((routes, error), (None, S.LOGIN_AGAIN))
        self.assertFalse(self.client.account.connected)
        self.assertEqual(self.client.account.client_id, "4711")            # slipper å lime inn på nytt
        self.assertFalse(S.load_account(self.path).connected)

    def test_no_network(self):
        self.connect()
        self.fake.close()
        self.client.account.expires_at = 0
        routes, error = self.call(self.client.routes)
        self.assertIsNone(routes)
        self.assertIn("nettforbindelsen", error)
        self.assertTrue(self.client.account.connected)                      # nettfeil skal ikke koble fra

    def test_cancel_stops_waiting(self):
        out = []
        self.client.open_url = lambda url: None                             # brukeren gjør ingenting i nettleseren
        self.client.connect_account("4711", SECRET, lambda ok, text: out.append(ok))
        self.assertIsNotNone(self.client._server)
        self.client.cancel()
        self.assertIsNone(self.client._server)
        self.assertFalse(wait(lambda: out, 0.2))

    # ------------------------------------------------------------ sende økt
    FIT = b".FIT" + bytes(range(256)) * 20 + b"\r\n--slutt"
    FIELDS = S.upload_fields("Prøve 4x4", 1_800_000_000, False)

    def upload(self) -> tuple:
        out = []
        self.client.poll_ms = 10
        self.client.upload(self.FIT, dict(self.FIELDS), lambda up, error: out.append((up, error)))
        self.assertTrue(wait(lambda: out), "fikk aldri svar")
        return out[0]

    def test_upload_becomes_an_activity(self):
        self.connect()
        self.assertTrue(self.client.account.can_upload)
        self.client.account.expires_at = time.time() - 10                   # nøkkelen fornyes først
        self.fake.ready_after = 3
        up, error = self.upload()
        self.assertEqual((up.activity, up.duplicate, error), (str(ACTIVITY), False, ""))
        self.assertEqual(up.link, f"https://www.strava.com/activities/{ACTIVITY}")
        self.assertEqual((self.fake.renewals, self.fake.polls, len(self.fake.uploads)), (1, 3, 1))
        sent = self.fake.uploads[0]
        self.assertEqual(sent.pop("file"), self.FIT)                        # fila kommer fram byte for byte
        self.assertEqual(sent, dict(self.FIELDS, filename=self.FIELDS["external_id"] + ".fit"))
        self.assertEqual((sent["name"], sent["sport_type"], sent["trainer"]), ("Prøve 4x4", "Run", "1"))

    def test_upload_that_strava_already_has_or_cannot_read(self):
        self.connect()
        self.fake.verdict = "duplicate"
        up, error = self.upload()
        self.assertEqual((up.duplicate, up.activity, error), (True, "777", ""))
        self.fake.verdict = "bad"
        self.assertEqual(self.upload(), (None, "Strava kunne ikke bruke økta: The file is malformed."))

    def test_upload_that_strava_does_not_finish_in_time(self):
        self.connect()
        self.fake.verdict = "never"
        self.client.poll_tries = 2
        up, error = self.upload()
        self.assertEqual((up.id, up.activity, error, self.fake.polls), ("9001", "", "", 2))
        self.assertEqual(up.link, S.TRAINING_URL)

    def test_upload_without_permission(self):
        self.connect()
        self.fake.can_write = False
        up, error = self.upload()
        self.assertIsNone(up)
        self.assertIn("lov til å laste opp", error)
        acc = self.client.account
        self.assertEqual((acc.connected, acc.can_upload), (True, False))    # rutene virker fortsatt
        self.assertFalse(S.load_account(self.path).can_upload)
        self.assertEqual(self.fake.uploads, [])

    def test_upload_when_access_is_revoked_or_net_is_down(self):
        self.connect()
        self.fake.revoked = True
        self.assertEqual(self.upload(), (None, S.LOGIN_AGAIN))
        self.assertFalse(self.client.account.connected)
        self.fake.revoked = False
        self.connect()
        self.fake.close()
        up, error = self.upload()
        self.assertIsNone(up)
        self.assertIn("nettforbindelsen", error)
        self.assertTrue(self.client.account.can_upload)

    def test_cancel_stops_asking_about_the_upload(self):
        self.connect()
        self.fake.verdict = "never"
        out = []
        self.client.poll_ms = 10
        self.client.upload(self.FIT, dict(self.FIELDS), lambda up, error: out.append(up))
        self.assertTrue(wait(lambda: self.fake.polls >= 2))
        self.client.cancel()
        seen = self.fake.polls
        self.assertFalse(wait(lambda: out, 0.3))
        self.assertLessEqual(self.fake.polls, seen + 1)

    def test_reauthorize_adds_upload_permission(self):
        self.browser["scope"] = "read,read_all"                             # koblet til før opplasting fantes
        self.assertEqual(self.connect(), (True, ""))
        self.assertFalse(self.client.account.can_upload)
        self.assertIn("approval_prompt=auto", self.opened[-1])
        self.browser["scope"] = ALL_SCOPES
        out = []
        self.client.reauthorize(lambda ok, text: out.append((ok, text)))
        self.assertTrue(wait(lambda: out))
        self.assertEqual(out, [(True, "")])
        self.assertIn("approval_prompt=force", self.opened[-1])             # ellers hopper Strava over spørsmålet
        self.assertTrue(self.client.account.can_upload)
        self.assertTrue(S.load_account(self.path).can_upload)
        self.browser["deny"] = True                                         # et nei rører ikke det vi hadde
        out.clear()
        self.client.reauthorize(lambda ok, text: out.append((ok, text)))
        self.assertTrue(wait(lambda: out))
        self.assertEqual((out[0][0], self.client.account.can_upload), (False, True))


class DialogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(appmod, "SETTINGS_DIR", self.tmp.name),
                        mock.patch.object(appmod, "SETTINGS_PATH", os.path.join(self.tmp.name, "s.json")),
                        mock.patch.object(appmod, "CACHE_DIR", self.tmp.name)]
        for p in self.patches:
            p.start()
        self.app = appmod.App(argparse.Namespace(open=None, simulate=None, autostart=False))
        self.page = self.app.page_route
        self.client = StravaClient(os.path.join(self.tmp.name, "strava.json"), self.page)
        self.client.open_url = lambda url: None
        self.page.strava = self.client

    def tearDown(self):
        self.client.cancel()
        self.app.timer.stop()
        self.app.closing = True
        self.app.close()
        self.app.deleteLater()
        qapp.processEvents()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def routes(self):
        return [S.RouteInfo("1", "Kveldsrunde", 5200, 80, 2, changed="2026-11-01"),
                S.RouteInfo("2", "Sykkeltur vest", 42000, 600, 1, changed="2026-10-01"),
                S.RouteInfo("3", "Fjelltur", 9000, 700, 4, True, changed="2026-09-01")]

    def test_setup_is_shown_and_validated_when_not_connected(self):
        dlg = StravaDialog(self.page, self.client)
        self.assertEqual(dlg.stack.currentIndex(), dlg.SETUP)
        dlg.ed_id.setText("ikke tall")
        dlg._connect()
        self.assertIn("Client ID", dlg.lbl_setup.text())
        self.assertFalse(dlg.waiting)
        dlg.ed_id.setText("4711")
        dlg.ed_secret.setText(SECRET)
        dlg._connect()
        self.assertTrue(dlg.waiting)
        self.assertEqual(dlg.btn_connect.text(), "Avbryt")
        dlg._connect()                                                       # Avbryt
        self.assertFalse(dlg.waiting)
        self.assertIsNone(self.client._server)
        dlg.deleteLater()

    def test_list_filter_and_search(self):
        acc = self.client.account
        acc.client_id, acc.client_secret, acc.refresh_token, acc.athlete_id, acc.athlete_name = "1", SECRET, "r", 7, "Kari"
        self.client.cached = self.routes()
        dlg = StravaDialog(self.page, self.client)
        self.assertEqual(dlg.stack.currentIndex(), dlg.ROUTES)
        self.assertIn("Kari", dlg.lbl_who.text())
        self.assertEqual([r.name for r in dlg.shown], ["Kveldsrunde", "Fjelltur"])   # til fots er forvalgt
        self.assertEqual(dlg.lbl_status.text(), "2 ruter")
        dlg.seg_kind.set_value("all", emit=True)
        self.assertEqual(len(dlg.shown), 3)
        dlg.ed_search.setText("tur VEST")
        self.assertEqual([r.name for r in dlg.shown], ["Sykkeltur vest"])
        self.assertTrue(dlg.btn_fetch.isEnabled())
        dlg.ed_search.setText("finnes ikke")
        self.assertEqual((dlg.shown, dlg.btn_fetch.isEnabled()), ([], False))
        dlg._forget()
        self.assertEqual((dlg.stack.currentIndex(), acc.connected), (dlg.SETUP, False))
        dlg.deleteLater()

    def test_picked_route_is_opened_on_the_route_page(self):
        info = self.routes()[0]

        def fake_exec(dlg):
            dlg.picked = (info, GPX)
            return 1

        before = self.app.settings.get("route_dir")
        with mock.patch.object(StravaDialog, "exec", fake_exec), mock.patch.object(self.app, "toast") as toast:
            self.page.strava_dialog()
        self.assertEqual((self.page.route.name, len(self.page.route.points)), ("Kveldsrunde", 8))
        self.assertEqual(self.page.source, "Strava")
        self.assertIn("Hentet fra Strava", self.page.lbl_file.text())
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "strava", "strava-1.gpx")))
        self.assertEqual(self.app.settings.get("route_dir"), before)         # «Åpne GPX» skal ikke havne i den mappa
        self.assertTrue(self.page.plan())
        toast.assert_called_once()


class SummaryTests(ClientBase):
    """Dialogen etter økta, mot den samme lokale tjeneren."""

    def setUp(self):
        super().setUp()
        self.client.poll_ms = 10
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        samples = [activity.Sample(float(t), t * 2.5, 9.0, 1.0) for t in range(0, 601)]
        self.act = activity.Activity("Prøve 4x4", time.time() - 700, samples, [activity.Lap("Løp", 0, 0, 600, 1500)])
        self.file = activity.save(self.act, self.tmp.name)
        self.shown: list[str] = []
        self.links: list[str] = []

    def dialog(self, act=None) -> SummaryDialog:
        dlg = SummaryDialog(self.host, act or self.act, self.file, self.client, show_file=self.shown.append)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_row_follows_the_account(self):
        dlg = self.dialog()
        self.assertEqual((dlg.state, dlg.strava.btn.text()), ("setup", "Koble til"))
        self.assertEqual(dlg.lbl_facts.text(), "Løp på mølle  ·  10:00  ·  1,50 km  ·  9,0 km/t")
        self.assertEqual(dlg.lbl_file.text(), os.path.basename(self.file))
        self.browser["scope"] = "read,read_all"
        self.connect()
        dlg = self.dialog()
        self.assertEqual((dlg.state, dlg.strava.btn.text()), ("grant", "Gi tilgang"))
        self.client.account.scope = ALL_SCOPES
        dlg = self.dialog()
        self.assertEqual((dlg.state, dlg.strava.btn.text()), ("ready", "Send til Strava"))
        self.assertEqual(dlg.strava.text.text(), "Koblet til som Kari Løper. Økta sendes som løp på mølle.")
        route = activity.Activity("Kveldsrunde", time.time(), self.act.samples, self.act.laps, virtual=True)
        dlg = self.dialog(route)
        self.assertIn("virtuelt løp", dlg.strava.text.text())
        self.assertTrue(dlg.lbl_facts.text().startswith("Virtuelt løp"))

    def test_send_uploads_the_file_and_links_to_the_activity(self):
        self.connect()
        self.client.open_url = self.links.append
        self.fake.ready_after = 2
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertEqual((dlg.state, dlg.strava.btn.isEnabled()), ("sending", False))
        self.assertTrue(wait(lambda: dlg.state == "sent"))
        self.assertEqual((dlg.strava.text.text(), dlg.strava.btn.text()), ("Økta ligger på Strava.", "Åpne på Strava"))
        self.assertIn(T.GREEN, dlg.strava.text.styleSheet())
        sent = self.fake.uploads[0]
        with open(self.file, "rb") as f:
            self.assertEqual(sent["file"], f.read())
        self.assertEqual((sent["name"], sent["sport_type"], sent["data_type"]), ("Prøve 4x4", "Run", "fit"))
        dlg.strava.btn.click()                               # nå åpner knappen aktiviteten, og sender ikke på nytt
        self.assertEqual(self.links, [f"https://www.strava.com/activities/{ACTIVITY}"])
        self.assertEqual(len(self.fake.uploads), 1)

    def test_route_is_sent_as_virtual_run(self):
        self.connect()
        self.fake.verdict = "duplicate"
        route = activity.Activity("Kveldsrunde", self.act.start, self.act.samples, self.act.laps, virtual=True)
        dlg = self.dialog(route)
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "sent"))
        self.assertEqual(self.fake.uploads[0]["sport_type"], "VirtualRun")
        self.assertEqual((dlg.strava.text.text(), dlg.upload.activity), ("Økta lå allerede på Strava.", "777"))

    def test_nothing_is_sent_until_the_button_is_clicked(self):
        self.connect()
        dlg = self.dialog()
        dlg.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))      # Enter lukker bare
        self.assertEqual(dlg.result(), 1)
        wait(lambda: False, 0.2)
        self.assertEqual((self.fake.uploads, "upload" in self.fake.calls), ([], False))

    def test_slow_strava_and_failure(self):
        self.connect()
        self.client.open_url = self.links.append
        self.fake.verdict = "never"
        self.client.poll_tries = 2
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "sent"))
        self.assertIn("behandler den fortsatt", dlg.strava.text.text())
        self.assertEqual(dlg.strava.btn.text(), "Åpne Strava")
        dlg.strava.btn.click()
        self.assertEqual(self.links, [S.TRAINING_URL])

        self.fake.verdict = "bad"
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "failed"))
        self.assertEqual((dlg.strava.btn.text(), dlg.strava.btn.isEnabled()), ("Prøv igjen", True))
        self.assertIn(T.RED, dlg.strava.text.styleSheet())
        self.fake.verdict = "ok"
        dlg.strava.btn.click()                               # Prøv igjen
        self.assertTrue(wait(lambda: dlg.state == "sent"))
        os.remove(self.file)
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertEqual(dlg.state, "failed")
        self.assertIn("Kunne ikke lese fila", dlg.strava.text.text())

    def test_missing_permission_is_asked_for_in_the_browser(self):
        self.connect()
        self.fake.can_write = False                          # brukeren tok bort haken for opplasting
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "grant"))
        self.assertIn("lov til å laste opp", dlg.strava.text.text())
        self.fake.can_write = True
        dlg.strava.btn.click()                               # Gi tilgang
        self.assertTrue(wait(lambda: dlg.state == "ready"))
        self.assertIn("approval_prompt=force", self.opened[-1])
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "sent"))

    def test_waiting_for_the_browser_can_be_cancelled(self):
        self.browser["scope"] = "read,read_all"
        self.connect()
        self.client.open_url = lambda url: None              # brukeren gjør ingenting i nettleseren
        dlg = self.dialog()
        dlg.strava.btn.click()
        self.assertEqual((dlg.state, dlg.strava.btn.text()), ("waiting", "Avbryt"))
        dlg.strava.btn.click()
        self.assertEqual((dlg.state, self.client._server), ("grant", None))

    def test_refused_permission_goes_through_the_setup_next_time(self):
        self.browser["scope"] = "read,read_all"
        self.connect()
        dlg = self.dialog()
        dlg.strava.btn.click()                               # Gi tilgang, men haken ble tatt bort igjen
        self.assertTrue(wait(lambda: dlg.state == "grant" and T.RED in dlg.strava.text.styleSheet()))
        self.assertIn("la haken", dlg.strava.text.text())
        self.browser["deny"] = True
        dlg.strava.btn.click()
        self.assertTrue(wait(lambda: dlg.state == "failed"))
        self.assertEqual(dlg.strava.text.text(), "Du ga ikke MillRunner tilgang i Strava.")
        made = []

        def fake_exec(setup):
            made.append(setup)
            self.client.account.scope = ALL_SCOPES            # som om brukeren koblet til der
            return 1

        with mock.patch.object(StravaDialog, "exec", fake_exec):
            dlg.strava.btn.click()                           # Prøv igjen
        self.assertEqual((len(made), made[0].connect_only, made[0].stack.currentIndex()), (1, True, StravaDialog.SETUP))
        self.assertEqual(dlg.state, "ready")
        made[0].deleteLater()

    def test_not_connected_opens_the_setup(self):
        dlg = self.dialog()
        with mock.patch.object(StravaDialog, "exec", return_value=0) as ex:
            dlg.strava.btn.click()
        ex.assert_called_once()
        self.assertEqual(dlg.state, "setup")

    def test_garmin_and_show_file(self):
        self.client.open_url = self.links.append
        dlg = self.dialog()
        dlg.btn_show.click()
        self.assertEqual((self.shown, self.links), ([self.file], []))
        dlg.garmin.btn.click()
        self.assertEqual((self.shown, self.links), ([self.file] * 2, [GARMIN_IMPORT]))
        dlg.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertEqual(dlg.result(), 0)


if __name__ == "__main__":
    unittest.main()
