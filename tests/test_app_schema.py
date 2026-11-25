import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devices  # noqa: E402
import peers  # noqa: E402
import tabdeck  # noqa: E402

ME_ID, A_ID, B_ID = "5" * 32, "a" * 32, "b" * 32
KEY_A, KEY_B = b"k" * 32, b"j" * 32
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
GLOBALS = ("ME", "PEERS", "DEVICES", "PEER_HTTP", "SCHEMA_CACHE", "SCHEMA_LAST", "_SCHEMA", "_WINDOW_HIDDEN")


def _x(ref, name="Tel", active=False, last=0, pending=False):
    return {"ref": ref, "name": name, "active": active, "last": last, "pending": pending}


class MatchDevicesTest(unittest.TestCase):
    def test_came_from_me(self):
        d = {"id": "1" * 32, "via": None, "ref": None, "aliases": {}}
        theirs = [_x(peers.dev_tag(KEY_A, d["id"]))]
        self.assertEqual(tabdeck.match_devices([d], theirs, KEY_A, A_ID), {d["id"]: theirs[0]["ref"]})

    def test_came_from_peer(self):
        d = {"id": "1" * 32, "via": A_ID, "ref": "c" * 32, "aliases": {}}
        self.assertEqual(tabdeck.match_devices([d], [_x("c" * 32)], KEY_A, A_ID), {d["id"]: "c" * 32})
        # stesso ref ma arrivato da un altro PC: non e' lui
        self.assertEqual(tabdeck.match_devices([d], [_x("c" * 32)], KEY_B, B_ID), {})

    def test_alias(self):
        d = {"id": "1" * 32, "via": None, "ref": None, "aliases": {A_ID: "d" * 32}}
        self.assertEqual(tabdeck.match_devices([d], [_x("d" * 32)], KEY_A, A_ID), {d["id"]: "d" * 32})
        self.assertEqual(tabdeck.match_devices([d], [_x("d" * 32)], KEY_B, B_ID), {})

    def test_no_false_match(self):
        d = {"id": "1" * 32, "via": None, "ref": None, "aliases": {}}
        theirs = [_x(peers.dev_tag(KEY_B, d["id"])), _x(peers.dev_tag(KEY_A, "2" * 32)), _x("not-a-ref")]
        self.assertEqual(tabdeck.match_devices([d], theirs, KEY_A, A_ID), {})
        self.assertEqual(tabdeck.match_devices([], theirs, KEY_A, A_ID), {})

    def test_pending_row_without_aliases(self):
        d = {"id": "1" * 32, "via": A_ID, "ref": "c" * 32}     # riga di pending(): niente aliases
        self.assertEqual(tabdeck.match_devices([d], [_x("c" * 32)], KEY_A, A_ID), {d["id"]: "c" * 32})


class SchemaDataTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(tabdeck, k) for k in GLOBALS}
        self.t = [1000.0]
        self.dir = tempfile.mkdtemp()
        tabdeck.ME = {"id": ME_ID, "name": "Desktop"}
        tabdeck.PEERS = peers.PeerStore(os.path.join(self.dir, "peers.json"), now=lambda: self.t[0])
        tabdeck.DEVICES = devices.DeviceStore(os.path.join(self.dir, "d.json"), fresh_install=False)
        tabdeck.SCHEMA_CACHE, tabdeck.SCHEMA_LAST = {}, {}
        tabdeck._SCHEMA = {"want": 0.0, "started": True}          # nessun thread vero nei test
        tabdeck.PEER_HTTP = lambda *a, **k: self.fail("schema_data non deve usare la rete")
        self.app = tabdeck._App.__new__(tabdeck._App)
        tabdeck.PEERS.add(A_ID, "Laptop", "10.0.0.5", 8765, KEY_A)
        tabdeck.PEERS.add(B_ID, "Muletto", "10.0.0.6", 8765, KEY_B)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(tabdeck, k, v)

    def _cache(self, pid, status, age=1.0):
        import time
        tabdeck.SCHEMA_CACHE[pid] = (time.time() - age, status)
        if status is not None:
            tabdeck.SCHEMA_LAST[pid] = status

    def test_structure_and_matching(self):
        import time
        _, mine = tabdeck.DEVICES.access(None, "10.0.0.2", UA)       # attivo qui (adesso)
        tabdeck.DEVICES.rename(mine, "Telefono")
        tag = peers.dev_tag(KEY_A, mine)
        self._cache(A_ID, {"name": "Laptop", "devices": [_x(tag, "Telefono", active=False, last=1),
                                                        _x("e" * 32, "Tablet di A", active=True,
                                                           last=time.time())]})
        self._cache(B_ID, None)                                       # ultimo giro fallito
        data = self.app.schema_data()
        self.assertEqual(data["me"], {"name": "Desktop"})
        self.assertEqual(data["pcs"], [{"id": A_ID, "name": "Laptop", "online": True},
                                       {"id": B_ID, "name": "Muletto", "online": False}])
        devs = {d["name"]: d for d in data["devices"]}
        self.assertEqual(devs["Telefono"], {"name": "Telefono", "where": "me", "also": [A_ID], "state": "active",
                                            "mine": True, "id": mine})
        self.assertEqual(devs["Tablet di A"], {"name": "Tablet di A", "where": A_ID, "also": [], "state": "active",
                                               "mine": False})
        self.assertNotIn("id", devs["Tablet di A"])

    def test_where_is_most_recent_active_pc(self):
        import time
        _, mine = tabdeck.DEVICES.access(None, "10.0.0.2", UA)
        d = next(x for x in tabdeck.DEVICES.approved() if x["id"] == mine)
        self._cache(A_ID, {"name": "L", "devices": [_x(peers.dev_tag(KEY_A, mine), active=True,
                                                         last=d["last"] + 3)]})
        dev = self.app.schema_data()["devices"][0]
        self.assertEqual((dev["where"], dev["also"], dev["state"]), (A_ID, ["me"], "active"))

    def test_idle_everywhere_stays_home(self):
        _, mine = tabdeck.DEVICES.access(None, "10.0.0.2", UA)
        tabdeck.DEVICES._dev[mine]["last"] = 1.0
        self._cache(A_ID, {"name": "L", "devices": [_x(peers.dev_tag(KEY_A, mine), last=5)]})
        dev = self.app.schema_data()["devices"][0]
        self.assertEqual((dev["where"], dev["also"], dev["state"]), ("me", [A_ID], "idle"))

    def test_stale_cache_is_offline_and_keeps_last_devices(self):
        self._cache(A_ID, {"name": "L", "devices": [_x("e" * 32, "Vecchio", active=True, last=1)]},
                    age=tabdeck.SCHEMA_STALE_S + 1)
        data = self.app.schema_data()
        self.assertFalse(data["pcs"][0]["online"])
        self.assertEqual(data["devices"], [{"name": "Vecchio", "where": A_ID, "also": [], "state": "idle",
                                            "mine": False}])

    def test_pending_on_peer_and_here(self):
        tabdeck.DEVICES.set_require(True)
        _, pend = tabdeck.DEVICES.access(None, "10.0.0.3", UA)
        self._cache(A_ID, {"name": "L", "devices": [_x("e" * 32, "Nuovo", pending=True)]})
        devs = self.app.schema_data()["devices"]
        self.assertEqual([(d["state"], d["mine"], d["where"]) for d in devs],
                         [("pending", True, "me"), ("pending", False, A_ID)])
        self.assertEqual(devs[0]["id"], pend)

    def test_no_peers_no_devices(self):
        tabdeck.PEERS = None
        tabdeck.DEVICES = None
        self.assertEqual(self.app.schema_data(), {"me": {"name": "Desktop"}, "pcs": [], "devices": []})

    def test_marks_wanted(self):
        self.app.schema_data()
        self.assertGreater(tabdeck._SCHEMA["want"], 0)


class SchemaPollTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(tabdeck, k) for k in GLOBALS}
        self.dir = tempfile.mkdtemp()
        tabdeck.ME = {"id": ME_ID, "name": "Desktop"}
        tabdeck.PEERS = peers.PeerStore(os.path.join(self.dir, "peers.json"))
        tabdeck.SCHEMA_CACHE, tabdeck.SCHEMA_LAST = {}, {}
        tabdeck.PEERS.add(A_ID, "Laptop", "10.0.0.5", 8765, KEY_A)
        tabdeck.PEERS.add(B_ID, "Muletto", "10.0.0.6", 8766, KEY_B)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(tabdeck, k, v)

    def test_poll_signed_status_and_sanitize(self):
        calls = []

        def fake(ip, port, method, path, body=None, key=None, peer_id=None, **kw):
            calls.append((ip, port, method, path, key, peer_id))
            if peer_id == A_ID:
                return {"name": "L", "devices": [_x("e" * 32, "\x1bX" + "y" * 80, active=True, last=5),
                                                 {"ref": "zz"}, "junk", _x("f" * 32, name=None)]}
            return None
        tabdeck.PEER_HTTP = fake
        tabdeck.SCHEMA_CACHE["c" * 32] = (1.0, None)                  # PC non piu' collegato: sparisce
        tabdeck.schema_poll()
        self.assertEqual(sorted(calls), [("10.0.0.5", 8765, "GET", "/peer/status", KEY_A, A_ID),
                                         ("10.0.0.6", 8766, "GET", "/peer/status", KEY_B, B_ID)])
        self.assertEqual(set(tabdeck.SCHEMA_CACHE), {A_ID, B_ID})
        self.assertIsNone(tabdeck.SCHEMA_CACHE[B_ID][1])
        devs = tabdeck.SCHEMA_CACHE[A_ID][1]["devices"]
        self.assertEqual([d["ref"] for d in devs], ["e" * 32, "f" * 32])
        self.assertEqual(devs[0]["name"], "X" + "y" * 39)
        self.assertEqual(devs[1]["name"], "Dispositivo")
        self.assertIn(A_ID, tabdeck.SCHEMA_LAST)

    def test_unlinked_reply_is_offline(self):
        tabdeck.PEER_HTTP = lambda *a, **k: {"unlinked": True}
        tabdeck.schema_poll()
        self.assertIsNone(tabdeck.SCHEMA_CACHE[A_ID][1])

    def test_loop_polls_only_when_visible_and_wanted(self):
        import time
        n = []
        orig = tabdeck.schema_poll
        try:
            tabdeck.schema_poll = lambda: n.append(1)
            tabdeck._SCHEMA = {"want": time.time(), "started": True}
            tabdeck._WINDOW_HIDDEN = lambda: True
            tabdeck._schema_step()
            self.assertEqual(n, [])
            tabdeck._WINDOW_HIDDEN = lambda: False
            tabdeck._schema_step()
            self.assertEqual(n, [1])
            tabdeck._SCHEMA["want"] = time.time() - tabdeck.SCHEMA_WANT_S - 1     # Schema non piu' guardato
            tabdeck._schema_step()
            self.assertEqual(n, [1])
        finally:
            tabdeck.schema_poll = orig


if __name__ == "__main__":
    unittest.main()
