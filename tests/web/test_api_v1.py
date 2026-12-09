"""API JSON v1 per l'app iOS (MVP 1). Dati INTERAMENTE FINTI (vedi tests/conftest.py)."""
import pytest
from fastapi.testclient import TestClient

from tests.web.test_auth import make_client
from tests.web.test_web import PW, _import, login, totp_code


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)


def api_login(c: TestClient):
    """Accesso completo via API: password, poi 2FA. Presuppone la 2FA già configurata."""
    r = c.post("/api/v1/auth/login", json={"password": PW})
    assert r.status_code == 200, r.text
    assert r.json()["stage"] == "password_ok"
    r = c.post("/api/v1/auth/2fa", json={"code": totp_code(c)})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    return r.json()


def test_meta_is_public_and_api_requires_auth(client):
    assert client.get("/api/v1/meta").json() == {
        "app": "traccia", "api": 1, "mvp": 1,
        "features": ["overview", "transactions", "cash"]}
    for p in ("/api/v1/accounts", "/api/v1/overview", "/api/v1/transactions",
              "/api/v1/transactions/1", "/api/v1/categories", "/api/v1/cash"):
        r = client.get(p)
        assert r.status_code == 401, (p, r.status_code, r.text)
        assert r.json() == {"error": "sessione scaduta"}
    assert client.post("/api/v1/cash/entries", json={}).status_code == 401
    assert client.post("/api/v1/auth/logout").status_code == 401


def test_api_login_wrong_password_and_wrong_2fa(client):
    r = client.post("/api/v1/auth/login", json={"password": "sbagliata-finta"})
    assert r.status_code == 401 and r.json() == {"error": "Password errata."}
    r = client.post("/api/v1/auth/2fa", json={"code": "000000"})
    assert r.status_code == 409  # prima serve la password


def test_api_login_full_flow_needs_enrollment_first(client):
    # Prima volta: la 2FA non è configurata -> stage enrolling, l'app rimanda al sito.
    r = client.post("/api/v1/auth/login", json={"password": PW})
    assert r.status_code == 200
    assert r.json()["stage"] == "enrolling"
    assert r.json()["needs_enrollment"] is True
    # Dopo la configurazione via web, il flusso API funziona (login via web per iscriversi).
    login(client)
    client.cookies.clear()
    api_login(client)
    assert client.get("/api/v1/accounts").status_code == 200


def test_api_2fa_wrong_code(client):
    login(client)
    client.cookies.clear()
    client.post("/api/v1/auth/login", json={"password": PW})
    r = client.post("/api/v1/auth/2fa", json={"code": "000000"})
    assert r.status_code == 401 and r.json() == {"error": "Codice non valido."}
    assert client.get("/api/v1/overview").status_code == 401


def test_overview_and_transactions_with_fake_data(client):
    tok = login(client)
    _import(client, tok)
    # La sessione web è già attiva: l'API usa lo stesso cookie di sessione.
    r = client.get("/api/v1/overview", params={"month": "2026-03"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["month"] == "2026-03"
    assert data["income_cents"] > 0 and data["expense_cents"] > 0
    assert data["net_cents"] == data["income_cents"] - data["expense_cents"]
    assert data["accounts"] and data["total_cents"] is not None
    assert data["categories"] and all("pct" in c for c in data["categories"])
    assert len(data["months"]) == 12 and data["months"][-1]["month"] == "2026-03"
    assert data["latest_month"] == "2026-03"

    r = client.get("/api/v1/transactions", params={"month": "2026-03"})
    assert r.status_code == 200
    page = r.json()
    assert page["total"] >= 7 and len(page["items"]) == page["total"]
    first = page["items"][0]
    for k in ("id", "booking_date", "account", "description", "amount_cents", "kind"):
        assert k in first, k
    r = client.get("/api/v1/transactions",
                   params={"month": "2026-03", "direction": "out"})
    assert all(i["amount_cents"] < 0 for i in r.json()["items"])
    r = client.get("/api/v1/transactions", params={"month": "2026-03", "limit": 2})
    assert r.json()["has_more"] is True and len(r.json()["items"]) == 2
    r = client.get("/api/v1/transactions", params={"month": "2026-03", "limit": 2, "offset": 2})
    assert r.json()["items"] and r.json()["offset"] == 2
    tx_id = page["items"][0]["id"]
    r = client.get(f"/api/v1/transactions/{tx_id}")
    assert r.status_code == 200 and r.json()["id"] == tx_id
    assert client.get("/api/v1/transactions/999999").status_code == 404


def test_overview_validation(client):
    login(client)
    assert client.get("/api/v1/overview", params={"month": "2026-13"}).status_code == 400
    assert client.get("/api/v1/overview", params={"account": "9999"}).status_code == 400
    assert client.get("/api/v1/transactions", params={"direction": "x"}).status_code == 400
    assert client.get("/api/v1/transactions", params={"sort": "x"}).status_code == 400


def test_accounts_and_categories(client):
    login(client)
    r = client.get("/api/v1/accounts")
    assert r.status_code == 200
    assert r.json()["accounts"] and "total_cents" in r.json()
    assert all("shown_cents" in a for a in r.json()["accounts"])
    r = client.get("/api/v1/categories")
    assert r.status_code == 200 and r.json()["categories"]


def test_cash_get_and_post(client):
    login(client)
    r = client.get("/api/v1/cash")
    assert r.status_code == 200, r.text
    cash = r.json()
    assert cash["account_id"] and isinstance(cash["balance_cents"], int)
    assert cash["categories"]
    entry = {"v": 1, "id": "ios-test-000001", "type": "expense",
             "text": "12,50 caffè finto", "occurred_at": "2026-03-15T10:00:00+01:00"}
    r = client.post("/api/v1/cash/entries", json=entry)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["status"] == "imported"
    assert r.json()["transaction_id"]
    r = client.post("/api/v1/cash/entries", json=entry)  # idempotente
    assert r.status_code == 200 and r.json()["status"] == "duplicate"
    r = client.post("/api/v1/cash/entries",
                    json={"v": 1, "id": "ios-test-000002", "type": "reconcile", "amount": "35,50"})
    assert r.status_code == 200 and r.json()["status"] == "imported"
    r = client.post("/api/v1/cash/entries", json={"v": 1, "id": "x", "type": "expense"})
    assert r.status_code == 400
    assert client.get("/api/v1/cash").json()["items"]


def test_api_logout_revokes_session(client):
    login(client)
    r = client.post("/api/v1/auth/logout")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert client.get("/api/v1/overview").status_code == 401
