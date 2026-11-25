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

    def test_no_collega_anywhere_while_pairing(self):
        """I5a: one attempt at a time - Collega would silently replace it, so it is hidden on every row."""
        rows = [_row(), _row(i="b" * 32, name="Altro"), _row(i="c" * 32, name="Terzo", linked=True)]
        for st in (_st(), _st(sas=None), _st(mine_ok=True), _st(target="d" * 32)):
            v = gui.peer_rows_view(rows, st, 1000)
            self.assertNotIn("Collega", [a for p in v for a in _acts(p)], st)
            self.assertIn("Scollega", _acts(v[-1]))
        v = gui.peer_rows_view(rows, None, 1000)
        self.assertEqual([_acts(p) for p in v], [["Collega"], ["Collega"], ["Scollega"]])



A_ID, B_ID = "a" * 32, "b" * 32


def _sdata():
    return {"me": {"name": "Desktop"},
            "pcs": [{"id": A_ID, "name": "Laptop", "online": True}, {"id": B_ID, "name": "Muletto", "online": False}],
            "devices": [{"name": "Telefono", "where": "me", "also": [A_ID], "state": "active", "mine": True,
                         "id": "1" * 32},
                        {"name": "Tablet", "where": A_ID, "also": [], "state": "idle", "mine": False},
                        {"name": "Nuovo", "where": "me", "also": [], "state": "pending", "mine": True, "id": "2" * 32},
                        {"name": "Vecchio", "where": B_ID, "also": [], "state": "active", "mine": False}]}


def _box_of(shapes, text):
    """Il rettangolo che contiene il testo `text`."""
    t = [s for s in shapes if s[0] == "text" and s[3] == text]
    assert len(t) == 1, (text, t)
    x, y = t[0][1], t[0][2]
    boxes = [s for s in shapes if s[0] == "box" and s[1] <= x <= s[3] and s[2] <= y <= s[4]]
    assert len(boxes) == 1, boxes
    return boxes[0]


def _touch(seg, box):
    """Un estremo del segmento sta sul bordo del rettangolo."""
    _, x0, y0, x1, y1, _c = seg
    for x, y in ((x0, y0), (x1, y1)):
        if box[1] - 0.5 <= x <= box[3] + 0.5 and box[2] - 0.5 <= y <= box[4] + 0.5 and (
                abs(x - box[1]) < 0.6 or abs(x - box[3]) < 0.6 or abs(y - box[2]) < 0.6 or abs(y - box[4]) < 0.6):
            return True
    return False


class SchemaLayoutTest(unittest.TestCase):
    W, H = 600, 400

    def setUp(self):
        self.s = gui.schema_layout(_sdata(), self.W, self.H)

    def test_one_box_per_pc_and_device(self):
        boxes = [s for s in self.s if s[0] == "box"]
        self.assertEqual(len(boxes), 3 + 4)
        for name in ("Desktop", "Laptop", "Muletto"):
            _box_of(self.s, name)

    def test_device_under_where_with_solid_line(self):
        pc, dev = _box_of(self.s, "Laptop"), _box_of(self.s, "Tablet")
        self.assertTrue(pc[1] <= (dev[1] + dev[3]) / 2 <= pc[3])      # nella colonna di quel PC
        self.assertGreater(dev[2], pc[4])                              # sotto
        lines = [s for s in self.s if s[0] == "line" and _touch(s, dev)]
        self.assertTrue(lines)
        self.assertEqual(lines[0][5], gui.DIM)                         # inattivo
        me, tel = _box_of(self.s, "Desktop"), _box_of(self.s, "Telefono")
        self.assertTrue(me[1] <= (tel[1] + tel[3]) / 2 <= me[3])
        self.assertEqual([s for s in self.s if s[0] == "line" and _touch(s, tel)][0][5], gui.OK)
        self.assertEqual(_box_of(self.s, "Nuovo")[5], gui.WARN)

    def test_also_is_dashed_line_to_other_pc(self):
        tel, lap = _box_of(self.s, "Telefono"), _box_of(self.s, "Laptop")
        dashes = [s for s in self.s if s[0] == "dash"]
        self.assertEqual(len(dashes), 1)
        self.assertTrue(_touch(dashes[0], tel) and _touch(dashes[0], lap))

    def test_pc_lines_colors(self):
        me, lap, mul = _box_of(self.s, "Desktop"), _box_of(self.s, "Laptop"), _box_of(self.s, "Muletto")
        segs = [s for s in self.s if s[0] == "line"]
        self.assertTrue(any(s[5] == gui.OK and _touch(s, lap) and s[2] <= lap[2] and s[4] <= lap[2] for s in segs))
        self.assertTrue(any(s[5] == gui.ERR and _touch(s, mul) for s in segs))
        self.assertTrue(any(s[5] == gui.ERR and _touch(s, me) for s in segs))
        self.assertFalse(any(s[5] == gui.ERR and _touch(s, lap) for s in segs))

    def test_offline_peer_devices_dim_and_unreachable(self):
        mul, old = _box_of(self.s, "Muletto"), _box_of(self.s, "Vecchio")
        self.assertEqual(old[5], gui.DIM)                               # attivo, ma il PC non risponde
        texts = [s for s in self.s if s[0] == "text" and s[3] == "non raggiungibile"]
        self.assertTrue(any(old[1] <= t[1] <= old[3] and old[2] <= t[2] <= old[4] for t in texts))
        self.assertTrue(any(mul[1] <= t[1] <= mul[3] and mul[2] <= t[2] <= mul[4] for t in texts))
        for t in texts:
            self.assertEqual(t[4], gui.DIM)

    def _inside(self, shapes, w, h):
        for s in shapes:
            if s[0] == "text":
                pts = [(s[1], s[2])]
            else:
                pts = [(s[1], s[2]), (s[3], s[4])]
            for x, y in pts:
                self.assertTrue(0 <= x <= w and 0 <= y <= h, (s, w, h))

    def test_nothing_outside(self):
        self._inside(self.s, self.W, self.H)
        many = _sdata()
        many["devices"] += [{"name": "D%d" % i, "where": "me", "also": [B_ID], "state": "idle", "mine": True,
                             "id": "%032x" % i} for i in range(30)]
        many["pcs"] += [{"id": "%032x" % (100 + i), "name": "x" * 40, "online": True} for i in range(8)]
        for w, h in ((600, 400), (320, 200), (120, 90), (30, 20), (1, 1)):
            self._inside(gui.schema_layout(many, w, h), w, h)
        for h in range(40, 201, 2):
            for w in (200, 600):
                self._inside(gui.schema_layout(many, w, h), w, h)
        self.assertTrue(any(s[0] == "text" and s[3].startswith("+") for s in gui.schema_layout(many, 600, 400)))

    def test_checking_peer_is_grey_not_red(self):
        d = _sdata()
        d["pcs"][1]["checking"] = True
        s = gui.schema_layout(d, self.W, self.H)
        mul, old = _box_of(s, "Muletto"), _box_of(s, "Vecchio")
        self.assertEqual(mul[5], gui.DIM)
        self.assertEqual(old[5], gui.DIM)
        self.assertFalse(any(x[0] == "line" and x[5] == gui.ERR for x in s))
        self.assertTrue(any(x[0] == "line" and x[5] == gui.DIM and _touch(x, mul) and x[2] <= mul[2] for x in s))
        texts = [x for x in s if x[0] == "text" and x[3] == "verifica..."]
        self.assertTrue(any(mul[1] <= t[1] <= mul[3] and mul[2] <= t[2] <= mul[4] for t in texts))
        self.assertTrue(any(old[1] <= t[1] <= old[3] and old[2] <= t[2] <= old[4] for t in texts))
        self.assertFalse(any(x[0] == "text" and x[3] == "non raggiungibile" for x in s))

    def test_no_devices_message_and_names_truncated(self):
        d = {"me": {"name": "M" * 80}, "pcs": [], "devices": []}
        s = gui.schema_layout(d, 600, 400)
        self.assertTrue(any(x[0] == "text" and x[3] == "Nessun dispositivo ancora." for x in s))
        self.assertTrue(all(len(x[3]) <= 40 for x in s if x[0] == "text"))

    def test_hit_targets_only_for_device_boxes(self):
        tel = _box_of(self.s, "Telefono")
        data = _sdata()
        hits = gui.schema_targets(data, self.W, self.H)
        i = gui.schema_hit(hits, (tel[1] + tel[3]) / 2, (tel[2] + tel[4]) / 2)
        self.assertEqual(data["devices"][i]["name"], "Telefono")
        lap = _box_of(self.s, "Laptop")
        self.assertIsNone(gui.schema_hit(hits, (lap[1] + lap[3]) / 2, (lap[2] + lap[4]) / 2))
        self.assertIsNone(gui.schema_hit(hits, 0, 0))


if __name__ == "__main__":
    unittest.main()
