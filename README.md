# Budget personale

App locale per controllare entrate e uscite del conto **MPS**, dei **contanti** e delle **bollette**.
Gira sul Mac senza diritti di amministratore; il nucleo è portabile su Linux.

> Stato: **Fase 6** preparata (la fase 4, bollette, è rimandata) (fasi 1-2 + collegamento MPS via Enable Banking con gestione del consenso e storico).
> Le sezioni segnate *(fase N)* verranno completate nelle fasi successive.

## Dove stanno le cose

| Cosa | Dove | In Git? |
|---|---|---|
| Codice | `~/Developer/budget` (fuori da iCloud) | sì |
| Segreti | `.env`, `secrets/` (permessi 600/700) | **mai** |
| Comportamento | `config.toml` (copia di `config.example.toml`) | no |
| Database, backup, log | `~/Library/Application Support/Budget/` | **mai** |
| Scambio con iPhone *(fase 2)* | `iCloud Drive/Budget/inbox/` | — |

L'app rifiuta di avviarsi se la cartella dati è dentro iCloud Drive.
Nota: su questo Mac **Scrivania e Documenti sono sincronizzati su iCloud**, quindi non spostare il progetto in `~/Documents`.

## Installazione (senza diritti di admin)

Serve Python ≥ 3.11. Sul Mac si usa quello di Homebrew (già presente), non quello di sistema (3.9).

```bash
cd ~/Developer/budget
/opt/homebrew/opt/python@3.12/bin/python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env && chmod 600 .env
cp config.example.toml config.toml
.venv/bin/budget init            # crea il database e applica le migrazioni
.venv/bin/budget set-password    # password della dashboard (salvata solo come hash in .env)
```

Facoltativo: `alias budget=~/Developer/budget/.venv/bin/budget` nel tuo `~/.zshrc`.

## Configurazione `.env`

| Variabile | Significato |
|---|---|
| `BUDGET_DATA_DIR` | cartella dati; vuoto = `~/Library/Application Support/Budget` (Linux: `~/.local/share/budget`) |
| `BUDGET_WEB_HOST` / `BUDGET_WEB_PORT` | per ora `127.0.0.1` / `8766`: la dashboard è raggiungibile **solo dal Mac** |
| `BUDGET_WEB_PASSWORD_HASH`, `BUDGET_SESSION_SECRET` | generati da `budget set-password`, non scriverli a mano |
| `BUDGET_TLS_CERT` / `BUDGET_TLS_KEY` | HTTPS, servirà quando apriremo l'accesso dall'iPhone. Senza HTTPS l'app rifiuta di ascoltare in rete |

## Uso quotidiano

```bash
budget web                                   # dashboard su http://127.0.0.1:8766
budget import ~/Downloads/movimenti.xlsx --dry-run   # anteprima, non salva nulla
budget import ~/Downloads/movimenti.xlsx             # import vero
budget accounts                              # saldi per conto e totale
budget rules apply --dry-run                 # simula la riapplicazione delle regole
budget export --format xlsx --month 2026-11 --out ~/Desktop/nov.xlsx
```

### Import dell'estratto conto MPS
Digital Banking MPS → Conto → Movimenti → esporta in Excel (`.xlsx`). Si può reimportare lo
stesso file o file che si sovrappongono: i movimenti già presenti vengono riconosciuti
(chiave: data + importo + descrizione normalizzata, con contatore per i movimenti identici
nello stesso giorno). Il saldo viene allineato al "Saldo contabile" del file.

- **Prelievi ATM** → trasferimento MPS → Contanti (non contano come spesa). La commissione
  (es. 2,10 €) viene separata e va in *Finanza › Commissioni bancarie*.
- IBAN e numeri di carta vengono **mascherati prima del salvataggio**; il nome dell'intestatario non viene letto.

### Categorie e regole
- Categorie e sottocategorie modificabili da *Categorie*. Quelle di sistema (Trasferimento,
  Prelievo contanti, Contanti non tracciati, Rettifica, Da categorizzare) non si toccano.
- Le regole agiscono su esercente, controparte, causale o descrizione, eventualmente con importo e direzione.
  Si applicano in ordine di priorità (numero più basso prima).
- Quando cambi la categoria di un movimento, l'app **propone una regola** per i movimenti simili.
  Le tue scelte manuali non vengono mai sovrascritte dalle regole.
- I movimenti senza categoria finiscono in **Da rivedere**.

### Esportazione
Ogni elenco di movimenti (con i filtri attivi) si esporta in CSV (formato Excel italiano: `;` e
virgola decimale) o in XLSX dai pulsanti in alto a destra.

## Sicurezza

Il sito è pubblico su Internet (`https://budget-zaballi.duckdns.org`) e raggiungibile da qualsiasi
dispositivo. Non ci sono servizi a pagamento né intermediari: la sicurezza è tutta nell'app e sulla macchina.

### Livelli di protezione
| Livello | Cosa fa |
|---|---|
| **Rete** | Firewall Google: da Internet sono aperte solo le porte 443 (HTTPS) e 80 (solo reindirizzamento a HTTPS). SSH solo tramite Google IAP (`gcloud compute ssh --tunnel-through-iap`); niente ping. L'app ascolta solo su 127.0.0.1. |
| **HTTPS** | Caddy ottiene e rinnova da solo il certificato Let's Encrypt; HTTP → HTTPS sempre. Intestazioni HSTS, Content-Security-Policy, X-Frame-Options, X-Content-Type-Options, Referrer-Policy, Permissions-Policy. |
| **Password** | Solo come hash **argon2id**, minimo **8 caratteri** (scelta dell'utente: la protezione principale è la 2FA obbligatoria con il blocco dopo 5 errori), cambiabile dalla pagina *Sicurezza* (servono password attuale e codice 2FA; le altre sessioni vengono chiuse). |
| **2FA obbligatoria** | Codice TOTP a 6 cifre da un'app di autenticazione; il segreto è salvato **cifrato**; un codice non si può riusare. **10 codici di recupero** monouso, salvati solo come impronta. |
| **Sessioni** | Salvate sul server e revocabili: 12 ore, oppure 30 giorni con «Resta collegato» (scelta solo **dopo** la 2FA). Cookie `Secure`, `HttpOnly`, `SameSite=Strict`. Pagina *Sicurezza*: dispositivo, data, IP approssimativo, «Chiudi tutte». |
| **Tentativi** | Attesa crescente (1, 2, 4, 8 s) e **blocco di 15 minuti dopo 5 errori**, sia per indirizzo IP sia per l'account; registro degli accessi in *Sicurezza*. |
| **Avvisi** | A ogni nuovo accesso riuscito, 2FA configurata, password cambiata, blocco per tentativi; e se app, Caddy, DuckDNS o certificato smettono di funzionare (controllo ogni 15 minuti). Canale: `[notify] alerts` in `config.toml` sulla macchina (email). |
| **CSRF** | Ogni modulo e ogni chiamata che modifica dati richiede il codice anti-falsificazione. |
| **Superficie** | Tutte le pagine e le API richiedono l'accesso (un test lo verifica per **ogni rotta**); /docs, /redoc, /openapi.json disattivati; errori generici senza dettagli né versioni; `robots.txt` e meta `noindex`. |
| **Blocco geografico** | Facoltativo, spento di default: *Sicurezza* › Paesi ammessi (es. `IT` o `EU`). Non ti lascia escluderti da solo. Database: DB-IP Lite (CC BY 4.0), aggiornato ogni mese. |
| **Endpoint contanti** | `/api/v1/cash`, spento di default; se attivo: token segreto in `Authorization: Bearer`, limiti di frequenza, dati malformati rifiutati. |
| **Dati** | Backup giornalieri cifrati (AES-256-GCM) con rotazione; segreti solo in `.env` e `secrets/` (permessi 600), mai nel codice, in Git o nei log. |
| **Manutenzione** | Aggiornamenti di sicurezza di Debian automatici; controllo settimanale delle dipendenze Python con `pip-audit` e avviso se ci sono vulnerabilità. |

### Primo accesso con la 2FA
1. Inserisci la password: si apre la pagina **Configura la verifica in due passaggi**.
2. Con l'app di autenticazione del telefono (Password di Apple, Google Authenticator, 2FAS…) inquadra il QR code.
3. Scrivi il codice a 6 cifre: compaiono i **10 codici di recupero**. **Salvali subito** nel gestore di
   password o stampali: non vengono più mostrati.
4. Se la password è più corta di 8 caratteri (o troppo prevedibile), l'app ti chiede di cambiarla prima di proseguire.

### Gestione quotidiana
- **Cambiare password**: *Sicurezza* › Cambia password (password attuale + codice 2FA).
- **Codici di recupero**: ogni codice vale una volta. Quando ne restano pochi: *Sicurezza* › Nuovi codici di recupero (i vecchi smettono di funzionare).
- **Telefono nuovo**: *Sicurezza* › «Telefono nuovo: riconfigura», con un codice attuale o un codice di recupero.
- **Telefono perso**: entra con un codice di recupero, poi *Chiudi tutte* le sessioni e riconfigura la 2FA.
- **Dispositivo perso o sospetto**: *Sicurezza* › Sessioni attive › Chiudi (o *Chiudi tutte*).

### Emergenze (dal Mac, via SSH sulla macchina)
```bash
G=~/google-cloud-sdk/bin/gcloud
$G compute ssh budget-vm --zone us-central1-a --tunnel-through-iap -- 'cd ~/budget && .venv/bin/budget security log'
#   security unlock      → toglie il blocco per tentativi falliti
#   security geo-off     → disattiva il blocco geografico (es. sei all'estero)
#   security logout-all  → chiude tutte le sessioni
#   security reset-2fa   → azzera la 2FA: al prossimo accesso va riconfigurata (telefono e codici persi)
#   set-password         → nuova password (con -t per l'inserimento interattivo)
```

### Aggiornamenti
- Debian si aggiorna da solo (`unattended-upgrades`).
- Dipendenze Python: quando arriva l'avviso di `pip-audit`, sulla macchina:
  ```bash
  cd ~/budget && .venv/bin/pip install -U pip setuptools wheel && .venv/bin/pip install -U -e ".[dev]" \
    && .venv/bin/pytest -q && systemctl --user restart budget-web
  .venv/bin/pip-audit        # deve dire «No known vulnerabilities found»
  ```

### Limiti noti
- Il controllo di funzionamento gira sulla macchina stessa: se la macchina intera è spenta o irraggiungibile, nessuno può avvisarti.
- Il blocco geografico si aggira con una VPN e la localizzazione degli IP può sbagliare.
- Gli avvisi via email richiedono la password per le app di Gmail in `.env` sulla macchina; senza, restano nel log e nel registro *Sicurezza*.

## Icone

Le icone del menu sono **Material Symbols Outlined** di Google (licenza Apache 2.0, testo in
`src/budget/web/static/icons-LICENSE.txt`), copiate una volta come tracciati SVG in `static/icons.svg`:
nessun font o file viene caricato da internet. Per aggiungerne una, scarica l'SVG `<nome>_24px.svg` da
`google/material-design-icons/symbols/web/<nome>/materialsymbolsoutlined/` e aggiungi un `<symbol id="i-<nome>">`.

## Test

```bash
.venv/bin/pytest -q
```
Usano **solo dati finti**. I test del nucleo non dipendono da macOS: un test verifica che
`src/budget/core` non importi adattatori o moduli di piattaforma.

## Architettura (sintesi)

```
src/budget/core/      nucleo portabile: db+migrazioni, import, pulizia, regole, report
src/budget/adapters/  adattatori di piattaforma (notifiche, inbox, scheduler) — fasi 2-6
src/budget/web/       dashboard FastAPI + Jinja2, grafici SVG lato server
src/budget/cli.py     comandi `budget ...` (tutte le scritture hanno --dry-run)
```

## Notifiche

Canali scelti in `config.toml` (`[notify] alerts = ["imessage"]`, `summaries = ["email"]`).
Prova: `budget notify test` (tutti i canali di avviso) o `budget notify test --channel email`.

### iMessage a te stesso (macOS)
1. Sul Mac apri **Messaggi** › Impostazioni › **iMessage**: accedi con lo stesso Apple ID dell'iPhone.
2. In `.env` imposta `BUDGET_IMESSAGE_TO` con il tuo Apple ID (email) o numero (`+39…`).
3. **Permesso dal Terminale**: esegui `budget notify test --channel imessage`. macOS chiede
   *«Terminale» vuole accedere per controllare «Messaggi»* › **Consenti**.
4. **Permesso per i job automatici** (launchd usa un processo diverso dal Terminale):
   dopo `budget launchd install` esegui `budget notify test --via-launchd`. Alla richiesta
   *«Python» vuole controllare «Messaggi»* › **Consenti**.
5. Controllo/revoca: Impostazioni di Sistema › **Privacy e sicurezza › Automazione** › Python/Terminale › *Messaggi*.
   Se hai negato per errore e la richiesta non ricompare: `tccutil reset AppleEvents`
   (azzera **tutti** i permessi di Automazione dell'utente; macOS li richiederà di nuovo).

I link nei messaggi sono cliccabili. Per ora puntano alla dashboard sul Mac
(`http://127.0.0.1:8766`), quindi si aprono solo dal Mac.

### Email (Gmail con password per le app)
1. Account Google › **Sicurezza** › attiva la **Verifica in due passaggi** (se non è già attiva).
2. Account Google › Sicurezza › **Password per le app** › crea «Budget» › copia i 16 caratteri.
3. In `.env`: `BUDGET_SMTP_USER` = il tuo indirizzo Gmail, `BUDGET_SMTP_PASSWORD` = la password per le app
   (senza spazi), `BUDGET_EMAIL_TO` = a chi inviare (di solito te stesso).
4. `budget notify test --channel email`.

La password per le app vale solo per l'invio SMTP; puoi revocarla da Google in qualsiasi momento.
Non scriverla mai in chat o nei commit: solo in `.env`.

## Contanti

- **Dal Mac**: pagina *Contanti* della dashboard, oppure `budget cash add "12,50 caffè"` /
  `budget cash reconcile 35,50` (entrambi con `--dry-run`).
- **Dall'iPhone**: Comandi Rapidi «Aggiungi spesa» e «Riconcilia contanti» → vedi
  [docs/comandi-rapidi.md](docs/comandi-rapidi.md).
- I prelievi bancomat arrivano da soli sul conto Contanti (trasferimento da MPS).
- Elaborazione manuale dell'inbox: `budget cash inbox [--dry-run]`.

## Job automatici (launchd)

```bash
budget launchd install --dry-run   # mostra i file che verrebbero creati
budget launchd install             # installa in ~/Library/LaunchAgents (nessun admin)
budget launchd status
budget launchd uninstall
```
Installa due job utente:
- `local.budget.runner`: esegue `budget run-due` ogni 5 minuti e all'accesso. Elabora l'inbox
  contanti e fa il backup giornaliero alle 03:00. Se il Mac era spento o in stop, recupera al
  risveglio ciò che è stato saltato.
- `local.budget.web`: la dashboard, sempre attiva su `http://127.0.0.1:8766`.

Se avevi avviato `budget web` a mano nel Terminale, chiudilo prima (Ctrl+C), altrimenti la porta è occupata.
Log: `~/Library/Application Support/Budget/logs/` (`budget.log`, `launchd-runner.log`, `launchd-web.log`).

## Backup e ripristino

```bash
budget backup set-passphrase    # una volta: imposta (o genera) la passphrase di cifratura
budget backup create            # backup immediato (anche: --dry-run)
budget backup list
budget backup verify <file>     # controlla integrità e passphrase
budget backup restore <file> --dry-run   # verifica senza ripristinare
budget backup restore <file>    # ripristina (il DB attuale viene prima copiato)
```
- Backup giornaliero automatico (job launchd) in `~/Library/Application Support/Budget/backups/`,
  fuori da iCloud. Rotazione: 7 giornalieri, 4 settimanali, 12 mensili (modificabile in `[backup]`).
- Cifratura AES-256-GCM con chiave derivata dalla passphrase (scrypt). **Senza passphrase i
  backup cifrati non si possono recuperare**: conservala nel tuo gestore di password.
- Per una copia fuori dal Mac puoi copiare i file `.enc` su un disco esterno: sono già cifrati.

## Collegamento a MPS con Enable Banking (sola lettura)

**Fatto una volta:**
1. Registra l'applicazione nel Control Panel di Enable Banking: ambiente **Production**,
   chiave generata nel browser, redirect URL `https://localhost:8766/enablebanking/callback`
   (e `https://127.0.0.1:8766/enablebanking/callback`).
2. Sposta la chiave `.pem` scaricata in `secrets/` (permessi 600) e imposta in `.env`
   `BUDGET_EB_APP_ID`, `BUDGET_EB_KEY_FILE`, `BUDGET_EB_REDIRECT_URL`.
   Verifica: `budget bank check-app`.
3. Nel Control Panel: **Activate by linking accounts** (modalità restricted: solo i tuoi conti).

**Collegamento dall'app:** dashboard › **Banca** › *Collega* › accedi alla banca e autorizza
(se vengono chiesti due consensi di seguito, completali entrambi). Alla fine il browser mostra una
pagina di errore: è previsto. Copia l'indirizzo dalla barra e incollalo nella pagina Banca
(oppure `budget bank callback '<indirizzo>'`).

**Storico oltre 90 giorni (una sola volta):** subito dopo il collegamento la pagina Banca propone
*Scarica lo storico*. Finché non lo fai (o scegli *Salta*), la sincronizzazione giornaliera resta in
pausa, così la prima richiesta di movimenti è proprio quella dello storico. Lo scaricamento salva
pagina per pagina: se si interrompe, riprova e riparte da dove era arrivato.
Da terminale: `budget bank history --dry-run` (nessuna chiamata alla banca), poi `--confirm`.

**Ogni giorno** (job launchd, alle 07:00 o al risveglio del Mac): movimenti degli ultimi giorni e saldi.
Lo stesso movimento arrivato sia dall'export Excel sia dalla banca viene riconosciuto e non duplicato.

**Consenso:** la scadenza è nella pagina Banca. Avvisi a 7 giorni, 1 giorno e il giorno stesso, e subito
se la banca revoca l'accesso; il link dell'avviso (`/banca/rinnova`) porta direttamente alla banca.
Dopo il rinnovo i movimenti mancanti vengono recuperati; se l'interruzione supera i 90 giorni, la
pagina Banca indica il periodo da coprire con l'export Excel.
Nota: molte banche italiane ammettono un solo consenso attivo per servizio, quindi un nuovo
consenso può annullare il precedente: usa sempre *Rinnova consenso* dall'app.

**Quota della banca:** PSD2 consente pochi accessi automatici al giorno per conto (circa 4; MPS ha
bloccato dopo 5-6). L'app registra ogni lettura di movimenti (una per pagina) e di saldi in `bank_requests`
e la pagina Banca mostra, per ogni conto, «X di N nelle ultime 24 ore» e l'ultimo blocco ricevuto.
*Sincronizza ora* non chiama la banca se la quota stimata è finita e indica da che ora riprovare;
i giri automatici leggono sempre i movimenti ma saltano i saldi se farebbero superare la quota.
La quota si regola in `config.toml`: `[bank] daily_quota = 6` (2 giri al giorno usano 4 richieste per conto).

Comandi: `budget bank status | link | renew | callback | history | skip-history | sync`.

## PayPal (facoltativo, sola lettura)

Gli addebiti PayPal sul conto mostrano solo «PayPal». Collegando PayPal tramite Enable Banking
(pagina *Banca* › *Collega PayPal*; prima va abilitato nel Control Panel con *Link accounts* →
Italy / PayPal / personal) l'app legge i pagamenti PayPal e **rinomina l'addebito sul conto** con il
vero esercente (es. «Spotify (via PayPal)»), poi riapplica le regole. Riconosce anche i
trasferimenti dal saldo PayPal al conto. Le spese **non vengono contate due volte**: PayPal non è un
conto con saldo, serve solo a dare i nomi. Le ricorrenze confermate come «PayPal» passano da sole
al nome vero. Abbinamento: stesso importo, addebito bancario fino a 6 giorni dopo il pagamento PayPal.

## Budget, ricorrenze, previsione e report

- **Budget** (pagina *Budget*): importo mensile per categoria o sottocategoria, valido dal mese scelto
  in poi. Un budget su una categoria principale comprende le sottocategorie. Avvisi all'80% e al 100%
  (una volta per soglia e mese). I rimborsi nella stessa categoria riducono la spesa.
- **Ricorrenze** (pagina *Ricorrenze*): abbonamenti, rate, affitto e stipendio riconosciuti da soli
  (almeno 3 movimenti regolari con importo simile; i diversi abbonamenti PayPal vengono separati
  per importo). Confermale o ignorale; quelle ignorate non vengono riproposte.
- **Previsione di fine mese** (riquadro in *Panoramica*, mese corrente): saldo + ricorrenze ancora attese
  + bollette da pagare (dalla fase 4) − spese variabili stimate dalla media degli ultimi 90 giorni.
- **Report** (pagina *Report*): spesa per categoria mese per mese con confronto con la media,
  contanti vs pagamenti elettronici; esportabili in CSV/Excel.
- **Riepiloghi** settimanale e mensile: partono da soli alla prima esecuzione della nuova
  settimana/mese (anche se il Mac era spento). Canale: `[notify] summaries` in `config.toml`
  (email, quando configurata; altrimenti solo nel log).

Comandi: `budget plan forecast [--account "MPS Matteo"]`, `budget plan recurring [--dry-run]`,
`budget plan check [--dry-run]`, `budget plan summary weekly|monthly [--dry-run]`.

## Migrazione su VM Linux (preparata, non attiva)

Obiettivo: far girare l'app anche a Mac spento su una VM gratuita (es. Google Cloud **e2-micro**,
1 GB di RAM, Debian 12). L'app occupa circa 60–80 MB per la dashboard e pochi MB per i job.

**Cosa è già pronto**
- nucleo indipendente da macOS (un test lo verifica); cartella dati Linux: `~/.local/share/budget`
- notifiche **ntfy** (solo testi minimi, senza importi) ed **email**
- endpoint HTTPS **/api/v1/cash** per le spese in contanti (sostituisce la cartella iCloud), spento
- file **systemd** (`budget systemd --out deploy/systemd ...`), **Docker** opzionale (`deploy/docker/`),
  esempio **Caddy** per l'HTTPS (`deploy/caddy/Caddyfile`)
- **pacchetto di trasloco** cifrato: `budget bundle export` / `budget bundle import`

**Passi previsti**
1. *Sul Mac* — crea il pacchetto (DB + `.env` + `config.toml` + `secrets/`, cifrato con una passphrase che scegli):
   ```bash
   budget bundle export --out ~/Desktop/trasloco.bundle.enc
   ```
2. *Crea la VM*: Debian 12, e2-micro, disco 30 GB. Accesso solo SSH con chiave. Firewall: niente porte
   aperte se usi Tailscale; 80/443 se usi Caddy con un dominio.
3. *Sulla VM* — installa Python e il codice (senza diritti speciali oltre all'installazione dei pacchetti):
   ```bash
   sudo apt install -y python3 python3-venv git
   # dal Mac: copia il codice (nessun segreto dentro)
   git -C ~/Developer/budget archive --format=tar HEAD | ssh utente@vm 'mkdir -p ~/budget && tar -x -C ~/budget'
   scp ~/Desktop/trasloco.bundle.enc utente@vm:~/
   ```
   ```bash
   cd ~/budget && python3 -m venv .venv && .venv/bin/pip install -e .
   .venv/bin/budget bundle import ~/trasloco.bundle.enc --dry-run   # controlla cosa scriverà
   .venv/bin/budget bundle import ~/trasloco.bundle.enc
   .venv/bin/budget init && .venv/bin/budget bank status
   rm ~/trasloco.bundle.enc
   ```
4. *Adatta la configurazione* (l'import elenca questi punti):
   - `.env`: `BUDGET_DATA_DIR` vuoto (Linux) e, se la dashboard deve essere raggiungibile, HTTPS
     tramite proxy (`BUDGET_WEB_HOST` resta `127.0.0.1`: è Caddy a esporla);
   - `config.toml`: `[notify] alerts = ["ntfy"]` (o `email`), `[cash] inbox = "http"`,
     `http_endpoint = true`, `trust_proxy_https = true`;
   - `budget api new-token` e, nei Comandi Rapidi, sostituisci l'azione «Salva file» con
     «Ottieni contenuti dell'URL» (POST su `https://<dominio>/api/v1/cash`, corpo JSON = Dizionario,
     intestazione `Authorization: Bearer <codice>`);
   - Enable Banking: nel Control Panel aggiungi il redirect `https://<dominio>/enablebanking/callback`
     e aggiorna `BUDGET_EB_REDIRECT_URL`. Le sessioni bancarie già attive restano valide.
5. *HTTPS*, una delle due:
   - **Caddy** con un dominio: `sudo apt install caddy`, adatta `deploy/caddy/Caddyfile` in `/etc/caddy/`;
   - **Tailscale** (niente porte aperte né dominio): installa Tailscale su VM e iPhone e usa
     `tailscale serve --https=443 http://127.0.0.1:8766`.
6. *Servizi automatici* (utente, senza root):
   ```bash
   .venv/bin/budget systemd --out ~/.config/systemd/user --python ~/budget/.venv/bin/python --config-dir ~/budget
   systemctl --user daemon-reload
   systemctl --user enable --now budget-web.service budget-runner.timer
   sudo loginctl enable-linger $USER     # i servizi girano anche senza sessione aperta
   ```
7. *Sul Mac*, solo dopo aver verificato che la VM funziona: `budget launchd uninstall`, così i job non
   girano in due posti (evita doppie sincronizzazioni bancarie e doppi avvisi).
8. *Backup*: restano giornalieri e cifrati nella cartella dati della VM; copiane periodicamente uno fuori
   (es. `scp` sul Mac). Il disco della VM non è un backup.

**Docker (alternativa al passo 6)**: copia la configurazione in `config-docker/` (esclusa da Git) e
`docker compose -f deploy/docker/docker-compose.yml up -d --build`; limiti di memoria 300 MB + 200 MB.

**Verificato il 27/11/2026**: tutti i test passano su Debian 12 / Python 3.11 (macchina e2-micro).
Va fatto sulla VM con `.venv/bin/pip install -e ".[dev]" && .venv/bin/pytest -q` prima di spostare i job.

## App iOS nativa (MVP 1)

L'app per iPhone è in `ios/` (SwiftUI, iOS 26, Liquid Glass): Panoramica,
Movimenti e Contanti. Parla con l'**API JSON v1** del server, documentata in
[docs/api-v1.md](docs/api-v1.md): stessa autenticazione della dashboard
(password + 2FA TOTP, sessioni sul server), nessun segreto nell'app.

- Compilare e installare in sideload con SideStore (niente account Apple
  Developer): vedi [ios/README.md](ios/README.md).
- Le rotte API sono in `src/budget/web/api_v1.py`, con test in
  `tests/web/test_api_v1.py` (solo dati finti).
- MVP 2 (Budget e Da rivedere) richiede le API `/api/v1/budgets` e
  `/api/v1/review`, da aggiungere nello stesso modulo.

## Prossime sezioni
- Etichetta Gmail «Bollette» *(fase 4)*

