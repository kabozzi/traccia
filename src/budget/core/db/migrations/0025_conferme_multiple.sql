-- Conferme multiple dalla pagina «Da rivedere»: lo stato precedente di regole e movimenti, per poterle annullare
-- entro qualche minuto (solo dati locali: nessuna chiamata AI).
CREATE TABLE bulk_confirms (
  id           INTEGER PRIMARY KEY,
  created_at   REAL NOT NULL,          -- secondi (epoch)
  merchants    INTEGER NOT NULL,       -- schede confermate
  movements    INTEGER NOT NULL,       -- movimenti categorizzati
  payload_json TEXT NOT NULL,
  undone_at    REAL
);
