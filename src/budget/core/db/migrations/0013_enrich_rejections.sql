-- Abbinamenti PayPal (o altro servizio) rifiutati dall'utente: non vengono più riproposti.
CREATE TABLE enrichment_rejections (
  enrichment_id INTEGER NOT NULL REFERENCES enrichments(id) ON DELETE CASCADE,
  tx_id         INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  PRIMARY KEY (enrichment_id, tx_id)
);
