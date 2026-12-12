"""«Da rivedere» diviso in due sezioni, conferma multipla e annullamento.

- «Da confermare» (confirm): movimenti da rivedere con qualcosa di già pronto da approvare:
    A. l'esercente ha una proposta in attesa (dell'AI) → scheda per esercente e verso (kind «rule»);
    B. il movimento ha una categoria proposta (es. rimborso arrivato da PayPal) → scheda del movimento (kind «tx»);
    C. l'addebito PayPal ha un possibile abbinamento → scheda del movimento (kind «match»), mai selezionabile.
- «Da categorizzare» (categorize): tutto il resto, dove la categoria va scelta a mano.

Le funzioni NON aprono transazioni e non chiamano mai l'AI.
"""
from __future__ import annotations

import json
import sqlite3
import time

from budget.core.reports import queries as q
from budget.core.transactions import add_review, audit, set_category, undo_transfer

SECTIONS = ("confirm", "categorize")
UNDO_SECONDS = 600          # l'annullamento di una conferma multipla vale 10 minuti

# A. proposta in attesa sull'esercente (mai sulla scheda delle entrate di un esercente che ha anche uscite)
_RULE_SQL = ("(EXISTS (SELECT 1 FROM merchant_rules mr WHERE mr.merchant_key = t.merchant_key AND mr.status = 'da_rivedere')"
             " AND NOT (t.amount_cents >= 0 AND EXISTS (SELECT 1 FROM transactions x WHERE x.merchant_key = t.merchant_key"
             " AND x.source != 'system' AND x.amount_cents < 0)))")
_TX_SQL = "t.category_source = 'llm'"       # B. categoria proposta sul singolo movimento
_SNAP = ("category_id", "category_source", "rule_id", "needs_review", "kind", "merchant", "transfer_group")


# ------------------------------------------------------------------ sezioni e conteggi

def match_suggestions(conn: sqlite3.Connection) -> dict[int, dict]:
    """Addebiti da rivedere di un servizio (PayPal) con un possibile abbinamento: {id movimento: suggerimento}."""
    from budget.core.banking.enrich import ENRICH_PROVIDERS, candidates

    out: dict[int, dict] = {}
    for provider in sorted(set(ENRICH_PROVIDERS.values())):
        needle = f"%{provider.lower()}%"
        for r in conn.execute(
                "SELECT t.id FROM transactions t WHERE t.needs_review = 1 AND t.amount_cents < 0 AND t.source != 'system'"
                " AND (lower(COALESCE(t.merchant,'')) LIKE ? OR lower(COALESCE(t.counterparty,'')) LIKE ?"
                "      OR lower(t.description_raw) LIKE ?)"
                " AND NOT EXISTS (SELECT 1 FROM enrichments e WHERE e.matched_tx_id = t.id)", (needle, needle, needle)):
            s = candidates(conn, r["id"])["suggested"]
            if s:
                out[r["id"]] = s
    return out


def _match_sql(matches: dict[int, dict]) -> str:
    return f"t.id IN ({','.join(str(int(i)) for i in matches)})" if matches else "0"


def section_sql(conn: sqlite3.Connection, section: str, matches: dict[int, dict] | None = None) -> str:
    """Condizione SQL (alias «t») che dice se un movimento da rivedere appartiene alla sezione."""
    matches = match_suggestions(conn) if matches is None else matches
    confirm = f"({_RULE_SQL} OR {_TX_SQL} OR {_match_sql(matches)})"
    return confirm if section == "confirm" else f"NOT {confirm}"


def counts(conn: sqlite3.Connection, account_id: int | None = None) -> dict:
    """Movimenti da confermare e da categorizzare; «total» è il conteggio unico di sempre (confirm + categorize)."""
    total = q.review_count(conn, account_id)
    n = conn.execute("SELECT COUNT(*) FROM transactions t WHERE t.needs_review = 1 AND t.source != 'system' AND "
                     + section_sql(conn, "confirm") + (" AND t.account_id = ?" if account_id else ""),
                     (account_id,) if account_id else ()).fetchone()[0]
    n = min(n, total)
    return {"confirm": n, "categorize": total - n, "total": total}


def default_section(c: dict) -> str:
    return "confirm" if c["confirm"] else "categorize"


def _tx_cards(conn: sqlite3.Connection, account_id: int | None, matches: dict[int, dict]) -> list[dict]:
    """Schede dei singoli movimenti con una proposta: categoria proposta (B) o possibile abbinamento (C)."""
    rows = conn.execute(
        "SELECT t.id, t.merchant_key, t.amount_cents, t.booking_date, t.description_clean, t.description_raw, t.op_kind,"
        " t.location, t.category_id, t.category_source, a.name account,"
        " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " LEFT JOIN categories c ON c.id = t.category_id LEFT JOIN categories p ON p.id = c.parent_id"
        f" WHERE t.needs_review = 1 AND t.source != 'system' AND NOT {_RULE_SQL} AND ({_TX_SQL} OR {_match_sql(matches)})"
        + (" AND t.account_id = ?" if account_id else "") +
        " ORDER BY (t.category_source = 'llm') DESC, t.booking_date DESC, t.id DESC",
        (account_id,) if account_id else ()).fetchall()
    out = []
    for r in rows:
        is_tx = r["category_source"] == "llm"
        d = {"kind": "tx" if is_tx else "match", "tx_id": r["id"],
             "key": r["description_clean"] or r["merchant_key"] or "Movimento", "dir": "out" if r["amount_cents"] < 0 else "in",
             "mixed": False, "n": 1, "total": r["amount_cents"], "first": r["booking_date"], "last": r["booking_date"],
             "op_kind": r["op_kind"], "city": r["location"], "account": r["account"],
             "sample": {"description_raw": r["description_raw"], "description_clean": r["description_clean"]},
             "brand": None, "activity": None, "prop_source": None, "prop_status": "da_rivedere", "confidence": None,
             "reason": None, "grounded": 0, "ai_category": None, "sources": [],
             "prop_category_id": r["category_id"] if is_tx else None, "prop_category": r["category"] if is_tx else None,
             "match": None if is_tx else matches.get(r["id"])}
        d["selectable"] = bool(is_tx and d["prop_category_id"])
        out.append(d)
    return out


def cards(conn: sqlite3.Connection, account_id: int | None, section: str, limit: int = 40, offset: int = 0) -> tuple[list[dict], int]:
    """Schede della sezione (pagina da offset) e loro numero totale. Ogni scheda ha «kind» (rule / tx / match / none),
    «selectable» (proposta con categoria valida: si può confermare in blocco) e, per i movimenti, «tx_id»."""
    matches = match_suggestions(conn)
    if section == "categorize":
        groups, total = q.merchant_review_groups(conn, account_id, limit, offset, extra_where=section_sql(conn, section, matches))
        for g in groups:
            g.update(kind="none", selectable=False, tx_id=None, match=None, account=None)
            for k in ("prop_category_id", "prop_category", "confidence", "reason", "ai_category"):
                g[k] = None                    # nessuna proposta in attesa in questa sezione
            g["prop_status"], g["sources"] = None, []
        return groups, total
    rules, n_rules = q.merchant_review_groups(conn, account_id, 100000, 0, extra_where=_RULE_SQL)
    for g in rules:
        g.update(kind="rule", selectable=bool(g["prop_status"] == "da_rivedere" and g["prop_category_id"]),
                 tx_id=None, match=None, account=None)
    every = rules + _tx_cards(conn, account_id, matches)
    return every[offset:offset + limit], len(every)


# ------------------------------------------------------------------ conferma multipla e annullamento

def _snap(conn: sqlite3.Connection, where: str, params: tuple) -> dict[int, dict]:
    return {r["id"]: {k: r[k] for k in _SNAP}
            for r in conn.execute(f"SELECT id, {', '.join(_SNAP)} FROM transactions WHERE {where}", params)}


def _changes(before: dict[int, dict], after: dict[int, dict]) -> list[dict]:
    return [{"id": i, "before": b, "after": after[i]} for i, b in before.items() if i in after and after[i] != b]


def confirm_items(conn: sqlite3.Connection, items: list[dict], account_id: int | None = None,
                  now: float | None = None) -> dict:
    """Conferma in blocco le schede scelte nella sezione «Da confermare». Ogni voce: {"kind": "rule", "key", "dir"}
    oppure {"kind": "tx", "tx_id"}. Vale solo per le proposte con una categoria valida che sono ancora in attesa
    (nel conto filtrato, se c'è); le altre vengono saltate. Le schede per esercente creano la regola come la
    conferma singola, tranne gli esercenti con entrate e uscite (solo i movimenti di quel verso). Salva lo stato
    precedente per l'annullamento. Ritorna {"id", "merchants", "movements", "skipped"}."""
    from budget.core.categorize.engine import categorize_direction, key_is_mixed, merchant_rule, save_merchant_rule

    acc_sql, acc_p = (" AND t.account_id = ?", (account_id,)) if account_id else ("", ())
    done, skipped, moved, seen = [], 0, 0, set()
    for it in items:
        kind = it.get("kind")
        if kind == "rule":
            key, direction = str(it.get("key") or ""), it.get("dir")
            ident = ("rule", key, direction)
            prop = merchant_rule(conn, key, confirmed_only=False)
            pending = direction in ("in", "out") and ident not in seen and conn.execute(
                f"SELECT 1 FROM transactions t WHERE t.needs_review = 1 AND t.source != 'system' AND t.merchant_key = ?"
                f" AND t.amount_cents {'< 0' if direction == 'out' else '>= 0'} AND {_RULE_SQL}{acc_sql} LIMIT 1",
                (key, *acc_p)).fetchone()
            if not pending or prop is None or prop["status"] != "da_rivedere" or not prop["category_id"]:
                skipped += 1
                continue
            seen.add(ident)
            before = _snap(conn, "merchant_key = ? AND source != 'system'", (key,))
            mixed = key_is_mixed(conn, key)
            if mixed:
                res = categorize_direction(conn, key, direction, prop["category_id"])
            else:
                res = save_merchant_rule(conn, key, category_id=prop["category_id"], brand=prop["brand"], activity=prop["activity"])
            after = _snap(conn, "merchant_key = ? AND source != 'system'", (key,))
            done.append({"kind": "rule", "key": key, "dir": direction, "category_id": prop["category_id"],
                         "rule_before": None if mixed else dict(prop), "rule_changed": not mixed,
                         "txs": _changes(before, after)})
            moved += res.applied
        elif kind == "tx":
            try:
                tx_id = int(it.get("tx_id"))
            except (TypeError, ValueError):
                skipped += 1
                continue
            t = conn.execute(f"SELECT t.id, t.category_id FROM transactions t WHERE t.id = ? AND t.needs_review = 1"
                             f" AND t.source != 'system' AND {_TX_SQL} AND NOT {_RULE_SQL}{acc_sql}", (tx_id, *acc_p)).fetchone()
            if not t or ("tx", tx_id) in seen or not conn.execute(
                    "SELECT 1 FROM categories WHERE id = ? AND slug != 'da-categorizzare'", (t["category_id"],)).fetchone():
                skipped += 1
                continue
            seen.add(("tx", tx_id))
            before = _snap(conn, "id = ?", (tx_id,))
            set_category(conn, tx_id, t["category_id"])
            done.append({"kind": "tx", "tx_id": tx_id, "category_id": t["category_id"], "rule_changed": False,
                         "txs": _changes(before, _snap(conn, "id = ?", (tx_id,)))})
            moved += 1
        else:
            skipped += 1        # abbinamenti e schede senza proposta non si confermano in blocco
    out = {"id": None, "merchants": len(done), "movements": moved, "skipped": skipped}
    if done:
        out["id"] = conn.execute(
            "INSERT INTO bulk_confirms(created_at, merchants, movements, payload_json) VALUES (?,?,?,?)",
            (time.time() if now is None else now, len(done), moved, json.dumps(done, ensure_ascii=False))).lastrowid
        audit(conn, "bulk_confirm", out["id"], "confirm", None, {"merchants": len(done), "movements": moved})
    return out


def pending_undo(conn: sqlite3.Connection, now: float | None = None) -> dict | None:
    """L'ultima conferma multipla, se si può ancora annullare: {"id", "merchants", "movements", "seconds_left"}."""
    r = conn.execute("SELECT * FROM bulk_confirms ORDER BY id DESC LIMIT 1").fetchone()
    left = None if r is None else UNDO_SECONDS - ((time.time() if now is None else now) - r["created_at"])
    if r is None or r["undone_at"] is not None or left <= 0:
        return None
    return {"id": r["id"], "merchants": r["merchants"], "movements": r["movements"], "seconds_left": int(left)}


def undo_last(conn: sqlite3.Connection, now: float | None = None) -> dict | None:
    """Annulla l'ultima conferma multipla (entro UNDO_SECONDS): le proposte tornano in attesa e i movimenti da
    rivedere, com'erano. Non tocca ciò che nel frattempo hai cambiato a mano. None se non c'è nulla da annullare."""
    now = time.time() if now is None else now
    pend = pending_undo(conn, now)
    if not pend:
        return None
    payload = json.loads(conn.execute("SELECT payload_json FROM bulk_confirms WHERE id = ?", (pend["id"],)).fetchone()[0])
    restored = kept = 0
    for item in payload:
        for ch in item["txs"]:
            cur = _snap(conn, "id = ?", (ch["id"],)).get(ch["id"])
            if cur != ch["after"]:
                kept += 1                    # cambiato dopo la conferma: resta com'è
                continue
            b = ch["before"]
            if cur["kind"] == "transfer" and b["kind"] != "transfer":
                undo_transfer(conn, ch["id"])
            conn.execute(f"UPDATE transactions SET {', '.join(k + ' = ?' for k in _SNAP)},"
                         " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?", (*[b[k] for k in _SNAP], ch["id"]))
            if b["needs_review"]:
                if not conn.execute("UPDATE review_queue SET resolved_at = NULL, resolution = NULL WHERE id = (SELECT MAX(id)"
                                    " FROM review_queue WHERE item_type = 'tx_category' AND ref_id = ?) AND NOT EXISTS"
                                    " (SELECT 1 FROM review_queue o WHERE o.item_type = 'tx_category' AND o.ref_id = ?"
                                    " AND o.resolved_at IS NULL)", (ch["id"], ch["id"])).rowcount:
                    add_review(conn, "tx_category", ch["id"], "Conferma annullata")
            restored += 1
        if item.get("rule_changed"):
            cur = conn.execute("SELECT * FROM merchant_rules WHERE merchant_key = ?", (item["key"],)).fetchone()
            if cur is not None and cur["source"] == "manuale" and cur["status"] == "confermata" \
                    and cur["category_id"] == item["category_id"]:
                rb = item["rule_before"]
                cols = [k for k in rb if k != "merchant_key" and k in cur.keys()]
                conn.execute(f"UPDATE merchant_rules SET {', '.join(k + ' = ?' for k in cols)} WHERE merchant_key = ?",
                             (*[rb[k] for k in cols], item["key"]))
    conn.execute("UPDATE bulk_confirms SET undone_at = ? WHERE id = ?", (now, pend["id"]))
    audit(conn, "bulk_confirm", pend["id"], "undo", None, {"restored": restored, "kept": kept})
    return {"id": pend["id"], "merchants": pend["merchants"], "restored": restored, "kept": kept}
