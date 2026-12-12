import re

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from budget.config import load_settings
from budget.web.app import create_app
from tests.conftest import build_mps_xlsx

PW = "password-finta-di-test-lunga"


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


from tests.web.conftest import _clock  # noqa: E402


def totp_code(c) -> str:
    from budget.core.db.connection import connect
    from budget.core.security import auth, totp
    s = c.app.state.settings
    db = connect(s.db_path)
    try:
        blob = auth.get_state(db, "totp_secret_enc") or auth.get_state(db, "totp_pending_enc")
        secret = auth._decrypt(s.session_secret, blob)
    finally:
        db.close()
    _clock["offset"] += 31
    return totp.code_at(secret, int(totp._now() // 30))


def login(c, remember: bool = False) -> str:
    """Accesso completo: password, poi 2FA (configurata al primo accesso)."""
    tok = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    assert r.status_code == 303, r.text
    if r.headers["location"] == "/login/configura-2fa":
        page = c.get("/login/configura-2fa").text
        assert "data:image/svg+xml" in page and 'href="otpauth://totp/' in page
        import base64 as _b64, re as _re, urllib.parse as _up
        uri = _re.search(r'src="(data:image/svg\+xml[^"]+)"', page).group(1)
        payload = uri.split(",", 1)[1]
        svg = _b64.b64decode(payload).decode() if ";base64" in uri.split(",")[0] else _up.unquote(payload)
        assert "xmlns='http://www.w3.org/2000/svg'" in svg or 'xmlns="http://www.w3.org/2000/svg"' in svg   # serve per mostrarla
        r = c.post("/login/configura-2fa", data={"code": totp_code(c), "csrf": tok}, follow_redirects=False)
        assert r.headers["location"] == "/sicurezza/codici"
        codes = re.findall(r"<code>([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4})</code>", c.get("/sicurezza/codici").text)
        assert len(codes) == 10
        c.recovery_codes = codes
    else:
        data = {"code": totp_code(c), "csrf": tok}
        if remember:
            data["remember"] = "1"
        r = c.post("/login/2fa", data=data, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] != "/login", r.text
    return csrf_of(c.get("/").text)


def test_requires_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/movimenti?format=csv", follow_redirects=False).status_code == 303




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
    assert r.status_code == 200 and "<dt>Nuovi movimenti</dt><dd>8</dd>" in r.text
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
    page = client.get("/da-rivedere?vista=movimenti").text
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
    from budget.core.banking.quota import RecordingClient

    psu_seen = []

    def fake_client(s, conn=None, source="auto", psu=None):
        psu_seen.append(psu)
        return RecordingClient(bank, conn, source) if conn is not None else bank
    monkeypatch.setattr("budget.adapters.factory.build_bank_client", fake_client)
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
    # contatore: storico = 1 pagina di movimenti + 1 lettura saldi
    assert "<strong>2 di 4</strong> oggi" in r.text
    # sincronizzazione chiesta da te: la banca sa che sei presente (IP e browser), il limite automatico non vale
    for expected in ("4 di 4", "6 di 4"):
        r = client.post("/banca/sincronizza", data={"csrf": tok}, follow_redirects=True)
        assert f"<strong>{expected}</strong>" in r.text, _re.findall(r"<strong>\d+ di \d+</strong>", r.text)
        assert psu_seen[-1] and psu_seen[-1]["Psu-Ip-Address"] and "Psu-User-Agent" in psu_seen[-1]
    from budget.core.db.connection import connect as _connect
    c = _connect(client.app_settings.db_path) if hasattr(client, "app_settings") else None
    if c is not None:   # prima il saldo, poi i movimenti
        last = [r[0] for r in c.execute("SELECT endpoint FROM bank_requests ORDER BY id DESC LIMIT 2")]
        assert last == ["transactions", "balances"]




def test_account_selector_filters_views(client):
    tok = login(client)
    _import(client, tok)
    client.post("/contanti", data={"csrf": tok, "action": "add", "text": "3,30 caffè ieri"})
    home = client.get("/?month=2026-03").text
    assert 'id="account_id"' in home and "Panoramica<span class=\"h1acc\"> · MPS" in home and "Disponibile MPS" in home and "contabile" in home
    # MPS: la spesa in contanti non compare
    assert "Caffè" not in client.get("/movimenti").text
    cash_id = re.search(r'<option value="(\d+)"[^>]*>Contanti</option>', home).group(1)
    r = client.post("/conto", data={"csrf": tok, "account_id": cash_id, "back": "/movimenti"}, follow_redirects=False)
    assert r.headers["location"] == "/movimenti"
    tx = client.get("/movimenti").text
    assert "Caffè" in tx and "Supermercato Esselunga" not in tx
    assert "Panoramica<span class=\"h1acc\"> · Contanti" in client.get("/").text
    client.post("/conto", data={"csrf": tok, "account_id": "all", "back": "/"})
    assert "Disponibile totale" in client.get("/").text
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
    view = client.get("/budget?month=2026-03").text
    assert "Nessun budget per mar 26" in view and 'href="/budget/imposta?month=2026-03"' in view
    assert 'name="amount"' not in view                                    # la pagina Budget è solo da consultare
    page = client.get("/budget/imposta?month=2026-03").text
    cid = re.search(r'name="category_id" value="(\d+)">\s*<input type="hidden" name="valid_from" value="2026-03">'
                    r'\s*<input type="hidden" name="account_id" value="0">\s*<input class="bamount" name="amount"[^>]*'
                    r'aria-label="budget mensile Spesa alimentare"', page).group(1)
    r = client.post("/budget", data={"csrf": tok, "category_id": cid, "amount": "50", "valid_from": "2026-03",
                                     "account_id": "0"}, follow_redirects=False)
    assert r.headers["location"] == f"/budget/imposta?month=2026-03#cat-{cid}"   # si torna alla categoria
    r = client.get(r.headers["location"].split("#")[0])
    assert "Budget impostato: 50,00 €" in r.text and "⚠ 90%" in r.text          # 45,20 su 50
    view = client.get("/budget?month=2026-03").text
    assert "45,20 € / 50,00 €" in view and "restano 4,80 €" in view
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



def test_sorting_and_donut(client):
    tok = login(client)
    _import(client, tok)
    asc = client.get("/movimenti?month=2026-03&sort=importo&dir=asc").text
    amounts = re.findall(r'class="num c-amt[^"]*">([^<]+)</td>', asc)
    vals = [float(a.replace(".", "").replace(",", ".").replace(" €", "")) for a in amounts]
    assert vals == sorted(vals) and len(vals) >= 5
    assert 'aria-sort="ascending"' in asc
    desc = client.get("/movimenti?month=2026-03&sort=descrizione&dir=desc").text
    names = re.findall(r'<div class="desc">([^<]+)</div>', desc)
    assert names == sorted(names, key=str.lower, reverse=True)
    assert client.get("/movimenti?sort=';DROP TABLE x;--").status_code == 200   # valori non ammessi ignorati
    home = client.get("/?month=2026-03").text
    assert '<svg class="donut"' in home and 'class="c1 slice"' in home and "dlegend" in home and "style=" not in home
    assert client.get("/da-rivedere?sort=importo&dir=asc").status_code == 200


def test_import_preview_lists_new_and_duplicate_rows(client):
    tok = login(client)
    data = build_mps_xlsx()
    r = client.post("/importa", data={"csrf": tok, "account": "MPS"},
                    files={"file": ("movimenti.xlsx", data, "application/octet-stream")})
    assert "Movimenti nuovi (8)" in r.text and "Esselunga" in r.text and 'data-busy="Import in corso' in r.text
    client.post("/importa/conferma", data={"csrf": tok})
    r = client.post("/importa", data={"csrf": tok, "account": "MPS"},
                    files={"file": ("movimenti.xlsx", data, "application/octet-stream")})
    assert "Già presenti, non verranno aggiunti (8)" in r.text and "già importato" in r.text
    assert "style=" not in r.text


def test_review_flow_and_back_to_review(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/da-rivedere?vista=movimenti").text
    assert 'data-review="1"' in page and 'id="undo-toast"' in page
    tx_id = int(re.search(r'id="tx-(\d+)" class="review', page).group(1))
    cat = re.search(r'<option value="(\d+)"', page).group(1)
    r = client.post(f"/movimenti/{tx_id}/categoria", json={"category_id": int(cat)}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 200
    assert f'id="tx-{tx_id}"' not in client.get("/da-rivedere?vista=movimenti").text
    r = client.post(f"/movimenti/{tx_id}/da-rivedere", json={}, headers={"X-CSRF-Token": tok})
    assert r.json()["ok"] and f'id="tx-{tx_id}"' in client.get("/da-rivedere?vista=movimenti").text
    assert client.post(f"/movimenti/{tx_id}/da-rivedere", json={}).status_code == 403   # senza CSRF
    r = client.post(f"/movimenti/{tx_id}/annulla-abbinamento", json={}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 400 and "nessun abbinamento" in r.json()["error"]


def test_month_picker_everywhere_and_account_notice(client):
    tok = login(client)
    _import(client, tok)
    for url in ("/?month=2026-03", "/budget?month=2026-03", "/report?month=2026-03", "/movimenti?month=2026-03"):
        page = client.get(url).text
        assert 'id="monthpop"' in page and 'data-months="' in page, url
    mov = client.get("/movimenti?month=2026-03").text
    assert "Tutti i mesi" in mov and 'name="month" value="2026-03"' in mov
    assert "Stai guardando un conto diverso" not in mov
    other = client.get("/movimenti?account=").text      # tutti i conti mentre in alto è scelto MPS
    assert "Stai guardando un conto diverso" in other and "Torna a MPS" in other
    nav = client.get("/").text
    side = nav[nav.index('class="sidenav"'):nav.index("</aside>")]
    order = re.findall(r'<a href="([^"]+)"', side)
    assert order == ["/", "/movimenti", "/contanti", "/budget", "/da-rivedere", "/report"]
    sett = nav[nav.index('id="settings"'):]
    assert re.findall(r'<a href="([^"]+)"', sett) == ["/budget/imposta", "/ricorrenze", "/banca", "/importa",
                                                     "/categorie", "/regole", "/impostazioni/ai", "/sicurezza"]
    assert 'id="settings" hidden' in nav.replace('aria-label="Impostazioni" ', '') and 'action="/logout"' in sett
    assert 'aria-current="page"' in side and 'id="sidebtn"' in nav and 'id="setbtn"' in nav
    cash = client.get("/contanti").text
    m = re.search(r'href="/movimenti\?account=(\d+)">Movimenti', cash)
    assert m and m.group(1) in re.search(r'<option value="(\d+)"[^>]*>Contanti</option>', nav).group(0)


def test_local_time_filter():
    from budget.web.app import local_dt
    assert local_dt(None) == "" and local_dt("non-una-data") == "non-una-data"
    out = local_dt("2026-07-01T10:00:00Z")
    assert out.startswith("01/07/2026 ") and len(out) == 16


def test_bank_sync_single_run(tmp_path, monkeypatch):
    from budget.config import load_settings
    from budget.core.db import migrate as mig
    from budget.core.db.connection import connect
    from budget.services import _bank_lock, run_bank_sync

    s = load_settings(config_dir=tmp_path, overrides={"BUDGET_DATA_DIR": str(tmp_path / "d")})
    monkeypatch.setattr("budget.adapters.factory.bank_configured", lambda s: True)
    c = connect(":memory:")
    mig.migrate(c)
    c.execute("INSERT INTO bank_connections(aspsp_name, aspsp_country, status) VALUES ('Banca finta','IT','active')")
    held = _bank_lock(s)
    try:
        assert "già in corso" in run_bank_sync(c, s, [], kind="manual")
    finally:
        held.close()
    assert _bank_lock(s) is not None


INLINE_STYLE = re.compile(r'\sstyle\s*=', re.I)
INLINE_HANDLER = re.compile(r'<[^>]+\son[a-z]+\s*=', re.I)
INLINE_SCRIPT = re.compile(r'<script(?![^>]*\ssrc=)[^>]*>', re.I)


def _csp_clean(html: str, where: str) -> None:
    assert not INLINE_STYLE.search(html), f"style= inline in {where}"
    assert not INLINE_HANDLER.search(html), f"gestore evento inline in {where}"
    assert not INLINE_SCRIPT.search(html), f"<script> inline in {where}"


def test_no_inline_style_script_or_handlers_on_any_page(client):
    _csp_clean(client.get("/login").text, "/login")
    tok = login(client)
    data = build_mps_xlsx()
    r = client.post("/importa", data={"csrf": tok, "account": "MPS"},
                    files={"file": ("movimenti.xlsx", data, "application/octet-stream")})
    _csp_clean(r.text, "anteprima import")
    client.post("/importa/conferma", data={"csrf": tok})
    client.post("/contanti", data={"csrf": tok, "action": "add", "text": "3,30 caffè ieri"})
    pages = ["/", "/?month=2026-03", "/movimenti", "/movimenti?month=2026-03&tipo=uscite", "/da-rivedere",
             "/budget", "/budget/imposta", "/impostazioni", "/ricorrenze", "/report?month=2026-03", "/contanti", "/banca", "/importa", "/categorie",
             "/regole", "/sicurezza"]
    for url in pages:
        r = client.get(url)
        assert r.status_code == 200, url
        _csp_clean(r.text, url)
    css = client.get("/static/app.css").text
    assert "prefers-color-scheme: dark" in css and "font-size: 16px" in css   # tema scuro e input 16px su iPhone


def test_one_primary_action_per_page(client):
    tok = login(client)
    _import(client, tok)
    for url in ("/contanti", "/importa", "/categorie", "/regole", "/sicurezza"):
        assert client.get(url).text.count('class="primary"') == 1, url


def test_movements_filter_summary_and_single_account_column(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/movimenti?month=2026-03").text
    assert 'class="filterbox"' in page and "data-mobile-closed" in page and '<span class="fb-active">nessuno</span>' in page
    assert 'class="data tx oneacc"' in page                     # conto scelto: colonna Conto nascosta
    page = client.get("/movimenti?month=2026-03&tipo=uscite&text=bar&sort=importo&dir=asc").text
    assert "solo uscite · «bar» · ordinati per importo ↑" in page
    assert 'class="data tx"' in client.get("/movimenti?account=").text   # tutti i conti: colonna visibile


def test_menu_icons_are_local_and_all_defined(client):
    login(client)
    page = client.get("/").text
    used = set(re.findall(r'href="/static/icons\.svg\?v=[0-9a-f]+#(i-[a-z-]+)"', page))
    assert len(used) >= 15
    sprite = client.get("/static/icons.svg")
    assert sprite.status_code == 200 and "svg" in sprite.headers["content-type"]
    defined = set(re.findall(r'<symbol id="(i-[a-z-]+)"', sprite.text))
    assert used <= defined, used - defined
    assert "fonts.googleapis" not in page and "https://" not in re.sub(r'href="https://db-ip\.com"', "", page.split("<main>")[0])


def test_theme_choice_light_dark_system(client):
    tok = login(client)
    page = client.get("/").text
    assert "<html lang=\"it\">" in page and 'value="system" aria-pressed="true"' in page
    r = client.post("/tema", data={"csrf": tok, "theme": "dark", "back": "/movimenti?month=2026-03"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/movimenti?month=2026-03"
    assert "theme=dark" in r.headers["set-cookie"] and "httponly" in r.headers["set-cookie"].lower()
    page = client.get("/").text
    assert '<html lang="it" data-theme="dark">' in page and 'value="dark" aria-pressed="true"' in page
    client.post("/tema", data={"csrf": tok, "theme": "light", "back": "//altro-sito.example"})
    assert 'data-theme="light"' in client.get("/").text
    r = client.post("/tema", data={"csrf": tok, "theme": "system", "back": "//altro-sito.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"                      # niente reindirizzamenti verso altri siti
    assert "data-theme" not in client.get("/").text.split(">")[1]
    assert client.post("/tema", data={"theme": "dark"}).status_code == 403   # senza CSRF
    css = client.get("/static/app.css").text
    assert ':root[data-theme="dark"]' in css and ':root:not([data-theme="light"])' in css and "overflow-x: clip" in css


def test_chrome_colors_slate_light_and_dark(client):
    css = client.get("/static/app.css").text
    assert "--chrome-bg: #1f2937" in css and css.count("--chrome-bg: #273142") == 2   # chiaro + scuro (tema e sistema)
    assert ".top, .side, .settings { color-scheme: dark;" in css



def test_scroll_lock_is_on_html_not_body(client):
    """Bloccare lo scorrimento sul <body> fa tornare in cima barra e menu (Safari/Chrome): va sull'<html>."""
    css = client.get("/static/app.css").text
    js = client.get("/static/app.js").text
    assert "html.noscroll { overflow: hidden; }" in css and "body.settings-open { overflow" not in css
    assert 'documentElement.classList.toggle("noscroll"' in js



def test_traccia_brand_logo_and_icons(client):
    page = client.get("/login").text
    assert "<title>traccia</title>" in page and 'class="loginbrand"' in page and "Movimenti · Budget · Analisi" in page
    assert 'rel="icon" href="/static/traccia-icon.svg"' in page and 'rel="apple-touch-icon"' in page
    login(client)
    home = client.get("/").text
    assert '<img class="brandmark" src="/static/traccia-icon.svg"' in home and '<span class="wordmark">traccia</span>' in home
    svg = client.get("/static/traccia-icon.svg")
    assert svg.status_code == 200 and "#315cff" in svg.text and "<script" not in svg.text
    png = client.get("/static/apple-touch-icon.png")
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_brand_colors_cobalt_and_acid(client):
    css = client.get("/static/app.css").text
    assert "--accent: #315cff" in css and css.count("--link: #7891ff") == 2     # link schiariti in scuro (leggibili)
    assert css.count("--chrome-accent: #7891ff") == 3 and "--series-1: #0a9aa0" in css and "--series-2: #d97706" in css
    assert ".sidenav a.on, .sidenav a.on:hover { background: linear-gradient(90deg, #2c55f5" in css   # voce attiva sfumata



def test_month_popup_is_kept_inside_the_screen(client):
    js = client.get("/static/app.js").text
    assert "const fitPop" in js and "fitPop();" in js and "clientWidth" in js



def test_controls_share_height_and_font(client):
    """Campi, menu e pulsanti: stessa altezza e stesso testo (anche in Safari e dentro le etichette)."""
    css = client.get("/static/app.css").text
    assert ":root { --ctl-h: 34px; --ctl-fs: var(--fs-md); }" in css and ":root { --ctl-h: 40px; --ctl-fs: 16px; }" in css
    assert "appearance: none" in css and "height: var(--ctl-h)" in css
    assert "input, select, textarea, button, a.button, a.ghost { font-size: var(--ctl-fs); }" in css



def test_header_controls_have_no_row_margin(client):
    css = client.get("/static/app.css").text
    assert ".headctl .row, .headctl form { margin: 0; }" in css


def test_report_has_month_over_month_column(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/report?month=2026-04&months=3").text
    assert "Vs mese prec." in page and "-100%" in page          # aprile senza spesa rispetto a marzo
    csv = client.get("/report?month=2026-04&months=3&table=categorie&format=csv").content.decode("utf-8-sig")
    assert "Vs mese prec. %" in csv.splitlines()[0]



def test_category_bars_explain_previous_month(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    assert 'class="hbar hbar-head"' in home and "vs feb 26" in home
    css = client.get("/static/app.css").text
    assert ".hbar .delta { display: none; }" not in css          # su iPhone la percentuale resta visibile


def test_card_account_pages(client):
    """Carta come conto a sé: riquadro «Da addebitare» sulla carta, «Carta in addebito» sul conto e su tutti,
    e in Movimenti di tutti i conti l'avviso che gli acquisti della carta sono nel suo conto."""
    from datetime import date as _d

    from budget.core import cards
    from budget.core.db.connection import connect, transaction
    from tests.core.test_planning import tx
    tok = login(client)
    _import(client, tok)
    c = connect(client.app.state.settings.db_path)
    today = _d.today()
    with transaction(c):
        card = c.execute("INSERT INTO accounts(name, kind, sort_order, is_active) VALUES ('Carta ****0531','card',6,1)").lastrowid
        s = tx(c, "2026-03-16", -5000, "Mps", "finanza/saldo-carta-di-credito")
        c.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
        tx(c, today.isoformat(), -2500, "Negozio Finto", "acquisti/online", account=card)
        cards.link_cards(c)
    c.close()
    client.post("/conto", data={"csrf": tok, "account_id": str(card), "back": "/"})
    home = client.get("/").text
    assert "Panoramica<span class=\"h1acc\"> · Carta MPS" in home and "Da addebitare" in home and "-25,00 €" in home
    client.post("/conto", data={"csrf": tok, "account_id": "all", "back": "/"})
    assert "Carta in addebito" in client.get("/").text
    mov = client.get("/movimenti?account=").text
    assert "Qui non compaiono gli acquisti di" in mov and "Negozio Finto" not in mov


def test_estimated_card_debit_tile(client):
    from datetime import date as _d

    from budget.core import cards
    from budget.core.db.connection import connect, transaction
    from tests.core.test_planning import tx
    tok = login(client)
    _import(client, tok)
    c = connect(client.app.state.settings.db_path)
    t = _d.today()
    m1 = (t.replace(day=1) - __import__("datetime").timedelta(days=40)).replace(day=10)
    m2 = (t.replace(day=1) - __import__("datetime").timedelta(days=10)).replace(day=10)
    with transaction(c):
        c.execute("INSERT INTO accounts(name, kind, sort_order, is_active) VALUES ('Carta ****0531','card',6,1)")
        for d in (m1, m2):
            s = tx(c, d.isoformat(), -4000, "Mps", "finanza/saldo-carta-di-credito")
            c.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
        cards.link_cards(c)
        expected = cards.pending_for(c, 1)
    c.close()
    home = client.get("/").text
    if expected:   # se oggi è prima (o poco dopo) del giorno abituale: stima visibile
        assert "Carta in addebito · stima" in home and "media ultimi estratti" in home and "&category=" in home


def test_transaction_detail_panel_page_and_note(client):
    tok = login(client)
    _import(client, tok)
    mov = client.get("/movimenti?month=2026-03").text
    tx_id = re.search(r'data-txd="(\d+)">Supermercato Esselunga', mov).group(1)
    frag = client.get(f"/movimenti/{tx_id}?frag=1").text
    assert "<html" not in frag and 'class="txd"' in frag and "Descrizione completa della banca" in frag
    assert "Data contabile" in frag and "Causale" in frag and "export Excel della banca" in frag and "movimenti.xlsx" in frag
    assert "IT60X0542811101000000123456" not in frag                          # IBAN mai in chiaro
    page = client.get(f"/movimenti/{tx_id}").text
    assert "<h1>Movimento</h1>" in page and 'class="txd"' in page
    r = client.post(f"/movimenti/{tx_id}/nota", data={"csrf": tok, "note": "  spesa   per la cena  ",
                                                      "back": "/movimenti?month=2026-03#tx-" + tx_id}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/movimenti?month=2026-03#tx-" + tx_id
    assert "Nota: spesa per la cena" in client.get("/movimenti?month=2026-03").text
    assert "spesa per la cena</textarea>" in client.get(f"/movimenti/{tx_id}?frag=1").text
    r = client.post(f"/movimenti/{tx_id}/nota", data={"csrf": tok, "note": "", "back": "//altro.example"}, follow_redirects=False)
    assert r.headers["location"] == f"/movimenti/{tx_id}"                    # niente reindirizzamenti esterni
    assert "Nota:" not in client.get("/movimenti?month=2026-03").text
    assert client.post(f"/movimenti/{tx_id}/nota", data={"note": "x"}).status_code == 403   # senza CSRF
    assert client.get("/movimenti/999999").status_code == 404


def test_change_category_from_detail(client):
    tok = login(client)
    _import(client, tok)
    mov = client.get("/movimenti?month=2026-03").text
    tx_id = re.search(r'data-txd="(\d+)">Negozio Sconosciuto', mov).group(1)
    frag = client.get(f"/movimenti/{tx_id}?frag=1").text
    assert f'class="catsel-d" data-tx="{tx_id}" data-search' in frag and "Salva categoria" in frag
    cat = re.search(r'<option value="(\d+)" >Acquisti › Online</option>', frag) or re.search(r'<option value="(\d+)"[^>]*>Acquisti › Online', frag)
    r = client.post(f"/movimenti/{tx_id}/categoria", data={"csrf": tok, "category_id": cat.group(1),
                                                            "back": f"/movimenti/{tx_id}"}, follow_redirects=True)
    assert "Categoria salvata." in r.text and "scelta tua" in r.text
    assert f'id="tx-{tx_id}"' not in client.get("/da-rivedere?vista=movimenti").text          # non più da rivedere
    assert client.post(f"/movimenti/{tx_id}/categoria", data={"category_id": cat.group(1)}).status_code == 403



def test_installable_app_manifest_and_versioned_assets(client):
    r = client.get("/manifest.webmanifest")                      # pubblico: solo nome, colori e icone
    assert r.status_code == 200 and "manifest+json" in r.headers["content-type"]
    m = r.json()
    assert m["name"] == "traccia" and m["display"] == "standalone" and m["start_url"] == "/"
    for icon in m["icons"]:
        assert client.get(icon["src"]).status_code == 200
    page = client.get("/login").text
    assert 'rel="manifest" href="/manifest.webmanifest"' in page
    v = re.search(r'href="/static/app\.css\?v=([0-9a-f]{10})"', page).group(1)
    assert f'src="/static/app.js?v={v}"' in page



def test_iphone_shell_tabbar_account_menu_and_settings_page(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/?month=2026-03").text
    bar = home[home.index('class="tabbar glass"'):home.index("</nav>", home.index('class="tabbar glass"'))]
    assert re.findall(r'<a href="([^"?]+)\?_v=[0-9a-f]{12}" class="tab', bar) == ["/", "/movimenti", "/contanti", "/budget", "/report"]
    assert 'class="badge" aria-label="3 da rivedere"' in bar                     # pallino su Movimenti
    menu = home[home.index('id="accmenu"'):home.index("</form>", home.index('id="accmenu"'))]
    assert 'role="menuitemradio" aria-checked="true">MPS</button>' in menu and 'value="all"' in menu and 'name="csrf"' in menu
    assert 'href="/impostazioni"' in home and "viewport-fit=cover" in home
    page = client.get("/impostazioni").text
    for href in ("/budget/imposta", "/ricorrenze", "/banca", "/importa", "/categorie", "/regole", "/sicurezza"):
        assert f'<a href="{href}">' in page
    assert 'action="/tema"' in page and 'action="/logout"' in page and "style=" not in page
    assert '<a class="mback" href="/impostazioni">' in client.get("/regole").text          # «‹ Impostazioni» su iPhone
    assert 'class="reviewbanner"' in client.get("/movimenti").text
    r = client.post("/conto", data={"csrf": tok, "account_id": "all", "back": "/"}, follow_redirects=True)
    assert 'aria-checked="true">Tutti i conti</button>' in r.text


def test_persistent_bars_and_glass(client):
    css = client.get("/static/app.css").text
    assert "@view-transition { navigation: auto; }" in css and ".tabbar { view-transition-name: tabbar; }" in css
    assert ".tab.on { view-transition-name: tabon; }" in css
    assert "view-transition-name: mtop" not in css            # altrimenti il menu del conto non sfoca la pagina
    assert "backdrop-filter: blur(5px) saturate(2)" in css and ".accmenu.glass {" in css


def test_standalone_app_fixes(client):
    css = client.get("/static/app.css").text
    block = css[css.index("@media (display-mode: standalone) and (max-width: 760px) {"):]
    assert "overscroll-behavior: none" in block and "env(safe-area-inset-top) + 26px" in block
    page = client.get("/login").text
    assert 'name="apple-mobile-web-app-status-bar-style" content="default"' in page
    assert 'content="#f6f6f4" media="(prefers-color-scheme: light)"' in page


def test_iphone_app_like_scrolling(client):
    css = client.get("/static/app.css").text
    block = css[css.rindex("@media (max-width: 760px) {"):]
    assert "html, body { height: 100%; overflow: hidden; }" in block and "overflow-y: auto" in block
    assert ".accbtn.glass, .gearbtn.glass { background: var(--surface-1);" in css      # niente aloni in alto



def test_tab_prefetch_cache_is_versioned_short_and_safe(client):
    tok = login(client)
    _import(client, tok)
    home = client.get("/")
    assert home.headers["cache-control"] == "no-store"                     # senza versione: niente memoria
    v = re.search(r'href="/movimenti\?_v=([0-9a-f]{12})"', home.text).group(1)
    r = client.get(f"/movimenti?_v={v}", headers={"X-Prefetch": "1"})
    assert r.headers["cache-control"] == "private, max-age=300"            # scheda versionata: 5 minuti
    assert client.get("/movimenti?_v=000000000000").headers["cache-control"] == "no-store"   # versione vecchia
    assert client.get(f"/regole?_v={v}").headers["cache-control"] == "no-store"            # solo le 5 schede
    # il precaricamento non consuma il messaggio di conferma
    tx_id = re.search(r'data-txd="(\d+)"', client.get("/movimenti?month=2026-03").text).group(1)
    client.post(f"/movimenti/{tx_id}/nota", data={"csrf": tok, "note": "prova", "back": "/"}, follow_redirects=False)
    pre = client.get("/", headers={"X-Prefetch": "1"}).text
    assert "Nota salvata." not in pre
    assert "Nota salvata." in client.get("/").text
    # dopo una modifica la versione cambia: la pagina precaricata non viene riusata
    v2 = re.search(r'href="/movimenti\?_v=([0-9a-f]{12})"', client.get("/").text).group(1)
    assert v2 != v
    out = client.post("/logout", data={"csrf": tok}, follow_redirects=False)
    assert out.headers.get("clear-site-data") == '"cache"'


def test_movements_page_is_light(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/movimenti").text
    assert 'name="month" value="2026-03"' in page                          # senza mese: il più recente, non «tutti»
    assert page.count('<template id="catopts">') == 1 and 'class="catbtn"' in page
    assert page.count('<select class="catsel"') == 0                       # nessun menu per riga
    assert page.count("<option value=") < 200                              # elenco categorie + filtro, non uno per riga
    assert 'name="month" value=""' in client.get("/movimenti?month=").text   # «Tutti i mesi» resta disponibile


def test_movements_pagination(client):
    import re as _re
    tok = login(client)
    _import(client, tok)
    page = client.get("/movimenti?month=&per=25").text
    n = page.count('<tr id="tx-')
    assert 5 < n < 25 and 'id="more"' not in page                            # tutti in una pagina: niente «Mostra altri»
    assert ('<span id="rowcount">%d</span>' % n) in page and 'id="shown"' not in page
    # il frammento contiene solo le righe successive e dice da dove continuare
    r = client.get("/movimenti?month=&per=25&offset=5&frag=rows")
    assert r.status_code == 200 and r.text.count('<tr id="tx-') == n - 5 and "<html" not in r.text
    assert r.headers["x-next-offset"] == "" and r.headers["x-shown"] == str(n)
    # la scelta esplicita resta salvata sul dispositivo
    r = client.get("/movimenti?month=&per=100")
    assert "per_page=100" in r.headers.get("set-cookie", "")
    assert _re.search(r'value="100"\s+selected', client.get("/movimenti?month=").text)


def test_data_version_changes_after_edit(client):
    assert client.get("/versione", follow_redirects=False).status_code in (303, 401)   # solo dopo l'accesso
    tok = login(client)
    _import(client, tok)
    mov = client.get("/movimenti?month=2026-03").text
    tx_id = re.search(r'data-txd="(\d+)">Supermercato Esselunga', mov).group(1)
    v1 = client.get("/versione").json()["v"]
    assert f"_v={v1}" in client.get("/").text                                  # stessa versione dei link delle schede
    assert client.get("/versione").headers["cache-control"] == "no-store"
    client.post(f"/movimenti/{tx_id}/nota", data={"csrf": tok, "note": "cena"}, follow_redirects=False)
    v2 = client.get("/versione").json()["v"]
    assert v2 != v1 and f"_v={v2}" in client.get("/").text


def test_name_store_behind_company(client):
    tok = login(client)
    _import(client, tok)
    mov = client.get("/movimenti?month=2026-03").text
    tx_id = re.search(r'data-txd="(\d+)">Negozio Sconosciuto Xyz', mov).group(1)
    det = client.get(f"/movimenti/{tx_id}?frag=1").text
    assert "Esercente (dalla banca): <strong>NEGOZIO SCONOSCIUTO XYZ</strong>" in det
    assert "google.com/search?q=NEGOZIO+SCONOSCIUTO+XYZ" in det
    cat_id = re.search(r'name="category_id">\s*<option value="">[^<]*</option>\s*<option value="(\d+)"', det).group(1)
    r = client.post(f"/movimenti/{tx_id}/negozio", data={"csrf": tok, "store": "  Ferramenta   Rossi ", "category_id": cat_id},
                    follow_redirects=True)
    assert "ora si chiama «Ferramenta Rossi»: 1 movimento" in r.text and "nuova categoria" in r.text
    mov = client.get("/movimenti?month=2026-03").text
    assert f'data-txd="{tx_id}">Ferramenta Rossi' in mov
    assert f'data-txd="{tx_id}">' in client.get("/movimenti?month=2026-03&q=ferramenta").text   # si cerca anche per nome
    det = client.get(f"/movimenti/{tx_id}?frag=1").text
    assert 'value="Ferramenta Rossi"' in det and "Negozio Sconosciuto Xyz" in det     # descrizione originale conservata
    r = client.post(f"/movimenti/{tx_id}/negozio", data={"csrf": tok, "store": "Ferramenta Rossi Snc"}, follow_redirects=True)
    assert "ora si chiama «Ferramenta Rossi Snc»" in r.text
    assert client.post(f"/movimenti/{tx_id}/negozio", data={"csrf": tok, "store": " "}, follow_redirects=True).text.count("Nome non salvato") == 1
    assert client.post(f"/movimenti/{tx_id}/negozio", data={"store": "x"}).status_code == 403     # senza CSRF


def test_review_by_merchant_save_confirm_and_bulk(client):
    tok = login(client)
    _import(client, tok)
    page = client.get("/da-rivedere").text
    assert "Per esercente" in page and "NEGOZIO SCONOSCIUTO XYZ" in page and "Cerca su Google" in page
    assert "Conferma tutte quelle sopra" not in page                          # nessuna proposta AI per ora
    cat_id = re.search(r'<option value="(\d+)"[^>]*>Spesa alimentare › Supermercato</option>', page).group(1)
    r = client.post("/esercenti/salva", data={"csrf": tok, "key": "NEGOZIO SCONOSCIUTO XYZ", "category_id": cat_id,
                                              "brand": "Mercatino Finto"}, follow_redirects=True)
    assert "«Mercatino Finto»: 1 movimento categorizzato" in r.text and "NEGOZIO SCONOSCIUTO XYZ</strong>" not in r.text
    assert 'data-txd' in client.get("/movimenti?month=2026-03").text and ">Mercatino Finto<" in client.get("/movimenti?month=2026-03").text
    assert client.post("/esercenti/salva", data={"key": "X", "category_id": cat_id}).status_code == 403    # senza CSRF
    r = client.post("/esercenti/salva", data={"csrf": tok, "key": "X", "category_id": ""}, follow_redirects=True)
    assert "Scegli una categoria" in r.text


def test_review_ai_proposals_never_applied_until_confirmed(client):
    from budget.core.categorize.engine import save_ai_proposal
    from budget.core.db.connection import connect, transaction as _tr
    tok = login(client)
    _import(client, tok)
    page = client.get("/da-rivedere").text
    sup = int(re.search(r'<option value="(\d+)"[^>]*>Spesa alimentare › Supermercato</option>', page).group(1))
    c = connect(client.app.state.settings.db_path)
    with _tr(c):
        save_ai_proposal(c, "NEGOZIO SCONOSCIUTO XYZ", brand="Bottega Finta", activity="alimentari", category_id=sup,
                         ai_category="Spesa alimentare › Supermercato", confidence=0.95, reason="motivo finto",
                         sources_json='["https://esempio.invalid/fonte", "javascript:alert(1)"]', grounded=True)
        save_ai_proposal(c, "PAYPAL EUROPE SARL ET CIE SCA", brand="PayPal", activity="pagamenti", category_id=sup,
                         ai_category="Spesa", confidence=0.6, reason="incerto", sources_json="[]", grounded=False)
    c.close()
    page = client.get("/da-rivedere").text
    assert page.index("Bottega Finta") < page.index("PayPal")                 # confidenza decrescente
    assert "95%" in page and "con ricerca web" in page and 'href="https://esempio.invalid/fonte"' in page
    assert "javascript:alert" not in page                                     # solo link https
    assert 'data-confirm="Confermare tutte le 1 proposte' in page             # solo quella sopra 0,9
    mov = client.get("/movimenti?month=2026-03").text
    assert ">Bottega Finta<" not in mov                                       # proposta: non applicata
    r = client.post("/esercenti/conferma-sicure", data={"csrf": tok}, follow_redirects=True)
    assert "Confermate 1 proposte" in r.text
    assert ">Bottega Finta<" in client.get("/movimenti?month=2026-03").text
    assert "PayPal" in client.get("/da-rivedere").text                        # sotto 0,9: resta da rivedere


def test_review_sections_select_many_confirm_and_undo_on_site(client):
    import json
    from budget.core.categorize.engine import save_ai_proposal
    from budget.core.db.connection import connect, transaction as _tr
    tok = login(client)
    _import(client, tok)
    page = client.get("/da-rivedere").text                                    # senza proposte si apre «Da categorizzare»
    assert 'class="on" href="/da-rivedere?sezione=categorizza"' in page and "Da confermare <span class=\"n\">(0)</span>" in page
    assert 'id="rvsel-toggle"' not in page
    sup = int(re.search(r'<option value="(\d+)"[^>]*>Spesa alimentare › Supermercato</option>', page).group(1))
    c = connect(client.app.state.settings.db_path)
    with _tr(c):
        save_ai_proposal(c, "NEGOZIO SCONOSCIUTO XYZ", brand="Bottega Finta", activity="alimentari", category_id=sup,
                         ai_category="Spesa alimentare › Supermercato", confidence=0.95, reason="motivo finto",
                         sources_json="[]", grounded=False)
        save_ai_proposal(c, "PAYPAL EUROPE SARL ET CIE SCA", brand="PayPal", activity="pagamenti", category_id=None,
                         ai_category="Inventata", confidence=0.6, reason="incerto", sources_json="[]", grounded=False)
    c.close()
    page = client.get("/da-rivedere").text                                    # ora si apre «Da confermare»
    assert 'class="on" href="/da-rivedere?sezione=conferma"' in page and "Bottega Finta" in page
    assert 'id="rvsel-toggle"' in page and "Seleziona tutti" in page and "Conferma selezionati" in page
    assert page.count('class="rvpick"') == 1                                  # solo la proposta con una categoria valida
    assert "Conferma tutte quelle sopra" in page
    other = client.get("/da-rivedere?sezione=categorizza").text
    assert "Bottega Finta" not in other and 'id="rvsel-toggle"' not in other and "Conferma tutte quelle sopra" not in other
    assert "Bottega Finta" not in client.get("/da-rivedere?sezione=categorizza&vista=movimenti").text
    for path in ("/", "/movimenti"):
        assert re.search(r"<strong>\d+</strong> da confermare · <strong>\d+</strong> da categorizzare|\d+ da confermare · \d+ da categorizzare",
                         client.get(path).text)
    item = json.dumps({"kind": "rule", "key": "NEGOZIO SCONOSCIUTO XYZ", "dir": "out"})
    bad = json.dumps({"kind": "rule", "key": "PAYPAL EUROPE SARL ET CIE SCA", "dir": "out"})
    assert client.post("/esercenti/conferma-selezionati", data={"item": [item]}).status_code == 403          # senza CSRF
    assert client.post("/esercenti/annulla-conferma", data={}).status_code == 403
    r = client.post("/esercenti/conferma-selezionati", data={"csrf": tok, "item": [item, bad]}, follow_redirects=True)
    assert "Confermata 1 proposta: 1 movimento categorizzato (1 non più in attesa, saltate)." in r.text
    assert "Ultima conferma multipla" in r.text and 'action="/esercenti/annulla-conferma"' in r.text
    assert ">Bottega Finta<" in client.get("/movimenti?month=2026-03").text
    r = client.post("/esercenti/annulla-conferma", data={"csrf": tok}, follow_redirects=True)
    assert "Conferma annullata: 1 movimento è tornato da confermare." in r.text and "Ultima conferma multipla" not in r.text
    assert ">Bottega Finta<" not in client.get("/movimenti?month=2026-03").text and 'class="rvpick"' in r.text
    r = client.post("/esercenti/annulla-conferma", data={"csrf": tok}, follow_redirects=True)
    assert "Non c&#39;è più nulla da annullare" in r.text or "Non c'è più nulla da annullare" in r.text
    r = client.post("/esercenti/conferma-selezionati", data={"csrf": tok}, follow_redirects=True)
    assert "Nessuna proposta selezionata" in r.text
