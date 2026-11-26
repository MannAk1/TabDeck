"""TabDeck - altri PC collegati: primitive crittografiche.

Due PC si collegano con Diffie-Hellman su campo finito (RFC 7919 ffdhe3072, g = 2): ognuno manda la sua chiave
pubblica (384 byte big-endian) e un nonce di 16 byte; chi manda per primo (B) manda prima solo un impegno (hash) dei
suoi valori e li rivela dopo aver ricevuto quelli dell'altro. Dal segreto comune si ricava con HKDF-SHA256 una chiave
di 32 byte; da chiave e trascrizione dello scambio un codice di 6 cifre che i due utenti confrontano a schermo (chi si
mettesse in mezzo deve fissare i suoi valori prima di vedere quelli dei due PC: codici uguali solo per caso, 1 su 10^6). Dopo il collegamento ogni richiesta tra server e' firmata
con HMAC-SHA256 (metodo, percorso, ora, mittente, destinatario, corpo): si accettano solo firme entro 120 s dall'ora attuale e mai la stessa
due volte. Gli ID dei dispositivi sono credenziali: verso l'altro PC si mandano solo come etichetta HMAC.
Solo libreria standard. Su disco: data/pc.json (identita' di questo PC) e data/peers.json (PC collegati, con la chiave).
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from devices import ua_name

PROTO = 1                  # versione del protocollo tra PC
PAIR_WINDOW = 120          # un collegamento non confermato scade dopo 2 minuti
PAIR_FAILS, PAIR_FAIL_WINDOW, PAIR_LOCK = 3, 600, 1800   # 3 fallimenti in 10 minuti -> collegamenti sospesi 30 minuti
SIG_SKEW = 120             # scarto massimo tra l'ora della firma e la nostra
TICKET_TTL = 30            # un biglietto di passaggio vale 30 s
PEER_TIMEOUT = 3.0         # attesa massima per una richiesta all'altro PC
PROBE_TIMEOUT = 0.4        # attesa massima per la ricerca dei PC in rete

# RFC 7919, Appendice A.2 (ffdhe3072): primo sicuro, p = 2q + 1
FFDHE3072_P = int(
    "FFFFFFFFFFFFFFFFADF85458A2BB4A9AAFDC5620273D3CF1"
    "D8B9C583CE2D3695A9E13641146433FBCC939DCE249B3EF9"
    "7D2FE363630C75D8F681B202AEC4617AD3DF1ED5D5FD6561"
    "2433F51F5F066ED0856365553DED1AF3B557135E7F57C935"
    "984F0C70E0E68B77E2A689DAF3EFE8721DF158A136ADE735"
    "30ACCA4F483A797ABC0AB182B324FB61D108A94BB2C8E3FB"
    "B96ADAB760D7F4681D4F42A3DE394DF4AE56EDE76372BB19"
    "0B07A7C8EE0A6D709E02FCE1CDF7E2ECC03404CD28342F61"
    "9172FE9CE98583FF8E4F1232EEF28183C3FE3B1B4C6FAD73"
    "3BB5FCBC2EC22005C58EF1837D1683B2C6F34A26C1B2EFFA"
    "886B4238611FCFDCDE355B3B6519035BBC34F4DEF99C0238"
    "61B46FC9D6E6C9077AD91D2691F7F7EE598CB0FAC186D91C"
    "AEFE130985139270B4130C93BC437944F4FD4452E2D74DD3"
    "64F2E21E71F54BFF5CAE82AB9C9DF69EE86D2BC522363A0D"
    "ABC521979B0DEADA1DBF9A42D5C4484E0ABCD06BFA53DDEF"
    "3C1B20EE3FD59D7C25E41D2B66C62E37FFFFFFFFFFFFFFFF", 16)
G = 2
_Q = (FFDHE3072_P - 1) // 2
PUB_LEN = 384


def keypair():
    """Chiave privata casuale in [2, q-1] e pubblica g^priv mod p (384 byte big-endian)."""
    priv = secrets.randbelow(_Q - 2) + 2
    return priv, pow(G, priv, FFDHE3072_P).to_bytes(PUB_LEN, "big")


def valid_pub(pub):
    """Pubblica accettabile: 384 byte, 1 < x < p-1 e nel sottogruppo di ordine q."""
    if not isinstance(pub, (bytes, bytearray)) or len(pub) != PUB_LEN:
        return False
    x = int.from_bytes(pub, "big")
    return 1 < x < FFDHE3072_P - 1 and pow(x, _Q, FFDHE3072_P) == 1


def shared(priv, pub):
    """Segreto comune (384 byte big-endian). ValueError se la pubblica dell'altro non e' valida."""
    if not valid_pub(pub):
        raise ValueError("chiave pubblica non valida")
    return pow(int.from_bytes(pub, "big"), priv, FFDHE3072_P).to_bytes(PUB_LEN, "big")


def hkdf(ikm, salt, info, n=32):
    """HKDF-SHA256 (RFC 5869): estrai e poi espandi a n byte."""
    prk = hmac.new(salt or b"\0" * 32, ikm, hashlib.sha256).digest()
    out, block, i = b"", b"", 1
    while len(out) < n:
        block = hmac.new(prk, block + info + bytes([i]), hashlib.sha256).digest()
        out += block
        i += 1
    return out[:n]


def _b(x):
    return x.encode("ascii") if isinstance(x, str) else bytes(x)


def _lp(tag, fields):
    out = tag
    for f in fields:
        f = _b(f)
        out += len(f).to_bytes(2, "big") + f
    return out


def transcript(idA, idB, pubA, pubB, nA, nB):
    """Trascrizione dello scambio: ogni campo preceduto dalla sua lunghezza (2 byte big-endian).
    A = il PC che riceve /peer/hello, B = chi lo manda."""
    return _lp(b"tabdeck-pair-v1", (idA, idB, pubA, pubB, nA, nB))


def commitment(idB, pubB, nB):
    """Impegno di B (esadecimale): SHA-256 di ID, pubblica e nonce di B, con la stessa codifica della trascrizione.
    B lo manda con /peer/hello e rivela i valori (/peer/reveal) solo dopo aver ricevuto pubblica e nonce di A."""
    return hashlib.sha256(_lp(b"tabdeck-commit-v1", (idB, pubB, nB))).hexdigest()


def derive_key(sh, idA, idB, nA, nB):
    """Chiave del collegamento (32 byte) dal segreto comune, dai nonce e dagli ID dei due PC."""
    return hkdf(sh, _b(nA) + _b(nB), b"tabdeck-peer-v1" + _b(idA) + _b(idB), 32)


def sas(key, tr):
    """Codice di 6 cifre da confrontare a schermo sui due PC."""
    d = hmac.new(key, b"sas" + tr, hashlib.sha256).digest()
    return "%06d" % (int.from_bytes(d[:8], "big") % 10 ** 6)


def sign(key, method, path, ts, body, sender, receiver):
    """Firma di una richiesta tra PC (intestazione X-Sig): HMAC-SHA256 in esadecimale.
    Mittente e destinatario sono nella firma: una richiesta A->B rimandata ad A non vale."""
    if not isinstance(ts, int) or isinstance(ts, bool):
        raise TypeError("ts deve essere un intero")
    msg = ("%s\n%s\n%d\n%s\n%s\n" % (method, path, ts, sender, receiver)).encode("utf-8") + bytes(body or b"")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


class SigCheck:
    """Verifica le firme in arrivo: ora entro SIG_SKEW secondi e nessuna firma ripetuta.
    La cache {firma: ts} scarta le firme il cui ts e' ormai fuori finestra (sarebbero respinte comunque)."""

    def __init__(self, now=time.time):
        self._now = now
        self._seen = {}
        self._lock = threading.Lock()

    def ok(self, key, method, path, ts, body, sig, sender, receiver):
        """sender = intestazione X-Peer, receiver = il nostro ID."""
        if not isinstance(ts, int) or isinstance(ts, bool) or not isinstance(sig, str):
            return False
        now = self._now()
        with self._lock:
            for s, t in list(self._seen.items()):
                if now - t > SIG_SKEW:
                    del self._seen[s]
        if abs(now - ts) > SIG_SKEW:
            return False
        try:
            good = hmac.compare_digest(sign(key, method, path, ts, body, sender, receiver), sig)
        except (TypeError, ValueError):
            return False
        if not good:
            return False
        with self._lock:
            if sig in self._seen:
                return False
            self._seen[sig] = ts
        return True


def dev_tag(key, dev_id):
    """Etichetta di un dispositivo da mandare all'altro PC al posto del suo ID (32 caratteri esadecimali)."""
    return hmac.new(key, b"dev" + _b(dev_id), hashlib.sha256).digest()[:16].hex()


# --- identita' di questo PC e PC collegati ---
_ID_RE = re.compile(r"[0-9a-f]{32}")      # sempre con fullmatch: niente "\n" finale
DISCOVERED_TTL = 180       # un PC visto in rete sparisce dall'elenco dopo 3 minuti senza risposte


def valid_id(s):
    return isinstance(s, str) and bool(_ID_RE.fullmatch(s))


def safe_name(s):
    """Nome arrivato da fuori (PC o dispositivo): solo caratteri stampabili, senza spazi ai lati, al massimo 40."""
    if not isinstance(s, str):
        return ""
    return "".join(c for c in s if c.isprintable()).strip()[:40].strip()


def _save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def load_identity(path, default_name):
    """Identita' di questo PC {"id","name"} da data/pc.json; se manca o e' rovinata ne crea una nuova e la salva."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if valid_id(d.get("id")):
            return {"id": d["id"], "name": safe_name(d.get("name")) or safe_name(default_name) or "PC"}
    except (OSError, ValueError, AttributeError):
        pass
    ident = {"id": secrets.token_hex(16), "name": safe_name(default_name) or "PC"}
    try:
        _save_json(path, ident)
    except OSError:
        pass
    return ident


def save_identity(path, ident):
    """Salva {"id","name"} in data/pc.json (per Rinomina). True se scritto."""
    try:
        _save_json(path, {"id": ident["id"], "name": safe_name(ident["name"]) or "PC"})
        return True
    except OSError:
        return False


class PeerStore:
    """PC collegati (data/peers.json: id, nome, indirizzo, chiave in esadecimale, fiducia) e PC visti in rete.
    Un IP nuovo visto dalla ricerca resta solo "candidato": l'indirizzo salvato cambia con confirm_ip(), che si
    chiama dopo una risposta firmata arrivata da quell'indirizzo. L'elenco dei PC visti vive solo in memoria."""

    def __init__(self, path, now=time.time):
        self.path, self.now = path, now
        self.on_change = None
        self._lock = threading.RLock()
        self._p = {}            # id -> {name, ip, port, key (hex), trust, added}
        self._cand = {}         # id -> (ip, port) visto in rete, non ancora confermato
        self._disc = {}         # id -> {id, name, ip, port, ver, last}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for i, d in (data.get("peers") or {}).items():
                if not (valid_id(i) and isinstance(d, dict)):
                    continue
                try:
                    key = bytes.fromhex(d.get("key"))
                    port = int(d.get("port"))
                except (TypeError, ValueError):
                    continue
                if len(key) != 32 or not isinstance(d.get("ip"), str):
                    continue
                self._p[i] = {"name": safe_name(d.get("name")) or "PC", "ip": d["ip"], "port": port,
                              "key": key.hex(), "trust": d.get("trust") is True, "added": d.get("added", 0)}
        except (OSError, ValueError, AttributeError):
            self._p = {}

    # --- salvataggio ---
    def _save(self):
        _save_json(self.path, {"peers": self._p})

    def _changed(self):
        self._save()
        self._notify()

    def _notify(self):
        cb = self.on_change
        if cb:
            try:
                cb()
            except Exception:
                pass

    # --- PC collegati ---
    def _view(self, i):
        d = self._p[i]
        return {"id": i, "name": d["name"], "ip": d["ip"], "port": d["port"], "trust": d["trust"],
                "added": d["added"]}

    def peers(self):
        """Elenco dei PC collegati, senza la chiave."""
        with self._lock:
            return [self._view(i) for i in self._p]

    def get(self, peer_id):
        """Copia della voce (con la chiave in bytes e candidate_ip), o None."""
        with self._lock:
            if peer_id not in self._p:
                return None
            v = self._view(peer_id)
            v["key"] = bytes.fromhex(self._p[peer_id]["key"])
            c = self._cand.get(peer_id)
            v["candidate_ip"], v["candidate_port"] = c if c else (None, None)
            return v

    def add(self, peer_id, name, ip, port, key):
        """Salva un collegamento nuovo (fiducia spenta). ValueError se i dati non sono validi."""
        if not valid_id(peer_id):
            raise ValueError("ID non valido")
        if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
            raise ValueError("chiave non valida")
        if not isinstance(ip, str) or not ip or isinstance(port, bool) or not isinstance(port, int):
            raise ValueError("indirizzo non valido")
        with self._lock:
            self._p[peer_id] = {"name": safe_name(name) or "PC", "ip": ip, "port": port,
                                "key": bytes(key).hex(), "trust": False, "added": self.now()}
            self._cand.pop(peer_id, None)
            self._changed()

    def remove(self, peer_id):
        with self._lock:
            if self._p.pop(peer_id, None) is None:
                return False
            self._cand.pop(peer_id, None)
            self._changed()
            return True

    def set_trust(self, peer_id, trust):
        with self._lock:
            if peer_id not in self._p:
                return False
            self._p[peer_id]["trust"] = bool(trust)
            self._changed()
            return True

    def rename(self, peer_id, name):
        name = safe_name(name)
        with self._lock:
            if peer_id not in self._p or not name:
                return False
            self._p[peer_id]["name"] = name
            self._changed()
            return True

    def confirm_ip(self, peer_id, ip, port):
        """Nuovo indirizzo di un PC collegato, da chiamare solo dopo una risposta firmata arrivata da li'."""
        if not isinstance(ip, str) or not ip or isinstance(port, bool) or not isinstance(port, int):
            return False
        with self._lock:
            d = self._p.get(peer_id)
            if d is None:
                return False
            d["ip"], d["port"] = ip, port
            self._cand.pop(peer_id, None)
            self._changed()
            return True

    # --- ricerca in rete ---
    def seen(self, peer_id, name, ip, port, ver):
        """Risposta della ricerca. Per un PC collegato un indirizzo diverso da quello salvato diventa solo
        candidato: la ricerca non e' autenticata e non deve spostare il collegamento."""
        if not valid_id(peer_id) or not isinstance(ip, str) or not ip \
                or isinstance(port, bool) or not isinstance(port, int):
            return
        t = self.now()
        if isinstance(ver, bool) or not isinstance(ver, (int, str)):
            ver = None
        with self._lock:
            new = peer_id not in self._disc
            self._disc[peer_id] = {"id": peer_id, "name": safe_name(name) or "PC", "ip": ip, "port": port,
                                   "ver": ver, "last": t}
            self._purge(t)
            d = self._p.get(peer_id)
            moved = False
            if d is not None:
                if (ip, port) == (d["ip"], d["port"]):
                    moved = self._cand.pop(peer_id, None) is not None
                elif self._cand.get(peer_id) != (ip, port):
                    self._cand[peer_id] = (ip, port)
                    moved = True
        if new or moved:
            self._notify()

    def _purge(self, t):
        for i in [i for i, d in self._disc.items() if t - d["last"] > DISCOVERED_TTL]:
            del self._disc[i]

    def discovered(self):
        """PC visti di recente in rete: [{id, name, ip, port, ver, linked, last}]."""
        with self._lock:
            self._purge(self.now())
            return [dict(d, linked=d["id"] in self._p) for d in self._disc.values()]


# --- collegamento tra due PC (abbinamento) ---
_PUB_RE = re.compile(r"[0-9a-f]{%d}" % (PUB_LEN * 2))     # sempre con fullmatch
_NONCE_RE = re.compile(r"[0-9a-f]{32}")
_MAC_RE = re.compile(r"[0-9a-f]{64}")      # MAC di conferma e impegno (SHA-256 in esadecimale)


def _port_ok(p):
    return isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535


def _addr_ok(ip, port):
    return isinstance(ip, str) and bool(ip) and _port_ok(port)


def _proto_ok(msg):
    proto = msg.get("proto")
    return isinstance(proto, int) and not isinstance(proto, bool) and proto == PROTO


def _pub_nonce(msg):
    """(pub, nonce) in bytes da un messaggio, o None. La pubblica non e' ancora verificata con valid_pub."""
    pub, nonce = msg.get("pub"), msg.get("nonce")
    if not (isinstance(pub, str) and _PUB_RE.fullmatch(pub) and isinstance(nonce, str) and _NONCE_RE.fullmatch(nonce)):
        return None
    return bytes.fromhex(pub), bytes.fromhex(nonce)


def _parse_hello(msg):
    """/peer/hello di B: {proto, id, name, port, commit} -> (id, nome, porta, impegno) o None."""
    if not isinstance(msg, dict) or not _proto_ok(msg):
        return None
    pid, name, port, commit = msg.get("id"), msg.get("name"), msg.get("port"), msg.get("commit")
    if not valid_id(pid) or not isinstance(name, str) or not _port_ok(port):
        return None
    if not (isinstance(commit, str) and _MAC_RE.fullmatch(commit)):
        return None
    return pid, safe_name(name) or "PC", port, commit


def _parse_reply(msg):
    """Risposta di A a /peer/hello: {proto, id, name, pub, nonce} -> (id, nome, pub, nonce) o None."""
    if not isinstance(msg, dict) or not _proto_ok(msg):
        return None
    pid, name = msg.get("id"), msg.get("name")
    pn = _pub_nonce(msg)
    if not valid_id(pid) or not isinstance(name, str) or pn is None:
        return None
    return pid, safe_name(name) or "PC", pn[0], pn[1]


def _parse_reveal(msg):
    """/peer/reveal di B: {id, pub, nonce} -> (id, pub, nonce) o None."""
    if not isinstance(msg, dict):
        return None
    pid = msg.get("id")
    pn = _pub_nonce(msg)
    if not valid_id(pid) or pn is None:
        return None
    return pid, pn[0], pn[1]


class Pairing:
    """Un tentativo di collegamento alla volta, aperto dal clic su Collega e valido PAIR_WINDOW secondi.
    Ruoli: il PC con l'ID maggiore manda /peer/hello ("send", B), l'altro aspetta ("wait", A).
    Scambio con impegno, cosi' chi si mette in mezzo non puo' cercare un codice uguale sui due lati:
      1. B -> A  /peer/hello  {proto, id, name, port, commit}, commit = commitment(idB, pubB, nonceB)
      2. A -> B  risposta     {proto, id, name, pub, nonce} (i valori di A, scelti senza conoscere quelli di B)
      3. B -> A  /peer/reveal {id, pub, nonce}; A controlla che tornino con l'impegno -> {"ok": true}
    Ogni lato riceve i valori dell'altro solo dopo aver fissato i suoi. A ricava chiave e codice al passo 3;
    B li ricava al passo 2 ma li mostra (state()["sas"], pending_key, approve) solo dopo l'ok del passo 3.
    Il collegamento si salva (store.add) solo quando questo PC ha approvato E l'altro ha confermato con il suo
    MAC. Prima di allora niente va su disco. Le chiavi private vivono solo nel tentativo e spariscono con esso.
    Contano come fallimento (PAIR_FAILS in PAIR_FAIL_WINDOW s sospendono per PAIR_LOCK s) solo: pubblica non
    valida in un messaggio ben fatto, rivelazione che non torna con l'impegno o cambiata, rifiuto/annullo o
    scadenza quando c'e' gia' una chiave, MAC di conferma sbagliato. Messaggi malformati: solo ignorati.
    Nessun metodo solleva eccezioni sui dati arrivati dall'altro PC."""

    def __init__(self, store, me_id, me_name, now=time.time, port=None):
        self.store, self.me_id, self.me_name, self.port = store, me_id, me_name, port
        self._now = now
        self._lock = threading.RLock()
        self._att = None           # tentativo in corso (dict) o None
        self._fails = []           # istanti dei fallimenti recenti
        self._locked_until = 0

    # --- interni (da chiamare con self._lock preso) ---
    def _tick(self):
        t = self._now()
        if self._locked_until and t >= self._locked_until:
            self._locked_until = 0
        if self._att is not None and t > self._att["until"]:
            keyed = self._keyed(self._att)
            self._att = None
            if keyed:
                self._fail()

    @staticmethod
    def _keyed(att):
        """Il tentativo ha gia' una chiave (B: anche solo ricavata, in attesa dell'ok alla rivelazione)."""
        return att["key"] is not None or att["pend"] is not None

    def _fail(self):
        t = self._now()
        self._fails = [f for f in self._fails if t - f <= PAIR_FAIL_WINDOW] + [t]
        if len(self._fails) >= PAIR_FAILS:
            self._locked_until = t + PAIR_LOCK
            self._fails = []
            self._att = None

    @staticmethod
    def _mac(att, mine):
        """MAC di conferma del ruolo di questo PC (mine=True) o dell'altro: A e B hanno MAC diversi,
        cosi' la conferma di un PC rimandata a lui stesso non vale."""
        a_is_me = att["role"] == "wait"
        role = b"A" if a_is_me == mine else b"B"
        return hmac.new(att["key"], b"confirm" + role + att["tr"], hashlib.sha256).hexdigest()

    def _finish(self):
        """Entrambe le approvazioni presenti: chiude il tentativo e restituisce i dati da salvare."""
        att, self._att = self._att, None
        return (att["target"], att["peer_name"], att["ip"], att["port"], att["key"])

    def _store(self, rec):
        """Fuori dal lock: store.add chiama on_change, che potrebbe passare dal thread della finestra."""
        try:
            self.store.add(*rec)
            return True
        except (ValueError, OSError):
            with self._lock:
                self._fail()
            return False

    # --- stato ---
    def locked(self):
        """Istante in cui finisce la sospensione, o 0."""
        with self._lock:
            self._tick()
            return self._locked_until

    def fails(self):
        with self._lock:
            t = self._now()
            return len([f for f in self._fails if t - f <= PAIR_FAIL_WINDOW])

    def resume(self):
        """Riprendi: toglie la sospensione e azzera i fallimenti."""
        with self._lock:
            self._locked_until = 0
            self._fails = []

    def state(self):
        with self._lock:
            self._tick()
            a = self._att
            if a is None:
                return None
            return {"target": a["target"], "role": a["role"], "sas": a["sas"], "mine_ok": a["mine_ok"],
                    "peer_ok": a["peer_ok"], "until": a["until"], "ip": a["ip"], "port": a["port"]}

    def pending_key(self, peer_id):
        """Chiave del tentativo in corso con peer_id (per verificare /peer/confirm e /peer/cancel firmati)."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["target"] != peer_id or a["key"] is None:
                return None
            return a["key"]

    def expire(self):
        with self._lock:
            self._tick()

    # --- azioni dell'utente ---
    def open(self, target_id, ip=None, port=None):
        """Clic su Collega accanto a target_id. ip/port = dove si trova (dalla ricerca): servono al lato "send"
        per salvare l'indirizzo. Torna "send", "wait", "locked", o None se l'ID non e' valido."""
        if not valid_id(target_id) or target_id == self.me_id:
            return None
        with self._lock:
            self._tick()
            if self._locked_until:
                return "locked"
            a = self._att
            if a is not None and a["target"] == target_id:
                if a["role"] == "send" and _addr_ok(ip, port):
                    a["ip"], a["port"] = ip, port
                return a["role"]
            role = "send" if self.me_id > target_id else "wait"
            have = role == "send" and _addr_ok(ip, port)
            self._att = {"target": target_id, "role": role, "until": self._now() + PAIR_WINDOW,
                         "ip": ip if have else None, "port": port if have else None, "peer_name": "PC",
                         "priv": None, "pub": None, "nonce": None, "peer_pub": None, "peer_nonce": None,
                         "commit": None, "peer_commit": None, "pend": None, "key": None, "tr": None, "sas": None, "mine_ok": False, "peer_ok": False, "reply": None}
            return role

    def refuse(self):
        """Rifiuta (o annulla) il tentativo in corso. True se ce n'era uno. Conta come fallimento solo se c'era
        gia' una chiave (Annulla mentre si aspetta l'altro PC non e' un tentativo fallito)."""
        with self._lock:
            self._tick()
            if self._att is None:
                return False
            keyed = self._keyed(self._att)
            self._att = None
            if keyed:
                self._fail()
            return True

    def approve(self):
        """Il codice coincide: approvazione locale. Torna il MAC di conferma (hex) da mandare all'altro PC
        con /peer/confirm, o None se non c'e' ancora una chiave. Se l'altro aveva gia' confermato, salva."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["key"] is None:
                return None
            a["mine_ok"] = True
            mac = self._mac(a, True)
            rec = self._finish() if a["peer_ok"] else None
        if rec is not None:
            self._store(rec)
        return mac

    # --- lato B (manda hello) ---
    def make_hello(self):
        """Messaggio /peer/hello (solo l'impegno, mai pubblica e nonce); sempre lo stesso per tutto il tentativo."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "send" or not _port_ok(self.port):
                return None
            if a["pub"] is None:
                a["priv"], a["pub"] = keypair()
                a["nonce"] = secrets.token_bytes(16)
                a["commit"] = commitment(self.me_id, a["pub"], a["nonce"])
            return {"proto": PROTO, "id": self.me_id, "name": safe_name(self.me_name) or "PC",
                    "port": self.port, "commit": a["commit"]}

    def _reveal_msg(self, a):
        return {"id": self.me_id, "pub": a["pub"].hex(), "nonce": a["nonce"].hex()}

    def on_hello_reply(self, reply):
        """Risposta di A a /peer/hello: ricava chiave e codice (non ancora mostrati) e torna il messaggio
        /peer/reveal da mandare, o None. Una risposta diversa dalla prima non vale piu'."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "send" or a["pub"] is None:
                return None
            p = _parse_reply(reply)
            if p is None or p[0] != a["target"]:
                return None
            pid, name, pub, nonce = p
            if self._keyed(a):                  # risposta ripetuta: vale solo se identica
                return self._reveal_msg(a) if (pub, nonce) == (a["peer_pub"], a["peer_nonce"]) else None
            if not valid_pub(pub):
                self._fail()
                return None
            sh = shared(a["priv"], pub)
            a["priv"] = None
            key = derive_key(sh, pid, self.me_id, nonce, a["nonce"])
            tr = transcript(pid, self.me_id, pub, a["pub"], nonce, a["nonce"])
            a["pend"] = (key, tr, sas(key, tr))
            a["peer_pub"], a["peer_nonce"], a["peer_name"] = pub, nonce, name
            return self._reveal_msg(a)

    def make_reveal(self):
        """Messaggio /peer/reveal (per i reinvii), o None se A non ha ancora risposto."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "send" or not self._keyed(a):
                return None
            return self._reveal_msg(a)

    def on_reveal_reply(self, resp):
        """Risposta di A a /peer/reveal: con {"ok": true} il codice diventa visibile. -> codice o None."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "send" or not isinstance(resp, dict) or resp.get("ok") is not True:
                return None
            if a["pend"] is not None:
                a["key"], a["tr"], a["sas"] = a["pend"]
                a["pend"] = None
            return a["sas"]

    # --- lato A (riceve hello) ---
    def on_hello(self, msg, ip):
        """/peer/hello da ip. Solo con la finestra aperta verso l'ID del mittente: tiene l'impegno di B e torna
        pubblica e nonce di A, o None (403). Lo stesso hello ripetuto ha la stessa risposta; un altro no."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "wait" or not isinstance(msg, dict) or msg.get("id") != a["target"]:
                return None
            p = _parse_hello(msg)
            if p is None or not isinstance(ip, str) or not ip:
                return None
            pid, name, port, commit = p
            if a["peer_commit"] is not None:
                same = (commit, ip, port) == (a["peer_commit"], a["ip"], a["port"])
                return dict(a["reply"]) if same else None
            a["priv"], a["pub"] = keypair()
            a["nonce"] = secrets.token_bytes(16)
            a["peer_commit"], a["peer_name"], a["ip"], a["port"] = commit, name, ip, port
            a["reply"] = {"proto": PROTO, "id": self.me_id, "name": safe_name(self.me_name) or "PC",
                          "pub": a["pub"].hex(), "nonce": a["nonce"].hex()}
            return dict(a["reply"])

    def on_reveal(self, msg, ip):
        """/peer/reveal da ip: pubblica e nonce di B, che devono tornare con l'impegno ricevuto in /peer/hello.
        Solo ora A ricava chiave e codice. -> {"ok": True} o None (403)."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["role"] != "wait" or not isinstance(msg, dict) or msg.get("id") != a["target"] \
                    or a["peer_commit"] is None:
                return None
            p = _parse_reveal(msg)
            if p is None or ip != a["ip"]:
                return None
            pid, pub, nonce = p
            if a["key"] is not None:            # rivelazione ripetuta: vale solo se identica
                if (pub, nonce) == (a["peer_pub"], a["peer_nonce"]):
                    return {"ok": True}
                self._fail()
                return None
            if not hmac.compare_digest(commitment(pid, pub, nonce), a["peer_commit"]) or not valid_pub(pub):
                self._fail()
                return None
            sh = shared(a["priv"], pub)
            a["priv"] = None
            a["key"] = derive_key(sh, self.me_id, pid, a["nonce"], nonce)
            a["tr"] = transcript(self.me_id, pid, a["pub"], pub, a["nonce"], nonce)
            a["sas"] = sas(a["key"], a["tr"])
            a["peer_pub"], a["peer_nonce"] = pub, nonce
            return {"ok": True}

    # --- dall'altro PC (richieste gia' verificate con pending_key) ---
    def on_confirm(self, peer_id, mac):
        """Conferma dell'altro PC (MAC del SUO ruolo). True se valida; se anche questo PC ha approvato salva il
        collegamento. Un MAC sbagliato chiude il tentativo e conta come fallimento."""
        with self._lock:
            self._tick()
            a = self._att
            if a is None or a["target"] != peer_id or a["key"] is None:
                return False
            good = isinstance(mac, str) and bool(_MAC_RE.fullmatch(mac)) and \
                hmac.compare_digest(self._mac(a, False), mac)
            if not good:
                self._att = None
                self._fail()
                return False
            a["peer_ok"] = True
            rec = self._finish() if a["mine_ok"] else None
        if rec is not None:
            return self._store(rec)
        return True

    def on_cancel(self, peer_id):
        """L'altro PC ha rifiutato o annullato. True se il tentativo era con lui."""
        with self._lock:
            self._tick()
            if self._att is None or self._att["target"] != peer_id:
                return False
            self._att = None
            self._fail()
            return True


class Tickets:
    """Biglietti di passaggio: l'altro PC ne fa uno per un dispositivo che sta arrivando da noi (con il SUO ID per
    quel dispositivo su questo PC, mai quello dell'altro). Si usa una volta sola, entro 30 s, dallo stesso IP e dalla
    stessa famiglia di dispositivo (devices.ua_name, non lo User-Agent intero); qualsiasi altro tentativo lo brucia."""

    def __init__(self, now=time.time):
        self.now = now
        self._lock = threading.RLock()
        self._t = {}               # biglietto -> {dev, ip, family, tab, local, peer, t}

    def _purge(self, t):
        for k in [k for k, v in self._t.items() if t - v["t"] > TICKET_TTL]:
            del self._t[k]

    def issue(self, dev_id, ip, family, tab, local, peer=None):
        """peer: ID del PC collegato che ha chiesto il biglietto (None = nessuno: non vale dentro un iframe)."""
        if not valid_id(dev_id):
            raise ValueError("ID dispositivo non valido")
        with self._lock:
            t = self.now()
            self._purge(t)
            tk = secrets.token_hex(16)
            self._t[tk] = {"dev": dev_id, "ip": ip, "family": family, "tab": tab, "local": dict(local or {}),
                           "peer": peer, "t": t}
            return tk

    def consume(self, tk, ip, ua):
        """-> {dev, tab, local, peer} o None. Il biglietto e' bruciato comunque, anche se IP o famiglia non tornano."""
        with self._lock:
            self._purge(self.now())
            v = self._t.pop(tk, None) if isinstance(tk, str) else None
            if v is None or v["ip"] != ip or v["family"] != ua_name(ua):
                return None
            return {"dev": v["dev"], "tab": v["tab"], "local": v["local"], "peer": v["peer"]}
