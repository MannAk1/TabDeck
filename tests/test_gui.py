import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devices  # noqa: E402
import gui  # noqa: E402

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"


class GuiLogicTest(unittest.TestCase):
    def test_device_rows_order_and_active(self):
        t = [1000.0]
        s = devices.DeviceStore(os.path.join(tempfile.mkdtemp(), "d.json"), fresh_install=False, now=lambda: t[0])
        _, old = s.access(None, "10.0.0.1", "SM-T230")
        t[0] = 1100
        _, new = s.access(None, "10.0.0.2", UA)
        s.set_require(True)
        s.access(None, "10.0.0.3", UA)
        t[0] = 1105
        rows = gui.device_rows(s, t[0])
        self.assertEqual([r["kind"] for r in rows], ["pending", "approved", "approved"])
        self.assertEqual(rows[1]["id"], new)            # visto piu' di recente prima
        self.assertTrue(rows[1]["active"])               # 5 s fa
        self.assertFalse(rows[2]["active"])              # 105 s fa
        self.assertRegex(rows[0]["code"], r"^\d{4}$")

    def test_should_autoshow_once_per_minute(self):
        self.assertTrue(gui.should_autoshow(0, 1000))
        self.assertFalse(gui.should_autoshow(1000, 1059))
        self.assertTrue(gui.should_autoshow(1000, 1060))


class UndoTextTest(unittest.TestCase):
    def test_nothing_to_undo(self):
        self.assertEqual(gui.undo_text(None, 1000), "Nessuna modifica da annullare")

    def test_label_and_age(self):
        self.assertEqual(gui.undo_text({"label": "Tema → Notte", "t": 1000 - 130}, 1000),
                         "Ultima: Tema → Notte · 2 min fa")


def _row(i="a" * 32, name="Laptop", linked=False, online=True, trust=False, maybe_unlinked=False, ip="10.0.0.9"):
    return {"id": i, "name": name, "ip": ip, "linked": linked, "online": online, "trust": trust,
            "maybe_unlinked": maybe_unlinked}


def _st(sas="123456", mine_ok=False, role="send", until=1120.0, target="a" * 32):
    return {"target": target, "role": role, "sas": sas, "mine_ok": mine_ok, "peer_ok": False, "until": until,
            "ip": "10.0.0.9", "port": 8765}


def _acts(v):
    return [b[0] for b in v.buttons]


class PeerRowsViewTest(unittest.TestCase):
    def test_discovered_unlinked_has_collega(self):
        v = gui.peer_rows_view([_row()], None, 1000)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0].text, "Laptop")
        self.assertEqual(_acts(v[0]), ["Collega"])
        self.assertEqual(v[0].dot, "on")
        self.assertIsNone(v[0].trust)

    def test_linked_online_has_scollega_and_trust(self):
        v = gui.peer_rows_view([_row(linked=True, trust=True)], None, 1000)
        self.assertEqual(_acts(v[0]), ["Scollega"])
        self.assertEqual(v[0].dot, "on")
        self.assertIs(v[0].trust, True)
        self.assertEqual(v[0].trust_text, "Accetta i dispositivi approvati da questo PC")

    def test_linked_offline_dot_off_and_unlinked_note(self):
        v = gui.peer_rows_view([_row(linked=True, online=False, maybe_unlinked=True)], None, 1000)
        self.assertEqual(v[0].dot, "off")
        self.assertIn("non riconosce piu' questo collegamento", v[0].note)

    def test_name_truncated_to_40(self):
        v = gui.peer_rows_view([_row(name="x" * 80)], None, 1000)
        self.assertEqual(v[0].text, "x" * 40)

    def test_pairing_shows_code_and_buttons(self):
        v = gui.peer_rows_view([_row()], _st(), 1000)
        p = v[0]
        self.assertEqual(p.kind, "pair")
        self.assertEqual(p.code, "123 456")
        self.assertEqual(_acts(p), ["Approva", "Rifiuta"])
        self.assertIn("Approva solo se sull'altro PC c'e' lo stesso codice", p.text)
        self.assertIn("premi Rifiuta", p.text)
        self.assertEqual(p.countdown, "scade tra 120 s")
        self.assertEqual(gui.peer_rows_view([_row()], _st(), 1119.2)[0].countdown, "scade tra 1 s")
        self.assertEqual(gui.peer_rows_view([_row()], _st(), 1500)[0].countdown, "scade tra 0 s")
        # la riga dell'altro PC resta, senza Collega
        self.assertEqual(_acts(v[1]), [])

    def test_after_own_approval_shows_waiting(self):
        p = gui.peer_rows_view([_row()], _st(mine_ok=True), 1000)[0]
        self.assertEqual(p.kind, "pair")
        self.assertEqual(p.code, "123 456")
        self.assertIn("In attesa dell'approvazione sull'altro PC...", p.text)
        self.assertNotIn("Approva", _acts(p))

    def test_waiting_for_other_pc_before_code(self):
        p = gui.peer_rows_view([_row()], _st(sas=None), 1000)[0]
        self.assertIsNone(p.code)
        self.assertIn("In attesa dell'altro PC... premi Collega anche li'", p.text)

    def test_locked_shows_riprendi(self):
        v = gui.peer_rows_view([_row()], {"locked": 2000.0}, 1000)
        self.assertEqual(v[0].kind, "locked")
        self.assertEqual(v[0].text, "Collegamenti sospesi per troppi tentativi")
        self.assertEqual(_acts(v[0]), ["Riprendi"])
        # nessun Collega mentre e' sospeso
        self.assertEqual(_acts(v[1]), [])

    def test_empty(self):
        self.assertEqual(gui.peer_rows_view([], None, 1000), [])


if __name__ == "__main__":
    unittest.main()
