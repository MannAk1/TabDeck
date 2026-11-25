import json
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import peers  # noqa: E402

ID_A, ID_B = "a" * 32, "b" * 32
KEY = bytes(range(32))


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "pc.json")

    def test_identity_created_and_stable(self):
        a = peers.load_identity(self.path, "Portatile")
        self.assertTrue(re.match(r"^[0-9a-f]{32}$", a["id"]))
        self.assertEqual(a["name"], "Portatile")
        self.assertTrue(os.path.exists(self.path))
        b = peers.load_identity(self.path, "Altro")
        self.assertEqual(b, a)

    def test_identity_name_sanitized(self):
        a = peers.load_identity(self.path, "  Bad\x00Name\n" + "x" * 80)
        self.assertNotIn("\x00", a["name"])
        self.assertNotIn("\n", a["name"])
        self.assertLessEqual(len(a["name"]), 40)

    def test_identity_corrupt_file_regenerated(self):
        with open(self.path, "w") as f:
            f.write("{non json")
        a = peers.load_identity(self.path, "PC")
        self.assertTrue(re.match(r"^[0-9a-f]{32}$", a["id"]))
        self.assertEqual(peers.load_identity(self.path, "PC")["id"], a["id"])

    def test_safe_name(self):
        self.assertEqual(peers.safe_name("  Ciao\x07 mondo \n"), "Ciao mondo")
        self.assertEqual(len(peers.safe_name("y" * 100)), 40)
        self.assertEqual(peers.safe_name(None), "")
        self.assertEqual(peers.safe_name(5), "")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "peers.json")
        self.clock = Clock()
        self.store = peers.PeerStore(self.path, now=self.clock)

    def reload(self):
        return peers.PeerStore(self.path, now=self.clock)

    def test_add_persist_reload_no_key_in_peers(self):
        self.store.add(ID_A, "Studio", "192.168.1.4", 8765, KEY)
        s2 = self.reload()
        lst = s2.peers()
        self.assertEqual(len(lst), 1)
        p = lst[0]
        self.assertEqual({k: p[k] for k in ("id", "name", "ip", "port", "trust")},
                         {"id": ID_A, "name": "Studio", "ip": "192.168.1.4", "port": 8765, "trust": False})
        self.assertEqual(p["added"], 1000.0)
        self.assertNotIn("key", p)
        self.assertEqual(s2.get(ID_A)["key"], KEY)
        self.assertIsInstance(s2.get(ID_A)["key"], bytes)
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(raw["peers"][ID_A]["key"], KEY.hex())

    def test_get_returns_copy_and_missing_is_none(self):
        self.store.add(ID_A, "Studio", "192.168.1.4", 8765, KEY)
        g = self.store.get(ID_A)
        g["name"] = "X"
        g["ip"] = "9.9.9.9"
        self.assertEqual(self.store.get(ID_A)["name"], "Studio")
        self.assertIsNone(self.store.get(ID_A)["candidate_ip"])
        self.assertIsNone(self.store.get(ID_B))

    def test_add_validates(self):
        for bad in ("zz", "A" * 32, "a" * 31, None, 5):
            with self.assertRaises(ValueError):
                self.store.add(bad, "N", "1.2.3.4", 1, KEY)
        with self.assertRaises(ValueError):
            self.store.add(ID_A, "N", "1.2.3.4", 1, "notbytes")
        self.assertEqual(self.store.peers(), [])

    def test_name_sanitized_on_add_and_rename(self):
        self.store.add(ID_A, "<b>\x00Studio</b>\n", "1.2.3.4", 1, KEY)
        self.assertNotIn("\x00", self.store.get(ID_A)["name"])
        self.assertNotIn("\n", self.store.get(ID_A)["name"])
        self.assertTrue(self.store.rename(ID_A, "  Nuovo  "))
        self.assertEqual(self.reload().get(ID_A)["name"], "Nuovo")
        self.assertFalse(self.store.rename(ID_A, "   "))
        self.assertFalse(self.store.rename(ID_B, "x"))

    def test_remove(self):
        self.store.add(ID_A, "S", "1.2.3.4", 1, KEY)
        self.assertTrue(self.store.remove(ID_A))
        self.assertFalse(self.store.remove(ID_A))
        self.assertEqual(self.reload().peers(), [])

    def test_trust_default_false_and_toggle(self):
        self.store.add(ID_A, "S", "1.2.3.4", 1, KEY)
        self.assertIs(self.store.get(ID_A)["trust"], False)
        self.assertTrue(self.store.set_trust(ID_A, True))
        self.assertIs(self.reload().get(ID_A)["trust"], True)
        self.assertTrue(self.store.set_trust(ID_A, False))
        self.assertIs(self.reload().get(ID_A)["trust"], False)
        self.assertFalse(self.store.set_trust(ID_B, True))

    def test_seen_new_ip_is_only_candidate(self):
        self.store.add(ID_A, "S", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "S", "172.20.10.6", 8765, 1)
        g = self.store.get(ID_A)
        self.assertEqual(g["ip"], "192.168.1.4")
        self.assertEqual(g["candidate_ip"], "172.20.10.6")
        self.assertEqual(self.reload().get(ID_A)["ip"], "192.168.1.4")

    def test_seen_same_ip_keeps_stored_data(self):
        self.store.add(ID_A, "Mio nome", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "Nome remoto", "192.168.1.4", 8765, 1)
        g = self.store.get(ID_A)
        self.assertEqual(g["name"], "Mio nome")
        self.assertIsNone(g["candidate_ip"])

    def test_candidate_cleared_when_seen_back_on_stored_ip(self):
        self.store.add(ID_A, "S", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "S", "172.20.10.6", 8765, 1)
        self.store.seen(ID_A, "S", "192.168.1.4", 8765, 1)
        self.assertIsNone(self.store.get(ID_A)["candidate_ip"])

    def test_confirm_ip_updates_and_saves(self):
        self.store.add(ID_A, "S", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "S", "172.20.10.6", 8766, 1)
        self.assertTrue(self.store.confirm_ip(ID_A, "172.20.10.6", 8766))
        g = self.store.get(ID_A)
        self.assertEqual((g["ip"], g["port"]), ("172.20.10.6", 8766))
        self.assertIsNone(g["candidate_ip"])
        s2 = self.reload()
        self.assertEqual((s2.get(ID_A)["ip"], s2.get(ID_A)["port"]), ("172.20.10.6", 8766))
        self.assertEqual(s2.get(ID_A)["key"], KEY)

    def test_confirm_ip_unknown_peer_ignored(self):
        self.assertFalse(self.store.confirm_ip(ID_B, "1.2.3.4", 1))
        self.assertEqual(self.store.peers(), [])

    def test_discovered_expires_after_180s(self):
        self.store.add(ID_A, "S", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "S", "192.168.1.4", 8765, 1)
        self.store.seen(ID_B, "Nuovo", "192.168.1.9", 8765, 1)
        d = {x["id"]: x for x in self.store.discovered()}
        self.assertEqual(set(d), {ID_A, ID_B})
        self.assertIs(d[ID_A]["linked"], True)
        self.assertIs(d[ID_B]["linked"], False)
        self.assertEqual(d[ID_B]["name"], "Nuovo")
        self.assertEqual(d[ID_B]["ver"], 1)
        self.assertEqual(d[ID_B]["last"], 1000.0)
        self.clock.t += 100
        self.store.seen(ID_A, "S", "192.168.1.4", 8765, 1)
        self.clock.t += 100
        self.assertEqual([x["id"] for x in self.store.discovered()], [ID_A])
        self.clock.t += 181
        self.assertEqual(self.store.discovered(), [])

    def test_discovered_not_persisted(self):
        self.store.seen(ID_B, "Nuovo", "192.168.1.9", 8765, 1)
        self.assertEqual(self.reload().discovered(), [])

    def test_seen_ignores_invalid(self):
        self.store.seen("nope", "X", "1.2.3.4", 1, 1)
        self.store.seen(ID_B, "X", "1.2.3.4", "porta", 1)
        self.assertEqual(self.store.discovered(), [])

    def test_removed_peer_shows_unlinked(self):
        self.store.add(ID_A, "S", "192.168.1.4", 8765, KEY)
        self.store.seen(ID_A, "S", "192.168.1.4", 8765, 1)
        self.store.remove(ID_A)
        self.assertIs(self.store.discovered()[0]["linked"], False)

    def test_corrupt_file_starts_empty(self):
        for junk in ("{non json", "[1,2]", json.dumps({"peers": [1]}),
                     json.dumps({"peers": {ID_A: {"name": "x", "key": "zz"}, "bad": {}}})):
            with open(self.path, "w") as f:
                f.write(junk)
            self.assertEqual(self.reload().peers(), [], junk)

    def test_on_change_called_and_exceptions_swallowed(self):
        calls = []
        self.store.on_change = lambda: calls.append(1)
        self.store.add(ID_A, "S", "1.2.3.4", 1, KEY)
        self.store.set_trust(ID_A, True)
        self.store.rename(ID_A, "T")
        self.store.confirm_ip(ID_A, "1.2.3.5", 1)
        self.store.remove(ID_A)
        self.assertEqual(len(calls), 5)

        def boom():
            raise RuntimeError("x")
        self.store.on_change = boom
        self.store.add(ID_A, "S", "1.2.3.4", 1, KEY)
        self.assertEqual(len(self.store.peers()), 1)

    def test_atomic_save_leaves_no_tmp(self):
        self.store.add(ID_A, "S", "1.2.3.4", 1, KEY)
        self.assertFalse(os.path.exists(self.path + ".tmp"))


if __name__ == "__main__":
    unittest.main()
