"""Controllo (in sola lettura) della regola del firewall di Windows per TabDeck.

Tutto e' puro tranne read_rules(), che lancia PowerShell con SOLO comandi Get-*. TabDeck non cambia mai il
firewall da solo: fix_command() restituisce una riga da copiare ed eseguire a mano come amministratore."""
import ipaddress
import json
import os
import re
import subprocess
import sys

_QUOTES = re.compile("(['\u2018\u2019\u201a\u201b])")   # PowerShell chiude '...' anche con queste
ISSUES = ("missing", "disabled", "wide", "noprogram", "program_mismatch", "duplicate")
HOTSPOT_NET = ipaddress.ip_network("172.20.10.0/24")

_SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "$r = @(Get-NetFirewallRule -DisplayName 'TabDeck*' | ForEach-Object { "
    "$a = $_ | Get-NetFirewallAddressFilter; $p = $_ | Get-NetFirewallPortFilter; "
    "$f = $_ | Get-NetFirewallApplicationFilter; "
    "[pscustomobject]@{ name = [string]$_.DisplayName; enabled = [string]$_.Enabled; "
    "direction = [string]$_.Direction; action = [string]$_.Action; profile = [string]$_.Profile; "
    "remote = @($a.RemoteAddress | ForEach-Object { [string]$_ }); protocol = [string]$p.Protocol; "
    "port = (@($p.LocalPort | ForEach-Object { [string]$_ }) -join ','); program = [string]$f.Program } }); "
    "ConvertTo-Json -InputObject $r -Depth 4"
)


def _as_list(v):
    if v is None:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _norm(d):
    return {"name": str(d.get("name") or ""),
            "enabled": str(d.get("enabled")).strip().lower() in ("true", "1"),
            "direction": str(d.get("direction") or ""), "action": str(d.get("action") or ""),
            "profile": str(d.get("profile") or ""), "remote": _as_list(d.get("remote")),
            "protocol": str(d.get("protocol") or ""), "port": str(d.get("port") or ""),
            "program": str(d.get("program") or "Any")}


def read_rules():
    """Le regole 'TabDeck*' del firewall -> lista di dict, oppure None se non si riesce a leggerle."""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(["powershell", "-NoProfile", "-Command", _SCRIPT], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=15, creationflags=flags)
        if p.returncode != 0:
            return None
        out = (p.stdout or "").strip()
        if not out:
            return []
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return None
        return [_norm(d) for d in data if isinstance(d, dict)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def subnet_for(ip):
    """La rete del PC: /28 sull'hotspot (172.20.10.x), /24 altrove. None se l'indirizzo non e' valido."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if a.version != 4:
        return None
    return str(ipaddress.ip_network("%s/%d" % (a, 28 if a in HOTSPOT_NET else 24), strict=False))


def python_path(data_dir, executable=None):
    """Il Python di TabDeck: data/python.txt se c'e', altrimenti l'interprete in uso; python.exe -> pythonw.exe."""
    path = None
    try:
        with open(os.path.join(data_dir, "python.txt"), encoding="utf-8-sig") as f:
            path = f.read().strip() or None
    except OSError:
        pass
    path = path or executable or sys.executable
    if os.path.basename(path).lower() == "python.exe":
        w = os.path.join(os.path.dirname(path), "pythonw.exe")
        if os.path.isfile(w):
            return w
    return path


def _inside(addr, net):
    """L'indirizzo remoto di una regola sta tutto dentro la rete? (singolo IP, ip/prefisso, ip/maschera, a-b)"""
    try:
        if "-" in addr:
            lo, hi = (ipaddress.ip_address(x.strip()) for x in addr.split("-", 1))
            return lo in net and hi in net
        if "/" in addr:
            return ipaddress.ip_network(addr, strict=False).subnet_of(net)
        return ipaddress.ip_address(addr) in net
    except (ValueError, TypeError):
        return False        # "Any", "LocalSubnet", "Internet", ...: fuori dalla rete


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def matching(rules, port):
    """Le regole in ingresso che permettono la nostra porta TCP."""
    out = []
    for r in rules or []:
        ports = [x.strip().lower() for x in r.get("port", "").split(",")]
        if (r.get("direction") == "Inbound" and r.get("action") == "Allow"
                and r.get("protocol", "").lower() in ("tcp", "6", "any") and (str(port) in ports or "any" in ports)):
            out.append(r)
    return out


def check(rules, port, python_path, subnet):
    """Problemi della regola di TabDeck (testi esatti: ISSUES); lista vuota = a posto. `rules` e' il risultato
    di read_rules() (non None); `subnet` e' la rete reale del PC, la passa il chiamante."""
    m = matching(rules, port)
    if not m:
        return ["missing"]
    on = [r for r in m if r.get("enabled")]
    if not on:
        return ["disabled"]
    net = ipaddress.ip_network(subnet, strict=False)
    found = set()
    for r in on:
        remote = r.get("remote") or ["Any"]
        if not all(_inside(a, net) for a in remote):
            found.add("wide")
        prog = (r.get("program") or "").strip()
        if prog.lower() in ("", "any"):
            found.add("noprogram")
        elif python_path and not _same(prog, python_path):
            found.add("program_mismatch")
    if len(m) > 1:
        found.add("duplicate")
    return [i for i in ISSUES if i in found]


def pick_profile(rules, port, subnet):
    """Il profilo per la regola nuova: quello della regola attuale, altrimenti Public sull'hotspot e Private altrove."""
    for r in matching(rules, port):
        if r.get("profile") in ("Public", "Private", "Domain"):
            return r["profile"]
    return "Public" if ipaddress.ip_network(subnet, strict=False).subnet_of(HOTSPOT_NET) else "Private"


def fix_command(port, python_path, profile, subnet):
    """Una riga PowerShell (da eseguire come amministratore) che sostituisce le regole 'TabDeck*' con una sola,
    limitata alla porta, alla rete e al Python di TabDeck. TabDeck non la esegue mai."""
    prog = _QUOTES.sub(r"\1\1", str(python_path))
    return ("Remove-NetFirewallRule -DisplayName 'TabDeck*' -ErrorAction SilentlyContinue; "
            "New-NetFirewallRule -DisplayName 'TabDeck (TCP %d, hotspot)' -Direction Inbound -Action Allow "
            "-Protocol TCP -LocalPort %d -RemoteAddress %s -Profile %s -Program '%s'"
            % (port, port, subnet, profile, prog))
