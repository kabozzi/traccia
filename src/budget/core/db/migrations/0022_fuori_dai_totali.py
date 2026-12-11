"""Categorie «fuori dai totali» (decisione dell'utente, 11/12/2026): partite di giro che non devono contare in
entrate, uscite, budget, previsione e statistiche, ma restano nel saldo del conto.
Aggiunge il segno alle categorie e crea «Rappresentante di classe» con due sottocategorie, senza suggerimento per
l'AI (la sceglie solo l'utente). Non tocca categorie, regole o movimenti esistenti."""
from __future__ import annotations

import sqlite3

NAME, SLUG = "Rappresentante di classe", "rappresentante-di-classe"
CHILDREN = [("Pagamenti per la classe", "pagamenti-per-la-classe"), ("Quote dai genitori", "quote-dai-genitori")]


def upgrade(conn: sqlite3.Connection) -> None:
    if not any(r[1] == "off_totals" for r in conn.execute("PRAGMA table_info(categories)")):
        conn.execute("ALTER TABLE categories ADD COLUMN off_totals INTEGER NOT NULL DEFAULT 0")
    row = conn.execute("SELECT id FROM categories WHERE slug=? OR (parent_id IS NULL AND name=?)", (SLUG, NAME)).fetchone()
    if row:
        pid = row[0]
        conn.execute("UPDATE categories SET off_totals=1 WHERE id=?", (pid,))
    else:
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM categories"
                             " WHERE parent_id IS NULL AND is_system=0").fetchone()[0]
        pid = conn.execute("INSERT INTO categories(name, kind, slug, sort_order, off_totals) VALUES (?, 'expense', ?, ?, 1)",
                           (NAME, SLUG, order + 10)).lastrowid
    for i, (child, cslug) in enumerate(CHILDREN, start=1):
        if not conn.execute("SELECT 1 FROM categories WHERE parent_id=? AND name=?", (pid, child)).fetchone():
            conn.execute("INSERT INTO categories(parent_id, name, kind, slug, sort_order, off_totals)"
                         " VALUES (?,?, 'expense', ?,?, 1)", (pid, child, f"{SLUG}/{cslug}", i))
