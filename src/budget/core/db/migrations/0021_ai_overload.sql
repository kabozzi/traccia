-- Pausa dell'AI dopo un sovraccarico del fornitore (HTTP 503): tipo della sospensione in corso e contatore del giorno.
ALTER TABLE ai_state ADD COLUMN suspended_kind  TEXT;                         -- quota (429) | overload (503, 60 minuti) | overload_stop (3 pause nel giorno)
ALTER TABLE ai_state ADD COLUMN overload_day    TEXT;                         -- giorno della quota (ora del Pacifico) a cui si riferisce il contatore
ALTER TABLE ai_state ADD COLUMN overload_pauses INTEGER NOT NULL DEFAULT 0;   -- pause per 503 fatte in quel giorno
