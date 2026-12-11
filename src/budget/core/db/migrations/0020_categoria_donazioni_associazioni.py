"""Nuova categoria di spesa «Donazioni e associazioni» (decisione dell'utente, 11/12/2026), con il suggerimento
per l'AI (ai_hint). Non tocca categorie, regole o movimenti esistenti; se la categoria c'è già, non la duplica."""
from __future__ import annotations

import re
import sqlite3
import unicodedata

NEW = [
    ("Donazioni e associazioni", [
        ("Associazioni e volontariato",
         "quote associative, tesseramenti e contributi ad associazioni, gruppi di volontariato, pro loco, parrocchie, "
         "comitati ed enti senza scopo di lucro, comprese le loro feste e sagre quando non è chiaro cosa si è comprato"),
        ("Donazioni",
         "donazioni e offerte a enti benefici, ONLUS, ricerca, raccolte fondi, chiese; non acquisti di beni o servizi"),
    ]),
]


def _slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def upgrade(conn: sqlite3.Connection) -> None:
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
