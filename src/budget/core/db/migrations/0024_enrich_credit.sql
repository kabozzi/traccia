-- Accrediti ricevuti sul servizio (es. un rimborso arrivato su PayPal) collegati al bonifico con cui i soldi sono
-- arrivati sul conto. Colonna separata da matched_tx_id: lo stesso bonifico può avere già abbinato il prelievo
-- dal saldo del servizio.
ALTER TABLE enrichments ADD COLUMN credit_tx_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL;
