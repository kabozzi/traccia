# API in sola lettura (`/api/ro/v1`)

Un'API separata da quella dell'app, pensata per dare a strumenti esterni (Claude, Muse, altri) le statistiche dei
propri dati. Con una chiave si può **solo leggere**: nessuna modifica, nessun accesso al sito, niente password o 2FA.

- Solo `GET`. Ogni altro metodo risponde `405`.
- Solo HTTPS (tramite Caddy). Nessun CORS: le chiamate devono arrivare da un server, non da una pagina web.
- I dati vengono letti da una connessione al database che non può scrivere.
- Limite per chiave: 60 richieste al minuto e 2.000 al giorno; oltre risponde `429` con `Retry-After`.
- Se in Sicurezza è attivo il **blocco geografico**, vale anche qui: dai Paesi non ammessi la risposta è `403`, a
  meno che la richiesta porti una chiave valida con l'interruttore **«consenti dall'estero»** acceso (spento di
  default, si decide chiave per chiave nella pagina delle chiavi). L'eccezione riguarda solo `/api/ro/v1`: sito,
  accesso, API dell'app e pagina delle chiavi restano bloccati. Dall'estero, senza chiave o con una chiave sconosciuta,
  revocata o scaduta la risposta resta `403`; una chiave valida ma non abilitata riceve `403` e compare nel registro.

## Creare una chiave

Dal sito: **Sicurezza › Accessi in sola lettura › Nuova chiave** (serve essere entrati con password e 2FA).

- **Nome**: a chi la dai (es. «Claude»).
- **Scadenza**: 30, 90 o 365 giorni. «Rinnova» sposta la scadenza senza cambiare la chiave.
- **Livello**:
  - `statistiche` (predefinito): solo dati aggregati;
  - `movimenti`: anche l'elenco dei movimenti, con i nomi di persone mascherati.

La chiave (inizia con `trc_ro_`) compare **una sola volta**: sul server resta solo la sua impronta. «Revoca» la
disattiva subito e per sempre. Alla creazione, e alla prima richiesta da un indirizzo IP mai visto per quella chiave,
arriva un avviso iMessage.

Dal terminale del server:

```
budget accessi crea --nome Claude --livello statistiche --giorni 90
budget accessi elenca
budget accessi revoca 3
```

## Come si chiama

```
export TRACCIA="https://<indirizzo del sito>/api/ro/v1"
export CHIAVE="trc_ro_…"        # mai in chat, documenti o repository
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/meta"
```

Parametri comuni:

| Parametro | Significato |
|---|---|
| `dal`, `al` | Periodo, estremi compresi. Date `AAAA-MM-GG` oppure mesi `AAAA-MM` (`dal=2026-03` = dal 1° marzo, `al=2026-03` = al 31 marzo). Senza: dal 1° del mese in corso a oggi (per `/monthly`: ultimi 12 mesi). |
| `conto` | `id` di un conto preso da `/meta`, oppure `tutti` (predefinito). |

Ogni risposta è JSON, con gli importi in **euro** (numero con 2 decimali), le date in formato ISO e il campo
`filtri` con i filtri davvero applicati.

**Regole dei totali** (le stesse di Panoramica e Report): i giroconti tra conti propri non contano; le categorie
«fuori dai totali» non contano; i contanti contano; con `conto=tutti` gli acquisti fatti con la carta contano una
volta sola, nell'addebito mensile sul conto. Le uscite sono numeri positivi nei totali e negativi nei movimenti.

## Endpoint

### `/meta`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/meta"
```
`versione_server`, `valuta`, `livello_chiave`, `dati_dal` / `dati_al` (prima e ultima data con movimenti), `conti`
(`id`, `nome`, `tipo`: conto / carta / contanti / altro, `attivo`), `endpoint` disponibili per la chiave.

### `/summary?dal=&al=&conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/summary?dal=2026-01&al=2026-12"
```
`entrate`, `uscite`, `risparmio` (entrate − uscite), `saldo_fine_periodo` (saldo dei conti alla data `al`).

### `/monthly?dal=&al=&conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/monthly?dal=2026-01&al=2026-12"
```
`mesi`: per ogni mese `mese` (`AAAA-MM`), `entrate`, `uscite`, `risparmio`.

### `/categories?dal=&al=&conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/categories?dal=2026-11&al=2026-11"
```
`totale`, `periodo_precedente` (`dal`, `al`: gli stessi mesi interi prima, oppure gli stessi giorni prima) e
`categorie`: `id`, `categoria`, `spesa`, `precedente`, `variazione` (in euro), `variazione_pct` (`null` se prima
era zero), `sottocategorie` (stessi campi, con `sottocategoria`).

### `/merchants?dal=&al=&conto=&limite=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/merchants?dal=2026-01&al=2026-12&limite=30"
```
`esercenti` (i primi `limite`, al massimo 200, per spesa): `esercente` (nome commerciale), `movimenti`, `totale`;
`esercenti_totali`; `verso_privati` e `senza_esercente` (numero di movimenti e totale, senza nomi).

### `/budgets?mese=&conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/budgets?mese=2026-11"
```
`budget`: `categoria`, `conto`, `limite`, `speso`, `residuo`, `percentuale`, `stato` (nei limiti / vicino al limite /
superato). Senza `mese`: il mese in corso.

### `/recurring?conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/recurring"
```
`ricorrenze` confermate: `nome`, `importo` (negativo = uscita), `tipo`, `frequenza` (settimanale, mensile,
bimestrale, trimestrale, annuale), `prossima_data`, `categoria`, `conto`.

### `/forecast?conto=`
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/forecast"
```
Previsione di fine mese: `oggi`, `fine_mese`, `giorni_rimanenti`, `saldo_attuale`, `ricorrenze_in_entrata`,
`ricorrenze_in_uscita`, `bollette`, `addebiti_carta`, `spesa_variabile_stimata`, `spesa_variabile_al_giorno`,
`saldo_previsto_fine_mese`.

### `/transactions?dal=&al=&conto=&categoria=&esercente=&pagina=` (solo livello `movimenti`)
```
curl -s -H "Authorization: Bearer $CHIAVE" "$TRACCIA/transactions?dal=2026-11&al=2026-11&pagina=1"
```
`movimenti` (al massimo 500 per pagina, dal più recente): `data`, `importo` (negativo = uscita), `tipo` (entrata /
uscita / rettifica), `categoria`, `esercente`, `conto`; `totale_movimenti`, `pagine`. `categoria` è un `id` preso da
`/categories` (vale anche per le sue sottocategorie); `esercente` cerca nel nome mostrato. Sono elencati solo i
movimenti che entrano nei totali; le «rettifiche» (correzioni positive del saldo, es. riconciliazione dei contanti)
non contano come entrate.

## Errori

| Codice | Quando |
|---|---|
| `400` | parametro non valido (data, conto, mese, pagina) |
| `401` | chiave mancante, sconosciuta, revocata o scaduta |
| `403` | la chiave non ha il livello richiesto (`/transactions` con livello `statistiche`), oppure blocco geografico (chiave senza «consenti dall'estero») |
| `404` | endpoint inesistente |
| `405` | metodo diverso da `GET` |
| `429` | troppe richieste: riprovare dopo i secondi indicati in `Retry-After` |

Il corpo è sempre `{"error": "…"}`.

## Riservatezza

- Mai IBAN, numeri di carta, codici mandato, identificativi bancari, descrizioni della banca: non esiste nessun campo
  che li contenga. Per sicurezza, da ogni nome vengono tolte le sequenze che somigliano a un IBAN o a un numero lungo.
- Nomi di persone: nei bonifici, nei pagamenti PayPal a privati e nelle ricorrenze diventano etichette generiche
  («Bonifico da privato», «Bonifico a privato», «Pagamento PayPal a privato», «Pagamento ricorrente a privato»). Il
  riconoscimento è una regola sul nome (2–4 parole senza forma societaria né parole commerciali): **nel dubbio il nome
  viene nascosto**, quindi anche qualche attività pagata con bonifico può comparire come «privato». La categoria
  resta visibile (es. «Trasferimenti di famiglia › Da Anna»).
- Pagamenti con carta, addebiti diretti e prelievi mostrano il nome commerciale.
- Niente dati di Sicurezza, sessioni, impostazioni, chiavi, proposte dell'AI, log.

## Registro

Ogni richiesta viene registrata con chiave, endpoint (senza parametri), data e ora, esito e indirizzo IP; si consulta
in **Sicurezza › Accessi in sola lettura**. Le righe più vecchie di 90 giorni vengono cancellate.

## Testo da incollare in uno strumento AI

Da usare nelle istruzioni dello strumento. La chiave **non** va scritta qui: va inserita solo nel campo riservato alle
credenziali (intestazione `Authorization`).

```
Hai accesso in sola lettura ai dati del mio bilancio familiare tramite un'API HTTP.
Base: https://<indirizzo del sito>/api/ro/v1 — solo richieste GET, con l'intestazione
"Authorization: Bearer <chiave>" già configurata. Non puoi modificare nulla.

Parametri comuni: dal e al (periodo, estremi compresi; AAAA-MM-GG oppure AAAA-MM), conto (id preso da /meta, oppure
"tutti"). Importi in euro, date ISO. Ogni risposta riporta in "filtri" i filtri applicati: controllali.

Endpoint:
- /meta: valuta, conti (id e nome), prima e ultima data con dati, endpoint disponibili. Chiamalo per primo.
- /summary?dal=&al=&conto=: entrate, uscite, risparmio, saldo a fine periodo.
- /monthly?dal=&al=&conto=: entrate, uscite e risparmio mese per mese.
- /categories?dal=&al=&conto=: spesa per categoria e sottocategoria, con il confronto col periodo precedente.
- /merchants?dal=&al=&limite=: esercenti principali per spesa (nome, numero di movimenti, totale).
- /budgets?mese=AAAA-MM: budget, speso, percentuale.
- /recurring: spese ed entrate ricorrenti confermate, con la prossima data.
- /forecast: previsione del saldo a fine mese.
- /transactions?dal=&al=&categoria=&esercente=&pagina=: elenco dei movimenti (solo se la chiave lo consente; 500 per
  pagina, campo "pagine" per sapere quante sono).

Regole dei totali: i giroconti tra i miei conti e le categorie "fuori dai totali" sono già esclusi; i contanti sono
inclusi; le uscite sono positive nei totali e negative nei movimenti. Non sommare tra loro conti diversi: usa
conto=tutti. I nomi di persone sono sostituiti da etichette come "Bonifico da privato": non provare a ricostruirli.

Limiti: 60 richieste al minuto e 2.000 al giorno; con 429 aspetta i secondi indicati in Retry-After. Con 401 la chiave
è scaduta o revocata: dimmelo, non riprovare. Se un dato non è disponibile dall'API, dillo invece di stimarlo.
```
