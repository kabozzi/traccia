-- Più conti per collegamento: si sincronizzano solo quelli abilitati.
ALTER TABLE bank_connection_accounts ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE bank_connection_accounts ADD COLUMN label TEXT;
