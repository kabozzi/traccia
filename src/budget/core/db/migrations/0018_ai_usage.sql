-- Uso giornaliero dell'AI per la categorizzazione degli esercenti (tetti in config.toml [ai]).
CREATE TABLE ai_usage (
  day       TEXT PRIMARY KEY,              -- giorno (ora italiana), AAAA-MM-GG
  calls     INTEGER NOT NULL DEFAULT 0,    -- richieste al modello
  searches  INTEGER NOT NULL DEFAULT 0,    -- ricerche Google fatte dal modello (grounding)
  errors    INTEGER NOT NULL DEFAULT 0,
  keys_done INTEGER NOT NULL DEFAULT 0     -- esercenti con una proposta salvata
);
