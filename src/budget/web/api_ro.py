"""API in SOLA LETTURA per strumenti esterni (/api/ro/v1), separata dall'API v1 dell'app.

- Solo GET; ogni altro metodo risponde 405. Nessun CORS: le chiamate arrivano da server, non da browser.
- Accesso con una chiave creata nella pagina Sicurezza › Accessi in sola lettura (Authorization: Bearer trc_ro_…):
  niente password, niente 2FA, niente sessioni. Chiave revocata o scaduta: 401. Oltre il limite di richieste: 429.
- I dati si leggono da una connessione SQLite che non può scrivere; si scrive solo il registro degli accessi.
"""
from __future__ import annotations

import logging
import time
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from budget.core import readonly_data as data
from budget.core import readonly_keys as keys
from budget.core.db.connection import connect, transaction
from budget.core.security import auth

log = logging.getLogger(__name__)
BASE = "/api/ro/v1"
BAD_KEY_PER_MINUTE = 30          # tentativi con chiave sconosciuta dallo stesso indirizzo


def register(app: FastAPI, c: SimpleNamespace) -> None:
    """c: settings, client_ip, country_of, notifiers, behind_proxy, server_version."""
    s = c.settings
    bad: dict[str, list[float]] = {}

    def out(payload: dict, status: int = 200, headers: dict | None = None) -> JSONResponse:
        return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})})

    def notify_new_ip(key: dict, ip: str) -> None:
        try:
            from budget.core.notify import notify
            from budget.core.ports import Message

            notify(None, c.notifiers(), Message(
                kind="security", title="Traccia: accesso in sola lettura da un nuovo indirizzo",
                body=f"La chiave «{key['name']}» è stata usata per la prima volta dall'indirizzo {auth.approx_ip(ip)}, "
                     f"Paese: {c.country_of(ip) or 'sconosciuto'}. Se non te lo aspetti, revocala dalla pagina Sicurezza.",
                minimal="Traccia: una chiave in sola lettura è stata usata da un nuovo indirizzo.",
                link=(s.get("BUDGET_PUBLIC_URL") or "") + "/sicurezza/accessi", dedup_key=None))
        except Exception:
            log.exception("avviso di accesso in sola lettura non inviato")

    def serve(request: Request, endpoint: str, fn, level: str | None = None) -> JSONResponse:
        if c.behind_proxy and request.headers.get("x-forwarded-proto", "https") != "https":
            return out({"error": "Solo HTTPS."}, 400)
        ip = c.client_ip(request)
        now = time.time()
        head = request.headers.get("authorization", "")
        token = head[7:].strip() if head[:7].lower() == "bearer " else None
        conn = connect(s.db_path)
        try:
            access = keys.authenticate(conn, token, ip, now)
            status, payload, headers = access.status, {"error": access.error}, {}
            if access.key is None:      # chiave sconosciuta: pochi tentativi per indirizzo, poi 429 senza altro lavoro
                seen = bad[ip] = [t for t in bad.get(ip, []) if t > now - 60] + [now]
                if len(bad) > 5000:
                    bad.clear()
                if len(seen) > BAD_KEY_PER_MINUTE:
                    return out({"error": "Troppe richieste."}, 429, {"Retry-After": "60"})
            if status == 401:
                headers["WWW-Authenticate"] = "Bearer"
            elif status == 429:
                headers["Retry-After"] = str(access.retry_after or 60)
            elif level and access.key["level"] != level:
                status, payload = 403, {"error": f"Questa chiave ha il livello «{access.key['level']}»: "
                                                 f"per questo endpoint serve il livello «{level}»."}
            else:
                ro = data.connect_readonly(s.db_path)
                try:
                    payload = fn(ro, request.query_params, access.key)
                except data.BadRequest as exc:
                    status, payload = 400, {"error": str(exc)}
                finally:
                    ro.close()
            with transaction(conn):
                keys.record(conn, access.key["id"] if access.key else None, endpoint, status, ip, now)
        finally:
            conn.close()
        if access.new_ip and status not in (401, 429):
            notify_new_ip(access.key, ip)
        return out(payload, status, headers)

    def period(p, months: int = 1):
        return data.parse_period(p.get("dal"), p.get("al"), default_months=months)

    def number(p, name: str, default: int) -> int:
        v = p.get(name)
        if v in (None, ""):
            return default
        if not v.isdigit():
            raise data.BadRequest(f"«{name}» deve essere un numero.")
        return int(v)

    routes = {
        "/meta": (lambda ro, p, k: data.meta(ro, c.server_version(), k["level"]), None),
        "/summary": (lambda ro, p, k: data.summary(ro, *period(p), data.parse_account(ro, p.get("conto"))), None),
        "/monthly": (lambda ro, p, k: data.monthly(ro, *period(p, 12), data.parse_account(ro, p.get("conto"))), None),
        "/categories": (lambda ro, p, k: data.categories(ro, *period(p), data.parse_account(ro, p.get("conto"))), None),
        "/merchants": (lambda ro, p, k: data.merchants(ro, *period(p), data.parse_account(ro, p.get("conto")),
                                                       number(p, "limite", 20)), None),
        "/budgets": (lambda ro, p, k: data.budgets(ro, p.get("mese"), data.parse_account(ro, p.get("conto"))), None),
        "/recurring": (lambda ro, p, k: data.recurring(ro, data.parse_account(ro, p.get("conto"))), None),
        "/forecast": (lambda ro, p, k: data.forecast(ro, data.parse_account(ro, p.get("conto"))), None),
        "/transactions": (lambda ro, p, k: data.transactions(ro, *period(p), data.parse_account(ro, p.get("conto")),
                                                             p.get("categoria") or None, p.get("esercente") or None,
                                                             number(p, "pagina", 1)), "movimenti"),
    }

    def make(path: str, fn, level):
        def handler(request: Request):
            return serve(request, path, fn, level)
        return handler

    for path, (fn, level) in routes.items():
        app.add_api_route(BASE + path, make(path, fn, level), methods=["GET"], include_in_schema=False)

    @app.api_route(BASE + "/{rest:path}", methods=["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"], include_in_schema=False)
    @app.api_route(BASE, methods=["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"], include_in_schema=False)
    def read_only(request: Request, rest: str = ""):
        return out({"error": "API in sola lettura: è ammesso solo GET."}, 405, {"Allow": "GET"})

    @app.get(BASE + "/{rest:path}", include_in_schema=False)
    def unknown(request: Request, rest: str = ""):
        return out({"error": "Endpoint inesistente: vedi /meta."}, 404)
