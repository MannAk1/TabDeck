import hashlib
import hmac
import os
import random
import re
import secrets
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import peers  # noqa: E402

ID_A, ID_B = "a" * 32, "b" * 32


def _miller_rabin(n, rounds=20):
    if n < 4:
        return n in (2, 3)
    if n % 2 == 0:
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    rng = random.Random(1234)
    for _ in range(rounds):
        a = rng.randrange(2, n - 2)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _exchange(id_a, id_b):
    """A e B si scambiano le chiavi pubbliche: ritorna (key_a, key_b, sas_a, sas_b)."""
    pa, ua = peers.keypair()
    pb, ub = peers.keypair()
    na, nb = secrets.token_bytes(16), secrets.token_bytes(16)
    ka = peers.derive_key(peers.shared(pa, ub), id_a, id_b, na, nb)
    kb = peers.derive_key(peers.shared(pb, ua), id_a, id_b, na, nb)
    tr = peers.transcript(id_a, id_b, ua, ub, na, nb)
    return ka, kb, peers.sas(ka, tr), peers.sas(kb, tr)


class PrimeTest(unittest.TestCase):
    def test_prime_is_ffdhe3072(self):
        p = peers.FFDHE3072_P
        self.assertEqual(p.bit_length(), 3072)
        h = "%X" % p
        self.assertTrue(h.startswith("FFFFFFFFFFFFFFFFADF85458A2BB4A9A"))
        self.assertTrue(h.endswith("FFFFFFFFFFFFFFFF"))
        q = (p - 1) // 2
        self.assertTrue(_miller_rabin(p, 20))
        self.assertTrue(_miller_rabin(q, 20))
        self.assertEqual(pow(2, q, p), 1)
        self.assertEqual(peers.G, 2)


class ExchangeTest(unittest.TestCase):
    def test_both_sides_same_key_and_sas(self):
        ka, kb, sa, sb = _exchange(ID_A, ID_B)
        self.assertEqual(ka, kb)
        self.assertEqual(len(ka), 32)
        self.assertEqual(sa, sb)
        self.assertRegex(sa, r"^\d{6}$")

    def test_mitm_gives_different_sas(self):
        differ = 0
        for _ in range(5):
            pa, ua = peers.keypair()
            pb, ub = peers.keypair()
            pm1, um1 = peers.keypair()   # M verso A (si finge B)
            pm2, um2 = peers.keypair()   # M verso B (si finge A)
            na, nb = secrets.token_bytes(16), secrets.token_bytes(16)
            # A riceve um1 al posto di ub
            ka = peers.derive_key(peers.shared(pa, um1), ID_A, ID_B, na, nb)
            sa = peers.sas(ka, peers.transcript(ID_A, ID_B, ua, um1, na, nb))
            # B riceve um2 al posto di ua
            kb = peers.derive_key(peers.shared(pb, um2), ID_A, ID_B, na, nb)
            sb = peers.sas(kb, peers.transcript(ID_A, ID_B, um2, ub, na, nb))
            if sa != sb:
                differ += 1
        self.assertGreaterEqual(differ, 4)

    def test_valid_pub_rejects(self):
        p = peers.FFDHE3072_P
        self.assertFalse(peers.valid_pub(b"\0" * 383 + b"\1"))
        self.assertFalse(peers.valid_pub((p - 1).to_bytes(384, "big")))
        self.assertFalse(peers.valid_pub(p.to_bytes(384, "big")))
        self.assertFalse(peers.valid_pub(b"\5" * 383))
        self.assertFalse(peers.valid_pub(b"\0" * 384))
        self.assertFalse(peers.valid_pub("x" * 384))
        _, pub = peers.keypair()
        self.assertEqual(len(pub), 384)
        self.assertTrue(peers.valid_pub(pub))
        priv, _ = peers.keypair()
        with self.assertRaises(ValueError):
            peers.shared(priv, b"\0" * 383 + b"\1")

    def test_transcript_length_prefixed(self):
        u, n = b"\1" * 384, b"\2" * 16
        self.assertNotEqual(peers.transcript("ab", "c", u, u, n, n),
                            peers.transcript("a", "bc", u, u, n, n))
        tr = peers.transcript(ID_A, ID_B, u, u, n, n)
        self.assertTrue(tr.startswith(b"tabdeck-pair-v1\x00\x20" + b"a" * 32))

    def test_hkdf_rfc5869_case1(self):
        ikm = bytes.fromhex("0b" * 22)
        salt = bytes.fromhex("000102030405060708090a0b0c")
        info = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")
        okm = peers.hkdf(ikm, salt, info, 42)
        self.assertEqual(okm.hex(), "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
                                    "34007208d5b887185865")

    def test_derive_key_matches_spec(self):
        sh = b"\7" * 384
        na, nb = b"\1" * 16, b"\2" * 16
        want = peers.hkdf(sh, na + nb, b"tabdeck-peer-v1" + ID_A.encode() + ID_B.encode(), 32)
        self.assertEqual(peers.derive_key(sh, ID_A, ID_B, na, nb), want)

    def test_sas_matches_spec(self):
        key, tr = b"k" * 32, b"transcript"
        d = hmac.new(key, b"sas" + tr, hashlib.sha256).digest()
        self.assertEqual(peers.sas(key, tr), "%06d" % (int.from_bytes(d[:8], "big") % 10 ** 6))


class SigTest(unittest.TestCase):
    def test_sig_skew_and_replay(self):
        t = [1000.0]
        chk = peers.SigCheck(lambda: t[0])
        key, other = b"k" * 32, b"x" * 32
        body = b'{"a":1}'
        P = "/peer/status"
        s = peers.sign(key, "POST", P, 1000, body, ID_B, ID_A)
        self.assertRegex(s, r"^[0-9a-f]{64}$")
        self.assertTrue(chk.ok(key, "POST", P, 1000, body, s, ID_B, ID_A))
        self.assertFalse(chk.ok(key, "POST", P, 1000, body, s, ID_B, ID_A))   # replay
        old = peers.sign(key, "POST", P, 1000 - 121, body, ID_B, ID_A)
        self.assertFalse(chk.ok(key, "POST", P, 1000 - 121, body, old, ID_B, ID_A))
        fut = peers.sign(key, "POST", P, 1000 + 120, body, ID_B, ID_A)
        self.assertTrue(chk.ok(key, "POST", P, 1000 + 120, body, fut, ID_B, ID_A))
        w = peers.sign(other, "POST", P, 1000, b"x", ID_B, ID_A)
        self.assertFalse(chk.ok(key, "POST", P, 1000, b"x", w, ID_B, ID_A))
        # firma giusta ma corpo/percorso/metodo cambiati
        s2 = peers.sign(key, "GET", "/peer/a", 1000, b"", ID_B, ID_A)
        self.assertFalse(chk.ok(key, "GET", "/peer/b", 1000, b"", s2, ID_B, ID_A))
        self.assertFalse(chk.ok(key, "POST", "/peer/a", 1000, b"", s2, ID_B, ID_A))
        self.assertFalse(chk.ok(key, "GET", "/peer/a", 1000, b"1", s2, ID_B, ID_A))
        self.assertFalse(chk.ok(key, "GET", "/peer/a", 1000, b"", "zz", ID_B, ID_A))
        # dopo 121 s la cache si svuota, ma la vecchia firma fallisce comunque sullo scarto
        t[0] = 1121.0
        self.assertFalse(chk.ok(key, "POST", P, 1000, body, s, ID_B, ID_A))
        self.assertNotIn(s, chk._seen)

    def test_reflected_request_rejected(self):
        key, body, P = b"k" * 32, b"{}", "/peer/status"
        s = peers.sign(key, "POST", P, 1000, body, ID_A, ID_B)   # A -> B
        # rimandata ad A (che non l'ha mai vista): chi la riceve controlla sender=X-Peer, receiver=se stesso
        a_side = peers.SigCheck(lambda: 1000.0)
        self.assertFalse(a_side.ok(key, "POST", P, 1000, body, s, ID_B, ID_A))
        self.assertFalse(a_side.ok(key, "POST", P, 1000, body, s, ID_A, ID_A))
        self.assertFalse(a_side.ok(key, "POST", P, 1000, body, s, ID_B, ID_B))
        self.assertTrue(peers.SigCheck(lambda: 1000.0).ok(key, "POST", P, 1000, body, s, ID_A, ID_B))
        self.assertNotEqual(s, peers.sign(key, "POST", P, 1000, body, ID_B, ID_A))

    def test_sign_rejects_non_int_ts(self):
        for ts in (1000.5, "1000", None, True):
            with self.assertRaises(TypeError):
                peers.sign(b"k" * 32, "GET", "/p", ts, b"", ID_A, ID_B)

    def test_sign_message_matches_spec(self):
        key = b"k" * 32
        msg = b"\n".join([b"POST", b"/peer/x", b"1000", ID_A.encode(), ID_B.encode(), b"BODY"])
        self.assertEqual(peers.sign(key, "POST", "/peer/x", 1000, b"BODY", ID_A, ID_B),
                         hmac.new(key, msg, hashlib.sha256).hexdigest())

    def test_dev_tag_stable_and_keyed(self):
        d = "c" * 32
        t1 = peers.dev_tag(b"k" * 32, d)
        self.assertRegex(t1, r"^[0-9a-f]{32}$")
        self.assertEqual(t1, peers.dev_tag(b"k" * 32, d))
        self.assertNotEqual(t1, peers.dev_tag(b"j" * 32, d))
        self.assertNotEqual(t1, peers.dev_tag(b"k" * 32, "d" * 32))


class ConstTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(peers.PROTO, 1)
        self.assertEqual(peers.PAIR_WINDOW, 120)
        self.assertEqual((peers.PAIR_FAILS, peers.PAIR_FAIL_WINDOW, peers.PAIR_LOCK), (3, 600, 1800))
        self.assertEqual(peers.SIG_SKEW, 120)
        self.assertEqual(peers.TICKET_TTL, 30)
        self.assertEqual(peers.PEER_TIMEOUT, 3.0)
        self.assertEqual(peers.PROBE_TIMEOUT, 0.4)


if __name__ == "__main__":
    unittest.main()
