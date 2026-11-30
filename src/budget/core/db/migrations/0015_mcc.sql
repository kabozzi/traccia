-- Codice merceologico dell'esercente (ISO 18245) inviato dalla banca per i pagamenti con carta, se presente.
ALTER TABLE transactions ADD COLUMN mcc TEXT;
