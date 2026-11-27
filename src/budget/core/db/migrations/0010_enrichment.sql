-- Collegamenti "di arricchimento" (es. PayPal): non sono conti con un saldo, servono a dare il nome
-- vero agli addebiti generici sul conto bancario (es. "PayPal" -> "Spotify").

ALTER TABLE bank_connections ADD COLUMN mode TEXT NOT NULL DEFAULT 'account'
  CHECK (mode IN ('account','enrich'));

CREATE TABLE enrichments (
  id             INTEGER PRIMARY KEY,
  connection_id  INTEGER REFERENCES bank_connections(id) ON DELETE SET NULL,
  provider       TEXT NOT NULL,                -- es. PayPal
  external_key   TEXT NOT NULL UNIQUE,         -- hash dell'ID fornito dal servizio
  booking_date   TEXT NOT NULL,
  amount_cents   INTEGER NOT NULL,             -- con segno, come nel servizio
  merchant       TEXT,                          -- nome vero dell'esercente
  description    TEXT,
  matched_tx_id  INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
  matched_at     TEXT,
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_enrich_match ON enrichments(provider, amount_cents, booking_date);
CREATE UNIQUE INDEX ux_enrich_tx ON enrichments(matched_tx_id) WHERE matched_tx_id IS NOT NULL;
