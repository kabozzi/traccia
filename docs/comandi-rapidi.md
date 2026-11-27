# Comandi Rapidi per l'iPhone

Due comandi che scrivono un file JSON nella cartella **iCloud Drive › Budget › inbox**.
Il Mac la controlla ogni 5 minuti (con il Mac acceso), importa i file e li sposta in
`processed/`; quelli non validi finiscono in `errors/` con un file `.errore.txt` che spiega perché.

Prima di iniziare, sul Mac: `budget icloud-setup` (crea la cartella), poi attendi che compaia
nell'app **File** dell'iPhone (iCloud Drive › Budget › inbox).

> I nomi delle azioni sono quelli di iOS in italiano: in versioni diverse di iOS possono
> cambiare leggermente (es. «Chiedi input» / «Richiedi input»). Cerca l'azione nella barra
> di ricerca in basso nell'editor dei Comandi Rapidi.

---

## 1. «Aggiungi spesa»

App **Comandi Rapidi** › **+** › rinomina in **Aggiungi spesa**. Aggiungi le azioni in quest'ordine:

1. **Chiedi input**
   - Tipo: **Testo**
   - Domanda: `Spesa? (es. 12,50 caffè ieri)`
2. **Elenco** (azione «Elenco»): inserisci una voce per riga, la prima deve essere `Nessuna`:
   `Nessuna`, `Bar e caffè`, `Ristoranti`, `Supermercato`, `Carburante`, `Parcheggi e pedaggi`, `Farmacia`, `Regali`
   (usa i nomi delle sottocategorie della dashboard; puoi cambiarle quando vuoi)
3. **Scegli dall'elenco** – Domanda: `Categoria?`
   *(Se vuoi un comando più veloce, elimina le azioni 2 e 3: la categoria la decide il Mac con le regole.)*
4. **Data corrente**
5. **Formatta data** – Formato data: **ISO 8601**, «Includi ora»: **attivo**.
   Tocca il risultato › **Rinomina** › `Quando`
6. **Formatta data** – sull'output di *Data corrente* (tocca la variabile e scegli *Data corrente*):
   Formato: **Personalizzato**, stringa `yyyyMMdd-HHmmss`. Rinomina › `Timbro`
7. **Numero casuale** – minimo `1000`, massimo `9999`
8. **Testo** – scrivi `spesa-` poi inserisci la variabile **Timbro**, poi `-`, poi **Numero casuale**.
   Rinomina › `ID`
9. **Dizionario** – aggiungi queste chiavi (tocca «Aggiungi nuovo elemento»):

   | Tipo | Chiave | Valore |
   |---|---|---|
   | Numero | `v` | `1` |
   | Testo | `id` | variabile **ID** |
   | Testo | `type` | `expense` |
   | Testo | `text` | variabile **Input fornito** |
   | Testo | `category` | variabile **Elemento scelto** (se hai tenuto le azioni 2–3) |
   | Testo | `occurred_at` | variabile **Quando** |
   | Testo | `source` | `ios-shortcut` |

10. **Imposta nome** – Input: **Dizionario**; Nome: variabile **ID** seguita da `.json`
11. **Salva file**
    - Tocca la destinazione e scegli **iCloud Drive › Budget › inbox**
    - **Chiedi dove salvare: disattivato**
    - **Sovrascrivi se il file esiste: disattivato**
12. **Mostra notifica** – `Spesa inviata: ` + variabile **Input fornito**

Prova: esegui il comando, scrivi `1 prova`, poi sul Mac `budget cash inbox --dry-run`:
deve comparire `✓ spesa-…json: Prova -1,00 €` (con `--dry-run` non viene salvato nulla).

**Con Siri**: «Ehi Siri, Aggiungi spesa» › Siri chiede «Spesa?» › rispondi ad esempio
«dodici e cinquanta caffè» o «quaranta euro benzina ieri».
Il Mac capisce: `12,50 caffè`, `12 euro e 50 pranzo`, `40 benzina ieri`, `+50 rimborso`,
`pizza 25 sabato`, `spesa 34,80 il 3/11`, `mercato 15 l'altro ieri`. Senza segno è un'uscita;
`+` davanti (o «entrata …») è un'entrata.

Le voci con categoria incerta o non trovata, e quelle sopra 500 €, finiscono in **Da rivedere**.

---

## 2. «Riconcilia contanti»

Nuovo comando **Riconcilia contanti**:

1. **Chiedi input** – Tipo: **Numero**, Domanda: `Quanto hai nel portafoglio?`
2. **Data corrente**
3. **Formatta data** – ISO 8601 con ora › rinomina `Quando`
4. **Formatta data** su *Data corrente* – personalizzato `yyyyMMdd-HHmmss` › rinomina `Timbro`
5. **Numero casuale** 1000–9999
6. **Testo** `riconcilia-` + **Timbro** + `-` + **Numero casuale** › rinomina `ID`
7. **Dizionario**:

   | Tipo | Chiave | Valore |
   |---|---|---|
   | Numero | `v` | `1` |
   | Testo | `id` | **ID** |
   | Testo | `type` | `reconcile` |
   | Testo | `amount` | **Input fornito** |
   | Testo | `occurred_at` | **Quando** |
   | Testo | `source` | `ios-shortcut` |

8. **Imposta nome** – **ID** + `.json`
9. **Salva file** – iCloud Drive › Budget › inbox, «Chiedi dove salvare» disattivato
10. **Mostra notifica** – `Riconciliazione inviata`

Il Mac confronta l'importo con il saldo previsto del conto Contanti:
- se manca denaro → movimento **Contanti non tracciati** (conta come spesa);
- se ce n'è di più → **Rettifica** (non conta come entrata; capita la prima volta, se avevi già contanti).

Consiglio: fai la prima riconciliazione subito, così il saldo Contanti parte giusto.

---

## Formato del file (riferimento)

```json
{"v": 1, "id": "spesa-20261127-083012-4821", "type": "expense",
 "text": "12,50 caffè", "category": "Bar e caffè",
 "occurred_at": "2026-11-27T08:30:12+01:00", "source": "ios-shortcut"}
```
Lo stesso formato sarà accettato dall'endpoint HTTPS (fase 6): basterà sostituire l'azione
**Salva file** con **Ottieni contenuti dell'URL** (metodo POST, corpo JSON = il Dizionario,
intestazione `Authorization: Bearer <token>`).
