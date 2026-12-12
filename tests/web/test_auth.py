"""Sicurezza della dashboard: ogni rotta richiede l'accesso, CSRF, 2FA, limiti, sessioni, intestazioni. Dati FINTI."""
import gzip
import io
import re

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from budget.config import load_settings
from budget.web.app import create_app
from tests.web.test_web import PW, csrf_of, login, totp_code

PUBLIC = {("GET", "/login"), ("POST", "/login"), ("GET", "/login/2fa"), ("POST", "/login/2fa"),
          ("GET", "/login/configura-2fa"), ("POST", "/login/configura-2fa"), ("GET", "/healthz"),
          ("GET", "/robots.txt"), ("GET", "/manifest.webmanifest"),
          ("GET", "/api/v1/meta"), ("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/2fa")}


def make_client(tmp_path, toml="", geo_rows=None):
    (tmp_path / "config.toml").write_text("[web]\nbehind_https_proxy = true\n" + toml)
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"), "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(PW),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789"})
    if geo_rows:
        from budget.adapters.geo.dbip import DbIpGeo
        buf = io.BytesIO()
        with gzip.open(buf, "wt") as fh:
            fh.write("\n".join(",".join(r) for r in geo_rows) + "\n")
        DbIpGeo(s.data_dir / "geo" / "dbip-country.sqlite3").build(buf.getvalue())
    return TestClient(create_app(s), base_url="https://testserver", client=("127.0.0.1", 50000))


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)


def _routes(app):
    for r in app.routes:
        path = getattr(r, "path", "")
        if not path or path.startswith("/static"):
            continue
        for m in sorted(getattr(r, "methods", None) or []):
            if m in ("HEAD", "OPTIONS"):
                continue
            yield m, path


def test_every_route_requires_authentication(client):
    seen = 0
    for method, path in _routes(client.app):
        concrete = re.sub(r"\{[^}]+\}", "1", path)
        r = client.request(method, concrete, follow_redirects=False)
        seen += 1
        if (method, path) in PUBLIC:
            continue
        if path.startswith("/api/ro/") or path == "/api/ro/v1":
            # API in sola lettura: senza chiave 401; ogni metodo diverso da GET è rifiutato con 405 (e non fa nulla)
            assert r.status_code == (401 if method == "GET" and not path.endswith("{rest:path}") else 404 if method == "GET" else 405), \
                (method, path, r.status_code)
            assert "€" not in r.text and "filtri" not in r.text
            continue
        if path.startswith("/api/"):
            assert r.status_code in (401, 404), (method, path, r.status_code)
            continue
        ok = (r.status_code == 303 and r.headers["location"] == "/login") or r.status_code == 403
        assert ok, (method, path, r.status_code)
        assert 'class="sidenav"' not in r.text and "€" not in r.text          # niente pagine dell'app
    assert seen > 40


def test_every_post_requires_csrf_when_logged_in(client):
    login(client)
    for method, path in _routes(client.app):
        if method != "POST" or (method, path) in PUBLIC or path.startswith("/api/") or path == "/logout":
            continue
        concrete = re.sub(r"\{[^}]+\}", "1", path)
        r = client.post(concrete, data={"x": "1"}, follow_redirects=False)
        assert r.status_code == 403, (path, r.status_code)
    # la sessione è ancora valida (nessun POST senza CSRF ha avuto effetto)
    assert client.get("/", follow_redirects=False).status_code == 200


def test_2fa_is_mandatory(client):
    login(client)                         # prima volta: configura la 2FA
    client.cookies.clear()
    tok = csrf_of(client.get("/login").text)
    r = client.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    assert r.headers["location"] == "/login/2fa"
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"   # solo password: non basta
    r = client.post("/login/2fa", data={"code": "000000", "csrf": tok}, follow_redirects=False)
    assert "Codice non valido" in r.text or "Attendi" in r.text


def test_totp_code_cannot_be_reused(client):
    login(client)
    client.cookies.clear()
    tok = csrf_of(client.get("/login").text)
    client.post("/login", data={"password": PW, "csrf": tok})
    code = totp_code(client)
    assert client.post("/login/2fa", data={"code": code, "csrf": tok}, follow_redirects=False).headers["location"] == "/"
    client.cookies.clear()
    tok = csrf_of(client.get("/login").text)
    import time
    time.sleep(1.1)
    client.post("/login", data={"password": PW, "csrf": tok})
    r = client.post("/login/2fa", data={"code": code, "csrf": tok}, follow_redirects=False)
    assert r.status_code == 200 and "non valido" in r.text


def test_recovery_code_single_use(client):
    login(client)
    codes = client.recovery_codes
    for i in range(2):
        client.cookies.clear()
        tok = csrf_of(client.get("/login").text)
        client.post("/login", data={"password": PW, "csrf": tok})
        r = client.post("/login/2fa", data={"recovery": codes[0], "csrf": tok}, follow_redirects=False)
        if i == 0:
            assert r.status_code == 303 and r.headers["location"] == "/"
        else:
            assert r.status_code == 200 and ("non valido" in r.text or "Attendi" in r.text)


def test_backoff_and_lock_per_ip_and_account(client):
    tok = csrf_of(client.get("/login").text)
    h = {"X-Forwarded-For": "203.0.113.9"}
    r1 = client.post("/login", data={"password": "no", "csrf": tok}, headers=h)
    assert "Password errata" in r1.text
    r2 = client.post("/login", data={"password": "no", "csrf": tok}, headers=h)
    assert "Attendi" in r2.text                       # attesa crescente
    from budget.core.db.connection import connect
    from budget.core.security import auth
    db = connect(client.app.state.settings.db_path)
    for _ in range(4):
        auth.record_attempt(db, "203.0.113.9", "password", False)
    db.close()
    r = client.post("/login", data={"password": PW, "csrf": tok}, headers=h)
    assert "bloccato" in r.text                       # 5 errori: blocco, anche con la password giusta
    r = client.post("/login", data={"password": PW, "csrf": tok}, headers={"X-Forwarded-For": "198.51.100.1"})
    assert "bloccato" in r.text                       # blocco anche per account
    page = None


def test_sessions_page_and_revoke_all(client, tmp_path):
    login(client)
    other = TestClient(client.app, base_url="https://testserver", client=("127.0.0.1", 50001))
    login(other)
    page = client.get("/sicurezza").text
    assert "Sessioni attive (2)" in page and "(questa)" in page and "Registro degli accessi" in page
    tok = csrf_of(page)
    r = client.post("/sicurezza/sessioni", data={"csrf": tok, "action": "all"}, follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert client.get("/", follow_redirects=False).status_code == 303
    assert other.get("/", follow_redirects=False).status_code == 303   # chiusa anche l'altra


def test_remember_only_after_2fa(client):
    login(client)
    client.cookies.clear()
    tok = csrf_of(client.get("/login").text)
    client.post("/login", data={"password": PW, "csrf": tok, "remember": "1"})   # ignorato al primo passo
    from budget.core.db.connection import connect
    db = connect(client.app.state.settings.db_path)
    assert db.execute("SELECT remember FROM auth_sessions ORDER BY id DESC LIMIT 1").fetchone()[0] == 0
    client.post("/login/2fa", data={"code": totp_code(client), "csrf": tok, "remember": "1"})
    assert db.execute("SELECT remember FROM auth_sessions ORDER BY id DESC LIMIT 1").fetchone()[0] == 1
    db.close()


def test_change_password_requires_2fa_and_policy(client):
    tok = login(client)
    base = {"csrf": tok, "current": PW}
    r = client.post("/sicurezza/password", data={**base, "new": "corta", "new2": "corta", "code": totp_code(client)},
                    follow_redirects=True)
    assert "almeno 8" in r.text
    r = client.post("/sicurezza/password", data={**base, "new": "nuova frase lunga 2026!", "new2": "nuova frase lunga 2026!",
                                                 "code": "000000"}, follow_redirects=True)
    assert "Codice 2FA non valido" in r.text
    import time
    time.sleep(1.1)
    r = client.post("/sicurezza/password", data={**base, "new": "nuova frase lunga 2026!", "new2": "nuova frase lunga 2026!",
                                                 "code": totp_code(client)}, follow_redirects=True)
    assert "Password cambiata" in r.text


def test_weak_password_forces_change(tmp_path):
    (tmp_path / "config.toml").write_text("")
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"), "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash("corta12"),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789"})
    c = TestClient(create_app(s))
    import tests.web.test_web as tw
    old = tw.PW
    tw.PW = "corta12"
    try:
        login(c)
    finally:
        tw.PW = old
    assert c.get("/", follow_redirects=False).headers["location"] == "/sicurezza?forza=password"
    assert c.get("/sicurezza").status_code == 200


def test_generic_errors_headers_and_noindex(client):
    r = client.get("/inesistente")
    assert r.status_code == 404 and r.text == "Pagina non trovata." and "detail" not in r.text
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(p).status_code == 404
    r = client.get("/login")
    h = r.headers
    for k in ("content-security-policy", "x-frame-options", "x-content-type-options", "referrer-policy",
              "permissions-policy", "x-robots-tag"):
        assert k in h, k
    assert "object-src 'none'" in h["content-security-policy"]
    cookie = h["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert '<meta name="robots" content="noindex, nofollow">' in r.text
    assert client.get("/robots.txt").text == "User-agent: *\nDisallow: /\n"
    assert client.get("/healthz").text == "ok"


def test_login_notifications(client, monkeypatch):
    sent = []

    class N:
        name, sensitive_ok = "test", True

        def send(self, msg):
            sent.append(msg)
    monkeypatch.setattr("budget.adapters.factory.build_notifiers", lambda s, purpose="alerts": [N()])
    login(client)                 # 2FA configurata
    client.cookies.clear()
    login(client)                 # accesso normale
    titles = [m.title for m in sent]
    assert "Budget: 2FA configurata" in titles and "Budget: nuovo accesso" in titles


def test_geo_block(tmp_path):
    rows = [("203.0.113.0", "203.0.113.255", "IT"), ("198.51.100.0", "198.51.100.255", "US")]
    c = make_client(tmp_path, geo_rows=rows)
    tok = login(c)
    it = {"X-Forwarded-For": "203.0.113.7"}
    r = c.post("/sicurezza/geo", data={"csrf": tok, "enabled": "1", "countries": "EU"}, headers=it, follow_redirects=True)
    assert "Blocco geografico attivo" in r.text
    assert c.get("/", headers=it, follow_redirects=False).status_code == 200
    r = c.get("/login", headers={"X-Forwarded-For": "198.51.100.7"})
    assert r.status_code == 403 and r.text == "Operazione non consentita."
    # non ci si può escludere da soli
    r = c.post("/sicurezza/geo", data={"csrf": tok, "enabled": "1", "countries": "FR"}, headers=it, follow_redirects=True)
    assert "ti escluderesti" in r.text


def test_dashboard_shows_last_bank_sync(client):
    from budget.core.db.connection import connect
    login(client)
    db = connect(client.app.state.settings.db_path)
    db.execute("INSERT INTO bank_connections(aspsp_name, aspsp_country, status, last_success_sync_at, mode, history_status)"
               " VALUES ('Banca Finta','IT','active','2026-11-28T05:01:00Z','account','done')")
    db.execute("INSERT INTO bank_connection_accounts(connection_id, account_id, provider_account_uid, enabled) VALUES (1,1,'u',1)")
    db.execute("INSERT INTO sync_runs(connection_id, kind, status, error, started_at) VALUES (1,'daily','error','HTTP 429 limite','2026-11-28T17:00:00Z')")
    db.close()
    page = client.get("/").text
    assert "Banca aggiornata il <strong>28/11 alle" in page and "prossimo aggiornamento" in page
    assert "limite giornaliero di letture della banca" in page
