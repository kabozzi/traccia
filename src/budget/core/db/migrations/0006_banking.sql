-- Fase 3: collegamento bancario (Enable Banking), consenso, storico, buchi di copertura.
-- L'ID di sessione (un riferimento segreto) NON sta nel DB ma in secrets/.

CREATE TABLE bank_connections (
  id                   INTEGER PRIMARY KEY,
  provider             TEXT NOT NULL DEFAULT 'enablebanking',
  aspsp_name           TEXT NOT NULL,
  aspsp_country        TEXT NOT NULL,
  session_ref          TEXT,              -- solo forma mascherata dell'ID di sessione
  status               TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending','active','expired','revoked','error')),
  valid_until          TEXT,              -- scadenza del consenso (ISO)
  authorized_at        TEXT,
  last_success_sync_at TEXT,
  last_synced_date     TEXT,              -- ultima data contabile coperta dalla sincronizzazione
  last_error           TEXT,
  history_status       TEXT NOT NULL DEFAULT 'not_started'
                       CHECK (history_status IN ('not_started','ready','in_progress','done','failed','skipped')),
  history_from         TEXT,
  history_to           TEXT,
  history_done_at      TEXT,
  history_cursor       TEXT,              -- per riprendere uno storico interrotto (continuation key)
  created_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE bank_connection_accounts (
  connection_id        INTEGER NOT NULL REFERENCES bank_connections(id) ON DELETE CASCADE,
  account_id           INTEGER NOT NULL REFERENCES accounts(id),
  provider_account_uid TEXT NOT NULL,
  PRIMARY KEY (connection_id, account_id)
);

CREATE TABLE bank_auth_requests (
  id            INTEGER PRIMARY KEY,
  state         TEXT NOT NULL UNIQUE,     -- parametro anti-falsificazione del ritorno dalla banca
  purpose       TEXT NOT NULL CHECK (purpose IN ('link','renew')),
  aspsp_name    TEXT NOT NULL,
  aspsp_country TEXT NOT NULL,
  valid_until   TEXT NOT NULL,
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  used_at       TEXT,
  result        TEXT
);

CREATE TABLE sync_runs (
  id            INTEGER PRIMARY KEY,
  connection_id INTEGER REFERENCES bank_connections(id) ON DELETE SET NULL,
  account_id    INTEGER REFERENCES accounts(id),
  kind          TEXT NOT NULL CHECK (kind IN ('daily','catchup','history','manual')),
  date_from     TEXT,
  date_to       TEXT,
  status        TEXT NOT NULL CHECK (status IN ('running','ok','error')),
  tx_new        INTEGER NOT NULL DEFAULT 0,
  tx_dup        INTEGER NOT NULL DEFAULT 0,
  tx_linked     INTEGER NOT NULL DEFAULT 0,  -- già importati da file e collegati all'ID banca
  pages         INTEGER NOT NULL DEFAULT 0,
  error         TEXT,
  started_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  finished_at   TEXT
);

CREATE TABLE coverage_gaps (
  id          INTEGER PRIMARY KEY,
  account_id  INTEGER NOT NULL REFERENCES accounts(id),
  gap_from    TEXT NOT NULL,
  gap_to      TEXT NOT NULL,
  reason      TEXT NOT NULL,
  resolved_at TEXT,
  resolved_by TEXT,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
