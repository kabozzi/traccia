-- Fase 1: conti, movimenti, import, categorie, regole, coda "Da rivedere".
-- Importi in centesimi interi con segno (negativo = uscita). Date ISO.

CREATE TABLE accounts (
  id                    INTEGER PRIMARY KEY,
  name                  TEXT NOT NULL UNIQUE,
  kind                  TEXT NOT NULL CHECK (kind IN ('bank','cash','card','other')),
  currency              TEXT NOT NULL DEFAULT 'EUR',
  iban_masked           TEXT,
  iban_hash             TEXT,
  number_masked         TEXT,
  provider              TEXT NOT NULL DEFAULT 'manual',
  external_uid          TEXT,
  opening_balance_cents INTEGER NOT NULL DEFAULT 0,
  opening_date          TEXT,
  is_active             INTEGER NOT NULL DEFAULT 1,
  sort_order            INTEGER NOT NULL DEFAULT 0,
  created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE import_batches (
  id              INTEGER PRIMARY KEY,
  source          TEXT NOT NULL,
  account_id      INTEGER REFERENCES accounts(id),
  filename        TEXT,
  file_sha256     TEXT,
  rows_total      INTEGER NOT NULL DEFAULT 0,
  rows_new        INTEGER NOT NULL DEFAULT 0,
  rows_duplicate  INTEGER NOT NULL DEFAULT 0,
  rows_error      INTEGER NOT NULL DEFAULT 0,
  period_from     TEXT,
  period_to       TEXT,
  notes           TEXT,
  started_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  finished_at     TEXT
);
CREATE INDEX ix_import_batches_sha ON import_batches(file_sha256);

CREATE TABLE balances (
  id              INTEGER PRIMARY KEY,
  account_id      INTEGER NOT NULL REFERENCES accounts(id),
  as_of           TEXT NOT NULL,
  amount_cents    INTEGER NOT NULL,
  balance_type    TEXT NOT NULL CHECK (balance_type IN ('booked','available','computed')),
  source          TEXT NOT NULL,
  import_batch_id INTEGER REFERENCES import_batches(id),
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (account_id, as_of, balance_type, source)
);

CREATE TABLE categories (
  id          INTEGER PRIMARY KEY,
  parent_id   INTEGER REFERENCES categories(id) ON DELETE RESTRICT,
  name        TEXT NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('expense','income','system')),
  slug        TEXT UNIQUE,
  color       TEXT,
  sort_order  INTEGER NOT NULL DEFAULT 0,
  is_active   INTEGER NOT NULL DEFAULT 1,
  is_system   INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE UNIQUE INDEX ux_categories_name ON categories(COALESCE(parent_id, 0), name);

CREATE TABLE rules (
  id                      INTEGER PRIMARY KEY,
  name                    TEXT,
  priority                INTEGER NOT NULL DEFAULT 100,   -- più basso = valutata prima
  enabled                 INTEGER NOT NULL DEFAULT 1,
  field                   TEXT NOT NULL CHECK (field IN ('description','merchant','counterparty','bank_category')),
  match_type              TEXT NOT NULL CHECK (match_type IN ('contains','equals','starts_with','regex')),
  pattern                 TEXT NOT NULL,
  direction               TEXT NOT NULL DEFAULT 'any' CHECK (direction IN ('in','out','any')),
  amount_min_cents        INTEGER,   -- su valore assoluto
  amount_max_cents        INTEGER,
  account_id              INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
  set_category_id         INTEGER REFERENCES categories(id) ON DELETE CASCADE,
  transfer_to_account_id  INTEGER REFERENCES accounts(id),
  set_merchant            TEXT,
  origin                  TEXT NOT NULL DEFAULT 'user' CHECK (origin IN ('seed','learned','user')),
  created_from_tx_id      INTEGER,
  hit_count               INTEGER NOT NULL DEFAULT 0,
  last_hit_at             TEXT,
  created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE merchant_patterns (
  id            INTEGER PRIMARY KEY,
  pattern       TEXT NOT NULL,
  match_type    TEXT NOT NULL DEFAULT 'contains' CHECK (match_type IN ('contains','equals','starts_with','regex')),
  merchant_name TEXT NOT NULL,
  priority      INTEGER NOT NULL DEFAULT 100,
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE transactions (
  id                INTEGER PRIMARY KEY,
  account_id        INTEGER NOT NULL REFERENCES accounts(id),
  booking_date      TEXT NOT NULL,
  value_date        TEXT,
  operation_at      TEXT,             -- data/ora dell'operazione (es. POS) se nota
  amount_cents      INTEGER NOT NULL,
  currency          TEXT NOT NULL DEFAULT 'EUR',
  bank_category     TEXT,             -- "causale" della banca
  description_raw   TEXT NOT NULL DEFAULT '',   -- già con IBAN/carte mascherati
  description_clean TEXT,
  merchant          TEXT,
  counterparty      TEXT,
  location          TEXT,
  external_id       TEXT,
  line_key          TEXT NOT NULL,    -- chiave della riga bancaria originale
  dedup_key         TEXT NOT NULL,    -- = line_key, o line_key#n per le righe divise
  kind              TEXT NOT NULL DEFAULT 'expense' CHECK (kind IN ('expense','income','transfer','adjustment')),
  transfer_group    TEXT,
  category_id       INTEGER REFERENCES categories(id),
  category_source   TEXT NOT NULL DEFAULT 'none' CHECK (category_source IN ('none','rule','user','llm','system')),
  rule_id           INTEGER REFERENCES rules(id) ON DELETE SET NULL,
  status            TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked','pending')),
  needs_review      INTEGER NOT NULL DEFAULT 0,
  note              TEXT,
  source            TEXT NOT NULL,
  import_batch_id   INTEGER REFERENCES import_batches(id),
  created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (account_id, dedup_key)
);
CREATE INDEX ix_tx_account_date ON transactions(account_id, booking_date);
CREATE INDEX ix_tx_line_key     ON transactions(account_id, line_key);
CREATE INDEX ix_tx_category     ON transactions(category_id);
CREATE INDEX ix_tx_merchant     ON transactions(merchant);
CREATE INDEX ix_tx_group        ON transactions(transfer_group);

CREATE TABLE review_queue (
  id           INTEGER PRIMARY KEY,
  item_type    TEXT NOT NULL,      -- tx_category, rule_proposal, ...
  ref_id       INTEGER,
  reason       TEXT,
  payload_json TEXT,
  created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  resolved_at  TEXT,
  resolution   TEXT
);
CREATE UNIQUE INDEX ux_review_open ON review_queue(item_type, ref_id) WHERE resolved_at IS NULL;

CREATE TABLE audit_log (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  entity      TEXT NOT NULL,
  entity_id   INTEGER,
  action      TEXT NOT NULL,
  before_json TEXT,
  after_json  TEXT
);

CREATE TABLE job_runs (
  job_name        TEXT PRIMARY KEY,
  last_attempt_at TEXT,
  last_success_at TEXT,
  last_status     TEXT,
  last_error      TEXT
);

CREATE TABLE app_state (
  key        TEXT PRIMARY KEY,
  value      TEXT,
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
