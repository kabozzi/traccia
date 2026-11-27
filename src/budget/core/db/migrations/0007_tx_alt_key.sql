-- Collega lo stesso movimento arrivato da fonti diverse (export MPS e API bancaria):
-- external_id = ID della banca; alt_key = chiave del file che corrisponde a una riga arrivata dall'API.
ALTER TABLE transactions ADD COLUMN alt_key TEXT;
CREATE INDEX ix_tx_alt_key ON transactions(account_id, alt_key);
CREATE INDEX ix_tx_external ON transactions(account_id, external_id);
