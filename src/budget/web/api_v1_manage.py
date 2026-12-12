"""API JSON v1, sezioni di gestione per l'app iOS: Imposta budget, Ricorrenze, Da rivedere, Categorie,
Regole, Importa da Excel.

Ogni rotta fa la stessa cosa della pagina corrispondente del sito, con le stesse funzioni del nucleo
(nessuna logica duplicata) e la stessa sessione con 2FA (dipendenza ``api_user``). I dati dei test sono finti.
"""
from __future__ import annotations

import calendar
import json
from datetime import date

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile

from budget.core.categorize.learner import create_rule
from budget.core.categorize.rules import RuleError
from budget.core.db.connection import now_iso, transaction
from budget.core.importing.mps_file import ParseError, parse_file
from budget.core.importing.service import ImportError_, import_statement, sha256_bytes
from budget.core.money import AmountError, format_eur, parse_amount
from budget.core.reports import queries as q
from budget.core.transactions import reapply_rules

ORIGIN_LABELS = {"seed": "iniziale", "learned": "imparata", "user": "tua"}
CONFIDENT = 0.9
REVIEW_PAGE = 40


def register(app: FastAPI, c, *, api_user, json_body, err, account_param, valid_month) -> None:
    from budget.web.app import DIR_LABELS, FIELD_LABELS, MATCH_LABELS      # le stesse etichette del sito

    s = c.settings
    max_upload = int(s.section("import").get("max_upload_mb", 10)) * 1024 * 1024

    def _account(conn, request: Request, account: str | None):
        return account_param(conn, account, c.selected_account(request))

    def _amount(value) -> int | None:
        """Importo scritto dall'utente («50», «12,50») → centesimi; vuoto → None."""
        text = str(value if value is not None else "").strip()
        return abs(parse_amount(text)) if text else None

    # ------------------------------------------------------------------ imposta budget
    @app.get("/api/v1/budgets/settings", dependencies=[Depends(api_user)])
    def api_budget_settings(request: Request, month: str | None = None, account: str | None = None,
                            conn=Depends(c.get_conn)):
        """Categorie di spesa con il budget in vigore nel mese (pagina «Imposta budget» del sito)."""
        from budget.core.planning.budgets import budget_status

        if month is not None and valid_month(month) is None:
            return err("Mese non valido: usa YYYY-MM.", 400)
        try:
            acc_id = _account(conn, request, account)
        except ValueError as exc:
            return err(str(exc), 400)
        month = month or date.today().strftime("%Y-%m")
        by_cat = {b.category_id: b for b in budget_status(conn, month, acc_id)}
        rows = []
        for p in q.category_tree(conn):
            if p["kind"] != "expense" or p["is_system"] or p["off_totals"]:
                continue
            for cat, parent in [(p, None)] + [(ch, p) for ch in p["children"]]:
                b = by_cat.get(cat["id"])
                rows.append({"category_id": cat["id"], "name": cat["name"], "parent": parent["name"] if parent else None,
                             "is_parent": parent is None, "limit_cents": b.limit_cents if b else None,
                             "spent_cents": b.spent_cents if b else None})
        return {"month": month, "account_id": acc_id, "rows": rows}

    @app.post("/api/v1/budgets", dependencies=[Depends(api_user)])
    async def api_budget_set(request: Request, conn=Depends(c.get_conn)):
        """Imposta (o toglie, con importo vuoto o zero) il budget mensile di una categoria da un certo mese."""
        from budget.core.planning.budgets import BudgetError, set_budget

        body = await json_body(request) or {}
        try:
            cents = _amount(body.get("amount")) or 0
            valid_from = str(body.get("valid_from") or "")
            if valid_month(valid_from) is None:
                raise ValueError("mese non valido")
            with transaction(conn):
                set_budget(conn, int(body["category_id"]), cents, valid_from, int(body.get("account_id") or 0))
        except (BudgetError, AmountError, KeyError, TypeError, ValueError) as exc:
            return err(f"Budget non salvato: {exc}", 400)
        return {"ok": True, "message": "Budget rimosso da questo mese." if cents == 0
                else f"Budget impostato: {format_eur(cents)} al mese."}

    # ------------------------------------------------------------------ ricorrenze
    def _recurring(conn, acc_id: int | None) -> dict:
        from budget.core.planning import recurring as rec

        sql = ("SELECT r.*, a.name account, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat"
               " FROM recurring r JOIN accounts a ON a.id=r.account_id LEFT JOIN categories c ON c.id=r.category_id"
               " LEFT JOIN categories p ON p.id=c.parent_id")
        rows = [dict(r) for r in conn.execute(sql + (" WHERE r.account_id=?" if acc_id else "") + " ORDER BY r.next_due",
                                              (acc_id,) if acc_id else ())]
        out = []
        for r in rows:
            txs = rec.matching_transactions(conn, r)
            out.append({"id": r["id"], "name": r["name"], "account": r["account"], "status": r["status"],
                        "cadence": rec.CADENCE_IT.get(r["cadence"], r["cadence"]), "category": r["cat"],
                        "last_date": r["last_date"], "next_due": r["next_due"], "amount_cents": r["expected_amount_cents"],
                        "occurrences": r["occurrences"], "note": rec.regularity_note(r, txs),
                        "history": [{"date": t["booking_date"], "amount_cents": t["amount_cents"]} for t in txs[:6]]})
        today = date.today()
        end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        return {"account_id": acc_id, "rows": out,
                "upcoming": [{"due": o.due.isoformat(), "name": o.name, "confirmed": bool(o.confirmed),
                              "amount_cents": o.amount_cents} for o in rec.upcoming(conn, today, end, acc_id)]}

    @app.get("/api/v1/recurring", dependencies=[Depends(api_user)])
    def api_recurring(request: Request, account: str | None = None, conn=Depends(c.get_conn)):
        try:
            return _recurring(conn, _account(conn, request, account))
        except ValueError as exc:
            return err(str(exc), 400)

    @app.post("/api/v1/recurring/refresh", dependencies=[Depends(api_user)])
    def api_recurring_refresh(request: Request, account: str | None = None, conn=Depends(c.get_conn)):
        from budget.core.planning import recurring as rec

        with transaction(conn):
            st = rec.refresh(conn)
        return {"ok": True, "message": f"Ricerca completata: {st['new']} nuove ricorrenze proposte, {st['updated']} aggiornate.",
                **_recurring(conn, _account(conn, request, account))}

    @app.post("/api/v1/recurring/{rid}", dependencies=[Depends(api_user)])
    async def api_recurring_set(rid: int, request: Request, account: str | None = None, conn=Depends(c.get_conn)):
        from budget.core.planning import recurring as rec

        body = await json_body(request) or {}
        try:
            with transaction(conn):
                rec.set_status(conn, rid, str(body.get("status") or ""))
        except ValueError as exc:
            return err(str(exc), 400)
        return {"ok": True, **_recurring(conn, _account(conn, request, account))}

    # ------------------------------------------------------------------ da rivedere (per esercente)
    def _review(conn, acc_id: int | None, offset: int, section: str | None = None) -> dict:
        from budget.core import review as rv

        cnt = rv.counts(conn, acc_id)
        sec = section if section in rv.SECTIONS else rv.default_section(cnt)
        groups, total = rv.cards(conn, acc_id, sec, REVIEW_PAGE, offset)
        where = " AND account_id=?" if acc_id else ""
        params = (acc_id,) if acc_id else ()
        no_key = conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1 AND merchant_key IS NULL"
                              " AND source != 'system'" + where, params).fetchone()[0]
        return {
            "account_id": acc_id, "section": sec, "counts": cnt,       # movimenti: da confermare, da categorizzare, totale
            "total": total, "offset": offset, "page": REVIEW_PAGE,     # «total» = schede della sezione
            "has_more": offset + len(groups) < total, "tx_total": cnt[sec], "no_key": no_key if sec == "categorize" else 0,
            "confident": len(q.confident_proposals(conn, CONFIDENT)) if sec == "confirm" else 0,
            "confident_threshold": CONFIDENT, "undo": rv.pending_undo(conn),
            "groups": [{
                "key": g["key"], "dir": g["dir"], "mixed": bool(g["mixed"]), "count": g["n"], "total_cents": g["total"], "first": g["first"], "last": g["last"],
                "city": g["city"], "op_kind": g["op_kind"],
                "sample": (g["sample"]["description_raw"] or g["sample"]["description_clean"] or "")[:180],
                "brand": g["brand"], "activity": g["activity"],
                "kind": g["kind"], "selectable": g["selectable"], "tx_id": g["tx_id"], "account": g["account"],
                "match": g["match"] and {"id": g["match"]["id"], "merchant": g["match"]["merchant"],
                                         "amount_cents": g["match"]["amount_cents"], "booking_date": g["match"]["booking_date"]},
                "has_proposal": g["prop_status"] == "da_rivedere",
                "proposal_category_id": g["prop_category_id"], "proposal_category": g["prop_category"],
                "confidence": g["confidence"], "reason": g["reason"], "grounded": bool(g["grounded"]),
                "ai_category": g["ai_category"], "sources": g["sources"],
            } for g in groups],
        }

    def _mixed(conn, key: str, direction, category_id: int) -> dict | None:
        """Esercente con entrate e uscite: la scelta fatta su una scheda vale solo per i movimenti da rivedere di
        quel verso (non diventa una regola dell'esercente). None se l'esercente ha un verso solo."""
        from budget.core.categorize.engine import categorize_direction, key_is_mixed

        if direction not in ("in", "out") or not key_is_mixed(conn, key):
            return None
        with transaction(conn):
            res = categorize_direction(conn, key, direction, category_id)
        return {"ok": True, "applied": res.applied, "skipped_user": res.skipped_user,
                "message": f"{res.applied} {'movimento categorizzato' if res.applied == 1 else 'movimenti categorizzati'}"
                           f" (solo le {'uscite' if direction == 'out' else 'entrate'} da rivedere: l'esercente ha sia"
                           " entrate sia uscite, quindi non vale per i prossimi movimenti)."}

    @app.get("/api/v1/review", dependencies=[Depends(api_user)])
    def api_review(request: Request, account: str | None = None, offset: int = 0, section: str | None = None,
                   conn=Depends(c.get_conn)):
        try:
            return _review(conn, _account(conn, request, account), max(0, offset), section)
        except ValueError as exc:
            return err(str(exc), 400)

    @app.post("/api/v1/review/merchant", dependencies=[Depends(api_user)])
    async def api_review_save(request: Request, conn=Depends(c.get_conn)):
        """Categoria (e nome del negozio) scelti da te per un esercente: vale per tutti i suoi movimenti, anche futuri."""
        from budget.core.categorize.engine import merchant_rule, save_merchant_rule

        body = await json_body(request) or {}
        key = str(body.get("key") or "")
        try:
            category_id = int(body["category_id"])
        except (KeyError, TypeError, ValueError):
            return err("Scegli una categoria.", 400)
        if not key or not conn.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
            return err("Esercente o categoria non validi.", 400)
        brand = " ".join(str(body.get("brand") or "").split())[:80] or None
        mixed = _mixed(conn, key, body.get("dir"), category_id)
        if mixed:
            return mixed
        with transaction(conn):
            prop = merchant_rule(conn, key, confirmed_only=False)
            res = save_merchant_rule(conn, key, category_id=category_id, brand=brand,
                                     activity=prop["activity"] if prop is not None else None,
                                     reason="corretta da te" if prop is not None and prop["source"] == "ai" else None)
        return {"ok": True, "applied": res.applied, "skipped_user": res.skipped_user,
                "message": f"«{brand or key}»: {res.applied} "
                           f"{'movimento categorizzato' if res.applied == 1 else 'movimenti categorizzati'}. Vale anche per i prossimi."}

    @app.post("/api/v1/review/confirm", dependencies=[Depends(api_user)])
    async def api_review_confirm(request: Request, conn=Depends(c.get_conn)):
        """Conferma la proposta in attesa per un esercente (se ha una categoria valida)."""
        from budget.core.categorize.engine import merchant_rule, save_merchant_rule

        body = await json_body(request) or {}
        key = str(body.get("key") or "")
        prop = merchant_rule(conn, key, confirmed_only=False)
        if prop is not None and prop["category_id"]:
            mixed = _mixed(conn, key, body.get("dir"), prop["category_id"])
            if mixed:
                return mixed
        with transaction(conn):
            prop = merchant_rule(conn, key, confirmed_only=False)
            if prop is None or not prop["category_id"]:
                return err("Nessuna proposta valida da confermare: scegli la categoria.", 400)
            res = save_merchant_rule(conn, key, category_id=prop["category_id"], brand=prop["brand"], activity=prop["activity"])
        return {"ok": True, "applied": res.applied,
                "message": f"Confermato «{prop['brand'] or key}»: {res.applied} movimenti categorizzati."}

    @app.post("/api/v1/review/confirm-confident", dependencies=[Depends(api_user)])
    def api_review_confirm_confident(conn=Depends(c.get_conn)):
        from budget.core.categorize.engine import save_merchant_rule

        keys = moved = 0
        with transaction(conn):
            for p in q.confident_proposals(conn, CONFIDENT):
                moved += save_merchant_rule(conn, p["merchant_key"], category_id=p["category_id"], brand=p["brand"],
                                            activity=p["activity"]).applied
                keys += 1
        return {"ok": True, "confirmed": keys, "applied": moved,
                "message": f"Confermate {keys} proposte: {moved} movimenti categorizzati."}

    @app.post("/api/v1/review/confirm-many", dependencies=[Depends(api_user)])
    async def api_review_confirm_many(request: Request, account: str | None = None, conn=Depends(c.get_conn)):
        """Conferma in blocco le proposte scelte in «Da confermare»: {"items": [{"kind": "rule", "key", "dir"} |
        {"kind": "tx", "tx_id"}]}. Solo quelle con una categoria valida e ancora in attesa; si può annullare."""
        from budget.core import review as rv

        body = await json_body(request) or {}
        items = [i for i in (body.get("items") or []) if isinstance(i, dict)] if isinstance(body.get("items"), list) else []
        if not items:
            return err("Nessuna proposta selezionata.", 400)
        try:
            acc_id = _account(conn, request, account)
        except ValueError as exc:
            return err(str(exc), 400)
        with transaction(conn):
            res = rv.confirm_items(conn, items[:500], acc_id)
        if not res["merchants"]:
            return err("Nessuna proposta confermata: non erano più in attesa.", 400)
        return {"ok": True, "confirmed": res["merchants"], "applied": res["movements"], "skipped": res["skipped"],
                "undo": rv.pending_undo(conn),
                "message": f"{'Confermata 1 proposta' if res['merchants'] == 1 else 'Confermate %d proposte' % res['merchants']}: "
                           f"{res['movements']} {'movimento categorizzato' if res['movements'] == 1 else 'movimenti categorizzati'}."}

    @app.post("/api/v1/review/undo", dependencies=[Depends(api_user)])
    def api_review_undo(conn=Depends(c.get_conn)):
        """Annulla l'ultima conferma multipla (per qualche minuto): le proposte tornano da confermare. Nessuna chiamata AI."""
        from budget.core import review as rv

        with transaction(conn):
            res = rv.undo_last(conn)
        if res is None:
            return err("Non c'è più nulla da annullare: sono passati troppi minuti.", 400)
        return {"ok": True, "restored": res["restored"], "kept": res["kept"],
                "message": f"Conferma annullata: {res['restored']} "
                           f"{'movimento è tornato' if res['restored'] == 1 else 'movimenti sono tornati'} da confermare."}

    # ------------------------------------------------------------------ categorie
    def _category_tree(conn) -> dict:
        counts = {r["category_id"]: r["n"] for r in conn.execute(
            "SELECT category_id, COUNT(*) n FROM transactions GROUP BY category_id")}

        def node(x, children=None):
            return {"id": x["id"], "name": x["name"], "kind": x["kind"], "is_active": bool(x["is_active"]),
                    "is_system": bool(x["is_system"]), "count": counts.get(x["id"], 0),
                    **({"children": children} if children is not None else {})}
        return {"tree": [node(p, [node(ch) for ch in p["children"]]) for p in q.category_tree(conn, include_inactive=True)]}

    @app.get("/api/v1/categories/tree", dependencies=[Depends(api_user)])
    def api_category_tree(conn=Depends(c.get_conn)):
        return _category_tree(conn)

    @app.post("/api/v1/categories", dependencies=[Depends(api_user)])
    async def api_category_add(request: Request, conn=Depends(c.get_conn)):
        body = await json_body(request) or {}
        name, parent_id, kind = str(body.get("name") or "").strip(), body.get("parent_id"), str(body.get("kind") or "expense")
        try:
            with transaction(conn):
                if parent_id:
                    parent = conn.execute("SELECT * FROM categories WHERE id=?", (int(parent_id),)).fetchone()
                    if not parent or parent["is_system"]:
                        raise ValueError("categoria principale non valida")
                    kind = parent["kind"]
                if kind not in ("expense", "income") or not name:
                    raise ValueError("dati non validi")
                conn.execute("INSERT INTO categories(parent_id, name, kind, sort_order) VALUES (?,?,?,500)",
                             (int(parent_id) if parent_id else None, name, kind))
        except Exception as exc:   # include il nome duplicato
            return err(f"Impossibile creare la categoria: {exc}", 400)
        return {"ok": True, "message": f"Categoria «{name}» creata.", **_category_tree(conn)}

    @app.post("/api/v1/categories/{cid}", dependencies=[Depends(api_user)])
    async def api_category_update(cid: int, request: Request, conn=Depends(c.get_conn)):
        body = await json_body(request) or {}
        action, name = str(body.get("action") or ""), str(body.get("name") or "").strip()
        row = conn.execute("SELECT * FROM categories WHERE id=?", (cid,)).fetchone()
        if not row or row["is_system"]:
            return err("Le categorie di sistema non si modificano.", 400)
        if action not in ("rename", "toggle") or (action == "rename" and not name):
            return err("Azione non valida.", 400)
        try:
            with transaction(conn):
                if action == "rename":
                    conn.execute("UPDATE categories SET name=?, updated_at=? WHERE id=?", (name, now_iso(), cid))
                else:
                    conn.execute("UPDATE categories SET is_active=1-is_active, updated_at=? WHERE id=?", (now_iso(), cid))
        except Exception as exc:
            return err(f"Errore: {exc}", 400)
        return {"ok": True, "message": "Categoria aggiornata.", **_category_tree(conn)}

    # ------------------------------------------------------------------ regole
    def _rules(conn) -> dict:
        rows = conn.execute(
            "SELECT r.*, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat,"
            " a.name to_account FROM rules r LEFT JOIN categories c ON c.id=r.set_category_id"
            " LEFT JOIN categories p ON p.id=c.parent_id LEFT JOIN accounts a ON a.id=r.transfer_to_account_id"
            " ORDER BY r.priority, r.id").fetchall()
        return {
            "fields": [{"value": k, "label": v} for k, v in FIELD_LABELS.items()],
            "match_types": [{"value": k, "label": v} for k, v in MATCH_LABELS.items()],
            "directions": [{"value": k, "label": v} for k, v in DIR_LABELS.items()],
            "rules": [{"id": r["id"], "name": r["name"], "priority": r["priority"], "enabled": bool(r["enabled"]),
                       "field": r["field"], "field_label": FIELD_LABELS.get(r["field"], r["field"]),
                       "match_type": r["match_type"], "match_label": MATCH_LABELS.get(r["match_type"], r["match_type"]),
                       "pattern": r["pattern"], "direction": r["direction"],
                       "direction_label": DIR_LABELS.get(r["direction"], r["direction"]),
                       "category": r["cat"], "to_account": r["to_account"],
                       "amount_min_cents": r["amount_min_cents"], "amount_max_cents": r["amount_max_cents"],
                       "origin": r["origin"], "origin_label": ORIGIN_LABELS.get(r["origin"], r["origin"]),
                       "hit_count": r["hit_count"]} for r in rows],
        }

    @app.get("/api/v1/rules", dependencies=[Depends(api_user)])
    def api_rules(conn=Depends(c.get_conn)):
        return _rules(conn)

    @app.post("/api/v1/rules", dependencies=[Depends(api_user)])
    async def api_rule_add(request: Request, conn=Depends(c.get_conn)):
        body = await json_body(request) or {}
        try:
            with transaction(conn):
                _, applied = create_rule(
                    conn, field=str(body["field"]), match_type=str(body["match_type"]), pattern=str(body["pattern"]),
                    category_id=int(body["category_id"]), direction=str(body.get("direction") or "any"),
                    priority=int(body.get("priority") or 100), amount_min_cents=_amount(body.get("amount_min")),
                    amount_max_cents=_amount(body.get("amount_max")))
        except (RuleError, AmountError, KeyError, TypeError, ValueError) as exc:
            return err(f"Regola non valida: {exc}", 400)
        return {"ok": True, "message": f"Regola creata e applicata a {applied} movimenti.", **_rules(conn)}

    @app.post("/api/v1/rules/apply", dependencies=[Depends(api_user)])
    async def api_rules_apply(request: Request, conn=Depends(c.get_conn)):
        """Riapplica le regole ai movimenti non scelti a mano; con dry_run dice solo quanti cambierebbero."""
        dry = bool((await json_body(request) or {}).get("dry_run"))
        with transaction(conn, dry_run=dry):
            changes = reapply_rules(conn)
        return {"ok": True, "dry_run": dry, "changed": len(changes),
                "message": (f"{len(changes)} movimenti cambierebbero categoria." if dry
                            else f"Regole riapplicate: {len(changes)} movimenti aggiornati.")}

    @app.post("/api/v1/rules/{rid}", dependencies=[Depends(api_user)])
    async def api_rule_update(rid: int, request: Request, conn=Depends(c.get_conn)):
        action = str((await json_body(request) or {}).get("action") or "")
        if action not in ("toggle", "delete"):
            return err("Azione non valida.", 400)
        with transaction(conn):
            if action == "toggle":
                n = conn.execute("UPDATE rules SET enabled=1-enabled, updated_at=? WHERE id=?", (now_iso(), rid)).rowcount
            else:
                n = conn.execute("DELETE FROM rules WHERE id=?", (rid,)).rowcount
        if not n:
            return err("Regola non trovata.", 404)
        return {"ok": True, "message": "Regola aggiornata. Usa «Riapplica regole» per ricalcolare i movimenti.", **_rules(conn)}

    # ------------------------------------------------------------------ importa da Excel
    def _pending_path(token: str):
        if not token.isalnum() or len(token) != 64:
            raise ValueError("riferimento non valido")
        return s.imports_dir / f"{token}.upload"

    def _report(rep) -> dict:
        return {"period_from": rep.period_from, "period_to": rep.period_to, "rows_total": rep.rows_total,
                "rows_new": rep.rows_new, "rows_duplicate": rep.rows_duplicate, "rows_error": rep.rows_error,
                "transfers": rep.transfers, "to_review": rep.to_review,
                "balance_booked_cents": rep.balance_booked_cents, "already_imported": bool(rep.already_imported_file),
                "warnings": list(rep.warnings), "errors": [str(e) for e in rep.errors[:20]]}

    @app.get("/api/v1/import", dependencies=[Depends(api_user)])
    def api_import_info(conn=Depends(c.get_conn)):
        batches = conn.execute("SELECT b.*, a.name account FROM import_batches b LEFT JOIN accounts a"
                               " ON a.id=b.account_id ORDER BY b.id DESC LIMIT 20").fetchall()
        return {"accounts": [r["name"] for r in conn.execute("SELECT name FROM accounts WHERE kind='bank' AND is_active=1")],
                "default_account": s.bank_account_name, "max_upload_mb": max_upload // (1024 * 1024),
                "batches": [{"id": b["id"], "filename": b["filename"], "account": b["account"], "created_at": b["started_at"],
                             "rows_new": b["rows_new"], "rows_duplicate": b["rows_duplicate"]} for b in batches]}

    @app.post("/api/v1/import/preview", dependencies=[Depends(api_user)])
    async def api_import_preview(file: UploadFile = File(...), account: str = Form(...), conn=Depends(c.get_conn)):
        """Anteprima: legge il file e simula l'import (nessun movimento salvato). Il file resta in attesa di conferma."""
        data = await file.read(max_upload + 1)
        if len(data) > max_upload:
            return err("File troppo grande.", 400)
        try:
            st = parse_file(data=data, filename=file.filename or "")
            with transaction(conn, dry_run=True):
                rep = import_statement(conn, st, account, file.filename or "", sha256_bytes(data))
                ids = rep.new_tx_ids[:200]
                new_rows = [dict(r) for r in conn.execute(
                    "SELECT t.booking_date, t.amount_cents, COALESCE(t.description_clean, t.bank_category) description,"
                    " t.needs_review, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category"
                    " FROM transactions t LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id"
                    f" WHERE t.id IN ({','.join('?' * len(ids))}) ORDER BY t.booking_date DESC, t.id DESC", ids)] if ids else []
        except (ParseError, ImportError_) as exc:
            return err(f"Import non possibile: {exc}", 400)
        token = sha256_bytes(data)
        p = _pending_path(token)
        p.write_bytes(data)
        p.chmod(0o600)
        (s.imports_dir / f"{token}.meta").write_text(json.dumps({"filename": file.filename or "", "account": account}))
        for r in new_rows:
            r["needs_review"] = bool(r["needs_review"])
        return {"ok": True, "token": token, "filename": file.filename, "account": account, "report": _report(rep),
                "new_rows": new_rows}

    @app.post("/api/v1/import/confirm", dependencies=[Depends(api_user)])
    async def api_import_confirm(request: Request, conn=Depends(c.get_conn)):
        """Conferma l'import visto in anteprima (stesso file, stesso conto)."""
        token = str((await json_body(request) or {}).get("token") or "")
        try:
            p = _pending_path(token)
            meta_path = s.imports_dir / f"{token}.meta"
            meta = json.loads(meta_path.read_text())
            data = p.read_bytes()
        except (ValueError, OSError):
            return err("Nessun import in attesa: ripeti l'anteprima.", 400)
        try:
            st = parse_file(data=data, filename=meta["filename"])
            with transaction(conn):
                rep = import_statement(conn, st, meta["account"], meta["filename"], token)
        except (ParseError, ImportError_) as exc:
            return err(f"Import fallito: {exc}", 400)
        finally:
            p.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
        return {"ok": True, "report": _report(rep),
                "message": f"Importati {rep.rows_new} movimenti ({rep.rows_duplicate} già presenti, {rep.to_review} da rivedere)."}

    @app.post("/api/v1/import/cancel", dependencies=[Depends(api_user)])
    async def api_import_cancel(request: Request):
        token = str((await json_body(request) or {}).get("token") or "")
        try:
            _pending_path(token).unlink(missing_ok=True)
            (s.imports_dir / f"{token}.meta").unlink(missing_ok=True)
        except ValueError:
            return err("Riferimento non valido.", 400)
        return {"ok": True}
