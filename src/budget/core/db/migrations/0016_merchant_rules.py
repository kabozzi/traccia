"""Chiave esercente sui movimenti e regole per esercente (merchant_rules).

merchant_rules: una riga per chiave esercente → nome del negozio, attività, categoria, fonte
(manuale | ai | mcc), confidenza, stato (confermata | da_rivedere). Le scelte manuali non vengono mai
sovrascritte dall'AI. Le rinomine già fatte con il riquadro «Negozio» diventano regole manuali.
"""
from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    from budget.core.categorize.merchant_key import key_for_tx, normalize_key

    conn.execute("ALTER TABLE transactions ADD COLUMN merchant_key TEXT")
    conn.execute("ALTER TABLE transactions ADD COLUMN op_kind TEXT")
    conn.execute("CREATE INDEX idx_tx_merchant_key ON transactions(merchant_key)")
    conn.execute("""
        CREATE TABLE merchant_rules (
          id             INTEGER PRIMARY KEY,
          merchant_key   TEXT NOT NULL UNIQUE,
          brand          TEXT,                 -- nome del negozio
          activity       TEXT,                 -- cosa fa davvero
          category_id    INTEGER REFERENCES categories(id) ON DELETE SET NULL,
          source         TEXT NOT NULL CHECK (source IN ('manuale','ai','mcc')),
          status         TEXT NOT NULL DEFAULT 'confermata' CHECK (status IN ('confermata','da_rivedere')),
          confidence     REAL,
          reason         TEXT,                 -- motivazione (AI) o nota
          sources_json   TEXT,                 -- link alle fonti (AI)
          ai_category    TEXT,                 -- categoria proposta dall'AI così com'era (anche se non valida)
          grounded       INTEGER NOT NULL DEFAULT 0,   -- 1 = proposta con ricerca web
          created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
          updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""")

    enriched = {r[0]: r[1] for r in conn.execute(
        "SELECT matched_tx_id, merchant FROM enrichments WHERE matched_tx_id IS NOT NULL")}
    rows = conn.execute("SELECT id, source, kind, bank_category, description_raw, description_clean, amount_cents"
                        " FROM transactions").fetchall()
    for r in rows:
        info = key_for_tx(dict(r), enriched.get(r[0]))
        conn.execute("UPDATE transactions SET merchant_key=?, op_kind=? WHERE id=?", (info.key, info.kind, r[0]))

    # rinomine fatte con il riquadro «Negozio» (merchant_patterns «uguale», priorità 50) → regole manuali
    for p in conn.execute("SELECT pattern, merchant_name FROM merchant_patterns WHERE match_type='equals'"
                          " AND priority=50 ORDER BY id").fetchall():
        key = normalize_key(p[0])
        if not key:
            continue
        cat = conn.execute("SELECT set_category_id FROM rules WHERE field='merchant' AND match_type='equals'"
                           " AND lower(pattern)=lower(?) AND origin='learned' ORDER BY id DESC LIMIT 1", (p[1],)).fetchone()
        conn.execute("INSERT INTO merchant_rules(merchant_key, brand, category_id, source, reason) VALUES (?,?,?, 'manuale',"
                     " 'nome dato dal riquadro Negozio') ON CONFLICT(merchant_key) DO UPDATE SET brand=excluded.brand,"
                     " category_id=COALESCE(excluded.category_id, merchant_rules.category_id)",
                     (key, p[1], cat[0] if cat else None))
