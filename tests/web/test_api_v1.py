"""API JSON v1 per l'app iOS (MVP 1). Dati INTERAMENTE FINTI (vedi tests/conftest.py)."""
import re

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
    meta = client.get("/api/v1/meta").json()
    assert meta["version"] is None or re.fullmatch(r"[0-9a-f]{7,40}", meta["version"])     # commit breve del server
    assert meta == {
        "app": "traccia", "api": 1, "mvp": 1, "version": meta["version"],
        "features": ["overview", "transactions", "cash", "budgets", "tx-edit", "report", "bank", "manage", "stats", "ai-usage"]}
    for p in ("/api/v1/accounts", "/api/v1/overview", "/api/v1/transactions",
              "/api/v1/transactions/1", "/api/v1/categories", "/api/v1/cash", "/api/v1/budgets",
              "/api/v1/report", "/api/v1/bank", "/api/v1/budgets/settings", "/api/v1/recurring", "/api/v1/review",
              "/api/v1/categories/tree", "/api/v1/rules", "/api/v1/import", "/api/v1/stats", "/api/v1/ai/usage"):
        r = client.get(p)
        assert r.status_code == 401, (p, r.status_code, r.text)
        assert r.json() == {"error": "sessione scaduta"}
    assert client.post("/api/v1/cash/entries", json={}).status_code == 401
    assert client.post("/api/v1/bank/sync").status_code == 401
    for p in ("/api/v1/budgets", "/api/v1/recurring/refresh", "/api/v1/recurring/1", "/api/v1/review/merchant",
              "/api/v1/review/confirm", "/api/v1/review/confirm-confident", "/api/v1/categories", "/api/v1/categories/1",
              "/api/v1/rules", "/api/v1/rules/apply", "/api/v1/rules/1", "/api/v1/import/confirm", "/api/v1/import/cancel"):
        assert client.post(p, json={}).status_code == 401, p
    assert client.post("/api/v1/import/preview", data={"account": "MPS"},
                       files={"file": ("x.xlsx", b"x", "application/octet-stream")}).status_code == 401
    for p in ("note", "category", "store"):
        assert client.post(f"/api/v1/transactions/1/{p}", json={}).status_code == 401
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
    r = client.get("/api/v1/transactions", params={"month": "2026-03", "q": "esselunga"})     # ricerca: parametro «q»
    assert 1 <= r.json()["total"] < page["total"] and all("sselunga" in i["description"] for i in r.json()["items"])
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


def test_overview_has_same_data_as_site_dashboard(client):
    """Panoramica dell'app = Panoramica del sito: stessi numeri, stesse funzioni (dati finti)."""
    from datetime import date
    from budget.core.db.connection import connect, transaction
    from budget.core.money import format_eur
    from tests.core.test_planning import tx

    tok = login(client)
    _import(client, tok)
    today = date.today()
    this_month = today.strftime("%Y-%m")
    conn = connect(client.app.state.settings.db_path)
    with transaction(conn):
        tx(conn, today.replace(day=1).isoformat(), 150000, "Stipendio Finto", "entrate/stipendio")
        tx(conn, today.replace(day=1).isoformat(), -4200, "Supermercato Finto", "spesa-alimentare/supermercato")
        conn.execute("INSERT INTO bank_connections(aspsp_name, aspsp_country, status, valid_until, history_status,"
                     " last_success_sync_at, last_synced_date) VALUES ('Banca Finta','IT','active','2027-05-26T00:00:00Z',"
                     "'skipped','2026-11-27T05:00:12Z','2026-11-27')")
        cid = conn.execute("SELECT max(id) FROM bank_connections").fetchone()[0]
        conn.execute("INSERT INTO bank_connection_accounts(connection_id, account_id, provider_account_uid, enabled)"
                     " VALUES (?, 1, 'uid-finto', 1)", (cid,))
    conn.close()

    d = client.get("/api/v1/overview", params={"month": "2026-03", "account": "1"}).json()
    page = client.get("/?month=2026-03").text
    # riquadri: stessi importi e stesse percentuali del sito
    for cents in (d["income_cents"], d["expense_cents"], d["account"]["shown_cents"]):
        assert format_eur(cents) in page
    assert format_eur(d["net_cents"], signed=True) in page
    assert d["prev_month"] == "2026-02" and d["income_delta_pct"] is None        # febbraio senza dati: nessuna %
    assert d["account"]["id"] == 1 and "pending_cents" in d["account"] and "available_as_of" in d["account"]
    assert d["forecast"] is None                                                 # solo sul mese in corso
    assert d["sync"]["last_ok"].startswith("2026-11-27") and d["sync"]["next"] and d["sync"]["error"] is None
    assert f">{d['review_count']}</span>" in page
    # categorie: colore stabile, variazione sul mese prima («nuovo» = None), percentuale, anello
    assert d["categories"] and all(c["color_slot"] in (None, 1, 2, 3, 4, 5, 6, 7) for c in d["categories"])
    assert all(c["delta_pct"] is None and c["prev_amount_cents"] == 0 for c in d["categories"])
    for c in d["categories"]:
        assert c["name"] in page and format_eur(c["amount_cents"]) in page
    assert d["donut"] and sum(r["amount_cents"] for r in d["donut"]) == sum(c["amount_cents"] for c in d["categories"])
    assert 98 <= sum(r["pct"] for r in d["donut"]) <= 102
    assert all({"month", "income_cents", "expense_cents", "net_cents"} <= set(m) for m in d["months"])
    # toccando una categoria: i movimenti di quella categoria e di quel mese
    cat = d["categories"][0]
    r = client.get("/api/v1/transactions", params={"month": "2026-03", "account": "1", "category": cat["category_id"],
                                                   "direction": "out"}).json()
    assert r["total"] >= 1 and -r["total_cents"] == cat["amount_cents"]

    # mese in corso: previsione di fine mese e variazione sul mese precedente
    now = client.get("/api/v1/overview", params={"month": this_month, "account": "1"}).json()
    page_now = client.get(f"/?month={this_month}").text
    assert now["forecast"] and format_eur(now["forecast"]["projected_cents"]) in page_now
    assert f"tra {now['forecast']['days_left']} giorni" in page_now
    f = now["forecast"]
    assert f["projected_cents"] == (f["balance_cents"] + f["recurring_cents"] + f["bills_cents"]
                                    + f["variable_cents"] + f["card_cents"])


def test_transaction_detail_and_edits_like_site_panel(client):
    """Dettaglio e modifiche di un movimento: stessi dati e stesso effetto del pannello del sito (dati finti)."""
    tok = login(client)
    _import(client, tok)
    items = client.get("/api/v1/transactions", params={"month": "2026-03", "q": "sconosciuto"}).json()["items"]
    tx_id = items[0]["id"]
    d = client.get(f"/api/v1/transactions/{tx_id}").json()
    assert d["company"] == "NEGOZIO SCONOSCIUTO XYZ" and d["store"] is None and d["editable"] is True
    assert d["description_raw"] and "Negozio Sconosciuto Xyz" in d["description_raw"]
    assert d["source_label"] and d["kind_label"] == "spesa" and d["needs_review"] is True
    assert "IT60X0542811101000000123456" not in str(d)                       # IBAN mai in chiaro
    page = client.get(f"/movimenti/{tx_id}?frag=1").text
    assert d["source_label"] in page and d["category_source_label"] in page

    # nota: stessa pulizia del sito (spazi, 500 caratteri), cancellabile
    r = client.post(f"/api/v1/transactions/{tx_id}/note", json={"note": "  regalo   per Anna  "}).json()
    assert r["ok"] and r["transaction"]["note"] == "regalo per Anna"
    assert "regalo per Anna" in client.get(f"/movimenti/{tx_id}?frag=1").text
    assert client.post(f"/api/v1/transactions/{tx_id}/note", json={"note": ""}).json()["transaction"]["note"] is None
    assert client.post("/api/v1/transactions/999999/note", json={"note": "x"}).status_code == 404
    assert client.post(f"/api/v1/transactions/{tx_id}/note", json={"note": 5}).status_code == 400

    # categoria: scelta tua, il movimento esce da «da rivedere»
    cats = [c for c in client.get("/api/v1/categories").json()["categories"] if not c["is_parent"]]
    hobby = next(c for c in cats if c["label"] == "Tempo libero › Hobby")
    r = client.post(f"/api/v1/transactions/{tx_id}/category", json={"category_id": hobby["id"]}).json()
    assert r["transaction"]["category"] == "Tempo libero › Hobby" and r["transaction"]["needs_review"] is False
    assert r["transaction"]["category_source_label"] == "scelta tua"
    assert client.post(f"/api/v1/transactions/{tx_id}/category", json={"category_id": 999999}).status_code == 400
    assert client.post(f"/api/v1/transactions/{tx_id}/category", json={}).status_code == 400

    # nome del negozio: vale per tutti i movimenti dell'esercente e si vede anche sul sito
    r = client.post(f"/api/v1/transactions/{tx_id}/store", json={"store": "  Ferramenta   Rossi "}).json()
    assert r["ok"] and r["renamed"] == 1 and r["transaction"]["store"] == "Ferramenta Rossi"
    assert f'data-txd="{tx_id}">Ferramenta Rossi' in client.get("/movimenti?month=2026-03").text
    assert client.post(f"/api/v1/transactions/{tx_id}/store", json={"store": " "}).status_code == 400


def test_budgets_same_as_site_page(client):
    from budget.core.money import format_eur

    tok = login(client)
    _import(client, tok)
    assert client.get("/api/v1/budgets", params={"month": "2026-03"}).json()["items"] == []
    cats = client.get("/api/v1/categories").json()["categories"]
    spesa = next(c for c in cats if c["label"] == "Spesa alimentare")
    client.post("/budget", data={"csrf": tok, "category_id": spesa["id"], "amount": "50", "valid_from": "2026-03"})
    b = client.get("/api/v1/budgets", params={"month": "2026-03"}).json()
    it = b["items"][0]
    assert it["category"] == "Spesa alimentare" and it["limit_cents"] == 5000 and it["spent_cents"] == 4520
    assert it["pct"] == 90 and it["level"] == "warn" and it["left_cents"] == 480
    assert b["budget_total_cents"] == 5000 and b["spent_total_cents"] == 4520 and b["month_expense_cents"] > 0
    page = client.get("/budget?month=2026-03").text
    assert "⚠ 90%" in page and format_eur(it["spent_cents"]) in page and format_eur(it["left_cents"]) in page
    assert client.get("/api/v1/budgets", params={"month": "marzo"}).status_code == 400


def test_report_same_as_site_page(client):
    from budget.core.money import format_eur

    tok = login(client)
    _import(client, tok)
    r = client.get("/api/v1/report", params={"month": "2026-03", "months": 3, "account": "1"}).json()
    assert r["period"] == ["2026-01", "2026-02", "2026-03"] and r["months"] == 3
    assert r["rows"] and all(len(row["amounts"]) == 3 for row in r["rows"])
    page = client.get("/report?month=2026-03&months=3").text
    for row in r["rows"]:
        assert row["name"] in page and row["amounts"][-1] == row["last"] and row["total"] == sum(row["amounts"])
        assert format_eur(row["last"], with_symbol=False) in page
    assert r["col_max"] == max(max(row["amounts"]) for row in r["rows"])
    assert len(r["split"]) == 3 and r["split"][-1]["month"] == "2026-03"
    assert r["split"][-1]["total"] == r["split"][-1]["cash"] + r["split"][-1]["electronic"]
    assert set(r["coverage"]) == {"nodata", "partial_first", "in_progress"}
    assert client.get("/api/v1/report", params={"months": 99}).json()["months"] == 24      # come sul sito: 2–24
    assert client.get("/api/v1/report", params={"month": "x"}).status_code == 400


def _import_more_months(c, tok):
    """Altri movimenti finti a gennaio e febbraio 2026, oltre a quelli di marzo di _import."""
    from tests.conftest import build_mps_xlsx, pos, sdd, stipendio
    lines = [pos("2026-01-10", "Supermercato Esselunga Finto", -80.00), pos("2026-02-03", "Bar Del Corso Finto", -3.00),
             pos("2026-02-14", "Supermercato Esselunga Finto", -60.50), stipendio("2026-02-27", 1500.00),
             sdd("2026-01-15", "Paypal Europe S.a.r.l. Et Cie S.c.a", -10.99)]
    r = c.post("/importa", data={"csrf": tok, "account": "MPS"},
               files={"file": ("m.xlsx", build_mps_xlsx(lines, as_of="28/02/26"), "application/octet-stream")})
    assert r.status_code == 200 and "<dt>Nuovi movimenti</dt><dd>5</dd>" in r.text
    assert c.post("/importa/conferma", data={"csrf": tok}, follow_redirects=False).status_code == 303


def _all_tx(c, month):
    return c.get("/api/v1/transactions", params={"month": month, "account": "all", "limit": 100}).json()["items"]


def test_stats_totals_filters_and_transactions(client):
    tok = login(client)
    _import(client, tok)
    _import_more_months(client, tok)
    months = ["2026-01", "2026-02", "2026-03"]
    # valori attesi ricavati dai Movimenti (altra strada): spese e entrate vere, trasferimenti esclusi
    tx = [t for m in months for t in _all_tx(client, m) if t["kind"] != "transfer"]
    spese = [t for t in tx if t["amount_cents"] < 0]
    s = client.get("/api/v1/stats", params={"months": 3, "account": "all"}).json()
    assert s["period"] == months and s["months"] == 3 and (s["month_from"], s["month_to"]) == ("2026-01", "2026-03")
    assert s["expense_total_cents"] == -sum(t["amount_cents"] for t in spese) == 23578
    assert s["expense_count"] == len(spese) == 10
    assert s["income_total_cents"] == sum(t["amount_cents"] for t in tx if t["amount_cents"] > 0 and t["kind"] != "adjustment")
    for row in s["monthly"]:
        del_mese = [t for t in tx if t["booking_date"].startswith(row["month"])]
        assert row["expense_cents"] == -sum(t["amount_cents"] for t in del_mese if t["amount_cents"] < 0)
        assert row["income_cents"] == sum(t["amount_cents"] for t in del_mese if t["amount_cents"] > 0)
    # media mensile: gennaio è parziale (i dati iniziano il 10) e non entra, come nel Report
    assert s["coverage"]["partial_first"] == "2026-01" and s["average_months"] == 2
    assert s["monthly_average_cents"] == round((s["monthly"][1]["expense_cents"] + s["monthly"][2]["expense_cents"]) / 2)
    # spesa più alta
    piu_alta = min(spese, key=lambda t: t["amount_cents"])
    assert s["max_expense"]["id"] == piu_alta["id"] and s["max_expense"]["amount_cents"] == -8000
    # ripartizione per sottocategoria: somma = totale, percentuali sul totale
    assert sum(r["amount_cents"] for r in s["by_subcategory"]) == s["expense_total_cents"]
    assert s["by_subcategory"][0]["name"] == "Supermercato" and s["by_subcategory"][0]["parent"] == "Spesa alimentare"
    for r in s["by_subcategory"]:
        assert r["pct"] == round(r["amount_cents"] * 100 / s["expense_total_cents"])
        assert r["amount_cents"] == -sum(t["amount_cents"] for t in spese if t["category_id"] == r["category_id"])
    # top esercenti, in ordine di spesa
    top = s["top_merchants"]
    assert [m["amount_cents"] for m in top] == sorted((m["amount_cents"] for m in top), reverse=True)
    assert top[0]["label"] == "Supermercato Esselunga Finto" and top[0]["amount_cents"] == 18570 and top[0]["count"] == 3
    assert {m["key"] for m in top} <= {m["key"] for m in s["merchant_options"]}
    # elenco dei movimenti filtrati: entrate e uscite, dal più recente
    assert s["transactions"]["total"] == len(tx) and len(s["transactions"]["items"]) == len(tx)
    dates = [t["booking_date"] for t in s["transactions"]["items"]]
    assert dates == sorted(dates, reverse=True)

    # filtro categoria (principale) e sottocategoria
    cat = s["by_subcategory"][0]
    f = client.get("/api/v1/stats", params={"months": 3, "account": "all", "category": cat["parent_id"]}).json()
    assert f["expense_total_cents"] == cat["amount_cents"] and f["category_id"] == cat["parent_id"]
    assert all(t["category_id"] == cat["category_id"] for t in f["transactions"]["items"])
    g = client.get("/api/v1/stats", params={"months": 3, "account": "all", "subcategory": cat["category_id"]}).json()
    assert g["category_id"] == cat["parent_id"] and g["subcategory_id"] == cat["category_id"]     # categoria dedotta
    assert g["expense_total_cents"] == cat["amount_cents"] and [r["pct"] for r in g["by_subcategory"]] == [100]
    # filtro esercente: resta tra le scelte anche se è l'unico
    bar = next(m for m in top if m["label"] == "Bar Del Corso Finto")
    h = client.get("/api/v1/stats", params={"months": 3, "account": "all", "merchant": bar["key"]}).json()
    assert h["expense_total_cents"] == 600 and h["expense_count"] == 3 and h["transactions"]["total"] == 3
    assert [m["key"] for m in h["top_merchants"]] == [bar["key"]]
    assert len(h["merchant_options"]) == len(s["merchant_options"])
    # intervallo libero (anche in ordine inverso) e pagine
    r = client.get("/api/v1/stats", params={"from": "2026-02", "to": "2026-02", "account": "all"}).json()
    assert r["period"] == ["2026-02"] and r["months"] is None and r["expense_total_cents"] == 6350
    r2 = client.get("/api/v1/stats", params={"from": "2026-03", "to": "2026-02", "account": "all", "limit": 2, "offset": 2}).json()
    assert r2["period"] == ["2026-02", "2026-03"]
    assert r2["transactions"]["has_more"] and len(r2["transactions"]["items"]) == 2 and r2["transactions"]["offset"] == 2
    # nessun dato: tutto a zero, niente errori
    z = client.get("/api/v1/stats", params={"from": "2020-01", "to": "2020-03", "account": "all"}).json()
    assert z["expense_total_cents"] == 0 and z["max_expense"] is None and z["by_subcategory"] == [] and z["average_months"] == 0


def test_stats_validation(client):
    tok = login(client)
    _import(client, tok)
    for params in ({"months": 5}, {"from": "2026-01"}, {"from": "2026-01", "to": "x"}, {"category": "abc"},
                   {"category": 999999}, {"subcategory": 999999}, {"account": "999"}):
        assert client.get("/api/v1/stats", params=params).status_code == 400, params
    s = client.get("/api/v1/stats", params={"account": "all"}).json()
    child = next(r for r in s["by_subcategory"] if not r["is_parent"])
    other = next(r for r in s["by_subcategory"] if r["parent_id"] not in (None, child["parent_id"]))
    assert client.get("/api/v1/stats", params={"category": other["parent_id"], "subcategory": child["category_id"]}).status_code == 400
    assert client.get("/api/v1/stats", params={"category": child["category_id"]}).status_code == 400   # non è una principale


def test_stats_same_as_site_report_section(client):
    from budget.core.money import format_eur

    tok = login(client)
    _import(client, tok)
    _import_more_months(client, tok)
    s = client.get("/api/v1/stats", params={"months": 3}).json()
    page = client.get("/report?s_periodo=3").text
    assert 'id="statistiche"' in page and "Spesa per categoria, mese per mese" in page      # il Report resta com'è
    sect = page[page.index('id="statistiche"'):]
    for cents in (s["expense_total_cents"], s["monthly_average_cents"], -s["max_expense"]["amount_cents"], s["income_total_cents"]):
        assert format_eur(cents) in sect
    for r in s["by_subcategory"]:
        assert r["name"] in sect and format_eur(r["amount_cents"]) in sect
    for m in s["top_merchants"]:
        assert m["label"] in sect
    assert sect.count('class="txlink"') == s["transactions"]["total"] and "<svg class=\"chart\"" in sect
    # stessi filtri sul sito: esercente e sottocategoria
    bar = next(m for m in s["top_merchants"] if m["label"] == "Bar Del Corso Finto")
    f = client.get("/api/v1/stats", params={"months": 3, "merchant": bar["key"]}).json()
    sect = client.get("/report", params={"s_periodo": 3, "s_esercente": bar["key"]}).text.split('id="statistiche"')[1]
    assert format_eur(f["expense_total_cents"]) in sect and sect.count('class="txlink"') == f["transactions"]["total"] == 3
    sub = s["by_subcategory"][0]
    sect = client.get("/report", params={"s_periodo": "libero", "s_da": "2026-02", "s_a": "2026-03",
                                         "s_cat": sub["parent_id"], "s_sub": sub["category_id"]}).text.split('id="statistiche"')[1]
    f = client.get("/api/v1/stats", params={"from": "2026-02", "to": "2026-03", "subcategory": sub["category_id"]}).json()
    assert format_eur(f["expense_total_cents"]) in sect and "feb 26 – mar 26" in sect
    # intervallo libero incompleto: avviso, niente errore
    assert "Intervallo libero: scegli" in client.get("/report?s_periodo=libero").text


def test_ai_usage_api_and_site_page(client):
    """«Uso AI»: stessi dati per app (API) e sito. Contatori finti scritti direttamente nel database di prova."""
    from datetime import datetime, timezone

    from budget.core import ai_guard
    from budget.core.db.connection import connect
    login(client)
    api_login(client)
    d = client.get("/api/v1/ai/usage").json()
    assert d["state"] == "off" and d["state_label"] == "Spenta"            # predefinito: AI spenta
    assert d["mode"]["free_only"] is True and d["mode"]["grounding"] is False and d["mode"]["model"]
    assert d["today"]["cap"] == 20 and d["today"]["calls"] == 0 and d["today"]["pct"] == 0
    assert d["month"]["calls"] == 0 and len(d["month"]["days"]) >= 28 and d["last_error"] is None and d["last_429"] is None
    assert d["reminder"].startswith("La chiave deve essere di un progetto Google senza fatturazione")
    assert "chiave-" not in str(d) and "api_key" not in str(d)             # mai la chiave nelle risposte

    db = connect(client.app.state.settings.db_path)
    now = datetime.now(timezone.utc)
    ai_guard.add_usage(db, calls=16, errors=2, rate_limited=1, tokens_in=1200, tokens_out=300, now=now)
    ai_guard._set_state(db, last_429_at=ai_guard._iso(now), last_429="categorizzazione: HTTP 429: finto",
                        last_error_at=ai_guard._iso(now), last_error="categorizzazione: errore finto")
    db.close()
    d = client.get("/api/v1/ai/usage").json()
    assert d["today"]["calls"] == 16 and d["today"]["pct"] == 80 and d["today"]["rate_limited"] == 1
    m = d["month"]
    assert (m["calls"], m["errors"], m["rate_limited"], m["tokens_in"], m["tokens_out"]) == (16, 2, 1, 1200, 300)
    assert sum(x["calls"] for x in m["days"]) == 16 and m["month"] == d["today"]["day"][:7]
    assert d["last_429"]["text"].endswith("HTTP 429: finto") and re.fullmatch(r"\d\d/\d\d/\d{4} \d\d:\d\d", d["last_429"]["at_local"])
    assert d["last_error"]["text"].endswith("errore finto")
    other = client.get("/api/v1/ai/usage?month=2020-01").json()
    assert other["month"]["month"] == "2020-01" and other["month"]["calls"] == 0 and len(other["month"]["days"]) == 31
    assert other["today"]["calls"] == 16
    assert client.get("/api/v1/ai/usage?month=2026-13").status_code == 400
    assert client.get("/api/v1/ai/usage?month=dicembre").status_code == 400

    page = client.get("/impostazioni/ai")                                   # la pagina del sito mostra gli stessi numeri
    assert page.status_code == 200
    t = page.text
    assert "<h1>Uso AI</h1>" in t and "16 / 20 richieste" in t and 'data-w="80"' in t and "Spenta" in t
    assert d["reminder"] in t and "HTTP 429: finto" in t and "1.200 inviati · 300 ricevuti" in t
    assert "<svg" in t and "style=" not in t                                # grafico lato server, niente stili in linea (CSP)
    assert 'href="/impostazioni/ai"' in client.get("/impostazioni").text
    assert client.get("/impostazioni/ai?month=non-valido").status_code == 200
    assert d["overload_pauses_today"] == 0 and d["mode"]["fallback_model"] is None


def test_ai_usage_page_requires_login(client):
    r = client.get("/impostazioni/ai", follow_redirects=False)
    assert r.status_code in (302, 303, 401)


def test_bank_state_and_sync_with_fake_bank(client, monkeypatch):
    """Stato della banca e «Sincronizza ora» dall'app: banca FINTA, nessuna chiamata reale."""
    from budget.adapters.bank.session_store import MemorySessionStore
    from budget.core.banking.quota import RecordingClient
    from tests.core.test_banking import FakeBank

    bank, store = FakeBank(), MemorySessionStore()
    psu_seen = []

    def fake_client(s, conn=None, source="auto", psu=None):
        psu_seen.append(psu)
        return RecordingClient(bank, conn, source) if conn is not None else bank
    monkeypatch.setattr("budget.adapters.factory.bank_configured", lambda s: True)
    monkeypatch.setattr("budget.adapters.factory.build_bank_client", fake_client)
    monkeypatch.setattr("budget.adapters.factory.build_session_store", lambda s: store)
    monkeypatch.setattr("budget.config.Settings.get",
                        lambda self, k, d=None: "https://localhost:8766/enablebanking/callback"
                        if k == "BUDGET_EB_REDIRECT_URL" else self.env.get(k) or d)
    tok = login(client)
    assert client.get("/api/v1/bank").json() == {"configured": True, "connections": [], "runs": []}
    # collegamento fatto dal sito (flusso della banca nel browser), poi stato e sincronizzazione dall'app
    r = client.post("/banca/collega", data={"csrf": tok}, follow_redirects=True)
    state = re.search(r'state=([^"&]+)"', r.text).group(1)
    client.post("/banca/ritorno", data={"csrf": tok,
                "callback_url": f"https://localhost:8766/enablebanking/callback?code=xyz&state={state}"}, follow_redirects=True)
    client.post("/banca/storico", data={"csrf": tok, "conferma": "SCARICA"}, follow_redirects=True)
    b = client.get("/api/v1/bank").json()
    k = b["connections"][0]
    assert k["status"] == "active" and k["status_label"] == "attivo" and k["can_sync"] and k["days_left"] > 0
    assert k["renew_path"].startswith("/banca/rinnova?c=") and k["accounts"][0]["quota"]["quota"] == 4
    page = client.get("/banca").text
    assert k["name"] in page and f"{k['days_left']} giorni" in page
    used = k["accounts"][0]["quota"]["used"]
    r = client.post("/api/v1/bank/sync").json()
    assert r["ok"] and "già presenti" in r["message"]
    assert r["bank"]["connections"][0]["accounts"][0]["quota"]["used"] == used + 2       # saldo + movimenti
    assert psu_seen[-1] and psu_seen[-1]["Psu-Ip-Address"]                               # utente presente
    assert r["bank"]["runs"][0]["kind"] == "manual" and r["bank"]["runs"][0]["status"] == "ok"


def test_manage_budget_settings_and_set(client):
    tok = login(client)
    _import(client, tok)
    rows = client.get("/api/v1/budgets/settings", params={"month": "2026-03"}).json()["rows"]
    spesa = next(r for r in rows if r["name"] == "Spesa alimentare" and r["is_parent"])
    assert spesa["limit_cents"] is None and all(r["name"] != "Entrate" for r in rows)       # solo categorie di spesa
    r = client.post("/api/v1/budgets", json={"category_id": spesa["category_id"], "amount": "50", "valid_from": "2026-03"})
    assert r.json() == {"ok": True, "message": "Budget impostato: 50,00 € al mese."}
    rows = client.get("/api/v1/budgets/settings", params={"month": "2026-03"}).json()["rows"]
    assert next(x for x in rows if x["category_id"] == spesa["category_id"])["limit_cents"] == 5000
    assert "50,00" in client.get("/budget/imposta?month=2026-03").text                   # si vede anche sul sito
    r = client.post("/api/v1/budgets", json={"category_id": spesa["category_id"], "amount": "", "valid_from": "2026-03"})
    assert r.json()["message"] == "Budget rimosso da questo mese."
    assert client.post("/api/v1/budgets", json={"category_id": spesa["category_id"], "amount": "abc", "valid_from": "2026-03"}).status_code == 400
    assert client.post("/api/v1/budgets", json={"category_id": spesa["category_id"], "amount": "5", "valid_from": "boh"}).status_code == 400


def test_manage_recurring(client):
    from datetime import date
    from budget.core.db.connection import connect, transaction
    from tests.core.test_planning import tx

    login(client)
    today = date.today()
    conn = connect(client.app.state.settings.db_path)
    with transaction(conn):
        for k in range(1, 5):          # stesso addebito per quattro mesi: una ricorrenza
            i = today.year * 12 + today.month - 1 - k
            tx(conn, date(i // 12, i % 12 + 1, 28).isoformat(), -2990, "Abbonamento Finto", "tempo-libero/abbonamenti-digitali")
    conn.close()
    r = client.post("/api/v1/recurring/refresh").json()
    assert r["ok"] and "nuove ricorrenze proposte" in r["message"] and r["rows"]
    row = r["rows"][0]
    assert row["name"] == "Abbonamento Finto" and row["status"] == "proposed" and row["cadence"] == "mensile"
    assert row["amount_cents"] == -2990 and len(row["history"]) == 4
    assert "Abbonamento Finto" in client.get("/ricorrenze").text
    r = client.post(f"/api/v1/recurring/{row['id']}", json={"status": "confirmed"}).json()
    assert r["rows"][0]["status"] == "confirmed"
    assert client.post(f"/api/v1/recurring/{row['id']}", json={"status": "boh"}).status_code == 400
    upcoming = client.get("/api/v1/recurring").json()["upcoming"]
    if today.day < 28:                 # «in arrivo entro fine mese»: dopo il 28 l'addebito del mese è già passato
        assert upcoming[0]["name"] == "Abbonamento Finto"


def test_manage_review_by_merchant(client):
    from budget.core.categorize.engine import save_ai_proposal
    from budget.core.db.connection import connect, transaction

    tok = login(client)
    _import(client, tok)
    r = client.get("/api/v1/review").json()
    keys = [g["key"] for g in r["groups"]]
    assert "NEGOZIO SCONOSCIUTO XYZ" in keys and r["total"] == len(keys) and r["confident"] == 0 and r["tx_total"] >= 1
    g = next(g for g in r["groups"] if g["key"] == "NEGOZIO SCONOSCIUTO XYZ")
    assert g["count"] == 1 and g["total_cents"] == -2000 and not g["has_proposal"] and "Negozio Sconosciuto" in g["sample"]
    # elenco «per movimento»
    per_tx = client.get("/api/v1/transactions", params={"review": "1"}).json()
    assert per_tx["total"] == r["tx_total"] and all(i["needs_review"] for i in per_tx["items"])
    cats = [c for c in client.get("/api/v1/categories").json()["categories"] if not c["is_parent"]]
    sup = next(c for c in cats if c["label"] == "Spesa alimentare › Supermercato")
    # proposta in attesa: mai applicata finché non la confermi; poi conferma delle sicure
    conn = connect(client.app.state.settings.db_path)
    with transaction(conn):
        save_ai_proposal(conn, "NEGOZIO SCONOSCIUTO XYZ", brand="Bottega Finta", activity="alimentari", category_id=sup["id"],
                         ai_category="x", confidence=0.95, reason="motivo finto",
                         sources_json='["https://esempio.invalid/fonte", "javascript:alert(1)"]', grounded=True)
    conn.close()
    r = client.get("/api/v1/review").json()
    g = r["groups"][0]
    assert g["key"] == "NEGOZIO SCONOSCIUTO XYZ" and g["has_proposal"] and g["confidence"] == 0.95 and r["confident"] == 1
    assert g["sources"] == ["https://esempio.invalid/fonte"] and g["proposal_category"] == "Spesa alimentare › Supermercato"
    out = client.post("/api/v1/review/confirm-confident").json()
    assert out["confirmed"] == 1 and out["applied"] == 1
    assert "NEGOZIO SCONOSCIUTO XYZ" not in [x["key"] for x in client.get("/api/v1/review").json()["groups"]]
    # scelta tua per un altro esercente
    other = client.get("/api/v1/review").json()["groups"][0]
    out = client.post("/api/v1/review/merchant", json={"key": other["key"], "category_id": sup["id"], "brand": " Nome  Finto "}).json()
    assert out["ok"] and out["applied"] >= 1 and "«Nome Finto»" in out["message"]
    assert client.post("/api/v1/review/merchant", json={"key": "X"}).status_code == 400
    assert client.post("/api/v1/review/confirm", json={"key": "NESSUNA"}).status_code == 400


def test_manage_categories_and_rules(client):
    tok = login(client)
    _import(client, tok)
    tree = client.get("/api/v1/categories/tree").json()["tree"]
    spesa = next(p for p in tree if p["name"] == "Spesa alimentare")
    assert spesa["children"] and any(p["is_system"] for p in tree) and any(ch["count"] > 0 for ch in spesa["children"])
    r = client.post("/api/v1/categories", json={"name": " Enoteca finta ", "parent_id": spesa["id"]}).json()
    new = next(ch for p in r["tree"] if p["id"] == spesa["id"] for ch in p["children"] if ch["name"] == "Enoteca finta")
    assert "Enoteca finta" in client.get("/categorie").text
    assert client.post("/api/v1/categories", json={"name": "Enoteca finta", "parent_id": spesa["id"]}).status_code == 400   # doppione
    r = client.post(f"/api/v1/categories/{new['id']}", json={"action": "rename", "name": "Enoteca"}).json()
    assert r["ok"]
    r = client.post(f"/api/v1/categories/{new['id']}", json={"action": "toggle"}).json()
    assert not next(ch for p in r["tree"] if p["id"] == spesa["id"] for ch in p["children"] if ch["id"] == new["id"])["is_active"]
    system = next(p for p in tree if p["is_system"])
    assert client.post(f"/api/v1/categories/{system['id']}", json={"action": "toggle"}).status_code == 400

    rules = client.get("/api/v1/rules").json()
    assert rules["rules"] and {f["value"] for f in rules["fields"]} == {"description", "merchant", "counterparty", "bank_category"}
    cats = [c for c in client.get("/api/v1/categories").json()["categories"] if not c["is_parent"]]
    hobby = next(c for c in cats if c["label"] == "Tempo libero › Hobby")
    r = client.post("/api/v1/rules", json={"field": "merchant", "match_type": "contains", "pattern": "sconosciuto",
                                           "category_id": hobby["id"], "direction": "out"}).json()
    assert r["message"] == "Regola creata e applicata a 1 movimenti."
    mine = next(x for x in r["rules"] if x["pattern"] == "sconosciuto")
    assert mine["origin_label"] == "tua" and mine["category"] == "Tempo libero › Hobby" and mine["enabled"]
    assert "sconosciuto" in client.get("/regole").text
    assert client.post("/api/v1/rules", json={"field": "boh", "match_type": "contains", "pattern": "x",
                                              "category_id": hobby["id"]}).status_code == 400
    assert client.post("/api/v1/rules/apply", json={"dry_run": True}).json()["dry_run"] is True
    r = client.post(f"/api/v1/rules/{mine['id']}", json={"action": "toggle"}).json()
    assert not next(x for x in r["rules"] if x["id"] == mine["id"])["enabled"]
    r = client.post(f"/api/v1/rules/{mine['id']}", json={"action": "delete"}).json()
    assert all(x["id"] != mine["id"] for x in r["rules"])
    assert client.post(f"/api/v1/rules/{mine['id']}", json={"action": "delete"}).status_code == 404
    assert client.post("/api/v1/rules/apply", json={}).json()["dry_run"] is False


def test_manage_import_preview_confirm(client):
    from tests.conftest import build_mps_xlsx

    login(client)
    info = client.get("/api/v1/import").json()
    assert "MPS" in info["accounts"] and info["batches"] == []
    data = build_mps_xlsx()
    f = {"file": ("movimenti.xlsx", data, "application/octet-stream")}
    r = client.post("/api/v1/import/preview", data={"account": "MPS"}, files=f).json()
    assert r["ok"] and r["report"]["rows_new"] == 8 and len(r["new_rows"]) >= 8 and len(r["token"]) == 64
    assert client.get("/api/v1/transactions").json()["total"] == 0                       # anteprima: nulla salvato
    out = client.post("/api/v1/import/confirm", json={"token": r["token"]}).json()
    assert out["ok"] and out["report"]["rows_new"] == 8 and "Importati 8 movimenti" in out["message"]
    assert client.get("/api/v1/transactions").json()["total"] >= 8
    assert client.post("/api/v1/import/confirm", json={"token": r["token"]}).status_code == 400    # già consumato
    again = client.post("/api/v1/import/preview", data={"account": "MPS"}, files=f).json()
    assert again["report"]["rows_new"] == 0 and again["report"]["rows_duplicate"] == 8        # niente doppioni
    assert client.post("/api/v1/import/cancel", json={"token": again["token"]}).json() == {"ok": True}
    assert client.post("/api/v1/import/confirm", json={"token": again["token"]}).status_code == 400
    assert client.post("/api/v1/import/confirm", json={"token": "../../etc/passwd"}).status_code == 400
    bad = client.post("/api/v1/import/preview", data={"account": "MPS"},
                      files={"file": ("x.xlsx", b"non un excel", "application/octet-stream")})
    assert bad.status_code == 400 and "Import non possibile" in bad.json()["error"]
    assert client.get("/api/v1/import").json()["batches"][0]["rows_new"] == 8


def test_off_totals_category_in_api_site_and_watch_data(client):
    """Categoria «fuori dai totali»: via dai totali di Panoramica (gli stessi numeri che l'iPhone passa al Watch),
    Budget e Report; resta nel saldo e nei Movimenti con l'etichetta; riepilogo dedicato nel Report."""
    tok = login(client)
    _import(client, tok)
    before = client.get("/api/v1/overview", params={"month": "2026-03"}).json()
    cats = client.get("/api/v1/categories").json()["categories"]
    pay = next(x for x in cats if x["label"] == "Rappresentante di classe › Pagamenti per la classe")
    quote = next(x for x in cats if x["label"] == "Rappresentante di classe › Quote dai genitori")
    assert pay["off_totals"] and quote["off_totals"] and sum(x["off_totals"] for x in cats) == 3
    items = client.get("/api/v1/transactions", params={"month": "2026-03"}).json()["items"]
    assert not any(t["off_totals"] for t in items)
    out = next(t for t in items if t["amount_cents"] == -2000)       # Negozio Sconosciuto Xyz
    inc = next(t for t in items if t["amount_cents"] == 3000)        # bonifico «Rimborso cena»
    r = client.post(f"/api/v1/transactions/{out['id']}/category", json={"category_id": pay["id"]})
    assert r.status_code == 200 and r.json()["transaction"]["off_totals"] is True
    assert "fuori dai totali" in r.json()["transaction"]["kind_label"]
    assert client.post(f"/api/v1/transactions/{inc['id']}/category", json={"category_id": quote["id"]}).status_code == 200

    after = client.get("/api/v1/overview", params={"month": "2026-03"}).json()
    assert after["expense_cents"] == before["expense_cents"] - 2000
    assert after["income_cents"] == before["income_cents"] - 3000
    assert after["net_cents"] == after["income_cents"] - after["expense_cents"]
    assert after["months"][-1]["expense_cents"] == after["expense_cents"]
    assert after["total_cents"] == before["total_cents"]                         # il saldo non cambia
    assert [a["balance_cents"] for a in after["accounts"]] == [a["balance_cents"] for a in before["accounts"]]
    assert all(x["name"] != "Rappresentante di classe" for x in after["categories"])
    assert all(x["label"] != "Rappresentante di classe" for x in after["donut"])
    assert sum(x["amount_cents"] for x in after["categories"]) == after["expense_cents"]

    page = client.get("/api/v1/transactions", params={"month": "2026-03"}).json()
    assert page["total"] == len(items) and sum(t["off_totals"] for t in page["items"]) == 2   # restano visibili
    rep = client.get("/api/v1/report", params={"month": "2026-03", "months": 3}).json()
    assert all(x["name"] != "Rappresentante di classe" for x in rep["rows"])
    o = rep["off_totals"]
    assert len(o) == 1 and (o[0]["income_cents"], o[0]["expense_cents"], o[0]["diff_cents"]) == (3000, 2000, 1000)
    assert [(s["name"], s["count"]) for s in o[0]["subcategories"]] == [("Pagamenti per la classe", 1), ("Quote dai genitori", 1)]
    st = client.get("/api/v1/stats", params={"from": "2026-03", "to": "2026-03"}).json()
    assert st["expense_total_cents"] == after["expense_cents"] and st["income_total_cents"] == after["income_cents"]
    # budget: la categoria non è tra quelle impostabili
    rows = client.get("/api/v1/budgets/settings", params={"month": "2026-03"}).json()
    assert "Rappresentante di classe" not in str(rows)
    # sito
    html = client.get("/movimenti?month=2026-03").text
    assert html.count('class="offtot"') == 2
    html = client.get("/report?month=2026-03&months=3").text
    assert 'id="fuori-dai-totali"' in html and "Quote dai genitori" in html
    assert "Rappresentante di classe" not in client.get("/budget/imposta?month=2026-03").text
    assert "fuori dai totali" in client.get("/categorie").text


def test_paypal_review_split_assisted_link_and_ai_exclusions_in_api_and_site(client):
    """Schede per verso, abbinamento PayPal da confermare nel dettaglio, conteggio degli esclusi nella pagina Uso AI."""
    from budget.core.banking import enrich
    from budget.core.db.connection import connect, transaction

    tok = login(client)
    _import(client, tok)           # contiene un addebito SDD PayPal da -10,99 del 10/03/2026
    conn = connect(client.app.state.settings.db_path)
    debit = conn.execute("SELECT id, merchant_key FROM transactions WHERE amount_cents=-1099").fetchone()
    with transaction(conn):
        near = conn.execute("INSERT INTO enrichments(provider, external_key, booking_date, amount_cents, merchant)"
                            " VALUES ('PayPal', 'k1', '2026-03-08', -1199, 'Musica Finta AB')").lastrowid
        conn.execute("INSERT INTO enrichments(provider, external_key, booking_date, amount_cents, merchant)"
                     " VALUES ('PayPal', 'k2', '2026-03-05', -500, 'Mario Rossi Finto')")
        assert enrich.match(conn, "PayPal").matched == 0
    d = client.get(f"/api/v1/transactions/{debit['id']}").json()
    assert d["enrich_provider"] == "PayPal" and d["enrich"] is None
    assert (d["enrich_suggestion"]["id"], d["enrich_suggestion"]["merchant"], d["enrich_suggestion"]["diff_cents"]) == (near, "Musica Finta AB", 100)
    assert len(d["enrich_options"]) == 2
    html = client.get(f"/movimenti/{debit['id']}").text
    assert "Possibile abbinamento" in html and "Musica Finta AB" in html and "Collega a un pagamento PayPal" in html
    # un movimento qualunque non ha nulla da abbinare
    other = conn.execute("SELECT id FROM transactions WHERE amount_cents=-2000").fetchone()[0]
    o = client.get(f"/api/v1/transactions/{other}").json()
    assert o["enrich_suggestion"] is None and o["enrich_options"] == []
    assert client.post(f"/api/v1/transactions/{other}/enrich", json={"enrichment_id": near}).status_code == 400
    assert client.post(f"/api/v1/transactions/{debit['id']}/enrich", json={}).status_code == 400
    r = client.post(f"/api/v1/transactions/{debit['id']}/enrich", json={"enrichment_id": near})
    assert r.status_code == 200 and r.json()["transaction"]["description"] == "Musica Finta AB (via PayPal)"
    assert r.json()["transaction"]["amount_cents"] == -1099 and r.json()["transaction"]["enrich"]["merchant"] == "Musica Finta AB"
    assert "Possibile abbinamento" not in client.get(f"/movimenti/{debit['id']}").text

    # schede «Da rivedere»: ogni gruppo ha il verso; un esercente con entrate e uscite ha due schede
    with transaction(conn):
        conn.execute("UPDATE transactions SET merchant_key='MISTO FINTO', needs_review=1, category_source='none'"
                     " WHERE amount_cents IN (-2000, 3000)")
    rv = client.get("/api/v1/review").json()
    mixed = [g for g in rv["groups"] if g["key"] == "MISTO FINTO"]
    assert sorted((g["dir"], g["mixed"], g["count"]) for g in mixed) == [("in", True, 1), ("out", True, 1)]
    assert all(g["dir"] in ("in", "out") for g in rv["groups"]) and rv["total"] == len(rv["groups"])
    cats = client.get("/api/v1/categories").json()["categories"]
    refunds = next(x for x in cats if x["label"] == "Entrate › Rimborsi")["id"]
    r = client.post("/api/v1/review/merchant", json={"key": "MISTO FINTO", "category_id": refunds, "dir": "in"})
    assert r.status_code == 200 and r.json()["applied"] == 1 and "solo le entrate" in r.json()["message"]
    left = [g for g in client.get("/api/v1/review").json()["groups"] if g["key"] == "MISTO FINTO"]
    assert [(g["dir"], g["count"]) for g in left] == [("out", 1)]
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE merchant_key='MISTO FINTO'").fetchone()[0] == 0
    page = client.get("/da-rivedere").text
    assert "Salva per queste uscite" in page and "schede)" in page

    # pagamento PayPal a un privato: escluso dall'AI, solo il conteggio in «Uso AI»
    with transaction(conn):
        tid = conn.execute("SELECT id FROM transactions WHERE amount_cents=-150 LIMIT 1").fetchone()[0]
        conn.execute("UPDATE transactions SET needs_review=1, op_kind='sdd', merchant_key='MARIO ROSSI FINTO' WHERE id=?", (tid,))
        conn.execute("UPDATE enrichments SET matched_tx_id=? WHERE external_key='k2'", (tid,))
    use = client.get("/api/v1/ai/usage").json()
    assert {"reason": "privato PayPal", "label": "pagamenti PayPal a privati", "count": 1} in use["excluded"]
    assert "Mario" not in str(use) and "MARIO" not in str(use)
    html = client.get("/impostazioni/ai").text
    assert "Pagamenti paypal a privati" in html and "MARIO" not in html and "Mario" not in html
    conn.close()


def test_review_two_sections_bulk_confirm_and_undo_in_api(client):
    from budget.core.categorize.engine import save_ai_proposal
    from budget.core.db.connection import connect, transaction

    tok = login(client)
    _import(client, tok)
    r = client.get("/api/v1/review").json()
    assert r["section"] == "categorize" and r["counts"]["confirm"] == 0 and r["undo"] is None     # nessuna proposta: si apre lì
    assert r["counts"]["categorize"] == r["counts"]["total"] == r["tx_total"]
    ov = client.get("/api/v1/overview").json()
    assert (ov["review_confirm"], ov["review_categorize"]) == (0, ov["review_count"])
    sup = next(c for c in client.get("/api/v1/categories").json()["categories"] if c["label"] == "Spesa alimentare › Supermercato")
    key = "NEGOZIO SCONOSCIUTO XYZ"
    other = next(g["key"] for g in r["groups"] if g["key"] != key)
    conn = connect(client.app.state.settings.db_path)
    with transaction(conn):
        save_ai_proposal(conn, key, brand="Bottega Finta", activity="alimentari", category_id=sup["id"], ai_category="x",
                         confidence=0.95, reason="motivo finto", sources_json="[]", grounded=False)
        save_ai_proposal(conn, other, brand="Senza Categoria", activity=None, category_id=None, ai_category="Inventata",
                         confidence=0.5, reason="motivo finto", sources_json="[]", grounded=False)
    conn.close()
    r = client.get("/api/v1/review").json()                                   # ora la sezione predefinita è «Da confermare»
    assert r["section"] == "confirm" and r["total"] == 2 and r["confident"] == 1
    assert [(g["key"], g["kind"], g["selectable"]) for g in r["groups"]] == [(key, "rule", True), (other, "rule", False)]
    ov = client.get("/api/v1/overview").json()
    assert ov["review_confirm"] == r["counts"]["confirm"] >= 2 and ov["review_confirm"] + ov["review_categorize"] == ov["review_count"]
    cat = client.get("/api/v1/review", params={"section": "categorize"}).json()
    assert cat["section"] == "categorize" and key not in [g["key"] for g in cat["groups"]] and cat["confident"] == 0
    assert all(g["kind"] == "none" and not g["selectable"] and not g["has_proposal"] for g in cat["groups"])
    per_tx = client.get("/api/v1/transactions", params={"review": "1", "section": "confirm"}).json()
    assert per_tx["total"] == r["counts"]["confirm"]
    # conferma multipla: la proposta senza categoria valida viene saltata
    assert client.post("/api/v1/review/confirm-many", json={"items": []}).status_code == 400
    assert client.post("/api/v1/review/undo").status_code == 400
    out = client.post("/api/v1/review/confirm-many", json={"items": [
        {"kind": "rule", "key": key, "dir": "out"}, {"kind": "rule", "key": other, "dir": "out"}]}).json()
    assert out["ok"] and (out["confirmed"], out["applied"], out["skipped"]) == (1, 1, 1) and out["undo"]["seconds_left"] > 500
    r = client.get("/api/v1/review", params={"section": "confirm"}).json()
    assert [g["key"] for g in r["groups"]] == [other] and r["undo"]["merchants"] == 1
    # annulla: la proposta torna da confermare
    und = client.post("/api/v1/review/undo").json()
    assert und["ok"] and und["restored"] == 1
    r = client.get("/api/v1/review").json()
    assert r["groups"][0]["key"] == key and r["groups"][0]["selectable"] and r["undo"] is None
    assert client.post("/api/v1/review/undo").status_code == 400
    client.cookies.clear()
    assert client.post("/api/v1/review/confirm-many", json={"items": [{"kind": "rule", "key": key, "dir": "out"}]}).status_code == 401
    assert client.post("/api/v1/review/undo").status_code == 401


# ------------------------------------------------------------------ scontrini (testi inventati)

def _receipt_text(pay="Pagamento contante 10,00\nResto 1,17", day="12-03-2026 18:45"):
    from tests.core.test_receipt import V_SUPER
    return (f"SUPERMERCATI FINTI S.R.L.\n20100 MILANO (MI)\nP.IVA {V_SUPER}\nDOCUMENTO COMMERCIALE\nLATTE 4% 1,29\n"
            f"SPESA VARIA 22% 7,54\nTOTALE COMPLESSIVO 8,83\n{pay}\nC.F. cliente RSSMRA80A01H501U\n{day}\n")


def test_receipt_requires_auth_and_valid_text(client):
    assert client.post("/api/v1/cash/receipt/parse", json={"text": "x"}).status_code == 401
    login(client)
    assert client.post("/api/v1/cash/receipt/parse", json={}).status_code == 400
    assert client.post("/api/v1/cash/receipt/parse", json={"text": "x" * 20000}).status_code == 400


def test_receipt_parse_then_save_and_recognise_next_time(client, monkeypatch):
    from budget.core.categorize import ai as _ai
    from tests.core.test_receipt import V_SUPER
    login(client)
    fake = _ai.FakeProvider()
    monkeypatch.setattr("budget.web.api_v1._receipt_provider", lambda settings, cfg: None)      # AI spenta
    r = client.post("/api/v1/cash/receipt/parse", json={"text": _receipt_text()})
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["total_cents"], d["date"], d["time"], d["payment"], d["vat"], d["city"]) == \
        (883, "2026-03-12", "18:45", "contanti", V_SUPER, "Milano")
    assert d["blocked"] is False and d["category"] is None and d["duplicates"] == [] and fake.requests == []
    assert "RSSMRA" not in r.text                                    # il codice fiscale del cliente non torna indietro

    cat = next(c for c in client.get("/api/v1/cash").json()["categories"] if c["label"] == "Spesa alimentare › Supermercato")
    entry = {"v": 1, "id": "ios-scontrino-0001", "type": "expense", "amount": "8,83", "category": cat["label"],
             "occurred_at": "2026-03-12T18:45:00+01:00", "source": "scontrino", "text": _receipt_text(),
             "receipt": {"paid_with": "contanti", "merchant": d["merchant"], "vat": d["vat"], "city": d["city"],
                         "note": "spesa della settimana"}}
    r = client.post("/api/v1/cash/entries", json=entry)
    assert r.status_code == 200 and r.json()["status"] == "imported", r.text
    tx_id = r.json()["transaction_id"]
    item = next(t for t in client.get("/api/v1/cash").json()["items"] if t["id"] == tx_id)
    assert item["receipt"] is True and item["amount_cents"] == -883 and item["category_id"] == cat["id"]
    assert item["note"] == "spesa della settimana" and item["booking_date"] == "2026-03-12"
    assert any(t["id"] == tx_id and t["receipt"] for t in client.get("/api/v1/transactions?limit=200&account=all&month=2026-03").json()["items"])
    assert "🧾" in client.get("/movimenti?account=&month=2026-03").text and "🧾" in client.get("/contanti").text

    # nel database: nessun testo dello scontrino, nessun codice fiscale
    from budget.core.db.connection import connect
    conn = connect(client.app.state.settings.db_path) if hasattr(client.app.state, "settings") else None
    if conn is not None:
        dump = "\n".join(conn.iterdump())
        assert "RSSMRA" not in dump and "LATTE 4%" not in dump and "TOTALE COMPLESSIVO" not in dump
        row = conn.execute("SELECT * FROM receipts WHERE tx_id = ?", (tx_id,)).fetchone()
        assert (row["vat"], row["paid_with"], row["city"], row["occurred_at"]) == (V_SUPER, "contanti", "Milano", "2026-03-12T18:45")
        assert conn.execute("SELECT category_id FROM receipt_vat_rules WHERE vat = ?", (V_SUPER,)).fetchone()[0] == cat["id"]
        conn.close()

    # la volta dopo: stesso negozio riconosciuto dalla partita IVA, e avviso di possibile doppione (stesso giorno e importo)
    d2 = client.post("/api/v1/cash/receipt/parse", json={"text": _receipt_text()}).json()
    assert d2["category_id"] == cat["id"] and d2["category_source"] == "regola" and d2["category_how"] == "partita IVA"
    assert [x["id"] for x in d2["duplicates"]] == [tx_id]
    r = client.post("/api/v1/cash/entries", json=entry)             # stesso id: non si registra due volte
    assert r.json()["status"] == "duplicate"


def test_receipt_electronic_is_blocked_and_unknown_needs_confirmation(client, monkeypatch):
    login(client)
    monkeypatch.setattr("budget.web.api_v1._receipt_provider", lambda settings, cfg: None)
    d = client.post("/api/v1/cash/receipt/parse", json={"text": _receipt_text("Pagamento elettronico 8,83")}).json()
    assert d["payment"] == "elettronico" and d["blocked"] is True and "arriverà dalla banca" in d["block_message"]
    base = {"v": 1, "type": "expense", "amount": "8,83", "occurred_at": "2026-03-12T18:45:00+01:00", "source": "scontrino"}
    n = len(client.get("/api/v1/cash").json()["items"])
    r = client.post("/api/v1/cash/entries", json={**base, "id": "ios-sc-el", "receipt": {"paid_with": "elettronico"}})
    assert r.status_code == 400 and "arriverà dalla banca" in r.json()["error"]
    r = client.post("/api/v1/cash/entries", json={**base, "id": "ios-sc-un", "receipt": {"paid_with": "sconosciuto"}})
    assert r.status_code == 400
    r = client.post("/api/v1/cash/entries", json={**base, "id": "ios-sc-no"})              # origine scontrino senza dati
    assert r.status_code == 400
    assert len(client.get("/api/v1/cash").json()["items"]) == n                              # niente salvato
    r = client.post("/api/v1/cash/entries", json={**base, "id": "ios-sc-ok",
                                                   "receipt": {"paid_with": "sconosciuto", "cash_confirmed": True}})
    assert r.status_code == 200 and r.json()["status"] == "imported"
    # misto: si salva la sola quota in contanti indicata dall'app
    r = client.post("/api/v1/cash/entries", json={**base, "id": "ios-sc-mix", "amount": "3,00",
                                                   "receipt": {"paid_with": "misto", "merchant": "Supermercati Finti"}})
    assert r.status_code == 200
    item = next(t for t in client.get("/api/v1/cash").json()["items"] if t["id"] == r.json()["transaction_id"])
    assert item["amount_cents"] == -300 and item["receipt"] is True


def test_receipt_ai_proposal_uses_fake_provider_with_safe_data_only(client, monkeypatch):
    from budget.core.categorize import ai as _ai
    login(client)
    fake = _ai.FakeProvider()
    monkeypatch.setattr("budget.web.api_v1._receipt_provider", lambda settings, cfg: fake)
    monkeypatch.setattr("budget.core.categorize.ai.ai_settings", lambda settings: dict(_ai.DEFAULTS, enabled=True, free_only=False))
    d = client.post("/api/v1/cash/receipt/parse", json={"text": _receipt_text()}).json()
    assert d["category_source"] == "ai" and d["category"] == "Spesa alimentare › Supermercato"
    assert len(fake.requests) == 1
    sent = repr(fake.requests)
    for secret in ("RSSMRA", "LATTE", "8,83", "18:45", "Resto"):
        assert secret not in sent
