"""Regole per le parole tipiche delle spese in contanti ("12,50 caffè", "40 benzina")."""
from __future__ import annotations

import sqlite3

CASH_RULES = [
    ("bar-e-ristoranti/bar-e-caffe", r"\b(caff[eè]|cappuccino|brioche|cornetto|aperitivo|spritz|colazione)\b", "out"),
    ("bar-e-ristoranti/ristoranti", r"\b(pranzo|cena|pizza|ristorante|trattoria|kebab|sushi)\b", "out"),
    ("trasporti/carburante", r"\b(benzina|gasolio|diesel|carburante|metano|gpl)\b", "out"),
    ("trasporti/parcheggi-e-pedaggi", r"\b(parcheggio|parchimetro|pedaggio)\b", "out"),
    ("trasporti/treni-bus-taxi", r"\b(treno|biglietto bus|autobus|taxi)\b", "out"),
    ("spesa-alimentare/supermercato", r"\b(spesa|supermercato)\b", "out"),
    ("spesa-alimentare/negozi-e-mercato", r"\b(mercato|panetteria|pane|frutta|verdura|macelleria|pescheria)\b", "out"),
    ("salute/farmacia", r"\b(farmacia|medicine)\b", "out"),
    ("persona/cura-personale", r"\b(parrucchiere|barbiere)\b", "out"),
    ("acquisti/regali", r"\b(regalo)\b", "out"),
    ("entrate/rimborsi", r"\b(rimborso|restituzione)\b", "in"),
    ("entrate/regali-ricevuti", r"\b(regalo|mancia)\b", "in"),
]


def upgrade(conn: sqlite3.Connection) -> None:
    cash = conn.execute("SELECT id FROM accounts WHERE kind='cash' ORDER BY id LIMIT 1").fetchone()[0]
    for slug, pattern, direction in CASH_RULES:
        cat = conn.execute("SELECT id, name FROM categories WHERE slug=?", (slug,)).fetchone()
        conn.execute(
            "INSERT INTO rules(name, priority, field, match_type, pattern, direction, account_id, set_category_id, origin)"
            " VALUES (?, 400, 'merchant', 'regex', ?, ?, ?, ?, 'seed')",
            (f"Contanti: {cat['name']}", pattern, direction, cash, cat["id"]),
        )
