"""Giroconti in uscita verso il conto cointestato: spesa (decisione dell'utente, 2026-11-27)."""
from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    casa = conn.execute("SELECT id FROM categories WHERE slug='casa'").fetchone()[0]
    cur = conn.execute(
        "INSERT INTO categories(parent_id, name, kind, slug, sort_order) VALUES (?,?,?,?,?)",
        (casa, "Conto cointestato", "expense", "casa/conto-cointestato", 5),
    )
    conn.execute(
        "INSERT INTO rules(name, priority, field, match_type, pattern, direction, set_category_id, origin)"
        " VALUES ('Giroconto verso conto cointestato', 50, 'bank_category', 'equals', 'Giroconto', 'out', ?, 'seed')",
        (cur.lastrowid,),
    )
