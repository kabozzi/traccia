-- Carta di credito come conto a sé: le sue spese vengono addebitate in un'unica volta su un conto bancario.
-- settles_to_account_id: conto su cui arriva l'addebito mensile; settle_day: giorno del mese dell'addebito.
ALTER TABLE accounts ADD COLUMN settles_to_account_id INTEGER REFERENCES accounts(id);
ALTER TABLE accounts ADD COLUMN settle_day INTEGER CHECK (settle_day BETWEEN 1 AND 31);
