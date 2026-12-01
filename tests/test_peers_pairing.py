import hashlib
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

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
        """Both users click Collega; B sends hello (commit), A replies, B reveals. Returns (sas_a, sas_b)."""
        self.assertEqual(self.pa.open(ID_B), "wait")
        self.assertEqual(self.pb.open(ID_A, IP_A, PORT_A), "send")
        reply = self.pa.on_hello(self.pb.make_hello(), IP_B)
        self.assertIsNotNone(reply)
        reveal = self.pb.on_hello_reply(reply)
        self.assertIsNotNone(reveal)
        self.assertEqual(self.pa.on_reveal(reveal, IP_B), {"ok": True})
        sas_b = self.pb.on_reveal_reply({"ok": True})
        return self.pa.state()["sas"], sas_b

    def fail_with_key(self):
        """One counted failure on both sides: full exchange, then both refuse."""
        self.exchange()
        self.pa.refuse()
        self.pb.refuse()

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
        bad = (1).to_bytes(384, "big")
        nonce = b"\x07" * 16
        self.pa.open(ID_B)
        hello = {"proto": 1, "id": ID_B, "name": "x", "port": PORT_B, "commit": peers.commitment(ID_B, bad, nonce)}
        self.assertIsNotNone(self.pa.on_hello(hello, IP_B))
        self.assertIsNone(self.pa.on_reveal({"id": ID_B, "pub": bad.hex(), "nonce": nonce.hex()}, IP_B))
        self.assertEqual(self.pa.fails(), 1)                 # commit matches, the pub itself is invalid
        self.assertIsNone(self.pa.state()["sas"])
        self.assertIsNone(self.pa.pending_key(ID_B))
        # same on B's side for a bad reply
        self.pb.open(ID_A, IP_A, PORT_A)
        self.pb.make_hello()
        reply = {"proto": 1, "id": ID_A, "name": "Fisso", "pub": bad.hex(), "nonce": nonce.hex()}
        self.assertIsNone(self.pb.on_hello_reply(reply))
        self.assertEqual(self.pb.fails(), 1)
        self.assertIsNone(self.pb.pending_key(ID_A))
        self.assertIsNone(self.pb.make_reveal())

    def test_malformed_hello_never_raises(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        good = self.pb.make_hello()
        bad = [None, 1, "x", [], {},
               dict(good, proto=2), dict(good, proto="1"), dict(good, id="F" * 32), dict(good, id=None),
               dict(good, id=ID_B + "\n"),
               dict(good, port=0), dict(good, port=70000), dict(good, port=True), dict(good, port="8766"),
               dict(good, commit=good["commit"][:-2]), dict(good, commit=good["commit"].upper()),
               dict(good, commit=5), dict(good, commit=good["commit"] + "\n"), dict(good, commit=None),
               dict(good, name=123)]
        for m in bad:
            self.assertIsNone(self.pa.on_hello(m, IP_B))
        self.assertIsNone(self.pa.on_hello(good, None))
        self.assertEqual(self.pa.fails(), 0)                 # malformed: ignored, never counted
        self.assertIsNotNone(self.pa.on_hello(good, IP_B))

    def test_malformed_reveal_never_raises_nor_counts(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        good = self.pb.on_hello_reply(self.pa.on_hello(self.pb.make_hello(), IP_B))
        bad = [None, 1, "x", [], {}, dict(good, id="F" * 32), dict(good, id=None),
               dict(good, pub=good["pub"][:-2]), dict(good, pub=good["pub"].upper()), dict(good, pub=5),
               dict(good, pub=good["pub"] + "\n"), dict(good, nonce="zz" * 16), dict(good, nonce="00" * 15),
               dict(good, nonce=good["nonce"] + "\n")]
        for m in bad:
            self.assertIsNone(self.pa.on_reveal(m, IP_B))
        self.assertIsNone(self.pa.on_reveal(good, "192.168.137.9"))   # other IP than the hello
        self.assertEqual(self.pa.fails(), 0)
        self.assertIsNone(self.pa.state()["sas"])
        self.assertEqual(self.pa.on_reveal(good, IP_B), {"ok": True})

    def test_malformed_reply_never_raises(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        good = self.pa.on_hello(self.pb.make_hello(), IP_B)
        for m in [None, 1, "x", [], {}, dict(good, proto=2), dict(good, id=ID_A + "\n"), dict(good, name=1),
                  dict(good, pub=good["pub"] + "\n"), dict(good, nonce=None)]:
            self.assertIsNone(self.pb.on_hello_reply(m))
        self.assertEqual(self.pb.fails(), 0)
        self.assertIsNotNone(self.pb.on_hello_reply(good))
        for r in [None, {}, {"ok": 1}, {"ok": "true"}, []]:
            self.assertIsNone(self.pb.on_reveal_reply(r))
        self.assertIsNone(self.pb.state()["sas"])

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
        self.assertIsNone(self.pa.on_hello(other.make_hello(), IP_B))     # changed commit, same attempt
        self.assertIsNone(self.pa.on_hello(dict(hello, commit=other.make_hello()["commit"]), IP_B))
        self.assertEqual(self.pa.on_hello(hello, IP_B), r1)
        rev = self.pb.on_hello_reply(r1)
        self.assertEqual(self.pa.on_reveal(rev, IP_B), {"ok": True})
        self.assertEqual(self.pb.on_reveal_reply({"ok": True}), self.pa.state()["sas"])

    def test_hello_carries_only_a_commitment(self):
        self.pb.open(ID_A, IP_A, PORT_A)
        hello = self.pb.make_hello()
        self.assertEqual(set(hello), {"proto", "id", "name", "port", "commit"})
        a = self.pb._att
        self.assertEqual(hello["commit"], peers.commitment(ID_B, a["pub"], a["nonce"]))
        self.assertNotIn(a["pub"].hex(), repr(hello))
        self.assertNotIn(a["nonce"].hex(), repr(hello))
        self.assertIsNone(self.pb.make_reveal())             # nothing to reveal before A has answered

    def test_commitment_encoding(self):
        pub, n = b"\x05" * 384, b"\x09" * 16
        raw = b"tabdeck-commit-v1" + (32).to_bytes(2, "big") + ID_B.encode() + (384).to_bytes(2, "big") + pub + \
            (16).to_bytes(2, "big") + n
        self.assertEqual(peers.commitment(ID_B, pub, n), hashlib.sha256(raw).hexdigest())

    def test_sas_hidden_until_reveal_accepted(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        reveal = self.pb.on_hello_reply(self.pa.on_hello(self.pb.make_hello(), IP_B))
        self.assertIsNone(self.pa.state()["sas"])            # A: no key before the reveal
        self.assertIsNone(self.pa.pending_key(ID_B))
        self.assertIsNone(self.pa.approve())
        self.assertIsNone(self.pb.state()["sas"])            # B: key derived but not shown yet
        self.assertIsNone(self.pb.pending_key(ID_A))
        self.assertIsNone(self.pb.approve())
        self.assertEqual(self.pb.make_reveal(), reveal)
        self.assertEqual(self.pa.on_reveal(reveal, IP_B), {"ok": True})
        self.assertEqual(self.pa.on_reveal(reveal, IP_B), {"ok": True})   # idempotent resend
        sas_b = self.pb.on_reveal_reply({"ok": True})
        self.assertEqual(sas_b, self.pa.state()["sas"])
        self.assertEqual(self.pb.state()["sas"], sas_b)
        self.assertEqual(self.pb.on_reveal_reply({"ok": True}), sas_b)
        self.assertEqual(self.pa.pending_key(ID_B), self.pb.pending_key(ID_A))
        self.assertIsNone(self.pa._att["priv"])
        self.assertIsNone(self.pb._att["priv"])

    def test_reveal_before_hello_or_other_target_refused_without_failure(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        self.pb.make_hello()
        rev = self.pb._reveal_msg(self.pb._att)
        self.assertIsNone(self.pa.on_reveal(rev, IP_B))      # no hello yet
        self.assertIsNone(self.pa.on_reveal(dict(rev, id="c" * 32), IP_B))
        self.assertEqual(self.pa.fails(), 0)
        self.pa.open("c" * 32)                                # window towards another PC
        self.assertIsNone(self.pa.on_reveal(rev, IP_B))
        self.assertEqual(self.pa.fails(), 0)
        self.assertIsNone(self.pb.on_reveal({"id": ID_A}, IP_A))   # B never accepts reveals

    def test_reveal_not_matching_commit_rejected_and_counted(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        rev = self.pb.on_hello_reply(self.pa.on_hello(self.pb.make_hello(), IP_B))
        _, other_pub = peers.keypair()
        for wrong in (dict(rev, nonce="00" * 16), dict(rev, pub=other_pub.hex())):
            self.assertIsNone(self.pa.on_reveal(wrong, IP_B))
        self.assertEqual(self.pa.fails(), 2)
        self.assertIsNone(self.pa.state()["sas"])
        self.assertIsNone(self.pa.pending_key(ID_B))
        self.assertEqual(self.pa.on_reveal(rev, IP_B), {"ok": True})   # the real one still works

    def test_changed_reveal_after_key_refused_and_counted(self):
        sas_a, _ = self.exchange()
        rev = self.pb.make_reveal()
        self.assertIsNone(self.pa.on_reveal(dict(rev, nonce="00" * 16), IP_B))
        self.assertEqual(self.pa.fails(), 1)
        self.assertEqual(self.pa.state()["sas"], sas_a)      # the attempt keeps its key
        self.assertEqual(self.pa.on_reveal(rev, IP_B), {"ok": True})

    def test_changed_reply_refused_by_b(self):
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_A, PORT_A)
        reply = self.pa.on_hello(self.pb.make_hello(), IP_B)
        rev = self.pb.on_hello_reply(reply)
        self.assertEqual(self.pb.on_hello_reply(reply), rev)
        self.assertIsNone(self.pb.on_hello_reply(dict(reply, nonce="00" * 16)))

    def _fixed_randomness(self):
        """Fixed random stream for peers' keypairs and nonces (SHA-256 in counter mode): the run is repeatable, so the
        1-in-10^6 chance that two different codes coincide cannot turn into a CI failure. Nothing else changes."""
        count = [0]

        def token_bytes(n=32):
            out = b""
            while len(out) < n:
                count[0] += 1
                out += hashlib.sha256(b"td-mitm-test" + count[0].to_bytes(4, "big")).digest()
            return out[:n]

        def randbelow(n):
            return int.from_bytes(token_bytes((n.bit_length() + 7) // 8 + 16), "big") % n
        for name, fn in (("token_bytes", token_bytes), ("randbelow", randbelow)):
            p = mock.patch.object(peers.secrets, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_mitm_cannot_grind_matching_codes(self):
        """M sits between A and B (e.g. it won the discovery race). It runs one honest-looking pairing with A
        (pretending to be B) and one with B (pretending to be A). It can compute SAS_A before talking to B, but
        must choose its reply to B before B reveals pubB/nonceB, and B accepts only its first reply."""
        self._fixed_randomness()
        store_m = peers.PeerStore(os.path.join(self.dir, "m.json"), now=self.clock)
        m_as_b = peers.Pairing(store_m, ID_B, "Portatile", now=self.clock, port=PORT_B)
        m_as_a = peers.Pairing(store_m, ID_A, "Fisso", now=self.clock, port=PORT_A)
        IP_M = "192.168.137.9"
        self.pa.open(ID_B)
        self.pb.open(ID_A, IP_M, PORT_A)
        m_as_b.open(ID_A, IP_A, PORT_A)
        m_as_a.open(ID_B)
        # leg M <-> A: M knows SAS_A as soon as A answers
        rev_m = m_as_b.on_hello_reply(self.pa.on_hello(m_as_b.make_hello(), IP_M))
        self.assertEqual(self.pa.on_reveal(rev_m, IP_M), {"ok": True})
        sas_a = m_as_b.on_reveal_reply({"ok": True})
        self.assertEqual(sas_a, self.pa.state()["sas"])
        # leg B <-> M: all M sees from B before replying is a hash commitment
        hello_b = self.pb.make_hello()
        self.assertNotIn("pub", hello_b)
        self.assertNotIn("nonce", hello_b)
        reply_m = m_as_a.on_hello(hello_b, IP_B)
        rev_b = self.pb.on_hello_reply(reply_m)
        self.assertIsNotNone(rev_b)
        # now that nonceB is out, grinding M's reply is useless: B refuses every other reply
        base = int(reply_m["nonce"], 16)
        for k in range(1, 100001):
            self.assertIsNone(self.pb.on_hello_reply(dict(reply_m, nonce="%032x" % ((base + k) % (1 << 128)))))
        # and B's real reveal can't be swapped on A's leg either (A already holds M's commit)
        self.assertIsNone(self.pa.on_reveal(rev_b, IP_B))
        self.assertEqual(m_as_a.on_reveal(rev_b, IP_B), {"ok": True})
        sas_b = self.pb.on_reveal_reply({"ok": True})
        self.assertEqual(sas_b, m_as_a.state()["sas"])
        self.assertNotEqual(sas_a, sas_b)                    # with this fixed stream the two legs get different codes

    def test_refuse_before_key_not_counted(self):
        self.pa.open(ID_B)
        self.assertTrue(self.pa.refuse())
        self.pb.open(ID_A, IP_A, PORT_A)
        self.pa.open(ID_B)
        self.pa.on_hello(self.pb.make_hello(), IP_B)         # hello received, still no key on A
        self.assertTrue(self.pa.refuse())
        self.assertTrue(self.pb.refuse())
        self.assertEqual((self.pa.fails(), self.pb.fails()), (0, 0))
        self.pa.open(ID_B)
        self.clock.t += peers.PAIR_WINDOW + 1                # timeout without a key: not counted either
        self.pa.expire()
        self.assertIsNone(self.pa.state())
        self.assertEqual(self.pa.fails(), 0)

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
        self.fail_with_key()
        self.pa.resume()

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
        for _ in range(3):
            self.fail_with_key()
            self.pb.resume()
        self.assertEqual(self.pa.open(ID_B), "locked")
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
