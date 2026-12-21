"""«Hent fra Strava»: koble til Strava-kontoen én gang, og hent egne ruter som GPX rett inn på siden Rute.

Samtalen med Strava (StravaClient) brukes også til å sende fullførte økter dit."""

from __future__ import annotations

import json
import os
import secrets
from urllib.parse import urlencode

from PySide6.QtCore import QObject, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFontMetricsF, QPainter
from PySide6.QtNetwork import (QHostAddress, QNetworkAccessManager, QNetworkReply, QNetworkRequest, QTcpServer,
                               QTcpSocket)
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import strava as S
from . import theme as T
from .dialogs import SmokeDialog
from .mapview import USER_AGENT
from .theme import Icon, font, qc
from .widgets import Button, Card, Segmented, Spinner, accent_gradient, label

WAIT_MS = 5 * 60 * 1000     # så lenge venter vi på godkjenning i nettleseren
POLL_MS = 1500              # mellom hver gang vi spør om Strava er ferdig med ei opplastet økt
POLL_TRIES = 20


class StravaClient(QObject):
    """
    Snakker med Strava. Alle kall svarer til en funksjon: done(resultat eller None, feilmelding).
    Adressene kan byttes ut, så testene kan kjøre mot en liten lokal tjener i stedet for Strava.
    """

    def __init__(self, path: str, parent=None, auth_url: str = S.AUTH_URL, token_url: str = S.TOKEN_URL,
                 api_url: str = S.API_URL):
        super().__init__(parent)
        self.path = path
        self.auth_url, self.token_url, self.api_url = auth_url, token_url, api_url
        self.account = S.load_account(path)
        self.nam = QNetworkAccessManager(self)
        self.job = 0
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.cached: list[S.RouteInfo] | None = None
        self.poll_ms, self.poll_tries = POLL_MS, POLL_TRIES
        self._server: QTcpServer | None = None
        self._bufs: dict[QTcpSocket, bytearray] = {}
        self._state = ""
        self._redirect = ""
        self._scope = ""
        self._on_connect = None
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(WAIT_MS)
        self._timeout.timeout.connect(lambda: self._connect_done(False, "Det tok for lang tid. Prøv igjen."))

    def _save(self) -> None:
        try:
            S.save_account(self.account, self.path)
        except OSError:
            pass    # da må en koble til på nytt neste gang; ikke noe å gjøre med det her

    def cancel(self) -> None:
        """Svar på det som er underveis blir ikke levert."""
        self.job += 1
        self._stop_server()

    def disconnect_account(self) -> None:
        self.cancel()
        self.account.disconnect()
        self.cached = None
        self._save()

    # ------------------------------------------------------------ nett
    def _send(self, url: str, done, form: dict | None = None, auth: bool = False,
              body: bytes | None = None, ctype: str = "") -> None:
        """GET, eller POST når form (vanlig skjema) eller body (ferdig innhold av typen ctype) er gitt."""
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(20000)
        if auth:
            req.setRawHeader(b"Authorization", b"Bearer " + self.account.access_token.encode("ascii", "ignore"))
        if body is not None:
            req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, ctype)
            reply = self.nam.post(req, body)
        elif form is None:
            reply = self.nam.get(req)
        else:
            req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded")
            reply = self.nam.post(req, urlencode(form).encode("utf-8"))
        job = self.job
        reply.finished.connect(lambda: self._finished(reply, job, done))

    def _finished(self, reply: QNetworkReply, job: int, done) -> None:
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
        body = bytes(reply.readAll())
        reply.deleteLater()
        if job == self.job:
            done(int(status), body)

    def _with_token(self, then, fail) -> None:
        """Kjører then() med en gyldig tilgangsnøkkel, og fornyer den først hvis den er utløpt."""
        acc = self.account
        if acc.fresh():
            then()
            return
        if not acc.connected:
            fail(S.LOGIN_AGAIN)
            return

        def renewed(status: int, body: bytes) -> None:
            if status == 200:
                try:
                    acc.apply_token(json.loads(body))
                except ValueError:
                    fail("Strava svarte med noe uventet. Prøv igjen.")
                    return
                self._save()
                then()
            elif status in (400, 401):     # fornyelsesnøkkelen er trukket tilbake
                self.account.disconnect()
                self.cached = None
                self._save()
                fail(S.LOGIN_AGAIN)
            else:
                fail(S.error_text(status, body))

        self._send(self.token_url, renewed, S.token_form(acc))

    # ------------------------------------------------------------ koble til
    def connect_account(self, client_id: str, client_secret: str, done, force: bool = False) -> None:
        """Åpner Strava i nettleseren og venter på at brukeren godkjenner. done(True/False, melding).

        force viser Stravas godkjenningsside selv om brukeren har godkjent før.
        """
        self.cancel()
        self.account.client_id, self.account.client_secret = client_id.strip(), client_secret.strip()
        self._on_connect = done
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._incoming)
        if not self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):   # bare denne PC-en
            self._connect_done(False, "Kunne ikke ta imot svar fra nettleseren på denne PC-en.")
            return
        self._state = secrets.token_urlsafe(16)
        self._redirect = f"http://127.0.0.1:{self._server.serverPort()}{S.CALLBACK_PATH}"
        self._timeout.start()
        self.open_url(S.authorize_url(self.account.client_id, self._redirect, self._state, self.auth_url, force))

    def reauthorize(self, done) -> None:
        """Ber om godkjenning på nytt med nøklene vi har, f.eks. for å få lov til å laste opp."""
        self.connect_account(self.account.client_id, self.account.client_secret, done, force=True)

    def _stop_server(self) -> None:
        self._timeout.stop()
        if self._server:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        self._bufs.clear()

    def _connect_done(self, ok: bool, text: str) -> None:
        self._stop_server()
        done, self._on_connect = self._on_connect, None
        if done:
            done(ok, text)

    def _incoming(self) -> None:
        while self._server and self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            self._bufs[sock] = bytearray()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: (self._bufs.pop(s, None), s.deleteLater()))

    def _read(self, sock: QTcpSocket) -> None:
        buf = self._bufs.get(sock)
        if buf is None:
            return
        buf += bytes(sock.readAll())
        if b"\r\n" not in buf and len(buf) < 8192:
            return
        parts = bytes(buf).split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        got = S.parse_callback(parts[1]) if len(parts) >= 2 and parts[0] == "GET" else None
        code = None
        if got is None or got.get("state") != self._state:     # favicon, eller noe som ikke kommer fra vår forespørsel
            answer = S.callback_response(False, "Denne adressen brukes bare av MillRunner.", "404 Not Found")
        elif got.get("error") or not got.get("code"):
            answer = S.callback_response(False, "MillRunner fikk ikke tilgang til Strava.")
            code = ""
        else:
            answer = S.callback_response(True, "Strava er koblet til. Gå tilbake til MillRunner.")
            code = got["code"]
        sock.write(answer)
        sock.flush()
        sock.disconnectFromHost()
        if code == "":
            self._connect_done(False, "Du ga ikke MillRunner tilgang i Strava.")
        elif code:
            self._scope = got.get("scope", "")
            self._timeout.stop()
            QTimer.singleShot(0, lambda: self._exchange(code))   # la svaret til nettleseren gå ut først

    def _exchange(self, code: str) -> None:
        def got(status: int, body: bytes) -> None:
            if status != 200:
                self._connect_done(False, S.error_text(status, body, "koble til Strava"))
                return
            try:
                self.account.apply_token(json.loads(body))
            except ValueError:
                self._connect_done(False, "Strava svarte med noe uventet. Prøv igjen.")
                return
            if not self.account.athlete_id:
                self._connect_done(False, "Strava svarte uten å si hvem som logget inn. Prøv igjen.")
                return
            self.account.scope = self._scope      # det brukeren faktisk krysset av for
            self.cached = None
            self._save()
            self._connect_done(True, "")

        self._send(self.token_url, got, S.token_form(self.account, code))

    # ------------------------------------------------------------ ruter
    def routes(self, done) -> None:
        """done(liste med RouteInfo eller None, feilmelding)."""
        found: list[S.RouteInfo] = []

        def page(n: int) -> None:
            def got(status: int, body: bytes) -> None:
                if status != 200:
                    done(None, self._failed(status, body))
                    return
                try:
                    raw = json.loads(body)
                    found.extend(S.parse_routes(raw))
                except ValueError:
                    done(None, "Strava svarte med noe uventet. Prøv igjen.")
                    return
                if len(raw) >= S.PER_PAGE and n < 10:
                    page(n + 1)
                else:
                    self.cached = S.sort_routes(found)
                    done(self.cached, "")

            self._send(S.routes_url(self.account.athlete_id, n, self.api_url), got, auth=True)

        self._with_token(lambda: page(1), lambda msg: done(None, msg))

    def gpx(self, route_id: str, done) -> None:
        """done(GPX-fila som bytes eller None, feilmelding)."""
        def got(status: int, body: bytes) -> None:
            if status == 200 and body.strip():
                done(body, "")
            else:
                done(None, self._failed(status, body))

        self._with_token(lambda: self._send(S.gpx_url(route_id, self.api_url), got, auth=True),
                         lambda msg: done(None, msg))

    # ------------------------------------------------------------ sende økt
    def upload(self, data: bytes, fields: dict, done) -> None:
        """
        Sender en FIT-fil og venter til Strava har laget aktiviteten. done(Upload eller None, feilmelding).

        Upload uten aktivitet betyr at fila er tatt imot, men at Strava ikke ble ferdig mens vi ventet.
        Lå økta der fra før, er det også et godt svar (Upload.duplicate).
        """
        def check(up: S.Upload, left: int) -> None:
            if up.error and not up.duplicate:
                done(None, S.upload_error(up.error))
            elif up.activity or up.duplicate or left <= 0 or not up.id:
                done(up, "")
            else:
                job = self.job
                QTimer.singleShot(self.poll_ms, self, lambda: poll(up, left - 1) if job == self.job else None)

        def poll(sent: S.Upload, left: int) -> None:
            def got(status: int, body: bytes) -> None:
                try:
                    if status != 200:
                        raise ValueError
                    up = S.parse_upload(body)
                except ValueError:      # fila er tatt imot; da er det ikke en feil at vi ikke får fulgt med
                    done(sent, "")
                    return
                check(up, left)

            self._with_token(lambda: self._send(S.upload_status_url(sent.id, self.api_url), got, auth=True),
                             lambda msg: done(sent, ""))

        def posted(status: int, body: bytes) -> None:
            if status == 403:       # tilkoblingen virker, men har ikke lov til å laste opp
                self.account.drop_scope(S.WRITE)
                self._save()
                done(None, "Strava ga ikke MillRunner lov til å laste opp økter.")
                return
            if status not in (200, 201):
                done(None, self._failed(status, body, "sende økta til Strava"))
                return
            try:
                up = S.parse_upload(body)
            except ValueError:
                done(None, "Strava svarte med noe uventet. Prøv igjen.")
                return
            check(up, self.poll_tries)

        ctype, content = S.multipart(fields, fields["external_id"] + ".fit", data)
        self._with_token(lambda: self._send(S.upload_url(self.api_url), posted, auth=True, body=content, ctype=ctype),
                         lambda msg: done(None, msg))

    def _failed(self, status: int, body: bytes, what: str = "hente fra Strava") -> str:
        if status == 401:   # tilgangen er fjernet på strava.com
            self.account.disconnect()
            self.cached = None
            self._save()
        return S.error_text(status, body, what)


# ---------------------------------------------------------------- dialogen

class _RouteDelegate(QStyledItemDelegate):
    def __init__(self, dialog: "StravaDialog"):
        super().__init__(dialog)
        self.dialog = dialog

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, 56)

    def paint(self, p: QPainter, option, index) -> None:
        info: S.RouteInfo = self.dialog.shown[index.row()]
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(option.rect).adjusted(6, 2, -6, -2)
        sel = bool(option.state & QStyle.State_Selected)
        if sel or option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(qc("#ffffff", 0.085 if sel else 0.04))
            p.drawRoundedRect(box, 7, 7)
        if sel:
            ind = QRectF(box.left(), box.center().y() - 10, 3, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(accent_gradient(ind))
            p.drawRoundedRect(ind, 1.5, 1.5)

        tile = QRectF(box.left() + 14, box.center().y() - 17, 34, 34)
        col = T.GREEN if info.on_foot else T.TEXT3
        p.setPen(Qt.NoPen)
        p.setBrush(qc(col, 0.14))
        p.drawRoundedRect(tile, 9, 9)
        p.setPen(QColor(col))
        p.setFont(font(16, 400, "icon"))
        p.drawText(tile, Qt.AlignCenter, Icon.RUN if info.on_foot else Icon.MAP)

        dist = f"{info.meters / 1000:.2f} km".replace(".", ",")
        fd = font(15, 600)
        dw = QFontMetricsF(fd).horizontalAdvance(dist)
        p.setFont(fd)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(box.right() - 16 - dw, box.top(), dw, box.height()), Qt.AlignVCenter | Qt.AlignRight, dist)

        x = tile.right() + 12
        w = box.right() - 16 - dw - 14 - x
        fn = font(14, 600)
        p.setFont(fn)
        p.drawText(QRectF(x, box.top() + 7, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(fn).elidedText(info.name, Qt.ElideRight, w))
        sub = "  ·  ".join(t for t in (info.kind_text, f"{info.gain:.0f} m stigning", info.date_text,
                                       "privat" if info.private else "") if t)
        fs = font(12)
        p.setFont(fs)
        p.setPen(QColor(T.TEXT3))
        p.drawText(QRectF(x, box.top() + 28, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(fs).elidedText(sub, Qt.ElideRight, w))
        p.restore()


class StravaDialog(SmokeDialog):
    """Viser oppsettet første gang, og ellers lista over rutene. picked er satt når ei rute er hentet."""

    SETUP, ROUTES = 0, 1

    def __init__(self, parent: QWidget, client: StravaClient, connect_only: bool = False):
        """connect_only: bare oppsettet. Dialogen lukkes når kontoen er koblet til (brukes når en økt skal sendes)."""
        super().__init__(parent)
        self.client = client
        self.connect_only = connect_only
        self.all: list[S.RouteInfo] = []
        self.shown: list[S.RouteInfo] = []
        self.picked: tuple[S.RouteInfo, bytes] | None = None
        self.waiting = False
        self.busy = False

        card = Card(radius=12, color="#1d2129", pad=0, spacing=0)
        card.setFixedSize(600, 560)
        head = QHBoxLayout()
        head.setContentsMargins(26, 20, 16, 6)
        title = label("Koble til Strava" if connect_only else "Hent fra Strava", "subtitle")
        title.setStyleSheet("font-size: 20px;")
        head.addWidget(title)
        head.addStretch(1)
        close = Button("", Icon.CANCEL, "subtle", tip="Lukk (Esc)")
        close.clicked.connect(self.reject)
        head.addWidget(close)
        card.box.addLayout(head)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_setup())
        self.stack.addWidget(self._build_routes())
        card.box.addWidget(self.stack, 1)
        self.set_card(card)

        if client.account.connected and not connect_only:
            self._show_routes()
        else:
            self._show_setup("")

    # ------------------------------------------------------------ oppsett
    def _build_setup(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(26, 6, 26, 22)
        v.setSpacing(10)
        intro = label("Første gang må Strava gi MillRunner lov til å lese rutene dine og laste opp øktene dine. Det gjøres "
                      "med en egen «API-app» på Strava-kontoen din. Den er gratis, og du trenger bare å gjøre "
                      "dette én gang.", "body2", wrap=True)
        v.addWidget(intro)
        steps = QGridLayout()
        steps.setHorizontalSpacing(12)
        steps.setVerticalSpacing(10)
        steps.setColumnStretch(1, 1)
        open_row = QHBoxLayout()
        open_row.setSpacing(10)
        open_row.addWidget(label("Åpne Stravas side for API-apper og opprett en app.", wrap=True), 1)
        btn_open = Button("Åpne siden", Icon.GLOBE, tip=S.SETUP_URL)
        btn_open.clicked.connect(lambda: self.client.open_url(S.SETUP_URL))
        open_row.addWidget(btn_open)
        domain = label("I feltet <b>Authorization Callback Domain</b> skriver du <b>localhost</b>. "
                       "Navn, kategori og nettsted kan være hva som helst.", wrap=True)
        domain.setTextFormat(Qt.RichText)
        keys = QGridLayout()
        keys.setHorizontalSpacing(10)
        keys.setVerticalSpacing(8)
        keys.setColumnStretch(1, 1)
        self.ed_id = QLineEdit(self.client.account.client_id)
        self.ed_id.setPlaceholderText("f.eks. 123456")
        self.ed_secret = QLineEdit(self.client.account.client_secret)
        self.ed_secret.setEchoMode(QLineEdit.Password)
        self.ed_secret.setPlaceholderText("40 tegn")
        keys.addWidget(label("Client ID", "label"), 0, 0)
        keys.addWidget(self.ed_id, 0, 1)
        keys.addWidget(label("Client Secret", "label"), 1, 0)
        keys.addWidget(self.ed_secret, 1, 1)
        paste = QVBoxLayout()
        paste.setSpacing(8)
        paste.addWidget(label("Lim inn de to nøklene som står på siden etterpå:", wrap=True))
        paste.addLayout(keys)
        for n, item in enumerate((open_row, domain, paste)):
            num = label(str(n + 1))
            num.setFixedSize(24, 24)
            num.setAlignment(Qt.AlignCenter)
            num.setStyleSheet(f"background: {T.SURFACE3}; border-radius: 12px; font-size: 12px; font-weight: 600;")
            steps.addWidget(num, n, 0, Qt.AlignTop)
            if isinstance(item, QWidget):
                steps.addWidget(item, n, 1)
            else:
                steps.addLayout(item, n, 1)
        v.addLayout(steps)
        v.addStretch(1)
        self.lbl_setup = label("", "error", wrap=True)
        v.addWidget(self.lbl_setup)
        note = label("Nøklene lagres kryptert for Windows-brukeren din på denne PC-en. MillRunner leser ruter, og laster "
                     "bare opp en økt når du trykker «Send til Strava» etter økta.", "caption", wrap=True)
        v.addWidget(note)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.spin_setup = Spinner()
        self.lbl_wait = label("", "label")
        foot.addWidget(self.spin_setup)
        foot.addWidget(self.lbl_wait, 1)
        self.btn_connect = Button("Koble til Strava", Icon.CHECK, "accent", height=36)
        self.btn_connect.setMinimumWidth(190)
        self.btn_connect.clicked.connect(self._connect)
        foot.addWidget(self.btn_connect)
        v.addLayout(foot)
        return w

    def _show_setup(self, message: str) -> None:
        self._set_waiting(False)
        self.lbl_setup.setText(message)
        self.lbl_setup.setVisible(bool(message))
        self.stack.setCurrentIndex(self.SETUP)
        (self.ed_id if not self.ed_id.text() else self.ed_secret).setFocus()

    def _set_waiting(self, on: bool) -> None:
        self.waiting = on
        self.ed_id.setEnabled(not on)
        self.ed_secret.setEnabled(not on)
        self.lbl_wait.setText("Venter på at du godkjenner i nettleseren …" if on else "")
        (self.spin_setup.start if on else self.spin_setup.stop)()
        self.btn_connect.set_content("Avbryt" if on else "Koble til Strava", Icon.CANCEL if on else Icon.CHECK,
                                     "standard" if on else "accent")

    def _connect(self) -> None:
        if self.waiting:
            self.client.cancel()
            self._set_waiting(False)
            return
        cid, secret = self.ed_id.text().strip(), self.ed_secret.text().strip()
        if not cid.isdigit():
            self._show_setup("Client ID er et tall. Du finner det på Stravas side for API-apper.")
            return
        if len(secret) < 20:
            self._show_setup("Client Secret mangler eller er for kort. Trykk «Show» ved siden av den på Strava-siden "
                             "og kopier hele.")
            return
        self.lbl_setup.hide()
        self._set_waiting(True)
        self.client.connect_account(cid, secret, self._connected, force=self.connect_only)

    def _connected(self, ok: bool, text: str) -> None:
        win = self.parentWidget().window()
        win.raise_()
        win.activateWindow()
        self.activateWindow()
        if ok and self.connect_only:
            self.accept()
        elif ok:
            self._show_routes()
        else:
            self._show_setup(text)

    # ------------------------------------------------------------ ruter
    def _build_routes(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)
        who = QHBoxLayout()
        who.setContentsMargins(26, 0, 16, 0)
        who.setSpacing(6)
        self.lbl_who = label("", "body2")
        who.addWidget(self.lbl_who, 1)
        self.btn_reload = Button("Oppdater", Icon.REFRESH, "subtle", tip="Hent lista på nytt")
        self.btn_reload.clicked.connect(self._load)
        self.btn_forget = Button("Koble fra", kind="subtle", tip="Glem Strava-kontoen på denne PC-en")
        self.btn_forget.clicked.connect(self._forget)
        who.addWidget(self.btn_reload)
        who.addWidget(self.btn_forget)
        v.addLayout(who)
        tools = QHBoxLayout()
        tools.setContentsMargins(20, 0, 20, 0)
        tools.setSpacing(10)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Søk i rutene")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.textChanged.connect(lambda _: self._filter())
        self.seg_kind = Segmented([("Til fots", "foot"), ("Alle", "all")], "foot", height=32)
        self.seg_kind.setFixedWidth(170)
        self.seg_kind.setToolTip("Til fots: løp, terrengløp, gange og fottur")
        self.seg_kind.changed.connect(lambda _: self._filter())
        tools.addWidget(self.ed_search, 1)
        tools.addWidget(self.seg_kind)
        v.addLayout(tools)
        self.list = QListWidget()
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setStyleSheet("QListWidget { background: transparent; }")
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(Qt.WA_Hover)
        self.list.setItemDelegate(_RouteDelegate(self))
        self.list.itemDoubleClicked.connect(lambda _: self._fetch())
        self.list.itemSelectionChanged.connect(self._update_buttons)
        v.addWidget(self.list, 1)
        foot = QFrame()
        foot.setStyleSheet(f"QFrame {{ background: #171a21; border-top: 1px solid {T.STROKE};"
                           " border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }"
                           " QLabel { background: transparent; border: 0; }")
        row = QHBoxLayout(foot)
        row.setContentsMargins(26, 14, 26, 14)
        row.setSpacing(10)
        self.spin = Spinner()
        self.lbl_status = label("", "label", wrap=True)
        row.addWidget(self.spin)
        row.addWidget(self.lbl_status, 1)
        self.btn_fetch = Button("Hent rute", Icon.DOWNLOAD, "accent", height=36)
        self.btn_fetch.setMinimumWidth(150)
        self.btn_fetch.clicked.connect(self._fetch)
        row.addWidget(self.btn_fetch)
        v.addWidget(foot)
        return w

    def _show_routes(self) -> None:
        acc = self.client.account
        self.lbl_who.setText(f"Koblet til som {acc.athlete_name}" if acc.athlete_name else "Koblet til Strava")
        self.stack.setCurrentIndex(self.ROUTES)
        self.ed_search.setFocus()
        if self.client.cached is None:
            self._load()
        else:
            self._loaded(self.client.cached, "")

    def _busy(self, text: str) -> None:
        self.busy = bool(text)
        (self.spin.start if text else self.spin.stop)()
        self.lbl_status.setStyleSheet("")
        self.lbl_status.setText(text)
        self._update_buttons()

    def _error(self, text: str) -> None:
        self._busy("")
        self.lbl_status.setStyleSheet(f"color: {T.RED};")
        self.lbl_status.setText(text)

    def _update_buttons(self) -> None:
        busy = self.busy
        self.btn_fetch.setEnabled(not busy and self.list.currentRow() >= 0 and bool(self.list.selectedItems()))
        self.btn_reload.setEnabled(not busy)

    def _load(self) -> None:
        self._busy("Henter rutene dine …")
        self.client.routes(self._loaded)

    def _loaded(self, routes, error: str) -> None:
        if routes is None:
            if not self.client.account.connected:      # tilgangen er trukket tilbake: tilbake til oppsettet
                self._busy("")
                self._show_setup(error)
            else:
                self._error(error)
            return
        self.all = routes
        self._busy("")
        if not any(r.on_foot for r in routes) and routes:
            self.seg_kind.set_value("all")
        self._filter()

    def _filter(self) -> None:
        words = self.ed_search.text().lower().split()
        foot = self.seg_kind.value() == "foot"
        self.shown = [r for r in self.all
                      if (r.on_foot or not foot) and all(wd in r.name.lower() for wd in words)]
        self.list.clear()
        for _ in self.shown:
            self.list.addItem(QListWidgetItem())
        if self.shown:
            self.list.setCurrentRow(0)
        if self.busy:
            return
        self.lbl_status.setStyleSheet("")
        if not self.all:
            text = "Fant ingen ruter på Strava-kontoen. Lag ei i ruteplanleggeren på strava.com."
            if not self.client.account.sees_private:
                text = "Fant ingen åpne ruter. Private ruter vises bare hvis du ga MillRunner lov til å se dem da du koblet til."
        elif not self.shown:
            text = "Ingen ruter passer til søket."
        else:
            text = f"{len(self.shown)} ruter" if len(self.shown) != 1 else "1 rute"
        self.lbl_status.setText(text)
        self._update_buttons()

    def _fetch(self) -> None:
        row = self.list.currentRow()
        if self.busy or not 0 <= row < len(self.shown):
            return
        info = self.shown[row]
        self._busy(f"Henter «{info.name}» …")

        def got(data, error: str) -> None:
            if data is None:
                if not self.client.account.connected:
                    self._busy("")
                    self._show_setup(error)
                else:
                    self._error(error)
                return
            self.picked = (info, data)
            self.accept()

        self.client.gpx(info.id, got)

    def _forget(self) -> None:
        self.client.disconnect_account()
        self.all, self.shown = [], []
        self.list.clear()
        self._busy("")
        self._show_setup("")

    # ------------------------------------------------------------ vindu
    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.stack.currentIndex() == self.SETUP:
                if not self.waiting:
                    self._connect()
            else:
                self._fetch()
        elif e.key() in (Qt.Key_Up, Qt.Key_Down) and self.stack.currentIndex() == self.ROUTES and self.shown:
            step = 1 if e.key() == Qt.Key_Down else -1      # pil i søkefeltet blar i lista
            self.list.setCurrentRow(max(0, min(len(self.shown) - 1, self.list.currentRow() + step)))
        else:
            super().keyPressEvent(e)

    def done(self, result: int) -> None:
        self.client.cancel()     # ingenting skal svare til en lukket dialog
        super().done(result)


def strava_file(folder: str, info: S.RouteInfo) -> str:
    return os.path.join(folder, f"strava-{info.id}.gpx")
