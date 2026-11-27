import re

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from budget.config import load_settings
from budget.web.app import create_app
from tests.conftest import build_mps_xlsx

PW = "password-finta-di-test"


@pytest.fixture
def client(tmp_path):
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"),
        "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(PW),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789",
    })
    return TestClient(create_app(s))


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def login(c) -> str:
    tok = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    assert r.status_code == 303
    return csrf_of(c.get("/").text)


def test_requires_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/movimenti?format=csv", follow_redirects=False).status_code == 303


def test_wrong_password_and_rate_limit(client):
    tok = csrf_of(client.get("/login").text)
    for _ in range(5):
        assert "Password errata" in client.post("/login", data={"password": "no", "csrf": tok}).text
    r = client.post("/login", data={"password": PW, "csrf": tok})
    assert "Troppi tentativi" in r.text


def test_security_headers(client):
    r = client.get("/login")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_csrf_required(client):
    login(client)
    r = client.post("/regole-applica", data={"dry_run": "1"})
    assert r.status_code == 403


def _import(c, tok):
    data = build_mps_xlsx()
    r = c.post("/importa", data={"csrf": tok, "account": "MPS"},
               files={"file": ("movimenti.xlsx", data, "application/octet-stream")})
    assert r.status_code == 200 and "Nuovi movimenti: 8" in r.text
    # anteprima: nulla salvato
    assert "Nessuna spesa" in c.get("/?month=2026-03").text
    r = c.post("/importa/conferma", data={"csrf": tok}, follow_redirects=False)
    assert r.status_code == 303


def test_import_dashboard_and_export(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    assert "Spesa alimentare" in home and "<svg" in home and "style=" not in home
    assert "IT60X0542811101000000123456" not in client.get("/movimenti").text
    csv = client.get("/movimenti?month=2026-03&format=csv")
    assert csv.status_code == 200 and csv.content.startswith(b"\xef\xbb\xbfData;")
    xlsx = client.get("/movimenti?format=xlsx")
    assert xlsx.content[:2] == b"PK"
    for page in ("/da-rivedere", "/categorie", "/regole", "/importa"):
        assert client.get(page).status_code == 200


def test_recategorize_and_rule_proposal(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/da-rivedere").text
    tx_id = int(re.search(r'id="tx-(\d+)"', page).group(1))
    cats = client.get("/regole").text
    hobby = re.search(r'<option value="(\d+)">Tempo libero › Hobby</option>', cats).group(1)
    h = {"X-CSRF-Token": tok}
    r = client.post(f"/movimenti/{tx_id}/categoria", json={"category_id": hobby}, headers=h)
    assert r.status_code == 200
    prop = r.json()["proposal"]
    assert prop and prop["category_name"] == "Hobby"
    r = client.post("/regole/da-proposta", json=prop, headers=h)
    assert r.status_code == 200 and r.json()["ok"]
    assert "imparata" in client.get("/regole").text
    # senza token: rifiutato
    assert client.post(f"/movimenti/{tx_id}/categoria", json={"category_id": hobby}).status_code == 403


def test_cash_page_add_and_reconcile(client):
    tok = login(client)
    r = client.post("/contanti", data={"csrf": tok, "action": "add", "text": "12,50 caffè", "category": ""},
                    follow_redirects=True)
    assert "Caffè" in r.text and "-12,50 €" in r.text
    r = client.post("/contanti", data={"csrf": tok, "action": "reconcile", "amount": "0"}, follow_redirects=True)
    assert "non tracciati" in r.text
    r = client.post("/contanti", data={"csrf": tok, "action": "add", "text": "caffè"}, follow_redirects=True)
    assert "Non registrato" in r.text


def test_bank_page_link_flow_with_fake_bank(client, monkeypatch):
    from budget.adapters.bank.session_store import MemorySessionStore
    from tests.core.test_banking import FakeBank

    bank, store = FakeBank(), MemorySessionStore()
    monkeypatch.setattr("budget.adapters.factory.bank_configured", lambda s: True)
    monkeypatch.setattr("budget.adapters.factory.build_bank_client", lambda s: bank)
    monkeypatch.setattr("budget.adapters.factory.build_session_store", lambda s: store)
    monkeypatch.setattr("budget.config.Settings.get",
                        lambda self, k, d=None: "https://localhost:8766/enablebanking/callback"
                        if k == "BUDGET_EB_REDIRECT_URL" else self.env.get(k) or d)
    tok = login(client)
    page = client.get("/banca").text
    assert "Collega" in page and "style=" not in page
    r = client.post("/banca/collega", data={"csrf": tok}, follow_redirects=False)
    assert r.status_code == 200 and 'href="https://banca.finta.invalid/auth' in r.text   # link, non redirect (CSP)
    import re as _re
    state = _re.search(r'state=([^"&]+)"', r.text).group(1)
    r = client.post("/banca/ritorno", data={"csrf": tok,
                    "callback_url": f"https://localhost:8766/enablebanking/callback?code=xyz&state={state}"},
                    follow_redirects=True)
    assert "Collegato: MPS" in r.text and "SCARICA" in r.text
    r = client.post("/banca/storico", data={"csrf": tok, "conferma": "no"}, follow_redirects=True)
    assert "scrivi SCARICA" in r.text
    r = client.post("/banca/storico", data={"csrf": tok, "conferma": "SCARICA"}, follow_redirects=True)
    assert "Storico scaricato" in r.text and "Sincronizza ora" in r.text


def test_renew_link_survives_login(client):
    r = client.get("/banca/rinnova", follow_redirects=False)
    assert r.headers["location"] == "/login"
    tok = csrf_of(client.get("/login").text)
    r = client.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    assert r.headers["location"] == "/banca/rinnova"


def test_account_selector_filters_views(client):
    tok = login(client)
    _import(client, tok)
    client.post("/contanti", data={"csrf": tok, "action": "add", "text": "3,30 caffè ieri"})
    home = client.get("/?month=2026-03").text
    assert 'id="account_id"' in home and "Panoramica · MPS" in home and "Saldo MPS" in home
    # MPS: la spesa in contanti non compare
    assert "Caffè" not in client.get("/movimenti").text
    cash_id = re.search(r'<option value="(\d+)"[^>]*>Contanti</option>', home).group(1)
    r = client.post("/conto", data={"csrf": tok, "account_id": cash_id, "back": "/movimenti"}, follow_redirects=False)
    assert r.headers["location"] == "/movimenti"
    tx = client.get("/movimenti").text
    assert "Caffè" in tx and "Supermercato Esselunga" not in tx
    assert "Panoramica · Contanti" in client.get("/").text
    client.post("/conto", data={"csrf": tok, "account_id": "all", "back": "/"})
    assert "Saldo totale" in client.get("/").text
    # valori non validi ignorati, back non valido -> /
    r = client.post("/conto", data={"csrf": tok, "account_id": "999", "back": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_income_expense_tiles_open_filtered_lists(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    m_in = re.search(r'href="(/movimenti\?month=2026-03(?:&amp;|&)account=\d+(?:&amp;|&)tipo=entrate)"', home)
    m_out = re.search(r'href="(/movimenti\?month=2026-03(?:&amp;|&)account=\d+(?:&amp;|&)tipo=uscite)"', home)
    assert m_in and m_out
    inc = client.get(m_in.group(1).replace("&amp;", "&")).text
    assert "Entrate mar 26" in inc and "1.530,00 €" in inc and "Esselunga" not in inc
    out = client.get(m_out.group(1).replace("&amp;", "&")).text
    assert "Uscite mar 26" in out and "-81,29 €" in out          # stessi numeri del riquadro, senza il prelievo
    assert "Prelievo ATM" in out                                  # la commissione del prelievo è una spesa
    assert out.count('class="num ') >= 6


def test_export_buttons_keep_filters(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/movimenti?month=2026-03&tipo=uscite").text
    m = re.search(r'href="\?([^"]*format=csv)"', page)
    assert m
    url = "/movimenti?" + m.group(1).replace("&amp;", "&")
    assert "month=2026-03" in url and "tipo=uscite" in url and "account=" in url
    csv = client.get(url)
    assert csv.status_code == 200 and b"Esselunga" in csv.content and b"1530" not in csv.content


def test_month_picker_data(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    assert 'id="monthbtn"' in home and 'data-current="2026-03"' in home
    assert re.search(r'data-months="[^"]*2026-03', home)
    assert "style=" not in home


def test_chart_months_are_links(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    assert '<a href="/?month=2026-02"' in home and '<a href="/?month=2026-03"' in home
    assert 'class="curmonth"' in home
    assert client.get("/?month=2026-02").status_code == 200


def test_budget_page_set_and_show(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/budget?month=2026-03").text
    cid = re.search(r'name="category_id" value="(\d+)">\s*<input type="hidden" name="valid_from" value="2026-03">'
                    r'\s*<input type="hidden" name="account_id" value="0">\s*<input class="bamount" name="amount"[^>]*'
                    r'aria-label="budget mensile Spesa alimentare"', page).group(1)
    r = client.post("/budget", data={"csrf": tok, "category_id": cid, "amount": "50", "valid_from": "2026-03",
                                     "account_id": "0"}, follow_redirects=True)
    assert "Budget impostato: 50,00 €" in r.text and "⚠ 90%" in r.text          # 45,20 su 50
    home = client.get("/?month=2026-03").text
    assert "Budget · mar 26" in home and "45,20 € / 50,00 €" in home and "style=" not in home
    r = client.post("/budget", data={"csrf": tok, "category_id": cid, "amount": "", "valid_from": "2026-04",
                                     "account_id": "0"}, follow_redirects=True)
    assert "rimosso" in r.text


def test_recurring_and_report_pages(client):
    tok = login(client)
    _import(client, tok)
    r = client.post("/ricorrenze/aggiorna", data={"csrf": tok}, follow_redirects=True)
    assert "Ricerca completata" in r.text
    rep = client.get("/report?month=2026-03&months=3").text
    assert "Spesa per categoria, mese per mese" in rep and "Spesa alimentare" in rep and "style=" not in rep
    csv = client.get("/report?month=2026-03&months=3&table=categorie&format=csv")
    assert csv.status_code == 200 and b"Spesa alimentare" in csv.content and b"45,20" in csv.content
    x = client.get("/report?month=2026-03&months=3&table=contanti&format=xlsx")
    assert x.content[:2] == b"PK"


def test_recurring_page_points_to_other_accounts(client):
    from budget.core.db.connection import connect

    tok = login(client)
    _import(client, tok)
    db = connect(client.app.state.settings.db_path)
    db.execute("INSERT INTO recurring(account_id, match_field, match_value, name, direction, cadence, interval_days,"
               " expected_amount_cents, last_date, next_due) VALUES (1,'merchant','streaming finto','Streaming Finto',"
               "'out','monthly',30,-1299,'2026-03-05','2026-04-05')")
    db.close()
    page = client.get("/ricorrenze").text
    assert "Streaming Finto" in page and "Conferma" in page
    cash_id = re.search(r'<option value="(\d+)"[^>]*>Contanti</option>', page).group(1)
    r = client.post("/conto", data={"csrf": tok, "account_id": cash_id, "back": "/ricorrenze"}, follow_redirects=False)
    assert r.headers["location"] == "/ricorrenze"
    page = client.get("/ricorrenze").text
    assert "Nessuna ricorrenza su questo conto" in page and "Vai a MPS (1)" in page
    rid = 1
    client.post("/conto", data={"csrf": tok, "account_id": "1", "back": "/ricorrenze"})
    r = client.post(f"/ricorrenze/{rid}", data={"csrf": tok, "status": "confirmed"}, follow_redirects=True)
    assert "Confermate (1)" in r.text


def _api_client(tmp_path, enabled=True, trust_proxy=True):
    from budget.adapters.inbox.http_api import token_hash
    (tmp_path / "config.toml").write_text(
        f"[cash]\nhttp_endpoint = {'true' if enabled else 'false'}\ntrust_proxy_https = {'true' if trust_proxy else 'false'}\n")
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"), "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(PW),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789",
        "BUDGET_CASH_API_TOKEN_HASH": token_hash("codice-finto-per-test")})
    return TestClient(create_app(s))


ENTRY = {"v": 1, "id": "api-test-0001", "type": "expense", "text": "12,50 caffè",
         "occurred_at": "2026-03-10T08:30:00+01:00", "source": "ios-shortcut"}


def test_cash_api_disabled_by_default(tmp_path):
    c = _api_client(tmp_path, enabled=False)
    assert c.post("/api/v1/cash", json=ENTRY).status_code in (404, 405)


def test_cash_api_auth_https_and_ingest(tmp_path):
    c = _api_client(tmp_path)
    https = {"X-Forwarded-Proto": "https"}
    good = {**https, "Authorization": "Bearer codice-finto-per-test"}
    assert c.post("/api/v1/cash", json=ENTRY, headers={"Authorization": "Bearer codice-finto-per-test"}).status_code == 400
    assert c.post("/api/v1/cash", json=ENTRY, headers={**https, "Authorization": "Bearer sbagliato"}).status_code == 401
    r = c.post("/api/v1/cash", json=ENTRY, headers=good)
    assert r.status_code == 200 and r.json()["status"] == "imported" and "Caffè" in r.json()["summary"]
    assert c.post("/api/v1/cash", json=ENTRY, headers=good).json()["status"] == "duplicate"
    r = c.post("/api/v1/cash", content=b"{rotto", headers={**good, "Content-Type": "application/json"})
    assert r.status_code == 400 and not r.json()["ok"]


def test_cash_api_requires_proxy_trust(tmp_path):
    c = _api_client(tmp_path, trust_proxy=False)
    r = c.post("/api/v1/cash", json=ENTRY, headers={"X-Forwarded-Proto": "https", "Authorization": "Bearer codice-finto-per-test"})
    assert r.status_code == 400


def test_behind_proxy_uses_forwarded_ip_and_secure_cookie(tmp_path):
    (tmp_path / "config.toml").write_text("[web]\nbehind_https_proxy = true\n")
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"), "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(PW),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789"})
    c = TestClient(create_app(s), base_url="https://testserver", client=("127.0.0.1", 50000))
    r = c.get("/login")
    assert "secure" in r.headers.get("set-cookie", "").lower()
    tok = csrf_of(r.text)
    for _ in range(5):
        c.post("/login", data={"password": "no", "csrf": tok}, headers={"X-Forwarded-For": "203.0.113.9"})
    blocked = c.post("/login", data={"password": PW, "csrf": tok}, headers={"X-Forwarded-For": "203.0.113.9"})
    assert "Troppi tentativi" in blocked.text
    ok = c.post("/login", data={"password": PW, "csrf": tok}, headers={"X-Forwarded-For": "198.51.100.7"},
                follow_redirects=False)
    assert ok.status_code == 303   # un altro IP non viene bloccato


def test_session_expiry_and_remember(client, monkeypatch):
    import time as _t
    tok = csrf_of(client.get("/login").text)
    client.post("/login", data={"password": PW, "csrf": tok})          # senza "resta collegato": 12 ore
    assert client.get("/", follow_redirects=False).status_code == 200
    real = _t.time
    monkeypatch.setattr("budget.web.app.time.time", lambda: real() + 13 * 3600)
    assert client.get("/", follow_redirects=False).status_code == 303   # scaduta
    monkeypatch.setattr("budget.web.app.time.time", real)
    tok = csrf_of(client.get("/login").text)
    client.post("/login", data={"password": PW, "csrf": tok, "remember": "1"})
    monkeypatch.setattr("budget.web.app.time.time", lambda: real() + 29 * 86400)
    assert client.get("/", follow_redirects=False).status_code == 200   # ancora valida dopo 29 giorni
    monkeypatch.setattr("budget.web.app.time.time", lambda: real() + 31 * 86400)
    assert client.get("/", follow_redirects=False).status_code == 303


def test_global_lockout_across_many_ips(tmp_path):
    (tmp_path / "config.toml").write_text("[web]\nbehind_https_proxy = true\n")
    s = load_settings(config_dir=tmp_path, overrides={
        "BUDGET_DATA_DIR": str(tmp_path / "data"), "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(PW),
        "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789"})
    c = TestClient(create_app(s), base_url="https://testserver", client=("127.0.0.1", 50000))
    tok = csrf_of(c.get("/login").text)
    for i in range(30):   # 30 errori da 30 indirizzi diversi: nessun limite per indirizzo scatta
        r = c.post("/login", data={"password": "sbagliata", "csrf": tok}, headers={"X-Forwarded-For": f"203.0.113.{i}"})
        assert "Password errata" in r.text
    r = c.post("/login", data={"password": PW, "csrf": tok}, headers={"X-Forwarded-For": "198.51.100.1"})
    assert "Accesso sospeso" in r.text      # anche la password giusta è bloccata per 30 minuti
