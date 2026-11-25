"""TabDeck - dispositivi collegati e approvazione dei nuovi.

Ogni browser riceve un ID casuale (128 bit). Con l'approvazione attiva, un ID sconosciuto con il token giusto resta
"in attesa" con un codice di 4 cifre finche' non lo si approva dalla finestra sul PC. Limiti contro chi avesse il
link: una richiesta per IP, codici validi 2 minuti, Rifiuta blocca IP e ID per 10 minuti, 3 rifiuti in 10 minuti
sospendono le richieste per 30 minuti. Sul disco (data/devices.json) solo l'interruttore e i dispositivi approvati;
attese e blocchi vivono in memoria.
"""
import collections
import json
import os
import re
import secrets
import threading
import time

PENDING_TTL = 120          # un codice non approvato scade dopo 2 minuti
REFUSE_BLOCK = 600         # Rifiuta: IP e ID bloccati 10 minuti
LOCK_WINDOW, LOCK_COUNT, LOCK_TIME = 600, 3, 1800   # 3 rifiuti in 10 minuti -> richieste sospese 30 minuti
LAST_FLUSH = 60            # "visto alle" si salva al massimo ogni 60 s

_ID_RE = re.compile(r"^[0-9a-f]{32}\Z")   # \Z: niente "\n" finale


def new_id():
    return secrets.token_hex(16)


def valid_id(s):
    return isinstance(s, str) and bool(_ID_RE.match(s))


def ua_name(ua):
    ua = ua or ""
    if "iPhone" in ua:
        return "iPhone"
    if "iPad" in ua:
        return "iPad"
    m = re.search(r"Android [\d.]+; ([^;)]+?)(?: Build/|\))", ua)
    if m and m.group(1).strip() not in ("K", "wv"):
        return m.group(1).strip()
    if "Android" in ua:
        return "Android"
    if "Windows" in ua:
        return "PC Windows"
    if "Macintosh" in ua:
        return "Mac"
    return "Dispositivo"


class DeviceStore:
    def __init__(self, path, fresh_install, now=time.time):
        self.path, self.now = path, now
        self.on_change = None
        self._lock = threading.RLock()
        self.require, self._dev = bool(fresh_install), {}
        missing = not os.path.exists(path)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.require = bool(data.get("require", fresh_install))
            for i, d in (data.get("devices") or {}).items():
                if valid_id(i) and isinstance(d, dict):
                    self._dev[i] = {k: d.get(k) for k in ("name", "ua", "ip", "added", "last", "via", "ref")}
                    if not (valid_id(d.get("via")) and valid_id(d.get("ref"))):
                        self._dev[i]["via"] = self._dev[i]["ref"] = None
                    al = d.get("aliases")
                    al = al if isinstance(al, dict) else {}
                    self._dev[i]["aliases"] = {v: r for v, r in al.items() if valid_id(v) and valid_id(r)}
        except (OSError, ValueError, AttributeError):
            self.require = bool(fresh_install)
        self._pend = {}            # ip -> {id, code, t, name, ua, via, ref}
        self._via_wait = {}        # ID in attesa arrivati da un altro PC senza fiducia -> {name, ua, via, ref}
        self._block_ip, self._block_id = {}, {}
        self._refusals = collections.deque()
        self.locked_until = 0.0
        self._last_dirty, self._wrote = False, self.now()
        if missing:
            try:
                self._save()   # la scelta iniziale (accesa sulle installazioni nuove) resta anche dopo un riavvio
            except OSError:
                pass

    # --- salvataggio ---
    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"require": self.require, "devices": self._dev}, f, indent=1)
        os.replace(tmp, self.path)
        self._last_dirty, self._wrote = False, self.now()

    def _changed(self):
        self._save()
        cb = self.on_change
        if cb:
            try:
                cb()
            except Exception:
                pass

    def flush(self, force=False):
        with self._lock:
            if self._last_dirty and (force or self.now() - self._wrote >= LAST_FLUSH):
                self._save()

    def _add(self, dev_id, name, ua, ip, t, via=None, ref=None):
        """Registra un dispositivo approvato. Se lo stesso browser (stesso User-Agent) dallo stesso IP era gia'
        nell'elenco con un altro ID (cookie perso, app iOS, riconnessione), la voce vecchia viene sostituita:
        niente doppioni, e il nome dato con Rinomina resta. Un dispositivo arrivato da un altro PC (via, ref) e uno
        locale, o arrivato da un PC diverso, sono sempre voci distinte."""
        ua = (ua or "")[:200]
        self._via_wait.pop(dev_id, None)   # approvato: non e' piu' in attesa
        aliases = dict((self._dev.get(dev_id) or {}).get("aliases") or {})   # gli alias restano (vedi add_alias)
        for old in [i for i, d in self._dev.items() if i != dev_id and d.get("ua") == ua and d.get("ip") == ip
                    and d.get("via") == via and d.get("ref") == ref]:
            d = self._dev.pop(old)
            if d.get("name") and d.get("name") != ua_name(ua):
                name = d["name"]
            aliases = dict(d.get("aliases") or {}, **aliases)
        self._dev[dev_id] = {"name": name, "ua": ua, "ip": ip, "added": t, "last": t, "via": via, "ref": ref,
                             "aliases": aliases}

    # --- decisione ---
    def _purge(self, t):
        for ip in [ip for ip, p in self._pend.items() if t - p["t"] > PENDING_TTL]:
            del self._pend[ip]
        for blk in (self._block_ip, self._block_id):
            for k in [k for k, u in blk.items() if u <= t]:
                del blk[k]
        while self._refusals and t - self._refusals[0] > LOCK_WINDOW:
            self._refusals.popleft()

    def access(self, dev_id, ip, ua):
        """-> (decisione, id). decisione: ok | pending | refused | locked."""
        with self._lock:
            if not valid_id(dev_id):
                dev_id = new_id()
            t = self.now()
            d = self._dev.get(dev_id)
            if d is not None:
                d["last"], d["ip"] = t, ip
                self._last_dirty = True
                return "ok", dev_id
            w = self._via_wait.get(dev_id)
            if w is not None:
                # arrivato da un altro PC senza fiducia: resta in attesa finche' lo si approva, anche con
                # l'approvazione spenta (mai approvato da solo, mai diventa un dispositivo locale)
                return self._wait_via(dev_id, ip, w, t), dev_id
            if not self.require:
                self._add(dev_id, ua_name(ua), ua, ip, t)
                self._changed()
                return "ok", dev_id
            self._purge(t)
            if dev_id in self._block_id or ip in self._block_ip:
                return "refused", dev_id
            if self.locked_until > t:
                return "locked", dev_id
            p = self._pend.get(ip)
            if p is None:
                self._pend[ip] = {"id": dev_id, "code": "%04d" % secrets.randbelow(10000), "t": t,
                                  "name": ua_name(ua), "ua": (ua or "")[:200], "via": None, "ref": None}
                self._changed()
            elif p["id"] != dev_id:
                p["id"] = dev_id          # stessa richiesta (stesso IP): stesso codice, nessun nuovo avviso
                p["via"] = p["ref"] = None
            return "pending", dev_id

    def via_state(self, dev_id, ip):
        """Per la pagina d'attesa di chi e' arrivato da un altro PC (senza token): (stato, codice) se dev_id e' in
        attesa da li', altrimenti None. Possedere l'ID e' la prova; una richiesta scaduta torna con un codice nuovo."""
        with self._lock:
            w = self._via_wait.get(dev_id) if valid_id(dev_id) else None
            if w is None or dev_id in self._dev:
                return None
            st = self._wait_via(dev_id, ip, w, self.now())
            p = self._pending_of(dev_id)[1] if st == "pending" else None
            return st, (p["code"] if p else None)

    def _wait_via(self, dev_id, ip, w, t):
        """Stato di un ID di _via_wait: la sua richiesta (ricreata con un codice nuovo se e' scaduta)."""
        self._purge(t)
        if dev_id in self._block_id or ip in self._block_ip:
            return "refused"
        if self.locked_until > t:
            return "locked"
        if self._pending_of(dev_id)[1] is None:
            if ip in self._pend:
                return "pending"          # una richiesta per IP: c'e' gia' quella di un altro
            self._pend[ip] = dict(w, id=dev_id, code="%04d" % secrets.randbelow(10000), t=t)
            self._changed()
        return "pending"

    # --- azioni dalla finestra sul PC ---
    def _pending_of(self, dev_id):
        for ip, p in self._pend.items():
            if p["id"] == dev_id:
                return ip, p
        return None, None

    def approve(self, dev_id):
        with self._lock:
            ip, p = self._pending_of(dev_id)
            if p is None:
                return False
            del self._pend[ip]
            self._via_wait.pop(dev_id, None)
            t = self.now()
            self._add(dev_id, p["name"], p["ua"], ip, t, p.get("via"), p.get("ref"))
            self._changed()
            return True

    def admit(self, dev_id, ip, ua, name):
        """Il PC stesso ("Apri TabDeck sul PC", token giusto): approvato subito, senza codice."""
        with self._lock:
            if not valid_id(dev_id):
                dev_id = new_id()
            for pip in [p for p, x in self._pend.items() if x["id"] == dev_id]:
                del self._pend[pip]
            t = self.now()
            self._add(dev_id, name, ua, ip, t)
            self._changed()
            return "ok", dev_id

    # --- dispositivi arrivati da un altro PC (via = ID dell'altro PC, ref = etichetta del dispositivo) ---
    def find_via(self, via, ref):
        """ID che QUESTO PC ha dato al dispositivo (via, ref), o None. Gli ID non passano mai tra i PC."""
        if not (valid_id(via) and valid_id(ref)):
            return None
        with self._lock:
            for i, d in self._dev.items():
                if d.get("via") == via and d.get("ref") == ref:
                    return i
            for i, d in self._dev.items():
                if (d.get("aliases") or {}).get(via) == ref:
                    return i
            return None

    def add_alias(self, dev_id, via, ref):
        """Ritorno a casa: il dispositivo approvato dev_id e' anche (via, ref) per l'altro PC. Da li' in poi
        find_via lo ritrova con il suo ID di questo PC. Togliendo il dispositivo se ne va anche l'alias."""
        if not (valid_id(via) and valid_id(ref)):
            return False
        with self._lock:
            d = self._dev.get(dev_id) if valid_id(dev_id) else None
            if d is None:
                return False
            for o in self._dev.values():           # un alias appartiene a un solo dispositivo
                if (o.get("aliases") or {}).get(via) == ref:
                    del o["aliases"][via]
            d.setdefault("aliases", {})[via] = ref
            self._changed()
            return True

    def drop_pending(self, dev_id):
        """Toglie una richiesta in attesa senza bloccare nulla (non e' un Rifiuta)."""
        with self._lock:
            self._via_wait.pop(dev_id, None)
            ip, p = self._pending_of(dev_id)
            if p is None:
                return False
            del self._pend[ip]
            self._changed()
            return True

    @staticmethod
    def _check_via(via, ref):
        if not (valid_id(via) and valid_id(ref)):
            raise ValueError("via/ref non validi")

    def admit_via(self, ip, ua, name, via, ref):
        """Dispositivo arrivato dall'altro PC con fiducia accesa: approvato subito. -> ID (quello gia' dato, o nuovo)."""
        self._check_via(via, ref)
        with self._lock:
            dev_id = self.find_via(via, ref) or new_id()
            d = self._dev.get(dev_id)
            if d is not None and (d.get("via"), d.get("ref")) != (via, ref):
                return dev_id             # ritrovato con un alias: resta il dispositivo di questo PC, com'e'
            for pip in [p for p, x in self._pend.items() if x["id"] == dev_id]:
                del self._pend[pip]
            if d is not None:             # gia' qui: restano il nome dato con Rinomina e la data d'aggiunta
                self._via_wait.pop(dev_id, None)
                d.update(ip=ip, ua=(ua or "")[:200], last=self.now(), via=via, ref=ref)
                self._changed()
                return dev_id
            self._add(dev_id, name, ua, ip, self.now(), via, ref)
            self._changed()
            return dev_id

    def pend_via(self, ip, ua, name, via, ref):
        """Dispositivo arrivato dall'altro PC senza fiducia: resta in attesa con il codice, come un nuovo dispositivo
        (una richiesta per IP; rifiuti e blocchi valgono uguale). Approvandolo restano via/ref. -> ID."""
        self._check_via(via, ref)
        with self._lock:
            dev_id = self.find_via(via, ref)
            if dev_id is not None:
                return dev_id             # gia' approvato
            t = self.now()
            self._purge(t)
            for pip, x in list(self._pend.items()):
                if x.get("via") == via and x.get("ref") == ref:      # gia' in attesa (anche da un altro IP)
                    if pip != ip and ip not in self._pend:
                        self._pend[ip] = self._pend.pop(pip)
                    return x["id"]
            dev_id = new_id()
            if ip in self._block_ip or self.locked_until > t:
                self._via_wait[dev_id] = {"name": name, "ua": (ua or "")[:200], "via": via, "ref": ref}
                return dev_id             # niente attesa: chi chiede non vedra' un codice
            p = self._pend.get(ip)
            if p is not None:
                p.update(id=dev_id, name=name, ua=(ua or "")[:200], via=via, ref=ref)   # stesso IP: stesso codice
            else:
                self._pend[ip] = {"id": dev_id, "code": "%04d" % secrets.randbelow(10000), "t": t,
                                  "name": name, "ua": (ua or "")[:200], "via": via, "ref": ref}
            self._via_wait[dev_id] = {"name": name, "ua": (ua or "")[:200], "via": via, "ref": ref}
            self._changed()
            return dev_id

    def refuse(self, dev_id):
        with self._lock:
            ip, p = self._pending_of(dev_id)
            if p is None:
                return False
            del self._pend[ip]
            t = self.now()
            self._block_ip[ip] = self._block_id[dev_id] = t + REFUSE_BLOCK
            self._refusals.append(t)
            self._purge(t)
            if len(self._refusals) >= LOCK_COUNT:
                self.locked_until = t + LOCK_TIME
            self._changed()
            return True

    def resume(self):
        with self._lock:
            self.locked_until = 0.0
            self._refusals.clear()
            self._changed()

    def remove(self, dev_id):
        with self._lock:
            if self._dev.pop(dev_id, None) is not None:
                self._changed()

    def rename(self, dev_id, name):
        with self._lock:
            d = self._dev.get(dev_id)
            name = (name or "").strip()[:40]
            if d is not None and name:
                d["name"] = name
                self._changed()

    def revoke_all(self):
        """"Nuovo link" con l'approvazione spenta: tutti fuori, si ricollegano con il nuovo QR."""
        with self._lock:
            self._dev.clear()
            self._changed()

    def set_require(self, on):
        with self._lock:
            self.require = bool(on)
            self._changed()

    # --- letture ---
    def is_approved(self, dev_id):
        with self._lock:
            return valid_id(dev_id) and dev_id in self._dev

    def code_of(self, dev_id):
        with self._lock:
            self._purge(self.now())
            _, p = self._pending_of(dev_id)
            return p["code"] if p else None

    def pending(self):
        with self._lock:
            self._purge(self.now())
            return [{"id": p["id"], "name": p["name"], "ip": ip, "code": p["code"], "t": p["t"], "via": p.get("via"),
                     "ref": p.get("ref")}
                    for ip, p in sorted(self._pend.items(), key=lambda kv: kv[1]["t"])]

    def approved(self):
        with self._lock:
            return [{"id": i, "name": d["name"], "ip": d["ip"], "last": d["last"] or 0,
                     "via": d.get("via"), "ref": d.get("ref"), "aliases": dict(d.get("aliases") or {})}
                    for i, d in self._dev.items()]
