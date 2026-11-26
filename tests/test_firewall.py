import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import firewall  # noqa: E402

PY = r"C:\Python312\pythonw.exe"
PYC = r"C:\Python312\python.exe"          # stessa installazione, con la console (tabdeck.bat)
PAIR = [PY, PYC]
SUBNET = "172.20.10.0/28"


def rule(**kw):
    r = {"name": "TabDeck (TCP 8765, hotspot)", "enabled": True, "direction": "Inbound", "action": "Allow",
         "profile": "Public", "remote": ["172.20.10.0/255.255.255.240"], "protocol": "TCP", "port": "8765",
         "program": PY}
    r.update(kw)
    return r


class CheckTest(unittest.TestCase):
    def chk(self, rules, **kw):
        return firewall.check(rules, kw.get("port", 8765), kw.get("py", PY), kw.get("subnet", SUBNET),
                              category=kw.get("category"))

    def test_good_rule_has_no_issues(self):
        self.assertEqual(self.chk([rule()]), [])

    def test_owner_current_rule_only_noprogram(self):
        # regola attuale del proprietario: un solo indirizzo (piu' stretto della rete) e nessun programma
        r = rule(name="TabDeck (TCP 8765, solo tablet)", remote=["172.20.10.3"], program="Any")
        self.assertEqual(self.chk([r]), ["noprogram"])

    def test_missing(self):
        self.assertEqual(self.chk([]), ["missing"])

    def test_other_port_direction_action_do_not_count(self):
        for kw in ({"port": "9999"}, {"direction": "Outbound"}, {"action": "Block"}, {"protocol": "UDP"}):
            self.assertEqual(self.chk([rule(**kw)]), ["missing"], kw)

    def test_disabled(self):
        self.assertEqual(self.chk([rule(enabled=False)]), ["disabled"])

    def test_wide_any_and_localsubnet_and_outside(self):
        for remote in (["Any"], ["LocalSubnet"], [], ["192.168.1.0/255.255.255.0"], ["172.20.10.3", "10.0.0.5"],
                       ["172.20.10.0/24"], ["172.20.10.1-172.20.10.200"]):
            self.assertEqual(self.chk([rule(remote=remote)]), ["wide"], remote)

    def test_inside_subnet_forms_are_not_wide(self):
        for remote in (["172.20.10.3"], ["172.20.10.0/28"], ["172.20.10.4/255.255.255.252"],
                       ["172.20.10.2-172.20.10.9"], ["172.20.10.3", "172.20.10.5"]):
            self.assertEqual(self.chk([rule(remote=remote)]), [], remote)

    def test_program_mismatch_case_insensitive(self):
        self.assertEqual(self.chk([rule(program=PY.upper())]), [])
        self.assertEqual(self.chk([rule(program=r"C:\Python311\pythonw.exe")]), ["program_mismatch"])
        self.assertEqual(self.chk([rule(program=r"C:\Python312\python.exe")]), ["program_mismatch"])

    def test_noprogram_empty_too(self):
        self.assertEqual(self.chk([rule(program="")]), ["noprogram"])

    def test_duplicate(self):
        self.assertEqual(self.chk([rule(), rule(name="TabDeck vecchia")]), ["duplicate"])

    def test_port_list_matches(self):
        self.assertEqual(self.chk([rule(port="80,8765")]), [])

    def test_pair_of_rules_is_ok_not_duplicate(self):
        pair = [rule(), rule(name="TabDeck (TCP 8765, hotspot, console)", program=PYC)]
        for running in (PY, PYC, PYC.lower(), None):
            self.assertEqual(firewall.check(pair, 8765, PAIR, SUBNET, running), [], running)
        # una terza regola, o la stessa due volte, e' un doppione
        self.assertEqual(firewall.check(pair + [rule(name="TabDeck vecchia")], 8765, PAIR, SUBNET, PY), ["duplicate"])
        self.assertEqual(firewall.check([rule(), rule()], 8765, PAIR, SUBNET, PY), ["duplicate"])

    def test_running_interpreter_must_be_covered(self):
        # solo pythonw.exe: avviato da tabdeck.bat (python.exe) il telefono e' bloccato
        self.assertEqual(firewall.check([rule()], 8765, PAIR, SUBNET, PYC), ["program_mismatch"])
        self.assertEqual(firewall.check([rule()], 8765, PAIR, SUBNET, PY), [])
        self.assertEqual(firewall.check([rule()], 8765, PAIR, SUBNET, r"C:\venv\Scripts\python.exe"),
                         ["program_mismatch"])
        # una regola senza programma copre tutti (ma resta "noprogram")
        self.assertEqual(firewall.check([rule(program="Any")], 8765, PAIR, SUBNET, PYC), ["noprogram"])

    def test_issue_order(self):
        r = rule(remote=["Any"], program="Any")
        self.assertEqual(self.chk([r, rule()]), ["wide", "noprogram", "duplicate"])

    def test_profile_mismatch_private_network_public_rule(self):
        # il caso del portatile: l'hotspot e' una rete Private, la regola vale solo per Public
        self.assertEqual(self.chk([rule(profile="Public")], category="Private"), ["profile"])
        self.assertEqual(self.chk([rule(profile="Private")], category="Public"), ["profile"])
        # regola attiva solo se copre: una disattivata non conta, una seconda che copre basta
        self.assertEqual(self.chk([rule(profile="Public", enabled=False)], category="Private"), ["disabled"])
        self.assertEqual(self.chk([], category="Private"), ["missing"])
        self.assertEqual(self.chk([rule(profile="Public"), rule(profile="Private", enabled=False)],
                                  category="Private"), ["profile", "duplicate"])
        self.assertEqual(self.chk([rule(profile="Public"), rule(profile="Private")], category="Private"),
                         ["duplicate"])
        self.assertEqual(self.chk([rule(profile="Private")], category="Private"), [])
        # "profile" viene prima di "wide"
        self.assertEqual(self.chk([rule(profile="Public", remote=["Any"])], category="Private"), ["profile", "wide"])

    def test_profile_any_and_list_cover(self):
        for prof in ("Any", "", "Domain, Private", "private,Public", "PRIVATE", "Domain,Private,Public"):
            self.assertEqual(self.chk([rule(profile=prof)], category="Private"), [], prof)
        self.assertEqual(self.chk([rule(profile="Domain, Public")], category="Private"), ["profile"])
        self.assertEqual(self.chk([rule(profile="Domain")], category="Domain"), [])

    def test_no_category_no_profile_issue(self):
        self.assertEqual(self.chk([rule(profile="Public")]), [])
        self.assertEqual(firewall.check([rule(profile="Public")], 8765, PY, SUBNET, None, None), [])
        self.assertIn("profile", firewall.ISSUES)
        self.assertEqual(firewall.ISSUES.index("profile"), firewall.ISSUES.index("disabled") + 1)
        self.assertEqual(firewall.ISSUES.index("profile") + 1, firewall.ISSUES.index("wide"))


class FixTest(unittest.TestCase):
    def test_exact_pieces(self):
        c = firewall.fix_command(8765, PY, "Public", SUBNET)
        self.assertIn("Remove-NetFirewallRule -DisplayName 'TabDeck*' -ErrorAction SilentlyContinue; ", c)
        self.assertIn("New-NetFirewallRule -DisplayName 'TabDeck (TCP 8765, hotspot)' -Direction Inbound "
                      "-Action Allow -Protocol TCP -LocalPort 8765 -RemoteAddress 172.20.10.0/28 "
                      "-Profile Public -Program '%s'" % PY, c)
        self.assertNotIn("\n", c)

    def test_pair_creates_both_rules(self):
        c = firewall.fix_command(8765, PAIR, "Public", SUBNET)
        self.assertTrue(c.startswith("Remove-NetFirewallRule -DisplayName 'TabDeck*' -ErrorAction SilentlyContinue; "))
        self.assertIn("New-NetFirewallRule -DisplayName 'TabDeck (TCP 8765, hotspot)' -Direction Inbound "
                      "-Action Allow -Protocol TCP -LocalPort 8765 -RemoteAddress 172.20.10.0/28 "
                      "-Profile Public -Program '%s'" % PY, c)
        self.assertIn("; New-NetFirewallRule -DisplayName 'TabDeck (TCP 8765, hotspot, console)' -Direction Inbound "
                      "-Action Allow -Protocol TCP -LocalPort 8765 -RemoteAddress 172.20.10.0/28 "
                      "-Profile Public -Program '%s'" % PYC, c)
        self.assertEqual(c.count("New-NetFirewallRule"), 2)
        self.assertNotIn("\n", c)

    def test_quote_in_path_doubled(self):
        c = firewall.fix_command(8765, r"C:\O'Neil\pythonw.exe", "Private", "192.168.1.0/24")
        self.assertTrue(c.endswith(r"-Program 'C:\O''Neil\pythonw.exe'"))

    def test_typographic_quotes_doubled(self):
        import re
        quotes = "'\u2018\u2019\u201a\u201b"
        path = "C:\\Users\\O\u2019Neil\u2018x\u201ay\u201bz'w\\pythonw.exe"
        c = firewall.fix_command(8765, path, "Private", "192.168.1.0/24")
        quoted = c.split("-Program '", 1)[1]
        self.assertTrue(quoted.endswith("'"))
        body = quoted[:-1]
        # ogni virgoletta e' raddoppiata: tolto il raddoppio si riavuto il percorso originale
        self.assertEqual(re.sub("([%s])\\1" % quotes, r"\1", body), path)
        # e nessuna resta singola (le coppie, rimosse, non lasciano virgolette)
        self.assertEqual(re.sub("([%s])\\1" % quotes, "", body), re.sub("[%s]" % quotes, "", path))

    def test_pick_profile(self):
        self.assertEqual(firewall.pick_profile([rule(profile="Private")], 8765, "172.20.10.0/28"), "Private")
        self.assertEqual(firewall.pick_profile([], 8765, "172.20.10.0/28"), "Public")
        self.assertEqual(firewall.pick_profile([], 8765, "192.168.1.0/24"), "Private")
        # profilo "Any"/lista non valida per -Profile singolo: ripiega sul predefinito
        self.assertEqual(firewall.pick_profile([rule(profile="Any")], 8765, "172.20.10.0/28"), "Public")

    def test_pick_profile_prefers_category(self):
        # la rete reale vince sul profilo della regola attuale e sul predefinito
        self.assertEqual(firewall.pick_profile([rule(profile="Public")], 8765, "172.20.10.0/28", "Private"), "Private")
        self.assertEqual(firewall.pick_profile([], 8765, "172.20.10.0/28", "Private"), "Private")
        self.assertEqual(firewall.pick_profile([], 8765, "192.168.1.0/24", "Domain"), "Domain")
        # categoria sconosciuta/assente: comportamento di prima
        self.assertEqual(firewall.pick_profile([rule(profile="Private")], 8765, "172.20.10.0/28", None), "Private")
        self.assertEqual(firewall.pick_profile([], 8765, "172.20.10.0/28", "Bogus"), "Public")


class HelpersTest(unittest.TestCase):
    def test_subnet_for(self):
        self.assertEqual(firewall.subnet_for("172.20.10.3"), "172.20.10.0/28")
        self.assertEqual(firewall.subnet_for("172.20.10.200"), "172.20.10.192/28")
        self.assertEqual(firewall.subnet_for("192.168.1.77"), "192.168.1.0/24")
        self.assertIsNone(firewall.subnet_for(None))
        self.assertIsNone(firewall.subnet_for("nonsense"))

    def test_python_programs(self):
        d = tempfile.mkdtemp()
        pyd = tempfile.mkdtemp()
        py, pyw = os.path.join(pyd, "python.exe"), os.path.join(pyd, "pythonw.exe")
        open(py, "w").close()
        open(pyw, "w").close()
        # niente python.txt: l'installazione dell'interprete in uso, tutti e due
        self.assertEqual(firewall.python_programs(d, py), [pyw, py])
        self.assertEqual(firewall.python_programs(d, pyw), [pyw, py])
        with open(os.path.join(d, "python.txt"), "w", encoding="utf-8") as f:
            f.write(py + "\n")
        self.assertEqual(firewall.python_programs(d, r"C:\altro\python.exe"), [pyw, py])
        os.remove(pyw)
        self.assertEqual(firewall.python_programs(d, r"C:\altro\python.exe"), [py])
        os.remove(py)                     # nessuno dei due c'e': il percorso stesso
        self.assertEqual(firewall.python_programs(d, None), [py])
        self.assertEqual(firewall.python_programs(tempfile.mkdtemp(), r"C:\x\py.exe"), [r"C:\x\py.exe"])


def _cp(out, code=0):
    return subprocess.CompletedProcess(["powershell"], code, stdout=out, stderr="")


ROW = {"name": "TabDeck (TCP 8765, solo tablet)", "enabled": "True", "direction": "Inbound", "action": "Allow",
       "profile": "Public", "remote": ["172.20.10.3"], "protocol": "TCP", "port": "8765", "program": "Any"}


class ReadRulesTest(unittest.TestCase):
    def read(self, out, code=0):
        with mock.patch.object(subprocess, "run", return_value=_cp(out, code)) as m:
            return firewall.read_rules(), m

    def test_array_and_single_object(self):
        for out in (json.dumps([ROW]), json.dumps(ROW)):
            rules, _ = self.read(out)
            self.assertEqual(len(rules), 1)
            r = rules[0]
            self.assertIs(r["enabled"], True)
            self.assertEqual((r["remote"], r["port"], r["program"], r["profile"]),
                             (["172.20.10.3"], "8765", "Any", "Public"))

    def test_remote_string_and_enabled_false(self):
        rules, _ = self.read(json.dumps([dict(ROW, enabled="False", remote="Any")]))
        self.assertIs(rules[0]["enabled"], False)
        self.assertEqual(rules[0]["remote"], ["Any"])

    def test_no_rules_is_empty_list(self):
        self.assertEqual(self.read("")[0], [])
        self.assertEqual(self.read("[]")[0], [])

    def test_failures_give_none(self):
        self.assertIsNone(self.read("not json")[0])
        self.assertIsNone(self.read(json.dumps([ROW]), 1)[0])
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("powershell", 15)):
            self.assertIsNone(firewall.read_rules())
        with mock.patch.object(subprocess, "run", side_effect=OSError("no powershell")):
            self.assertIsNone(firewall.read_rules())

    def test_command_is_read_only_and_hidden(self):
        _, m = self.read("[]")
        args, kw = m.call_args
        script = " ".join(args[0])
        self.assertIn("Get-NetFirewallRule -DisplayName 'TabDeck*'", script)
        for bad in ("New-NetFirewallRule", "Set-NetFirewallRule", "Remove-NetFirewallRule", "Enable-", "Disable-"):
            self.assertNotIn(bad, script)
        self.assertEqual(kw["timeout"], 15)
        self.assertEqual(args[0][:3], ["powershell", "-NoProfile", "-Command"])
        if sys.platform == "win32":
            self.assertEqual(kw["creationflags"], subprocess.CREATE_NO_WINDOW)


class ReadCategoryTest(unittest.TestCase):
    def read(self, out, code=0, ip="172.20.10.2"):
        with mock.patch.object(subprocess, "run", return_value=_cp(out, code)) as m:
            return firewall.read_category(ip), m

    def test_read_category_parses_and_fails_to_none(self):
        self.assertEqual(self.read("Private\r\n")[0], "Private")
        self.assertEqual(self.read("Public\n")[0], "Public")
        self.assertEqual(self.read("DomainAuthenticated")[0], "Domain")
        self.assertIsNone(self.read("Private\r\n", 1)[0])
        self.assertIsNone(self.read("garbage")[0])
        self.assertIsNone(self.read("")[0])
        with mock.patch.object(subprocess, "run") as m:
            for bad in ("nonsense", "", None, "1.2.3.4; Remove-NetFirewallRule", "172.20.10.2' ; x", "fe80::1%x;calc", "::1"):
                self.assertIsNone(firewall.read_category(bad), bad)
            m.assert_not_called()
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("powershell", 15)):
            self.assertIsNone(firewall.read_category("172.20.10.2"))
        with mock.patch.object(subprocess, "run", side_effect=OSError("no powershell")):
            self.assertIsNone(firewall.read_category("172.20.10.2"))

    def test_command_is_read_only_and_hidden(self):
        _, m = self.read("Private")
        args, kw = m.call_args
        script = " ".join(args[0])
        self.assertIn("Get-NetIPAddress -IPAddress 172.20.10.2", script)
        self.assertIn("Get-NetConnectionProfile", script)
        for bad in ("New-", "Set-", "Remove-", "Enable-", "Disable-"):
            self.assertNotIn(bad, script)
        self.assertEqual(kw["timeout"], 15)
        self.assertEqual(args[0][:3], ["powershell", "-NoProfile", "-Command"])
        if sys.platform == "win32":
            self.assertEqual(kw["creationflags"], subprocess.CREATE_NO_WINDOW)


class TextTest(unittest.TestCase):
    def test_every_issue_has_italian_text(self):
        import gui
        for issue in ("missing", "disabled", "profile", "wide", "noprogram", "program_mismatch", "duplicate"):
            self.assertTrue(gui.FIREWALL_TEXT[issue])
        self.assertEqual(gui.firewall_text(["missing", "duplicate"]),
                         "Firewall: nessuna regola per TabDeck: telefoni e altri PC non si collegano; "
                         "ci sono piu' regole per TabDeck")
        self.assertEqual(gui.firewall_text([]), "")


class AppTest(unittest.TestCase):
    def setUp(self):
        import tabdeck
        self.td = tabdeck
        self.saved = (dict(tabdeck.STATUS), dict(tabdeck.FIREWALL), tabdeck.DATA_DIR, tabdeck.PORT)
        tabdeck.DATA_DIR = tempfile.mkdtemp()
        tabdeck.PORT = 8765
        tabdeck.STATUS.update(state="listening", ip="172.20.10.2")
        self.app = tabdeck._App.__new__(tabdeck._App)
        # mai il vero PowerShell nei test: la categoria di rete e' sconosciuta salvo diversa indicazione
        patcher = mock.patch.object(firewall, "read_category", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        td = self.td
        td.STATUS.clear()
        td.STATUS.update(self.saved[0])
        td.FIREWALL.clear()
        td.FIREWALL.update(self.saved[1])
        td.DATA_DIR, td.PORT = self.saved[2], self.saved[3]

    def test_owner_rule_gives_noprogram_and_fix(self):
        rules = [dict(rule(), remote=["172.20.10.3"], program="Any")]
        with mock.patch.object(firewall, "read_rules", return_value=rules):
            self.td.firewall_check()
        r = self.app.firewall()
        self.assertEqual(r["issues"], ["noprogram"])
        self.assertIn("-RemoteAddress 172.20.10.0/28 -Profile Public -Program '", r["fix"])
        self.assertFalse(self.td.FIREWALL["busy"])

    def test_unreadable_or_no_network_means_no_warning(self):
        with mock.patch.object(firewall, "read_rules", return_value=None):
            self.td.firewall_check()
        self.assertIsNone(self.app.firewall())
        self.td.STATUS["ip"] = None
        with mock.patch.object(firewall, "read_rules", return_value=[]) as m:
            self.td.firewall_check()
        self.assertIsNone(self.app.firewall())
        m.assert_not_called()

    def test_only_pythonw_rule_reports_console_start(self):
        pyd = tempfile.mkdtemp()
        py, pyw = os.path.join(pyd, "python.exe"), os.path.join(pyd, "pythonw.exe")
        open(py, "w").close()
        open(pyw, "w").close()
        with open(os.path.join(self.td.DATA_DIR, "python.txt"), "w", encoding="utf-8") as f:
            f.write(py)
        with mock.patch.object(firewall, "read_rules", return_value=[rule(program=pyw)]), \
                mock.patch.object(self.td.sys, "executable", py):
            self.td.firewall_check()
        r = self.app.firewall()
        self.assertEqual(r["issues"], ["program_mismatch"])
        self.assertEqual(r["fix"].count("New-NetFirewallRule"), 2)
        both = [rule(program=pyw), rule(name="TabDeck (TCP 8765, hotspot, console)", program=py)]
        with mock.patch.object(firewall, "read_rules", return_value=both), \
                mock.patch.object(self.td.sys, "executable", py):
            self.td.firewall_check()
        self.assertEqual(self.app.firewall()["issues"], [])

    def test_profile_mismatch_reported_and_fix_uses_category(self):
        with mock.patch.object(firewall, "read_rules", return_value=[rule(profile="Public")]),                 mock.patch.object(firewall, "read_category", return_value="Private") as rc,                 mock.patch.object(self.td.sys, "executable", PY):
            self.td.firewall_check()
        rc.assert_called_once_with("172.20.10.2")
        r = self.app.firewall()
        self.assertEqual(r["issues"], ["profile"])
        self.assertIn("-Profile Private -Program '", r["fix"])
        # categoria illeggibile: nessun avviso sul profilo
        with mock.patch.object(firewall, "read_rules", return_value=[rule(profile="Public")]),                 mock.patch.object(self.td.sys, "executable", PY):
            self.td.firewall_check()
        self.assertEqual(self.app.firewall()["issues"], [])

    def test_no_rules_is_missing(self):
        with mock.patch.object(firewall, "read_rules", return_value=[]):
            self.td.firewall_check()
        self.assertEqual(self.app.firewall()["issues"], ["missing"])

    def test_recheck_runs_one_at_a_time(self):
        self.td.FIREWALL["busy"] = True
        with mock.patch.object(self.td.threading, "Thread") as t:
            self.assertFalse(self.app.firewall_recheck())
            t.assert_not_called()
            self.td.FIREWALL["busy"] = False
            self.assertTrue(self.app.firewall_recheck())
            t.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
