# TabDeck

Trasforma il telefono (o un tablet) in un pannello di comandi per il PC Windows: app preferite,
volume per app, brano in riproduzione, Discord (canali vocali, muto, cuffie), touchpad e tastiera,
monitor di CPU/GPU, stratagemmi di Helldivers 2. Il PC fa da server; il telefono apre una pagina web
sulla stessa rete Wi-Fi. Nessun account, nessun servizio esterno: tutto resta in casa.

## Installazione

Serve: **Windows 10 o 11** e il **telefono sulla stessa rete Wi-Fi del PC** (il PC può anche essere
collegato al router via cavo).

1. Scarica **`TabDeck-Setup.exe`** dall'ultima versione: <https://github.com/MannAk1/TabDeck/releases/latest>.
2. Aprilo. Windows probabilmente dirà **"Windows ha protetto il PC"**: è normale per i programmi senza firma
   digitale a pagamento. Clicca **Ulteriori informazioni** → **Esegui comunque**.
3. Avanti → **Installa** → lascia spuntato *Configura TabDeck adesso* → **Fine**.

Il programma si installa solo per il tuo utente (non chiede l'amministratore) e crea l'icona **TabDeck** sul
Desktop e nel menu Start. Alla fine parte la **configurazione guidata**: un passo alla volta, per ognuno
spiega **cosa fa e perché** e chiede `S` (sì) o `N` (no). Se rispondi N quel passo viene saltato e alla fine
trovi il riepilogo. I passi:

- sblocca i file scaricati;
- controlla Python e, se manca, propone di installarlo (Python 3.12 ufficiale, con winget);
- chiede conferma della **rete di casa**: TabDeck ascolterà solo lì, non sui Wi-Fi di bar o alberghi;
- se Windows considera la rete di casa "pubblica", propone di renderla "privata";
- crea la regola del **firewall** (porta 8765, solo dalla rete di casa, solo su reti private, solo per il Python
  di TabDeck: `pythonw.exe` e, con una seconda regola "console", `python.exe` di `tabdeck.bat`): Windows chiede il
  permesso di amministratore una volta sola;
- propone l'**avvio automatico** con Windows;
- avvia TabDeck e apre sul PC la pagina con il **codice QR**.

La configurazione si può rifare quando vuoi (es. se cambi rete o router): menu Start → **TabDeck - Configura**.

In alternativa al setup: scarica **Source code (zip)**, estrailo e fai doppio clic su `installa.bat`
(stessi passi; se lo estrai in Download propone di spostarlo in `C:\Users\<tu>\TabDeck`).

## Collegare il telefono

Doppio clic sull'icona **TabDeck** (Desktop o menu Start): si apre la finestra di TabDeck con lo stato, il
**codice QR** e i dispositivi collegati. Inquadra il QR con la fotocamera: TabDeck si apre già collegato. Per
averlo sempre a portata, nel browser che si è aperto: menu ⋮ (o Condividi su iPhone) → **Aggiungi a schermata Home**.

Sul telefono: le **finestre aperte** del PC sono nella fascia a destra (tocco = la porta davanti; la freccia in alto
mostra i titoli). In basso a destra: **Home**, **Audio**, **Touchpad**, **PC** (compare solo se hai collegato un altro PC, vedi sotto)
e ⚙ impostazioni. Per le altre sezioni
(YouTube, Discord, Monitor, Helldivers 2, Tutte) tocca Home quando sei già in Home, oppure appoggia il dito su Home
e fai scivolare verso la sezione: si apre un menu a ventaglio. I pulsanti di Generale si
scelgono e si riordinano (trascinandoli) da ⚙ → **Pulsanti**; lo schermo intero si toglie da ⚙ → **Aspetto**.
Nella sezione **Touchpad** i tasti del mouse stanno accanto al touchpad (sulla **Rotellina** si scorre strisciando) e
la tastiera si può nascondere; da ⚙ → **Touchpad** si scelgono, per ogni dispositivo, la posizione dei tasti del mouse
e della tastiera e il tipo di tastiera (completa, quella attuale col campo di testo, o solo i tasti essenziali).

**Annullare una modifica**: nella finestra sul PC, **Annulla ultima modifica** riporta pulsanti, scorciatoie e
impostazioni a com'erano prima dell'ultimo cambio (un passo alla volta; si tengono gli ultimi 30). Funziona anche
se la pagina sul telefono non si apre. **Apri TabDeck sul PC** apre la pagina completa nel browser del PC, da usare
col mouse. **Apri sul tablet** riapre TabDeck sul tablet collegato con il cavo USB (se l'hai chiuso per sbaglio).
Sul tablet o sul telefono puoi anche aggiungere un'icona: Chrome, menu > **Aggiungi a schermata Home**.

Chiudendo la finestra TabDeck resta attivo: la sua icona è vicino all'orologio (clic = riapri, clic destro =
Apri sul tablet / Riavvia / Esci). All'accensione del PC parte già nascosto, solo con l'icona.

**Approvazione dei dispositivi**: con l'opzione "Richiedi approvazione per i nuovi dispositivi" (accesa sulle
installazioni nuove) un telefono nuovo mostra un codice di 4 cifre e la finestra sul PC lo stesso codice:
premi **Approva**. Il QR contiene la chiave di accesso: tienilo per te. Se il link finisce in giro, **Nuovo link**
lo invalida (i dispositivi già approvati restano collegati).

## Usare TabDeck su più PC

Se hai due computer (es. PC e portatile) sulla stessa rete, o sullo stesso hotspot del telefono, puoi installare
TabDeck su entrambi e **scegliere dal telefono o dal tablet quale PC comandare**, senza tenere due app aperte.
Ogni PC resta indipendente (suoi pulsanti, sue impostazioni, suo QR): quando passi da uno all'altro l'altro PC si apre
dentro la stessa pagina, con la stessa sezione e le stesse opzioni del dispositivo (tastiera, touchpad...).

**Collegare due PC** (una volta sola; serve TabDeck aggiornato su tutti e due, accesi sulla stessa rete):

1. Nella finestra di TabDeck (tienila aperta), colonna **Altri PC**, dopo qualche secondo compare l'altro PC.
2. Premi **Collega** accanto al suo nome, **su tutti e due i PC** (entro 2 minuti).
3. Su entrambi compare lo stesso **codice di 6 cifre**. Se i due codici sono uguali premi **Approva** su tutti e due;
   se sono diversi, o l'altro PC non mostra nessun codice, premi **Rifiuta**. Questo confronto è la tua
   protezione contro qualcuno che si metta in mezzo: non saltarlo.
4. Dopo 3 tentativi falliti in 10 minuti i collegamenti si sospendono per 30 minuti (**Riprendi** nella finestra).

**Cambiare PC**: sul telefono compare un quadrato **PC** con l'iniziale del PC attuale (e sul tablet il nome
accanto alla batteria). Un tocco apre l'elenco: pallino verde = raggiungibile, grigio = spento; tocca l'altro PC e
in un paio di secondi sei lì, senza lasciare la pagina (lo schermo intero e l'app sulla Home restano). Se non
risponde vedi "*nome* non risponde" e resti dove sei. L'icona sulla Home resta legata al PC da cui l'hai creata.
Il nome di questo PC si cambia con **Rinomina** nella finestra.

**Primo arrivo**: la prima volta che un dispositivo arriva su un PC deve essere approvato lì, con il codice di 4 cifre
e **Approva** nella finestra, come un telefono nuovo; poi viene ricordato e i passaggi successivi sono immediati.
Per ogni PC collegato c'è la casella **Accetta i dispositivi approvati da questo PC** (spenta di partenza): se la accendi,
i dispositivi già approvati sull'altro PC entrano senza codice. Accendila solo per PC tuoi. Con la casella spenta il
dispositivo in arrivo aspetta l'approvazione anche se "Richiedi approvazione" è spento.

**Schema**: nel pannello Dispositivi, **Elenco | Schema** mostra una casella per ogni PC e sotto ognuna i dispositivi che
lo stanno usando (verde = attivo da meno di 10 secondi, grigio = inattivo, giallo = in attesa); una linea tratteggiata
dice che il dispositivo è approvato anche sull'altro PC. Un PC spento ha la casella grigia con "non raggiungibile" e
la linea del collegamento rossa. Cliccando un
dispositivo di questo PC trovi Approva / Rinomina / Rimuovi; quelli degli altri PC si gestiscono da quel PC.

**Scollegare**: **Scollega** su uno dei due PC toglie il collegamento e lo comunica all'altro. Se l'altro era spento,
alla prima volta che prova a contattarlo (Schema o cambio PC) mostra "L'altro PC non riconosce più questo
collegamento": premi Scollega anche lì. I dispositivi
già arrivati restano finché non li togli.

**Firewall**: TabDeck controlla (solo in lettura, non cambia mai nulla da solo) la regola del firewall di Windows. Se
manca, è troppo larga o punta a un altro Python, nella finestra compare un avviso con **Copia comando (da eseguire
come amministratore)**: apri PowerShell come amministratore, incolla (clic destro), Invio, poi **Ricontrolla**. Il
comando sostituisce le regole di TabDeck con due (una per `pythonw.exe`, una "console" per `python.exe`, usato da
`tabdeck.bat`): porta 8765, solo la rete dell'hotspot, solo il Python di TabDeck. Va fatto su ogni PC (anche sul PC "vecchio", che ha ancora la regola per un solo indirizzo).

**Limite da sapere**: TabDeck parla in HTTP semplice, senza cifratura. Chi conosce la password del tuo hotspot e sa
catturare il traffico potrebbe leggere ciò che passa tra telefono e PC. Il collegamento tra PC non peggiora le cose
(le chiavi e gli ID dei dispositivi non viaggiano mai tra i PC, i passaggi valgono una volta e 30 secondi, i
messaggi tra PC sono firmati), ma non le risolve. Consiglio: una **password lunga** per l'hotspot e, se tutti i tuoi
dispositivi lo reggono, **WPA3** (su iPhone: Impostazioni → Hotspot personale, spegni "Massimizza compatibilità").

## Aggiornare

Sul telefono: ⚙ → **TabDeck** → **Cerca aggiornamenti**. Se c'è una nuova versione vedi cosa cambia; con
**Aggiorna**:

- le tue impostazioni (cartella `data`) **non vengono toccate**;
- la versione attuale viene salvata in `backup`;
- se la nuova versione non parte, TabDeck rimette da solo quella di prima;
- **Torna alla versione precedente** riporta indietro anche a mano.

Con "Controlla aggiornamenti all'avvio" attivo, TabDeck chiede a GitHub una volta al giorno se c'è una
versione nuova e mostra un pallino sull'ingranaggio. Non installa mai nulla da solo. È l'unico
collegamento a Internet che fa TabDeck (oltre alle immagini degli avatar di Discord).

## Disinstallare

Impostazioni di Windows → **App installate** → TabDeck → **Disinstalla** (oppure menu Start →
**Disinstalla TabDeck**). Si apre la finestra che toglie la regola del firewall e l'avvio automatico: alla
fine premi un tasto per chiuderla e Windows rimuove il resto. I tuoi dati (impostazioni, chiave del
telefono, Discord) restano, a meno che tu non scriva `CANCELLA` quando lo chiede.

Se avevi installato dallo zip: doppio clic su `disinstalla.bat`, poi cancella la cartella.

## Limiti da sapere

- **Telefono**: funziona sia in verticale che in orizzontale. Per averlo **a tutto schermo** aggiungilo alla
  schermata Home (Android: menu ⋮ → *Aggiungi a schermata Home*; iPhone: Safari → Condividi → *Aggiungi alla
  schermata Home*) e aprilo dall'icona. Su iPhone tenere premuto un riquadro può a volte richiedere un secondo tentativo.
- **Helldivers 2**: la lettura dello schermo (Sync dell'equipaggiamento, ricariche) è tarata sul gioco
  **in italiano a 1920×1080**. Con altre lingue o risoluzioni i pulsanti degli stratagemmi funzionano,
  la lettura automatica probabilmente no.
- **YouTube**: cerca e scegli video e musica dal telefono; suonano in una finestra "TabDeck YouTube" del browser
  del PC, che si apre da sola la prima volta e poi resta dietro (anche mentre giochi). La prima volta il browser
  può bloccare l'avvio automatico: in Firefox vai in *Impostazioni → Privacy e sicurezza → Permessi →
  Riproduzione automatica → Impostazioni…* e consenti audio e video per `http://localhost:8865`.
  Alcuni video non si possono incorporare: per quelli TabDeck propone "Apri su YouTube".
- **Discord**: serve una tua "app" Discord (gratis, 2 minuti):
  1. vai su <https://discord.com/developers/applications> → **New Application** (nome a piacere);
  2. **OAuth2** → **Redirects** → aggiungi `http://localhost` → salva;
  3. copia **Client ID** e **Client Secret** (Reset Secret se non lo vedi);
  4. crea il file `data\discord.json` nella cartella di TabDeck con il Blocco note:
     `{"client_id": "IL_TUO_CLIENT_ID", "client_secret": "IL_TUO_CLIENT_SECRET"}`
  5. apri la sezione Discord sul telefono e conferma il popup "Autorizza" che compare in Discord sul PC.

## Problemi comuni

- **Il telefono non si collega (pagina che carica all'infinito)**: telefono e PC sono sulla stessa rete?
  Alcuni telefoni passano da soli ai dati mobili: controlla l'icona del Wi-Fi. Se hai cambiato rete o
  router, rilancia `installa.bat`.
- **"403 Forbidden"**: questo browser non è collegato. Riapri la pagina del QR sul PC e inquadralo di nuovo.
- **La finestra di TabDeck dice "rete non consentita"**: il PC è su una rete diversa da quella scelta
  durante l'installazione. Rilancia `installa.bat` dalla rete di casa.
- **"Nome non risponde" quando cambi PC, o l'altro PC non compare in Altri PC**: l'altro PC è acceso, con TabDeck
  aperto e sulla stessa rete? Controlla l'avviso del firewall nella finestra di tutti e due (vedi sopra).

## Cartelle

| Percorso | Contenuto |
|---|---|
| `tabdeck.py`, `peers.py`, `firewall.py`, `tdqr.py`, `updater.py` | il programma (solo libreria standard di Python) |
| `web/` | la pagina mostrata sul telefono |
| `installa.ps1` + `.bat`, `apri.ps1` | configurazione e disinstallazione guidate, icona "TabDeck" |
| `data/` | **tue impostazioni e chiavi** (token, rete, Discord, chiavi dei PC collegati): mai condividerla, mai toccata dagli aggiornamenti |
| `cache/`, `backup/` | file rigenerabili e copie delle versioni precedenti |
| `docs/ARCHITETTURA.md` | come funziona, sicurezza, prestazioni |

## Per chi lo sviluppa

- Avvio a mano: `tabdeck.bat` (oppure `python tabdeck.py --open`; con adb apre la pagina sul tablet
  collegato via USB). Opzione `--host IP` per forzare l'indirizzo.
- Test: `python -m unittest discover -s tests`.
- Nuova versione: aumenta `VERSION` in `tabdeck.py`, fai il commit, poi `pubblica.bat -Note "cosa cambia"` (crea anche `TabDeck-Setup.exe` con Inno Setup 6 da `installer/TabDeck.iss` e lo allega al rilascio).
- Dettagli: `docs/ARCHITETTURA.md`.
