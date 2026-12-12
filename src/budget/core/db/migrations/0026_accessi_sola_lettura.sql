-- API in sola lettura per strumenti esterni: chiavi (solo l'impronta), registro degli accessi, indirizzi già visti.
CREATE TABLE ro_keys (
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL,
  level        TEXT NOT NULL DEFAULT 'statistiche' CHECK (level IN ('statistiche','movimenti')),
  token_hash   TEXT NOT NULL UNIQUE,      -- SHA-256 della chiave: la chiave in chiaro non viene mai salvata
  hint         TEXT NOT NULL,             -- ultime 4 lettere, per riconoscerla nell'elenco
  created_at   REAL NOT NULL,             -- secondi (epoch)
  expires_at   REAL NOT NULL,
  revoked_at   REAL,
  last_used_at REAL,
  requests     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE ro_access_log (
  id       INTEGER PRIMARY KEY,
  key_id   INTEGER REFERENCES ro_keys(id) ON DELETE SET NULL,   -- NULL = chiave sconosciuta
  at       REAL NOT NULL,
  endpoint TEXT NOT NULL,                 -- solo il percorso, mai i parametri
  status   INTEGER NOT NULL,
  ip       TEXT
);
CREATE INDEX ix_ro_log_key_at ON ro_access_log(key_id, at);
CREATE INDEX ix_ro_log_at ON ro_access_log(at);
CREATE TABLE ro_key_ips (
  key_id     INTEGER NOT NULL REFERENCES ro_keys(id) ON DELETE CASCADE,
  ip         TEXT NOT NULL,
  first_seen REAL NOT NULL,
  PRIMARY KEY (key_id, ip)
);
