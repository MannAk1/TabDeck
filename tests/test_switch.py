import http.client
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devices  # noqa: E402
import peers  # noqa: E402
import tabdeck  # noqa: E402

TOKEN = "A" * 24
A_ID = "1" * 32          # questo PC (il server vero)
B_ID = "e" * 32          # l'altro PC simulato
C_ID = "c" * 32
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 Safari/604.1"
REF = "ab" * 16
GLOBALS = ("ME", "PEERS", "PAIR", "TICKETS", "DEVICES", "PEER_HTTP")


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class SwitchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = (tabdeck.PORT, tabdeck.TOKEN_FILE, tabdeck.SERVER)
        tabdeck.PORT = _free_port()
        tabdeck.TOKEN_FILE = os.path.join(tempfile.mkdtemp(), "token.txt")
        cls.srv, _ = tabdeck.start_server("127.0.0.1", TOKEN)

    @classmethod
    def tearDownClass(cls):
        tabdeck.stop_server(cls.srv)
        tabdeck.PORT, tabdeck.TOKEN_FILE, tabdeck.SERVER = cls.old

    def setUp(self):
        self.saved = {g: getattr(tabdeck, g) for g in GLOBALS}
        self.saved_unlinked = set(tabdeck.PEER_UNLINKED)
        self.d = d = tempfile.mkdtemp()
        self.clock = [time.time()]
        tabdeck.ME = {"id": A_ID, "name": "Desktop"}
        tabdeck.PEERS = peers.PeerStore(os.path.join(d, "peers.json"), now=lambda: self.clock[0])
        tabdeck.PAIR = peers.Pairing(tabdeck.PEERS, A_ID, "Desktop", port=tabdeck.PORT)
        tabdeck.TICKETS = peers.Tickets()
        tabdeck.DEVICES = self.store = devices.DeviceStore(os.path.join(d, "devices.json"), fresh_install=True)
        self.calls = []

    def tearDown(self):
        for g, v in self.saved.items():
            setattr(tabdeck, g, v)
        tabdeck.PEER_UNLINKED.clear()
        tabdeck.PEER_UNLINKED.update(self.saved_unlinked)

    # --- aiuti ---
    def link(self, peer_id=B_ID, name="Laptop", ip="127.0.0.1", port=9999):
        key = os.urandom(32)
        tabdeck.PEERS.add(peer_id, name, ip, port, key)
        return key

    def fake_peer(self, reply):
        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            self.calls.append({"ip": ip, "port": port, "method": method, "path": path, "body": body,
                               "key": key, "peer_id": peer_id})
            return reply
        tabdeck.PEER_HTTP = fake

    def req(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", tabdeck.PORT, timeout=10)
        h = {"Host": "127.0.0.1:%d" % tabdeck.PORT, "User-Agent": UA}
        if body is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read().decode("utf-8", "replace")
        cookies = r.msg.get_all("Set-Cookie") or []
        self.last_headers = r.msg
        c.close()
        return r.status, data, cookies

    def switch(self, dev, to=B_ID, tab="hd2", local='{"fs":"off","zz":"1"}'):
        body = "to=%s&tab=%s&local=%s" % (to, tab, quote(local))
        return self.req("POST", "/switch", {"X-Token": TOKEN, "X-Device": dev}, body)

    def approved_dev(self):
        _st, dev = self.store.admit(None, "127.0.0.1", UA, "iPhone")
        return dev

    def b_ticket(self, key, ref=REF):
        """Il PC B (simulato) chiede a questo PC un biglietto per un suo dispositivo (rotta firmata vera)."""
        body = {"ref": ref, "name": "iPhone di Yuri", "ua": UA, "ip": "127.0.0.1", "tab": "hd2",
                "local": {"fs": "off"}}
        r = tabdeck.peer_http("127.0.0.1", tabdeck.PORT, "POST", "/peer/ticket", body, key, A_ID, me_id=B_ID)
        return r["url"].split("tk=")[1]

    @staticmethod
    def cookie(cookies, name):
        for c in cookies:
            m = re.match(r"%s=([^;]+)" % name, c)
            if m:
                return m.group(1)
        return None

    @staticmethod
    def js_global(page, name):
        m = re.search(r"\b%s = (.*?)[,;]\s*(?:PCNAME|LOCALIN|\n|\r)" % name, page)
        return json.loads(m.group(1))

    # --- /switch ---
    def test_switch_returns_ticket_url(self):
        key = self.link()
        dev = self.approved_dev()
        url = "http://127.0.0.1:9999/?tk=" + "cd" * 16
        self.fake_peer({"url": url})
        st, data, _c = self.switch(dev)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data), {"url": url})
        call = self.calls[0]
        self.assertEqual((call["method"], call["path"], call["peer_id"], call["key"]),
                         ("POST", "/peer/ticket", B_ID, key))
        self.assertEqual(call["body"]["ref"], peers.dev_tag(key, dev))
        self.assertEqual(call["body"]["local"], {"fs": "off"})
        self.assertEqual(call["body"]["tab"], "hd2")
        self.assertNotIn(dev, json.dumps(call["body"]))      # l'ID non esce mai

    def test_switch_ref_for_device_from_that_peer(self):
        key = self.link()
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        self.fake_peer({"url": "http://127.0.0.1:9999/?tk=" + "cd" * 16})
        self.assertEqual(self.switch(dev)[0], 200)
        self.assertEqual(self.calls[0]["body"]["ref"], REF)
        self.assertNotEqual(REF, peers.dev_tag(key, dev))

    def test_switch_rejects_foreign_url(self):
        self.link()
        dev = self.approved_dev()
        for bad in ("http://8.8.8.8:9999/?tk=" + "cd" * 16, "javascript:alert(1)//127.0.0.1:9999/?tk=",
                    "http://127.0.0.1:9999/?tk=" + "cd" * 16 + "&x=1", 5):
            self.fake_peer({"url": bad})
            st, data, _c = self.switch(dev)
            self.assertEqual((st, json.loads(data)), (200, {"err": "down", "name": "Laptop"}))

    def test_switch_peer_down_message(self):
        self.link()
        dev = self.approved_dev()
        for reply in (None, {"unlinked": True}):
            self.fake_peer(reply)
            st, data, _c = self.switch(dev)
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(data), {"err": "down", "name": "Laptop"})

    def test_switch_unknown_peer_403(self):
        self.link()
        dev = self.approved_dev()
        self.fake_peer({"url": "http://127.0.0.1:9999/?tk=" + "cd" * 16})
        self.assertEqual(self.switch(dev, to=C_ID)[0], 403)
        self.assertEqual(self.switch(dev, to="nope")[0], 403)
        self.assertEqual(self.switch(dev, to=A_ID)[0], 403)
        # dispositivo non approvato (in attesa) o senza ID
        self.assertEqual(self.switch(devices.new_id())[0], 403)
        st, _d, _c = self.req("POST", "/switch", {"X-Token": TOKEN}, "to=" + B_ID)
        self.assertEqual(st, 403)
        self.assertEqual(self.calls, [])

    def test_switch_bad_fields_400(self):
        self.link()
        dev = self.approved_dev()
        self.fake_peer({"url": "http://127.0.0.1:9999/?tk=" + "cd" * 16})
        self.assertEqual(self.switch(dev, local="[1,2")[0], 400)
        self.assertEqual(self.switch(dev, tab="evil")[0], 400)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.switch(dev, tab="", local="")[0], 200)
        self.assertEqual((self.calls[0]["body"]["tab"], self.calls[0]["body"]["local"]), (None, {}))

    # --- /?tk= ---
    def test_tk_sets_cookie_with_local_id(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", devices.ua_name(UA), "hd2", {"fs": "off"})
        st, page, cookies = self.req("GET", "/?h=1&tk=" + tk)
        self.assertEqual(st, 200)
        self.assertEqual(self.cookie(cookies, "tdd"), dev)
        self.assertEqual(self.cookie(cookies, "td"), TOKEN)
        self.assertEqual(self.js_global(page, "LOCALIN"), {"fs": "off", "tab": "hd2"})

    def test_localin_drops_unknown_keys(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", devices.ua_name(UA), "zz",
                                   {"fs": "off", "zz": "x", "kb": "<b>", "mb": "left"})
        st, page, _c = self.req("GET", "/?h=1&tk=" + tk)
        self.assertEqual(st, 200)
        self.assertEqual(self.js_global(page, "LOCALIN"), {"fs": "off", "mb": "left"})

    def test_tk_reuse_or_other_ip_gets_recover_page(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        fam = devices.ua_name(UA)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", fam, None, {})
        self.assertEqual(self.req("GET", "/?h=1&tk=" + tk)[0], 200)
        for t in (tk,                                                          # gia' usato
                  tabdeck.TICKETS.issue(dev, "127.0.0.2", fam, None, {}),      # altro IP
                  tabdeck.TICKETS.issue(dev, "127.0.0.1", "iPad", None, {}),   # altra famiglia
                  "zz", "../x"):
            st, page, cookies = self.req("GET", "/?h=1&tk=" + t)
            self.assertEqual(st, 403)
            self.assertIn("localStorage", page)                               # recover.html
            self.assertIsNone(self.cookie(cookies, "tdd"))

    def test_tk_sends_one_response(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", devices.ua_name(UA), None, {})
        s = socket.create_connection(("127.0.0.1", tabdeck.PORT), timeout=5)
        try:
            s.sendall(("GET /?tk=%s&h=1 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUser-Agent: %s\r\n\r\n"
                       % (tk, tabdeck.PORT, UA)).encode())
            data = b""
            while b"\r\n\r\n" not in data:
                data += s.recv(65536)
            head, body = data.split(b"\r\n\r\n", 1)
            n = int(re.search(rb"Content-Length: (\d+)", head).group(1))
            while len(body) < n:
                body += s.recv(65536)
            self.assertTrue(head.startswith(b"HTTP/1.1 200"))
            self.assertEqual(body[n:], b"")
            s.settimeout(0.5)
            with self.assertRaises(socket.timeout):     # keep-alive: nessuna seconda risposta (403) dietro la pagina
                s.recv(1)
        finally:
            s.close()

    # --- rimbalzo: il primo passaggio arriva da un altro sito, senza i cookie SameSite=Strict ---
    def test_tk_first_hit_bounces_without_consuming(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", devices.ua_name(UA), "hd2", {"fs": "off"})
        st, page, cookies = self.req("GET", "/?tk=" + tk)
        self.assertEqual(st, 200)
        self.assertIn('location.replace("/?tk=%s&h=1"' % tk, page)
        self.assertIn('localStorage.getItem("tdd")', page)
        self.assertNotIn(TOKEN, page)
        self.assertNotIn("Desktop", page)
        self.assertNotIn(dev, page)
        self.assertEqual(cookies, [])
        st, page, cookies = self.req("GET", "/?tk=%s&h=1" % tk)       # il biglietto vale ancora
        self.assertEqual((st, self.cookie(cookies, "tdd")), (200, dev))

    def test_tk_with_trailing_newline_rejected(self):
        """M6: '$' would accept a trailing newline (and put it into the bounce script)."""
        for tk in ("ab" * 16 + "%0A", "ab" * 16 + "%0D%0A"):
            st, page, _c = self.req("GET", "/?tk=" + tk)
            self.assertEqual(st, 403, tk)
            self.assertNotIn("&h=1", page)                  # not the bounce page
        nl = "\n"
        self.assertIsNone(tabdeck._TK_RE.match("ab" * 16 + nl))
        self.assertIsNone(tabdeck._SIG_RE.match("ab" * 32 + nl))
        self.assertIsNone(tabdeck._TS_RE.match("1700000000" + nl))
        self.assertFalse(devices.valid_id("ab" * 16 + nl))
        self.assertFalse(peers.valid_id("ab" * 16 + nl))
        self.assertTrue(devices.valid_id("ab" * 16) and peers.valid_id("ab" * 16))

    def test_bounce_with_invalid_tk_gets_recover_page(self):
        for t in ("zz", "%3C/script%3E", "CD" * 16, "cd" * 16 + "0"):
            st, page, _c = self.req("GET", "/?tk=" + t)
            self.assertEqual(st, 403, t)
            self.assertNotIn("h=1", page)

    def test_h1_with_saved_home_id_merges(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        home = self.approved_dev()
        tk = self.b_ticket(key)
        minted = self.store.find_via(B_ID, REF)
        st, _p, cookies = self.req("GET", "/?tk=%s&h=1&d=%s" % (tk, home))     # nessun cookie, ID da localStorage
        self.assertEqual((st, self.cookie(cookies, "tdd")), (200, home))
        self.assertFalse(self.store.is_approved(minted))
        self.assertEqual(self.store.find_via(B_ID, REF), home)
        self.assertEqual([d["id"] for d in self.store.approved()], [home])

    def test_h1_with_unapproved_or_invalid_saved_id_no_merge(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        for saved in (devices.new_id(), "zz", "<b>"):
            tk = self.b_ticket(key)
            minted = self.store.find_via(B_ID, REF)
            st, _p, cookies = self.req("GET", "/?tk=%s&h=1&d=%s" % (tk, quote(saved)))
            self.assertEqual((st, self.cookie(cookies, "tdd")), (200, minted), saved)
            self.assertTrue(self.store.is_approved(minted))
            self.assertFalse(self.store.is_approved(saved))
            self.assertEqual(self.store.approved()[0]["aliases"], {})

    def test_h1_replay_fails(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", devices.ua_name(UA), None, {})
        self.assertEqual(self.req("GET", "/?tk=%s&h=1" % tk)[0], 200)
        st, page, cookies = self.req("GET", "/?tk=%s&h=1" % tk)
        self.assertEqual(st, 403)
        self.assertIn("localStorage", page)
        self.assertIsNone(self.cookie(cookies, "tdd"))

    def test_log_masks_saved_device_id(self):
        self.assertEqual(tabdeck._LOG_TOKEN_RE.sub(r"\1***", "GET /?tk=abc&h=1&d=def HTTP/1.1"),
                         "GET /?tk=***&h=1&d=*** HTTP/1.1")

    def test_arrival_wait_page_has_no_token(self):
        key = self.link()
        st, page, _c = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        self.assertIn('class="pending"', page)
        self.assertNotIn(TOKEN, page)

    # --- Ruling 9: senza fiducia resta in attesa anche con l'approvazione spenta ---
    def test_require_off_trust_off_stays_pending(self):
        self.store.set_require(False)
        key = self.link()
        st, page, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        pend = self.cookie(cookies, "tdd")
        self.assertEqual(st, 200)
        self.assertIn('class="pending"', page)
        # anche chi ha il token resta in attesa
        st, data, _c = self.req("GET", "/devstate", {"X-Token": TOKEN, "X-Device": pend})
        self.assertEqual(json.loads(data)["state"], "pending")
        st, page, _c = self.req("GET", "/", {"X-Token": TOKEN, "X-Device": pend})
        self.assertIn('class="pending"', page)
        self.assertFalse(self.store.is_approved(pend))
        self.assertTrue(self.store.approve(pend))
        st, data, _c = self.req("GET", "/devstate", {"Cookie": "tdd=" + pend})
        self.assertEqual(json.loads(data)["state"], "ok")
        st, page, _c = self.req("GET", "/", {"Cookie": "tdd=" + pend})
        self.assertEqual(st, 200)
        self.assertNotIn('class="pending"', page)
        self.assertEqual(self.store.find_via(B_ID, REF), pend)

    def test_trust_off_wait_page_devstate_without_token(self):
        """I3: the arrival wait page has no token; /devstate answers for an id waiting from another PC."""
        key = self.link()
        st, page, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        pend = self.cookie(cookies, "tdd")
        code = self.store.pending()[0]["code"]
        st, data, _c = self.req("GET", "/devstate", {"Cookie": "tdd=" + pend})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data), {"state": "pending", "code": code})
        self.assertNotIn(TOKEN, data)
        st, data, _c = self.req("GET", "/devstate", {"X-Device": pend})          # localStorage id works too
        self.assertEqual(json.loads(data)["state"], "pending")
        # the request expires: a new one with a new code (same id, still not approved)
        real = self.store.now
        self.store.now = lambda: real() + devices.PENDING_TTL + 5
        st, data, _c = self.req("GET", "/devstate", {"Cookie": "tdd=" + pend})
        s = json.loads(data)
        self.assertEqual(s["state"], "pending")
        self.assertEqual([p["id"] for p in self.store.pending()], [pend])
        self.assertEqual(s["code"], self.store.pending()[0]["code"])
        self.assertFalse(self.store.is_approved(pend))
        # refused: shown as refused, no code
        self.store.refuse(pend)
        st, data, _c = self.req("GET", "/devstate", {"Cookie": "tdd=" + pend})
        self.assertEqual((st, json.loads(data)), (200, {"state": "refused", "code": None}))

    def test_devstate_without_token_unknown_id_still_403(self):
        for h in ({}, {"Cookie": "tdd=" + devices.new_id()}, {"X-Device": "ab" * 15}):
            self.assertEqual(self.req("GET", "/devstate", h)[0], 403, h)
        _st, local = self.store.access(None, "127.0.0.9", UA)          # local pending device: token still needed
        self.assertEqual(self.req("GET", "/devstate", {"Cookie": "tdd=" + local})[0], 403)

    def test_tk_failed_but_approved_cookie_gets_page(self):
        dev = self.approved_dev()
        st, _p, _c = self.req("GET", "/?h=1&tk=" + "cd" * 16, {"Cookie": "tdd=" + dev})
        self.assertEqual(st, 200)

    def test_trust_off_tk_lands_on_wait_page(self):
        key = self.link()
        tk = self.b_ticket(key)
        pend = self.store.pending()
        st, page, cookies = self.req("GET", "/?h=1&tk=" + tk)
        self.assertEqual(st, 200)
        self.assertIn(pend[0]["code"], page)
        self.assertIn('class="pending"', page)
        self.assertEqual(self.cookie(cookies, "tdd"), pend[0]["id"])
        self.assertFalse(self.store.is_approved(pend[0]["id"]))

    def test_removed_device_readmitted_with_trust_on(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        first = self.cookie(cookies, "tdd")
        self.assertEqual(st, 200)
        self.store.remove(first)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        again = self.cookie(cookies, "tdd")
        self.assertEqual(st, 200)
        self.assertTrue(self.store.is_approved(again))
        self.assertEqual(self.store.find_via(B_ID, REF), again)

    def test_removed_device_pending_with_trust_off(self):
        key = self.link()
        self.b_ticket(key)
        self.store.approve(self.store.pending()[0]["id"])
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        dev = self.cookie(cookies, "tdd")
        self.assertEqual(st, 200)
        self.store.remove(dev)
        st, page, cookies = self.req("GET", "/?h=1&tk=" + self.b_ticket(key))
        self.assertEqual(st, 200)
        self.assertIn('class="pending"', page)
        self.assertFalse(self.store.is_approved(self.cookie(cookies, "tdd")))

    # --- Ruling 7: ritorno a casa ---
    def test_return_home_merges_alias_trust_on(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        home = self.approved_dev()
        tk = self.b_ticket(key)
        minted = self.store.find_via(B_ID, REF)
        self.assertNotEqual(minted, home)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + tk, {"Cookie": "tdd=" + home})
        self.assertEqual(st, 200)
        self.assertEqual(self.cookie(cookies, "tdd"), home)
        self.assertFalse(self.store.is_approved(minted))           # la voce nuova se ne va
        self.assertEqual(self.store.find_via(B_ID, REF), home)
        # il passaggio dopo arriva direttamente come home, che resta un dispositivo locale
        tk = self.b_ticket(key)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + tk)
        self.assertEqual(self.cookie(cookies, "tdd"), home)
        row = next(d for d in self.store.approved() if d["id"] == home)
        self.assertEqual((row["via"], row["name"]), (None, "iPhone"))
        self.assertEqual(len(self.store.approved()), 1)

    def test_return_home_drops_pending_trust_off(self):
        key = self.link()
        home = self.approved_dev()
        tk = self.b_ticket(key)
        self.assertEqual(len(self.store.pending()), 1)
        st, page, cookies = self.req("GET", "/?h=1&tk=" + tk, {"X-Device": home})
        self.assertEqual(st, 200)
        self.assertNotIn('class="pending"', page)
        self.assertEqual(self.cookie(cookies, "tdd"), home)
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(self.store.find_via(B_ID, REF), home)

    def test_return_home_existing_via_row_kept(self):
        key = self.link()
        old = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)   # gia' visto prima: non e' nuovo
        home = self.approved_dev()
        tk = self.b_ticket(key)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + tk, {"Cookie": "tdd=" + home})
        self.assertEqual((st, self.cookie(cookies, "tdd")), (200, home))
        self.assertTrue(self.store.is_approved(old))

    def test_no_alias_when_local_not_approved(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        stranger = devices.new_id()
        tk = self.b_ticket(key)
        minted = self.store.find_via(B_ID, REF)
        st, _p, cookies = self.req("GET", "/?h=1&tk=" + tk, {"Cookie": "tdd=" + stranger})
        self.assertEqual(st, 200)
        self.assertEqual(self.cookie(cookies, "tdd"), minted)
        self.assertTrue(self.store.is_approved(minted))
        self.assertFalse(self.store.is_approved(stranger))

    def test_switch_back_uses_alias_ref(self):
        key = self.link()
        home = self.approved_dev()
        self.store.add_alias(home, B_ID, REF)
        self.fake_peer({"url": "http://127.0.0.1:9999/?tk=" + "cd" * 16})
        self.assertEqual(self.switch(home)[0], 200)
        self.assertEqual(self.calls[0]["body"]["ref"], REF)

    # --- pagina ---
    def test_page_has_pcs_and_pcname(self):
        self.link()
        self.link(C_ID, "Vecchio", port=9998)
        self.link("d" * 32, "Muto", port=9997)
        tabdeck.PEERS.seen(B_ID, "Laptop", "127.0.0.1", 9999, "1.7.0")
        tabdeck.PEERS.seen("d" * 32, "Muto", "127.0.0.1", 9997, "1.7.0")
        tabdeck.PEER_UNLINKED.add("d" * 32)
        self.clock[0] -= tabdeck.PEER_ON_S + 1
        tabdeck.PEERS.seen(C_ID, "Vecchio", "127.0.0.1", 9998, "1.7.0")     # visto oltre PEER_ON_S fa
        self.clock[0] += tabdeck.PEER_ON_S + 1
        dev = self.approved_dev()
        st, page, _c = self.req("GET", "/", {"X-Token": TOKEN, "X-Device": dev})
        self.assertEqual(st, 200)
        self.assertEqual(self.js_global(page, "PCS"), [
            {"id": A_ID, "name": "Desktop", "me": True, "on": True},
            {"id": B_ID, "name": "Laptop", "on": True},
            {"id": C_ID, "name": "Vecchio", "on": False},
            {"id": "d" * 32, "name": "Muto", "on": False}])
        self.assertEqual(self.js_global(page, "PCNAME"), "Desktop")
        self.assertIsNone(self.js_global(page, "LOCALIN"))

    def test_state_carries_the_same_pcs_as_the_page(self):
        # la pagina non si ricarica mai: l'elenco dei PC arriva anche nel poll di /state
        self.link()
        self.link(C_ID, "Vecchio", port=9998)
        tabdeck.PEERS.seen(B_ID, "Laptop", "127.0.0.1", 9999, "1.7.0")
        dev = self.approved_dev()
        hdr = {"X-Token": TOKEN, "X-Device": dev}
        st, body, _c = self.req("GET", "/state", hdr)
        self.assertEqual(st, 200)
        pcs = json.loads(body)["pcs"]
        self.assertEqual(pcs, [{"id": A_ID, "name": "Desktop", "me": True, "on": True},
                               {"id": B_ID, "name": "Laptop", "on": True},
                               {"id": C_ID, "name": "Vecchio", "on": False}])
        page = self.req("GET", "/", hdr)[1]
        self.assertEqual(pcs, self.js_global(page, "PCS"))
        for p in pcs:                                   # niente indirizzi ne' chiavi
            self.assertLessEqual(set(p), {"id", "name", "me", "on"})
        # un PC visto poi: compare acceso al poll successivo, senza ricaricare
        tabdeck.PEERS.seen(C_ID, "Vecchio", "127.0.0.1", 9998, "1.7.0")
        self.assertTrue(json.loads(self.req("GET", "/state", hdr)[1])["pcs"][2]["on"])

    def test_state_pcs_empty_without_peers(self):
        dev = self.approved_dev()
        tabdeck.ME = tabdeck.PEERS = None
        self.assertEqual(json.loads(self.req("GET", "/state", {"X-Token": TOKEN, "X-Device": dev})[1])["pcs"], [])

    def test_peer_on_window_covers_hidden_discovery(self):
        # con la finestra nascosta la ricerca gira ogni 60-63 s: un PC acceso non deve risultare spento tra due sondaggi
        self.assertEqual(tabdeck.PEER_ON_S, 150)

    def test_page_json_escapes_script_close(self):
        self.link(name="</script><b>&")
        tabdeck.ME = {"id": A_ID, "name": "__TOKEN__<!--"}
        page = tabdeck.render_page(TOKEN, "")
        self.assertNotIn("</script><b>", page)
        self.assertIn("\\u003c/script\\u003e\\u003cb\\u003e\\u0026", page)       # U+2028: tolto da safe_name
        self.assertIn('PCNAME = "__TOKEN__\\u003c!--"', page)      # nessun segnaposto riempito dentro i nomi
        self.assertEqual(tabdeck.js_json({"a": "<>&\u2028\u2029"}), '{"a": "\\u003c\\u003e\\u0026\\u2028\\u2029"}')

    def test_page_without_peers(self):
        tabdeck.ME = tabdeck.PEERS = None
        page = tabdeck.render_page(TOKEN, "")
        self.assertIn("PCS = [], PCNAME = \"\", LOCALIN = null;", page)

    # --- Addendum A: arrivo dentro l'iframe del PC di casa (?e=1) ---
    ORIGIN = "http://127.0.0.1:9999"

    def assert_framed(self, cookies, origin=ORIGIN):
        self.assertEqual(self.last_headers.get("Content-Security-Policy"), "frame-ancestors " + origin)
        self.assertIsNone(self.last_headers.get("X-Frame-Options"))
        self.assertEqual(cookies, [])

    def assert_deny(self):
        self.assertEqual(self.last_headers.get("X-Frame-Options"), "DENY")
        self.assertNotIn("frame-ancestors", self.last_headers.get("Content-Security-Policy") or "")

    def test_embed_arrival_no_bounce_no_cookie_frame_ancestors(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        tk = self.b_ticket(key)
        st, page, cookies = self.req("GET", "/?tk=%s&e=1" % tk)
        self.assertEqual(st, 200)
        self.assertNotIn("&h=1", page)                                    # niente rimbalzo
        self.assert_framed(cookies)
        dev = self.store.find_via(B_ID, REF)
        self.assertTrue(self.store.is_approved(dev))
        self.assertEqual(self.js_global(page, "EMBED"), self.ORIGIN)
        self.assertEqual(json.loads(re.search(r"\bLOCAL_OK = (\{.*?\});", page).group(1)),
                         {k: list(v) for k, v in tabdeck.LOCAL_OK.items()})
        self.assertIn('var DEVICE = "%s"' % dev, page)                    # il frame si autentica con le intestazioni
        self.assertIn('var TOKEN = "%s"' % TOKEN, page)
        self.assertEqual(self.js_global(page, "LOCALIN"), {"fs": "off", "tab": "hd2"})

    def test_embed_arrival_pending_wait_page_framed(self):
        key = self.link()                                                  # fiducia spenta
        tk = self.b_ticket(key)
        pend = self.store.pending()[0]
        st, page, cookies = self.req("GET", "/?tk=%s&e=1" % tk)
        self.assertEqual(st, 200)
        self.assert_framed(cookies)
        self.assertIn('class="pending"', page)
        self.assertIn(pend["code"], page)
        self.assertIn('DEVICE = "%s"' % pend["id"], page)
        self.assertIn('EMBED = "%s"' % self.ORIGIN, page)
        self.assertIn("reloadPage()", page)
        self.assertNotIn("location.reload(); return;", page)
        self.assertNotIn(TOKEN, page)
        self.assertFalse(self.store.is_approved(pend["id"]))
        # il frame chiede lo stato con X-Device (niente cookie)
        st, data, _c = self.req("GET", "/devstate", {"X-Device": pend["id"]})
        self.assertEqual(json.loads(data), {"state": "pending", "code": pend["code"]})

    def test_plain_wait_page_not_embedded(self):
        page = tabdeck.render_wait(TOKEN, "pending", "1234")
        self.assertIn('EMBED = "", DEVICE = ""', page)
        self.assertIn('if (EMBED) { parent.postMessage({td: "reload"}, EMBED); }', page)
        page = tabdeck.render_wait("", "pending", "1234", embed="http://1.2.3.4:5", device="</script>")
        self.assertIn('DEVICE = "\\u003c/script\\u003e"', page)

    def test_embed_ticket_from_unlinked_peer_rejected(self):
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        fam = devices.ua_name(UA)
        for peer in (C_ID, None, "zz"):                                    # mai collegato / biglietto vecchio
            tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", fam, None, {}, peer=peer)
            st, page, cookies = self.req("GET", "/?tk=%s&e=1" % tk)
            self.assertEqual(st, 403, peer)
            self.assertIn("localStorage", page)                           # recover.html
            self.assert_deny()
            self.assertIsNone(self.cookie(cookies, "tdd"))
        tk = tabdeck.TICKETS.issue(dev, "127.0.0.1", fam, None, {}, peer=None)
        self.assertEqual(self.req("GET", "/?h=1&tk=" + tk)[0], 200)        # senza e=1 vale ancora

    def test_non_embed_responses_keep_xfo_deny(self):
        dev = self.approved_dev()
        self.req("GET", "/", {"X-Token": TOKEN, "X-Device": dev})
        self.assert_deny()
        page = tabdeck.render_page(TOKEN, dev)
        self.assertIn('var EMBED = "";', page)
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        tk = self.b_ticket(key)
        st, page, _c = self.req("GET", "/?tk=" + tk)                       # rimbalzo
        self.assertIn('location.replace("/?tk=%s&h=1"' % tk, page)
        self.assert_deny()
        st, page, cookies = self.req("GET", "/?tk=%s&h=1" % tk)
        self.assertEqual(st, 200)
        self.assert_deny()
        self.assertIsNotNone(self.cookie(cookies, "td"))
        self.assertEqual(self.js_global(page, "EMBED"), "")

    def test_embed_origin_from_peer_store_not_url(self):
        key = self.link(ip="127.0.0.1", port=8123)
        tabdeck.PEERS.set_trust(B_ID, True)
        tk = self.b_ticket(key)
        st, page, cookies = self.req("GET", "/?tk=%s&e=1&o=http://evil.example&origin=http://evil.example"
                                     "&frame=http://evil.example&h=1" % tk)
        self.assertEqual(st, 200)
        self.assert_framed(cookies, "http://127.0.0.1:8123")
        self.assertEqual(self.js_global(page, "EMBED"), "http://127.0.0.1:8123")
        self.assertNotIn("evil", page)

    def test_embed_ticket_single_use(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        tk = self.b_ticket(key)
        self.assertEqual(self.req("GET", "/?tk=%s&e=1" % tk)[0], 200)
        st, page, cookies = self.req("GET", "/?tk=%s&e=1" % tk)
        self.assertEqual(st, 403)
        self.assertIn("localStorage", page)
        self.assert_deny()

    def test_icon_svg_public(self):
        st, data, _c = self.req("GET", "/icon/b_dog.svg")                  # niente token, niente dispositivo
        self.assertEqual(st, 200)
        self.assertIn("<svg", data)
        self.assertEqual(self.last_headers.get("Content-Type"), "image/svg+xml")
        for bad in ("/icon/nope.svg", "/icon/..%2Fx.svg", "/icon/B_DOG.svg", "/icon/a/b.svg"):
            self.assertEqual(self.req("GET", bad)[0], 404, bad)
        self.assertEqual(self.req("GET", "/windows")[0], 403)               # il resto vuole ancora il token

    def test_send_frame_appends_to_own_csp(self):
        sent = []
        h = tabdeck.Handler.__new__(tabdeck.Handler)
        h.send_response = lambda code: None
        h.send_header = lambda k, v: sent.append((k, v))
        h.end_headers = lambda: None
        h.wfile = io.BytesIO()
        h._send(200, "x", headers={"Content-Security-Policy": "default-src 'none'"}, frame=self.ORIGIN)
        self.assertIn(("Content-Security-Policy", "default-src 'none'; frame-ancestors " + self.ORIGIN), sent)
        self.assertNotIn("X-Frame-Options", [k for k, _v in sent])
        self.assertEqual([k for k, _v in sent].count("Content-Security-Policy"), 1)
        sent[:] = []
        h._send(200, "x")
        self.assertIn(("X-Frame-Options", "DENY"), sent)


class DeviceAliasTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "devices.json")
        self.store = devices.DeviceStore(self.path, fresh_install=True)
        _st, self.home = self.store.admit(None, "127.0.0.1", UA, "iPhone")

    def test_alias_attach_and_find_via(self):
        self.assertTrue(self.store.add_alias(self.home, B_ID, REF))
        self.assertEqual(self.store.find_via(B_ID, REF), self.home)
        self.assertIsNone(self.store.find_via(C_ID, REF))
        again = devices.DeviceStore(self.path, fresh_install=True)            # salvato sul disco
        self.assertEqual(again.find_via(B_ID, REF), self.home)

    def test_alias_needs_approved_and_valid(self):
        self.assertFalse(self.store.add_alias(devices.new_id(), B_ID, REF))
        self.assertFalse(self.store.add_alias(self.home, "x", REF))
        self.assertFalse(self.store.add_alias(self.home, B_ID, "x"))
        self.assertIsNone(self.store.find_via(B_ID, REF))

    def test_alias_does_not_survive_remove(self):
        self.store.add_alias(self.home, B_ID, REF)
        self.store.remove(self.home)
        self.assertIsNone(self.store.find_via(B_ID, REF))
        dev = self.store.admit_via("127.0.0.1", UA, "iPhone", B_ID, REF)
        self.assertNotEqual(dev, self.home)

    def test_alias_survives_readmit(self):
        self.store.add_alias(self.home, B_ID, REF)
        self.store.admit(self.home, "127.0.0.1", UA, "iPhone")
        self.assertEqual(self.store.find_via(B_ID, REF), self.home)
        self.assertEqual(self.store.admit_via("127.0.0.1", UA, "X", B_ID, REF), self.home)
        row = self.store.approved()[0]
        self.assertEqual((row["via"], row["name"]), (None, "iPhone"))

    def test_via_wait_survives_expiry_with_require_off(self):
        clock = [1000.0]
        store = devices.DeviceStore(self.path + "2", fresh_install=False, now=lambda: clock[0])
        dev = store.pend_via("127.0.0.9", UA, "iPhone", B_ID, REF)
        self.assertEqual(store.access(dev, "127.0.0.9", UA), ("pending", dev))
        clock[0] += devices.PENDING_TTL + 5                  # il codice scade
        self.assertEqual(store.pending(), [])
        self.assertEqual(store.access(dev, "127.0.0.9", UA), ("pending", dev))   # nuova richiesta, non approvato
        p = store.pending()
        self.assertEqual([(x["id"], x["via"], x["ref"]) for x in p], [(dev, B_ID, REF)])
        self.assertTrue(store.approve(dev))
        self.assertEqual(store.find_via(B_ID, REF), dev)
        self.assertEqual(store.access(dev, "127.0.0.9", UA), ("ok", dev))

    def test_readmit_via_keeps_name_and_added(self):
        """I4: re-admitting a known device from the peer keeps the owner's Rinomina name and 'added'."""
        clock = [1000.0]
        store = devices.DeviceStore(self.path + "4", fresh_install=True, now=lambda: clock[0])
        dev = store.admit_via("127.0.0.9", UA, "iPhone di Yuri", B_ID, REF)
        store.rename(dev, "Telefono")
        clock[0] += 50
        self.assertEqual(store.admit_via("127.0.0.7", UA + " x", "Nome dal peer", B_ID, REF), dev)
        row = [d for d in store.approved() if d["id"] == dev][0]
        self.assertEqual((row["name"], row["last"], row["ip"]), ("Telefono", 1050.0, "127.0.0.7"))
        self.assertEqual(store._dev[dev]["added"], 1000.0)
        self.assertEqual(store._dev[dev]["ua"], UA + " x")
        self.assertEqual((row["via"], row["ref"]), (B_ID, REF))
        self.assertEqual(len(store.approved()), 1)
        again = devices.DeviceStore(self.path + "4", fresh_install=True)
        self.assertEqual([d["name"] for d in again.approved()], ["Telefono"])

    def test_via_wait_refused_stays_out_with_require_off(self):
        store = devices.DeviceStore(self.path + "3", fresh_install=False)
        dev = store.pend_via("127.0.0.9", UA, "iPhone", B_ID, REF)
        store.refuse(dev)
        self.assertEqual(store.access(dev, "127.0.0.9", UA), ("refused", dev))
        self.assertFalse(store.is_approved(dev))

    def test_drop_pending(self):
        p = self.store.pend_via("127.0.0.9", UA, "iPhone", B_ID, REF)
        self.assertTrue(self.store.drop_pending(p))
        self.assertEqual(self.store.pending(), [])
        self.assertFalse(self.store.drop_pending(p))


class HardeningTest(unittest.TestCase):
    def setUp(self):
        self.old_server = tabdeck.SERVER
        tabdeck.SERVER = types.SimpleNamespace(server_address=("127.0.0.1", 0))   # 127.0.0.1 e' "la mia rete"

    def tearDown(self):
        tabdeck.SERVER = self.old_server

    def test_peer_http_overall_deadline(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        stop = threading.Event()

        def drip():
            while not stop.is_set():
                try:
                    c, _a = srv.accept()
                except OSError:
                    return
                try:
                    c.recv(65536)
                    c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n")
                    for _ in range(50):
                        if stop.is_set():
                            break
                        c.sendall(b" ")
                        time.sleep(0.1)
                except OSError:
                    pass
                finally:
                    c.close()
        th = threading.Thread(target=drip, daemon=True)
        th.start()
        try:
            t = time.monotonic()
            self.assertIsNone(tabdeck.peer_http("127.0.0.1", srv.getsockname()[1], "GET", "/hello", timeout=1.0))
            self.assertLess(time.monotonic() - t, 1.5)
        finally:
            stop.set()
            srv.close()

    def test_peer_http_overall_deadline_header_drip(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        stop = threading.Event()

        def drip():
            try:
                c, _a = srv.accept()
            except OSError:
                return
            try:
                c.recv(65536)
                c.sendall(b"HTTP/1.1 200 OK\r\n")
                for _ in range(50):
                    if stop.is_set():
                        break
                    c.sendall(b"X-A: b\r\n")
                    time.sleep(0.1)
            except OSError:
                pass
            finally:
                c.close()
        threading.Thread(target=drip, daemon=True).start()
        try:
            t = time.monotonic()
            self.assertIsNone(tabdeck.peer_http("127.0.0.1", srv.getsockname()[1], "GET", "/hello", timeout=1.0))
            self.assertLess(time.monotonic() - t, 1.5)
        finally:
            stop.set()
            srv.close()

    def test_peer_tick_thread_start_failure_resets_busy(self):
        old = (tabdeck.PAIR, tabdeck.PEERS, tabdeck.threading.Thread, dict(tabdeck._DISC))
        d = tempfile.mkdtemp()
        tabdeck.PEERS = peers.PeerStore(os.path.join(d, "p.json"))
        tabdeck.PAIR = peers.Pairing(tabdeck.PEERS, A_ID, "Desktop", port=1)

        class Boom:
            def __init__(self, *a, **k):
                pass

            def start(self):
                raise RuntimeError("can't start new thread")
        try:
            tabdeck._DISC.update(t=0, busy=False)
            tabdeck.threading.Thread = Boom
            with self.assertRaises(RuntimeError):
                tabdeck.peer_tick("172.20.10.2")
            self.assertFalse(tabdeck._DISC["busy"])
        finally:
            tabdeck.PAIR, tabdeck.PEERS, tabdeck.threading.Thread = old[:3]
            tabdeck._DISC.clear()
            tabdeck._DISC.update(old[3])


if __name__ == "__main__":
    unittest.main()
