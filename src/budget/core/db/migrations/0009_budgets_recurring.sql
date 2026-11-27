-- Fase 5: budget mensili per categoria e spese/entrate ricorrenti.

CREATE TABLE budgets (
  id           INTEGER PRIMARY KEY,
  category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  account_id   INTEGER NOT NULL DEFAULT 0,   -- 0 = tutti i conti (niente NULL: deve funzionare il vincolo UNIQUE)
  valid_from   TEXT NOT NULL,          -- AAAA-MM: vale da questo mese finché non c'è un valore più recente
  amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),          -- 0 = budget rimosso da quel mese
  created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (category_id, account_id, valid_from)
);

CREATE TABLE recurring (
  id                    INTEGER PRIMARY KEY,
  account_id            INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  match_field           TEXT NOT NULL CHECK (match_field IN ('merchant','counterparty','description_clean')),
  match_value           TEXT NOT NULL,
  amount_key_cents      INTEGER NOT NULL DEFAULT 0,  -- se diverso da 0, distingue ricorrenze con importi diversi (es. più abbonamenti PayPal)
  name                  TEXT NOT NULL,
  direction             TEXT NOT NULL CHECK (direction IN ('in','out')),
  category_id           INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  cadence               TEXT NOT NULL CHECK (cadence IN ('weekly','monthly','bimonthly','quarterly','yearly')),
  interval_days         INTEGER NOT NULL,
  expected_amount_cents INTEGER NOT NULL,   -- con segno
  tolerance_cents       INTEGER NOT NULL DEFAULT 0,
  occurrences           INTEGER NOT NULL DEFAULT 0,
  first_date            TEXT,
  last_date             TEXT,
  next_due              TEXT,
  status                TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','confirmed','ignored')),
  created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (account_id, match_field, match_value, amount_key_cents)
);
