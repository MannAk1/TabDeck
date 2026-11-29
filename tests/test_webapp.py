import json
import os
import re
import socket
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tabdeck  # noqa: E402

TOKEN = "W" * 24


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class WebAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = tabdeck.PORT
        tabdeck.PORT = _free_port()
        cls.srv, _ = tabdeck.start_server("127.0.0.1", TOKEN)
        cls.base = "http://127.0.0.1:%d" % tabdeck.PORT

    @classmethod
    def tearDownClass(cls):
        tabdeck.stop_server(cls.srv)
        tabdeck.PORT = cls.old

    def test_manifest_needs_token(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/manifest.json", timeout=5)
        self.assertEqual(e.exception.code, 403)

    def test_manifest_with_token(self):
        with urllib.request.urlopen(self.base + "/manifest.json?t=" + TOKEN, timeout=5) as r:
            self.assertIn("manifest+json", r.headers.get("Content-Type"))
            m = json.loads(r.read())
        self.assertEqual(m["display"], "fullscreen")
        self.assertEqual(m["start_url"], "/?t=" + TOKEN)
        self.assertTrue(any(i["sizes"] == "512x512" for i in m["icons"]))

    def test_icons_are_public_png(self):
        for path in ("/apple-touch-icon.png", "/icon-512.png"):
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                self.assertEqual(r.headers.get("Content-Type"), "image/png")
                self.assertEqual(r.read(8), b"\x89PNG\r\n\x1a\n")

    def test_page_links_manifest(self):
        with urllib.request.urlopen(self.base + "/?t=" + TOKEN, timeout=10) as r:
            body = r.read().decode("utf-8")
        self.assertIn('rel="manifest" href="/manifest.json?t=%s"' % TOKEN, body)
        self.assertIn('name="apple-mobile-web-app-capable" content="yes"', body)

    def test_page_has_pc_switch_ui_and_no_open_slots(self):
        with urllib.request.urlopen(self.base + "/?t=" + TOKEN, timeout=10) as r:
            body = r.read().decode("utf-8")
        for needle in ('id="pcsq"', 'id="pcpop"', 'id="pcname"'):
            self.assertIn(needle, body)
        for slot in ("__PCS__", "__PCNAME__", "__LOCALIN__"):
            self.assertNotIn(slot, body)



ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class EmbedClientTest(unittest.TestCase):
    """Addendum A, lato pagina: l'altro PC dentro un iframe della pagina di casa (controlli statici)."""

    @classmethod
    def setUpClass(cls):
        cls.js = _src("web", "app.js")
        cls.css = _src("web", "style.css")
        cls.wait = _src("web", "wait.html")

    def _reload_body(self, src):
        m = re.search(r"function reloadPage\(\) \{.*?\n\}", src, re.S)
        self.assertIsNotNone(m, "reloadPage() missing")
        return m

    def test_no_reload_outside_reload_page(self):
        m = self._reload_body(self.js)
        self.assertIn("location.reload()", m.group(0))
        rest = self.js[:m.start()] + self.js[m.end():]
        self.assertNotIn("location.reload(", rest)
        self.assertNotIn("location.replace(", self.js)   # niente navigazione: il passaggio resta nella pagina

    def test_framed_page_posts_to_embed_origin(self):
        self.assertRegex(self.js, r"parent\.postMessage\(\{td: \"go\"[^;]*\}, EMBED\)")
        self.assertRegex(self.js, r"parent\.postMessage\(\{td: \"reload\"[^;]*\}, EMBED\)")
        self.assertRegex(self.js, r"parent\.postMessage\(\{td: \"alive\"\}, EMBED\)")
        self.assertRegex(self.js, r"parent\.postMessage\(\{td: \"fs\"[^;]*\}, EMBED\)")

    def test_message_handlers_check_origin_and_source(self):
        self.assertEqual(self.js.count('addEventListener("message"'), 2)
        self.assertIn("e.source !== RM.f.contentWindow", self.js)
        self.assertIn("e.origin !== RM.o", self.js)
        self.assertIn("e.source !== window.parent", self.js)
        self.assertIn("e.origin !== EMBED", self.js)

    def test_images_with_headers_not_src(self):
        self.assertNotRegex(self.js, r'\.src\s*=\s*"/(cover|appicon)/')
        self.assertNotIn('src="/appicon/', self.js)
        self.assertNotIn('src="/appicon/', tabdeck.ICON_IMG)
        self.assertIn('responseType = "blob"', self.js)
        self.assertIn("URL.createObjectURL", self.js)
        self.assertIn("URL.revokeObjectURL", self.js)

    def test_remote_frame_style(self):
        self.assertIn("#remote{", self.css)

    def test_safe_areas_passed_to_frame(self):
        # the frame covers the whole screen; the framed page uses the home page's iPhone safe areas (--sa-*)
        self.assertNotRegex(self.css, r"env\(safe-area-inset-\w+\)(?!;--sa-|\})")
        self.assertIn(":root{--sa-top:env(safe-area-inset-top)", self.css)
        self.assertIn('"#sa=" + saNow().join(",")', self.js)
        self.assertIn('d.td === "sa" && saOk(d.v)', self.js)

    def test_remote_frame_switch_is_seamless(self):
        # the new frame stays hidden until drawn; going home fades it out after this page has updated
        self.assertIn("#remote.rmwait,#remote.rmgone{opacity:0;pointer-events:none}", self.css)
        self.assertIn('f.className = "rmwait"', self.js)
        self.assertIn('status("ok", "connesso"); hideRemote(true);', self.js)

    def test_wait_page_refused_branch_matches_poll(self):
        self.assertIn('if (STATE !== "pending" && !(DEVICE || SAVED))', self.wait)
        self.assertRegex(self.wait, r"parent\.postMessage\(\{td: \"alive\"\}, EMBED\)")

    def test_wait_page_has_way_home_when_framed(self):
        self.assertRegex(self.wait, r"parent\.postMessage\(\{td: \"home\"\}, EMBED\)")
        self.assertIn('id="back"', self.wait)
        self.assertIn('back.addEventListener("click", goHome', self.wait)
        self.assertNotIn("onclick", self.wait)
        # rifiutato senza DEVICE (niente poll): a casa anche cosi'
        self.assertRegex(self.wait, r"!\(DEVICE \|\| SAVED\)\) \{\n\s*if \(EMBED\) \{ setTimeout\(goHome")

    def test_ping_refreshes_pcs_in_place(self):
        # la pagina non si ricarica: /state porta l'elenco dei PC e quadrato, nome e menu si rifanno sul posto
        self.assertIn("if (s.pcs) { pcsSet(s.pcs); }", self.js)
        m = re.search(r"function pcsSet\(a\) \{.*?\n\}", self.js, re.S)
        self.assertIn("PCS = a;", m.group(0))
        self.assertIn("pcPaint();", m.group(0))
        m = re.search(r"function pcsOk\(a\) \{.*?\n\}", self.js, re.S)
        for chk in ('typeof p.id !== "string"', 'typeof p.name !== "string"', 'typeof p.on !== "boolean"'):
            self.assertIn(chk, m.group(0))
        # un solo disegno, al caricamento e agli aggiornamenti: quadrato se >= 2 PC, menu aperto rifatto
        m = re.search(r"function pcPaint\(\) \{.*?\n\}", self.js, re.S)
        self.assertIn("PCS.length >= 2", m.group(0))
        self.assertIn("pcOpen()", m.group(0))
        self.assertEqual(self.js.count("PCS.length >= 2"), 1)
        self.assertRegex(self.js, r"\npcPaint\(\);\n")

    def test_off_pc_rows_are_still_tappable(self):
        # una riga grigia resta grigia ma un tocco prova comunque il passaggio (il server risponde "down" in fretta)
        m = re.search(r"function pcOpen\(\) \{.*?\n\}", self.js, re.S)
        self.assertIn('(pc.on ? "" : " off")', m.group(0))
        self.assertNotIn("pc.on ||", m.group(0))
        self.assertIn('addEventListener("click", function () { pcGo(id, n); }', m.group(0))

    def test_go_to_unknown_pc_answers_err(self):
        # un PC che la pagina di casa non conosce (o un passaggio gia' in corso) non resta muto: l'iframe mostra "non risponde"
        m = re.search(r"function rmErr\(name\) \{.*?\n\}", self.js, re.S)
        self.assertIn('typeof name === "string" && name ? name.slice(0, 40) : "PC"', m.group(0))
        self.assertIn("}, RM.o)", m.group(0))                              # targetOrigin esplicito
        self.assertIn("if (!pc) { rmErr(d.name); return; }", self.js)
        self.assertIn("if (pcBusy) { rmErr(String(pc.name)); return; }", self.js)
        self.assertRegex(self.js, r'parent\.postMessage\(\{td: "go", to: id, name: nm,')   # il nome da mostrare viaggia con il go
        # il parente prova comunque il passaggio verso un PC grigio: risponde il server ("down")
        self.assertNotIn("if (!pc.on) {", self.js)

    def test_remote_frame_is_sandboxed(self):
        self.assertIn('f.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-modals")', self.js)
        self.assertNotIn("allow-top-navigation", self.js)
        self.assertNotIn("allow-popups", self.js)

    def test_icon_keeps_data_ai_until_loaded(self):
        m = re.search(r"function loadIcons\(root\) \{.*?\n\}", self.js, re.S)
        self.assertNotIn("removeAttribute", m.group(0))
        self.assertIn("_ai", m.group(0))
        m = re.search(r"function iconDone\(im, u\) \{.*?\n\}", self.js, re.S)
        self.assertIn('im.removeAttribute("data-ai")', m.group(0))


if __name__ == "__main__":
    unittest.main()
