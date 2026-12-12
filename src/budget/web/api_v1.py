"""API JSON v1 per l'app iOS nativa (MVP 1: Panoramica, Movimenti, Contanti).

Stessa sicurezza della dashboard web, nessuna scorciatoia:
- login in due passaggi (password + 2FA TOTP obbligatoria, codici di recupero),
  stessi limiti di tentativi (attesa crescente, blocco dopo 5 errori) e stesse
  sessioni sul server (cookie ``budget_session``, 12 ore o 30 giorni con
  «resta collegato»); la 2FA va configurata la prima volta dal sito web.
- Tutte le rotte dati richiedono una sessione attiva (dipendenza
  ``api_user`` qui sotto): senza sessione rispondono
  ``401 {"error": "sessione scaduta"}``, mai HTML e mai dati. Non si usa
  la dipendenza ``user`` della dashboard perché il suo handler
  ``LoginRequired`` reindirizza a /login (401 solo per le fetch web).
- Niente CSRF sui POST ``/api/``: la sessione è ``SameSite=Strict`` e
  l'app iOS non è un sito web (stessa scelta dell'endpoint contanti
  ``/api/v1/cash`` per i Comandi Rapidi, che usa un token Bearer).
- I dati sono solo quelli del database locale, con le stesse query del
  nucleo (``core.reports.queries``, ``core.accounts``, ``core.cash``):
  nessuna logica duplicata, nessun segreto in risposta.
- ``/docs``, ``/redoc`` e ``/openapi.json`` restano disattivati (vedi
  ``create_app``): l'API è documentata in ``docs/api-v1.md``.

Estensibilità (MVP 2): Budget e Da rivedere si aggiungono come nuove
rotte ``/api/v1/budgets`` e ``/api/v1/review`` nello stesso modulo,
riusando ``c.user`` e le query esistenti; i client devono tollerare
campi aggiuntivi nelle risposte.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from types import SimpleNamespace

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from budget.core import accounts as acc
from budget.core.cash import receipt as _receipt
from budget.core.cash.ingest import CashEntryError, ingest_entry, parse_entry
from budget.core.cash.reconcile import computed_balance
from budget.core.db.connection import connect, transaction
from budget.core.off_totals import summary as off_totals_summary
from budget.core.reports import queries as q
from budget.core.reports import stats
from budget.core.security import auth

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_MAX_LIMIT = 100


def _err(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _account_dict(b: acc.AccountBalance) -> dict:
    return {
        "id": b.id,
        "name": b.name,
        "kind": b.kind,
        "iban_masked": b.iban_masked,
        "balance_cents": b.balance_cents,
        "shown_cents": b.shown_cents,
        "available_cents": b.available_cents,
        "bank_balance_cents": b.bank_balance_cents,
        "last_tx_date": b.last_tx_date,
        # come nel riquadro «Disponibile» del sito: in attesa = disponibile − contabile della stessa lettura
        "pending_cents": b.pending_cents,
        "available_as_of": b.available_as_of,
        "bank_balance_as_of": b.bank_balance_as_of,
        "in_total": not b.settles_to,
    }


def _server_version() -> str | None:
    """Commit breve del codice in esecuzione: dal file VERSION scritto alla pubblicazione, altrimenti da Git
    (sviluppo sul Mac). Pubblico in /api/v1/meta: non è un segreto, dice solo quale versione gira."""
    import re
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    try:
        text = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        try:
            text = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True,
                                  text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            text = ""
    return text if re.fullmatch(r"[0-9a-f]{7,40}", text) else None


SERVER_VERSION = _server_version()


def _tx_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "booking_date": row.get("booking_date"),
        "value_date": row.get("value_date"),
        "account_id": row.get("account_id"),
        "account": row.get("account"),
        "description": row.get("description_clean") or row.get("bank_category") or "",
        "merchant": row.get("merchant"),
        "counterparty": row.get("counterparty"),
        "category_id": row.get("category_id"),
        "category": row.get("category_path"),
        "kind": row.get("kind"),
        "off_totals": bool(row.get("off_totals")),     # categoria «fuori dai totali»: non conta in entrate/uscite
        "amount_cents": row.get("amount_cents"),
        "needs_review": bool(row.get("needs_review")),
        "note": row.get("note"),
        "bank_category": row.get("bank_category"),
        "receipt": row.get("source") == "cash_scontrino",     # spesa in contanti registrata da uno scontrino
    }


def _receipt_provider(settings, cfg: dict):
    """Fornitore AI per la proposta di categoria di uno scontrino: solo se l'AI è attiva e la chiave c'è (il
    guardiano «solo gratuito» decide poi se la richiesta può partire). I test lo sostituiscono con quello finto."""
    if not cfg.get("enabled") or not settings.get("BUDGET_GEMINI_API_KEY"):
        return None
    from budget.core.categorize import ai as _ai

    return _ai.build_provider(settings, cfg)


def _review_counts(conn, acc_id: int | None) -> dict:
    from budget.core import review as _rv
    return _rv.counts(conn, acc_id)


def _valid_month(value: str | None) -> str | None:
    if value is None:
        return None
    return value if _MONTH_RE.match(value) else None


def _account_id_param(conn, value: str | None, default: int | None) -> int | None:
    """Parametro ``account``: assente -> conto selezionato; ``all`` -> tutti;
    numero -> quel conto (400 se non esiste)."""
    if value is None or value == "":
        return default
    if value == "all":
        return None
    if not value.isdigit():
        raise ValueError("conto non valido")
    acc_id = int(value)
    row = conn.execute("SELECT 1 FROM accounts WHERE id=? AND is_active=1", (acc_id,)).fetchone()
    if not row:
        raise ValueError("conto non trovato")
    return acc_id


def register(app: FastAPI, c: SimpleNamespace) -> None:
    """c: settings, user, get_conn, selected_account, nav_accounts, client_ip,
    country_of, notifiers (facoltativo)."""
    s = c.settings
    secret = s.session_secret

    def db():
        return connect(s.db_path)

    def ua(request: Request) -> str:
        return request.headers.get("user-agent", "")[:300]

    def _notify(title: str, body: str, minimal: str) -> None:
        try:
            from budget.core.notify import notify
            from budget.core.ports import Message

            notify(None, c.notifiers(), Message(kind="security", title=title, body=body,
                                                 minimal=minimal,
                                                 link=(s.get("BUDGET_PUBLIC_URL") or "") + "/sicurezza",
                                                 dedup_key=None))
        except Exception:
            pass

    async def _json(request: Request) -> dict | None:
        try:
            body = await request.json()
        except Exception:
            return None
        return body if isinstance(body, dict) else None

    def _throttled(conn, request: Request):
        ip = c.client_ip(request)
        t = auth.throttle(conn, ip)
        if t.allowed:
            return None
        msg = (f"Troppi tentativi: accesso bloccato per {max(1, t.wait_seconds // 60)} minuti."
               if t.locked else f"Attendi {t.wait_seconds} secondi prima di riprovare.")
        return JSONResponse({"error": msg, "wait_seconds": t.wait_seconds, "locked": t.locked},
                            status_code=429)

    class ApiAuthRequired(Exception):
        """Sessione assente, scaduta o non ancora attiva (solo password)."""

    @app.exception_handler(ApiAuthRequired)
    async def _api_auth_required(request: Request, exc: ApiAuthRequired):
        return JSONResponse({"error": "sessione scaduta"}, status_code=401)

    def api_user(request: Request) -> bool:
        """Come la dipendenza ``user`` della dashboard, ma 401 JSON invece
        del reindirizzamento a /login. Non blocca se la password è debole:
        l'app mostra l'avviso dopo il login (campo ``password_weak``)."""
        conn = db()
        try:
            sess = auth.get_session(conn, request.session.get("sid"))
            if sess and sess.stage == "active":
                auth.touch_session(conn, sess.id, c.client_ip(request))
                request.state.auth_session_id = sess.id
                return True
        finally:
            conn.close()
        raise ApiAuthRequired()

    # ------------------------------------------------------------------ meta
    @app.get("/api/v1/meta")
    def meta():
        return {"app": "traccia", "api": 1, "mvp": 1, "version": SERVER_VERSION,
                "features": ["overview", "transactions", "cash", "budgets", "tx-edit", "report", "bank", "manage", "stats", "ai-usage"]}

    # ------------------------------------------------------------------ auth
    @app.post("/api/v1/auth/login")
    async def api_login(request: Request):
        body = await _json(request)
        password = (body or {}).get("password")
        if not isinstance(password, str) or not password:
            return _err("Password mancante.", 400)
        ip = c.client_ip(request)
        conn = db()
        try:
            with transaction(conn):
                blocked = _throttled(conn, request)
                if blocked is not None:
                    return blocked
                if not auth.verify_password(conn, password, s.web_password_hash):
                    auth.record_attempt(conn, ip, "password", False, "password errata",
                                        c.country_of(ip), ua(request))
                    return _err("Password errata.", 401)
                auth.record_attempt(conn, ip, "password", True, "", c.country_of(ip), ua(request))
                stage = "password_ok" if auth.totp_enabled(conn) else "enrolling"
                token = auth.create_session(conn, stage, ip, ua(request), c.country_of(ip))
                if stage == "enrolling":
                    auth.set_session_stage(conn, token, "enrolling")
        finally:
            conn.close()
        request.session.clear()
        request.session["sid"] = token
        return {"stage": stage,
                "needs_enrollment": stage == "enrolling",
                "enrollment_hint": ("La 2FA non è ancora configurata: configurala dal sito web, "
                                    "poi accedi dall'app.") if stage == "enrolling" else None}

    @app.post("/api/v1/auth/2fa")
    async def api_2fa(request: Request):
        body = await _json(request)
        code = str((body or {}).get("code") or "")
        recovery = str((body or {}).get("recovery") or "")
        remember = bool((body or {}).get("remember"))
        ip = c.client_ip(request)
        token = request.session.get("sid")
        conn = db()
        try:
            sess = auth.get_session(conn, token)
            if not sess or sess.stage != "password_ok":
                return _err("Sessione scaduta: inserisci di nuovo la password.", 409)
            with transaction(conn):
                blocked = _throttled(conn, request)
                if blocked is not None:
                    return blocked
                if recovery.strip():
                    ok, stage = auth.use_recovery_code(conn, recovery), "recovery"
                else:
                    ok, stage = auth.verify_totp(conn, secret, code), "totp"
                if not ok:
                    auth.record_attempt(conn, ip, stage, False, "codice errato",
                                        c.country_of(ip), ua(request))
                    return _err("Codice non valido.", 401)
                auth.record_attempt(conn, ip, stage, True, "", c.country_of(ip), ua(request))
                auth.activate_session(conn, token, remember)
                left = auth.recovery_codes_left(conn)
                weak = auth.password_is_weak(conn)
        finally:
            conn.close()
        _notify("Budget: nuovo accesso",
                f"Accesso riuscito dall'app iOS, IP {auth.approx_ip(ip)} "
                f"({c.country_of(ip) or '?'})"
                f"{', con codice di recupero' if stage == 'recovery' else ''}"
                f"{', resta collegato 30 giorni' if remember else ''}. "
                "Se non eri tu, chiudi tutte le sessioni e cambia password.",
                "Budget: nuovo accesso alla dashboard.")
        return {"ok": True, "remember": remember, "recovery_codes_left": left,
                "password_weak": weak,
                "recovery_hint": (f"Hai usato un codice di recupero: ne restano {left}.")
                                 if stage == "recovery" else None}

    @app.post("/api/v1/auth/logout", dependencies=[Depends(api_user)])
    def api_logout(request: Request):
        conn = db()
        try:
            with transaction(conn):
                auth.revoke_token(conn, request.session.get("sid"))
        finally:
            conn.close()
        request.session.clear()
        return {"ok": True}

    # ------------------------------------------------------------------ conti
    @app.get("/api/v1/accounts", dependencies=[Depends(api_user)])
    def api_accounts(conn=Depends(c.get_conn)):
        bals = acc.balances(conn)
        return {"accounts": [_account_dict(b) for b in bals],
                "total_cents": acc.total_shown(bals)}

    # ------------------------------------------------------------------ panoramica
    @app.get("/api/v1/overview", dependencies=[Depends(api_user)])
    def api_overview(request: Request, month: str | None = None, account: str | None = None,
                     conn=Depends(c.get_conn)):
        if month is not None and _valid_month(month) is None:
            return _err("Mese non valido: usa YYYY-MM.", 400)
        try:
            acc_id = _account_id_param(conn, account, c.selected_account(request))
        except ValueError as exc:
            return _err(str(exc), 400)
        month = month or q.latest_month(conn, acc_id)
        return _overview(conn, month, acc_id)

    def _overview(conn, month: str, acc_id: int | None) -> dict:
        """Stessi dati e stesse funzioni della Panoramica del sito (rotta «/» in app.py)."""
        from budget.core import cards as _cards
        from budget.core.planning.forecast import month_end_forecast
        from budget.services import bank_status_line

        bals = acc.balances(conn)
        shown = [b for b in bals if b.id == acc_id] if acc_id else bals
        totals = q.monthly_totals(conn, month, 12, account_id=acc_id)
        cur, prev = totals[-1], totals[-2]
        prev_month = q.shift_month(month, -1)
        cats = q.spend_by_category(conn, month, account_id=acc_id)
        prev_cats = {x.category_id: x.amount_cents for x in q.spend_by_category(conn, prev_month, account_id=acc_id)}
        slots = q.category_color_slots(conn, month, acc_id)
        cat_total = sum(x.amount_cents for x in cats) or 1

        def pct_delta(now: int, before: int) -> int | None:
            return round((now - before) * 100 / before) if before else None

        donut, other = [], 0
        for x in cats:     # anello: le categorie con un colore proprio, il resto in «Altro» (come sul sito)
            if x.category_id in slots:
                donut.append({"label": x.name, "category_id": x.category_id, "amount_cents": x.amount_cents,
                              "color_slot": slots[x.category_id]})
            else:
                other += x.amount_cents
        if other:
            donut.append({"label": "Altro", "category_id": None, "amount_cents": other, "color_slot": None})
        for r in donut:
            r["pct"] = round(r["amount_cents"] * 100 / cat_total)

        is_card = bool(acc_id) and any(b.id == acc_id and b.kind == "card" for b in bals)
        fc = month_end_forecast(conn, acc_id) if month == date.today().strftime("%Y-%m") and not is_card else None
        due = _cards.pending(conn, acc_id) if is_card else _cards.pending_for(conn, acc_id)
        sync = bank_status_line(conn, s, acc_id)
        return {
            "month": month,
            "prev_month": prev_month,
            "account": _account_dict(shown[0]) if acc_id and shown else None,
            "is_card": is_card,
            "accounts": [_account_dict(b) for b in shown],
            "total_cents": acc.total_shown(shown),
            "income_cents": cur.income_cents,
            "expense_cents": cur.expense_cents,
            "net_cents": cur.net_cents,
            "prev_income_cents": prev.income_cents,
            "prev_expense_cents": prev.expense_cents,
            "income_delta_pct": pct_delta(cur.income_cents, prev.income_cents),
            "expense_delta_pct": pct_delta(cur.expense_cents, prev.expense_cents),
            "sync": {
                "last_ok": sync["last_ok"].isoformat(timespec="minutes") if sync["last_ok"] else None,
                "next": sync["next"].isoformat(timespec="minutes"),
                "next_is_today": sync["next"].date() == datetime.now().date(),
                "error": {"at": sync["error"]["at"].isoformat(timespec="minutes"), "reason": sync["error"]["reason"]}
                         if sync["error"] else None,
            } if sync else None,
            "forecast": {
                "projected_cents": fc.projected_cents, "days_left": fc.days_left, "balance_cents": fc.balance_cents,
                "recurring_cents": fc.recurring_in_cents + fc.recurring_out_cents, "bills_cents": fc.bills_cents,
                "variable_cents": fc.variable_cents, "daily_variable_cents": fc.daily_variable_cents,
                "card_cents": fc.card_cents,
            } if fc else None,
            "card_due": {
                "total_cents": sum(p.amount_cents for p in due), "estimate": due[0].estimate, "late": due[0].late,
                "debit_date": due[0].debit_date.isoformat(), "card": due[0].card, "count": len(due),
                "cycle_month": due[0].cycle_month, "card_id": due[0].card_id, "account_id": due[0].account_id,
                "category_id": _cards.settlement_category_id(conn),
            } if due else None,
            "categories": [{"category_id": x.category_id, "name": x.name,
                            "amount_cents": x.amount_cents,
                            "pct": round(x.amount_cents * 100 / cat_total),
                            "color_slot": slots.get(x.category_id),
                            "prev_amount_cents": prev_cats.get(x.category_id, 0),
                            "delta_pct": pct_delta(x.amount_cents, prev_cats.get(x.category_id, 0))} for x in cats],
            "donut": donut,
            "months": [{"month": t.month, "income_cents": t.income_cents,
                        "expense_cents": t.expense_cents, "net_cents": t.net_cents} for t in totals],
            "review_count": (rc := _review_counts(conn, acc_id))["total"],
            "review_confirm": rc["confirm"], "review_categorize": rc["categorize"],
            "latest_month": q.latest_month(conn, acc_id),
            "months_with_data": q.months_with_data(conn, acc_id),
        }

    # ------------------------------------------------------------------ movimenti
    @app.get("/api/v1/transactions", dependencies=[Depends(api_user)])
    def api_transactions(request: Request, month: str | None = None, account: str | None = None,
                         category: str | None = None, q_: str | None = Query(None, alias="q"),
                         direction: str | None = None, sort: str = "data", dir: str = "desc",
                         limit: int = 50, offset: int = 0, review: str | None = None,
                         section: str | None = None, conn=Depends(c.get_conn)):
        if month is not None and month != "" and _valid_month(month) is None:
            return _err("Mese non valido: usa YYYY-MM.", 400)
        if direction not in (None, "", "in", "out"):
            return _err("direction non valido: in oppure out.", 400)
        if sort not in q.TX_SORTS:
            return _err("sort non valido.", 400)
        limit = max(1, min(_MAX_LIMIT, limit))
        offset = max(0, offset)
        try:
            acc_id = _account_id_param(conn, account, c.selected_account(request))
        except ValueError as exc:
            return _err(str(exc), 400)
        cat_id = None
        if category:
            if not category.isdigit():
                return _err("category non valido.", 400)
            cat_id = int(category)
        f = {"month": month or None, "account_id": acc_id, "category_id": cat_id,
             "q": (q_ or "").strip() or None, "review_only": review in ("1", "true"),
             "direction": {"in": "in", "out": "out"}.get(direction or "")}
        if section in ("confirm", "categorize") and f["review_only"]:     # sezione di «Da rivedere»
            from budget.core import review as _rv
            f["extra_sql"] = _rv.section_sql(conn, section)
        total_n, total_sum = q.count_transactions(conn, **f)
        rows = q.list_transactions(conn, limit=limit, offset=offset, sort=sort,
                                   desc=(dir != "asc"), **f)
        return {"total": total_n, "total_cents": total_sum,
                "items": [_tx_dict(dict(r)) for r in rows],
                "limit": limit, "offset": offset,
                "has_more": offset + len(rows) < total_n}

    def _tx_full(conn, tx_id: int) -> dict | None:
        """Dettaglio di un movimento: gli stessi dati del pannello «Dettaglio» del sito (c.tx_detail)."""
        d = c.tx_detail(conn, tx_id)
        if not d:
            return None
        out = _tx_dict(d)
        e = d.get("enrich")
        out.update({
            "source": d["source"], "source_label": d["source_label"],
            "category_name": (d.get("category_path") or "").split(" › ")[-1] or None,
            "category_source_label": d["catsrc_label"], "rule_text": d["rule_text"], "kind_label": d["kind_label"],
            "description_raw": d.get("description_raw"),      # già con IBAN e carte mascherati
            "location": d.get("location"), "operation_at": d.get("operation_at"), "status": d.get("status"),
            "batch_file": d["batch_file"],
            "company": d["company"], "store": d["store"],     # esercente (dalla banca) e nome del negozio dato da te
            "enrich": {"provider": e["provider"], "merchant": e["merchant"], "description": e["description"]} if e else None,
            "editable": d["source"] != "system",
            # addebito PayPal non abbinato: abbinamento possibile (da confermare) e pagamenti tra cui scegliere a mano
            "enrich_provider": d["enrich_candidates"]["provider"],
            "enrich_suggestion": d["enrich_candidates"]["suggested"],
            "enrich_options": d["enrich_candidates"]["options"],
        })
        return out

    @app.get("/api/v1/transactions/{tx_id}", dependencies=[Depends(api_user)])
    def api_transaction(tx_id: int, conn=Depends(c.get_conn)):
        d = _tx_full(conn, tx_id)
        return d if d else _err("Movimento non trovato.", 404)

    @app.post("/api/v1/transactions/{tx_id}/enrich", dependencies=[Depends(api_user)])
    async def api_tx_enrich(tx_id: int, request: Request, conn=Depends(c.get_conn)):
        """Abbina l'addebito a un pagamento PayPal: conferma del suggerimento o scelta a mano. Mai automatico."""
        from budget.core.banking.enrich import link

        body = await _json(request)
        try:
            eid = int((body or {})["enrichment_id"])
        except (KeyError, TypeError, ValueError):
            return _err("Pagamento non valido.", 400)
        with transaction(conn):
            ok = link(conn, tx_id, eid)
        if not ok:
            return _err("Abbinamento non riuscito: il pagamento non è più disponibile.", 400)
        return {"ok": True, "transaction": _tx_full(conn, tx_id)}

    # Modifiche a un movimento: le stesse del pannello «Dettaglio» del sito, con le stesse funzioni.
    @app.post("/api/v1/transactions/{tx_id}/note", dependencies=[Depends(api_user)])
    async def api_tx_note(tx_id: int, request: Request, conn=Depends(c.get_conn)):
        body = await _json(request)
        if body is None or not isinstance(body.get("note", ""), str):
            return _err("Nota non valida.", 400)
        text = " ".join(body.get("note", "").split())[:500] or None
        with transaction(conn):
            n = conn.execute("UPDATE transactions SET note=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                             (text, tx_id)).rowcount
        if not n:
            return _err("Movimento non trovato.", 404)
        return {"ok": True, "transaction": _tx_full(conn, tx_id)}

    @app.post("/api/v1/transactions/{tx_id}/category", dependencies=[Depends(api_user)])
    async def api_tx_category(tx_id: int, request: Request, conn=Depends(c.get_conn)):
        from budget.core.transactions import TxError, set_category

        body = await _json(request)
        try:
            with transaction(conn):
                set_category(conn, tx_id, int((body or {})["category_id"]))
        except (TxError, KeyError, TypeError, ValueError) as exc:
            return _err(f"Categoria non salvata: {exc}" if isinstance(exc, TxError) else "Categoria non valida.", 400)
        return {"ok": True, "transaction": _tx_full(conn, tx_id)}

    @app.post("/api/v1/transactions/{tx_id}/store", dependencies=[Depends(api_user)])
    async def api_tx_store(tx_id: int, request: Request, conn=Depends(c.get_conn)):
        """Nome del negozio (e, se indicata, categoria) per tutti i movimenti dello stesso esercente."""
        from budget.core.categorize.merchants import MerchantError, name_merchant
        from budget.core.categorize.rules import RuleError
        from budget.core.transactions import TxError

        body = await _json(request) or {}
        cat = body.get("category_id")
        try:
            with transaction(conn):
                r = name_merchant(conn, tx_id, str(body.get("store") or ""), int(cat) if cat not in (None, "") else None)
        except (MerchantError, TxError, RuleError, TypeError, ValueError) as exc:
            return _err(f"Nome non salvato: {exc}", 400)
        return {"ok": True, "renamed": r["renamed"], "categorized": r["categorized"],
                "transaction": _tx_full(conn, tx_id)}

    # ------------------------------------------------------------------ budget
    @app.get("/api/v1/budgets", dependencies=[Depends(api_user)])
    def api_budgets(request: Request, month: str | None = None, account: str | None = None,
                    conn=Depends(c.get_conn)):
        """Andamento dei budget del mese: gli stessi dati della pagina Budget del sito."""
        from budget.core.planning.budgets import budget_status

        if month is not None and _valid_month(month) is None:
            return _err("Mese non valido: usa YYYY-MM.", 400)
        try:
            acc_id = _account_id_param(conn, account, c.selected_account(request))
        except ValueError as exc:
            return _err(str(exc), 400)
        month = month or date.today().strftime("%Y-%m")
        statuses = budget_status(conn, month, acc_id)
        totals = q.monthly_totals(conn, month, 1, account_id=acc_id)[0]
        return {
            "month": month, "account_id": acc_id,
            "items": [{"budget_id": b.budget_id, "category_id": b.category_id, "category": b.category,
                       "account": b.account, "limit_cents": b.limit_cents, "spent_cents": b.spent_cents,
                       "left_cents": b.left_cents, "pct": b.pct, "level": b.level} for b in statuses],
            "budget_total_cents": sum(b.limit_cents for b in statuses),
            "spent_total_cents": sum(b.spent_cents for b in statuses),
            "month_expense_cents": totals.expense_cents,
            "this_month": date.today().strftime("%Y-%m"),
        }

    @app.get("/api/v1/categories", dependencies=[Depends(api_user)])
    def api_categories(conn=Depends(c.get_conn)):
        out = []
        for p in q.category_tree(conn):
            out.append({"id": p["id"], "label": p["name"], "group": p["name"], "is_parent": True,
                        "off_totals": bool(p["off_totals"])})
            out += [{"id": ch["id"], "label": f"{p['name']} › {ch['name']}", "group": p["name"], "is_parent": False,
                     "off_totals": bool(ch["off_totals"])} for ch in p["children"]]
        return {"categories": out}

    # ------------------------------------------------------------------ report
    @app.get("/api/v1/report", dependencies=[Depends(api_user)])
    def api_report(request: Request, month: str | None = None, months: int = 6, account: str | None = None,
                   conn=Depends(c.get_conn)):
        """Spesa per categoria mese per mese e contanti vs elettronico: gli stessi dati della pagina Report del sito."""
        if month is not None and _valid_month(month) is None:
            return _err("Mese non valido: usa YYYY-MM.", 400)
        try:
            acc_id = _account_id_param(conn, account, c.selected_account(request))
        except ValueError as exc:
            return _err(str(exc), 400)
        month = month or q.latest_month(conn, acc_id)
        months = max(2, min(24, months))
        ms, trend = q.category_trend(conn, month, months, acc_id)
        cov = q.coverage(conn, ms, acc_id)

        def vs_avg(r) -> int | None:
            return round((r["last"] - r["average"]) * 100 / r["average"]) if r["average"] else None

        return {
            "month": month, "months": months, "account_id": acc_id, "period": ms,
            "coverage": {"nodata": sorted(cov["nodata"]), "partial_first": cov["partial_first"],
                         "in_progress": cov["in_progress"]},
            "col_max": max([max(r["months"].values()) for r in trend] + [1]),
            "rows": [{"category_id": r["category_id"], "name": r["name"],
                      "amounts": [r["months"][m] for m in ms], "average": r["average"], "avg_months": r["avg_months"],
                      "total": r["total"], "last": r["last"], "prev": r["prev"] or 0,
                      "vs_prev": r["vs_prev"], "vs_prev_new": bool(r["vs_prev_new"]), "vs_avg": vs_avg(r)} for r in trend],
            "split": [{"month": r["month"], "cash": r["cash"], "electronic": r["electronic"], "total": r["total"],
                       "cash_pct": r["cash_pct"]} for r in q.cash_vs_electronic(conn, month, months)],
            "months_with_data": q.months_with_data(conn, acc_id),
            # categorie fuori dai totali: entrate, uscite e differenza nel periodo (per vedere se i conti tornano)
            "off_totals": off_totals_summary(conn, q.month_bounds(ms[0])[0], q.month_bounds(ms[-1])[1], acc_id),
        }

    # ------------------------------------------------------------------ statistiche
    @app.get("/api/v1/stats", dependencies=[Depends(api_user)])
    def api_stats(request: Request, months: int = 6, month_from: str | None = Query(None, alias="from"),
                  month_to: str | None = Query(None, alias="to"), account: str | None = None,
                  category: str | None = None, subcategory: str | None = None, merchant: str | None = None,
                  limit: int = 50, offset: int = 0, conn=Depends(c.get_conn)):
        """Statistiche di spesa su un periodo (ultimi N mesi o intervallo libero) con filtri per categoria,
        sottocategoria ed esercente: gli stessi dati della sezione Statistiche della pagina Report del sito."""
        month_from, month_to = month_from or None, month_to or None
        if (month_from is None) != (month_to is None):
            return _err("Intervallo libero: servono sia from sia to (YYYY-MM).", 400)
        if month_from and (_valid_month(month_from) is None or _valid_month(month_to) is None):
            return _err("Mese non valido: usa YYYY-MM.", 400)
        if not month_from and months not in stats.PERIODS:
            return _err("months non valido: 3, 6, 12 o 24.", 400)
        for name, value in (("category", category), ("subcategory", subcategory)):
            if value and not value.isdigit():
                return _err(f"{name} non valido.", 400)
        try:
            acc_id = _account_id_param(conn, account, c.selected_account(request))
            cat_id, sub_id = stats.resolve_categories(conn, int(category) if category else None,
                                                      int(subcategory) if subcategory else None)
        except ValueError as exc:
            return _err(str(exc), 400)
        limit = max(1, min(_MAX_LIMIT, limit))
        offset = max(0, offset)
        ms, n = stats.resolve_period(conn, months, month_from, month_to, acc_id)
        f = {"account_id": acc_id, "category_id": cat_id, "subcategory_id": sub_id,
             "merchant": (merchant or "").strip() or None}
        out = stats.compute(conn, ms, **f)
        rows, total = stats.transactions(conn, ms, limit=limit, offset=offset, **f)
        out["months"] = n
        out["max_expense"] = _tx_dict(out["max_expense"]) if out["max_expense"] else None
        out["transactions"] = {"items": [_tx_dict(dict(r)) for r in rows], "total": total, "limit": limit,
                               "offset": offset, "has_more": offset + len(rows) < total}
        return out

    # ------------------------------------------------------------------ banca
    BANK_STATUS = {"active": "attivo", "pending": "in attesa", "expired": "consenso scaduto",
                   "revoked": "accesso revocato", "error": "errore"}

    def _local(ts: str | None) -> str | None:
        if not ts:
            return None
        from datetime import timezone
        return (datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
                .isoformat(timespec="minutes"))

    def _bank_state(conn) -> dict:
        """Stato dei collegamenti alla banca: gli stessi dati della pagina Banca del sito."""
        from budget.adapters.factory import bank_configured
        from budget.services import bank_quota_view

        conns, runs, _gaps = c.bank_view(conn)
        quota = bank_quota_view(conn, s)
        return {
            "configured": bank_configured(s),
            "connections": [{
                "id": k["id"], "name": k["aspsp_name"], "mode": k["mode"], "status": k["status"],
                "status_label": BANK_STATUS.get(k["status"], k["status"]),
                "valid_until": (k["valid_until"] or "")[:10] or None, "days_left": k["days_left"],
                "last_sync": _local(k["last_success_sync_at"]), "covered_until": k["last_synced_date"],
                "last_error": k["last_error"], "enriched": k["enriched"], "enrich_total": k["enrich_total"],
                "history_pending": k["history_status"] in ("ready", "in_progress"),
                "can_sync": k["status"] == "active" and k["history_status"] not in ("ready", "in_progress"),
                "renew_path": f"/banca/rinnova?c={k['id']}",
                "accounts": [{"id": a["id"], "name": a["name"], "kind": a["kind"], "label": a["label"],
                              "enabled": bool(a["enabled"]), "quota": quota.get(a["id"])} for a in k["accounts"]],
            } for k in conns],
            "runs": [{"kind": r["kind"], "status": r["status"], "started": _local(r["started_at"]),
                      "tx_new": r["tx_new"], "tx_dup": r["tx_dup"],
                      "error": ("limite giornaliero di letture della banca raggiunto" if "429" in (r["error"] or "")
                                else "errore della banca") if r["status"] == "error" else None} for r in runs[:5]],
        }

    @app.get("/api/v1/ai/usage", dependencies=[Depends(api_user)])
    def api_ai_usage(month: str = "", conn=Depends(c.get_conn)):
        """Uso dell'AI (stato, tetti, contatori del giorno e del mese): stessi dati della pagina «Uso AI» del sito."""
        import re as _re
        from budget.core import ai_guard
        from budget.core.categorize import ai as _ai
        if month and not _re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            return _err("Mese non valido (AAAA-MM).")
        d = ai_guard.report(conn, _ai.ai_settings(c.settings), bool(c.settings.get("BUDGET_GEMINI_API_KEY")),
                            month=month or None)
        d["excluded"] = _ai.excluded_counts(conn)     # esercenti da rivedere non inviati all'AI: solo conteggi
        return d

    @app.get("/api/v1/bank", dependencies=[Depends(api_user)])
    def api_bank(conn=Depends(c.get_conn)):
        return _bank_state(conn)

    @app.post("/api/v1/bank/sync", dependencies=[Depends(api_user)])
    def api_bank_sync(request: Request, conn=Depends(c.get_conn)):
        """«Sincronizza ora», come il pulsante del sito: sola lettura dalla banca, chiesta da te (utente presente)."""
        from budget.adapters.factory import build_notifiers
        from budget.services import run_bank_sync

        try:
            psu = {"Psu-Ip-Address": c.client_ip(request), "Psu-User-Agent": ua(request)[:200]}
            message = run_bank_sync(conn, s, build_notifiers(s), kind="manual", psu=psu)
            ok = True
        except Exception as exc:        # l'errore è già registrato in sync_runs
            message, ok = f"Sincronizzazione non riuscita: {exc}", False
        return {"ok": ok, "message": message, "bank": _bank_state(conn)}

    # ------------------------------------------------------------------ contanti
    @app.get("/api/v1/cash", dependencies=[Depends(api_user)])
    def api_cash(conn=Depends(c.get_conn)):
        from budget.core.cash.ingest import cash_account_id

        acc_id = cash_account_id(conn)
        rows = q.list_transactions(conn, account_id=acc_id, limit=50)
        recs = conn.execute("SELECT * FROM reconciliations WHERE account_id=? ORDER BY at DESC LIMIT 10",
                            (acc_id,)).fetchall()
        cats = []
        for p in q.category_tree(conn):
            cats += [{"id": ch["id"], "label": f"{p['name']} › {ch['name']}",
                      "group": p["name"]} for ch in p["children"]]
        return {
            "account_id": acc_id,
            "balance_cents": computed_balance(conn, acc_id, "9999-12-31"),
            "items": [_tx_dict(dict(r)) for r in rows],
            "reconciliations": [{"id": r["id"], "at": r["at"], "declared_cents": r["declared_cents"],
                                 "computed_cents": r["computed_cents"], "diff_cents": r["diff_cents"]}
                                for r in recs],
            "categories": cats,
        }

    @app.post("/api/v1/cash/entries", dependencies=[Depends(api_user)])
    async def api_cash_entry(request: Request, conn=Depends(c.get_conn)):
        """Voce in contanti dall'app iOS, stesso formato JSON v1 dei Comandi Rapidi
        (vedi core/cash/ingest.py). Idempotente: stesso ``id`` -> ``duplicate``.
        Percorso diverso da POST /api/v1/cash (Comandi Rapidi, token Bearer)."""
        body = await _json(request)
        if body is None:
            return _err("Il corpo deve essere un oggetto JSON.", 400)
        now = datetime.now().astimezone()
        entry = dict(body)
        entry.setdefault("source", "ios-app")
        if not entry.get("id"):
            import uuid

            entry["id"] = f"ios-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}"
        info = None
        if body.get("receipt") is not None or entry.get("source") == _receipt.SOURCE:
            # spesa da scontrino: solo uscite in contanti, mai il testo dello scontrino (resta la sola ragione sociale)
            if not isinstance(body.get("receipt"), dict) or entry.get("type") != "expense":
                return _err("Dati dello scontrino non validi.", 400)
            try:
                info = _receipt.check_save(body["receipt"])
            except _receipt.ReceiptError as exc:
                return _err(str(exc), 400)
            entry.pop("receipt", None)
            entry.pop("text", None)
            entry["source"] = _receipt.SOURCE
            entry["description"] = info["merchant"] or "Scontrino"
        try:
            with transaction(conn):
                parsed = parse_entry(entry, now)
                res = ingest_entry(conn, parsed, today=now.date())
                if info is not None and res.status == "imported" and res.transaction_id:
                    _receipt.attach(conn, res.transaction_id, info, parsed.occurred_at.strftime("%Y-%m-%dT%H:%M"))
        except CashEntryError as exc:
            return _err(str(exc), 400)
        return {"ok": True, "status": res.status, "summary": res.summary,
                "needs_review": res.needs_review, "transaction_id": res.transaction_id,
                "reconciliation_id": res.reconciliation.id if res.reconciliation else None}

    @app.post("/api/v1/cash/receipt/parse", dependencies=[Depends(api_user)])
    async def api_cash_receipt_parse(request: Request, conn=Depends(c.get_conn)):
        """Testo di uno scontrino riconosciuto SUL TELEFONO (la foto non arriva mai) → dati per la schermata di
        verifica. Non salva nulla: né il testo né la proposta. Il salvataggio passa da POST /api/v1/cash/entries."""
        body = await _json(request)
        text = body.get("text") if body else None
        if not isinstance(text, str) or not text.strip():
            return _err("Manca il testo dello scontrino.", 400)
        if len(text) > _receipt.MAX_TEXT:
            return _err("Il testo dello scontrino è troppo lungo.", 400)
        from budget.core.categorize import ai as _ai

        cfg = _ai.ai_settings(c.settings)
        out = _receipt.analyse(conn, text, cfg=cfg, provider=_receipt_provider(c.settings, cfg))
        return {"ok": True, **out}

    # Sezioni di gestione (budget, ricorrenze, da rivedere, categorie, regole, import): modulo a parte.
    from budget.web import api_v1_manage

    api_v1_manage.register(app, c, api_user=api_user, json_body=_json, err=_err,
                           account_param=_account_id_param, valid_month=_valid_month)
