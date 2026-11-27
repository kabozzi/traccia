-- Registro delle richieste dati alla banca (movimenti, saldi) per stimare la quota PSD2 di accessi
-- senza utente presente (circa 4 al giorno per conto). Nessun dato sensibile: solo l'identificativo
-- del conto presso Enable Banking, l'ora, il tipo e l'esito.

CREATE TABLE bank_requests (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,                       -- UTC, ISO 8601
  account_uid TEXT NOT NULL,
  endpoint    TEXT NOT NULL CHECK (endpoint IN ('transactions','balances')),
  status      TEXT NOT NULL CHECK (status IN ('ok','rate_limited','consent','error')),
  source      TEXT NOT NULL DEFAULT 'auto'         -- auto | manual | history
);
CREATE INDEX idx_bank_requests_uid_at ON bank_requests(account_uid, at);
