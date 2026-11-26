"""TabDeck - finestra sul PC (tkinter): stato, QR per collegare un telefono, dispositivi, approvazioni.

Non importa tabdeck.py: riceve un oggetto `app` con quello che serve (vedi run()). Gira sul thread principale;
gli altri thread (icona, server) non toccano mai Tk: mettono funzioni in una coda che la finestra svuota.
"""
import collections
import math
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog

# colori del tema predefinito della pagina (web/style.css :root)
BG, PANEL, PANEL2, LINE = "#0a0b08", "#14160f", "#1b1e15", "#2c3022"
AMBER, TEXT, DIM, OK, ERR, WARN = "#f5c518", "#ebe7d6", "#8d8a72", "#5cc45a", "#e8463a", "#ffd166"
FONT, MONO = "Segoe UI", "Consolas"
ACTIVE_S = 10          # verde se visto negli ultimi 10 s
TABLET_MSG = {"off": "TabDeck non e' in ascolto: accendi l'hotspot e riprova.",
              "nousb": "Nessun tablet collegato con il cavo USB.\n\nSul tablet si puo' anche usare l'icona TabDeck "
                       "nella schermata Home (Chrome: menu > Aggiungi a schermata Home).",
              "fail": "Il tablet non ha risposto: ricollega il cavo e riprova."}
AUTOSHOW_S = 60        # la finestra si apre da sola per una richiesta al massimo una volta al minuto


def device_rows(store, now):
    """Righe dell'elenco: prima le richieste in attesa, poi gli approvati dal piu' recente."""
    rows = [dict(p, kind="pending") for p in store.pending()]
    appr = sorted(store.approved(), key=lambda d: -(d["last"] or 0))
    rows += [dict(d, kind="approved", active=now - (d["last"] or 0) < ACTIVE_S) for d in appr]
    return rows


PCS_NAME_MAX = 40       # i nomi dei PC arrivano dalla rete: mai piu' di 40 caratteri a schermo
PCS_MAX_H = 170         # altezza massima della lista "Altri PC" (poi scorre)
TRUST_TEXT = "Accetta i dispositivi approvati da questo PC"
UNLINKED_NOTE = "L'altro PC non riconosce piu' questo collegamento: scollega e ricollega"
PAIR_HINT = ("Approva solo se sull'altro PC c'e' lo stesso codice. "
             "Se l'altro PC non mostra nessun codice, premi Rifiuta.")

# kind: "peer" | "pair" | "locked"; buttons: [(etichetta, azione, id del PC)]; dot: "on" | "off" | None;
# trust: None (non collegato) | bool; code: "123 456" | None; countdown: "scade tra N s" | ""
PeerView = collections.namedtuple(
    "PeerView", "text buttons kind name peer dot trust trust_text note code title countdown")


def _pv(text, buttons=(), kind="peer", name="", peer="", dot=None, trust=None, note="", code=None, countdown="",
        title=""):
    return PeerView(text, list(buttons), kind, name, peer, dot, trust, TRUST_TEXT if trust is not None else "", note,
                    code, title, countdown)


def peer_rows_view(rows, pair_state, now):
    """Cosa mostrare in "Altri PC": prima il blocco speciale (collegamento in corso o sospeso), poi un elemento per
    PC. rows: da _App.peer_rows(); pair_state: None | {"locked": t} | stato del tentativo. Non tocca Tk."""
    out, target = [], None
    st = pair_state or {}
    if st.get("locked"):
        out.append(_pv("Collegamenti sospesi per troppi tentativi", [("Riprendi", "resume", "")], kind="locked"))
    elif st.get("target"):
        target = st["target"]
        name = (next((r["name"] for r in rows if r["id"] == target), "") or "altro PC")[:PCS_NAME_MAX]
        left = "scade tra %d s" % max(0, math.ceil(st["until"] - now))
        title = "Collegamento con %s" % name
        if not st.get("sas"):
            out.append(_pv("In attesa dell'altro PC... premi Collega anche li'", [("Annulla", "refuse", target)],
                           kind="pair", name=name, peer=target, countdown=left, title=title))
        else:
            code = "%s %s" % (st["sas"][:3], st["sas"][3:])
            if st.get("mine_ok"):
                out.append(_pv("In attesa dell'approvazione sull'altro PC...", [("Annulla", "refuse", target)],
                               kind="pair", name=name, peer=target, code=code, countdown=left, title=title))
            else:
                out.append(_pv(PAIR_HINT, [("Approva", "approve", target), ("Rifiuta", "refuse", target)],
                               kind="pair", name=name, peer=target, code=code, countdown=left, title=title))
    for r in rows:
        name = r["name"][:PCS_NAME_MAX]
        if r["linked"]:
            out.append(_pv(name, [("Scollega", "unlink", r["id"])], name=name, peer=r["id"],
                           dot="on" if r["online"] else "off", trust=bool(r["trust"]),
                           note=UNLINKED_NOTE if r.get("maybe_unlinked") else ""))
        else:
            # un tentativo alla volta: durante un collegamento in corso niente Collega su nessuna riga
            btn = [] if (target or st.get("locked")) else [("Collega", "link", r["id"])]
            out.append(_pv(name, btn, name=name, peer=r["id"], dot="on" if r["online"] else "off"))
    return out


# --- Schema: disegno dei collegamenti (PC in alto, dispositivi sotto il PC dove sono adesso) ---
SCHEMA_COLOR = {"active": OK, "idle": DIM, "pending": WARN}
SCHEMA_STATE = {"active": "attivo", "idle": "inattivo", "pending": "in attesa"}
OFFLINE_TEXT = "non raggiungibile"
CHECKING_TEXT = "verifica..."
_S_PAD, _S_GAP, _S_PC_H, _S_DEV_H, _S_DEV_GAP, _S_MIN_COL = 8, 10, 40, 36, 8, 90


def _fit(text, width):
    """Testo che sta in `width` pixel (circa 7 px a carattere), mai piu' di 40 caratteri."""
    n = max(1, min(PCS_NAME_MAX, int(width // 7)))
    text = str(text)[:PCS_NAME_MAX]
    return text if len(text) <= n else text[:max(1, n - 1)] + "…"


def _schema_geom(data, w, h):
    """-> (forme, bersagli). Forme in ordine di disegno: ("line"|"dash", x0, y0, x1, y1, colore),
    ("box"|"dot", x0, y0, x1, y1, colore), ("text", x, y, testo, colore). Bersagli: (x0, y0, x1, y1, indice in
    data["devices"]) per il clic. Niente fuori da (0, 0, w, h)."""
    lines, boxes, texts, targets = [], [], [], []
    if w < 2 * _S_PAD + 40 or h < 2 * _S_PAD + _S_PC_H:
        return [], []
    pcs = [{"id": "me", "name": (data.get("me") or {}).get("name") or "Questo PC", "online": True}]
    pcs += list(data.get("pcs") or [])
    n = max(1, min(len(pcs), int((w - 2 * _S_PAD + _S_GAP) // (_S_MIN_COL + _S_GAP))))
    pcs = pcs[:n]
    links = n - 1
    top = _S_PAD + 6 * links                      # sopra le caselle dei PC passano i collegamenti tra PC
    if top + _S_PC_H + _S_PAD > h:
        links, pcs, n, top = 0, pcs[:1], 1, _S_PAD
    colw = (w - 2 * _S_PAD - _S_GAP * (n - 1)) / n
    col = {}
    for j, pc in enumerate(pcs):
        x0 = _S_PAD + j * (colw + _S_GAP)
        # stato del PC: "on" | "off" (non raggiungibile) | "check" (ancora nessuna risposta: grigio, non rosso)
        st = "on" if j == 0 or pc.get("online") else ("check" if pc.get("checking") else "off")
        col[pc["id"]] = (j, x0, x0 + colw, st)
        if j == 0:
            color, sub = AMBER, "questo PC"
        else:
            color, sub = {"on": (TEXT, "collegato"), "off": (DIM, OFFLINE_TEXT), "check": (DIM, CHECKING_TEXT)}[st]
        boxes.append(("box", x0, top, x0 + colw, top + _S_PC_H, color))
        texts.append(("text", x0 + 8, top + 13, _fit(pc.get("name") or "PC", colw - 16),
                      TEXT if j == 0 or pc.get("online") else DIM))
        texts.append(("text", x0 + 8, top + 29, _fit(sub, colw - 16), DIM))
    # collegamenti tra questo PC e gli altri: su, di lato, giu' (verde acceso, rosso non raggiungibile)
    me_x0, me_x1 = col["me"][1], col["me"][2]
    for k, pc in enumerate(pcs[1:]):
        j, x0, x1, st = col[pc["id"]]
        color = {"on": OK, "off": ERR}.get(st, DIM)
        y = _S_PAD + 6 * k
        sx = min(me_x1 - 4, me_x0 + colw / 2 + 6 * k)
        ex = x0 + colw / 2
        lines += [("line", sx, top, sx, y, color), ("line", sx, y, ex, y, color), ("line", ex, y, ex, top, color)]
    # dispositivi sotto il loro PC
    pc_bot = top + _S_PC_H
    y0 = pc_bot + 14
    room = int((h - _S_PAD - y0 + _S_DEV_GAP) // (_S_DEV_H + _S_DEV_GAP))
    per = {}
    for i, d in enumerate(data.get("devices") or []):
        if d.get("where") in col:
            per.setdefault(d["where"], []).append(i)
    devs = data.get("devices") or []
    if not devs and room > 0:
        texts.append(("text", me_x0 + 8, y0 + 10, _fit("Nessun dispositivo ancora.", w - 2 * _S_PAD - 16), DIM))
    where_box = {}
    for pid, idx in per.items():
        j, cx0, cx1, st = col[pid]
        on = st == "on"
        show = idx if len(idx) <= room else idx[:max(0, room - 1)]
        tx, bx0 = cx0 + 8, cx0 + 18
        if bx0 + 30 > cx1:
            continue
        for r, i in enumerate(show):
            d = devs[i]
            by0 = y0 + r * (_S_DEV_H + _S_DEV_GAP)
            by1, mid = by0 + _S_DEV_H, by0 + _S_DEV_H / 2
            color = SCHEMA_COLOR.get(d.get("state"), DIM) if on else DIM
            lines += [("line", tx, pc_bot, tx, mid, color), ("line", tx, mid, bx0, mid, color)]
            boxes.append(("box", bx0, by0, cx1, by1, color))
            boxes.append(("dot", bx0 + 6, by0 + 9, bx0 + 14, by0 + 17, color))
            texts.append(("text", bx0 + 20, by0 + 12, _fit(d.get("name") or "Dispositivo", cx1 - bx0 - 26),
                          TEXT if on else DIM))
            sub = SCHEMA_STATE.get(d.get("state"), "") if on else (CHECKING_TEXT if st == "check" else OFFLINE_TEXT)
            texts.append(("text", bx0 + 20, by0 + 27, _fit(sub, cx1 - bx0 - 26), DIM if not on else color))
            targets.append((bx0, by0, cx1, by1, i))
            where_box[i] = (bx0, by0, cx1, by1, j)
        if len(show) < len(idx) and room > 0:      # senza spazio nemmeno per una riga: niente "+N altri"
            by0 = y0 + len(show) * (_S_DEV_H + _S_DEV_GAP)
            texts.append(("text", bx0 + 4, by0 + 12, _fit("+%d altri" % (len(idx) - len(show)), cx1 - bx0 - 8), DIM))
    # "anche approvato li'": tratteggio dalla casella del dispositivo alla casella dell'altro PC
    for i, (bx0, by0, bx1, by1, j) in where_box.items():
        for pid in devs[i].get("also") or []:
            if pid not in col or col[pid][0] == j:
                continue
            k, px0 = col[pid][0], col[pid][1]
            ex = px0 + colw / 2
            sx = bx1 if k > j else bx0
            lines.append(("dash", sx, by0 + _S_DEV_H / 2, ex, pc_bot, DIM))
    return lines + boxes + texts, targets


def schema_layout(data, w, h):
    """Forme dello Schema per un Canvas w x h (vedi _schema_geom). Non tocca Tk."""
    return _schema_geom(data, w, h)[0]


def schema_targets(data, w, h):
    return _schema_geom(data, w, h)[1]


def schema_hit(targets, x, y):
    """Indice del dispositivo sotto il punto (x, y), o None."""
    for x0, y0, x1, y1, i in targets:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return i
    return None


FIREWALL_TEXT = {
    "missing": "nessuna regola per TabDeck: telefoni e altri PC non si collegano",
    "disabled": "la regola di TabDeck e' disattivata",
    "profile": "la regola non vale per questo tipo di rete (Pubblica/Privata): premi Copia comando",
    "wide": "la regola e' aperta a indirizzi fuori dalla rete dell'hotspot",
    "noprogram": "la regola non e' limitata al Python di TabDeck",
    "program_mismatch": "la regola non copre il Python in uso (aggiornato, spostato o avviato da tabdeck.bat?)",
    "duplicate": "ci sono piu' regole per TabDeck",
}


def firewall_text(issues):
    """Il testo del banner del firewall ("" se non c'e' niente da dire)."""
    parts = [FIREWALL_TEXT[i] for i in issues if i in FIREWALL_TEXT]
    return "Firewall: " + "; ".join(parts) if parts else ""


def undo_text(info, now):
    """Riga accanto a "Annulla ultima modifica": cosa verrebbe annullato e quando era stato fatto."""
    if not info:
        return "Nessuna modifica da annullare"
    return "Ultima: %s · %s" % (info["label"], _ago(info["t"], now))


def should_autoshow(last_show, now):
    return now - last_show >= AUTOSHOW_S


def _ago(t, now):
    if not t:
        return "mai"
    s = int(now - t)
    if s < 60:
        return "adesso"
    if s < 3600:
        return "%d min fa" % (s // 60)
    return time.strftime("%d/%m %H:%M", time.localtime(t))


class Window:
    def __init__(self, app):
        self.app = app
        self.q = queue.Queue()
        self.last_show, self.seen_pending, self.sig, self.told_tray = 0.0, set(), None, False
        self.root = r = tk.Tk()
        r.title("TabDeck")
        r.configure(bg=BG)
        r.geometry("1040x600")
        r.minsize(960, 540)
        try:
            r.iconbitmap(app.icon_path)
        except tk.TclError:
            pass
        r.protocol("WM_DELETE_WINDOW", self.hide)
        self._build()
        if app.start_hidden:
            r.withdraw()
        self.tray = app.make_tray(lambda: self.q.put(self.show), lambda: self.q.put(self.restart),
                                  lambda: self.q.put(self.quit), lambda: self.q.put(self.open_tablet))
        r.after(200, self._tick_fast)
        r.after(300, self._tick)

    # --- costruzione ---
    def _btn(self, parent, text, cmd, fg=TEXT, bg=PANEL2, big=False):
        b = tk.Label(parent, text=text, fg=fg, bg=bg, font=(FONT, 12 if big else 10, "bold"), padx=18 if big else 12,
                     pady=10 if big else 6, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(bg=LINE))
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        return b

    def _build(self):
        r = self.root
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(head, text="TABDECK", fg=AMBER, bg=BG, font=(MONO, 18, "bold")).pack(side="left")
        tk.Label(head, text=self.app.version, fg=DIM, bg=BG, font=(MONO, 11)).pack(side="left", padx=(8, 0), pady=(6, 0))
        self.upd = tk.Label(head, text="", fg=AMBER, bg=BG, font=(FONT, 10))
        self.upd.pack(side="right")
        self.stat = tk.Label(r, text="", fg=DIM, bg=BG, font=(FONT, 10), anchor="w")
        self.stat.pack(fill="x", padx=16)
        # avviso del firewall: visibile solo se il controllo (in sola lettura) trova qualcosa
        self.fw = tk.Frame(r, bg=PANEL, padx=12, pady=8)
        self.fw_lbl = tk.Label(self.fw, text="", fg=WARN, bg=PANEL, font=(FONT, 10), anchor="w", justify="left",
                               wraplength=620)
        self.fw_lbl.pack(side="left", fill="x", expand=True)
        self.fw_recheck = self._btn(self.fw, "Ricontrolla", self.firewall_recheck)
        self.fw_recheck.pack(side="right", padx=(6, 0))
        self.fw_copy = self._btn(self.fw, "Copia comando (da eseguire come amministratore)", self.firewall_copy,
                                 fg=AMBER)
        self.fw_copy.pack(side="right")
        self.fw_sig, self._fw_fix = None, ""

        body = tk.Frame(r, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=10)
        left = tk.Frame(body, bg=PANEL, padx=14, pady=12)
        left.pack(side="left", fill="y")
        tk.Label(left, text="COLLEGA UN TELEFONO", fg=AMBER, bg=PANEL, font=(MONO, 10, "bold")).pack(anchor="w")
        tk.Label(left, text="Inquadra con la fotocamera", fg=DIM, bg=PANEL, font=(FONT, 9)).pack(anchor="w", pady=(0, 8))
        self.qr = tk.Canvas(left, width=232, height=232, bg="#ffffff", highlightthickness=0)
        self.qr.pack()
        self.url = tk.Label(left, text="", fg=DIM, bg=PANEL, font=(MONO, 8), wraplength=232, justify="left")
        self.url.pack(anchor="w", pady=(8, 8))
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x")
        self._btn(row, "Copia link", self.copy_link).pack(side="left")
        self._btn(row, "Nuovo link", self.new_link).pack(side="left", padx=(6, 0))
        self.openpc = self._btn(left, "Apri TabDeck sul PC", self.open_page, fg=AMBER, big=True)
        self.openpc.pack(fill="x", pady=(8, 0))
        self._btn(left, "Apri sul tablet", self.open_tablet, big=True).pack(fill="x", pady=(6, 0))
        self._build_peers(body)

        right = tk.Frame(body, bg=PANEL, padx=14, pady=12)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        dh = tk.Frame(right, bg=PANEL)
        dh.pack(fill="x")
        tk.Label(dh, text="DISPOSITIVI", fg=AMBER, bg=PANEL, font=(MONO, 10, "bold")).pack(side="left")
        # Elenco | Schema: la scelta resta solo finche' TabDeck e' aperto
        self.mode, self.ssig, self._sdata, self._stargets = "list", None, None, []
        self.mode_btn = {"schema": self._btn(dh, "Schema", lambda: self.set_mode("schema"), fg=DIM),
                         "list": self._btn(dh, "Elenco", lambda: self.set_mode("list"), fg=AMBER)}
        self.mode_btn["schema"].pack(side="right")
        self.mode_btn["list"].pack(side="right", padx=(0, 4))
        self.banner = tk.Frame(right, bg=PANEL)
        self.banner.pack(fill="x")
        self.adb = tk.Label(right, text="", fg=DIM, bg=PANEL, font=(FONT, 9), anchor="w")
        self.adb.pack(fill="x", pady=(2, 6))
        self.list = tk.Frame(right, bg=PANEL)
        self.list.pack(fill="both", expand=True)
        self.schema = tk.Canvas(right, bg=PANEL, highlightthickness=0)
        self.schema.bind("<Configure>", lambda e: self.refresh_schema(force=True))
        self.schema.bind("<Button-1>", self._schema_click)

        # annulla: torna alla configurazione di prima (pulsanti, scorciatoie, impostazioni), un passo per volta
        und = tk.Frame(r, bg=PANEL, padx=14, pady=8)
        und.pack(fill="x", padx=16, pady=(0, 10))
        self.undo_btn = self._btn(und, "Annulla ultima modifica", self.undo, big=True)
        self.undo_btn.pack(side="left")
        self.undo_lbl = tk.Label(und, text="", fg=DIM, bg=PANEL, font=(FONT, 11), anchor="w")
        self.undo_lbl.pack(side="left", fill="x", expand=True, padx=(10, 0))
        self._undone = None        # (etichetta, momento): "Annullato: ..." resta qualche secondo

        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=16, pady=(0, 14))
        self.req = tk.BooleanVar(value=self.app.devices.require)
        tk.Checkbutton(foot, text="Richiedi approvazione per i nuovi dispositivi", variable=self.req,
                       command=self.toggle_require, fg=TEXT, bg=BG, selectcolor=PANEL2, activebackground=BG,
                       activeforeground=TEXT, font=(FONT, 10)).pack(side="left")
        self._btn(foot, "Esci", self.quit, fg=ERR).pack(side="right")
        self._btn(foot, "Riavvia", self.restart).pack(side="right", padx=6)
        self._btn(foot, "Registro", self.show_log).pack(side="right")

    def _build_peers(self, body):
        """Colonna "ALTRI PC", accanto al QR: questo PC + Rinomina, il collegamento in corso (codice grande), poi
        l'elenco (scorre se lungo). Sotto il QR non c'e' posto: la finestra deve stare in uno schermo alto 768."""
        self.psig, self.pcd, self._pvars = None, None, []
        left = tk.Frame(body, bg=PANEL, padx=14, pady=12)
        left.pack(side="left", fill="y", padx=(12, 0))
        head = tk.Frame(left, bg=PANEL)
        head.pack(fill="x")
        tk.Label(head, text="ALTRI PC", fg=AMBER, bg=PANEL, font=(MONO, 10, "bold")).pack(side="left")
        self._btn(head, "Rinomina", self.rename_me).pack(side="right")
        self.me_lbl = tk.Label(left, text="", fg=DIM, bg=PANEL, font=(FONT, 9), anchor="w")
        self.me_lbl.pack(fill="x", pady=(2, 4))
        self.ppair = tk.Frame(left, bg=PANEL)
        self.ppair.pack(fill="x")
        self.pcan = tk.Canvas(left, bg=PANEL, highlightthickness=0, height=1, width=232)
        self.pcan.pack(fill="x")
        self.pbox = tk.Frame(self.pcan, bg=PANEL)
        self.pcan.create_window(0, 0, window=self.pbox, anchor="nw", width=232)
        self.pcan.bind("<MouseWheel>", self._pwheel)
        self.pbox.bind("<MouseWheel>", self._pwheel)

    def _pwheel(self, e):
        self.pcan.yview_scroll(-1 if e.delta > 0 else 1, "units")

    # --- ciclo ---
    def _tick_fast(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        if self.app.show_requested():
            self.show()
        self.root.after(200, self._tick_fast)

    def _tick(self):
        try:
            self.refresh()
        except Exception as e:   # un errore di disegno non deve fermare il ciclo
            print("finestra: %s" % e)
        self.root.after(1000, self._tick)

    def refresh(self):
        now = time.time()
        st = self.app.status()
        text = {"listening": "In ascolto su %s:%s" % (st.get("ip"), st.get("port")),
                "waiting": "In attesa della rete (%s)" % (st.get("ip") or "nessuna rete"),
                "blocked": "Rete non consentita (%s): TabDeck non ascolta qui" % st.get("ip")}.get(st.get("state"), "Avvio...")
        self.stat.configure(text=text, fg=OK if st.get("state") == "listening" else WARN)
        self.upd.configure(text=("Aggiornamento disponibile: %s" % st["update"]) if st.get("update") else "")
        adb = st.get("adb") or []
        self.adb.configure(text=("Tablet via USB: " + ", ".join(adb)) if adb else "")
        self.paint_undo(now)
        url = self.app.pair_url()
        self.openpc.configure(fg=AMBER if url else DIM)
        if url != getattr(self, "_url", None):
            self._url = url
            self.url.configure(text=url or "(nessuna rete)")
            self.draw_qr(url)
        store = self.app.devices
        if self.req.get() != store.require:
            self.req.set(store.require)
        rows = device_rows(store, now)
        new = [p for p in rows if p["kind"] == "pending" and p["id"] not in self.seen_pending]
        for p in new:
            self.seen_pending.add(p["id"])
            if self.tray:
                self.tray.notify("Nuovo dispositivo", "%s - codice %s" % (p["name"], p["code"]))
            if should_autoshow(self.last_show, now):
                self.last_show = now
                self.show()
        locked = store.locked_until > now
        sig = (locked, tuple((r["kind"], r["id"], r["name"], r.get("active"), r.get("code"),
                              _ago(r.get("last"), now)) for r in rows))
        if sig != self.sig:
            self.sig = sig
            self.draw_list(rows, locked, now)
        if self.mode == "schema":
            self.refresh_schema()
        self.refresh_peers(now)
        self.refresh_firewall()

    def refresh_firewall(self):
        fw = self.app.firewall()
        issues = tuple(fw["issues"]) if fw else ()
        self._fw_fix = fw["fix"] if fw else ""
        if issues == self.fw_sig:
            return
        self.fw_sig = issues
        if issues:
            self.fw_lbl.configure(text=firewall_text(issues))
            self.fw.pack(fill="x", padx=16, pady=(6, 0), after=self.stat)
        else:
            self.fw.pack_forget()

    def firewall_copy(self):
        if self._fw_fix:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._fw_fix)
            self.fw_copy.configure(text="Copiato: incollalo in PowerShell (amministratore)")
            self.root.after(3000, lambda: self.fw_copy.configure(
                text="Copia comando (da eseguire come amministratore)"))

    def firewall_recheck(self):
        self.app.firewall_recheck()

    # --- disegno ---
    def draw_qr(self, url):
        c = self.qr
        c.delete("all")
        if not url:
            return
        m = self.app.qr_matrix(url)
        n = len(m)
        cell = max(1, 232 // (n + 8))      # 4 moduli di margine bianco per lato: i telefoni lo leggono meglio
        off = (232 - cell * n) // 2
        for y, line in enumerate(m):
            for x, on in enumerate(line):
                if on:
                    c.create_rectangle(off + x * cell, off + y * cell, off + (x + 1) * cell, off + (y + 1) * cell,
                                       fill="#000000", width=0)

    def refresh_peers(self, now):
        me = self.app.me()
        view = peer_rows_view(self.app.peer_rows(), self.app.pair_state(), now)
        sig = (me["name"][:PCS_NAME_MAX], tuple(v[:-1] for v in view))     # il conto alla rovescia (ultimo campo) non conta
        if sig != self.psig:
            self.psig = sig
            self.me_lbl.configure(text="Questo PC: %s" % me["name"][:PCS_NAME_MAX])
            self.draw_peers(view)
        if self.pcd is not None and view and view[0].countdown:
            self.pcd.configure(text=view[0].countdown)

    def _peer_act(self, action, peer, name):
        app = self.app
        if action == "link":
            app.link(peer)
        elif action == "approve":
            app.pair_approve()
        elif action == "refuse":
            app.pair_refuse()
        elif action == "resume":
            app.pair_resume()
        elif action == "unlink":
            if not messagebox.askyesno("TabDeck", "Scollegare %s? I dispositivi arrivati da quel PC restano finche' "
                                       "non li togli." % name, parent=self.root):
                return
            app.unlink(peer)
        self.refresh_peers(time.time())

    def _peer_btns(self, parent, v, side="right"):
        for label, action, peer in v.buttons:
            fg = {"approve": OK, "refuse": ERR, "unlink": ERR}.get(action, TEXT)
            self._btn(parent, label, lambda a=action, p=peer, n=v.name: self._peer_act(a, p, n), fg=fg).pack(
                side=side, padx=(6, 0))

    def draw_peers(self, view):
        for w in self.ppair.winfo_children() + self.pbox.winfo_children():
            w.destroy()
        self.pcd = None
        self._pvars = []
        for v in view:
            if v.kind == "peer":
                continue
            bg = "#3a1512" if v.kind == "locked" else "#2e2a10"
            f = tk.Frame(self.ppair, bg=bg, padx=8, pady=6)
            f.pack(fill="x", pady=(0, 4))
            if v.title:
                tk.Label(f, text=v.title, fg=TEXT, bg=bg, font=(FONT, 9, "bold"), anchor="w").pack(fill="x")
            if v.code:
                tk.Label(f, text=v.code, fg=AMBER, bg=bg, font=(MONO, 26, "bold")).pack(pady=(2, 2))
            tk.Label(f, text=v.text, fg=ERR if v.kind == "locked" else WARN, bg=bg, font=(FONT, 9),
                     wraplength=214, justify="left", anchor="w").pack(fill="x")
            if v.countdown:
                self.pcd = tk.Label(f, text=v.countdown, fg=DIM, bg=bg, font=(FONT, 8), anchor="w")
                self.pcd.pack(fill="x")
            bf = tk.Frame(f, bg=bg)
            bf.pack(fill="x", pady=(4, 0))
            self._peer_btns(bf, v, side="left")
        n = 0
        for v in view:
            if v.kind != "peer":
                continue
            n += 1
            f = tk.Frame(self.pbox, bg=PANEL2, padx=8, pady=5)
            f.pack(fill="x", pady=2)
            top = tk.Frame(f, bg=PANEL2)
            top.pack(fill="x")
            dot = tk.Canvas(top, width=10, height=10, bg=PANEL2, highlightthickness=0)
            dot.create_oval(1, 1, 9, 9, fill=OK if v.dot == "on" else LINE, width=0)
            dot.pack(side="left", padx=(0, 6))
            self._peer_btns(top, v)
            tk.Label(top, text=v.text, fg=TEXT, bg=PANEL2, font=(FONT, 9, "bold"), anchor="w").pack(
                side="left", fill="x", expand=True)
            if v.trust is not None:
                var = tk.BooleanVar(value=v.trust)
                self._pvars.append(var)
                tk.Checkbutton(f, text=v.trust_text, variable=var,
                               command=lambda i=v.peer, x=var: self.app.set_trust(i, x.get()),
                               fg=TEXT, bg=PANEL2, selectcolor=PANEL, activebackground=PANEL2,
                               activeforeground=TEXT, font=(FONT, 8), wraplength=190, justify="left",
                               anchor="w").pack(fill="x")
            if v.note:
                tk.Label(f, text=v.note, fg=WARN, bg=PANEL2, font=(FONT, 8), wraplength=214, justify="left",
                         anchor="w").pack(fill="x")
        if not n:
            tk.Label(self.pbox, text="Nessun altro PC trovato in rete.", fg=DIM, bg=PANEL, font=(FONT, 9),
                     anchor="w").pack(fill="x")
        self.pbox.update_idletasks()
        h = self.pbox.winfo_reqheight()
        self.pcan.configure(height=min(h, PCS_MAX_H), scrollregion=(0, 0, 232, h))
        self.pcan.yview_moveto(0)

    def set_mode(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        for m, b in self.mode_btn.items():
            b.configure(fg=AMBER if m == mode else DIM)
        if mode == "schema":
            self.list.pack_forget()
            self.schema.pack(fill="both", expand=True)
            self.refresh_schema(force=True)
        else:
            self.schema.pack_forget()
            self.list.pack(fill="both", expand=True)

    def refresh_schema(self, force=False):
        """Ridisegna lo Schema solo se i dati o la misura del Canvas sono cambiati."""
        if self.mode != "schema":
            return
        data = self.app.schema_data()
        c = self.schema
        w, h = c.winfo_width(), c.winfo_height()
        sig = (repr(data), w, h)
        if sig == self.ssig and not force:
            return
        self.ssig, self._sdata = sig, data
        self._stargets = schema_targets(data, w, h) if w > 1 and h > 1 else []
        self.draw_schema(schema_layout(data, w, h) if w > 1 and h > 1 else [])

    def draw_schema(self, shapes):
        c = self.schema
        c.delete("all")
        for sh in shapes:      # testi solo come testo semplice del Canvas (i nomi arrivano anche dagli altri PC)
            k = sh[0]
            if k == "line":
                c.create_line(*sh[1:5], fill=sh[5], width=2)
            elif k == "dash":
                c.create_line(*sh[1:5], fill=sh[5], width=1, dash=(4, 3))
            elif k == "box":
                c.create_rectangle(*sh[1:5], outline=sh[5], fill=PANEL2, width=2)
            elif k == "dot":
                c.create_oval(*sh[1:5], fill=sh[5], width=0)
            elif k == "text":
                c.create_text(sh[1], sh[2], text=sh[3], fill=sh[4], anchor="w", font=(FONT, 9))

    def _schema_click(self, e):
        i = schema_hit(self._stargets, e.x, e.y)
        if i is None or not self._sdata:
            return
        d = self._sdata["devices"][i]
        if not d.get("mine") or not d.get("id"):
            messagebox.showinfo("TabDeck", "Gestiscilo da quel PC", parent=self.root)
            return
        dev_id, name, store = d["id"], d["name"], self.app.devices
        m = tk.Menu(self.root, tearoff=0, bg=PANEL2, fg=TEXT, activebackground=LINE, activeforeground=TEXT)
        if d["state"] == "pending":
            m.add_command(label="Approva", command=lambda: self._schema_act(store.approve, dev_id))
            m.add_command(label="Rifiuta", command=lambda: self._schema_act(store.refuse, dev_id))
        else:
            m.add_command(label="Rinomina", command=lambda: self._schema_act(self.rename, dev_id, name))
            m.add_command(label="Rimuovi", command=lambda: self._schema_act(self.remove, dev_id, name))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _schema_act(self, fn, *args):
        fn(*args)
        self.refresh_schema(force=True)

    def draw_list(self, rows, locked, now):
        for w in self.banner.winfo_children() + self.list.winfo_children():
            w.destroy()
        if locked:
            b = tk.Frame(self.banner, bg="#3a1512", padx=10, pady=6)
            b.pack(fill="x", pady=(6, 0))
            tk.Label(b, text="Richieste sospese — qualcuno ha il tuo link", fg=ERR, bg="#3a1512",
                     font=(FONT, 10, "bold")).pack(side="left")
            self._btn(b, "Riprendi", self.app.devices.resume).pack(side="right")
        if not rows:
            tk.Label(self.list, text="Nessun dispositivo ancora.", fg=DIM, bg=PANEL, font=(FONT, 10)).pack(anchor="w")
        for r in rows[:12]:
            pend = r["kind"] == "pending"
            bg = "#2e2a10" if pend else PANEL2
            f = tk.Frame(self.list, bg=bg, padx=10, pady=6)
            f.pack(fill="x", pady=2)
            dot = tk.Canvas(f, width=10, height=10, bg=bg, highlightthickness=0)
            dot.create_oval(1, 1, 9, 9, fill=WARN if pend else (OK if r["active"] else LINE), width=0)
            dot.pack(side="left", padx=(0, 8))
            info = tk.Frame(f, bg=bg)
            info.pack(side="left", fill="x", expand=True)
            title = ("Nuovo dispositivo: %s" % r["name"]) if pend else r["name"]
            tk.Label(info, text=title, fg=TEXT, bg=bg, font=(FONT, 10, "bold"), anchor="w").pack(fill="x")
            sub = ("%s — codice %s" % (r["ip"], r["code"])) if pend else ("%s — visto %s" % (r["ip"], _ago(r["last"], now)))
            tk.Label(info, text=sub, fg=WARN if pend else DIM, bg=bg, font=(MONO if pend else FONT, 10 if pend else 9),
                     anchor="w").pack(fill="x")
            i = r["id"]
            if pend:
                self._btn(f, "Rifiuta", lambda i=i: self.app.devices.refuse(i), fg=ERR).pack(side="right")
                self._btn(f, "Approva", lambda i=i: self.app.devices.approve(i), fg=OK).pack(side="right", padx=6)
            else:
                self._btn(f, "Rimuovi", lambda i=i, n=r["name"]: self.remove(i, n)).pack(side="right")
                self._btn(f, "Rinomina", lambda i=i, n=r["name"]: self.rename(i, n)).pack(side="right", padx=6)

    # --- azioni ---
    def show(self):
        r = self.root
        self.app.hidden = False
        r.deiconify()
        r.lift()
        r.attributes("-topmost", True)
        r.after(300, lambda: r.attributes("-topmost", False))
        r.focus_force()

    def hide(self):
        self.root.withdraw()
        self.app.hidden = True
        if not self.told_tray and self.tray:
            self.told_tray = True
            self.tray.notify("TabDeck", "TabDeck resta attivo qui. Clic destro per uscire.")

    def copy_link(self):
        if self._url:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._url)

    def new_link(self):
        store = self.app.devices
        if store.require:
            if not messagebox.askyesno("Nuovo link", "Creo un nuovo link e un nuovo QR?\n\nIl link vecchio smette di "
                                       "funzionare per i dispositivi nuovi. Quelli approvati restano collegati: "
                                       "controlla l'elenco e rimuovi quelli che non riconosci.", parent=self.root):
                return
        else:
            # approvazione spenta: chi ha usato il link vecchio e' gia' nell'elenco come approvato, quindi
            # cambiare solo il link non lo fermerebbe. Si scollegano tutti.
            if not messagebox.askyesno("Nuovo link", "Creo un nuovo link e un nuovo QR?\n\nL'approvazione e' spenta, "
                                       "quindi per chiudere fuori chi ha il link vecchio scollego TUTTI i dispositivi: "
                                       "ricollegali inquadrando il nuovo QR (il tablet via USB si riapre da solo).\n\n"
                                       "Consiglio: accendi anche \"Richiedi approvazione\".", parent=self.root):
                return
            store.revoke_all()
        self.app.rotate_token()
        self.refresh()

    def paint_undo(self, now):
        info = self.app.undo_info()
        self.undo_btn.configure(fg=TEXT if info else DIM)
        if self._undone and now - self._undone[1] < 5:
            self.undo_lbl.configure(text="Annullato: %s" % self._undone[0], fg=OK)
        else:
            self.undo_lbl.configure(text=undo_text(info, now), fg=DIM)

    def undo(self):
        label = self.app.undo()
        if label:
            self._undone = (label, time.time())
        self.paint_undo(time.time())

    def open_page(self):
        if not self.app.open_page():
            messagebox.showinfo("TabDeck", "TabDeck non e' in ascolto: accendi l'hotspot e riprova.", parent=self.root)

    def open_tablet(self):
        def run():      # adb puo' metterci qualche secondo: la finestra non si blocca
            r = self.app.open_tablet()
            msg = TABLET_MSG.get(r)
            if msg:
                self.q.put(lambda: messagebox.showinfo("TabDeck", msg, parent=self.root))
        threading.Thread(target=run, name="apri-tablet", daemon=True).start()

    def rename_me(self):
        n = simpledialog.askstring("Rinomina", "Nome di questo PC:", initialvalue=self.app.me()["name"],
                                   parent=self.root)
        if n:
            self.app.rename_me(n)
            self.refresh_peers(time.time())

    def toggle_require(self):
        self.app.devices.set_require(self.req.get())

    def rename(self, dev_id, name):
        n = simpledialog.askstring("Rinomina", "Nome del dispositivo:", initialvalue=name, parent=self.root)
        if n:
            self.app.devices.rename(dev_id, n)

    def remove(self, dev_id, name):
        store = self.app.devices
        if store.require:
            if messagebox.askyesno("Rimuovi", "Rimuovere %s?\n\nAlla sua prossima azione vedra' un codice e "
                                   "dovrai approvarlo di nuovo da qui." % name, parent=self.root):
                store.remove(dev_id)
            return
        # approvazione spenta: basta il link per rientrare, quindi togliere e basta non servirebbe a niente
        ans = messagebox.askyesnocancel(
            "Rimuovi", "L'approvazione e' spenta: con il link %s potrebbe rientrare subito.\n\n"
            "Si = accendo l'approvazione e lo rimuovo (dovra' essere approvato di nuovo)\n"
            "No = lo tolgo solo dall'elenco\nAnnulla = lascio tutto com'e'" % name, parent=self.root)
        if ans is None:
            return
        if ans:
            store.set_require(True)
            self.req.set(True)
        store.remove(dev_id)

    def show_log(self):
        t = tk.Toplevel(self.root, bg=BG)
        t.title("TabDeck - registro")
        t.geometry("760x420")
        txt = tk.Text(t, bg=PANEL, fg=TEXT, font=(MONO, 9), insertbackground=TEXT, relief="flat", wrap="none")
        txt.pack(fill="both", expand=True)
        txt.insert("end", "\n".join(self.app.log_tail()) or "(registro vuoto: con la console i messaggi vanno li')")
        txt.see("end")
        txt.configure(state="disabled")

    def restart(self):
        self.app.restart(hidden=self.app.hidden)

    def quit(self):
        self.app.quit()


def run(app):
    """app: version, icon_path, start_hidden, devices (DeviceStore), status() -> dict, pair_url() -> str|None,
    qr_matrix(text), rotate_token(), log_tail(), show_requested(), make_tray(on_open, on_restart, on_quit) -> Tray|None,
    restart(hidden), quit(), undo_info() -> {"label","t"}|None, undo() -> etichetta|None, open_page() -> bool."""
    w = Window(app)
    w.root.mainloop()
