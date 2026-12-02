import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devices  # noqa: E402
import peers  # noqa: E402
import tabdeck  # noqa: E402

TOKEN = "A" * 24
A_ID = "1" * 32          # questo PC (il server vero): ID minore -> aspetta (A)
B_ID = "e" * 32          # l'altro PC simulato: ID maggiore -> manda hello (B)
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 Safari/604.1"
GLOBALS = ("ME", "PEERS", "PAIR", "TICKETS", "DEVICES", "PEER_HTTP", "peer_ip_ok")


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class _Stub:
    """Finto altro PC: risponde 200 a tutto, con la firma della risposta assente, sbagliata o giusta."""

    def __init__(self, key, mode):
        self.key, self.mode = key, mode
        stub = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"name": "Laptop", "devices": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if stub.mode != "none":
                    ts = int(time.time())
                    sender = "f" * 32 if stub.mode == "wrongpeer" else B_ID
                    sig = peers.sign(stub.key, "RESP", self.path, ts, body, sender, A_ID)
                    if stub.mode == "bad":
                        sig = "0" * 64
                    self.send_header("X-Peer", sender)
                    self.send_header("X-Ts", str(ts))
                    self.send_header("X-Sig", sig)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class PeerRoutesTest(unittest.TestCase):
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
        d = tempfile.mkdtemp()
        tabdeck.ME = {"id": A_ID, "name": "Desktop"}
        tabdeck.PEERS = peers.PeerStore(os.path.join(d, "peers.json"))
        tabdeck.PAIR = peers.Pairing(tabdeck.PEERS, A_ID, "Desktop", port=tabdeck.PORT)
        tabdeck.TICKETS = peers.Tickets()
        tabdeck.DEVICES = devices.DeviceStore(os.path.join(d, "devices.json"), fresh_install=True)
        self.b_store = peers.PeerStore(os.path.join(d, "b_peers.json"))
        self.b_pair = peers.Pairing(self.b_store, B_ID, "Laptop", port=9999)
        self.stubs = []

    def tearDown(self):
        for s in self.stubs:
            s.close()
        for g, v in self.saved.items():
            setattr(tabdeck, g, v)

    # --- aiuti ---
    def link(self, ip="127.0.0.1", port=9999):
        key = os.urandom(32)
        tabdeck.PEERS.add(B_ID, "Laptop", ip, port, key)
        return key

    def b_call(self, method, path, body=None, key=None):
        """Richiesta del PC B (simulato) al server vero, firmata come B."""
        return tabdeck.peer_http("127.0.0.1", tabdeck.PORT, method, path, body, key, A_ID, me_id=B_ID)

    def raw(self, method, path, headers=None, body=b""):
        c = http.client.HTTPConnection("127.0.0.1", tabdeck.PORT, timeout=10)
        h = {"Host": "127.0.0.1:%d" % tabdeck.PORT}
        h.update(headers or {})
        c.request(method, path, body=body or None, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r.msg

    def signed_headers(self, key, method, path, body=b"", sender=B_ID):
        ts = int(time.time())
        return {"X-Peer": sender, "X-Ts": str(ts),
                "X-Sig": peers.sign(key, method, path, ts, body, sender, A_ID)}

    def stub(self, key, mode):
        s = _Stub(key, mode)
        self.stubs.append(s)
        return s

    # --- test ---
    def test_hello_public_fields_only(self):
        r = tabdeck.peer_http("127.0.0.1", tabdeck.PORT, "GET", "/hello")
        self.assertEqual(set(r), {"app", "id", "name", "ver", "proto"})
        self.assertEqual((r["app"], r["id"], r["name"], r["ver"], r["proto"]),
                         ("TabDeck", A_ID, "Desktop", tabdeck.VERSION, 1))

    def test_hello_without_open_window_refused(self):
        self.b_pair.open(A_ID, "127.0.0.1", tabdeck.PORT)
        st, _, _ = self.raw("POST", "/peer/hello", {"Content-Type": "application/json"},
                            json.dumps(self.b_pair.make_hello()).encode())
        self.assertEqual(st, 403)

    def test_pairing_over_http_both_approve(self):
        sent = []

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            sent.append((ip, port, path, peer_id))
            if path == "/peer/confirm" and self.b_pair.on_confirm(A_ID, body["mac"]):
                return {"ok": True}
            return None
        self.assertEqual(self.b_pair.open(A_ID, "127.0.0.1", tabdeck.PORT), "send")
        self.assertEqual(tabdeck.pair_start(B_ID), "wait")
        reply = self.b_call("POST", "/peer/hello", self.b_pair.make_hello())
        reveal = self.b_pair.on_hello_reply(reply)
        self.assertIsNotNone(reveal)
        self.assertIsNone(tabdeck.PAIR.state()["sas"])      # A: no code before the reveal
        r = self.b_call("POST", "/peer/reveal", reveal)
        self.assertEqual(r, {"ok": True})
        sas_b = self.b_pair.on_reveal_reply(r)
        self.assertIsNotNone(sas_b)
        self.assertEqual(tabdeck.PAIR.state()["sas"], sas_b)
        # B approva e manda la sua conferma firmata con la chiave del tentativo
        bkey = self.b_pair.pending_key(A_ID)
        mac_b = self.b_pair.approve()
        r = self.b_call("POST", "/peer/confirm", {"id": B_ID, "mac": mac_b}, bkey)
        self.assertEqual(r, {"ok": True})
        self.assertIsNone(tabdeck.PEERS.get(B_ID))          # A non ha ancora approvato
        # A approva: salva e manda la sua conferma a B
        tabdeck.PEER_HTTP = fake
        tabdeck.pair_approve()
        deadline = time.time() + 5
        while self.b_store.get(A_ID) is None and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(tabdeck.PEERS.get(B_ID)["key"], bkey)
        self.assertEqual(self.b_store.get(A_ID)["key"], bkey)
        self.assertEqual(tabdeck.PEERS.get(B_ID)["port"], 9999)
        self.assertEqual(sent[0], ("127.0.0.1", 9999, "/peer/confirm", B_ID))
        # una conferma ripetuta dopo il salvataggio vale come riuscita
        r = self.b_call("POST", "/peer/confirm", {"id": B_ID, "mac": mac_b}, bkey)
        self.assertEqual(r, {"ok": True})

    def test_cancel_signed_with_pending_key(self):
        self.b_pair.open(A_ID, "127.0.0.1", tabdeck.PORT)
        tabdeck.pair_start(B_ID)
        rev = self.b_pair.on_hello_reply(self.b_call("POST", "/peer/hello", self.b_pair.make_hello()))
        self.b_pair.on_reveal_reply(self.b_call("POST", "/peer/reveal", rev))
        self.assertIsNone(self.b_call("POST", "/peer/cancel", {"id": B_ID}, os.urandom(32)))
        self.assertIsNotNone(tabdeck.PAIR.state())
        r = self.b_call("POST", "/peer/cancel", {"id": B_ID}, self.b_pair.pending_key(A_ID))
        self.assertEqual(r, {"ok": True})
        self.assertIsNone(tabdeck.PAIR.state())

    def test_reveal_route_gated(self):
        self.b_pair.open(A_ID, "127.0.0.1", tabdeck.PORT)
        self.b_pair.make_hello()
        rev = self.b_pair._reveal_msg(self.b_pair._att)
        hdr = {"Content-Type": "application/json"}
        self.assertEqual(self.raw("POST", "/peer/reveal", hdr, json.dumps(rev).encode())[0], 403)   # no window
        tabdeck.pair_start(B_ID)
        self.assertEqual(self.raw("POST", "/peer/reveal", hdr, json.dumps(rev).encode())[0], 403)   # no hello
        self.assertEqual(self.raw("POST", "/peer/reveal", hdr, b"{nope")[0], 403)
        self.assertEqual(self.raw("POST", "/peer/reveal", hdr, b"x" * (tabdeck.PEER_BODY_MAX + 1))[0], 413)
        self.assertEqual(self.raw("GET", "/peer/reveal")[0], 404)
        self.assertEqual(tabdeck.PAIR.fails(), 0)
        self.assertIsNone(tabdeck.PAIR.state()["sas"])

    def test_sender_loop_hello_then_reveal(self):
        """This PC is B (larger id): pair_start's thread sends hello until A answers, then reveal until ok."""
        a_store = peers.PeerStore(os.path.join(tempfile.mkdtemp(), "a.json"))
        a_pair = peers.Pairing(a_store, "0" * 32, "Small", port=7777)
        tabdeck.ME = {"id": B_ID, "name": "Laptop"}
        tabdeck.PAIR = peers.Pairing(tabdeck.PEERS, B_ID, "Laptop", port=tabdeck.PORT)
        a_pair.open(B_ID)
        sent = []

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            sent.append(path)
            if len(sent) == 1:
                return None                                   # first hello lost: must be resent
            if path == "/peer/hello":
                return a_pair.on_hello(body, "127.0.0.5")
            if path == "/peer/reveal":
                if sent.count("/peer/reveal") == 1:
                    return None                               # first reveal lost too
                return a_pair.on_reveal(body, "127.0.0.5")
            return None
        tabdeck.PEER_HTTP = fake
        self.assertEqual(tabdeck.pair_start("0" * 32, "127.0.0.1", 7777), "send")
        deadline = time.time() + 10
        while not (tabdeck.PAIR.state() or {}).get("sas") and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(tabdeck.PAIR.state()["sas"], a_pair.state()["sas"])
        self.assertEqual(sent, ["/peer/hello", "/peer/hello", "/peer/reveal", "/peer/reveal"])

    def test_signed_status_requires_valid_sig(self):
        key = self.link()
        dev = tabdeck.DEVICES.admit(devices.new_id(), "127.0.0.5", UA, "Tablet")[1]
        self.assertEqual(self.raw("GET", "/peer/status", {"X-Peer": B_ID})[0], 403)
        bad = self.signed_headers(key, "GET", "/peer/status")
        bad["X-Sig"] = "0" * 64
        self.assertEqual(self.raw("GET", "/peer/status", bad)[0], 403)
        other = self.signed_headers(os.urandom(32), "GET", "/peer/status")
        self.assertEqual(self.raw("GET", "/peer/status", other)[0], 403)
        good = self.signed_headers(key, "GET", "/peer/status")
        st, body, hdr = self.raw("GET", "/peer/status", good)
        self.assertEqual(st, 200)
        self.assertEqual(hdr.get("X-Peer"), A_ID)            # risposta firmata
        self.assertEqual(self.raw("GET", "/peer/status", good)[0], 403)   # stessa firma: ripetizione
        r = self.b_call("GET", "/peer/status", None, key)
        self.assertEqual(r["name"], "Desktop")
        self.assertEqual(len(r["devices"]), 1)
        d = r["devices"][0]
        self.assertNotIn("id", d)
        self.assertNotIn(dev, json.dumps(r))
        self.assertEqual(set(d), {"ref", "name", "active", "last", "pending"})
        self.assertEqual(d["ref"], peers.dev_tag(key, dev))
        self.assertFalse(d["pending"])
        # due richieste uguali nello stesso secondo: il nonce le distingue, nessuna sembra una ripetizione
        self.assertIsNotNone(self.b_call("GET", "/peer/status", None, key))
        self.assertIsNotNone(self.b_call("GET", "/peer/status", None, key))

    def test_status_ref_of_device_from_caller_is_its_ref(self):
        key = self.link()
        ref = "ab" * 16
        mine = tabdeck.DEVICES.admit_via("127.0.0.6", UA, "iPhone", B_ID, ref)
        tabdeck.DEVICES.pend_via("127.0.0.7", UA, "Altro", B_ID, "cd" * 16)
        r = self.b_call("GET", "/peer/status", None, key)
        refs = {d["ref"]: d["pending"] for d in r["devices"]}
        self.assertEqual(refs, {ref: False, "cd" * 16: True})
        self.assertNotIn(mine, json.dumps(r))

    def _ticket(self, key, **kw):
        body = {"ref": "ab" * 16, "name": "iPad\x07 di Yuri", "ua": UA, "ip": "127.0.0.1", "tab": "hd2",
                "local": {"fs": "off", "kbpos": "evil", "x": "y"}}
        body.update(kw)
        return self.b_call("POST", "/peer/ticket", body, key)

    def test_ticket_route_trust_on_admits_via(self):
        key = self.link()
        tabdeck.PEERS.set_trust(B_ID, True)
        r = self._ticket(key)
        prefix = "http://127.0.0.1:%d/?tk=" % tabdeck.PORT
        self.assertTrue(r["url"].startswith(prefix))
        dev = tabdeck.DEVICES.find_via(B_ID, "ab" * 16)
        self.assertTrue(tabdeck.DEVICES.is_approved(dev))
        self.assertEqual([d["name"] for d in tabdeck.DEVICES.approved()], ["iPad di Yuri"])
        t = tabdeck.TICKETS.consume(r["url"][len(prefix):], "127.0.0.1", UA)
        self.assertEqual(t, {"dev": dev, "tab": "hd2", "local": {"fs": "off"}, "peer": B_ID})   # chi l'ha chiesto

    def test_ticket_route_trust_off_pending(self):
        key = self.link()
        r = self._ticket(key)
        self.assertIsNone(tabdeck.DEVICES.find_via(B_ID, "ab" * 16))
        pend = tabdeck.DEVICES.pending()
        self.assertEqual([(p["via"], p["ip"]) for p in pend], [(B_ID, "127.0.0.1")])
        tk = r["url"].split("tk=")[1]
        self.assertEqual(tabdeck.TICKETS.consume(tk, "127.0.0.1", UA)["dev"], pend[0]["id"])
        # approvato una volta, il passaggio dopo entra diretto anche senza fiducia
        tabdeck.DEVICES.approve(pend[0]["id"])
        self._ticket(key)
        self.assertEqual(tabdeck.DEVICES.find_via(B_ID, "ab" * 16), pend[0]["id"])

    def test_ticket_rejects_bad_fields(self):
        key = self.link()
        self.assertIsNone(self._ticket(key, ref="nope"))
        self.assertIsNone(self._ticket(key, ip="10.0.0.5"))     # fuori dalla rete di questo PC (127.0.0.0/24)
        self.assertIsNone(self._ticket(key, ip="127.0.0.255"))  # indirizzo broadcast
        self.assertIsNone(self._ticket(key, ua=5))
        self.assertEqual(tabdeck.DEVICES.pending(), [])
        tabdeck.PEERS.set_trust(B_ID, True)
        r = self._ticket(key, tab="</script>", local="x")
        t = tabdeck.TICKETS.consume(r["url"].split("tk=")[1], "127.0.0.1", UA)
        self.assertEqual((t["tab"], t["local"]), (None, {}))

    def test_ticket_body_has_no_device_id(self):
        key = self.link()
        calls = []

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            calls.append((ip, port, method, path, body, key, peer_id))
            return {"url": "http://x/?tk=1"}
        tabdeck.PEER_HTTP = fake
        dev = tabdeck.DEVICES.admit(devices.new_id(), "127.0.0.5", UA, "Tablet")[1]
        r = tabdeck.peer_ticket(B_ID, dev, "127.0.0.5", UA, "mix", {"fs": "on", "bad": "1"})
        self.assertEqual(r, {"url": "http://x/?tk=1"})
        ip, port, method, path, body, k, pid = calls[0]
        self.assertEqual((ip, port, method, path, k, pid), ("127.0.0.1", 9999, "POST", "/peer/ticket", key, B_ID))
        self.assertEqual(set(body), {"ref", "name", "ua", "ip", "tab", "local"})
        self.assertEqual(body["ref"], peers.dev_tag(key, dev))
        self.assertNotIn(dev, json.dumps(body))
        self.assertEqual((body["name"], body["local"]), ("Tablet", {"fs": "on"}))
        self.assertIsNone(tabdeck.peer_ticket("c" * 32, dev, "127.0.0.5", UA, "mix", {}))   # PC non collegato

    def test_unsigned_or_bad_response_treated_as_down(self):
        key = self.link()
        for mode in ("none", "bad", "wrongpeer"):
            s = self.stub(key, mode)
            self.assertIsNone(tabdeck.peer_http("127.0.0.1", s.port, "GET", "/peer/status", None, key, B_ID), mode)
        s = self.stub(key, "good")
        r = tabdeck.peer_http("127.0.0.1", s.port, "GET", "/peer/status", None, key, B_ID)
        self.assertEqual(r["name"], "Laptop")
        s2 = self.stub(os.urandom(32), "good")           # firmata, ma con un'altra chiave
        self.assertIsNone(tabdeck.peer_http("127.0.0.1", s2.port, "GET", "/peer/status", None, key, B_ID))

    def test_impostor_hello_cannot_move_peer_ip(self):
        key = self.link(ip="127.0.0.9", port=9999)
        imp = self.stub(key, "none")
        tabdeck.PEERS.seen(B_ID, "Laptop", "127.0.0.1", imp.port, tabdeck.VERSION)
        self.assertFalse(tabdeck.verify_candidate(B_ID))
        p = tabdeck.PEERS.get(B_ID)
        self.assertEqual((p["ip"], p["port"]), ("127.0.0.9", 9999))
        good = self.stub(key, "good")
        tabdeck.PEERS.seen(B_ID, "Laptop", "127.0.0.1", good.port, tabdeck.VERSION)
        self.assertTrue(tabdeck.verify_candidate(B_ID))
        p = tabdeck.PEERS.get(B_ID)
        self.assertEqual((p["ip"], p["port"], p["candidate_ip"]), ("127.0.0.1", good.port, None))

    def test_unknown_peer_gets_unlinked_flag(self):
        key = os.urandom(32)
        st, body, _ = self.raw("GET", "/peer/status", self.signed_headers(key, "GET", "/peer/status"))
        self.assertEqual((st, json.loads(body)), (403, {"unlinked": True}))
        self.assertEqual(self.b_call("GET", "/peer/status", None, key), {"unlinked": True})
        self.assertIn(A_ID, tabdeck.PEER_UNLINKED)        # solo un segno in memoria, nessuna chiave cancellata

    def test_signed_unlink_removes_peer(self):
        key = self.link()
        self.assertIsNone(self.b_call("POST", "/peer/unlink", {}, os.urandom(32)))
        self.assertIsNotNone(tabdeck.PEERS.get(B_ID))
        self.assertEqual(self.b_call("POST", "/peer/unlink", {}, key), {"ok": True})
        self.assertIsNone(tabdeck.PEERS.get(B_ID))

    def test_non_hotspot_ip_refused(self):
        real = tabdeck.peer_ip_ok
        self.assertFalse(real("10.0.0.5"))
        self.assertTrue(real("172.20.10.4"))
        tabdeck.peer_ip_ok = lambda ip: real("10.0.0.5")
        self.assertEqual(self.raw("GET", "/hello")[0], 403)
        self.assertIsNone(tabdeck.peer_http("127.0.0.1", tabdeck.PORT, "GET", "/hello"))

    def test_body_limit(self):
        key = self.link()
        body = json.dumps({"pad": "x" * 5000}).encode()
        h = self.signed_headers(key, "POST", "/peer/unlink", body)
        self.assertEqual(self.raw("POST", "/peer/unlink", h, body)[0], 413)
        self.assertIsNotNone(tabdeck.PEERS.get(B_ID))

    def test_peer_http_timeout_returns_none(self):
        self.assertIsNone(tabdeck.peer_http("127.0.0.1", _free_port(), "GET", "/hello", timeout=0.5))
        s = socket.socket()                   # accetta la connessione ma non risponde mai
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            t = time.time()
            self.assertIsNone(tabdeck.peer_http("127.0.0.1", s.getsockname()[1], "GET", "/hello", timeout=0.3))
            self.assertLess(time.time() - t, 3)
        finally:
            s.close()

    def test_peer_http_refuses_addresses_outside_my_subnet(self):
        calls = []
        orig = http.client.HTTPConnection
        http.client.HTTPConnection = lambda *a, **k: calls.append(a) or orig(*a, **k)
        try:
            for ip in ("8.8.8.8", "127.0.1.5", "127.0.0.255", "127.0.0.0", "127.000.0.1", 5, None):
                self.assertIsNone(tabdeck.peer_http(ip, tabdeck.PORT, "GET", "/hello"))
        finally:
            http.client.HTTPConnection = orig
        self.assertEqual(calls, [])

    def test_home_lan_is_off_by_default(self):
        self.assertFalse(tabdeck.PEER_HOME_LAN)
        self.assertIsNone(tabdeck.peer_network("192.168.1.10"))
        self.assertFalse(tabdeck.peer_net_ok("192.168.1.50", "192.168.1.10"))
        tabdeck.PEER_HTTP = lambda *a, **k: self.fail("nessuna richiesta")
        self.assertEqual(tabdeck.probe_subnet("192.168.1.10"), [])
        self.assertTrue(tabdeck.peer_net_ok("172.20.10.3", "172.20.10.2"))      # hotspot: come sempre

    def _home_lan_on(self):
        tabdeck.PEER_HOME_LAN = True
        self.addCleanup(setattr, tabdeck, "PEER_HOME_LAN", False)

    def test_peer_net_ok_follows_the_firewall_subnet(self):
        self._home_lan_on()
        # rete di casa (/24): l'altro PC puo' stare ovunque nella /24 di questo
        self.assertTrue(tabdeck.peer_net_ok("192.168.1.50", "192.168.1.10"))
        self.assertTrue(tabdeck.peer_net_ok("192.168.1.250", "192.168.1.10"))
        self.assertFalse(tabdeck.peer_net_ok("192.168.2.50", "192.168.1.10"))
        self.assertFalse(tabdeck.peer_net_ok("192.168.1.0", "192.168.1.10"))       # rete
        self.assertFalse(tabdeck.peer_net_ok("192.168.1.255", "192.168.1.10"))     # broadcast
        self.assertFalse(tabdeck.peer_net_ok("192.168.001.50", "192.168.1.10"))    # forma non normale
        # hotspot: resta la /28
        self.assertTrue(tabdeck.peer_net_ok("172.20.10.3", "172.20.10.2"))
        self.assertFalse(tabdeck.peer_net_ok("172.20.10.20", "172.20.10.2"))
        self.assertFalse(tabdeck.peer_net_ok("172.20.10.15", "172.20.10.2"))       # broadcast della /28
        self.assertFalse(tabdeck.peer_net_ok("172.20.10.3", "non un indirizzo"))
        self.assertFalse(tabdeck.peer_net_ok("172.20.10.3", "::1"))

    def test_peer_http_target_check_uses_the_same_network(self):
        self._home_lan_on()
        orig, calls = tabdeck._my_ip, []
        tabdeck._my_ip = lambda: "192.168.1.10"
        orig_conn = http.client.HTTPConnection

        def refuse(*a, **k):                                   # niente rete vera: si registra e si rifiuta
            calls.append(a)
            raise OSError("test")
        http.client.HTTPConnection = refuse
        try:
            self.assertIsNone(tabdeck.peer_http("192.168.2.50", tabdeck.PORT, "GET", "/hello"))
            self.assertEqual(calls, [])
            with self.assertRaises(OSError):       # passa il controllo: si arriva a creare la connessione (rifiutata dal test)
                tabdeck.peer_http("192.168.1.50", 9, "GET", "/hello")
            self.assertEqual(len(calls), 1)
        finally:
            tabdeck._my_ip = orig
            http.client.HTTPConnection = orig_conn

    def test_probe_subnet_home_network(self):
        self._home_lan_on()
        asked, active, peak, lock = [], [0], [0], threading.Lock()

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            with lock:
                asked.append(ip)
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.005)
            with lock:
                active[0] -= 1
            if ip == "192.168.1.50":
                return {"app": "TabDeck", "id": B_ID, "name": "Laptop", "ver": "1.7.0", "proto": 1}
            return None
        tabdeck.PEER_HTTP = fake
        found = tabdeck.probe_subnet("192.168.1.10")
        self.assertEqual(len(asked), 253)                    # 254 host della /24, meno questo PC
        self.assertEqual(len(set(asked)), 253)
        self.assertNotIn("192.168.1.10", asked)
        self.assertTrue(all(a.startswith("192.168.1.") for a in asked))
        self.assertLessEqual(peak[0], 32)
        self.assertEqual(tabdeck.PROBE_WORKERS, 32)
        self.assertEqual([f["ip"] for f in found], ["192.168.1.50"])

    def test_probe_subnet_bad_address(self):
        tabdeck.PEER_HTTP = lambda *a, **k: self.fail("nessuna richiesta")
        self.assertEqual(tabdeck.probe_subnet(None), [])
        self.assertEqual(tabdeck.probe_subnet("::1"), [])

    def test_probe_subnet_feeds_seen(self):
        asked = []

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, timeout=None, me_id=None):
            asked.append((ip, path, timeout))
            if ip == "172.20.10.5":
                return {"app": "TabDeck", "id": B_ID, "name": "Laptop\n", "ver": "1.7.0", "proto": 1}
            if ip == "172.20.10.6":
                return {"app": "TabDeck", "id": A_ID, "name": "io", "ver": "1.7.0", "proto": 1}   # me stesso
            if ip == "172.20.10.7":
                return {"app": "Altro", "id": "c" * 32, "name": "x", "ver": "1", "proto": 1}
            return None
        tabdeck.PEER_HTTP = fake
        found = tabdeck.probe_subnet("172.20.10.2")
        self.assertEqual(len(asked), 13)
        self.assertNotIn("172.20.10.2", [a[0] for a in asked])
        self.assertTrue(all(p == "/hello" and t == peers.PROBE_TIMEOUT for _i, p, t in asked))
        self.assertEqual([f["id"] for f in found], [B_ID])
        self.assertEqual([(d["id"], d["ip"], d["name"]) for d in tabdeck.PEERS.discovered()],
                         [(B_ID, "172.20.10.5", "Laptop")])

    def test_clean_local(self):
        self.assertEqual(tabdeck.clean_local({"fs": "off", "kbpos": "top", "kbtype": "ess", "kb": "on",
                                              "mb": "left", "fling": "off", "zz": "on", "kb2": "on"}),
                         {"fs": "off", "kbpos": "top", "kbtype": "ess", "kb": "on", "mb": "left", "fling": "off"})
        self.assertEqual(tabdeck.clean_local({"fs": "<b>", "kb": 1}), {})
        self.assertEqual(tabdeck.clean_local(["fs"]), {})

    def test_log_masks_ticket(self):
        self.assertEqual(tabdeck._LOG_TOKEN_RE.sub(r"\1***", "GET /?tk=abc&t=def HTTP/1.1"),
                         "GET /?tk=***&t=*** HTTP/1.1")

    def test_peer_tick_expires_and_does_not_block(self):
        started = threading.Event()
        release = threading.Event()

        def slow(my_ip):
            started.set()
            release.wait(5)
            return []
        old = tabdeck.probe_subnet
        tabdeck.probe_subnet = slow
        try:
            tabdeck._DISC["t"] = 0
            t = time.time()
            tabdeck.peer_tick("172.20.10.2")
            self.assertLess(time.time() - t, 0.5)
            self.assertTrue(started.wait(2))
            tabdeck.peer_tick("172.20.10.2")      # ricerca gia' in corso: nessun secondo thread
        finally:
            release.set()
            deadline = time.time() + 5
            while tabdeck._DISC["busy"] and time.time() < deadline:
                time.sleep(0.02)
            tabdeck.probe_subnet = old
        self.assertFalse(tabdeck._DISC["busy"])


if __name__ == "__main__":
    unittest.main()
