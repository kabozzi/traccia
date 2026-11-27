# Budget personale

App locale per controllare entrate e uscite del conto **MPS**, dei **contanti** e delle **bollette**.
Gira sul Mac senza diritti di amministratore; il nucleo è portabile su Linux.

> Stato: **Fase 1** (database, conti, import MPS, categorie e regole, dashboard).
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
| `BUDGET_WEB_HOST` / `BUDGET_WEB_PORT` | per ora `127.0.0.1` / `8765`: la dashboard è raggiungibile **solo dal Mac** |
| `BUDGET_WEB_PASSWORD_HASH`, `BUDGET_SESSION_SECRET` | generati da `budget set-password`, non scriverli a mano |
| `BUDGET_TLS_CERT` / `BUDGET_TLS_KEY` | HTTPS, servirà quando apriremo l'accesso dall'iPhone. Senza HTTPS l'app rifiuta di ascoltare in rete |

## Uso quotidiano

```bash
budget web                                   # dashboard su http://127.0.0.1:8765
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
- Dashboard protetta da password (hash argon2), cookie di sessione `SameSite=Strict`, protezione CSRF,
  blocco dopo 5 tentativi falliti, Content-Security-Policy restrittiva, nessuna risorsa esterna.
- Log in `~/Library/Application Support/Budget/logs/`, con IBAN, carte, token e password oscurati.
- Prima di ogni migrazione dello schema viene salvata una copia del DB in `backups/`.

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

## Prossime sezioni
- Notifiche iMessage ed email, permessi di Automazione macOS *(fase 2)*
- Comandi Rapidi «Aggiungi spesa» e «Riconcilia contanti» *(fase 2)*
- Job launchd *(fase 2)*
- Collegamento Enable Banking *(fase 3)*
- Password per le app di Gmail ed etichetta «Bollette» *(fase 4)*
- Backup automatico cifrato e ripristino *(fase 2)*
- Migrazione su VM Linux *(fase 6)*
