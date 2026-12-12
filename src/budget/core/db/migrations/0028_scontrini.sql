-- Spese in contanti registrate da uno scontrino. Si salvano solo i dati utili (esercente, partita IVA, metodo di
-- pagamento rilevato): MAI la foto né il testo dello scontrino.
CREATE TABLE receipts (
  tx_id       INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
  merchant    TEXT,
  vat         TEXT,                 -- partita IVA dell'esercente (11 cifre)
  city        TEXT,
  paid_with   TEXT NOT NULL CHECK (paid_with IN ('contanti','misto','sconosciuto')),
  occurred_at TEXT,                 -- data e ora del documento commerciale
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
-- Categoria confermata per una partita IVA: la chiave più affidabile per riconoscere il negozio la volta dopo.
CREATE TABLE receipt_vat_rules (
  vat         TEXT PRIMARY KEY,
  name        TEXT,
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
