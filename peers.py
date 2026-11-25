"""TabDeck - altri PC collegati: primitive crittografiche.

Due PC si collegano con Diffie-Hellman su campo finito (RFC 7919 ffdhe3072, g = 2): ognuno manda la sua chiave
pubblica (384 byte big-endian) e un nonce di 16 byte. Dal segreto comune si ricava con HKDF-SHA256 una chiave di 32
byte; da chiave e trascrizione dello scambio un codice di 6 cifre che i due utenti confrontano a schermo (chi si
mettesse in mezzo otterrebbe codici diversi sui due PC). Dopo il collegamento ogni richiesta tra server e' firmata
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


def transcript(idA, idB, pubA, pubB, nA, nB):
    """Trascrizione dello scambio: ogni campo preceduto dalla sua lunghezza (2 byte big-endian).
    A = il PC che riceve /peer/hello, B = chi lo manda."""
    out = b"tabdeck-pair-v1"
    for f in (idA, idB, pubA, pubB, nA, nB):
        f = _b(f)
        out += len(f).to_bytes(2, "big") + f
    return out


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
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
DISCOVERED_TTL = 180       # un PC visto in rete sparisce dall'elenco dopo 3 minuti senza risposte


def valid_id(s):
    return isinstance(s, str) and bool(_ID_RE.match(s))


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
