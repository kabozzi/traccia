-- Chiavi dell'API in sola lettura: «consenti dall'estero» (spento di default). Solo le chiavi con l'interruttore
-- acceso passano il blocco geografico, e solo sul percorso /api/ro/v1.
ALTER TABLE ro_keys ADD COLUMN allow_abroad INTEGER NOT NULL DEFAULT 0;
