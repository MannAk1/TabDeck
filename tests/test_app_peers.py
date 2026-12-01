import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import peers  # noqa: E402
import tabdeck  # noqa: E402

ME_ID, A_ID, B_ID = "5" * 32, "a" * 32, "b" * 32
GLOBALS = ("ME", "PEERS", "PAIR", "DATA_DIR", "PEER_UNLINKED", "pair_start", "pair_approve", "pair_refuse",
           "peer_unlink")


class AppPeersTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(tabdeck, k) for k in GLOBALS}
        self.t = [1000.0]
        self.dir = tempfile.mkdtemp()
        tabdeck.DATA_DIR = self.dir
        tabdeck.ME = peers.load_identity(os.path.join(self.dir, "pc.json"), "Desktop")
        tabdeck.ME["id"] = ME_ID
        tabdeck.PEERS = peers.PeerStore(os.path.join(self.dir, "peers.json"), now=lambda: self.t[0])
        tabdeck.PAIR = peers.Pairing(tabdeck.PEERS, ME_ID, tabdeck.ME["name"], now=lambda: self.t[0], port=8765)
        tabdeck.PEER_UNLINKED = set()
        self.app = tabdeck._App.__new__(tabdeck._App)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(tabdeck, k, v)

    def test_me_and_rename_persist(self):
        self.assertEqual(self.app.me()["id"], ME_ID)
        self.assertTrue(self.app.rename_me("  Scrivania\n" + "x" * 80))
        name = self.app.me()["name"]
        self.assertTrue(name.startswith("Scrivania") and len(name) == 40)
        self.assertEqual(tabdeck.PAIR.me_name, name)      # il prossimo hello porta il nome nuovo
        with open(os.path.join(self.dir, "pc.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["name"], name)
        self.assertFalse(self.app.rename_me("  \n "))     # vuoto: non cambia
        self.assertEqual(self.app.me()["name"], name)

    def test_peer_rows_merge_and_untrusted_names(self):
        tabdeck.PEERS.add(A_ID, "Laptop", "10.0.0.5", 8765, b"k" * 32)
        tabdeck.PEERS.seen(A_ID, "Impostore", "10.0.0.5", 8765, 1)       # nome scoperto: non fidato
        tabdeck.PEERS.seen(B_ID, "Nuovo", "10.0.0.6", 8765, 1)
        rows = {r["id"]: r for r in self.app.peer_rows()}
        self.assertEqual(set(rows), {A_ID, B_ID})
        self.assertEqual(rows[A_ID]["name"], "Laptop")
        self.assertTrue(rows[A_ID]["linked"] and rows[A_ID]["online"] and not rows[A_ID]["trust"])
        self.assertEqual(rows[B_ID]["name"], "Nuovo")
        self.assertFalse(rows[B_ID]["linked"])
        self.assertTrue(rows[B_ID]["online"])
        self.assertNotIn("key", rows[A_ID])
        # visto da piu' di PEER_ON_S secondi fa: spento; scollegato dall'altra parte: segnalato
        self.t[0] += tabdeck.PEER_ON_S + 1
        tabdeck.PEER_UNLINKED.add(A_ID)
        rows = {r["id"]: r for r in self.app.peer_rows()}
        self.assertFalse(rows[A_ID]["online"])
        self.assertTrue(rows[A_ID]["maybe_unlinked"])
        self.assertFalse(rows[B_ID]["maybe_unlinked"])

    def test_peer_rows_online_matches_pcs_list(self):
        tabdeck.PEERS.add(A_ID, "Laptop", "10.0.0.5", 8765, b"k" * 32)
        tabdeck.PEERS.seen(A_ID, "Laptop", "10.0.0.5", 8765, 1)
        tabdeck.PEER_UNLINKED.add(A_ID)
        on = {p["id"]: p["on"] for p in tabdeck.pcs_list()}
        self.assertEqual(self.app.peer_rows()[0]["online"], on[A_ID])
        self.assertFalse(on[A_ID])

    def test_link_uses_discovered_address(self):
        calls = []
        tabdeck.pair_start = lambda *a: calls.append(a) or "send"
        tabdeck.PEERS.seen(B_ID, "Nuovo", "10.0.0.6", 9000, 1)
        self.assertEqual(self.app.link(B_ID), "send")
        self.assertEqual(calls, [(B_ID, "10.0.0.6", 9000)])
        self.app.link("c" * 32)                                   # PC mai visto: parte comunque, senza indirizzo
        self.assertEqual(calls[-1], ("c" * 32, None, None))

    def test_pair_state_and_locked(self):
        self.assertIsNone(self.app.pair_state())
        self.assertEqual(tabdeck.PAIR.open(B_ID, "10.0.0.6", 8765), "wait")
        st = self.app.pair_state()
        self.assertEqual(st["target"], B_ID)
        for _ in range(peers.PAIR_FAILS):         # failures that count (e.g. a wrong confirm MAC)
            tabdeck.PAIR._fail()
        st = self.app.pair_state()
        self.assertEqual(st, {"locked": self.t[0] + peers.PAIR_LOCK})
        self.app.pair_resume()
        self.assertIsNone(self.app.pair_state())

    def test_thin_wrappers(self):
        seen = []
        tabdeck.pair_approve = lambda: seen.append("approve") or True
        tabdeck.pair_refuse = lambda: seen.append("refuse") or True
        tabdeck.peer_unlink = lambda i: seen.append(("unlink", i)) or True
        self.app.pair_approve()
        self.app.pair_refuse()
        self.app.unlink(A_ID)
        self.assertEqual(seen, ["approve", "refuse", ("unlink", A_ID)])

    def test_set_trust(self):
        tabdeck.PEERS.add(A_ID, "Laptop", "10.0.0.5", 8765, b"k" * 32)
        self.assertTrue(self.app.set_trust(A_ID, True))
        self.assertTrue(tabdeck.PEERS.get(A_ID)["trust"])
        self.assertTrue(self.app.set_trust(A_ID, False))
        self.assertFalse(tabdeck.PEERS.get(A_ID)["trust"])
        self.assertFalse(self.app.set_trust(B_ID, True))


if __name__ == "__main__":
    unittest.main()
