-- Controllo dell'uso dell'AI: contatori in più, stato persistente (sospensione dopo un 429) e avvisi senza doppioni.
-- Da qui in poi ai_usage.day è il giorno secondo l'ora del Pacifico (dove Gemini azzera la quota gratuita).
ALTER TABLE ai_usage ADD COLUMN rate_limited INTEGER NOT NULL DEFAULT 0;   -- risposte 429 (quota / limite di richieste)
ALTER TABLE ai_usage ADD COLUMN tokens_in    INTEGER NOT NULL DEFAULT 0;   -- token inviati (usageMetadata.promptTokenCount)
ALTER TABLE ai_usage ADD COLUMN tokens_out   INTEGER NOT NULL DEFAULT 0;   -- token ricevuti (usageMetadata.candidatesTokenCount)

CREATE TABLE ai_state (
  id               INTEGER PRIMARY KEY CHECK (id = 1),   -- una sola riga
  suspended_until  TEXT,                                 -- UTC; l'AI non parte prima di questo momento
  suspended_reason TEXT,
  last_call_at     TEXT,                                 -- UTC; per la pausa minima tra due richieste
  last_error_at    TEXT,
  last_error       TEXT,
  last_429_at      TEXT,
  last_429         TEXT
);
INSERT INTO ai_state(id) VALUES (1);

CREATE TABLE ai_alerts (
  day        TEXT NOT NULL,                              -- giorno della quota (ora del Pacifico)
  kind       TEXT NOT NULL,                              -- quota80 | rate_limited
  created_at TEXT NOT NULL,
  sent_at    TEXT,
  PRIMARY KEY (day, kind)                                -- al massimo un avviso al giorno per tipo
);
