"""Nuove categorie «Figli e scuola» e «Animali» (decisione dell'utente, 30/11/2026) e suggerimento per l'AI
(ai_hint: cosa rientra nella categoria; si modifica da categorie.toml)."""
from __future__ import annotations

import sqlite3

NEW = [
    ("Figli e scuola", [("Scuola e materiale", "rette, mense, libri e materiale scolastico, gite"),
                        ("Attività e sport", "corsi, sport, centri estivi dei figli"),
                        ("Abbigliamento e articoli", "vestiti, scarpe, giochi e articoli per bambini")]),
    ("Animali", [("Cibo e accessori", "negozi per animali, mangimi, accessori"),
                 ("Veterinario", "visite e cure veterinarie, farmaci per animali")]),
]


def _slug(text: str) -> str:
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE categories ADD COLUMN ai_hint TEXT")
    order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM categories WHERE parent_id IS NULL AND is_system=0").fetchone()[0]
    for parent, children in NEW:
        ps = _slug(parent)
        row = conn.execute("SELECT id FROM categories WHERE slug=? OR (parent_id IS NULL AND name=?)", (ps, parent)).fetchone()
        if row:
            pid = row[0]
        else:
            order += 10
            pid = conn.execute("INSERT INTO categories(name, kind, slug, sort_order) VALUES (?, 'expense', ?, ?)",
                               (parent, ps, order)).lastrowid
        for i, (child, hint) in enumerate(children, start=1):
            if not conn.execute("SELECT 1 FROM categories WHERE parent_id=? AND name=?", (pid, child)).fetchone():
                conn.execute("INSERT INTO categories(parent_id, name, kind, slug, sort_order, ai_hint) VALUES (?,?, 'expense', ?,?,?)",
                             (pid, child, f"{ps}/{_slug(child)}", i, hint))
