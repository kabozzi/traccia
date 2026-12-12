"""Dashboard web (FastAPI + Jinja2, JS minimo). Solo sul Mac in v1: ascolta su 127.0.0.1."""
from __future__ import annotations

import hmac
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from budget.config import Settings
from budget.core import accounts as acc
from budget.core.categorize.learner import create_rule, propose_rule
from budget.core.categorize.rules import FIELDS, MATCH_TYPES, RuleError
from budget.core.db import migrate as mig
from budget.core.db.connection import connect, now_iso, transaction
from budget.core.importing.mps_file import ParseError, parse_file
from budget.core.importing.service import ImportError_, import_statement, sha256_bytes
from budget.core.money import AmountError, format_eur, parse_amount
from budget.core.reports import queries as q
from budget.core.reports import stats
from budget.core.reports.export import prepare_tx_rows, to_csv, to_xlsx
from budget.core.transactions import TxError, reapply_rules, set_category
from budget.web.charts import income_expense_svg

log = logging.getLogger("budget.web")
HERE = Path(__file__).parent
FIELD_LABELS = {"description": "Descrizione", "merchant": "Esercente", "counterparty": "Controparte",
                "bank_category": "Causale"}
MATCH_LABELS = {"contains": "contiene", "equals": "è uguale a", "starts_with": "inizia con", "regex": "regex"}
DIR_LABELS = {"any": "entrate e uscite", "out": "solo uscite", "in": "solo entrate"}
def local_dt(value: str | None, seconds: bool = False) -> str:
    """'2026-11-27T17:05:00Z' (UTC) -> '27/11/2026 18:05' nell'ora locale del server (Europe/Rome)."""
    if not value:
        return ""
    from datetime import datetime as _dt, timezone as _tz
    try:
        d = _dt.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if d.tzinfo is None:
        d = d.replace(tzinfo=_tz.utc)
    return d.astimezone().strftime("%d/%m/%Y %H:%M" + (":%S" if seconds else ""))


ACCOUNT_PAGES = ("/", "/movimenti", "/da-rivedere", "/budget", "/budget/imposta", "/ricorrenze", "/report")   # pagine che seguono il conto scelto


class LoginRequired(Exception):
    pass


class PasswordUpgradeRequired(Exception):
    pass


REMEMBER_DAYS = 30


def create_app(settings: Settings) -> FastAPI:
    if not settings.session_secret:
        raise RuntimeError("segreto di sessione mancante: esegui `budget set-password`")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    # dietro un proxy HTTPS sulla stessa macchina (es. Caddy): cookie solo HTTPS e IP reale da X-Forwarded-For
    behind_proxy = bool(settings.section("web").get("behind_https_proxy", False))

    def client_ip(request: Request) -> str:
        if behind_proxy and request.client and request.client.host in ("127.0.0.1", "::1"):
            fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            if fwd:
                return fwd
        return request.client.host if request.client else "?"
    app.add_middleware(
        SessionMiddleware, secret_key=settings.session_secret, session_cookie="budget_session",
        max_age=REMEMBER_DAYS * 86400,   # la scadenza vera (12 ore o 30 giorni) è in session["exp"]
        same_site="strict", https_only=bool(settings.tls_cert) or behind_proxy,
    )
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["eur"] = lambda c, signed=False: format_eur(c, signed=signed)
    templates.env.filters["date_it"] = lambda d: f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d else ""
    templates.env.filters["dt_local"] = local_dt
    templates.env.globals["month_label"] = q.month_label
    templates.env.globals["today_iso"] = lambda: date.today().isoformat()
    templates.env.globals["shift_month"] = q.shift_month
    # voci di navigazione definite una volta sola: menu del Mac, barra a schede dell'iPhone, impostazioni
    templates.env.globals["MAIN_NAV"] = [("/", "Panoramica", "dashboard"), ("/movimenti", "Movimenti", "receipt-long"),
                                         ("/contanti", "Contanti", "payments"), ("/budget", "Budget", "savings"),
                                         ("/da-rivedere", "Da rivedere", "fact-check"), ("/report", "Report", "bar-chart")]
    templates.env.globals["TAB_NAV"] = [("/", "Panoramica", "dashboard"), ("/movimenti", "Movimenti", "receipt-long"),
                                        ("/contanti", "Contanti", "payments"), ("/budget", "Budget", "savings"),
                                        ("/report", "Report", "bar-chart")]
    templates.env.globals["SETTINGS_NAV"] = [
        ("Pianificazione", [("/budget/imposta", "Imposta budget", "tune", "#315cff"),
                            ("/ricorrenze", "Ricorrenze", "event-repeat", "#0e7c7e")]),
        ("Dati", [("/banca", "Banca", "account-balance", "#1f2937"), ("/importa", "Importa", "upload-file", "#64748b"),
                  ("/categorie", "Categorie", "category", "#b45309"), ("/regole", "Regole", "rule", "#7c3aed"),
                  ("/impostazioni/ai", "Uso AI", "bar-chart", "#0891b2")]),
        ("Account", [("/sicurezza", "Sicurezza", "shield", "#15803d")]),
    ]
    # versione dei file statici: cambia a ogni pubblicazione, così browser e app installate scaricano i file nuovi
    import hashlib as _hl
    _h = _hl.sha256()
    for _f in ("app.css", "app.js", "icons.svg", "traccia-icon.svg"):
        _p = HERE / "static" / _f
        if _p.exists():
            _h.update(_p.read_bytes())
    templates.env.globals["static_v"] = _h.hexdigest()[:10]
    max_upload = int(settings.section("import").get("max_upload_mb", 10)) * 1024 * 1024
    settings.ensure_dirs()
    with connect(settings.db_path) as c0:
        mig.migrate(c0, backup_dir=settings.backups_dir)

    # ------------------------------------------------------------- infrastruttura
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        # nessuna pagina in memoria, tranne le schede precaricate (vedi render): 5 minuti e con indirizzo «versionato»
        resp.headers["Cache-Control"] = "private, max-age=300" if getattr(request.state, "cacheable", False) else "no-store"
        return resp

    @app.exception_handler(PasswordUpgradeRequired)
    async def _upgrade_redirect(request: Request, exc: PasswordUpgradeRequired):
        return RedirectResponse("/sicurezza?forza=password", status_code=303)

    # errori generici: nessun dettaglio tecnico verso l'esterno
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        text = {403: "Operazione non consentita.", 404: "Pagina non trovata.", 405: "Operazione non consentita.",
                413: "Richiesta troppo grande."}.get(exc.status_code, "Richiesta non valida.")
        if request.headers.get("x-requested-with") == "fetch" or request.url.path.startswith("/api/"):
            return JSONResponse({"error": text}, status_code=exc.status_code)
        return Response(text, status_code=exc.status_code, media_type="text/plain; charset=utf-8")

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return Response("Richiesta non valida.", status_code=400, media_type="text/plain; charset=utf-8")

    @app.exception_handler(Exception)
    async def _server_error(request: Request, exc: Exception):
        log.exception("errore interno su %s", request.url.path)
        return Response("Si è verificato un errore.", status_code=500, media_type="text/plain; charset=utf-8")

    @app.exception_handler(LoginRequired)
    async def _login_redirect(request: Request, exc: LoginRequired):
        if request.headers.get("x-requested-with") == "fetch":
            return JSONResponse({"error": "sessione scaduta"}, status_code=401)
        return RedirectResponse("/login", status_code=303)

    def get_conn() -> Iterator:
        conn = connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def user(request: Request) -> bool:
        from budget.core.security import auth as _auth

        token = request.session.get("sid")
        conn = connect(settings.db_path)
        try:
            sess = _auth.get_session(conn, token)
            if sess and sess.stage == "active":
                _auth.touch_session(conn, sess.id, client_ip(request))
                weak = _auth.password_is_weak(conn)
            else:
                weak = False
        finally:
            conn.close()
        if not sess or sess.stage != "active":
            if request.method == "GET" and request.url.path.startswith("/banca"):
                request.session["next"] = request.url.path
            if sess is None:
                request.session.pop("sid", None)   # scaduta o revocata; una sessione in attesa della 2FA resta valida
            raise LoginRequired()
        request.state.auth_session_id = sess.id
        if weak and not request.url.path.startswith(("/sicurezza", "/logout")):
            raise PasswordUpgradeRequired()
        return True

    def csrf_token(request: Request) -> str:
        tok = request.session.get("csrf")
        if not tok:
            tok = secrets.token_urlsafe(32)
            request.session["csrf"] = tok
        return tok

    async def check_csrf(request: Request) -> None:
        sent = request.headers.get("x-csrf-token")
        if sent is None:
            form = await request.form()
            sent = form.get("csrf")
        if not sent or not hmac.compare_digest(str(sent), request.session.get("csrf", "")):
            raise HTTPException(status_code=403, detail="token CSRF non valido")

    def nav_accounts() -> list[dict]:
        c = connect(settings.db_path)
        try:
            return [dict(r) for r in c.execute(
                "SELECT id, name, kind FROM accounts WHERE is_active=1 ORDER BY sort_order, id")]
        finally:
            c.close()

    def selected_account(request: Request) -> int | None:
        """Conto scelto nel selettore in alto. None = tutti i conti. Predefinito: il primo conto bancario."""
        accs = nav_accounts()
        sel = request.session.get("account_id")
        if sel == "all":
            return None
        if isinstance(sel, int) and any(a["id"] == sel for a in accs):
            return sel
        bank = next((a for a in accs if a["kind"] == "bank"), accs[0] if accs else None)
        return bank["id"] if bank else None

    def data_version(request: Request, sel) -> str:
        """Versione delle schede precaricate: cambia con i dati, il conto scelto, il tema e la sessione."""
        import hashlib as _hl
        c = connect(settings.db_path)
        try:   # firma del CONTENUTO dei dati (non la data del file: SQLite lo riscrive anche senza modifiche)
            sig = c.execute(
                "SELECT (SELECT COUNT(*) || ':' || IFNULL(MAX(updated_at),'') || ':' || IFNULL(SUM(amount_cents),0) FROM transactions),"
                " (SELECT COUNT(*) || ':' || IFNULL(MAX(id),0) || ':' || IFNULL(SUM(amount_cents),0) FROM balances),"
                " (SELECT COUNT(*) || ':' || IFNULL(SUM(amount_cents),0) FROM budgets),"
                " (SELECT IFNULL(MAX(updated_at),'') || ':' || COUNT(*) FROM recurring),"
                " (SELECT IFNULL(MAX(id),0) FROM sync_runs),"
                " (SELECT IFNULL(MAX(updated_at),'') || ':' || COUNT(*) FROM categories),"
                " (SELECT IFNULL(MAX(updated_at),'') || ':' || COUNT(*) FROM rules),"
                " (SELECT IFNULL(MAX(updated_at),'') FROM accounts),"
                " (SELECT COUNT(note) || ':' || IFNULL(SUM(LENGTH(note)),0) || ':' || IFNULL(SUM(category_id),0)"
                "  || ':' || IFNULL(SUM(needs_review),0) FROM transactions),"
                " (SELECT IFNULL(MAX(id),0) FROM audit_log)").fetchone()
        finally:
            c.close()
        return _hl.sha256(f"{request.state.auth_session_id}|{sel}|{request.cookies.get('theme')}|{tuple(sig)}"
                            .encode()).hexdigest()[:12]

    def render(request: Request, name: str, **ctx) -> HTMLResponse:
        prefetch = request.headers.get("x-prefetch") == "1"
        # il precaricamento non consuma i messaggi («Nota salvata»…): restano per la prossima pagina vera
        ctx.setdefault("flash", None if prefetch else request.session.pop("flash", None))
        theme = request.cookies.get("theme")
        base = {"csrf": csrf_token(request), "path": request.url.path,
                "theme": theme if theme in ("light", "dark") else "system"}
        if getattr(request.state, "auth_session_id", None):   # solo per chi ha superato password e 2FA
            sel = selected_account(request)
            base.update(nav_accounts=nav_accounts(), current_account=sel)
            c = connect(settings.db_path)
            try:   # numero «da rivedere» per il pallino sulla scheda Movimenti (iPhone)
                from budget.core import review as _rv
                base["review_counts"] = _rv.counts(c, sel)     # da confermare · da categorizzare
                base["review_n"] = base["review_counts"]["total"]
            finally:
                c.close()
            data_v = data_version(request, sel)
            base["data_v"] = data_v
            if (request.method == "GET" and request.query_params.get("_v") == data_v
                    and request.url.path in ("/", "/movimenti", "/contanti", "/budget", "/report")
                    and not ctx.get("flash")):
                request.state.cacheable = True
        return templates.TemplateResponse(request, name, {**base, **ctx})

    def flash(request: Request, msg: str, kind: str = "ok") -> None:
        request.session["flash"] = {"msg": msg, "kind": kind}

    def categories_flat(conn) -> list[dict]:
        out = []
        for p in q.category_tree(conn):
            out.append({"id": p["id"], "label": p["name"], "group": p["name"], "is_parent": True})
            out += [{"id": c["id"], "label": f"{p['name']} › {c['name']}", "group": p["name"], "is_parent": False}
                    for c in p["children"]]
        return out

    # ------------------------------------------------------------- login

    @app.get("/impostazioni", response_class=HTMLResponse, dependencies=[Depends(user)])
    def settings_page(request: Request):
        """Impostazioni come pagina (su iPhone); sul Mac restano anche nel pannello laterale."""
        return render(request, "settings_page.html")

    @app.get("/impostazioni/ai", response_class=HTMLResponse, dependencies=[Depends(user)])
    def ai_usage_page(request: Request, month: str = "", conn=Depends(get_conn)):
        """Uso dell'AI: stato, tetti, contatori. Stessi dati di GET /api/v1/ai/usage."""
        from budget.core import ai_guard
        from budget.core.categorize import ai as _ai
        from budget.web.charts import ai_days_svg
        m = month if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or "") else None
        d = ai_guard.report(conn, _ai.ai_settings(settings), bool(settings.get("BUDGET_GEMINI_API_KEY")), month=m)
        d["excluded"] = _ai.excluded_counts(conn)
        this = ai_guard.quota_day()[:7]
        return render(request, "ai_usage.html", d=d, title="Uso AI", chart=ai_days_svg(d["month"]["days"], d["today"]["cap"]),
                      prev_month=q.shift_month(d["month"]["month"], -1),
                      next_month=q.shift_month(d["month"]["month"], 1) if d["month"]["month"] < this else None)

    @app.post("/tema", dependencies=[Depends(user), Depends(check_csrf)])
    def set_theme(request: Request, theme: str = Form(...), back: str = Form("/")):
        """Tema chiaro / scuro / come il sistema: un cookie per dispositivo, letto dal server (niente lampeggio)."""
        target = back if back.startswith("/") and not back.startswith("//") else "/"
        resp = RedirectResponse(target, status_code=303)
        if theme in ("light", "dark"):
            resp.set_cookie("theme", theme, max_age=365 * 86400, httponly=True, samesite="strict",
                            secure=bool(settings.tls_cert) or behind_proxy)
        else:
            resp.delete_cookie("theme")
        return resp

    @app.post("/conto", dependencies=[Depends(user), Depends(check_csrf)])
    def choose_account(request: Request, account_id: str = Form(...), back: str = Form("/")):
        if account_id == "all":
            request.session["account_id"] = "all"
        elif account_id.isdigit() and any(a["id"] == int(account_id) for a in nav_accounts()):
            request.session["account_id"] = int(account_id)
        target = back if back in ACCOUNT_PAGES else "/"
        return RedirectResponse(target, status_code=303)

    # ------------------------------------------------------------- dashboard
    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(user)])
    def dashboard(request: Request, month: str | None = None, conn=Depends(get_conn)):
        acc_id = selected_account(request)
        month = month or q.latest_month(conn, acc_id)
        bals = acc.balances(conn)
        shown = [b for b in bals if b.id == acc_id] if acc_id else bals
        totals = q.monthly_totals(conn, month, 12, account_id=acc_id)
        cur, prev = totals[-1], totals[-2]
        cats = q.spend_by_category(conn, month, account_id=acc_id)
        prev_cats = {c.category_id: c.amount_cents
                     for c in q.spend_by_category(conn, q.shift_month(month, -1), account_id=acc_id)}
        cat_max = max([c.amount_cents for c in cats] + [1])
        slots = q.category_color_slots(conn, month, acc_id)
        acc_q = f"&account={acc_id}" if acc_id else ""
        cat_total = sum(c.amount_cents for c in cats) or 1
        donut_rows, other = [], 0
        for c in cats:
            if c.category_id in slots:
                donut_rows.append({"label": c.name, "cents": c.amount_cents, "slot": slots[c.category_id],
                                   "href": f"/movimenti?month={month}{acc_q}&category={c.category_id}&tipo=uscite"})
            else:
                other += c.amount_cents
        if other:
            donut_rows.append({"label": "Altro", "cents": other, "slot": None,
                               "href": f"/movimenti?month={month}{acc_q}&tipo=uscite"})
        for r in donut_rows:
            r["pct"] = round(r["cents"] * 100 / cat_total)
            r["tip"] = f"{r['label']}: {format_eur(r['cents'])} ({r['pct']}%)"
        from budget.web.charts import donut_svg
        donut = donut_svg(donut_rows) if donut_rows else ""
        from budget.core.planning.budgets import budget_status
        from budget.core.planning.forecast import month_end_forecast

        this_month = date.today().strftime("%Y-%m")
        from budget.core import cards as _cards
        is_card = bool(acc_id) and any(b.id == acc_id and b.kind == "card" for b in bals)
        forecast = month_end_forecast(conn, acc_id) if month == this_month and not is_card else None
        # acquisti della carta non ancora addebitati: sulla carta stessa, sul conto di addebito e su «Tutti i conti»
        card_due = _cards.pending(conn, acc_id) if is_card else _cards.pending_for(conn, acc_id)
        budgets = budget_status(conn, month, acc_id)
        from budget.services import bank_status_line

        return render(
            request, "dashboard.html", forecast=forecast, budgets=budgets[:6], card_due=card_due, is_card=is_card,
            settle_cat=_cards.settlement_category_id(conn),
            sync=bank_status_line(conn, settings, acc_id), donut=donut, donut_rows=donut_rows, slots=slots, month=month, prev_month=q.shift_month(month, -1),
            next_month=q.shift_month(month, 1), balances=shown, total=acc.total_shown(shown),
            account=shown[0] if acc_id and shown else None,
            cur=cur, prev=prev, totals=totals, chart=income_expense_svg(totals, link_base="/?month=", current=month),
            chart_mobile=income_expense_svg(totals[-6:], width=380, height=230, link_base="/?month=", current=month),
            cats=cats, prev_cats=prev_cats, cat_max=cat_max, review=q.review_count(conn, acc_id),
            data_months=",".join(q.months_with_data(conn, acc_id)), this_month=date.today().strftime("%Y-%m"),
        )

    # ------------------------------------------------------------- movimenti
    def _tx_filters(month, account, category, text, review, tipo=None):
        return dict(month=month or None, account_id=int(account) if account else None,
                    category_id=int(category) if category else None, q=(text or "").strip() or None,
                    review_only=bool(review),
                    direction={"entrate": "in", "uscite": "out"}.get(tipo or ""))

    PER_CHOICES = {"25": 25, "50": 50, "100": 100, "tutte": 1000}

    def _per(request: Request, per: str | None) -> tuple[str, bool]:
        """Righe per pagina: dal filtro (e allora si ricorda nel dispositivo) o dalla scelta precedente; di base 50."""
        if per in PER_CHOICES:
            return per, True
        c_ = request.cookies.get("per_page")
        return (c_ if c_ in PER_CHOICES else "50"), False

    def _tx_page(request: Request, conn, f: dict, sort: str, desc: bool, per: str | None, offset: int,
                 frag: str | None, more_base: str, ctx: dict):
        """Elenco a pagine: conteggio e totale su TUTTI i filtrati, righe da offset; frag=rows = solo le righe nuove."""
        per_key, explicit = _per(request, per)
        n = PER_CHOICES[per_key]
        offset = max(0, offset)
        total_n, total_sum = q.count_transactions(conn, **f)
        rows = q.list_transactions(conn, limit=n, offset=offset, sort=sort, desc=desc, **f)
        shown = offset + len(rows)
        next_offset = shown if (shown < total_n and per_key != "tutte") else None
        if frag == "rows":
            resp = render(request, "_txrows.html", rows=rows)
            resp.headers["X-Next-Offset"] = str(next_offset or "")
            resp.headers["X-Shown"] = str(shown)
            return resp
        resp = render(request, "transactions.html", rows=rows, f=f, sort=sort, desc=desc, total_n=total_n,
                      total_sum=total_sum, shown=shown, next_offset=next_offset, per_key=per_key, per_n=n,
                      more_base=more_base, categories=categories_flat(conn), **ctx)
        if explicit:
            resp.set_cookie("per_page", per_key, max_age=365 * 86400, httponly=True, samesite="strict",
                            secure=bool(settings.tls_cert) or behind_proxy)
        return resp

    @app.get("/movimenti", response_class=HTMLResponse, dependencies=[Depends(user)])
    def transactions(request: Request, month: str | None = None, account: str | None = None,
                     category: str | None = None, text: str | None = None, review: str | None = None,
                     tipo: str | None = None, format: str | None = None, sort: str = "data", dir: str = "desc",
                     per: str | None = None, offset: int = 0, frag: str | None = None,
                     conn=Depends(get_conn)):
        if account is None:
            sel = selected_account(request)
            account = str(sel) if sel else ""
        if month is None and format is None:   # senza mese: il più recente (non «tutti»: pagina leggera); «Tutti i mesi» = month=
            month = q.latest_month(conn, int(account) if account and account.isdigit() else None)
        f = _tx_filters(month, account, category, text, review, tipo)
        sort = sort if sort in q.TX_SORTS else "data"
        desc = dir != "asc"
        if format in ("csv", "xlsx"):
            rows = prepare_tx_rows(q.list_transactions(conn, limit=None, sort=sort, desc=desc, **f))
            name = f"movimenti-{month or 'tutti'}.{format}"
            if format == "csv":
                return Response(to_csv(q.TX_COLUMNS, rows), media_type="text/csv; charset=utf-8",
                                headers={"Content-Disposition": f'attachment; filename="{name}"'})
            return Response(to_xlsx(q.TX_COLUMNS, rows, "Movimenti"),
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        title = {"in": "Entrate", "out": "Uscite"}.get(f["direction"], "Movimenti")
        if f["month"]:
            title += f" {q.month_label(f['month'])}"
        # filtri correnti (senza "format") per i pulsanti di esportazione; il conto scelto è sempre esplicito
        raw = [(k, v) for k, v in request.query_params.multi_items() if k not in ("format", "account", "offset", "frag", "_v")]
        raw.append(("account", str(f["account_id"] or "")))
        base_q = [(k, v) for k, v in raw if k not in ("sort", "dir")]   # per i link di ordinamento
        from urllib.parse import urlencode as _ue
        month_base = "/movimenti?" + _ue([(k, v) for k, v in raw if k != "month"]) + "&month="
        sel = selected_account(request)
        mismatch = None
        if sel and f["account_id"] != sel:
            mismatch = {"id": sel, "name": next((a["name"] for a in nav_accounts() if a["id"] == sel), "")}
        from budget.core.cards import settled_card_ids
        hidden_cards = [a for a in nav_accounts() if a["id"] in settled_card_ids(conn)] if f["account_id"] is None else []
        more_base = "/movimenti?" + _ue([(k, v) for k, v in raw if k != "per"] + [("per", _per(request, per)[0])])
        return _tx_page(request, conn, f, sort, desc, per, offset, frag, more_base, dict(
            raw=raw, tipo=tipo or "", hidden_cards=hidden_cards, base_q=base_q, mismatch=mismatch, month_base=month_base,
            data_months=",".join(q.months_with_data(conn, f["account_id"])), this_month=date.today().strftime("%Y-%m"),
            accounts=conn.execute("SELECT id, name FROM accounts ORDER BY sort_order").fetchall(), title=title))

    @app.get("/da-rivedere", response_class=HTMLResponse, dependencies=[Depends(user)])
    def review(request: Request, sort: str = "data", dir: str = "desc", per: str | None = None, offset: int = 0,
               frag: str | None = None, vista: str = "esercenti", sezione: str | None = None, conn=Depends(get_conn)):
        from urllib.parse import urlencode as _ue
        from budget.core import review as rv
        acc_id = selected_account(request)
        cnt = rv.counts(conn, acc_id)
        # due sezioni: «Da confermare» (c'è una proposta) e «Da categorizzare»; all'apertura la prima se ha elementi
        sec = SECTION_NAMES.get(sezione or "") or rv.default_section(cnt)
        if vista != "movimenti" and frag is None:
            return _review_merchants(request, conn, acc_id, max(0, offset), sec, cnt)
        sort = sort if sort in q.TX_SORTS else "data"
        f = {"review_only": True, "account_id": acc_id, "extra_sql": rv.section_sql(conn, sec)}
        more_base = "/da-rivedere?" + _ue([("sezione", SECTION_SLUGS[sec]), ("vista", "movimenti"), ("sort", sort),
                                           ("dir", dir), ("per", _per(request, per)[0])])
        return _tx_page(request, conn, f, sort, dir != "asc", per, offset, frag, more_base, dict(
            raw={}, base_q=[], accounts=[], title="Da rivedere", review_page=True, section=sec, sec_slug=SECTION_SLUGS[sec],
            vista="movimenti", cards_total=rv.cards(conn, acc_id, sec, 0, 0)[1] if frag is None else 0,
            undo=rv.pending_undo(conn)))

    SECTION_NAMES = {"conferma": "confirm", "categorizza": "categorize"}
    SECTION_SLUGS = {v: k for k, v in SECTION_NAMES.items()}

    REVIEW_PAGE = 40
    CONFIDENT = 0.9

    def _review_merchants(request: Request, conn, acc_id, offset: int, sec: str, cnt: dict):
        import json as _json
        import urllib.parse as _up
        from budget.core import review as rv
        groups, total = rv.cards(conn, acc_id, sec, REVIEW_PAGE, offset)
        back = "/da-rivedere?" + _up.urlencode([("sezione", SECTION_SLUGS[sec])] + ([("offset", offset)] if offset else []))
        for g in groups:
            g["item"] = _json.dumps({"kind": "rule", "key": g["key"], "dir": g["dir"]} if g["kind"] == "rule"
                                    else {"kind": "tx", "tx_id": g["tx_id"]}, ensure_ascii=False)
            g["search_url"] = "https://www.google.com/search?q=" + _up.quote_plus(" ".join(x for x in (g["key"], g["city"] or "") if x))
            g["mov_url"] = "/movimenti?" + _up.urlencode({"month": "", "text": g["key"], "review": "1",
                                                          "tipo": "uscite" if g["dir"] == "out" else "entrate"})
            if g["tx_id"]:
                g["mov_url"] = f"/movimenti/{g['tx_id']}"
        n_conf = len(q.confident_proposals(conn, CONFIDENT)) if sec == "confirm" else 0
        tx_total = conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1" + (" AND account_id=?" if acc_id else ""),
                                (acc_id,) if acc_id else ()).fetchone()[0]
        no_key = conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1 AND merchant_key IS NULL AND source != 'system'"
                              + (" AND account_id=?" if acc_id else ""), (acc_id,) if acc_id else ()).fetchone()[0]
        from budget.core.categorize import ai as _ai
        ai_cfg = _ai.ai_settings(settings)
        ai_info = {"enabled": ai_cfg["enabled"], "grounding": ai_cfg["grounding"], "use": _ai.usage(conn),
                   "calls": ai_cfg["daily_calls"], "searches": ai_cfg["daily_searches"],
                   "key": bool(settings.get("BUDGET_GEMINI_API_KEY"))}
        return render(request, "review_merchants.html", groups=groups, total=total, offset=offset, page=REVIEW_PAGE, ai=ai_info,
                      tx_total=tx_total, no_key=no_key if sec == "categorize" else 0, n_confident=n_conf, confident=CONFIDENT,
                      section=sec, sec_slug=SECTION_SLUGS[sec], vista="esercenti", cards_total=total, back=back,
                      undo=rv.pending_undo(conn),
                      categories=[c for c in categories_flat(conn) if not c["is_parent"]], title="Da rivedere",
                      current_account_id=acc_id)

    def _mixed_message(applied: int, direction: str) -> str:
        return (f"{applied} {'movimento categorizzato' if applied == 1 else 'movimenti categorizzati'}"
                f" (solo le {'uscite' if direction == 'out' else 'entrate'} da rivedere: questo esercente ha sia entrate"
                " sia uscite, quindi la scelta non vale per i prossimi movimenti).")

    def _back(back: str, default: str = "/da-rivedere") -> str:
        return back if back.startswith("/") and not back.startswith("//") else default

    @app.post("/esercenti/salva", dependencies=[Depends(user), Depends(check_csrf)])
    def merchant_save(request: Request, key: str = Form(...), category_id: str = Form(""), brand: str = Form(""),
                      back: str = Form(""), dir: str = Form(""), conn=Depends(get_conn)):
        from budget.core.categorize.engine import categorize_direction, key_is_mixed, merchant_rule, save_merchant_rule
        if not category_id.isdigit():
            flash(request, "Scegli una categoria.", "err")
            return RedirectResponse(_back(back), status_code=303)
        brand = " ".join(brand.split())[:80] or None
        if dir in ("in", "out") and key_is_mixed(conn, key):
            # esercente con entrate e uscite: la scelta vale solo per i movimenti da rivedere di questo verso
            with transaction(conn):
                res = categorize_direction(conn, key, dir, int(category_id))
            flash(request, _mixed_message(res.applied, dir))
            return RedirectResponse(_back(back), status_code=303)
        with transaction(conn):
            prop = merchant_rule(conn, key, confirmed_only=False)
            res = save_merchant_rule(conn, key, category_id=int(category_id), brand=brand,
                                     activity=prop["activity"] if prop is not None else None,
                                     reason=("corretta da te" if prop is not None and prop["source"] == "ai" else None))
        flash(request, f"«{brand or key}»: {res.applied} {'movimento categorizzato' if res.applied == 1 else 'movimenti categorizzati'}"
              + (f" ({res.skipped_user} scelti a mano lasciati com'erano)" if res.skipped_user else "") + ". Vale anche per i prossimi.")
        return RedirectResponse(_back(back), status_code=303)

    @app.post("/esercenti/conferma", dependencies=[Depends(user), Depends(check_csrf)])
    def merchant_confirm(request: Request, key: str = Form(...), back: str = Form(""), dir: str = Form(""),
                         conn=Depends(get_conn)):
        from budget.core.categorize.engine import categorize_direction, key_is_mixed, merchant_rule, save_merchant_rule
        with transaction(conn):
            prop = merchant_rule(conn, key, confirmed_only=False)
            if prop is None or not prop["category_id"]:
                flash(request, "Nessuna proposta valida da confermare: scegli la categoria.", "err")
                return RedirectResponse(_back(back), status_code=303)
            if dir in ("in", "out") and key_is_mixed(conn, key):
                res = categorize_direction(conn, key, dir, prop["category_id"])
                flash(request, _mixed_message(res.applied, dir))
                return RedirectResponse(_back(back), status_code=303)
            res = save_merchant_rule(conn, key, category_id=prop["category_id"], brand=prop["brand"], activity=prop["activity"])
        flash(request, f"Confermato «{prop['brand'] or key}»: {res.applied} movimenti categorizzati.")
        return RedirectResponse(_back(back), status_code=303)

    @app.post("/esercenti/conferma-sicure", dependencies=[Depends(user), Depends(check_csrf)])
    def merchant_confirm_confident(request: Request, back: str = Form(""), conn=Depends(get_conn)):
        from budget.core.categorize.engine import save_merchant_rule
        keys = moved = 0
        with transaction(conn):
            for p in q.confident_proposals(conn, CONFIDENT):
                moved += save_merchant_rule(conn, p["merchant_key"], category_id=p["category_id"], brand=p["brand"],
                                            activity=p["activity"]).applied
                keys += 1
        flash(request, f"Confermate {keys} proposte con confidenza almeno {CONFIDENT:.1f}".replace(".", ",")
              + f": {moved} movimenti categorizzati.")
        return RedirectResponse(_back(back), status_code=303)

    @app.post("/esercenti/conferma-selezionati", dependencies=[Depends(user), Depends(check_csrf)])
    async def merchant_confirm_many(request: Request, conn=Depends(get_conn)):
        """Conferma in blocco le proposte selezionate in «Da confermare» (si può annullare per qualche minuto)."""
        import json as _json
        from budget.core import review as rv
        form = await request.form()
        items = []
        for raw in form.getlist("item"):
            try:
                it = _json.loads(raw)
            except ValueError:
                continue
            if isinstance(it, dict):
                items.append(it)
        back = _back(str(form.get("back") or ""), "/da-rivedere?sezione=conferma")
        if not items:
            flash(request, "Nessuna proposta selezionata.", "err")
            return RedirectResponse(back, status_code=303)
        with transaction(conn):
            res = rv.confirm_items(conn, items, selected_account(request))
        flash(request, _many_message(res), "ok" if res["merchants"] else "err")
        return RedirectResponse(back, status_code=303)

    def _many_message(res: dict) -> str:
        if not res["merchants"]:
            return "Nessuna proposta confermata: non erano più in attesa."
        return (f"{'Confermata 1 proposta' if res['merchants'] == 1 else 'Confermate %d proposte' % res['merchants']}: "
                f"{res['movements']} {'movimento categorizzato' if res['movements'] == 1 else 'movimenti categorizzati'}"
                + (f" ({res['skipped']} non più in attesa, saltate)" if res["skipped"] else "") + ".")

    @app.post("/esercenti/annulla-conferma", dependencies=[Depends(user), Depends(check_csrf)])
    def merchant_confirm_undo(request: Request, back: str = Form(""), conn=Depends(get_conn)):
        from budget.core import review as rv
        with transaction(conn):
            res = rv.undo_last(conn)
        if res is None:
            flash(request, "Non c'è più nulla da annullare: sono passati troppi minuti.", "err")
        else:
            flash(request, f"Conferma annullata: {res['restored']} "
                           f"{'movimento è tornato' if res['restored'] == 1 else 'movimenti sono tornati'} da confermare"
                           + (f" ({res['kept']} cambiati nel frattempo, lasciati com'erano)" if res["kept"] else "") + ".")
        return RedirectResponse(_back(back, "/da-rivedere?sezione=conferma"), status_code=303)

    @app.post("/movimenti/{tx_id}/categoria", dependencies=[Depends(user), Depends(check_csrf)])
    async def change_category(tx_id: int, request: Request, conn=Depends(get_conn)):
        is_form = not (request.headers.get("content-type") or "").startswith("application/json")
        body = dict(await request.form()) if is_form else await request.json()
        try:
            with transaction(conn):
                tx = set_category(conn, tx_id, int(body["category_id"]))
                prop = propose_rule(conn, tx_id)
        except (TxError, KeyError, ValueError) as exc:
            if is_form:   # dettaglio senza JavaScript
                flash(request, f"Categoria non salvata: {exc}", "err")
                return RedirectResponse(f"/movimenti/{tx_id}", status_code=303)
            return JSONResponse({"error": str(exc)}, status_code=400)
        if is_form:
            flash(request, "Categoria salvata.")
            back = str(body.get("back") or "")
            return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else f"/movimenti/{tx_id}",
                                    status_code=303)
        return {"ok": True, "kind": tx["kind"], "proposal": prop.as_dict() if prop else None}

    SOURCE_LABELS = {"enablebanking": "banca, sincronizzazione automatica", "mps_xlsx": "export Excel della banca",
                     "mps_csv": "export CSV della banca", "web": "contanti, inserito dall'app", "imessage": "contanti, da iMessage",
                     "inbox": "contanti, da Comandi rapidi", "api": "contanti, da Comandi rapidi",
                     "reconcile": "riconciliazione contanti", "system": "creato dall'app"}
    CATSRC_LABELS = {"user": "scelta tua", "rule": "regola", "system": "automatica", "llm": "proposta automatica",
                     "none": "non ancora categorizzato"}
    KIND_LABELS = {"expense": "spesa", "income": "entrata", "transfer": "trasferimento (non conta come spesa)",
                   "adjustment": "rettifica"}

    def _tx_detail(conn, tx_id: int) -> dict | None:
        t = conn.execute(
            "SELECT t.*, a.name account, a.kind account_kind,"
            " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category_path"
            " FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id WHERE t.id=?",
            (tx_id,)).fetchone()
        if not t:
            return None
        d = dict(t)
        r = conn.execute("SELECT field, match_type, pattern FROM rules WHERE id=?", (t["rule_id"],)).fetchone() if t["rule_id"] else None
        pat = (r["pattern"][:40] + "…") if r and len(r["pattern"]) > 40 else (r["pattern"] if r else "")
        d["rule_text"] = (f"{FIELD_LABELS.get(r['field'], r['field'])} {MATCH_LABELS.get(r['match_type'], r['match_type'])}"
                          f" «{pat}»") if r else None
        d["source_label"] = SOURCE_LABELS.get(t["source"], t["source"])
        d["catsrc_label"] = CATSRC_LABELS.get(t["category_source"], t["category_source"])
        d["kind_label"] = KIND_LABELS.get(t["kind"], t["kind"])
        from budget.core.off_totals import is_off_totals
        d["off_totals"] = is_off_totals(conn, t["category_id"]) and t["kind"] != "transfer"
        if d["off_totals"]:
            d["kind_label"] = "fuori dai totali (non conta in entrate, uscite e budget; conta nel saldo)"
        b = conn.execute("SELECT filename FROM import_batches WHERE id=?", (t["import_batch_id"],)).fetchone() if t["import_batch_id"] else None
        d["batch_file"] = b["filename"] if b else None
        d["enrich"] = conn.execute("SELECT provider, merchant, description FROM enrichments WHERE matched_tx_id=? LIMIT 1",
                                   (tx_id,)).fetchone()
        # addebito del servizio (PayPal) non abbinato: abbinamento possibile da confermare e pagamenti tra cui scegliere
        from budget.core.banking.enrich import candidates as _cands
        d["enrich_candidates"] = _cands(conn, tx_id) if not d["enrich"] else {"provider": None, "suggested": None, "options": []}
        from budget.core.categorize.merchants import company_of
        from budget.core.mcc import mcc_label
        d["company"], d["store"] = company_of(conn, d) if t["source"] != "system" else (None, None)
        mr = conn.execute("SELECT * FROM merchant_rules WHERE merchant_key=?", (t["merchant_key"],)).fetchone() if t["merchant_key"] else None
        d["mrule"] = dict(mr) if mr else None
        if mr and mr["status"] == "confermata" and t["category_source"] == "rule" and not t["rule_id"]:
            d["rule_text"] = f"esercente «{mr['brand'] or mr['merchant_key']}»" 
        d["mcc_label"] = mcc_label(t["mcc"]) if "mcc" in t.keys() else None
        d["op_kind"] = t["op_kind"]
        if d["company"]:
            import urllib.parse as _up
            d["search_url"] = "https://www.google.com/search?q=" + _up.quote_plus(
                " ".join(x for x in (d["company"], t["location"] or "") if x))
        return d

    @app.get("/movimenti/{tx_id}", response_class=HTMLResponse, dependencies=[Depends(user)])
    def tx_detail(request: Request, tx_id: int, frag: int = 0, conn=Depends(get_conn)):
        d = _tx_detail(conn, tx_id)
        if not d:
            raise HTTPException(404, "movimento non trovato")
        return render(request, "_txdetail.html" if frag else "tx_detail.html", t=d, categories=categories_flat(conn))

    @app.post("/movimenti/{tx_id}/abbina", dependencies=[Depends(user), Depends(check_csrf)])
    def tx_link_enrichment(request: Request, tx_id: int, enrichment_id: str = Form(""), back: str = Form(""),
                           conn=Depends(get_conn)):
        """Abbinamento a un pagamento PayPal confermato o scelto a mano (mai applicato da solo)."""
        from budget.core.banking.enrich import link

        ok = False
        if enrichment_id.isdigit():
            with transaction(conn):
                ok = link(conn, tx_id, int(enrichment_id))
        flash(request, "Movimento abbinato al pagamento: ora ha il nome dell'esercente." if ok
              else "Abbinamento non riuscito: il pagamento non è più disponibile.", "ok" if ok else "err")
        target = back if back.startswith("/") and not back.startswith("//") else f"/movimenti/{tx_id}"
        return RedirectResponse(target, status_code=303)

    @app.post("/movimenti/{tx_id}/negozio", dependencies=[Depends(user), Depends(check_csrf)])
    def tx_store(request: Request, tx_id: int, store: str = Form(""), category_id: str = Form(""),
                 back: str = Form(""), conn=Depends(get_conn)):
        from budget.core.categorize.merchants import MerchantError, name_merchant
        from budget.core.transactions import TxError

        try:
            with transaction(conn):
                r = name_merchant(conn, tx_id, store, int(category_id) if category_id.isdigit() else None)
        except (MerchantError, TxError, RuleError, ValueError) as exc:
            flash(request, f"Nome non salvato: {exc}", "err")
        else:
            n = r["renamed"]
            msg = f"«{r['company']}» ora si chiama «{r['store']}»: {n} {'movimento' if n == 1 else 'movimenti'}"
            if r["categorized"]:
                msg += f", {r['categorized']} con la nuova categoria (anche i prossimi)"
            flash(request, msg + ".")
        target = back if back.startswith("/") and not back.startswith("//") else f"/movimenti/{tx_id}"
        return RedirectResponse(target, status_code=303)

    @app.post("/movimenti/{tx_id}/nota", dependencies=[Depends(user), Depends(check_csrf)])
    def tx_note(request: Request, tx_id: int, note: str = Form(""), back: str = Form(""), conn=Depends(get_conn)):
        text = " ".join(note.split())[:500] or None
        with transaction(conn):
            n = conn.execute("UPDATE transactions SET note=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                             (text, tx_id)).rowcount
        if not n:
            raise HTTPException(404, "movimento non trovato")
        flash(request, "Nota salvata." if text else "Nota cancellata.")
        target = back if back.startswith("/") and not back.startswith("//") else f"/movimenti/{tx_id}"
        return RedirectResponse(target, status_code=303)

    @app.post("/movimenti/{tx_id}/annulla-abbinamento", dependencies=[Depends(user), Depends(check_csrf)])
    def undo_enrichment(tx_id: int, conn=Depends(get_conn)):
        from budget.core.banking.enrich import undo

        with transaction(conn):
            ok = undo(conn, tx_id)
        if not ok:
            return JSONResponse({"error": "nessun abbinamento da annullare"}, status_code=400)
        t = conn.execute("SELECT description_clean, bank_category, category_id FROM transactions WHERE id=?",
                         (tx_id,)).fetchone()
        return {"ok": True, "description": t["description_clean"] or t["bank_category"] or "",
                "category_id": t["category_id"]}

    @app.post("/movimenti/{tx_id}/da-rivedere", dependencies=[Depends(user), Depends(check_csrf)])
    def back_to_review(tx_id: int, conn=Depends(get_conn)):
        from budget.core.transactions import add_review

        with transaction(conn):
            n = conn.execute("UPDATE transactions SET needs_review=1 WHERE id=? AND source != 'system'", (tx_id,)).rowcount
            if n:
                add_review(conn, "tx_category", tx_id, "rimesso da rivedere")
        if not n:
            return JSONResponse({"error": "movimento non trovato"}, status_code=400)
        return {"ok": True}

    @app.post("/regole/da-proposta", dependencies=[Depends(user), Depends(check_csrf)])
    async def rule_from_proposal(request: Request, conn=Depends(get_conn)):
        b = await request.json()
        try:
            with transaction(conn):
                rid, applied = create_rule(
                    conn, field=b["field"], match_type=b["match_type"], pattern=b["pattern"],
                    category_id=int(b["category_id"]), direction=b.get("direction", "any"),
                    origin="learned", created_from_tx_id=int(b["tx_id"]))
        except (RuleError, KeyError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return {"ok": True, "rule_id": rid, "applied": applied}


    # ------------------------------------------------------------- contanti
    @app.get("/contanti", response_class=HTMLResponse, dependencies=[Depends(user)])
    def cash_page(request: Request, conn=Depends(get_conn)):
        from budget.core.cash.ingest import cash_account_id
        from budget.core.cash.reconcile import computed_balance

        acc_id = cash_account_id(conn)
        rows = q.list_transactions(conn, account_id=acc_id, limit=50)
        recs = conn.execute("SELECT * FROM reconciliations WHERE account_id=? ORDER BY at DESC LIMIT 10",
                            (acc_id,)).fetchall()
        errors = conn.execute("SELECT * FROM inbox_files WHERE status='error' ORDER BY id DESC LIMIT 10").fetchall()
        return render(request, "cash.html", rows=rows, recs=recs, errors=errors, cash_id=acc_id,
                      balance=computed_balance(conn, acc_id, "9999-12-31"),
                      categories=[c for c in categories_flat(conn) if not c["is_parent"]])

    @app.post("/contanti", dependencies=[Depends(user), Depends(check_csrf)])
    def cash_add(request: Request, action: str = Form(...), text: str = Form(""), amount: str = Form(""),
                 category: str = Form(""), conn=Depends(get_conn)):
        import uuid
        from datetime import datetime as _dt

        from budget.core.cash.ingest import CashEntryError, ingest_entry, parse_entry

        now = _dt.now().astimezone()
        entry = {"v": 1, "id": f"web-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}",
                 "type": "reconcile" if action == "reconcile" else "expense",
                 "text": text if action != "reconcile" else None,
                 "amount": amount if action == "reconcile" else None,
                 "category": category or None, "occurred_at": now.isoformat(timespec="seconds"), "source": "web"}
        try:
            with transaction(conn):
                res = ingest_entry(conn, parse_entry(entry, now), today=now.date())
            flash(request, res.summary + (" · da rivedere" if res.needs_review else ""))
        except CashEntryError as exc:
            flash(request, f"Non registrato: {exc}", "err")
        return RedirectResponse("/contanti", status_code=303)


    # ------------------------------------------------------------- banca
    def _bank_view(conn):
        from datetime import datetime as _dt

        from budget.core.banking.service import days_left

        now = _dt.now().astimezone()
        conns = []
        for r in conn.execute("SELECT * FROM bank_connections ORDER BY id"):
            d = dict(r)
            d["days_left"] = days_left(r["valid_until"], now)
            d["enriched"] = conn.execute("SELECT COUNT(*) FROM enrichments WHERE connection_id=? AND matched_tx_id IS NOT NULL",
                                         (r["id"],)).fetchone()[0]
            d["enrich_total"] = conn.execute("SELECT COUNT(*) FROM enrichments WHERE connection_id=?", (r["id"],)).fetchone()[0]
            d["accounts"] = [dict(x) for x in conn.execute(
                "SELECT a.id, a.name, a.kind, b.enabled, b.label FROM bank_connection_accounts b"
                " JOIN accounts a ON a.id=b.account_id WHERE b.connection_id=? ORDER BY b.enabled DESC, a.id", (r["id"],))]
            conns.append(d)
        runs = conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 10").fetchall()
        gaps = conn.execute("SELECT * FROM coverage_gaps WHERE resolved_at IS NULL").fetchall()
        return conns, runs, gaps

    @app.get("/banca", response_class=HTMLResponse, dependencies=[Depends(user)])
    def bank_page(request: Request, conn=Depends(get_conn)):
        from budget.adapters.factory import bank_configured
        from budget.services import bank_quota_view, bank_settings

        conns, runs, gaps = _bank_view(conn)
        return render(request, "bank.html", conns=conns, runs=runs, gaps=gaps, configured=bank_configured(settings),
                      quota=bank_quota_view(conn, settings), auto_return=_auto_return(),
                      bank_name=bank_settings(settings)["aspsp_name"],
                      history_from=bank_settings(settings).get("history_from") or "")

    def _auto_return() -> bool:
        """Il ritorno dalla banca arriva da solo a questa app (redirect pubblico) o va incollato a mano?"""
        url = settings.get("BUDGET_EB_REDIRECT_URL") or ""
        return url.startswith("https://") and "localhost" not in url and "127.0.0.1" not in url

    def _bank_redirect(request: Request, conn, purpose: str, aspsp_name: str | None = None):
        from budget.core.banking.models import BankError
        from budget.core.banking.service import BankingError
        from budget.services import bank_start_auth

        try:
            url = bank_start_auth(conn, settings, purpose, aspsp_name)
        except (BankError, BankingError, ValueError) as exc:
            flash(request, f"Impossibile avviare l'autorizzazione: {exc}", "err")
            return RedirectResponse("/banca", status_code=303)
        request.session["bank_auth_started"] = True
        if request.method == "GET":
            return RedirectResponse(url, status_code=303)
        # dopo un POST, la CSP (form-action 'self') blocca il reindirizzamento verso un altro sito:
        # mostriamo una pagina con un normale link (navigazione GET) che apri con un clic
        return render(request, "bank_go.html", url=url, auto_return=_auto_return())

    @app.post("/banca/collega", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_link(request: Request, aspsp: str = Form(""), conn=Depends(get_conn)):
        allowed = {"", "PayPal"}
        return _bank_redirect(request, conn, "link", aspsp if aspsp in allowed and aspsp else None)

    @app.get("/banca/rinnova", dependencies=[Depends(user)])
    def bank_renew(request: Request, c: int | None = None, conn=Depends(get_conn)):
        # link delle notifiche: un clic e si arriva alla banca (dopo l'eventuale login)
        row = conn.execute("SELECT aspsp_name FROM bank_connections WHERE id=?", (c,)).fetchone() if c else None
        return _bank_redirect(request, conn, "renew", row["aspsp_name"] if row else None)

    def _complete(request: Request, conn, callback: str):
        from budget.core.banking.models import BankError
        from budget.core.banking.service import BankingError
        from budget.services import bank_complete_auth

        try:
            res = bank_complete_auth(conn, settings, callback)
        except (BankError, BankingError, ValueError) as exc:
            flash(request, f"Autorizzazione non completata: {exc}", "err")
            return RedirectResponse("/banca", status_code=303)
        msg = f"Collegato: {', '.join(res.accounts)}. Consenso valido fino al {(res.valid_until or '?')[:10]}."
        if res.history_ready:
            msg += " Ora scarica lo storico (si può fare una sola volta)."
        for m in res.messages:
            msg += " " + m
        flash(request, msg)
        return RedirectResponse("/banca", status_code=303)

    @app.post("/banca/ritorno", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_callback_paste(request: Request, callback_url: str = Form(...), conn=Depends(get_conn)):
        return _complete(request, conn, callback_url)

    @app.get("/enablebanking/callback", dependencies=[Depends(user)])
    def bank_callback_direct(request: Request, conn=Depends(get_conn)):
        return _complete(request, conn, "?" + request.url.query)

    @app.post("/banca/storico", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_history(request: Request, conferma: str = Form(""), date_from: str = Form(""), conn=Depends(get_conn)):
        from datetime import date as _date

        from budget.adapters.factory import build_bank_client, build_session_store
        from budget.core.banking.models import BankError
        from budget.core.banking.service import BankingError, run_history

        if conferma.strip().upper() != "SCARICA":
            flash(request, "Per sicurezza scrivi SCARICA nel campo di conferma.", "err")
            return RedirectResponse("/banca", status_code=303)
        row = conn.execute("SELECT id FROM bank_connections ORDER BY id LIMIT 1").fetchone()
        try:
            df = _date.fromisoformat(date_from) if date_from.strip() else None
            r = run_history(conn, build_bank_client(settings, conn, "history"), build_session_store(settings), row["id"], _date.today(), df)
            flash(request, f"Storico scaricato: {r.counts.new} nuovi movimenti, {r.counts.linked} collegati a quelli "
                           f"già importati da Excel, {r.counts.duplicate} già presenti.")
        except (BankError, BankingError, ValueError, TypeError) as exc:
            flash(request, f"Storico non completato: {exc}. Se si è interrotto a metà, riprova: riparte da dove era arrivato.", "err")
        return RedirectResponse("/banca", status_code=303)

    @app.post("/banca/salta-storico", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_skip_history(request: Request, conn=Depends(get_conn)):
        from budget.core.banking.service import skip_history

        row = conn.execute("SELECT id FROM bank_connections ORDER BY id LIMIT 1").fetchone()
        if row:
            with transaction(conn):
                skip_history(conn, row["id"])
            flash(request, "Storico saltato. La sincronizzazione copre gli ultimi 89 giorni.")
        return RedirectResponse("/banca", status_code=303)

    @app.post("/banca/conto/{account_id}", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_toggle_account(request: Request, account_id: int, enabled: str = Form(...), conn=Depends(get_conn)):
        from budget.core.banking.service import set_account_enabled

        row = conn.execute("SELECT connection_id FROM bank_connection_accounts WHERE account_id=?", (account_id,)).fetchone()
        if row:
            with transaction(conn):
                set_account_enabled(conn, row["connection_id"], account_id, enabled == "1")
            flash(request, "Conto " + ("attivato: verrà sincronizzato da ora (ultimi 89 giorni)." if enabled == "1"
                                       else "disattivato: non verrà più sincronizzato."))
        return RedirectResponse("/banca", status_code=303)

    @app.post("/banca/sincronizza", dependencies=[Depends(user), Depends(check_csrf)])
    def bank_sync_now(request: Request, conn=Depends(get_conn)):
        from budget.adapters.factory import build_notifiers
        from budget.services import run_bank_sync

        try:
            psu = {"Psu-Ip-Address": client_ip(request),
                   "Psu-User-Agent": request.headers.get("user-agent", "")[:200]}
            flash(request, run_bank_sync(conn, settings, build_notifiers(settings), kind="manual", psu=psu))
        except Exception as exc:  # errore già registrato in sync_runs
            flash(request, f"Sincronizzazione non riuscita: {exc}", "err")
        return RedirectResponse("/banca", status_code=303)


    # ------------------------------------------------------------- budget
    def _budget_ctx(request: Request, conn, month: str | None) -> dict:
        from budget.core.planning.budgets import budget_status

        month = month or date.today().strftime("%Y-%m")
        acc_id = selected_account(request)
        statuses = budget_status(conn, month, acc_id)
        totals = q.monthly_totals(conn, month, 1, account_id=acc_id)[0]
        return dict(month=month, prev_month=q.shift_month(month, -1), next_month=q.shift_month(month, 1),
                    statuses=statuses, by_cat={(b.category_id, b.account_id): b for b in statuses},
                    tree=[p for p in q.category_tree(conn) if p["kind"] == "expense" and not p["off_totals"]],
                    budget_total=sum(b.limit_cents for b in statuses),
                    spent_total=sum(b.spent_cents for b in statuses), month_expense=totals.expense_cents,
                    acc_id=acc_id or 0, data_months=",".join(q.months_with_data(conn, acc_id)),
                    this_month=date.today().strftime("%Y-%m"))

    @app.get("/budget", response_class=HTMLResponse, dependencies=[Depends(user)])
    def budget_page(request: Request, month: str | None = None, conn=Depends(get_conn)):
        return render(request, "budget.html", **_budget_ctx(request, conn, month))

    @app.get("/budget/imposta", response_class=HTMLResponse, dependencies=[Depends(user)])
    def budget_settings(request: Request, month: str | None = None, conn=Depends(get_conn)):
        return render(request, "budget_set.html", **_budget_ctx(request, conn, month))

    @app.post("/budget", dependencies=[Depends(user), Depends(check_csrf)])
    def budget_set(request: Request, category_id: int = Form(...), amount: str = Form(""),
                   valid_from: str = Form(...), account_id: int = Form(0), conn=Depends(get_conn)):
        from budget.core.planning.budgets import BudgetError, set_budget

        try:
            cents = abs(parse_amount(amount)) if amount.strip() else 0
            with transaction(conn):
                set_budget(conn, category_id, cents, valid_from, account_id)
            flash(request, "Budget rimosso da questo mese." if cents == 0 else f"Budget impostato: {format_eur(cents)} al mese.")
        except (BudgetError, AmountError, ValueError) as exc:
            flash(request, f"Budget non salvato: {exc}", "err")
        return RedirectResponse(f"/budget/imposta?month={valid_from}#cat-{category_id}", status_code=303)

    # ------------------------------------------------------------- ricorrenze
    @app.get("/ricorrenze", response_class=HTMLResponse, dependencies=[Depends(user)])
    def recurring_page(request: Request, conn=Depends(get_conn)):
        import calendar as _cal

        from budget.core.planning import recurring as rec

        acc_id = selected_account(request)
        q_ = ("SELECT r.*, a.name account, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat"
              " FROM recurring r JOIN accounts a ON a.id=r.account_id LEFT JOIN categories c ON c.id=r.category_id"
              " LEFT JOIN categories p ON p.id=c.parent_id")
        rows = [dict(r) for r in conn.execute(q_ + (" WHERE r.account_id=?" if acc_id else "") + " ORDER BY r.next_due",
                                              (acc_id,) if acc_id else ())]
        for r in rows:
            r["txs"] = rec.matching_transactions(conn, r)
            r["note"] = rec.regularity_note(r, r["txs"])
        today = date.today()
        end = today.replace(day=_cal.monthrange(today.year, today.month)[1])
        others = [dict(r) for r in conn.execute(
            "SELECT a.id, a.name, COUNT(*) n FROM recurring r JOIN accounts a ON a.id=r.account_id"
            " WHERE r.status != 'ignored'" + (" AND r.account_id != ?" if acc_id else " AND 0") +
            " GROUP BY a.id ORDER BY a.sort_order", (acc_id,) if acc_id else ())]
        return render(request, "recurring.html", rows=rows, cadence_it=rec.CADENCE_IT, others=others,
                      upcoming=rec.upcoming(conn, today, end, acc_id))

    @app.post("/ricorrenze/aggiorna", dependencies=[Depends(user), Depends(check_csrf)])
    def recurring_refresh(request: Request, conn=Depends(get_conn)):
        from budget.core.planning import recurring as rec

        with transaction(conn):
            st = rec.refresh(conn)
        flash(request, f"Ricerca completata: {st['new']} nuove ricorrenze proposte, {st['updated']} aggiornate.")
        return RedirectResponse("/ricorrenze", status_code=303)

    @app.post("/ricorrenze/{rid}", dependencies=[Depends(user), Depends(check_csrf)])
    def recurring_set(request: Request, rid: int, status: str = Form(...), conn=Depends(get_conn)):
        from budget.core.planning import recurring as rec

        try:
            with transaction(conn):
                rec.set_status(conn, rid, status)
        except ValueError as exc:
            flash(request, str(exc), "err")
        return RedirectResponse("/ricorrenze", status_code=303)

    # ------------------------------------------------------------- report
    def _stats_section(conn, acc_id, periodo: str, da: str, a: str, cat: str, sub: str, esercente: str, righe: int) -> dict:
        """Sezione Statistiche della pagina Report: stessa funzione dell'API /api/v1/stats (core.reports.stats)."""
        month_ok = lambda v: bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", v or ""))
        free = periodo == "libero" and month_ok(da) and month_ok(a)
        n = int(periodo) if periodo.isdigit() and int(periodo) in stats.PERIODS else 6
        error = None
        if periodo == "libero" and not free:
            error = "Intervallo libero: scegli il mese di inizio e quello di fine."
        try:
            cat_id, sub_id = stats.resolve_categories(conn, int(cat) if cat.isdigit() else None,
                                                      int(sub) if sub.isdigit() else None)
        except ValueError:
            cat_id, sub_id = (int(cat) if cat.isdigit() else None), None      # sottocategoria di un'altra categoria
            try:
                cat_id, _ = stats.resolve_categories(conn, cat_id, None)
            except ValueError:
                cat_id = None
        ms, n_used = stats.resolve_period(conn, n, da if free else None, a if free else None, acc_id)
        f = {"account_id": acc_id, "category_id": cat_id, "subcategory_id": sub_id,
             "merchant": esercente.strip() or None}
        data = stats.compute(conn, ms, **f)
        righe = max(50, min(500, righe))
        rows, total = stats.transactions(conn, ms, limit=righe, **f)
        tree = q.category_tree(conn)
        params = [("s_periodo", "libero" if free else str(n_used))]
        if free:
            params += [("s_da", ms[0]), ("s_a", ms[-1])]
        params += [(k, str(v)) for k, v in (("s_cat", cat_id), ("s_sub", sub_id), ("s_esercente", f["merchant"])) if v]
        totals = [q.MonthTotals(r["month"], r["income_cents"], r["expense_cents"]) for r in data["monthly"]]
        top_max = max([m["amount_cents"] for m in data["top_merchants"]] + [1])
        return {"d": data, "rows": rows, "total": total, "shown": len(rows), "more": righe + 50 if total > len(rows) else None,
                "free": free, "n": n_used, "periodo": "libero" if (free or periodo == "libero") else str(n_used),
                "da": da if month_ok(da) else ms[0], "a": a if month_ok(a) else ms[-1], "error": error,
                "tree": tree, "children": next((p["children"] for p in tree if p["id"] == cat_id), []),
                "params": params, "top_max": top_max,
                "chart": income_expense_svg(totals, width=max(760, 46 * len(totals) + 80)),
                "wide": "w60" if len(ms) > 24 else "w24" if len(ms) > 12 else "w12" if len(ms) > 6 else ""}

    @app.get("/report", response_class=HTMLResponse, dependencies=[Depends(user)])
    def report_page(request: Request, month: str | None = None, months: int = 6, format: str | None = None,
                    table: str = "categorie", s_periodo: str = "6", s_da: str = "", s_a: str = "", s_cat: str = "",
                    s_sub: str = "", s_esercente: str = "", s_righe: int = 50, conn=Depends(get_conn)):
        acc_id = selected_account(request)
        month = month or q.latest_month(conn, acc_id)
        months = max(2, min(24, months))
        ms, trend = q.category_trend(conn, month, months, acc_id)
        cov = q.coverage(conn, ms, acc_id)
        split = q.cash_vs_electronic(conn, month, months)
        if format in ("csv", "xlsx"):
            if table == "contanti":
                cols = [("month", "Mese"), ("cash", "Contanti"), ("electronic", "Elettronico"), ("total", "Totale"),
                        ("cash_pct", "% contanti")]
                data = [{**r, "cash": Decimal(r["cash"]) / 100, "electronic": Decimal(r["electronic"]) / 100,
                         "total": Decimal(r["total"]) / 100} for r in split]
            else:
                cols = [("name", "Categoria")] + [(m, q.month_label(m)) for m in ms] + [("average", "Media"), ("vs_prev", "Vs mese prec. %"), ("total", "Totale")]
                data = [{"name": r["name"], **{m: Decimal(r["months"][m]) / 100 for m in ms},
                         "average": Decimal(r["average"]) / 100, "total": Decimal(r["total"]) / 100,
                         "vs_prev": r["vs_prev"] if r["vs_prev"] is not None else ("nuova" if r["vs_prev_new"] else "")} for r in trend]
            name = f"report-{table}-{month}.{format}"
            if format == "csv":
                return Response(to_csv(cols, data), media_type="text/csv; charset=utf-8",
                                headers={"Content-Disposition": f'attachment; filename="{name}"'})
            return Response(to_xlsx(cols, data, "Report"),
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        col_max = max([max(r["months"].values()) for r in trend] + [1])
        from budget.core.off_totals import summary as off_totals_summary
        offt = off_totals_summary(conn, q.month_bounds(ms[0])[0], q.month_bounds(ms[-1])[1], acc_id)
        return render(request, "report.html", offt=offt, month=month, months=months, ms=ms, trend=trend, split=split, cov=cov,
                      col_max=col_max, acc_id=acc_id,
                      st=_stats_section(conn, acc_id, s_periodo, s_da, s_a, s_cat, s_sub, s_esercente, s_righe), data_months=",".join(q.months_with_data(conn, acc_id)),
                      this_month=date.today().strftime("%Y-%m"), prev_month=q.shift_month(month, -1),
                      next_month=q.shift_month(month, 1))

    # ------------------------------------------------------------- import
    @app.get("/importa", response_class=HTMLResponse, dependencies=[Depends(user)])
    def import_form(request: Request, conn=Depends(get_conn)):
        batches = conn.execute("SELECT b.*, a.name account FROM import_batches b LEFT JOIN accounts a"
                               " ON a.id=b.account_id ORDER BY b.id DESC LIMIT 20").fetchall()
        return render(request, "import.html", batches=batches,
                      bank_accounts=conn.execute("SELECT name FROM accounts WHERE kind='bank'").fetchall(),
                      default_account=settings.bank_account_name)

    def _pending_path(token: str) -> Path:
        if not token.isalnum() or len(token) != 64:
            raise HTTPException(400, "riferimento non valido")
        return settings.imports_dir / f"{token}.upload"

    @app.post("/importa", response_class=HTMLResponse, dependencies=[Depends(user), Depends(check_csrf)])
    async def import_preview(request: Request, file: UploadFile = File(...), account: str = Form(...),
                             conn=Depends(get_conn)):
        data = await file.read(max_upload + 1)
        if len(data) > max_upload:
            flash(request, "File troppo grande.", "err")
            return RedirectResponse("/importa", status_code=303)
        try:
            st = parse_file(data=data, filename=file.filename or "")
            with transaction(conn, dry_run=True):
                rep = import_statement(conn, st, account, file.filename or "", sha256_bytes(data))
                # righe nuove come verrebbero salvate (lette prima dell'annullamento della simulazione)
                ids = rep.new_tx_ids[:500]
                new_rows = [dict(r) for r in conn.execute(
                    "SELECT t.booking_date, t.amount_cents, COALESCE(t.description_clean, t.bank_category) description,"
                    " t.needs_review, t.kind, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat"
                    " FROM transactions t LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id"
                    f" WHERE t.id IN ({','.join('?' * len(ids))}) ORDER BY t.booking_date DESC, t.id DESC", ids)] if ids else []
        except (ParseError, ImportError_) as exc:
            flash(request, f"Import non possibile: {exc}", "err")
            return RedirectResponse("/importa", status_code=303)
        token = sha256_bytes(data)
        p = _pending_path(token)
        p.write_bytes(data)
        p.chmod(0o600)
        request.session["pending_import"] = {"token": token, "filename": file.filename, "account": account}
        return render(request, "import_preview.html", rep=rep, filename=file.filename, account=account, new_rows=new_rows)

    @app.post("/importa/conferma", dependencies=[Depends(user), Depends(check_csrf)])
    def import_confirm(request: Request, conn=Depends(get_conn)):
        pend = request.session.pop("pending_import", None)
        if not pend:
            flash(request, "Nessun import in attesa.", "err")
            return RedirectResponse("/importa", status_code=303)
        p = _pending_path(pend["token"])
        try:
            data = p.read_bytes()
            st = parse_file(data=data, filename=pend["filename"] or "")
            with transaction(conn):
                rep = import_statement(conn, st, pend["account"], pend["filename"] or "", pend["token"])
        except (OSError, ParseError, ImportError_) as exc:
            flash(request, f"Import fallito: {exc}", "err")
            return RedirectResponse("/importa", status_code=303)
        finally:
            p.unlink(missing_ok=True)
        flash(request, f"Importati {rep.rows_new} movimenti ({rep.rows_duplicate} già presenti, "
                       f"{rep.to_review} da rivedere).")
        return RedirectResponse("/da-rivedere" if rep.to_review else "/movimenti", status_code=303)

    @app.post("/importa/annulla", dependencies=[Depends(user), Depends(check_csrf)])
    def import_cancel(request: Request):
        pend = request.session.pop("pending_import", None)
        if pend:
            _pending_path(pend["token"]).unlink(missing_ok=True)
        return RedirectResponse("/importa", status_code=303)

    # ------------------------------------------------------------- categorie
    @app.get("/categorie", response_class=HTMLResponse, dependencies=[Depends(user)])
    def categories(request: Request, conn=Depends(get_conn)):
        counts = {r["category_id"]: r["n"] for r in conn.execute(
            "SELECT category_id, COUNT(*) n FROM transactions GROUP BY category_id")}
        return render(request, "categories.html", tree=q.category_tree(conn, include_inactive=True), counts=counts)

    @app.post("/categorie", dependencies=[Depends(user), Depends(check_csrf)])
    def category_add(request: Request, name: str = Form(...), parent_id: str = Form(""),
                     kind: str = Form("expense"), conn=Depends(get_conn)):
        name = name.strip()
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
            flash(request, f"Categoria «{name}» creata.")
        except Exception as exc:  # include IntegrityError (nome duplicato)
            flash(request, f"Impossibile creare la categoria: {exc}", "err")
        return RedirectResponse("/categorie", status_code=303)

    @app.post("/categorie/{cid}", dependencies=[Depends(user), Depends(check_csrf)])
    def category_update(request: Request, cid: int, action: str = Form(...), name: str = Form(""),
                        conn=Depends(get_conn)):
        row = conn.execute("SELECT * FROM categories WHERE id=?", (cid,)).fetchone()
        if not row or row["is_system"]:
            flash(request, "Le categorie di sistema non si modificano.", "err")
            return RedirectResponse("/categorie", status_code=303)
        try:
            with transaction(conn):
                if action == "rename" and name.strip():
                    conn.execute("UPDATE categories SET name=?, updated_at=? WHERE id=?", (name.strip(), now_iso(), cid))
                elif action == "toggle":
                    conn.execute("UPDATE categories SET is_active=1-is_active, updated_at=? WHERE id=?", (now_iso(), cid))
            flash(request, "Categoria aggiornata.")
        except Exception as exc:
            flash(request, f"Errore: {exc}", "err")
        return RedirectResponse("/categorie", status_code=303)

    # ------------------------------------------------------------- regole
    @app.get("/regole", response_class=HTMLResponse, dependencies=[Depends(user)])
    def rules(request: Request, conn=Depends(get_conn)):
        rows = conn.execute(
            "SELECT r.*, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END cat,"
            " a.name to_account FROM rules r LEFT JOIN categories c ON c.id=r.set_category_id"
            " LEFT JOIN categories p ON p.id=c.parent_id LEFT JOIN accounts a ON a.id=r.transfer_to_account_id"
            " ORDER BY r.priority, r.id").fetchall()
        return render(request, "rules.html", rules=rows, categories=categories_flat(conn),
                      FIELD_LABELS=FIELD_LABELS, MATCH_LABELS=MATCH_LABELS, DIR_LABELS=DIR_LABELS,
                      preview=request.session.pop("rules_preview", None))

    @app.post("/regole", dependencies=[Depends(user), Depends(check_csrf)])
    def rule_add(request: Request, field: str = Form(...), match_type: str = Form(...), pattern: str = Form(...),
                 category_id: int = Form(...), direction: str = Form("any"), priority: int = Form(100),
                 amount_min: str = Form(""), amount_max: str = Form(""), conn=Depends(get_conn)):
        try:
            amin = abs(parse_amount(amount_min)) if amount_min.strip() else None
            amax = abs(parse_amount(amount_max)) if amount_max.strip() else None
            with transaction(conn):
                _, applied = create_rule(conn, field=field, match_type=match_type, pattern=pattern,
                                         category_id=category_id, direction=direction, priority=priority,
                                         amount_min_cents=amin, amount_max_cents=amax)
            flash(request, f"Regola creata e applicata a {applied} movimenti.")
        except (RuleError, AmountError, ValueError) as exc:
            flash(request, f"Regola non valida: {exc}", "err")
        return RedirectResponse("/regole", status_code=303)

    @app.post("/regole/{rid}", dependencies=[Depends(user), Depends(check_csrf)])
    def rule_update(request: Request, rid: int, action: str = Form(...), conn=Depends(get_conn)):
        with transaction(conn):
            if action == "toggle":
                conn.execute("UPDATE rules SET enabled=1-enabled, updated_at=? WHERE id=?", (now_iso(), rid))
            elif action == "delete":
                conn.execute("DELETE FROM rules WHERE id=?", (rid,))
        flash(request, "Regola aggiornata. Usa «Riapplica regole» per ricalcolare i movimenti.")
        return RedirectResponse("/regole", status_code=303)

    @app.post("/regole-applica", dependencies=[Depends(user), Depends(check_csrf)])
    def rules_apply(request: Request, dry_run: str = Form(""), conn=Depends(get_conn)):
        with transaction(conn, dry_run=bool(dry_run)):
            changes = reapply_rules(conn)
        if dry_run:
            request.session["rules_preview"] = len(changes)
        else:
            flash(request, f"Regole riapplicate: {len(changes)} movimenti aggiornati.")
        return RedirectResponse("/regole", status_code=303)

    # endpoint HTTPS per le voci in contanti (fase 6): montato solo se attivato in configurazione
    from budget.adapters.inbox.http_api import build_router, endpoint_enabled
    if endpoint_enabled(settings):
        app.include_router(build_router(settings))

    @app.get("/versione", dependencies=[Depends(user)])
    def version(request: Request):
        """Versione attuale dei dati: l'app la confronta con quella delle schede precaricate (iPhone)."""
        return JSONResponse({"v": data_version(request, selected_account(request))})

    @app.get("/manifest.webmanifest")
    def manifest():
        """Per installare traccia come app (Safari: «Aggiungi al Dock» / «Aggiungi alla schermata Home»).
        Pubblico: contiene solo nome, colori e icone."""
        icons = [{"src": f"/static/{n}", "sizes": s_, "type": "image/png", **({"purpose": p_} if p_ else {})}
                 for n, s_, p_ in (("icon-192.png", "192x192", None), ("icon-512.png", "512x512", None),
                                   ("icon-maskable-192.png", "192x192", "maskable"),
                                   ("icon-maskable-512.png", "512x512", "maskable"))]
        icons.append({"src": "/static/traccia-icon.svg", "sizes": "any", "type": "image/svg+xml"})
        data = {"name": "traccia", "short_name": "traccia", "description": "Movimenti · Budget · Analisi",
                "lang": "it", "start_url": "/", "scope": "/", "display": "standalone",
                "background_color": "#1f2937", "theme_color": "#1f2937", "icons": icons}
        return JSONResponse(data, media_type="application/manifest+json")

    @app.get("/healthz")
    def health():
        return Response("ok", media_type="text/plain")

    @app.get("/robots.txt")
    def robots():
        return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")

    # ------------------------------------------------------------- blocco geografico (facoltativo)
    from types import SimpleNamespace

    from budget.adapters.geo.dbip import DbIpGeo
    from budget.core.security import auth as _auth
    from budget.web import auth_routes

    geo = DbIpGeo(settings.data_dir / "geo" / "dbip-country.sqlite3")
    _geo_cache: dict[str, str | None] = {}

    def country_of(ip: str) -> str | None:
        if ip in _geo_cache:
            return _geo_cache[ip]
        cc = geo.lookup(ip) if geo.available() else None
        if len(_geo_cache) > 5000:
            _geo_cache.clear()
        _geo_cache[ip] = cc
        return cc

    def geo_enabled(conn) -> bool:
        return _auth.get_state(conn, "geo_enabled") == "1"

    def geo_spec(conn) -> str:
        return _auth.get_state(conn, "geo_countries") or "IT"

    @app.middleware("http")
    async def geo_block(request: Request, call_next):
        if request.url.path == "/healthz":
            return await call_next(request)
        conn = connect(settings.db_path)
        try:
            on, spec = geo_enabled(conn), geo_spec(conn)
        finally:
            conn.close()
        if on and geo.available():
            ip = client_ip(request)
            cc = country_of(ip)
            if cc != "LAN" and (cc is None or cc not in auth_routes.allowed_countries(spec)):
                # unica eccezione: l'API in sola lettura, e solo con una chiave valida che ha «consenti dall'estero»
                path = request.url.path
                if path == "/api/ro/v1" or path.startswith("/api/ro/v1/"):
                    from budget.core import readonly_keys as _rk
                    from budget.core.db.connection import transaction as _tr
                    conn = connect(settings.db_path)
                    try:
                        allowed, key_id = _rk.abroad_check(conn, request.headers.get("authorization"))
                        if key_id is not None and not allowed:      # chiave valida ma non abilitata: resta nel registro
                            with _tr(conn):
                                _rk.record(conn, key_id, path[len("/api/ro/v1"):] or "/", 403, ip)
                    finally:
                        conn.close()
                    if allowed:
                        return await call_next(request)
                log.warning("accesso bloccato dal filtro geografico (%s)", cc or "sconosciuto")
                return Response("Operazione non consentita.", status_code=403, media_type="text/plain; charset=utf-8")
        return await call_next(request)

    def verify_form_csrf(request: Request, token: str) -> None:
        if not token or not hmac.compare_digest(str(token), request.session.get("csrf", "")):
            raise HTTPException(status_code=403)

    def _notifiers():
        from budget.adapters.factory import build_notifiers
        return build_notifiers(settings)

    auth_routes.register(app, SimpleNamespace(
        settings=settings, render=render, flash=flash, csrf_token=csrf_token, check_csrf=check_csrf,
        verify_form_csrf=verify_form_csrf, client_ip=client_ip, country_of=country_of, user=user,
        notifiers=_notifiers, geo_enabled=geo_enabled, geo_spec=geo_spec, geo_ready=geo.available))

    # API JSON v1 per l'app iOS nativa (MVP 1: Panoramica, Movimenti, Contanti).
    # Stessa autenticazione della dashboard (password + 2FA, sessioni sul server);
    # i POST /api/ non richiedono il token CSRF (sessione SameSite=Strict).
    from budget.web import api_v1

    api_v1.register(app, SimpleNamespace(
        settings=settings, user=user, get_conn=get_conn, selected_account=selected_account,
        nav_accounts=nav_accounts, client_ip=client_ip, country_of=country_of, notifiers=_notifiers,
        tx_detail=_tx_detail, bank_view=_bank_view))

    # API in sola lettura per strumenti esterni: solo GET, con chiave (pagina Sicurezza › Accessi in sola lettura)
    from budget.web import api_ro

    api_ro.register(app, SimpleNamespace(
        settings=settings, client_ip=client_ip, country_of=country_of, notifiers=_notifiers,
        behind_proxy=behind_proxy, server_version=api_v1._server_version))

    return app
