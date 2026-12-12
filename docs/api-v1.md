# API JSON v1 (app iOS, MVP 1)

Base: `https://budget-zaballi.duckdns.org` (in locale: `http://127.0.0.1:8766`).
Tutte le risposte sono JSON. Gli importi sono in **centesimi** (`amount_cents`,
negativi per le uscite). Le date sono `YYYY-MM-DD`, i mesi `YYYY-MM`.

## Autenticazione (stessa della dashboard)

Sessione sul server, cookie `budget_session` (12 ore, 30 giorni con
`remember`). La 2FA è obbligatoria; la prima configurazione si fa dal sito
web (QR code), poi l'app usa solo password + codice.

| Passo | Richiesta | Risposta |
|---|---|---|
| 1. Password | `POST /api/v1/auth/login` `{"password": "..."}` | `200 {"stage": "password_ok"}` oppure `{"stage": "enrolling", "needs_enrollment": true}` |
| 2. Codice 2FA | `POST /api/v1/auth/2fa` `{"code": "123456"}` oppure `{"recovery": "XXXX-XXXX-XXXX"}` e facoltativo `"remember": true` | `200 {"ok": true, "remember": false, "recovery_codes_left": 10, "password_weak": false}` |
| Uscita | `POST /api/v1/auth/logout` | `200 {"ok": true}` |

Errori: `401 {"error": "Password errata."}` / `{"error": "Codice non valido."}`,
`409 {"error": "Sessione scaduta: inserisci di nuovo la password."}` (serve
rifare il passo 1), `429 {"error": "Troppi tentativi…", "wait_seconds": N,
"locked": true}` dopo 5 errori (blocco 15 minuti, come sul web).
Senza sessione attiva le rotte dati rispondono `401 {"error": "sessione scaduta"}`.

L'app iOS deve conservare i cookie (`URLSession` con `HTTPCookieStorage`
condiviso) e inviare `Content-Type: application/json`. Niente token
Bearer qui: il token Bearer esiste solo per `POST /api/v1/cash`
(Comandi Rapidi) ed è un endpoint diverso.

## Rotte dati (serve sessione attiva)

### `GET /api/v1/meta`
Versione, pubblica: `{"app": "traccia", "api": 1, "mvp": 1, "features": [...]}`.

### `GET /api/v1/accounts`
`{"accounts": [{"id", "name", "kind", "iban_masked", "balance_cents",
"shown_cents", "available_cents", "bank_balance_cents", "last_tx_date"}],
"total_cents": …}`.

### `GET /api/v1/overview?month=YYYY-MM&account=<id|all>`
Gli stessi dati della Panoramica del sito, calcolati con le stesse funzioni (`_overview` in `api_v1.py`).
Mese predefinito: l'ultimo con dati; conto predefinito: quello selezionato sul web.
- `month`, `prev_month`, `account` (conto scelto, `null` = tutti i conti), `is_card`, `accounts`, `total_cents`;
  ogni conto ha anche `pending_cents` (in attesa), `available_as_of`, `bank_balance_as_of`, `in_total`.
- `income_cents`, `expense_cents`, `net_cents`, `prev_income_cents`, `prev_expense_cents`,
  `income_delta_pct`, `expense_delta_pct` (variazione sul mese precedente; `null` se il mese prima è a zero).
- `sync` (o `null`): `last_ok`, `next` (ora locale del server, ISO), `next_is_today`, `error` (`at`, `reason`).
- `forecast` (solo mese in corso, non per le carte): `projected_cents`, `days_left`, `balance_cents`,
  `recurring_cents`, `bills_cents`, `variable_cents`, `daily_variable_cents`, `card_cents`.
- `card_due` (o `null`): `total_cents`, `estimate`, `late`, `debit_date`, `card`, `count`, `cycle_month`,
  `card_id`, `account_id`, `category_id` (categoria degli addebiti carta, per il link ai movimenti).
- `categories`: `category_id`, `name`, `amount_cents`, `pct`, `color_slot` (1–7 = colore stabile, `null` = altro),
  `prev_amount_cents`, `delta_pct` (`null` = «nuovo»).
- `donut`: `label`, `category_id`, `amount_cents`, `color_slot`, `pct` (le categorie senza colore sono in «Altro»).
- `months` (12 mesi: `month`, `income_cents`, `expense_cents`, `net_cents`), `review_count`, `latest_month`,
  `months_with_data`.

### `GET /api/v1/transactions?month=&account=&category=&q=&direction=in|out&sort=data&dir=desc&limit=50&offset=0`
`limit` 1–100 (predefinito 50). Risposta: `total`, `total_cents`,
`items`, `limit`, `offset`, `has_more`. Ogni voce: `id`, `booking_date`,
`value_date`, `account_id`, `account`, `description`, `merchant`,
`counterparty`, `category_id`, `category` (percorso, es. `Spesa › Bar`),
`kind`, `amount_cents`, `needs_review`, `note`, `bank_category`.
Senza `month` elenca gli ultimi movimenti di tutti i mesi.

### `GET /api/v1/transactions/{id}`
Dettaglio di un movimento (stessi campi, più `source` e `category_name`).
`404 {"error": "Movimento non trovato."}` se non esiste.

Il dettaglio ha anche: `source_label`, `category_source_label`, `rule_text`, `kind_label`, `description_raw`
(IBAN e carte mascherati), `location`, `operation_at`, `status`, `batch_file`, `company` (esercente dalla banca),
`store` (nome del negozio dato da te), `enrich`, `editable`.

### Modifiche a un movimento (come il pannello «Dettaglio» del sito)
Tutte rispondono `{"ok": true, "transaction": {…dettaglio aggiornato…}}`; errori `400 {"error": "…"}`, `404` se non esiste.
- `POST /api/v1/transactions/{id}/note` `{"note": "testo"}` — nota (vuota = cancella; massimo 500 caratteri).
- `POST /api/v1/transactions/{id}/category` `{"category_id": 12}` — categoria scelta a mano.
- `POST /api/v1/transactions/{id}/store` `{"store": "Forno Aurora", "category_id": 12}` — nome del negozio (e, se
  indicata, categoria) per tutti i movimenti dello stesso esercente, anche futuri; in più `renamed`, `categorized`.

### `GET /api/v1/budgets?month=YYYY-MM&account=<id|all>`
Andamento dei budget del mese (pagina Budget del sito): `month`, `account_id`, `items` (`budget_id`, `category_id`,
`category`, `account`, `limit_cents`, `spent_cents`, `left_cents`, `pct`, `level` = `ok`|`warn`|`over`),
`budget_total_cents`, `spent_total_cents`, `month_expense_cents`, `this_month`. Mese predefinito: quello in corso.

### `GET /api/v1/categories`
`{"categories": [{"id", "label", "group", "is_parent"}]}` (albero appiattito).

### `GET /api/v1/cash`
`{"account_id", "balance_cents", "items" (ultimi 50 movimenti contanti),
"reconciliations" (ultime 10), "categories" (solo sottocategorie)}`.

### `POST /api/v1/cash/entries`
Voce in contanti, stesso formato JSON v1 dei Comandi Rapidi
(`src/budget/core/cash/ingest.py`):
```json
{"v": 1, "id": "ios-20261209-120000-ab12cd34", "type": "expense",
 "text": "12,50 caffè", "occurred_at": "2026-12-09T12:00:00+01:00"}
```
`type` può essere `expense`, `income` o `reconcile` (in quel caso `amount`
è il contante nel portafoglio, es. `"35,50"`). `category` è il nome o il
percorso della sottocategoria. Risposta: `{"ok": true, "status":
"imported"|"duplicate", "summary": "…", "needs_review": false,
"transaction_id": 123}`. Stesso `id` → `duplicate`, nessun doppio
inserimento. Errori di validazione: `400 {"error": "…"}`.
Non confondere con `POST /api/v1/cash` (Comandi Rapidi, token Bearer).

### `GET /api/v1/report?month=YYYY-MM&months=6&account=<id|all>`
Pagina Report del sito: `month`, `months` (2–24), `account_id`, `period` (mesi in ordine), `coverage` (`nodata`,
`partial_first`, `in_progress`), `col_max`, `rows` (`category_id`, `name`, `amounts` uno per mese, `average`,
`avg_months`, `total`, `last`, `prev`, `vs_prev`, `vs_prev_new`, `vs_avg`), `split` (contanti vs elettronico:
`month`, `cash`, `electronic`, `total`, `cash_pct`; sempre su tutti i conti).
`off_totals`: una voce per ogni categoria «fuori dai totali» (partite di giro), con `category_id`, `name`,
`income_cents`, `expense_cents`, `diff_cents` (entrate − uscite nel periodo), `count` e `subcategories`.

**Categorie fuori dai totali.** I movimenti di queste categorie non contano in entrate, uscite, risparmio, budget,
previsione, ricorrenze, Report e Statistiche; contano nel saldo del conto. Negli elenchi dei movimenti hanno
`off_totals: true`; in `GET /api/v1/categories` ogni voce ha `off_totals`. L'AI non le propone mai.

### `GET /api/v1/stats?months=6&from=&to=&account=&category=&subcategory=&merchant=&limit=50&offset=0`

Statistiche di spesa su un periodo, con filtri. Sono gli stessi dati della sezione «Statistiche» della pagina
Report del sito (una sola funzione: `budget.core.reports.stats`). Regole come Report e Movimenti: i trasferimenti
non contano, su «tutti i conti» le carte sono escluse.

Parametri (tutti facoltativi):

| parametro | valore |
|---|---|
| `months` | `3`, `6` (predefinito), `12`, `24`: ultimi N mesi fino all'ultimo mese con movimenti |
| `from`, `to` | `YYYY-MM` entrambi: intervallo libero (al massimo 60 mesi); hanno la precedenza su `months` |
| `account` | come nelle altre rotte (`all`, id, assente = conto scelto) |
| `category` | id di una categoria principale |
| `subcategory` | id di una sottocategoria (la categoria viene dedotta) |
| `merchant` | chiave esercente, presa da `merchant_options[].key` o `top_merchants[].key` |
| `limit`, `offset` | pagina dell'elenco movimenti (limit 1–100, predefinito 50) |

Risposta: `period` (mesi), `month_from`, `month_to`, `months` (N oppure `null` per l'intervallo libero), i filtri
applicati, `expense_total_cents`, `expense_count`, `income_total_cents`, `monthly_average_cents` con
`average_months` (media sui mesi coperti dai dati: esclusi i mesi senza dati e il primo mese parziale, come nel
Report), `coverage`, `max_expense` (movimento, o `null`), `top_merchants` (fino a 8: `key`, `label`,
`amount_cents`, `count`), `by_subcategory` (`category_id`, `name`, `parent_id`, `parent`, `is_parent`,
`amount_cents`, `count`, `pct` sul totale speso), `monthly` (`month`, `income_cents`, `expense_cents`),
`merchant_options` (esercenti tra cui scegliere, senza il filtro esercente) e `transactions`
(`items`, `total`, `limit`, `offset`, `has_more`: entrate e uscite del periodo con gli stessi filtri, senza
trasferimenti, dal più recente). Errori 400 per mese, periodo, categoria o conto non validi.

### `GET /api/v1/ai/usage?month=YYYY-MM`

Uso dell'AI: gli stessi dati della pagina «Uso AI» del sito (Impostazioni), da una sola funzione
(`budget.core.ai_guard.report`). Sola lettura; la chiave API non compare mai. `month` è facoltativo
(predefinito: il mese in corso); 400 se non è `YYYY-MM`.

Il «giorno» dei contatori è quello della quota di Gemini (ora del Pacifico, `America/Los_Angeles`): si azzera a
mezzanotte del Pacifico, circa le 09:00 italiane. Gli orari `*_local` sono in ora italiana (`GG/MM/AAAA HH:MM`).

Risposta:

| campo | contenuto |
|---|---|
| `state`, `state_label` | `off` (spenta, o manca la chiave), `active`, `paused` (pausa di 60 minuti dopo un 503 di Google), `suspended` (ferma fino al reset: dopo un 429 o dopo 3 pause nel giorno); etichetta pronta («In pausa per sovraccarico di Google fino alle 19:14», «Sospesa fino alle …») |
| `overload_pauses_today` | pause per sovraccarico (503) già fatte oggi |
| `suspended_until`, `suspended_until_local`, `suspended_reason` | fine della sospensione dopo un 429 (UTC e ora italiana), o `null` |
| `mode` | `free_only`, `model`, `fallback_model` (o `null`), `grounding` (ricerca web davvero attiva), `min_interval_seconds`, `key_present` |
| `today` | `day`, `calls`, `cap` (tetto effettivo), `pct`, `searches`, `search_cap`, `errors`, `rate_limited`, `tokens_in`, `tokens_out`, `resets_at`, `resets_at_local` |
| `month` | `month`, totali `calls`, `searches`, `errors`, `rate_limited`, `tokens_in`, `tokens_out`, `keys_done` (somma delle righe giornaliere) e `days`: una voce per giorno (`day`, `calls`, `errors`, `rate_limited`, `tokens_in`, `tokens_out`) |
| `last_error`, `last_429` | `{at, at_local, text}` oppure `null` |
| `reminder` | promemoria sul progetto Google senza fatturazione |

Con `free_only` (predefinito in `config.toml [ai]`): `mode.grounding` è sempre `false`, `today.search_cap` è 0 e
`today.cap` è il più basso tra `daily_calls` e `free_daily_calls`.

### `GET /api/v1/bank` e `POST /api/v1/bank/sync`
Pagina Banca del sito. `GET`: `configured`, `connections` (`id`, `name`, `mode`, `status`, `status_label`,
`valid_until`, `days_left`, `last_sync`, `covered_until`, `last_error`, `enriched`, `enrich_total`,
`history_pending`, `can_sync`, `renew_path`, `accounts` con `quota`), `runs` (ultime 5 sincronizzazioni).
`POST /api/v1/bank/sync` = «Sincronizza ora» (sola lettura dalla banca, con i dati dell'utente presente):
`{"ok", "message", "bank": {…stato aggiornato…}}`. Il rinnovo del consenso resta sul sito (`renew_path`).

## Sezioni di gestione (`src/budget/web/api_v1_manage.py`)

Le stesse pagine del sito, con le stesse funzioni. Le risposte dei POST hanno `ok` e, quando serve, `message`
e lo stato aggiornato; gli errori sono `400 {"error": "…"}`.

| Sezione | Rotte |
|---|---|
| Imposta budget | `GET /api/v1/budgets/settings?month=&account=` (categorie di spesa con `limit_cents`); `POST /api/v1/budgets` `{"category_id", "amount": "50", "valid_from": "YYYY-MM", "account_id"?}` (importo vuoto o 0 = toglie il budget da quel mese) |
| Ricorrenze | `GET /api/v1/recurring?account=` (`rows`, `upcoming` entro fine mese); `POST /api/v1/recurring/refresh`; `POST /api/v1/recurring/{id}` `{"status": "confirmed"|"ignored"|"proposed"}` |
| Da rivedere | `GET /api/v1/review?account=&offset=&section=` (una scheda per esercente: `groups`, `total`, `tx_total`, `confident`); `POST /api/v1/review/merchant` `{"key", "category_id", "brand"?}`; `POST /api/v1/review/confirm` `{"key"}`; `POST /api/v1/review/confirm-confident`. Elenco per movimento: `GET /api/v1/transactions?review=1` |
| Categorie | `GET /api/v1/categories/tree` (anche disattivate, con `count`); `POST /api/v1/categories` `{"name", "parent_id"?, "kind"?}`; `POST /api/v1/categories/{id}` `{"action": "rename"|"toggle", "name"?}` |
| Regole | `GET /api/v1/rules` (regole ed etichette dei campi); `POST /api/v1/rules` `{"field", "match_type", "pattern", "category_id", "direction"?, "priority"?, "amount_min"?, "amount_max"?}`; `POST /api/v1/rules/{id}` `{"action": "toggle"|"delete"}`; `POST /api/v1/rules/apply` `{"dry_run": true}` |
| Importa da Excel | `GET /api/v1/import` (conti, ultimi import); `POST /api/v1/import/preview` (multipart: `file`, `account`; simulazione, nulla salvato; restituisce `token`, `report`, `new_rows`); `POST /api/v1/import/confirm` `{"token"}`; `POST /api/v1/import/cancel` `{"token"}` |

## Non nell'API (restano sul sito)

- Sicurezza: password, configurazione della 2FA, sessioni.
- Collegamento e rinnovo del consenso bancario (passano dal sito della banca), attivazione dei conti.

## Sicurezza

- `/docs`, `/redoc`, `/openapi.json` disattivati; niente dettagli tecnici
  negli errori.
- Le rotte API non richiedono il token CSRF (sessione `SameSite=Strict`,
  come per l'endpoint contanti esistente); i POST non-API lo richiedono.
- Solo HTTPS in produzione (Caddy); in locale solo `127.0.0.1`.

## Novità del 12/12/2026

- `GET /api/v1/meta`: in più `version`, il commit breve del server (o `null`).
- `GET /api/v1/review`: una scheda per esercente **e per verso**. Ogni gruppo ha `dir` (`out` uscite, `in` entrate) e
  `mixed` (l'esercente ha movimenti in entrambi i versi). `total` conta le schede, `tx_total` i movimenti da rivedere
  (compresi quelli senza esercente riconoscibile, `no_key`). `POST /api/v1/review/merchant` e `/review/confirm`
  accettano `dir`: se l'esercente è `mixed` la categoria vale solo per i movimenti da rivedere di quel verso
  (scelte a mano, nessuna regola per i prossimi).
- Dettaglio movimento (`GET /api/v1/transactions/{id}`): per un addebito PayPal non abbinato ci sono
  `enrich_provider`, `enrich_suggestion` (pagamento PayPal vicino: differenza fino a 2 €, da 0 a 6 giorni prima) ed
  `enrich_options` (pagamenti non abbinati vicini per data); ogni voce ha `id`, `merchant`, `amount_cents`,
  `booking_date`, `diff_cents`. `POST /api/v1/transactions/{id}/enrich` `{"enrichment_id"}` applica l'abbinamento
  scelto. Non viene mai applicato da solo.
- `GET /api/v1/ai/usage`: in più `excluded`, l'elenco `{reason, label, count}` degli esercenti da rivedere che non
  vengono inviati all'AI (`banca`, `paypal`, `privato PayPal`). Solo conteggi, mai nomi.

### Da rivedere in due sezioni, conferma multipla e annullamento

- I movimenti da rivedere sono divisi in **da confermare** (`confirm`: l'esercente ha una proposta in attesa, oppure il
  movimento ha una categoria proposta o un possibile abbinamento PayPal) e **da categorizzare** (`categorize`: nessuna
  proposta). `GET /api/v1/overview` aggiunge `review_confirm` e `review_categorize`; `review_count` resta il totale
  (somma dei due).
- `GET /api/v1/review?section=confirm|categorize`: senza `section` il server sceglie `confirm` se ha elementi, altrimenti
  `categorize`. La risposta ha `section`, `counts` (`confirm`, `categorize`, `total`, in movimenti), `total` (schede della
  sezione), `tx_total` (movimenti della sezione), `undo` (ultima conferma multipla ancora annullabile: `id`, `merchants`,
  `movements`, `seconds_left`; altrimenti `null`). Ogni gruppo ha in più `kind` (`rule` proposta per l'esercente, `tx`
  categoria proposta su un movimento, `match` possibile abbinamento, `none`), `selectable` (proposta con una categoria
  valida), `tx_id`, `account` e `match` (`id`, `merchant`, `amount_cents`, `booking_date`).
- Elenco per movimento di una sezione: `GET /api/v1/transactions?review=1&section=confirm|categorize`.
- `POST /api/v1/review/confirm-many?account=` `{"items": [{"kind": "rule", "key", "dir"} | {"kind": "tx", "tx_id"}]}`:
  conferma solo le proposte con una categoria valida ancora in attesa (nel conto filtrato); le altre sono contate in
  `skipped`. Le schede `rule` creano la regola dell'esercente come `/review/confirm`, tranne gli esercenti con entrate e
  uscite (solo i movimenti di quel verso). Risposta: `confirmed`, `applied`, `skipped`, `undo`, `message`.
- `POST /api/v1/review/undo`: annulla l'ultima conferma multipla entro 10 minuti (le proposte tornano in attesa, i
  movimenti da rivedere; ciò che hai cambiato a mano nel frattempo resta). Nessuna chiamata AI. `400` se non c'è nulla
  da annullare.


## Scontrini (solo contanti)

Per le spese pagate in contanti: l'app fotografa lo scontrino, riconosce il testo **sul telefono** e manda al server
solo il testo. La foto non lascia mai il telefono; il server non salva né la foto né il testo.

### `POST /api/v1/cash/receipt/parse`

Corpo: `{"text": "<testo riconosciuto>"}` (massimo 12.000 caratteri). Non salva nulla. Risposta:

| campo | significato |
|---|---|
| `total_cents` | totale letto, `null` se non è sicuro (lo inserisce l'utente) |
| `date`, `time` | data (`YYYY-MM-DD`) e ora (`HH:MM`) del documento |
| `merchant`, `vat`, `city` | ragione sociale (senza il nome del titolare), partita IVA, città |
| `merchant_is_person` | l'intestazione sembra il nome di una persona: non viene copiata |
| `payment` | `contanti`, `elettronico`, `misto`, `sconosciuto` |
| `cash_cents` | quota in contanti letta (pagamento misto), se c'è |
| `blocked`, `block_message` | `elettronico`: niente salvataggio, la spesa arriva dalla banca |
| `warnings`, `needs_confirmation` | «non riscosso», reso, annullo: serve una conferma esplicita |
| `duplicates` | movimenti (banca o contanti) con lo stesso importo nello stesso giorno |
| `category`, `category_id`, `category_source`, `category_how` | proposta: `regola` (partita IVA o esercente già noti) oppure `ai` |
| `ai_note` | perché l'AI non ha proposto nulla (sospesa, tetto raggiunto, errore) |

Prima di tutto il testo viene mascherato (codici fiscali, anche «C.F. cliente», numeri di carta, codici di
autorizzazione del POS). L'AI viene interpellata solo se l'esercente è sconosciuto, l'AI è attiva e il guardiano
«solo gratuito» lo consente; riceve **solo** ragione sociale, partita IVA, città e totale arrotondato.

### Salvataggio: `POST /api/v1/cash/entries` con `"source": "scontrino"`

Stesso formato delle altre voci in contanti, più l'oggetto `receipt`:

```json
{"v": 1, "id": "ios-sc-…", "type": "expense", "amount": "8,83", "category": "Spesa alimentare › Supermercato",
 "occurred_at": "2026-11-12T18:45:00+01:00", "source": "scontrino",
 "receipt": {"paid_with": "contanti", "merchant": "Supermercati Finti", "vat": "01234560017", "city": "Milano",
             "note": "", "cash_confirmed": true}}
```

- `paid_with: "elettronico"` → 400 con il messaggio di blocco; `"sconosciuto"` richiede `cash_confirmed: true`;
  con `"misto"` l'importo è la sola quota in contanti.
- Si salvano esercente, partita IVA, città, data e ora, importo, categoria e metodo rilevato (tabella `receipts`).
  Il campo `text`, se presente, viene ignorato.
- Se la categoria è indicata, viene ricordata per la partita IVA (`receipt_vat_rules`) e, se non esiste già una
  regola, per l'esercente: il negozio viene riconosciuto la volta dopo.
- Nei movimenti (`/api/v1/cash`, `/api/v1/transactions`) le spese da scontrino hanno `"receipt": true`.
