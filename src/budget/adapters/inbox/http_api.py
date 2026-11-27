"""Endpoint HTTPS per le voci in contanti (stesso JSON v1 della cartella iCloud). SPENTO di default.

Si attiva con [cash] http_endpoint = true in config.toml e BUDGET_CASH_API_TOKEN_HASH in .env
(generato da `budget api new-token`: il codice in chiaro viene mostrato una volta sola e va nel
Comando Rapido; sul server resta solo la sua impronta SHA-256).
Richiede HTTPS: certificato diretto (BUDGET_TLS_CERT) o proxy fidato ([cash] trust_proxy_https = true,
es. Caddy, che imposta X-Forwarded-Proto: https).

Uso dal Comando Rapido: azione «Ottieni contenuti dell'URL», metodo POST, corpo JSON = il Dizionario,
intestazione Authorization: Bearer <codice>.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from collections import defaultdict, deque
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from budget.config import Settings
from budget.core.cash.ingest import process_inbox_item
from budget.core.db.connection import connect, transaction

log = logging.getLogger("budget.api.cash")
MAX_BODY = 16 * 1024


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def endpoint_enabled(settings: Settings) -> bool:
    return bool(settings.section("cash").get("http_endpoint", False) and settings.get("BUDGET_CASH_API_TOKEN_HASH"))


class _Limiter:
    def __init__(self, n: int = 30, window: int = 600) -> None:
        self.n, self.window, self.hits = n, window, defaultdict(deque)

    def allow(self, key: str) -> bool:
        dq, now = self.hits[key], time.monotonic()
        while dq and dq[0] < now - self.window:
            dq.popleft()
        if len(dq) >= self.n:
            return False
        dq.append(now)
        return True


def build_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    expected = settings.get("BUDGET_CASH_API_TOKEN_HASH", "")
    trust_proxy = bool(settings.section("cash").get("trust_proxy_https", False))
    limiter, fails = _Limiter(30, 600), _Limiter(10, 600)

    def is_https(request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        return trust_proxy and request.headers.get("x-forwarded-proto", "").lower() == "https"

    @router.post("/api/v1/cash")
    async def cash_entry(request: Request):
        ip = request.client.host if request.client else "?"
        if not is_https(request):
            return JSONResponse({"ok": False, "error": "serve HTTPS"}, status_code=400)
        if not fails.allow(ip + ":check"):
            return JSONResponse({"ok": False, "error": "troppi tentativi"}, status_code=429)
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token or not hmac.compare_digest(token_hash(token), expected):
            log.warning("api contanti: codice non valido")
            return JSONResponse({"ok": False, "error": "non autorizzato"}, status_code=401)
        fails.hits.pop(ip + ":check", None)
        if not limiter.allow(ip):
            return JSONResponse({"ok": False, "error": "troppe richieste"}, status_code=429)
        body = await request.body()
        if len(body) > MAX_BODY:
            return JSONResponse({"ok": False, "error": "richiesta troppo grande"}, status_code=413)
        conn = connect(settings.db_path)
        try:
            with transaction(conn):
                out = process_inbox_item(conn, f"api-{datetime.now():%Y%m%d-%H%M%S}.json", body, "http",
                                         datetime.now().astimezone())
        finally:
            conn.close()
        if not out.ok:
            return JSONResponse({"ok": False, "error": out.error}, status_code=400)
        r = out.result
        return {"ok": True, "status": r.status, "summary": r.summary, "needs_review": r.needs_review}

    return router
