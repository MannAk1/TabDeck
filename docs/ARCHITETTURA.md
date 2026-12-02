# TabDeck — come funziona

Questo documento spiega il funzionamento di ogni parte, il modello di sicurezza e le regole di
prestazioni (con le misure fatte sul tablet). I commenti nel codice rimandano qui per i dettagli.

---

## 1. Panoramica

```
 Tablet (Chrome 81)                       PC (Windows)
 ┌──────────────────┐   HTTP + token   ┌──────────────────────────────────────────┐
 │ pagina web       │ ───────────────> │ tabdeck.py (ThreadingHTTPServer, :8765)   │
 │ index.html       │ <─────────────── │  ├─ Windows: volume, finestre, tasti,     │
 │ style.css        │   JSON / HTML    │  │   mouse, OCR, monitor (ctypes)          │
 │ app.js           │                  │  ├─ Discord: RPC sulla named pipe locale   │
 └──────────────────┘                  │  └─ Helldivers 2: input + lettura schermo  │
        ▲  adb (USB): apre la pagina    └──────────────────────────────────────────┘
        └──────────────────────────────────────── main(): controlla il tablet ogni 3 s
```

- **Un solo processo Python**, solo libreria standard + `ctypes` (nessun pacchetto da installare:
  niente catena di dipendenze da fidarsi).
- **Il PC è la fonte di verità**: il tablet mostra lo stato e invia comandi; ogni comando viene
  validato sul PC.
- La pagina arriva **in una sola risposta** (stile e script in linea) e poi parla con il PC con
  piccole richieste JSON.

### Avvio (`main()`)
Dal 1.2.0 TabDeck gira con `pythonw.exe` (niente console). Opzioni: `--open` (apre la pagina sul tablet via adb),
`--tray` (parte nascosto: solo l'icona vicino all'orologio; usata dall'avvio automatico), `--restart` (lanciato da
Riavvia / aggiornamento). `tabdeck.bat` resta per lavorarci con la console.
0. Una sola istanza per porta (`single_instance`, mutex `Local\TabDeck-<porta>` + evento `Local\TabDeck-<porta>-show`):
   un secondo avvio normale accende l'evento (la finestra dell'istanza attiva si mostra) ed esce subito (codice 3);
   con `--restart` invece aspetta fino a 15 s che la vecchia istanza esca.
   Senza console `print` va in `data/tabdeck.log` (`setup_log`, oltre 256 KB tiene l'ultima meta'; mai un valore `t=`, nemmeno vecchio o sbagliato).
   All'avvio (`migrate_startup_lnk`): se il collegamento in Esecuzione automatica e' quello della 1.1.0 (punta a
   `tabdeck.bat` di questa cartella) diventa `pythonw tabdeck.py --open --tray`: chi aggiorna dall'app non
   riesegue l'installazione. Collegamenti di altri programmi o cartelle non si toccano.
1. Crea `DEVICES` (`devices.DeviceStore`, `data/devices.json`) e carica il token (`data/token.txt`, creato al primo avvio).
2. Legge `data/config.json` (rete, porta, adb). Ogni 3 s: legge l'indirizzo del PC; se è sulla rete consentita (`ALLOWED_NETS`) avvia/riavvia il
   server su quell'indirizzo, altrimenti lo ferma.
3. Con `--open` controlla i dispositivi adb: a un tablet nuovo (o se cambia l'indirizzo) apre la pagina
   con il token nell'URL; la pagina lo toglie subito dalla barra (`history.replaceState`) e da lì in poi
   usa il cookie.
4. Thread in background: icone dei programmi, `_ctrl_watch` (chiamate manuali HD2), `_remap_thread`
   (beta), `DISCORD`, e `serve_loop` (punti 2-3) nel thread "server".
5. Thread principale: la finestra sul PC (`gui.py`, tkinter) e l'icona di notifica (`tray.py`, thread suo,
   `Shell_NotifyIconW` via ctypes). La finestra non importa tabdeck.py: riceve un oggetto `_App`; gli altri
   thread non toccano Tk (coda svuotata con `after`). X = nascondi nell'area di notifica; Esci (`quit_tabdeck`)
   ferma server e icona, salva i dispositivi e termina (dopo 3 s comunque).
   La finestra ha anche **Annulla ultima modifica** (`undo_last`, vedi sotto) e **Apri TabDeck sul PC**
   (apre `pair_url() + "&pc=1"` nel browser) e **Apri sul tablet** (anche nel menu dell'icona: `_App.open_tablet`,
   riapre `pair_url()` via adb su ogni tablet in `STATUS["adb"]`, in un thread; messaggi `gui.TABLET_MSG`).

### Storico delle modifiche (`storico.py`, `data/storico/`)
- Prima di ogni modifica fatta da una richiesta (`POST /layout` righe e scorciatoie, `POST /settings`) si legge
  `layout.json` + `settings.json` (`cfg_before`); dopo il salvataggio, se qualcosa e' cambiato, la copia di prima
  va in `data/storico/<ms>.json` con un'etichetta ("Pulsanti salvati", "Tema → Notte"...) (`cfg_after`).
  Si tengono le ultime 30. HD2, dispositivi, token e Discord non ci sono.
- `undo_last()` riscrive la copia piu' recente, rilegge il layout in memoria (`reload_layout`) e la toglie: ogni
  pressione torna indietro di un passo. Nessun "ripristina".
- `CFG_REV` cresce a ogni modifica e annullamento ed e' in `/state`: la pagina, quando cambia, rifa' Generale e le
  impostazioni sul posto (`cfgSeen` -> `refreshGeneral`, che riceve anche `settings` e `rev` da `GET /general`).

### Dispositivi e approvazione (`devices.py`)
- Ogni browser ha un ID casuale (128 bit): cookie `tdd` + `localStorage` (l'app dalla schermata Home di iOS ha
  cookie suoi), mandato dalla pagina in `X-Device`.
- `Handler._auth`: entra chi ha il token giusto oppure un ID approvato (cosi' "Nuovo link" non scollega gli
  approvati). Con l'approvazione accesa un ID sconosciuto resta "in attesa": la pagina mostra `web/wait.html`
  con un codice di 4 cifre e chiede `/devstate` ogni 2 s; il PC mostra lo stesso codice con Approva / Rifiuta.
  Ogni richiesta con un ID valido lo registra (niente accessi invisibili); senza ID non si crea nulla.
- Niente doppioni (`DeviceStore._add`): quando un ID nuovo viene approvato (o registrato con l'approvazione
  spenta, o "Questo PC"), una voce con lo stesso User-Agent e lo stesso IP viene sostituita (cookie perso,
  riconnessione); il nome dato con Rinomina resta. Un ID nuovo resta comunque "in attesa" se l'approvazione e' accesa.
- Limiti: una richiesta per IP, codice valido 2 min, Rifiuta blocca IP e ID 10 min, 3 rifiuti in 10 min
  sospendono le richieste per 30 min ("Riprendi" nella finestra). Approvare, cambiare l'interruttore o il token:
  **solo dalla finestra sul PC**, nessuna richiesta di rete puo' farlo.
- Su disco solo l'interruttore e gli approvati (scrittura atomica; "visto alle" al massimo ogni 60 s). Un approvato
  arrivato da un altro PC ha anche `via` (ID di quel PC), `ref` (la sua etichetta del dispositivo) e gli `aliases`
  (ritorni a casa): vedi §3c.
  Installazione esistente senza `devices.json` = approvazione spenta; installazione nuova = accesa.
- "Apri TabDeck sul PC": una richiesta con token giusto, `pc=1` e indirizzo uguale a quello del server (cioe' dal
  PC stesso, `pc_admit`) entra subito come "Questo PC" (`DeviceStore.admit`). Da altri indirizzi `pc=1` non conta.

---

## 2. Le parti di `tabdeck.py`

| Sezione (cerca il titolo nel file) | Cosa fa |
|---|---|
| `PULSANTI`, `GROUPS`, `FAVORITES` | configurazione dei riquadri: tasti (`keys`) o programmi (`run`, lista argv). |
| `HELLDIVERS 2 - stratagemmi` | tabella dei codici; `HD2` = tasti e tempi di inserimento. |
| `Righe di Generale modificabili` | righe Preferiti/Sistema/Strumenti (`DEFAULT_ROWS` per le installazioni nuove), scorciatoie personali, `data/layout.json`. Dopo "Salva" la pagina chiede `GET /general` (stesso HTML di `render_general`) e sostituisce Generale sul posto, senza ricaricare. |
| `volume di Windows` | Core Audio via COM in ctypes (`_com` chiama i metodi per indice della vtable). |
| `finestre aperte sul PC` | `list_windows` (come la barra delle applicazioni), app attive, focus/minimizza. |
| `icone vere dei programmi` | icone estratte dalla shell di Windows, salvate in `cache/icons`. |
| `Discord` | client RPC sulla named pipe di Discord (vedi §4). |
| `mixer` | volume per singola app (sessioni audio). |
| `"in riproduzione"` | brano corrente via WinRT (GlobalSystemMediaTransportControls) in ctypes. |
| `monitor del PC` | contatori PDH + GPU NVIDIA (NVML); campiona **solo** mentre la sezione è aperta. |
| `testo sullo schermo: OCR` | OCR di Windows (WinRT) per leggere il menu/HUD di HD2. |
| `input a scancode` / `touchpad e tastiera` | SendInput: tasti per i giochi, clic e rotella, testo. Il movimento del touchpad passa da `MouseSmoother` (vedi §5) e sposta il cursore con `SetCursorPos` (`move_cursor`): niente accelerazione di Windows. |
| `sincronizzazione equipaggiamento` | legge il menu stratagemmi dallo schermo. |
| `PAGINA WEB` | unisce `web/*` in memoria; `render_page` riempie i segnaposto `__NOME__`. |
| `class Handler` | tutte le richieste HTTP (vedi §3 per i controlli). |
| `ALTRI PC COLLEGATI` | rotte `/hello`, `/peer/*`, `/switch`, `/?tk=`, ricerca in rete, Schema, azioni della finestra (vedi §3c). |
| `main`, `restart_tabdeck`, adb | avvio, riavvio dal tablet, apertura pagina via USB. |

### Helldivers 2 (sintesi)
- **Mai lettura della memoria del gioco** (rischio ban anti-cheat): solo cattura dello schermo (GDI) e
  stato di tastiera/mouse.
- Uno stratagemma viene digitato **solo se HD2 è la finestra in primo piano** (`send_stratagem`,
  altrimenti `NotInGame` -> 409).
- Flusso di una chiamata: codice -> "LANCIA" -> rilascio del tasto sinistro -> "IN ARRIVO" (OCR dell'HUD)
  -> ricarica. Durate imparate dal gioco (`data/hd2_cooldowns.json`), poi previste senza più leggere lo
  schermo (`all_known()`).
- Remap Ctrl+WASD -> frecce: **beta, spento di default**.

---

## 3. Sicurezza

### Modello
Il server può **comandare il PC** (tasti, testo, programmi): chi ha il token ha di fatto il controllo
della tastiera. Tutta la difesa serve a che **solo il tablet** abbia il token e possa raggiungere la porta.

### Controlli in atto
| Livello | Controllo | Dove |
|---|---|---|
| Rete | Firewall di Windows: porta 8765 aperta **solo** alla rete dell'hotspot (/28, es. 172.20.10.0/28) e **solo** per il Python di TabDeck. TabDeck controlla la regola in sola lettura (§3c). | regole "TabDeck (TCP 8765, hotspot)" (pythonw.exe) e "TabDeck (TCP 8765, hotspot, console)" (python.exe); `firewall.py` |
| Rete | Il server ascolta **solo sulla rete dell'hotspot** (`ALLOWED_NETS`); su altri Wi-Fi resta chiuso. | `main()` |
| Accesso | Token casuale (`secrets.token_urlsafe(18)`, 24 caratteri) richiesto su **ogni** richiesta; confronto a tempo costante (`hmac.compare_digest`). | `Handler._token_ok` |
| Accesso | Cookie `HttpOnly` + `SameSite=Strict`: altri siti aperti sul tablet non possono usarlo (per questo l'arrivo da un altro PC senza iframe passa dalla pagina di rimbalzo, §3c; dentro l'iframe non si usano cookie). | `do_GET "/"` |
| Accesso | Approvazione dei nuovi dispositivi dal PC (codice di 4 cifre), con limiti contro chi avesse il link; "Nuovo link" invalida il token. | `devices.py`, `Handler._auth`, `gui.py` |
| Comandi | Dalla rete si può attivare **solo** un id di pulsante esistente; i programmi partono come lista argv **senza shell**. | `/press`, `trigger` |
| Comandi | App aggiunte dal tablet: solo programmi con una finestra **aperta ora** (percorso .exe esistente o AUMID dello Store validato con regex). | `open_specs`, `_spec_ok` |
| Comandi | Scorciatoie personali: solo tasti della lista `KEY_CHOICES` + modificatori. | `key_spec_ok` |
| Input | Corpo delle richieste limitato (1 KB, 8 KB per il testo); valori controllati (regex, liste ammesse, intervalli). | `do_POST` |
| Pagina | Testo che viene da fuori (titoli finestre, nomi Discord, brani, nomi di PC e dispositivi) inserito **sempre** con `esc()` o `textContent`; mai codice dinamico (`eval`). | `web/app.js` |
| Più PC | Rotte `/peer/*` senza token ma solo dalla rete dell'hotspot, abbinamento solo con Collega premuto su entrambi, messaggi e risposte firmati, ID dei dispositivi mai tra i PC (§3c). | `peers.py`, `Handler._peer` |
| Pagina | Intestazioni: `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`; SVG serviti con CSP che blocca script. `DENY` vale per **ogni** risposta **tranne** l'arrivo `?e=1` e la sua pagina d'attesa (§3c, "Cambio PC dentro la pagina"): quelle mandano `Content-Security-Policy: frame-ancestors <origine salvata del PC collegato che ha emesso il biglietto>` e nessun `Set-Cookie`, cosi' solo quel PC puo' metterle in un iframe. | `Handler._send(frame=...)`, `peer_origin` |
| File | Percorsi serviti solo da nomi validati (regex): niente `../`. `/icon/<nome>.svg` e' **pubblico** (file statici senza segreti, come le icone della schermata Home: un `<img>` dentro l'iframe non puo' mandare `X-Token`), ma il nome e' validato e l'SVG esce con la CSP che blocca script. `/appicon/` e `/cover/` restano con token e si caricano via XHR (§3c). | `/icon/`, `/appicon/`, `/cover/` |
| Log | Il token viene sostituito con `***`; il testo digitato non viene mai scritto. | `log_message`, `/type` |
| Segreti | `data/` esclusa da git; i segreti Discord restano nel profilo utente. | `.gitignore` |
| YouTube | Il server del player ascolta solo su `127.0.0.1:<porta+100>`, accetta solo `Host: localhost:<porta>` e un segreto casuale nell'URL della pagina (confronto a tempo costante): altri siti aperti nel browser del PC non possono comandarlo. Id video validati con regex; titoli tagliati a 200 caratteri. | `youtube.py` (`_Handler`), `Handler._yt` |
| Discord | Scambio del token OAuth solo con `https://discord.com`; accesso revocabile (⚙ -> Discord -> Scollega). | `Discord._token_req` |

### Rischi accettati (e perché)
- **HTTP senza cifratura sull'hotspot**: chi fosse collegato allo stesso hotspot potrebbe leggere il token (e, con più PC, quello che passa tra dispositivo e PC: limiti in §3c).
  L'hotspot è il telefono dell'utente; HTTPS con certificato autofirmato su Chrome 81 / Android 4.4 sarebbe
  scomodo (avvisi) e fragile. Se in futuro altri dispositivi usassero l'hotspot: rigenerare il token
  (cancellare `data/token.txt`) e valutare HTTPS.
- **Chi ha il token controlla la tastiera** (`/type`, scorciatoie): è lo scopo dell'app.
- Le immagini degli avatar Discord le scarica il tablet da `cdn.discordapp.com` (senza referrer).

---

## 3b. Installazione, configurazione, aggiornamenti

### `data/config.json`
Scritto dall'installer: `{"allowed_nets": ["192.168.1."], "port": 8765, "adb": "..."}`. Ogni chiave
mancante o non valida torna al valore predefinito (`load_config`), quindi senza file TabDeck si comporta
come sul PC originale (hotspot `172.20.10.`, porta 8765, adb cercato nei posti soliti).

### Installer (`installa.ps1`, lanciato da `installa.bat` / `disinstalla.bat`)
Passi, ognuno con "cosa / perche'" e conferma `[S/N]`: copia in una cartella stabile + `Unblock-File`
(Mark-of-the-Web) -> Python >= 3.10 (lo stub dello Store conta come assente; winget, poi PATH riletto dal
registro) -> rete di casa (`Get-NetIPConfiguration` con gateway; prefisso per ottetti interi) -> se la rete
e' Pubblica, proposta di renderla Privata -> regole firewall `TabDeck (TCP <porta>, rete locale)` (Program = pythonw.exe, lo
stesso del collegamento di avvio) e `TabDeck (TCP <porta>, rete locale, console)` (Program = python.exe della stessa installazione,
quello di `tabdeck.bat`), entrambe con RemoteAddress = la sottorete e profili Private+Domain -> collegamento in
Esecuzione automatica -> avvio + pagina `/pair`. I comandi da amministratore passano da UNA sola
elevazione (`-EncodedCommand`). `-DryRun` stampa le azioni senza farle. In disinstallazione `data/` si
cancella solo scrivendo `CANCELLA`. Il file e' solo ASCII (PowerShell 5.1 legge i file senza BOM come ANSI)
e, come i `.bat`, resta CRLF anche nello zip (`.gitattributes`: `-text`).

### Abbinamento (`/pair`, `tdqr.py`)
Pagina con il QR di `http://<IP>:<porta>/?t=<token>`. Non chiede il token, quindi risponde SOLO a richieste
che arrivano dal PC stesso (`pair_allowed`: indirizzo del client = indirizzo su cui ascolta il server, o
127.0.0.1); dagli altri dispositivi 403. `tdqr.py` e' un codificatore QR minimo (byte, livello M,
versioni 1-10) senza dipendenze.

### Aggiornamenti (`/update` + `updater.py`)
- `UPDATE_REPO` = repository GitHub. `a=check` legge `releases/latest` (tag `vX.Y.Z`, note, `zipball_url`).
- Sicurezza: solo HTTPS verso `api.github.com`, `codeload.github.com`, `github.com`, controllato anche a ogni
  reindirizzamento (`_SafeRedirect`); zip <= 20 MB; `check_zip` rifiuta percorsi con `..`, assoluti o con
  lettera di unita', piu' cartelle principali, file in `data/ cache/ backup/`, zip senza `tabdeck.py`.
- `a=apply`: scarica in `cache/update/`, controlla, copia `updater.py` in `cache/update/updater_run.py`
  (cosi' puo' sostituire se stesso), lo avvia staccato e TabDeck si chiude. `updater.py`: aspetta la
  chiusura, copia il codice in `backup/v<vecchia>/` (ultime 3), estrae lo zip (mai `data/`, nessun file
  cancellato), avvia `tabdeck.bat` e aspetta `data/update_ok.json` con la nuova versione (scritto da
  `main()` appena partito, indipendente dalla rete). Entro 45 s niente segnale -> chiude la nuova, rimette
  la copia, riavvia la vecchia. Esito in `data/update_result.json` (mostrato una volta), dettagli in
  `cache/update.log`.
- `a=rollback`: rimette l'ultima copia in `backup/`.
- Controllo automatico: 60 s dopo l'avvio, al massimo una volta al giorno, se `updchk` e' acceso; mostra solo
  un pallino sull'ingranaggio.

### Pubblicare una versione
`pubblica.bat -Note "..."`: albero pulito, `VERSION` maggiore dell'ultimo tag, controllo che nei file
pubblicati non ci siano token, segreti Discord o percorsi personali, poi tag + push + release con `gh`.

---

### Telefoni (layout e app a tutto schermo)
- Tutte le regole per i telefoni sono in fondo a `web/style.css`, in due media query: verticale
  `(max-width:600px)`; orizzontale `(max-height:500px)` E densita' >= 2 (o schermo >= 2,1:1). Il tablet
  (962x481 a densita' 1,33 con la barra di Chrome) non corrisponde a nessuna: resta identico.
- Audio in verticale sta in una schermata sola (i cursori del volume sono verticali: niente pagina da scorrere).
- Tocchi: `lastScroll` (evento scroll in cattura su tutto il documento) annulla il tocco se qualcosa scorre o
  stava scorrendo da < 150 ms; il menu finestra si apre tenendo premuto (HOLD_MS) col dito ancora giu' e
  ignora i tocchi finche' il dito non si alza (+450 ms), perche' Safari manda un "tap" al rilascio.
- App per la schermata Home: `/manifest.json?t=<token>` (display fullscreen, start_url con il token: le app
  aggiunte alla Home possono avere cookie separati) e icone pubbliche `/apple-touch-icon.png`, `/icon-512.png`.
  Su iPhone il token resta nella barra indirizzi (Safari salva quell'indirizzo per l'icona); zoom con due dita
  bloccato (`gesturestart`, `touch-action: pan-x pan-y`, body fisso).
- Link diretti per le prove: `/#mix`, `/#set-td`, ... (sezione o scheda delle impostazioni aperta all'avvio).

### Fascia finestre e barra in basso
- Le finestre aperte stanno in una fascia fissa a destra (`#wband`, 54 px), in ogni sezione: tocco = primo piano,
  tenendo premuto = menu finestra. La maniglia in alto (o uno scorrimento verso sinistra) la allarga a 250 px coi
  titoli. In Generale l'elenco arriva con `/state`; nelle altre sezioni la pagina chiede `/windows` ogni 1,2 s.
  `.pane` ha `margin-right` per non finirci sotto; z-index 8 (sotto `.gpop` e `#wmenu`).
- Sezioni, Audio, Touchpad, **PC** (solo con almeno un PC collegato: `PCS` ha 2 o più voci) e impostazioni sono quadrati gialli fissi
  in fondo a destra della barra, sotto la fascia. Il nome del PC attuale sta accanto alla batteria (nascosto sui telefoni).
- Impostazioni "di questo dispositivo" (non del PC) in `localStorage` (`td_fs`: schermo intero sì/no).
- Impostazioni > Pulsanti: la riga si riordina trascinando (o con le frecce).

---

## 3c. Più PC collegati (`peers.py`, `firewall.py`, sezione "ALTRI PC COLLEGATI" di `tabdeck.py`)

Ogni PC fa girare il **suo** TabDeck (suo token, layout, sezioni, dispositivi). I PC si collegano a coppie con una chiave
comune; cambiare PC = l'altro PC si apre in un `<iframe>` dentro la pagina di casa con un biglietto monouso (il dispositivo non
lascia mai la pagina: Android resta a schermo intero, l'app di iPhone senza barre). Nessun comando passa da un PC all'altro
e nessuna pagina mescola due origini (la pagina di casa e quella dell'altro PC sono documenti separati che si parlano solo con `postMessage`).

### File
| File | Cosa |
|---|---|
| `peers.py` | Solo libreria standard, non importa `tabdeck` (come `devices.py`): DH + HKDF + SAS, firme, `PeerStore`, `Pairing`, `Tickets`, `safe_name`. Testato con orologio finto. |
| `firewall.py` | Controllo (sola lettura) della regola del firewall e comando di correzione. |
| `data/pc.json` | `{id, name}` di questo PC (id = 32 esadecimali, solo un indirizzo logico, mai usato per autenticare; nome predefinito = nome del computer). |
| `data/peers.json` | `{"peers": {id: {name, ip, port, key (hex), trust, added}}}`: PC collegati, **con la chiave**. Come tutta `data/` non viene mai servito ne' scritto nei log; scrittura atomica. |
| `devices.py` | `via`/`ref`/`aliases` sui dispositivi, `find_via`, `admit_via`, `pend_via`, `add_alias`. |
| `gui.py` | Colonna "Altri PC", Elenco/Schema, banner del firewall. La logica di disegno e' in funzioni pure (`peer_rows_view`, `schema_layout`, `schema_hit`, `firewall_text`). |
| `web/app.js` | Quadrato PC, elenco (aggiornato a ogni `/state`), nome in barra, `LOCAL` esportato/importato, iframe `#remote` e messaggi. |

### Rotte
| Rotta | Chi la chiama | Regole |
|---|---|---|
| `GET /hello` | ricerca in rete | Pubblica: `{app, id, name, ver, proto}`. Solo da `ALLOWED_NETS` (e 127.0.0.1). |
| `POST /peer/hello` | lato B dell'abbinamento | `{proto, id, name, port, commit}`: risponde (pubblica e nonce di A) solo se Collega e' aperto (2 min) verso l'ID del mittente, altrimenti 403. Non firmata (la chiave non esiste ancora). |
| `POST /peer/reveal` | lato B dell'abbinamento | `{id, pub, nonce}` dopo la risposta a `/peer/hello`: `{ok: true}` solo se tornano con l'impegno, altrimenti 403. Non firmata, stesse regole di `/peer/hello`. |
| `POST /peer/confirm`, `/peer/cancel` | abbinamento | Firmate con la chiave del tentativo in corso (`Pairing.pending_key`) o, se il collegamento e' gia' salvato, con quella salvata (conferma ripetuta = ok). |
| `GET /peer/status` | Schema, verifica dell'IP | Firmata; `{name, devices:[{ref,name,active,last,pending}]}`: mai ID, token, chiavi o indirizzi. |
| `POST /peer/ticket` | `/switch` dell'altro PC | Firmata; vedi sotto. |
| `POST /peer/unlink` | Scollega dell'altro PC | Firmata; toglie il collegamento qui. |
| `POST /switch` | la pagina (token + dispositivo approvato) | `{to, tab, local}` -> chiede il biglietto all'altro PC -> `{url}` oppure `{err:"down", name}`. L'URL vale solo se comincia con `http://<ip>:<porta>/?tk=` dell'indirizzo **salvato** di quel PC. |
| `GET /?tk=<biglietto>&e=1` | l'iframe della pagina di casa | Senza token ne' cookie. Vedi "Cambio PC dentro la pagina (iframe)". |
| `GET /?tk=<biglietto>[&h=1&d=<id>]` | il browser, arrivando dall'altro PC (navigazione) | Senza token. Vedi "Arrivo": ripiego raggiungibile da URL, la pagina non lo usa piu'. |

Tutte le `/peer/*` e `/hello` valgono solo dalla rete dell'hotspot (`peer_ip_ok`), con `Host` controllato come ogni rotta,
corpo <= 4 KB, risposta letta <= 64 KB.

### Collegare due PC (abbinamento)
- **Finestra di 2 minuti** (`PAIR_WINDOW`) aperta da **Collega** su ognuno dei due PC; un solo tentativo per volta. Fuori
  dalla finestra le rotte di abbinamento rispondono 403.
- **Ruoli**: A riceve `/peer/hello`, B lo manda; manda il PC con l'ID **maggiore** (confronto delle stringhe). B rimanda
  l'hello ogni secondo (`_hello_loop`) finche' A risponde, poi `/peer/reveal` ogni secondo finche' A lo accetta.
- **Impegno prima dei valori** (tre passi): 1) B manda solo `commit` = SHA-256(`tabdeck-commit-v1` + (lunghezza a 2 byte + valore)
  di idB, pubB, nonceB); 2) A risponde con pubA e nonceA; 3) B rivela pubB e nonceB, A controlla che tornino con l'impegno
  (`compare_digest`). Cosi' ognuno dei due riceve i valori dell'altro solo dopo aver fissato i suoi. A ricava chiave e codice al
  passo 3; B al passo 2, ma mostra il codice solo dopo l'ok al passo 3. Un hello con un impegno diverso nello stesso tentativo e'
  rifiutato; lo stesso hello (o la stessa rivelazione) ripetuto ha la stessa risposta.
- **Scambio**: Diffie-Hellman nel gruppo RFC 7919 **ffdhe3072** (g = 2), solo `secrets` e `pow`. Pubbliche da 384 byte
  big-endian, nonce da 16 byte; ogni pubblica ricevuta e' validata (1 < x < p-1 e x^q mod p == 1). Chiave = HKDF-SHA256
  (ikm = segreto, salt = nonceA+nonceB, info = `tabdeck-peer-v1`+idA+idB). Gli esponenti privati sono nuovi a ogni
  tentativo e non si salvano mai.
- **Codice (SAS)**: 6 cifre da HMAC-SHA256(chiave, `"sas"` + trascrizione); trascrizione = `tabdeck-pair-v1` + (lunghezza a 2
  byte + valore) di idA, idB, pubA, pubB, nonceA, nonceB. Chi si mettesse in mezzo deve scegliere i suoi valori verso ciascun
  PC prima di conoscere quelli casuali di quel PC (l'impegno), quindi non puo' provarne molti finche' i codici coincidono:
  ottiene codici uguali solo per caso, 1 volta su 10^6 per tentativo. L'utente preme **Approva su entrambi** solo se coincidono.
- **Conferma legata al ruolo**: dopo Approva ogni PC manda `POST /peer/confirm` con HMAC(chiave, `"confirm"` + ruolo + trascrizione),
  ruolo A o B del **mittente**: la conferma di un PC rimandata a lui stesso non vale. Il ciclo di invio riprova ogni secondo
  fino alla scadenza. Il collegamento si salva (`PeerStore.add`, fiducia spenta) solo quando **questo PC ha approvato e l'altro ha
  confermato**; prima non c'e' niente su disco. Un MAC sbagliato chiude il tentativo.
- **Fallimenti**: rifiuto, annullo (anche dell'altro PC) o scadenza quando c'e' gia' una chiave, pubblica non valida, rivelazione
  che non torna con l'impegno o cambiata, MAC sbagliato: 3 in 10 minuti sospendono l'abbinamento per 30 minuti (**Riprendi** nella
  finestra). Messaggi malformati e Annulla prima che l'altro PC abbia risposto non contano.

### Messaggi firmati (dopo l'abbinamento)
- Richiesta: `X-Peer` (ID del mittente), `X-Ts` (secondi), `X-Sig` = HMAC-SHA256(chiave, metodo \n percorso \n ts \n mittente \n
  destinatario \n corpo). Mittente e destinatario sono nella firma, quindi una richiesta rimandata al suo mittente non vale.
- Il percorso porta `n=<nonce>` (8 byte casuali, anch'esso firmato): due richieste uguali nello stesso secondo non sembrano una
  ripetizione e la risposta vale solo per quella richiesta.
- Il ricevente accetta ts entro **±120 s** (`SIG_SKEW`: gli orologi si sfasano dopo la sospensione) e **mai due volte la
  stessa firma** (cache `SigCheck` che dimentica dopo 120 s).
- **Anche le risposte sono firmate**: metodo `"RESP"`, stesso percorso, mittente = chi risponde, destinatario = chi ha chiamato,
  cache di ripetizione separata (`RESP_CHECK`). Chi chiama scarta una risposta senza firma valida come se l'altro PC fosse spento
  (`peer_http` -> `None`); l'attesa e' un tempo **totale** di 3 s (`PEER_TIMEOUT`), anche se l'altro manda un byte alla volta.
- Un PC che non ci conosce (collegamento tolto mentre eravamo spenti) risponde 403 `{"unlinked": true}` **non firmato**: serve
  solo a mostrare "L'altro PC non riconosce piu' questo collegamento" (`PEER_UNLINKED`, in memoria); non cancella mai la
  chiave, per non farsi azzerare un collegamento da chi risponde al posto suo. Si chiude con Scollega.

### Indirizzo dell'altro PC
La ricerca (sotto) non e' autenticata. Un PC collegato visto a un IP diverso da quello salvato diventa solo **candidato**
(`PeerStore.seen`); l'indirizzo cambia (`confirm_ip`) solo dopo un `GET /peer/status` firmato verso quel candidato la cui risposta
e' firmata dal PC giusto (`verify_candidate`). Chi risponde a `/hello` con l'ID di un PC collegato non puo' spostare i passaggi.
Si chiamano solo indirizzi dentro la rete di questo PC, scritti in forma normale (`peer_net_ok`). La rete e' quella del controllo del
firewall (`firewall.subnet_for`, via `peer_network`): /28 sull'hotspot (172.20.10.x), /24 altrove. La /24 e' una beta spenta
(`PEER_HOME_LAN = False`, non ancora provata dal vivo): finche' e' spenta, fuori dall'hotspot non si cerca e non si collega nessun PC. Le rotte `/peer/*` accettano comunque
solo chi passa `peer_ip_ok` (`ALLOWED_NETS`).

### Ricerca in rete (nessuna porta nuova)
La rete dell'hotspot ha al massimo 14 host, una /24 di casa 254. Ogni 10 s con la finestra visibile (60 s altrimenti, `peer_tick` dal ciclo di
`serve_loop`, in un thread a parte) `probe_subnet` fa `GET /hello` sugli altri indirizzi della rete (13 sulla /28, 253 sulla /24), in
parallelo (al massimo `PROBE_WORKERS` = 32 richieste insieme), con attesa di 0,4 s (`PROBE_TIMEOUT`) per indirizzo, sulla porta di TabDeck. Una risposta valida (`app`, `proto`, ID) va in `PeerStore.seen`. Un PC e'
"acceso" (pallino verde, e voce attiva nell'elenco della pagina) se visto negli ultimi 150 s (`PEER_ON_S`: con la finestra nascosta la
ricerca gira ogni 60-63 s) e non segnalato come scollegato; la pagina riceve l'elenco al caricamento e a ogni `/state` (`pcs`);
un PC non collegato sparisce dall'elenco dopo 3 minuti senza risposte. Niente broadcast UDP: nessuna regola in piu' sul firewall.

### Dispositivi, fiducia e biglietti
- **ID per PC**: l'ID di un dispositivo e' una credenziale e **non attraversa mai** il collegamento. Verso l'altro PC si manda
  `ref = dev_tag(chiave, ID)` = HMAC-SHA256(chiave, `"dev"`+ID) troncato a 16 byte. Ogni PC tiene il **suo** ID per il
  dispositivo: chi lo riceve lo cerca per (`via` = ID del PC mittente, `ref`) con `find_via`, altrimenti ne crea uno nuovo.
  Per un dispositivo arrivato da B, A manda a B il `ref` che B gli aveva dato (`peer_ref`), cosi' B lo riconosce.
- **`/switch`** (su A, con token e dispositivo gia' approvato): sceglie il PC, controlla `tab` (solo schede note) e `local` (`clean_local`),
  poi manda a B `POST /peer/ticket` `{ref, name, ua, ip, tab, local}` (`ip` e' quello del dispositivo visto da A).
- **`/peer/ticket`** (su B): `ip` deve stare nella rete di B (`peer_net_ok`); il nome passa da `safe_name`. Se B conosce gia' il dispositivo
  o se il collegamento ha **fiducia accesa** -> `admit_via` (approvato, `via`/`ref` salvati); altrimenti -> `pend_via`: il
  dispositivo resta **in attesa con un codice** come uno nuovo e rimane tale **anche se l'approvazione di B e' spenta**
  (`_via_wait` in `devices.py`): la fiducia spenta e' una scelta di sicurezza e l'interruttore generale non la scavalca. Il
  biglietto (`Tickets.issue`: 32 esadecimali, **monouso, 30 s**, legato all'IP del dispositivo e alla sua *famiglia*
  `ua_name(ua)` -- non allo User-Agent intero, che Safari cambia da sito a sito) e' restituito come URL `http://<IP di B>:<porta>/?tk=...`.
- **Arrivo** (`GET /?tk=` su B, senza `e=1`: il passaggio per navigazione, oggi solo ripiego da URL; la pagina aggiunge sempre `&e=1`). Il cookie `td` e' `SameSite=Strict`, quindi arrivando da un altro sito il browser non manda i
  cookie. Primo passaggio (senza `h=1`): `BOUNCE_HTML`, una pagina minima senza dati e senza token che **non consuma** il
  biglietto; legge l'ID salvato in `localStorage` e ricarica `/?tk=...&h=1&d=<id>` (ora i cookie ci sono). Secondo passaggio
  (`_arrive`): `Tickets.consume` (IP e famiglia devono tornare, il biglietto si brucia comunque). Se il browser presenta un ID
  gia' **approvato su B** diverso da quello del biglietto (cookie, `X-Device` o `d=`), e' un **ritorno a casa**: la voce creata dal
  biglietto se ne va (`_merge_home`, solo se in attesa o appena creata) e `(via, ref)` diventa un **alias** dell'ID di casa;
  la prova e' il possesso della credenziale di B piu' un biglietto valido. Poi: approvato -> pagina con cookie `td` e `tdd` (l'ID **di B**),
  `local` e scheda iniettati; non approvato -> pagina d'attesa con il codice, **senza token** (entra solo se approvato).
  Senza token la pagina d'attesa chiede lo stesso `/devstate`: per un ID in attesa da un altro PC (`_via_wait`) risponde
  `DeviceStore.via_state` (solo stato e codice di quell'ID; il possesso dell'ID e' la prova; una richiesta scaduta torna con un
  codice nuovo), quindi codice nuovo, rifiutato e sospeso si vedono anche senza token.
- **Di nuovo dallo stesso PC**: `admit_via` su un dispositivo gia' noto aggiorna solo IP, User-Agent, ultimo accesso e `via`/`ref`;
  il nome dato con Rinomina e la data d'aggiunta restano.
  Un biglietto non valido ricade nel controllo normale (come un token sbagliato).
- **Nomi e opzioni da fuori** (`safe_name`: solo caratteri stampabili, 40 al massimo; `clean_local`: solo chiavi `fs, kbpos, kbtype,
  kb, mb, fling` con valori ammessi). I dati per la pagina (`__PCS__`, `__PCNAME__`, `__LOCALIN__`) passano da `js_json` (`< > &`, U+2028/9
  come `\uXXXX`) e sono sostituiti **per ultimi e in un solo passaggio**, cosi' un nome non viene riletto come segnaposto. Nella
  finestra i nomi sono testo semplice (Label e Canvas). `tk=` e' mascherato nei log come `t=`.

### Schema (finestra)
- Con la finestra su **Schema**, un thread (`schema`) fa `GET /peer/status` firmato a ogni PC collegato ogni 5 s (`SCHEMA_POLL_S`), in
  parallelo, mai nel thread di Tk. La finestra legge i risultati con `_App.schema_data()` (nessuna rete); chiamarla e' anche il
  segnale "lo Schema e' guardato" (10 s) e sveglia subito il thread.
- Risposta piu' vecchia di 15 s o ultimo giro fallito = PC "non raggiungibile" (casella grigia, linea del collegamento rossa, i suoi
  dispositivi grigi). Appena si torna a
  guardare lo Schema il PC e' "verifica..." (grigio) finche' non arriva un giro nuovo.
- Lo stesso dispositivo qui e li' si riconosce per il `ref` (`match_devices`: il suo `dev_tag`, o `via`/`ref`, o l'alias). Sta sotto il
  PC dove e' stato attivo per ultimo (visto da meno di 10 s), altrimenti sotto la sua casa; la linea tratteggiata va agli altri PC dove e' approvato.
  Disegno: `gui.schema_layout` restituisce solo forme (testabile senza Tk).
- Finestra 1040x600 con tre colonne: QR, **Altri PC**, Dispositivi. "Altri PC" (`peer_rows_view`): Collega / Approva / Rifiuta / Annulla /
  Scollega / Rinomina, casella fiducia, codice in grande con conto alla rovescia. Le azioni di rete partono in thread (`_pair_thread`).

### Cambio PC dentro la pagina (iframe)
Il dispositivo non lascia mai la pagina del PC da cui ha aperto TabDeck (H, "casa"): navigare su un altro PC farebbe perdere lo
schermo intero su Android e riporterebbe le barre di Safari nell'app di iPhone. Quindi H mostra l'altro PC (P) in un
`<iframe id="remote">` a tutto schermo sopra la propria pagina, che resta viva sotto.
- **Biglietto `?tk=<tk>&e=1`**: la pagina di H chiama il suo `POST /switch` come sempre e usa l'URL ricevuto con `&e=1` in piu'.
  Su P il biglietto (`Tickets.issue(..., peer=)`) registra **quale PC collegato l'ha emesso**; se quel PC non e' piu' collegato
  il biglietto non vale.
- **Origine dal PEERS, mai dall'URL**: P ricava l'unica origine autorizzata a incorniciare la pagina (`peer_origin`) dalla **voce
  salvata** dell'emittente (`http://<ip salvato>:<porta>`) e la manda come `Content-Security-Policy: frame-ancestors <origine>`
  al posto di `X-Frame-Options: DENY`, **senza `Set-Cookie`**. Un `o=`/`origin=` nell'URL non conta (c'e' il test). La stessa
  origine e' iniettata nella pagina come `EMBED`; `EMBED` vuoto = pagina normale, non incorniciata.
- **Accesso senza cookie** (un cookie in un iframe di un altro sito non e' affidabile): la pagina riceve `TOKEN` e `DEVICE` nello script
  e li manda come `X-Token`/`X-Device` su ogni richiesta (lo faceva gia'). Cio' che non puo' mandare intestazioni: `/icon/*.svg` e'
  pubblico (vedi tabella), `/cover/` e `/appicon/` si caricano con XHR in un `blob:` (`URL.createObjectURL`), in tutti i modi.
- **Protocollo `postMessage`** (oggetti semplici con `td`): dall'iframe a H `go` (`to`, `tab`, `local` e `name`, solo da mostrare, al massimo 40 caratteri), `home`, `reload`, `fs`, `alive`;
  da H all'iframe `err` (`name`: "<nome> non risponde") e `sa` (zone sicure). H accetta un messaggio solo se `event.source` e'
  la finestra del **suo** iframe **e** `event.origin` e' l'origine del biglietto; `to` deve essere un PC del **suo** `PCS` (altrimenti
  risponde `err`), `tab` una scheda nota, `local` passa da `cleanLocal`. L'iframe accetta solo da `window.parent` con
  `event.origin === EMBED`. Ogni invio ha un `targetOrigin` esplicito (mai `"*"`). Ogni passaggio successivo lo decide H (i
  biglietti li chiede sempre H, dove il dispositivo e' approvato direttamente): `go` verso H stesso chiude l'iframe e applica
  scheda e opzioni; verso un altro PC e' un nuovo `/switch` di H.
- **Niente ricaricamenti nell'iframe**: ogni `location.reload()` passa da `reloadPage()`; incorniciata manda `{td:"reload"}` e H ripete
  il passaggio con un biglietto nuovo. Lo schermo intero lo cambia solo H (`{td:"fs"}`): la pagina incorniciata non chiama mai
  `requestFullscreen`.
- **Guardiano da 10 s**: l'iframe manda `{td:"alive"}` ogni 3 s finche' P risponde; senza messaggi per 10 s (a schermo acceso) H toglie
  l'iframe e mostra "<nome> non risponde".
- **`sandbox="allow-scripts allow-same-origin allow-forms allow-modals"`**: servono gli script, `localStorage`/XHR verso la propria
  origine (`allow-same-origin`, sicuro perche' l'origine incorniciata e' sempre diversa da quella di H), i moduli e `confirm()` per
  Aggiorna/Ripristina (`allow-modals`: una finestra di dialogo da un PC collegato e di cui ci si fida e' innocua).
  **Non** ci sono `allow-top-navigation` ne' `allow-popups`: la pagina incorniciata non puo' portare il dispositivo altrove.
- **Zone sicure (iPhone)**: l'iframe copre tutto lo schermo, quindi H gli passa le sue zone sicure (`env(safe-area-inset-*)`) in `#sa=t,r,b,l`
  nell'URL e con `{td:"sa", v:[t,r,b,l]}` alla rotazione; la pagina incorniciata le usa come `--sa-*` (valori numerici da 0 a 200, altrimenti ignorati).
- **Elenco PC sempre vivo**: la pagina non si ricarica mai, quindi `/state` porta anche `pcs` (stesso elenco del caricamento); quadrato,
  nome e menu si rifanno sul posto. Una riga grigia (spento) resta grigia ma un tocco prova comunque il passaggio: il server risponde
  `{err:"down"}` in fretta.
- **Ripiego**: l'arrivo per navigazione (senza `e=1`: pagina di rimbalzo, `h=1`/`d=`, `_merge_home`, vedi "Arrivo") resta raggiungibile da URL e
  coperto dai test, ma la pagina non lo usa piu'.
- Costo accettato: se H e' spento il dispositivo deve riaprire TabDeck dall'altro PC; un dispositivo usato anche direttamente su P puo'
  comparire due volte li' (id diretto e id `via`).

### Firewall (controllo in sola lettura)
- `firewall.read_rules()` lancia PowerShell con **soli** comandi `Get-*` (`Get-NetFirewallRule -DisplayName 'TabDeck*'` e i filtri), timeout 15 s;
  una volta all'avvio e quando si preme **Ricontrolla** (`firewall_recheck`). Se non riesce a leggere non dice nulla (nessun falso allarme).
- `firewall.check(regole, porta, programmi, rete, in_uso)` -> `missing`, `disabled`, `wide` (indirizzi remoti fuori dalla rete: la /28 sull'hotspot,
  `subnet_for`, /24 altrove), `noprogram`, `program_mismatch` (rispetto ai Python di TabDeck: da `data/python.txt`, altrimenti dall'interprete in uso,
  `python.exe` e `pythonw.exe` della stessa installazione: `python_programs`), anche quando l'interprete **in uso** (`sys.executable`)
  non e' coperto da nessuna regola attiva (es. solo pythonw.exe e TabDeck avviato da `tabdeck.bat`), `duplicate` (piu' regole, tranne
  esattamente la coppia pythonw.exe + python.exe). Un banner nella finestra elenca i problemi.
- `fix_command()` e' una riga PowerShell da **copiare** (**Copia comando**) ed eseguire a mano come amministratore: toglie tutte le regole
  `TabDeck*` (anche la vecchia "TabDeck (TCP 8765, solo tablet)") e crea `TabDeck (TCP <porta>, hotspot)` per pythonw.exe e
  `TabDeck (TCP <porta>, hotspot, console)` per python.exe: TCP, porta, rete, profilo della regola attuale (altrimenti Public
  sull'hotspot, Private altrove), `-Program` = il Python di TabDeck. TabDeck non esegue mai il comando.
  Gli apici tipografici nel percorso sono raddoppiati (PowerShell li tratta come delimitatori).
- Limiti noti: intervalli di porte non riconosciuti.

### Limiti di sicurezza (onesti)
- **HTTP in chiaro**: chi ha la password dell'hotspot e sa catturare il traffico legge il traffico dispositivo-PC (token compresi) e
  i messaggi tra PC (firmati, non cifrati: contengono nomi ed etichette, nessun segreto). Il collegamento tra PC non lo peggiora:
  chiavi e ID dei dispositivi non viaggiano tra PC, i biglietti sono monouso, di 30 s e legati a IP e famiglia (il legame all'IP non
  e' un'autenticazione: ferma il riuso, non chi puo' falsificare l'indirizzo sulla stessa rete), le risposte sono firmate. HTTPS per tutta
  l'app sarebbe un progetto a parte.
- **L'abbinamento regge solo se si confrontano i codici**: un intruso che si mette in mezzo durante Collega (per esempio
  rispondendo per primo alla ricerca) deve fissare i suoi valori prima di vedere quelli dei due PC (impegno + rivelazione), quindi
  ottiene codici uguali solo per caso, 1 probabilita' su un milione per tentativo, senza poterne provare altri nello stesso
  tentativo; 3 fallimenti in 10 minuti sospendono tutto per 30 minuti.
- **Fiducia accesa = fidarsi dell'altro PC**: un PC collegato con fiducia accesa puo' far entrare senza codice un dispositivo che
  dichiara di essere approvato da lui (sceglie lui IP e nome). Accenderla solo per PC propri.
- Un PC collegato puo' leggere lo stato dei dispositivi (nomi, attivita') e chiedere biglietti; non ha rotte per comandare questo PC ne'
  vedere token, chiavi, ID o indirizzi dei dispositivi.

---

## 4. Discord (RPC locale)

- Discord espone una **named pipe** (`\\.\pipe\discord-ipc-N`). Messaggi: intestazione 8 byte
  (opcode, lunghezza) + JSON.
- **Un solo thread** possiede la pipe: su Windows lettura e scrittura sincrone sullo stesso handle si
  bloccano a vicenda. Gli eventi si leggono con `PeekNamedPipe` (non bloccante) tra un lavoro e l'altro;
  le richieste HTTP passano da `Discord.run()/call()` (coda + attesa del risultato).
- Primo accesso: `AUTHORIZE` (popup in Discord) -> codice -> token OAuth con l'app dell'utente
  (`data/discord.json`) -> salvato in `data/discord_token.json` e rinnovato da solo.
- Canale vocale: `GET_SELECTED_VOICE_CHANNEL` + iscrizione agli eventi (chi entra/esce, chi parla) solo
  per il canale attuale; si spostano quando cambi canale.
- Limite di Discord: l'RPC **non** permette di leggere o scrivere la chat.

---

## 4b. YouTube (`youtube.py`, `web/player.html`)

- **Ricerca senza chiave**: `search()` scarica `youtube.com/results` (cookie `SOCS=CAI` per saltare il consenso UE)
  e legge il JSON `ytInitialData` (`parse_results`). Se YouTube cambia la pagina, la ricerca va sistemata lì.
- **Player**: una pagina di TabDeck aperta nel **browser predefinito** del PC (`yt_open` -> `os.startfile`) su
  `http://localhost:<porta+100>/player?k=<segreto>` (8865 per il proprietario). Usa il player incorporato
  **nocookie** con `origin`: con l'host normale i video musicali ufficiali danno errore 150.
- **Comandi**: la pagina chiede `/pcmd` ogni 0,5 s e riferisce lo stato a `/pev`; il tablet parla solo con il
  server principale (`GET /yts`, `GET /yt`, `POST /yt`). Stato e coda in memoria (`youtube.Player`). Cambiare
  video non porta mai il browser davanti: solo la prima apertura della finestra.
- **Autoplay**: Firefox di base blocca l'audio che parte da solo. Va consentito una volta per
  `http://localhost:8865` (Impostazioni > Privacy > Riproduzione automatica); la pagina se ne accorge
  (`{"t":"blocked"}`) e il tablet mostra come fare.
- Video non incorporabili (errori 100/101/150): saltati, con "Apri su YouTube" sul tablet.

---

## 5. Prestazioni (tablet lento: GPU debole, Chrome 81)

Regole imparate misurando sul tablet (vedi §6 per come si misura).

### Scorrimento
1. **Nessun `clip-path` su un antenato di una lista che scorre.** Crea un livello "maschera" e Chrome 81
   torna allo scorrimento lento sul processore. Misurato: impostazioni da ~12 a ~47 fotogrammi/s
   togliendolo. Gli angoli tagliati si fanno con triangoli (`:before`/`:after` con bordi).
2. **Nessun listener `touchmove` non-passivo sul documento.** Costringe ogni scorrimento ad aspettare il
   JavaScript. Il gesto a due dita aggiunge il suo listener solo durante il gesto (`gMove`).
3. Le liste che scorrono hanno `will-change: transform` e **sfondo pieno** (scorrimento fatto dalla GPU).
4. Con le impostazioni aperte la pagina sotto è nascosta (`setOpen`): niente strati trasparenti sovrapposti.

### A riposo
5. **Non riscrivere testo uguale** (`setText`): riscriverlo costringe a ridisegnare il riquadro.
   Generale a riposo: dal 9% al 2% di lavoro.
6. `contain: strict` sulle sezioni e `contain: layout paint` sui riquadri: un cambiamento resta locale.
7. Aggiornamenti: 1,5 s in Generale, 0,5 s in HD2, 0,6 s in Discord; nelle altre sezioni il "ping"
   generale scende a 4,5 s. Ogni sezione interroga il PC **solo mentre è aperta**.
8. Liste e riquadri si **ricostruiscono solo se cambia il contenuto** (chiave confrontata); se cambia solo
   lo stato (attiva, ridotta, chi parla) si aggiornano le classi. Mai ricostruire sotto il dito.
9. HD2: la parte "statica" (in arrivo, non disponibili, usi) si ridisegna solo se cambia la sua firma;
   ogni secondo si aggiornano solo i conti alla rovescia.
10. Niente animazioni CSS, transizioni, ombre sfocate o `backdrop-filter`.

### Lato PC
- Il monitor (PDH/NVML) campiona solo mentre la sezione è aperta.
- La lettura dello schermo di HD2 smette del tutto quando tutte le durate sono note.
- La pagina è unita una volta e riletta solo se un file di `web/` cambia.

### Touchpad
- La rete del hotspot ha ~70 ms di andata e ritorno (a volte 30, a volte 150). La pagina tiene fino a 3 richieste
  `/mouse` di movimento in viaggio (`PAD_FLIGHT`); un clic parte solo quando non ce ne sono (ordine garantito).
- Sul PC `MouseSmoother` distribuisce ogni pacchetto in passi ogni 4 ms lungo l'intervallo medio tra i pacchetti
  (12-60 ms): niente pause quando un pacchetto arriva in ritardo. Prima di un clic si spedisce tutto il resto.
- Nessuna accelerazione: velocita' lineare (`PAD_SPEED`) e `SetCursorPos`.
- Scorrimento "scivoloso" (`flGo`): dopo una strisciata veloce continua ~0,4 s; disattivabile per dispositivo.
- Opzioni per dispositivo in `localStorage` (`LOCAL`: `kbpos`, `kbtype`, `kb`, `mb`, `fling`) -> classi su `body`
  (`kbp-*`, `kbt-*`, `kb-off`, `mb-*`). La tastiera completa (`#fkb`) la disegna la pagina: lettere e simboli
  vanno come caratteri (`/type`), con Ctrl/Alt/Win diventano combinazioni (`/key`).

---

## 6. Come lavorarci

- **Modifiche**: `web/app.js` e `web/style.css` si modificano come file normali (il server li rilegge da
  solo: basta ricaricare la pagina). `tabdeck.py` richiede il riavvio.
- **Controlli prima di riavviare**: `python -m py_compile tabdeck.py` e `node --check web\app.js`.
- **Riavvio**: dal tablet (⚙ -> TabDeck -> Riavvia), dalla finestra sul PC o dal menu dell'icona vicino
  all'orologio. Con la console: Esci, poi `tabdeck.bat`. Registro: finestra -> Registro, o `data	abdeck.log`.
- **git**: un commit per ogni passo verificato (`git log` per la storia, `git diff` per le modifiche).
- **Misurare sul tablet** (USB): `adb forward tcp:9222 localabstract:chrome_devtools_remote`, poi Chrome
  DevTools Protocol (Performance.getMetrics, Tracing con eventi `DrawFrame`, `Input.synthesizeScrollGesture`,
  LayerTree). Non usare un contatore `requestAnimationFrame` per misurare il lavoro a riposo: lo gonfia.
- **Screenshot del tablet**: `adb shell screencap -p /sdcard/td.png` + `adb pull`. L'immagine è ruotata
  (asse x dell'immagine = asse y dello schermo orizzontale).
