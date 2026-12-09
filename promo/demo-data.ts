/**
 * Dati DEMO per lo spot: tutto inventato. Nessun dato reale, nessuna banca, fornitore o marchio reale.
 * Persona, conto, esercenti e importi esistono solo qui.
 */

export const PERSON = "Giulia Demo";
export const BANK = "Banca Demo";
export const ALL_ACCOUNTS = "Tutti i conti"; // conto scelto nello spot: si vedono insieme banca e contanti
export const TODAY = "2026-11-24"; // «oggi» nello spot
export const MONTH = "2026-11";
export const PREV_MONTH = "2026-10";

export type Tx = {
  id: number;
  date: string; // AAAA-MM-GG
  account: "banca" | "contanti";
  /** come arriva dalla banca (ragione sociale) */
  raw: string;
  /** nome mostrato nell'elenco */
  name: string;
  /** riga piccola sotto il nome: causale · località */
  sub: string;
  /** «Categoria › Sottocategoria», oppure null = da categorizzare */
  category: string | null;
  cents: number; // negativo = uscita
  transfer?: boolean;
};

const POS = "Pagam. carta";
const SDD = "Addebito diretto";
const CITY = "Borgo Demo";

/** esercente «criptico» della scena 4: la ragione sociale dietro a «Forno Aurora» */
export const CRYPTIC = "XYZ SRL 00123";
export const CRYPTIC_NAME = "Forno Aurora";
export const CRYPTIC_CATEGORY = "Spesa alimentare › Negozi e mercato";

let n = 0;
const t = (date: string, name: string, cents: number, category: string | null, sub = `${POS} · ${CITY}`,
           account: Tx["account"] = "banca", extra: Partial<Tx> = {}): Tx =>
  ({ id: ++n, date, account, raw: name, name, sub, category, cents, ...extra });

export const TRANSACTIONS: Tx[] = [
  // ---- ottobre 2026
  t("2026-10-01", "Immobiliare Girasole", -72000, "Casa › Affitto/Mutuo", `Bonifico · affitto ottobre`),
  t("2026-10-03", CRYPTIC, -680, null),
  t("2026-10-04", "Super Marché Verde", -8435, "Spesa alimentare › Supermercato"),
  t("2026-10-06", "Palestra Nova", -3900, "Tempo libero › Sport", `${SDD} · abbonamento`),
  t("2026-10-08", "Distributore Stella", -5500, "Trasporti › Carburante"),
  t("2026-10-10", CRYPTIC, -920, null),
  t("2026-10-11", "Trattoria del Molo", -4800, "Bar e ristoranti › Ristoranti"),
  t("2026-10-12", "Mercato del sabato", -1400, "Spesa alimentare › Negozi e mercato", "Contanti", "contanti"),
  t("2026-10-13", "Farmacia Ponte Nuovo", -1790, "Salute › Farmacia"),
  t("2026-10-14", "GAMMA SERVIZI 4471", -1990, null, `${SDD} · addebito`),
  t("2026-10-18", "Super Marché Verde", -6710, "Spesa alimentare › Supermercato"),
  t("2026-10-20", "Caffè", -240, "Bar e ristoranti › Bar e caffè", "Contanti", "contanti"),
  t("2026-10-21", "Cinema Lanterna", -1800, "Tempo libero › Eventi"),
  t("2026-10-22", "Fibra Lampo", -2790, "Bollette e utenze › Internet e telefono", `${SDD} · fibra`),
  t("2026-10-23", "Studio Demo — stipendio", 192000, "Entrate › Stipendio", "Accredito emolumenti"),
  t("2026-10-24", CRYPTIC, -750, null),
  t("2026-10-25", "Pizzeria Mezzaluna", -3250, "Bar e ristoranti › Ristoranti"),
  t("2026-10-26", "Luce Chiara", -6140, "Bollette e utenze › Luce", `${SDD} · bolletta luce`),
  t("2026-10-28", "Acque Serene", -2960, "Bollette e utenze › Acqua", `${SDD} · bolletta acqua`),
  t("2026-10-28", "Prelievo ATM", -10000, "Prelievo contanti", `Prelievo · ${CITY}`, "banca", { transfer: true }),
  t("2026-10-29", "Gas Borgo", -4230, "Bollette e utenze › Gas", `${SDD} · bolletta gas`),
  t("2026-10-29", "Giornale", -180, "Tempo libero › Hobby", "Contanti", "contanti"),
  t("2026-10-30", "Libreria Pagina 12", -2340, "Tempo libero › Hobby"),
  t("2026-10-31", "Gelato", -500, "Bar e ristoranti › Bar e caffè", "Contanti", "contanti"),
  // ---- novembre 2026 (fino a «oggi»)
  t("2026-11-02", "Immobiliare Girasole", -72000, "Casa › Affitto/Mutuo", `Bonifico · affitto novembre`),
  t("2026-11-03", "Super Marché Verde", -9215, "Spesa alimentare › Supermercato"),
  t("2026-11-04", "Mercato del sabato", -1650, "Spesa alimentare › Negozi e mercato", "Contanti", "contanti"),
  t("2026-11-05", CRYPTIC, -840, null),
  t("2026-11-06", "Palestra Nova", -3900, "Tempo libero › Sport", `${SDD} · abbonamento`),
  t("2026-11-07", "Distributore Stella", -6000, "Trasporti › Carburante"),
  t("2026-11-09", "Trattoria del Molo", -5400, "Bar e ristoranti › Ristoranti"),
  t("2026-11-10", "Farmacia Ponte Nuovo", -1260, "Salute › Farmacia"),
  t("2026-11-11", "RETE UNO 8820", -3500, null),
  t("2026-11-12", "Caffè Tre Archi", -420, "Bar e ristoranti › Bar e caffè"),
  t("2026-11-14", "GAMMA SERVIZI 4471", -1990, null, `${SDD} · addebito`),
  t("2026-11-13", "Parcheggio", -300, "Trasporti › Parcheggi e pedaggi", "Contanti", "contanti"),
  t("2026-11-14", "Super Marché Verde", -5870, "Spesa alimentare › Supermercato"),
  t("2026-11-15", "Pizzeria Mezzaluna", -3600, "Bar e ristoranti › Ristoranti"),
  t("2026-11-17", "Bottega Filo d'Oro", -4990, "Persona › Abbigliamento"),
  t("2026-11-18", "Caffè", -220, "Bar e ristoranti › Bar e caffè", "Contanti", "contanti"),
  t("2026-11-20", "Fibra Lampo", -2790, "Bollette e utenze › Internet e telefono", `${SDD} · fibra`),
  t("2026-11-20", "Marta Demo — rimborso cena", 3000, "Entrate › Rimborsi", "Bonifico a tuo favore"),
  t("2026-11-21", CRYPTIC, -650, null),
  t("2026-11-22", "Zampa Felice", -2430, "Animali › Cibo e accessori"),
  t("2026-11-23", "Studio Demo — stipendio", 192000, "Entrate › Stipendio", "Accredito emolumenti"),
];

/** la spesa in contanti aggiunta dal telefono nella scena 3 */
export const NEW_CASH_TEXT = "12,50 caffè";
export const NEW_CASH: Tx = { id: 999, date: TODAY, account: "contanti", raw: "Caffè", name: "Caffè", sub: "Contanti",
  category: "Bar e ristoranti › Bar e caffè", cents: -1250 };

/** saldi */
export const BANK_AVAILABLE = 234018; // disponibile comunicato dalla banca
export const BANK_BOOKED = 238668;
export const CASH_BALANCE = 8450; // saldo contanti previsto prima della nuova spesa

/** ricorrenze in arrivo entro fine mese (scena 7) */
export const UPCOMING = [
  { date: "2026-11-26", name: "Luce Chiara", state: "confermata", cents: -6420 },
  { date: "2026-11-27", name: "Acque Serene", state: "confermata", cents: -3180 },
  { date: "2026-11-28", name: "Gas Borgo", state: "confermata", cents: -5890 },
];
export const RECURRING = [
  { name: "Immobiliare Girasole", freq: "mensile", category: "Casa › Affitto/Mutuo", last: "2026-11-02", next: "2026-12-01", cents: -72000 },
  { name: "Studio Demo — stipendio", freq: "mensile", category: "Entrate › Stipendio", last: "2026-11-23", next: "2026-12-23", cents: 192000 },
  { name: "Palestra Nova", freq: "mensile", category: "Tempo libero › Sport", last: "2026-11-06", next: "2026-12-06", cents: -3900 },
  { name: "Fibra Lampo", freq: "mensile", category: "Bollette e utenze › Internet e telefono", last: "2026-11-20", next: "2026-12-20", cents: -2790 },
];

/** budget mensili (scena 6): limite in centesimi; «scripted» = barra animata nello spot */
export const BUDGETS = [
  { category: "Spesa alimentare", limit: 40000, spent: 17575 },
  { category: "Bar e ristoranti", limit: 15000, spent: 9000, scripted: true },
  { category: "Trasporti", limit: 14000, spent: 6300 },
  { category: "Tempo libero", limit: 9000, spent: 3900 },
  { category: "Bollette e utenze", limit: 22000, spent: 2790 },
];

/** entrate/uscite dei 10 mesi precedenti a ottobre (gli ultimi due si calcolano dai movimenti) */
export const HISTORY = [
  { month: "2025-12", income: 215000, expense: 171000 },
  { month: "2026-01", income: 192000, expense: 148500 },
  { month: "2026-02", income: 192000, expense: 139200 },
  { month: "2026-03", income: 197000, expense: 152800 },
  { month: "2026-04", income: 192000, expense: 144100 },
  { month: "2026-05", income: 192000, expense: 158900 },
  { month: "2026-06", income: 204000, expense: 149300 },
  { month: "2026-07", income: 192000, expense: 176400 },
  { month: "2026-08", income: 192000, expense: 162700 },
  { month: "2026-09", income: 192000, expense: 143600 },
];

/** avviso di scadenza del consenso (scena 7): stesso testo dell'app */
export const CONSENT_NOTICE = {
  title: `${BANK}: il consenso scade tra 7 giorni`,
  body: `Il consenso ai movimenti di ${BANK} scade tra 7 giorni (01/12/2026). Rinnovalo dal link per non interrompere la sincronizzazione.`,
};

// ------------------------------------------------------------------ calcoli (come fa l'app)

export const monthOf = (d: string) => d.slice(0, 7);
export const parent = (c: string | null) => (c ? c.split(" › ")[0] : "Da categorizzare");

export function totals(month: string, txs: Tx[] = TRANSACTIONS) {
  const rows = txs.filter((x) => monthOf(x.date) === month && !x.transfer);
  const income = rows.filter((x) => x.cents > 0).reduce((s, x) => s + x.cents, 0);
  const expense = -rows.filter((x) => x.cents < 0).reduce((s, x) => s + x.cents, 0);
  return { income, expense, net: income - expense };
}

export function byCategory(month: string, txs: Tx[] = TRANSACTIONS) {
  const m = new Map<string, number>();
  for (const x of txs) {
    if (monthOf(x.date) !== month || x.cents >= 0 || x.transfer) continue;
    m.set(parent(x.category), (m.get(parent(x.category)) ?? 0) - x.cents);
  }
  return [...m.entries()].map(([name, cents]) => ({ name, cents })).sort((a, b) => b.cents - a.cents);
}

export function monthSeries() {
  return [...HISTORY, ...[PREV_MONTH, MONTH].map((m) => ({ month: m, income: totals(m).income, expense: totals(m).expense }))];
}

/** previsione di fine mese: disponibile − ricorrenze in arrivo − spese variabili stimate */
export const DAILY_VARIABLE = 2100;
export const DAYS_LEFT = 6;
export function forecast() {
  const upcoming = UPCOMING.reduce((s, u) => s + u.cents, 0);
  return BANK_AVAILABLE + upcoming - DAILY_VARIABLE * DAYS_LEFT;
}

const MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"];
export const monthLabel = (m: string) => `${MESI[Number(m.slice(5, 7)) - 1]} ${m.slice(2, 4)}`;
export const dateIt = (d: string) => `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}`;
export function eur(cents: number, signed = false): string {
  const v = Math.round(Math.abs(cents));
  const int = Math.floor(v / 100).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const sign = cents < 0 ? "-" : signed && cents > 0 ? "+" : "";
  return `${sign}${int},${(v % 100).toString().padStart(2, "0")} €`;
}
