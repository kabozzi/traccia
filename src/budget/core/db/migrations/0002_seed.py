"""Dati iniziali: conti MPS e Contanti, categorie approvate, regole di base."""
from __future__ import annotations

import re
import sqlite3
import unicodedata

CATEGORIES: list[tuple[str, str, list[str]]] = [
    ("income", "Entrate", ["Stipendio", "Rimborsi", "Regali ricevuti", "Interessi", "Altre entrate"]),
    ("expense", "Casa", ["Affitto/Mutuo", "Condominio", "Manutenzione", "Arredamento"]),
    ("expense", "Bollette e utenze", ["Luce", "Gas", "Acqua", "Internet e telefono", "Rifiuti (TARI)"]),
    ("expense", "Spesa alimentare", ["Supermercato", "Negozi e mercato"]),
    ("expense", "Bar e ristoranti", ["Bar e caffè", "Ristoranti", "Asporto/delivery"]),
    ("expense", "Trasporti", ["Carburante", "Manutenzione auto", "Assicurazione auto", "Bollo",
                              "Parcheggi e pedaggi", "Treni, bus, taxi"]),
    ("expense", "Salute", ["Farmacia", "Visite e analisi"]),
    ("expense", "Persona", ["Abbigliamento", "Cura personale"]),
    ("expense", "Tempo libero", ["Abbonamenti digitali", "Sport", "Hobby", "Viaggi", "Eventi"]),
    ("expense", "Acquisti", ["Elettronica", "Online", "Regali"]),
    ("expense", "Finanza", ["Commissioni bancarie", "Tasse e imposte", "Assicurazioni",
                            "Rate e prestiti", "Saldo carta di credito"]),
    ("expense", "Istruzione", ["Corsi", "Libri"]),
]

SYSTEM = [
    ("trasferimento", "Trasferimento tra conti"),
    ("prelievo-contanti", "Prelievo contanti"),
    ("contanti-non-tracciati", "Contanti non tracciati"),
    ("rettifica", "Rettifica"),
    ("da-categorizzare", "Da categorizzare"),
]

# (slug categoria, campo, tipo, pattern, direzione)
SEED_RULES = [
    ("entrate/stipendio", "bank_category", "contains", "Accredito Emolumenti", "in"),
    ("finanza/saldo-carta-di-credito", "bank_category", "equals", "Addebito Carta Monte dei Paschi", "out"),
    ("spesa-alimentare/supermercato", "merchant", "regex",
     r"\b(esselunga|conad|coop|lidl|aldi|eurospin|despar|interspar|carrefour|famila|pam|penny|todis|tigros|"
     r"iper|ali'?|alì|naturasi|md)\b", "out"),
    ("salute/farmacia", "merchant", "regex", r"\b(farmacia|parafarmacia)\b", "out"),
    ("trasporti/carburante", "merchant", "regex",
     r"\b(eni|enilive|q8|tamoil|esso|agip|ip\s+station|api|kerotris|carburanti|distributore)\b", "out"),
    ("trasporti/parcheggi-e-pedaggi", "merchant", "regex", r"\b(parcheggio|parking|telepass|autostrad\w*|pedaggio)\b", "out"),
    ("trasporti/treni-bus-taxi", "merchant", "regex", r"\b(trenitalia|italo|busitalia|flixbus|uber|taxi|atm\s+milano)\b", "out"),
    ("bar-e-ristoranti/ristoranti", "merchant", "regex", r"\b(ristorante|pizzeria|trattoria|osteria|sushi|braceria)\b", "out"),
    ("bar-e-ristoranti/bar-e-caffe", "merchant", "regex", r"\b(bar|caff[eè]|pasticceria|birreria|gelateria)\b", "out"),
    ("bar-e-ristoranti/asporto-delivery", "merchant", "regex", r"\b(glovo|deliveroo|just\s?eat)\b", "out"),
    ("tempo-libero/abbonamenti-digitali", "merchant", "regex",
     r"\b(netflix|spotify|disney|apple\.com|icloud|google\s+\w+|prime\s+video|dazn|now\s+tv)\b", "out"),
    ("tempo-libero/sport", "merchant", "regex", r"\b(decathlon|palestra|piscina)\b", "out"),
    ("acquisti/online", "merchant", "regex", r"\b(amazon|amzn|zalando|ebay|aliexpress|temu)\b", "out"),
    ("acquisti/elettronica", "merchant", "regex", r"\b(mediaworld|unieuro|euronics|expert)\b", "out"),
    ("persona/abbigliamento", "merchant", "regex", r"\b(zara|h\s?&\s?m|ovs|primark|bershka|benetton)\b", "out"),
    ("casa/arredamento", "merchant", "regex", r"\b(ikea|maisons du monde|mondo convenienza)\b", "out"),
    ("casa/manutenzione", "merchant", "regex", r"\b(leroy merlin|brico\w*|obi)\b", "out"),
    ("bollette-e-utenze/acqua", "counterparty", "regex", r"\betra\b", "out"),
    ("bollette-e-utenze/luce", "counterparty", "regex", r"\boctopus\b", "out"),
]

MERCHANT_PATTERNS = [
    ("paypal", "PayPal"),
    ("banca monte dei paschi", "MPS"),
    ("amazon", "Amazon"),
]


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO accounts(name, kind, provider, sort_order) VALUES ('MPS','bank','file',1)")
    conn.execute("INSERT INTO accounts(name, kind, provider, sort_order) VALUES ('Contanti','cash','manual',2)")

    for order, (kind, parent, children) in enumerate(CATEGORIES, start=1):
        pslug = slugify(parent)
        cur = conn.execute(
            "INSERT INTO categories(name, kind, slug, sort_order) VALUES (?,?,?,?)",
            (parent, kind, pslug, order * 10),
        )
        pid = cur.lastrowid
        for corder, child in enumerate(children, start=1):
            conn.execute(
                "INSERT INTO categories(parent_id, name, kind, slug, sort_order) VALUES (?,?,?,?,?)",
                (pid, child, kind, f"{pslug}/{slugify(child)}", corder),
            )
    for order, (slug, name) in enumerate(SYSTEM, start=1):
        conn.execute(
            "INSERT INTO categories(name, kind, slug, sort_order, is_system) VALUES (?,?,?,?,1)",
            (name, "system", slug, 900 + order),
        )

    cash_id = conn.execute("SELECT id FROM accounts WHERE name='Contanti'").fetchone()[0]
    atm_cat = conn.execute("SELECT id FROM categories WHERE slug='prelievo-contanti'").fetchone()[0]
    # Prelievi ATM: trasferimento verso Contanti (non spesa)
    for field, mtype, pattern in [
        ("bank_category", "regex", r"prelevamento contante|prelievo (bancomat|atm|contant)"),
        ("description", "regex", r"\bprel\.?\s*cont\b|prel\.cont\."),
    ]:
        conn.execute(
            "INSERT INTO rules(name, priority, field, match_type, pattern, direction, set_category_id,"
            " transfer_to_account_id, origin) VALUES (?,?,?,?,?,?,?,?, 'seed')",
            ("Prelievo contanti ATM", 10, field, mtype, pattern, "out", atm_cat, cash_id),
        )
    for slug, field, mtype, pattern, direction in SEED_RULES:
        cat = conn.execute("SELECT id, name FROM categories WHERE slug=?", (slug,)).fetchone()
        conn.execute(
            "INSERT INTO rules(name, priority, field, match_type, pattern, direction, set_category_id, origin)"
            " VALUES (?,?,?,?,?,?,?, 'seed')",
            (cat["name"], 500, field, mtype, pattern, direction, cat["id"]),
        )
    for pattern, name in MERCHANT_PATTERNS:
        conn.execute("INSERT INTO merchant_patterns(pattern, merchant_name) VALUES (?,?)", (pattern, name))
