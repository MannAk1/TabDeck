import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import peers  # noqa: E402

DEV = "d" * 32
UA_IPHONE17 = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1"
UA_IPHONE18 = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1"
UA_ANDROID = "Mozilla/5.0 (Linux; Android 4.4.2; SM-T230 Build/KOT49H) AppleWebKit/537.36 Chrome/81.0 Safari/537.36"
IP = "192.168.137.7"


class TicketTest(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.tk = peers.Tickets(now=lambda: self.t[0])

    def issue(self, **kw):
        a = dict(dev_id=DEV, ip=IP, family="iPhone", tab="audio", local={"vol": 3})
        a.update(kw)
        return self.tk.issue(a["dev_id"], a["ip"], a["family"], a["tab"], a["local"])

    def test_ticket_single_use(self):
        k = self.issue()
        self.assertRegex(k, r"^[0-9a-f]{32}$")
        self.assertEqual(self.tk.consume(k, IP, UA_IPHONE17),
                         {"dev": DEV, "tab": "audio", "local": {"vol": 3}, "peer": None})
        self.assertIsNone(self.tk.consume(k, IP, UA_IPHONE17))

    def test_ticket_expires_30s(self):
        k = self.issue()
        self.t[0] += 31
        self.assertIsNone(self.tk.consume(k, IP, UA_IPHONE17))
        k2 = self.issue()
        self.t[0] += 29
        self.assertIsNotNone(self.tk.consume(k2, IP, UA_IPHONE17))

    def test_expired_tickets_purged(self):
        self.issue()
        self.t[0] += 31
        self.issue()
        self.assertEqual(len(self.tk._t), 1)

    def test_ticket_wrong_ip_burns(self):
        k = self.issue()
        self.assertIsNone(self.tk.consume(k, "192.168.137.8", UA_IPHONE17))
        self.assertIsNone(self.tk.consume(k, IP, UA_IPHONE17))

    def test_ticket_wrong_family_burns(self):
        k = self.issue()
        self.assertIsNone(self.tk.consume(k, IP, UA_ANDROID))
        self.assertIsNone(self.tk.consume(k, IP, UA_IPHONE17))

    def test_ticket_family_not_raw_ua(self):
        k = self.issue()
        self.assertIsNotNone(self.tk.consume(k, IP, UA_IPHONE18))   # other iOS version, same family
        k = self.issue()
        self.assertIsNone(self.tk.consume(k, IP, UA_ANDROID))

    def test_unknown_or_bad_ticket(self):
        for bad in (None, "", "x", 5, "0" * 32):
            self.assertIsNone(self.tk.consume(bad, IP, UA_IPHONE17))

    def test_local_is_copied(self):
        loc = {"vol": 3}
        k = self.tk.issue(DEV, IP, "iPhone", "audio", loc)
        loc["vol"] = 99
        self.assertEqual(self.tk.consume(k, IP, UA_IPHONE17)["local"], {"vol": 3})

    def test_ticket_records_peer(self):
        peer = "e" * 32
        k = self.tk.issue(DEV, IP, "iPhone", None, {}, peer=peer)
        self.assertEqual(self.tk.consume(k, IP, UA_IPHONE17)["peer"], peer)

    def test_bad_dev_id_rejected(self):
        with self.assertRaises(ValueError):
            self.tk.issue("nope", IP, "iPhone", "audio", {})


if __name__ == "__main__":
    unittest.main()
