import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import peers  # noqa: E402

ID_A, ID_B = "a" * 32, "f" * 32          # A (smaller) waits, B (larger) sends /peer/hello
IP_A, IP_B = "192.168.137.1", "192.168.137.5"
PORT_A, PORT_B = 8765, 8766


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class PairingBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.clock = Clock()
        self.path_a = os.path.join(self.dir, "a.json")
        self.path_b = os.path.join(self.dir, "b.json")
        self.store_a = peers.PeerStore(self.path_a, now=self.clock)
        self.store_b = peers.PeerStore(self.path_b, now=self.clock)
        self.pa = peers.Pairing(self.store_a, ID_A, "Fisso", now=self.clock, port=PORT_A)
        self.pb = peers.Pairing(self.store_b, ID_B, "Portatile", now=self.clock, port=PORT_B)

    def exchange(self):
        """Both users click Collega; B sends hello, A replies. Returns (sas_a, sas_b)."""
        self.assertEqual(self.pa.open(ID_B), "wait")
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")
        reply = self.pa.on_hello(self.pb.make_hello(), IP_B)
        self.assertIsNotNone(reply)
        sas_b = self.pb.on_hello_reply(reply)
        return self.pa.state()["sas"], sas_b

    def assertNothingStored(self):
        self.assertIsNone(self.store_a.get(ID_B))
        self.assertIsNone(self.store_b.get(ID_A))
        self.assertFalse(os.path.exists(self.path_a))
        self.assertFalse(os.path.exists(self.path_b))


class FlowTests(PairingBase):
    def test_full_pairing_both_approve(self):
        sas_a, sas_b = self.exchange()
        self.assertRegex(sas_a, r"^\d{6}$")
        self.assertEqual(sas_a, sas_b)
        self.assertEqual(self.pb.state()["sas"], sas_b)
        key_a, key_b = self.pa.pending_key(ID_B), self.pb.pending_key(ID_A)
        self.assertEqual(len(key_a), 32)
        self.assertEqual(key_a, key_b)
        mac_a = self.pa.approve()
        self.assertTrue(self.pa.state()["mine_ok"])
        self.assertNothingStored()
        self.assertTrue(self.pb.on_confirm(ID_A, mac_a))
        self.assertTrue(self.pb.state()["peer_ok"])
        self.assertNothingStored()                       # B has not approved yet
        mac_b = self.pb.approve()                         # completes on B
        self.assertIsNone(self.pb.state())
        self.assertIsNone(self.store_a.get(ID_B))
        self.assertTrue(self.pa.on_confirm(ID_B, mac_b))  # completes on A
        self.assertIsNone(self.pa.state())
        ea, eb = self.store_a.get(ID_B), self.store_b.get(ID_A)
        self.assertEqual(ea["key"], eb["key"])
        self.assertEqual(ea["key"], key_a)
        self.assertEqual((ea["ip"], ea["port"], ea["name"]), (IP_B, PORT_B, "Portatile"))
        self.assertEqual((eb["ip"], eb["port"], eb["name"]), (IP_A, PORT_A, "Fisso"))
        self.assertIsNone(self.pa.pending_key(ID_B))
        self.assertIsNone(self.pb.pending_key(ID_A))

    def test_hello_refused_without_open_window(self):
        self.pb.open(ID_A, IP_A, PORT_A)
        self.assertIsNone(self.pa.on_hello(self.pb.make_hello(), IP_B))
        self.assertIsNone(self.pa.state())
        self.assertEqual(self.pa.fails(), 0)

    def test_hello_refused_when_targeted_at_other_id(self):
        self.pa.open("c" * 32)
        self.pb.open(ID_A, IP_A, PORT_A)
        self.assertIsNone(self.pa.on_hello(self.pb.make_hello(), IP_B))
        self.assertEqual(self.pa.state()["target"], "c" * 32)
        self.assertIsNone(self.pa.state()["sas"])

    def test_hello_refused_when_window_closed(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        self.clock.t += peers.PAIR_WINDOW + 1
        self.assertIsNone(self.pa.on_hello(self.pb.make_hello(), IP_B))

    def test_one_side_refuses(self):
        self.exchange()
        mac_a = self.pa.approve()
        self.pb.refuse()                                  # B's user says the codes differ
        self.assertIsNone(self.pb.state())
        self.assertEqual(self.pb.fails(), 1)
        self.assertFalse(self.pb.on_confirm(ID_A, mac_a))  # too late, attempt gone
        self.assertTrue(self.pa.on_cancel(ID_B))           # B tells A (signed /peer/cancel)
        self.assertIsNone(self.pa.state())
        self.assertNothingStored()

    def test_only_one_side_approves_then_timeout(self):
        self.exchange()
        self.pb.on_confirm(ID_A, self.pa.approve())
        self.clock.t += 121
        self.pa.expire()
        self.pb.expire()
        self.assertIsNone(self.pa.state())
        self.assertIsNone(self.pb.state())
        self.assertEqual(self.pa.fails(), 1)
        self.assertNothingStored()
        self.assertIsNone(self.pb.approve())

    def test_bad_confirm_mac_rejected(self):
        self.exchange()
        self.pb.approve()
        self.assertFalse(self.pb.on_confirm(ID_A, "00" * 32))
        self.assertFalse(self.pb.on_confirm(ID_A, 12))
        self.assertNothingStored()
        self.assertGreaterEqual(self.pb.fails(), 1)

    def test_own_role_mac_not_accepted_as_peer(self):
        """A's confirm reflected back to A must not count as B's approval."""
        self.exchange()
        mac_a = self.pa.approve()
        self.assertFalse(self.pa.on_confirm(ID_B, mac_a))
        self.assertNothingStored()

    def test_confirm_from_wrong_peer_rejected(self):
        self.exchange()
        mac_a = self.pa.approve()
        self.assertFalse(self.pb.on_confirm("c" * 32, mac_a))
        self.assertIsNone(self.pb.pending_key("c" * 32))

    def test_invalid_pub_rejected(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        hello = self.pb.make_hello()
        hello["pub"] = (1).to_bytes(384, "big").hex()
        self.assertIsNone(self.pa.on_hello(hello, IP_B))
        self.assertEqual(self.pa.fails(), 1)
        self.assertIsNone(self.pa.state()["sas"])
        # same on B's side for a bad reply
        reply = self.pa.on_hello(self.pb.make_hello(), IP_B)
        reply["pub"] = (1).to_bytes(384, "big").hex()
        self.assertIsNone(self.pb.on_hello_reply(reply))
        self.assertEqual(self.pb.fails(), 1)
        self.assertIsNone(self.pb.pending_key(ID_A))

    def test_malformed_hello_never_raises(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        good = self.pb.make_hello()
        bad = [None, 1, "x", [], {},
               dict(good, proto=2), dict(good, proto="1"), dict(good, id="F" * 32), dict(good, id=None),
               dict(good, port=0), dict(good, port=70000), dict(good, port=True), dict(good, port="8766"),
               dict(good, pub=good["pub"][:-2]), dict(good, pub=good["pub"].upper()), dict(good, pub=5),
               dict(good, pub=" " + good["pub"][1:]), dict(good, nonce="zz" * 16), dict(good, nonce="00" * 15),
               dict(good, name=123)]
        for m in bad:
            self.assertIsNone(self.pa.on_hello(m, IP_B))
            self.pa.resume()
            self.pa.open(ID_B)
        self.assertIsNone(self.pa.on_hello(good, None))
        self.pa.resume()
        self.pa.open(ID_B)
        self.assertIsNotNone(self.pa.on_hello(good, IP_B))

    def test_duplicate_hello_same_reply_other_hello_refused(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        hello = self.pb.make_hello()
        self.assertEqual(self.pb.make_hello(), hello)       # resends use the same values
        r1 = self.pa.on_hello(hello, IP_B)
        self.assertEqual(self.pa.on_hello(hello, IP_B), r1)
        other = peers.Pairing(peers.PeerStore(os.path.join(self.dir, "x.json")), ID_B, "Impostor", port=1)
        other.open(ID_A, IP_A, PORT_A)
        self.assertIsNone(self.pa.on_hello(other.make_hello(), "192.168.137.9"))
        self.assertEqual(self.pb.on_hello_reply(r1), self.pa.state()["sas"])

    def test_approve_before_key_returns_none(self):
        self.pa.open(ID_B)
        self.assertIsNone(self.pa.approve())
        self.assertIsNone(peers.Pairing(self.store_a, ID_A, "x").approve())

    def test_state_has_expected_fields(self):
        self.assertIsNone(self.pa.state())
        self.pa.open(ID_B)
        st = self.pa.state()
        self.assertEqual(set(st), {"target", "role", "sas", "mine_ok", "peer_ok", "until", "ip", "port"})
        self.assertEqual(st["until"], self.clock.t + peers.PAIR_WINDOW)

    def test_private_exponent_dropped_after_success(self):
        self.exchange()
        self.pb.on_confirm(ID_A, self.pa.approve())
        self.pa.on_confirm(ID_B, self.pb.approve())
        self.assertIsNone(self.pa._att)
        self.assertIsNone(self.pb._att)

    def test_open_other_target_replaces_without_failure(self):
        self.exchange()
        self.assertEqual(self.pa.open("0" * 32), "send")
        self.assertEqual(self.pa.state()["target"], "0" * 32)
        self.assertIsNone(self.pa.pending_key(ID_B))
        self.assertEqual(self.pa.fails(), 0)

    def test_open_invalid_target(self):
        self.assertIsNone(self.pa.open("nope"))
        self.assertIsNone(self.pa.open(ID_A))              # ourselves

    def test_thread_safe_state_calls(self):
        self.exchange()
        errs = []

        def run():
            try:
                for _ in range(200):
                    self.pa.state()
                    self.pa.pending_key(ID_B)
            except Exception as e:  # pragma: no cover
                errs.append(e)
        ts = [threading.Thread(target=run) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errs, [])


class RoleTests(PairingBase):
    def test_roles_by_id(self):
        self.assertEqual(self.pa.open(ID_B), "wait")
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")
        self.assertEqual(self.pa.state()["role"], "wait")
        self.assertEqual(self.pb.state()["role"], "send")
        self.assertIsNone(self.pa.make_hello())            # the waiting side never sends hello
        self.assertIsNone(self.pb.on_hello({"proto": 1}, IP_A))


class LockTests(PairingBase):
    def fail_once(self):
        self.pb.open(ID_A, IP_A, PORT_A)
        self.pb.refuse()

    def test_lock_after_3_failures(self):
        for _ in range(3):
            self.fail_once()
            self.clock.t += 10
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "locked")
        self.assertGreater(self.pb.locked(), self.clock.t)
        self.assertIsNone(self.pb.state())
        self.assertIsNone(self.pb.make_hello())
        self.clock.t += peers.PAIR_LOCK + 1
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")

    def test_failures_outside_window_do_not_lock(self):
        for _ in range(3):
            self.fail_once()
            self.clock.t += peers.PAIR_FAIL_WINDOW / 2 + 1
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")

    def test_lock_refuses_hello(self):
        self.pa.open(ID_B)
        for _ in range(3):
            self.pa.refuse()
            self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        self.assertIsNone(self.pa.on_hello(self.pb.make_hello(), IP_B))

    def test_resume_unlocks(self):
        for _ in range(3):
            self.fail_once()
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "locked")
        self.pb.resume()
        self.assertEqual(self.pb.locked(), 0)
        self.assertEqual(self.pb.fails(), 0)
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")


if __name__ == "__main__":
    unittest.main()
