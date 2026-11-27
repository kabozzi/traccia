-- Fase 2: notifiche, inbox contanti, riconciliazioni.

CREATE TABLE notifications (
  id         INTEGER PRIMARY KEY,
  channel    TEXT NOT NULL,
  kind       TEXT NOT NULL,
  dedup_key  TEXT NOT NULL,
  title      TEXT,
  sent_at    TEXT,
  status     TEXT NOT NULL CHECK (status IN ('sent','failed','skipped')),
  error      TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (channel, dedup_key)
);

CREATE TABLE inbox_files (
  id             INTEGER PRIMARY KEY,
  entry_id       TEXT UNIQUE,            -- campo "id" del JSON: rende l'import idempotente
  filename       TEXT NOT NULL,
  sha256         TEXT NOT NULL,
  source         TEXT NOT NULL,          -- icloud_folder | http | web
  status         TEXT NOT NULL CHECK (status IN ('imported','error','duplicate')),
  error          TEXT,
  transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
  reconciliation_id INTEGER,
  received_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE reconciliations (
  id               INTEGER PRIMARY KEY,
  account_id       INTEGER NOT NULL REFERENCES accounts(id),
  at               TEXT NOT NULL,        -- data/ora locale del conteggio
  declared_cents   INTEGER NOT NULL,
  computed_cents   INTEGER NOT NULL,
  diff_cents       INTEGER NOT NULL,     -- dichiarato - calcolato
  adjustment_tx_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
  source           TEXT NOT NULL,
  created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
