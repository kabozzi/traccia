"""Categoria di entrata «Trasferimenti di famiglia › Da Anna» (decisione dell'utente, 12/12/2026): i versamenti sul
conto di famiglia fatti da un conto che l'app non segue sono entrate vere. Nessun suggerimento per l'AI (le categorie
di entrata non le vede comunque). La regola che li riconosce dall'ordinante NON sta qui: contiene un nome di persona
e si crea sul server. Non tocca categorie, regole o movimenti esistenti."""
from __future__ import annotations

import sqlite3

NAME, SLUG = "Trasferimenti di famiglia", "trasferimenti-di-famiglia"
CHILDREN = [("Da Anna", "da-anna")]


def upgrade(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT id FROM categories WHERE slug=? OR (parent_id IS NULL AND name=?)", (SLUG, NAME)).fetchone()
    if row:
        pid = row[0]
    else:
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM categories"
                             " WHERE parent_id IS NULL AND is_system=0").fetchone()[0]
        pid = conn.execute("INSERT INTO categories(name, kind, slug, sort_order) VALUES (?, 'income', ?, ?)",
                           (NAME, SLUG, order + 10)).lastrowid
    for i, (child, cslug) in enumerate(CHILDREN, start=1):
        if not conn.execute("SELECT 1 FROM categories WHERE parent_id=? AND name=?", (pid, child)).fetchone():
            conn.execute("INSERT INTO categories(parent_id, name, kind, slug, sort_order) VALUES (?,?, 'income', ?,?)",
                         (pid, child, f"{SLUG}/{cslug}", i))
