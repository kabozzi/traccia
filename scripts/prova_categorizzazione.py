#!/usr/bin/env python3
"""Prova della categorizzazione su descrizioni INVENTATE (nessun dato reale), in un database temporaneo.

    .venv/bin/python scripts/prova_categorizzazione.py            # fornitore AI finto, nessuna rete
    .venv/bin/python scripts/prova_categorizzazione.py --reale    # Gemini vero, SOLO su queste descrizioni
                                                                   # (serve BUDGET_GEMINI_API_KEY e [ai] in config.toml)
    .venv/bin/python scripts/prova_categorizzazione.py --reale --ricerca   # anche il passaggio 2 con ricerca Google

Mostra, per ogni descrizione: chiave esercente, tipo di operazione, regola applicata o proposta AI.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from budget.core.categorize import ai, engine  # noqa: E402
from budget.core.cleaning.mps import apply_aliases, clean  # noqa: E402
from budget.core.db import migrate as mig  # noqa: E402
from budget.core.db.connection import connect, transaction  # noqa: E402
from budget.core.transactions import insert_tx  # noqa: E402

POS, SDD, BON_IN, ATM, GIRO = ("Pagam. Mastercard/Maestro", "Addebito Incasso Direct Debit", "Bonifico a tuo favore",
                               "Prelevamento contante", "Giroconto")


def pos(merchant, city="Siena"):
    return (POS, f"Pag.pos mastercard. Data 12/11/26 Ora 18.42 Loc.{city} Esercente  : {merchant} Imp.in "
                 f"Div.orig -10.00 Com. E. 0.00 N.carta: ****1234")


def sdd(creditor):
    return (SDD, f"Addebito diretto. Addebito Sdd N. 998877 A Favore {creditor} Codice Mandato XYZ999 Importo 10,00")


# (causale, descrizione, importo in euro) — tutto INVENTATO
CASES = [
    (*pos("Esselunga Viale Finto"), -54.30),
    (None, "PAGAMENTO POS 12/11 ABC SRL VIA ROMA PADOVA CARTA *1234", -23.90),
    (*pos("Conad Superstore 2"), -81.15),
    (*pos("Eni Station 4521"), -60.00),
    (*pos("Q8 Easy PV 1234"), -45.00),
    (*pos("AMZN Mktp IT*1A2B3C4D5", "Lussemburgo"), -19.99),
    (*sdd("Paypal Europe S.a.r.l. Et Cie S.c.a"), -12.99),
    (*pos("SUMUP *BAR DA MARIO"), -3.20),
    (*pos("SATISPAY*PANIFICIO LUCA S.N.C."), -6.40),
    (*sdd("Enel Energia S.p.A."), -88.70),
    (*sdd("Tim S.p.A."), -29.90),
    (*pos("Farmacia San Marco Snc"), -14.50),
    (*pos("Pizzeria Da Gino Srl"), -42.00),
    (*pos("Ristorante La Pergola Finta"), -95.00),
    (*pos("Zooplanet Srl"), -27.80),
    (*pos("Gelateria Finta Centrale"), -7.50),
    (*pos("Nexi *Tabaccheria Rossi Finta"), -11.00),
    (*pos("Decathlon Italia Srl"), -39.99),
    (*pos("Distributore Ip 0045"), -50.00),
    (ATM, "Prelevamento contante Mastercard da Atm Loc.Siena Banca : Banca Finta Imp.in 100.00 Div.orig 100.00", -100.00),
    (BON_IN, "Bonifico per ordine/conto. Bon. Sepa 000111 Ord: Mario Rossi Finto Bic: FAKEITMMXXX Ri: cena Caus: Cash", 30.00),
    (GIRO, "Giroconto verso conto finto", -200.00),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reale", action="store_true", help="usa Gemini (solo su queste descrizioni inventate)")
    ap.add_argument("--ricerca", action="store_true", help="con --reale: attiva anche il passaggio 2 con ricerca Google")
    a = ap.parse_args()

    conn = connect(Path(tempfile.mkdtemp()) / "prova.sqlite3")
    mig.migrate(conn)
    ids = []
    with transaction(conn):
        for i, (cat, desc, eur) in enumerate(CASES):
            cents = int(round(eur * 100))
            c = apply_aliases(conn, clean(cat or "", desc))          # come l'importazione vera
            tid = insert_tx(conn, account_id=1, booking_date="2026-11-12", amount_cents=cents, bank_category=cat,
                            description_raw=desc, description_clean=c.description_clean, merchant=c.merchant,
                            counterparty=c.counterparty, location=c.location, line_key=f"p{i}",
                            kind="expense" if cents < 0 else "income", source="enablebanking")
            engine.categorize_tx(conn, tid)
            ids.append(tid)

    if a.reale:
        from budget.config import load_settings
        s = load_settings()
        cfg = ai.ai_settings(s)
        cfg.update(enabled=True, grounding=a.ricerca)
        provider = ai.build_provider(s, cfg)
    else:
        cfg = dict(ai.DEFAULTS, enabled=True, grounding=True, daily_searches=100, free_only=False)   # prova finta dei due passaggi
        provider = ai.FakeProvider()
    run = ai.run_ai(conn, provider, cfg)

    rows = []
    for tid, (cat, desc, eur) in zip(ids, CASES):
        t = conn.execute(
            "SELECT t.*, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat FROM transactions t"
            " LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id WHERE t.id=?", (tid,)).fetchone()
        mr = engine.merchant_rule(conn, t["merchant_key"], confirmed_only=False) if t["merchant_key"] else None
        if t["category_source"] == "rule" or t["kind"] == "transfer":
            esito, categoria, conf = "regola", t["cat"], ""
        elif mr is not None and mr["source"] == "ai":
            pc = conn.execute("SELECT CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END FROM categories c"
                              " LEFT JOIN categories p ON p.id=c.parent_id WHERE c.id=?", (mr["category_id"],)).fetchone()
            ok = mr["category_id"] and (mr["confidence"] or 0) >= cfg["min_confidence"]
            esito = ("proposta AI" + (" + web" if mr["grounded"] else "")) + ("" if ok else " → da rivedere")
            categoria = pc[0] if pc else f"(non valida: {mr['ai_category']})"
            conf = f"{mr['confidence']:.2f}"
        else:
            esito, categoria, conf = "da rivedere (niente AI)" if t["op_kind"] not in ai.AI_KINDS else "da rivedere", "—", ""
        rows.append((desc[:46], t["merchant_key"] or "—", t["op_kind"], esito, categoria or "—", conf))

    head = ("Descrizione (inventata)", "Chiave esercente", "Tipo", "Esito", "Categoria", "Conf.")
    w = [max(len(str(r[i])) for r in rows + [head]) for i in range(len(head))]
    line = lambda r: " | ".join(str(v).ljust(w[i]) for i, v in enumerate(r))  # noqa: E731
    print(line(head)); print("-+-".join("-" * x for x in w))
    for r in rows:
        print(line(r))
    print(f"\nFornitore: {'Gemini ' + cfg['model'] if a.reale else 'FINTO (nessuna rete)'} · richieste {run.calls}"
          f" · ricerche web {run.searches} · proposte {run.saved}" + (f" · stop: {run.stopped}" if run.stopped else ""))
    for e in run.errors:
        print("Errore:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
