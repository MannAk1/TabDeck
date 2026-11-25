import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devices  # noqa: E402

UA_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
UA_TAB = "Mozilla/5.0 (Linux; Android 4.4.2; SM-T230 Build/KOT49H) AppleWebKit/537.36 Chrome/81.0 Safari/537.36"
UA_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"


class DeviceStoreTest(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.path = os.path.join(tempfile.mkdtemp(), "devices.json")

    def store(self, fresh=True):
        return devices.DeviceStore(self.path, fresh_install=fresh, now=lambda: self.t[0])

    def on(self):
        s = self.store()
        s.set_require(True)
        return s

    def test_defaults_existing_install(self):
        self.assertFalse(self.store(fresh=False).require)
        os.remove(self.path) if os.path.exists(self.path) else None
        self.assertTrue(self.store(fresh=True).require)

    def test_admit_approves_directly_with_name(self):
        s = self.on()
        d, i = s.admit(None, "1.2.3.4", UA_WIN, "Questo PC")
        self.assertEqual(d, "ok")
        self.assertTrue(s.is_approved(i))
        self.assertEqual(s.pending(), [])
        self.assertEqual([x["name"] for x in s.approved()], ["Questo PC"])

    def test_require_off_auto_approves(self):
        s = self.store(fresh=False)
        d, i = s.access(None, "1.2.3.4", UA_TAB)
        self.assertEqual(d, "ok")
        self.assertTrue(devices.valid_id(i))
        self.assertTrue(s.is_approved(i))

    def test_require_on_unknown_is_pending_with_code(self):
        s = self.on()
        d, i = s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertEqual(d, "pending")
        self.assertRegex(s.code_of(i), r"^\d{4}$")

    def test_one_pending_per_ip(self):
        s = self.on()
        _, a = s.access(None, "1.2.3.4", UA_IPHONE)
        code = s.code_of(a)
        d, b = s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertEqual(d, "pending")
        self.assertEqual(len(s.pending()), 1)
        self.assertEqual(s.code_of(b), code)

    def test_pending_expires_after_2_min(self):
        s = self.on()
        s.access(None, "1.2.3.4", UA_IPHONE)
        self.t[0] += 121
        self.assertEqual(s.pending(), [])
        d, _ = s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertEqual(d, "pending")
        self.assertEqual(len(s.pending()), 1)

    def test_refuse_blocks_ip_and_id_10_min(self):
        s = self.on()
        _, i = s.access(None, "1.2.3.4", UA_IPHONE)
        s.refuse(i)
        self.assertEqual(s.access(i, "1.2.3.4", UA_IPHONE)[0], "refused")
        self.assertEqual(s.access(None, "1.2.3.4", UA_IPHONE)[0], "refused")
        self.assertEqual(s.access(i, "1.2.3.9", UA_IPHONE)[0], "refused")
        self.t[0] += 601
        self.assertEqual(s.access(None, "1.2.3.4", UA_IPHONE)[0], "pending")

    def test_lockdown_after_3_refusals(self):
        s = self.on()
        for n in range(3):
            _, i = s.access(None, "1.2.3.%d" % n, UA_IPHONE)
            s.refuse(i)
            self.t[0] += 60
        self.assertEqual(s.access(None, "1.2.3.50", UA_IPHONE)[0], "locked")
        self.assertGreater(s.locked_until, self.t[0])
        s.resume()
        self.assertEqual(s.access(None, "1.2.3.50", UA_IPHONE)[0], "pending")

    def test_lockdown_ends_after_30_min(self):
        s = self.on()
        for n in range(3):
            _, i = s.access(None, "1.2.3.%d" % n, UA_IPHONE)
            s.refuse(i)
        self.t[0] += 30 * 60 + 1
        self.assertEqual(s.access(None, "1.2.3.50", UA_IPHONE)[0], "pending")

    def test_approved_still_ok_during_lockdown(self):
        s = self.on()
        _, ok = s.access(None, "1.2.3.200", UA_TAB)
        s.approve(ok)
        for n in range(3):
            _, i = s.access(None, "1.2.3.%d" % n, UA_IPHONE)
            s.refuse(i)
        self.assertEqual(s.access(ok, "1.2.3.200", UA_TAB)[0], "ok")

    def test_approve_remove_rename_persist(self):
        s = self.on()
        _, i = s.access(None, "1.2.3.4", UA_TAB)
        s.approve(i)
        s.rename(i, "Tablet")
        s2 = self.store()
        self.assertTrue(s2.is_approved(i))
        self.assertEqual([d["name"] for d in s2.approved()], ["Tablet"])
        s2.remove(i)
        self.assertFalse(self.store().is_approved(i))

    def test_last_flush_throttled(self):
        s = self.store(fresh=False)
        _, i = s.access(None, "1.2.3.4", UA_TAB)
        with open(self.path, encoding="utf-8") as f:
            before = f.read()
        self.t[0] += 10
        s.access(i, "1.2.3.4", UA_TAB)
        s.flush()
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.t[0] += 61
        s.access(i, "1.2.3.4", UA_TAB)
        s.flush()
        with open(self.path, encoding="utf-8") as f:
            self.assertNotEqual(f.read(), before)

    def test_fresh_default_survives_restart(self):
        self.assertTrue(self.store(fresh=True).require)
        self.assertTrue(self.store(fresh=False).require)     # dopo il riavvio token.txt esiste gia'

    def test_revoke_all(self):
        s = self.store(fresh=False)
        _, i = s.access(None, "1.2.3.4", UA_TAB)
        s.revoke_all()
        self.assertFalse(s.is_approved(i))
        self.assertEqual(self.store(fresh=False).approved(), [])

    def test_ua_name(self):
        self.assertEqual(devices.ua_name(UA_IPHONE), "iPhone")
        self.assertEqual(devices.ua_name(UA_TAB), "SM-T230")
        self.assertEqual(devices.ua_name(UA_WIN), "PC Windows")
        self.assertEqual(devices.ua_name(""), "Dispositivo")

    def test_corrupt_file_starts_empty(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        s = self.store(fresh=False)
        self.assertEqual(s.approved(), [])
        self.assertFalse(s.require)

    def test_invalid_id_gets_new_one(self):
        s = self.store(fresh=False)
        d, i = s.access("../evil", "1.2.3.4", UA_TAB)
        self.assertEqual(d, "ok")
        self.assertTrue(re.match(r"^[0-9a-f]{32}$", i))

    def test_on_change_called(self):
        s = self.on()
        hits = []
        s.on_change = lambda: hits.append(1)
        s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertTrue(hits)

    def test_reconnect_with_new_id_replaces_old_entry(self):
        s = self.store(fresh=False)
        _, a = s.access(None, "1.2.3.4", UA_TAB)
        s.rename(a, "Tablet")
        self.t[0] += 50
        _, b = s.access(None, "1.2.3.4", UA_TAB)      # cookie perso: nuovo ID, stesso browser e IP
        self.assertNotEqual(a, b)
        self.assertEqual([(x["id"], x["name"]) for x in s.approved()], [(b, "Tablet")])
        self.assertFalse(s.is_approved(a))

    def test_approve_replaces_old_entry_same_browser_ip(self):
        s = self.on()
        _, a = s.access(None, "1.2.3.4", UA_IPHONE)
        s.approve(a)
        _, b = s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertEqual(s.access(b, "1.2.3.4", UA_IPHONE)[0], "pending")   # resta da approvare: sicurezza uguale
        self.assertEqual(len(s.approved()), 1)
        s.approve(b)
        self.assertEqual([x["id"] for x in s.approved()], [b])

    def test_admit_reuses_this_pc_entry(self):
        s = self.on()
        s.admit(None, "1.2.3.4", UA_WIN, "Questo PC")
        _, b = s.admit(None, "1.2.3.4", UA_WIN, "Questo PC")
        self.assertEqual([x["id"] for x in s.approved()], [b])

    def test_different_ip_or_browser_kept(self):
        s = self.store(fresh=False)
        s.access(None, "1.2.3.4", UA_TAB)
        s.access(None, "1.2.3.5", UA_TAB)
        s.access(None, "1.2.3.4", UA_IPHONE)
        self.assertEqual(len(s.approved()), 3)

    # --- arrivati da un altro PC ---
    PEER, PEER2 = "b" * 32, "c" * 32
    REF, REF2 = "1" * 32, "2" * 32

    def test_admit_via_reuses_id_by_ref(self):
        s = self.on()
        a = s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertTrue(s.is_approved(a))
        self.assertEqual(s.find_via(self.PEER, self.REF), a)
        self.t[0] += 5
        self.assertEqual(s.admit_via("1.2.3.9", UA_IPHONE, "iPhone", self.PEER, self.REF), a)
        self.assertEqual(len(s.approved()), 1)
        row = s.approved()[0]
        self.assertEqual((row["via"], row["ref"], row["ip"]), (self.PEER, self.REF, "1.2.3.9"))
        self.assertNotEqual(s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF2), a)

    def test_pend_via_then_approve_keeps_ref(self):
        s = self.on()
        i = s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertEqual(s.access(i, "1.2.3.4", UA_IPHONE)[0], "pending")
        self.assertRegex(s.code_of(i), r"^\d{4}$")
        self.assertIsNone(s.find_via(self.PEER, self.REF))
        self.assertEqual(s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF), i)
        self.assertEqual(len(s.pending()), 1)
        self.assertTrue(s.approve(i))
        self.assertEqual(s.find_via(self.PEER, self.REF), i)
        self.assertEqual(s.access(i, "1.2.3.4", UA_IPHONE)[0], "ok")
        s2 = self.store()                       # survives a restart
        self.assertEqual(s2.find_via(self.PEER, self.REF), i)
        self.assertEqual(s2.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF), i)

    def test_via_device_not_merged_with_local_same_ua_ip(self):
        s = self.store(fresh=False)
        _, loc = s.access(None, "1.2.3.4", UA_IPHONE)
        v = s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertNotEqual(v, loc)
        self.assertEqual(sorted(x["id"] for x in s.approved()), sorted([loc, v]))
        _, loc2 = s.access(None, "1.2.3.4", UA_IPHONE)      # a new local id replaces only the local one
        self.assertEqual(sorted(x["id"] for x in s.approved()), sorted([loc2, v]))
        v2 = s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER2, self.REF)   # other peer: distinct
        self.assertEqual(len(s.approved()), 3)
        self.assertNotEqual(v2, v)

    def test_find_via_other_peer_none(self):
        s = self.on()
        s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertIsNone(s.find_via(self.PEER2, self.REF))
        self.assertIsNone(s.find_via(self.PEER, self.REF2))
        self.assertIsNone(s.find_via(None, None))

    def test_via_ref_validated(self):
        s = self.on()
        for via, ref in (("x", self.REF), (self.PEER, "x"), (None, self.REF), (self.PEER, None), (self.PEER, "A" * 32)):
            with self.assertRaises(ValueError):
                s.admit_via("1.2.3.4", UA_IPHONE, "iPhone", via, ref)
            with self.assertRaises(ValueError):
                s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", via, ref)

    def test_local_rows_have_no_via_and_old_files_load(self):
        s = self.store(fresh=False)
        s.access(None, "1.2.3.4", UA_TAB)
        self.assertEqual([(x["via"], x["ref"]) for x in s.approved()], [(None, None)])
        old = "e" * 32
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"require": True, "devices": {old: {"name": "Old", "ua": "u", "ip": "1.1.1.1", "added": 1, "last": 2}}}, f)
        s = self.store()
        self.assertEqual([(x["id"], x["via"], x["ref"]) for x in s.approved()], [(old, None, None)])

    def test_pending_local_at_same_ip_does_not_inherit_via(self):
        s = self.on()
        s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        _, loc = s.access(None, "1.2.3.4", UA_IPHONE)       # same IP: same request, local device now
        self.assertTrue(s.approve(loc))
        self.assertIsNone(s.find_via(self.PEER, self.REF))
        self.assertEqual([x["via"] for x in s.approved()], [None])

    def test_pend_via_respects_refuse(self):
        s = self.on()
        i = s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        s.refuse(i)
        j = s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertEqual(s.pending(), [])
        self.assertIsNone(s.code_of(j))

    def test_pend_via_same_device_new_ip_keeps_one_pending(self):
        s = self.on()
        i = s.pend_via("1.2.3.4", UA_IPHONE, "iPhone", self.PEER, self.REF)
        self.assertEqual(s.pend_via("1.2.3.9", UA_IPHONE, "iPhone", self.PEER, self.REF), i)
        self.assertEqual([(x["id"], x["ip"]) for x in s.pending()], [(i, "1.2.3.9")])


if __name__ == "__main__":
    unittest.main()
