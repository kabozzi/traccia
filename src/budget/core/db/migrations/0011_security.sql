-- Sicurezza dell'accesso: password e 2FA nel database, sessioni sul server, registro dei tentativi.

CREATE TABLE auth_state (
  key        TEXT PRIMARY KEY,      -- password_hash, totp_secret_enc, totp_confirmed_at, totp_last_counter, password_changed_at
  value      TEXT,
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE recovery_codes (
  id         INTEGER PRIMARY KEY,
  code_hash  TEXT NOT NULL UNIQUE,  -- SHA-256 del codice (i codici sono casuali e lunghi)
  used_at    TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE auth_sessions (
  id           INTEGER PRIMARY KEY,
  token_hash   TEXT NOT NULL UNIQUE,  -- SHA-256 del codice nel cookie
  stage        TEXT NOT NULL CHECK (stage IN ('password_ok','enrolling','active')),
  remember     INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  expires_at   TEXT NOT NULL,
  ip           TEXT,
  country      TEXT,
  user_agent   TEXT,
  revoked_at   TEXT
);
CREATE INDEX ix_auth_sessions_active ON auth_sessions(revoked_at, expires_at);

CREATE TABLE login_attempts (
  id         INTEGER PRIMARY KEY,
  at         TEXT NOT NULL,
  ip         TEXT,
  country    TEXT,
  user_agent TEXT,
  stage      TEXT NOT NULL,           -- password | totp | recovery | geo
  ok         INTEGER NOT NULL,
  reason     TEXT
);
CREATE INDEX ix_login_attempts_at ON login_attempts(at);
CREATE INDEX ix_login_attempts_ip ON login_attempts(ip, at);
