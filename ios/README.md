# Traccia — app iOS nativa (MVP 1)

App SwiftUI per iPhone, iOS 26, design **Liquid Glass** (`glassEffect`,
pulsanti `.glass`, schede in vetro, niente WebView e niente UIKit vecchio
stile). Parla con l'**API JSON v1** del server Traccia
(vedi `../docs/api-v1.md`): Panoramica, Movimenti e Contanti.
Budget e Da rivedere arrivano con l'MVP 2.

## Cosa serve sul Mac

- macOS con **Xcode 26** (iOS 26 SDK: serve per `glassEffect`).
- Il repo clonato/aggiornato al branch `ios-mvp1` (o `main` dopo il merge).
- **Niente account Apple Developer**: l'app si installa in **sideload**
  con SideStore (firma gratuita con il proprio Apple ID, da rinnovare
  ogni 7 giorni). Niente App Store, niente TestFlight.
- Il server Traccia aggiornato con l'API v1 (stesso branch): in
  produzione gira su `https://budget-zaballi.duckdns.org`; in locale
  `http://127.0.0.1:8766`.

## Compilare sul Mac

```bash
cd ios
open Traccia/Traccia.xcodeproj
```

In Xcode: scegli come destinazione **il tuo iPhone 16e** (collegato via USB
o Wi-Fi), poi `Product > Run` (⌘R). Al primo avvio Xcode chiede di
fidarsi dello sviluppatore: su iPhone vai in
`Impostazioni > Generali > Gestione VPN e dispositivo` e approva.

Se Xcode chiede un Team di firma: `Signing & Capabilities` → Team →
il tuo Apple ID personale (gratuito). Il Bundle ID è `it.kabozzi.traccia`:
cambialo solo se è già usato da un'altra app con il tuo account.

## Installare in sideload con SideStore

1. Compila in Xcode con la destinazione iPhone, poi in Xcode
   `Product > Archive` → `Distribute App > Ad Hoc` (oppure usa
   `xcodebuild -scheme Traccia -configuration Release archive` e poi
   esporta l'`.ipa`).
   Scorciatoia senza Archive: in Xcode, con l'iPhone collegato, l'app
   è già installata sul telefono dopo il primo Run.
2. In alternativa, prendi l'`.ipa` e aprilo con SideStore
   (condividi il file → SideStore): firma con il tuo Apple ID.
3. **Rinnovo ogni 7 giorni**: SideStore rinnova la firma in Wi-Fi
   (l'app SideStore sul telefono, con il Mac/AltServer nella stessa
   rete, oppure in VPN come già fai). Se scade, l'app non si apre:
   riapri SideStore e tocca `Refresh`.

## Usare l'app

1. **Server**: predefinito `https://budget-zaballi.duckdns.org`.
   Per provare in casa dal Mac: Impostazioni (ingranaggio) → Server →
   `http://127.0.0.1:8766` — funziona solo se l'iPhone è sulla stessa
   rete del Mac e la dashboard è in ascolto in rete (di base ascolta
   solo sul Mac: vedi README principale, sezione HTTPS/iPhone).
2. **Login**: password della dashboard, poi codice a 6 cifre dell'app
   di autenticazione (2FA). La 2FA si configura la prima volta **dal
   sito web** (QR code): l'app, se la trova non configurata, te lo dice.
   «Resta collegato 30 giorni» evita di reinserire il codice ogni volta.
3. **Panoramica**: saldo totale, entrate/uscite del mese, spesa per
   categoria, grafico 12 mesi. Le frecce cambiano mese.
4. **Movimenti**: ricerca, filtro entrate/uscite, scorrimento per
   caricare altri 50 movimenti.
5. **Contanti**: saldo, aggiungi spesa (importo + descrizione +
   categoria), riconciliazione del portafoglio, ultimi movimenti.

I dati sono gli stessi del sito: niente copia locale, niente sincronia
da gestire. Se la sessione scade (12 ore / 30 giorni), l'app torna
al login.

## Icona dell'app

L'icona non è ancora nel repo in formato PNG 1024 (il logo di Traccia
è in `../src/budget/web/static/traccia-icon.svg` e `icon-512.png`).
Prima del sideload, sul Mac: esporta `icon-512.png` a 1024×1024 e
salvalo come `Traccia/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png`,
poi aggiungi in `Contents.json` di quella cartella la voce
`{"filename": "AppIcon-1024.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}`.
Senza icona l'app si installa comunque, con l'icona generica.

## Struttura

| File | Cosa fa |
|---|---|
| `Traccia/TracciaApp.swift` | Avvio, TabView (Panoramica / Movimenti / Contanti), Impostazioni |
| `Traccia/APIClient.swift` | Client API v1: login + 2FA, cookie di sessione, panoramica, movimenti, contanti |
| `Traccia/Models.swift` | Modelli JSON dell'API, formattazione euro/mesi |
| `Traccia/Glass.swift` | Sfondo e schede Liquid Glass condivisi |
| `Traccia/LoginView.swift` | Login password + codice 2FA |
| `Traccia/OverviewView.swift` | Panoramica con grafico (Swift Charts) |
| `Traccia/TransactionsView.swift` | Elenco movimenti con ricerca e paginazione |
| `Traccia/CashView.swift` | Contanti: aggiungi spesa e riconciliazione |

## Cosa manca (MVP 2)

- Budget mensile e Da rivedere (servono le API `/api/v1/budgets` e
  `/api/v1/review`, da aggiungere in `src/budget/web/api_v1.py`).
- Configurazione 2FA in-app (oggi solo dal sito web).
- Cambio categoria di un movimento dall'app.
- Notifiche push (l'app oggi non ne ha: gli avvisi arrivano come ora,
  via email/iMessage dal server).
- Widget per la schermata Home e uso offline (oggi serve la connessione
  al server).

## Provare nel simulatore con dati finti

```bash
.venv/bin/python ios/tools/fake_server.py                      # server di prova su 127.0.0.1:8799, solo dati finti
ios/tools/shot.sh /tmp/panoramica.png chiaro none              # avvia l'app (build Debug) e salva una schermata
ios/tools/shot.sh /tmp/report.png scuro none TRACCIA_DEBUG_TAB=4
```
L'accesso automatico esiste solo nelle build Debug e solo con le variabili `TRACCIA_DEBUG_*` passate al lancio.

## Blocco con Face ID

Con «Blocca con Face ID» attivo (Impostazioni › Account, acceso di base) l'app chiede il volto a ogni apertura e
ogni volta che torna in primo piano; se il volto non viene riconosciuto vale il codice del telefono. È un blocco
locale in più: la sessione sul server resta quella di sempre (password + codice 2FA, 30 giorni con «Resta
collegato»), quindi password e codice servono solo quando la sessione scade. Nel simulatore:
`TRACCIA_DEBUG_LOCK=real` con la biometria registrata (`notifyutil -p com.apple.BiometricKit_Sim.pearl.match`).

## Apple Watch

Nello stesso progetto c'è il target **TracciaWatch** (watchOS 26, cartella
`Traccia/TracciaWatch/`), incluso nell'app iPhone: installando l'app sul
telefono arriva anche sull'orologio abbinato.

- **Nessun accesso sull'orologio**: niente password, 2FA o collegamento al
  server. L'iPhone fa da ponte con WatchConnectivity (`WatchBridge.swift`):
  manda un riepilogo dei dati che l'app ha già scaricato (`WatchShared.swift`)
  e salva per conto dell'orologio le spese in contanti.
- **Cosa mostra**: una colonna di riquadri come la Panoramica dell'iPhone
  (saldo totale in cobalto, entrate e uscite colorate con il mese scorso,
  risparmio, budget della categoria con più spesa e movimenti da rivedere in
  vetro); in alto il selettore del conto («Tutti i conti» o un conto: l'iPhone
  manda i numeri di ciascuno, la scelta resta sull'orologio); pulsante «+» in alto per una spesa in contanti (importo,
  descrizione, categoria). Se l'iPhone non è raggiungibile la spesa resta in coda e parte
  da sola.
- **Prove nel simulatore** (solo build di debug, dati finti):
  `TRACCIA_WATCH_DEMO=1` riempie le schermate, `TRACCIA_WATCH_PAGE=0..2` (punto di partenza dello scorrimento),
  `TRACCIA_WATCH_SHEET=1|filled|keypad`; `TRACCIA_WATCH_SEND="3,50|caffè"`
  manda una spesa attraverso l'iPhone simulato abbinato (con
  `tools/fake_server.py`). L'app Watch va installata sul simulatore **dopo**
  aver abbinato i due simulatori (`xcrun simctl pair`).
- Build senza firma:
  `xcodebuild -scheme TracciaWatch -destination 'generic/platform=watchOS' CODE_SIGNING_ALLOWED=NO build`

## Report e Statistiche

La voce Report ha due schede in alto: **Report** (com'era) e **Statistiche** (`GET /api/v1/stats`, gli stessi
dati della sezione Statistiche della pagina Report del sito): filtri per periodo (ultimi 3, 6, 12, 24 mesi o
intervallo libero), categoria, sottocategoria ed esercente; totale speso, media mensile, spesa più alta, top
esercenti, ripartizione per sottocategoria, grafico per mese e movimenti filtrati. Prove nel simulatore:
`TRACCIA_DEBUG_REPORT=stats`, `TRACCIA_DEBUG_STATS_PERIOD=24`, `TRACCIA_DEBUG_SCROLL=sub|chart|list`.

## Uso AI

In Impostazioni › Dati c'è **Uso AI** (`GET /api/v1/ai/usage`, gli stessi dati della pagina «Uso AI» del sito):
stato (spenta, attiva, sospesa fino a… in ora italiana), modalità (solo gratuito, modello, ricerca web),
richieste di oggi sul tetto effettivo con barra, totali del mese (richieste, errori, 429, token) con grafico
giornaliero, ultimo errore, ultimo 429 e il promemoria sul progetto Google senza fatturazione. Sola lettura:
le impostazioni restano in `config.toml [ai]` sul server.
