"""API in sola lettura per strumenti esterni (/api/ro/v1): chiavi, limiti, riservatezza, totali. Dati FINTI."""
import json
import re

import pytest

from budget.core import readonly_data as data
from budget.core import readonly_keys as rk
from budget.core.db.connection import connect, transaction
from budget.core.transactions import insert_tx
from tests.web.test_web import _import, client, login  # noqa: F401

B = "/api/ro/v1"
FAKE_IBAN = "IT60X0542811101000000123456"
PERSON = "Filippo Inventato"
PRIVATE_PP = "Ginevra Fantasia"


def _db(c):
    return connect(c.app.state.settings.db_path)


def _key(c, level="statistiche", days=90, name="Strumento Finto", now=None):
    conn = _db(c)
    with transaction(conn):
        kid, token = rk.create_key(conn, name, level, days, now=now)
    conn.close()
    return kid, token


def _get(c, path, token, **params):
    return c.get(B + path, params=params, headers={"Authorization": f"Bearer {token}"} if token else {})


def _sensitive_rows(c):
    """Movimenti finti con tutto ciò che NON deve mai uscire: IBAN, carta, mandato, nomi di persone."""
    conn = _db(c)
    sup = conn.execute("SELECT id FROM categories WHERE slug LIKE 'spesa%' AND parent_id IS NOT NULL LIMIT 1").fetchone()[0]
    with transaction(conn):
        ids = [
            insert_tx(conn, account_id=1, booking_date="2026-03-10", amount_cents=-12000, kind="expense", category_id=sup,
                      description_raw=f"Bonifico a favore di {PERSON} IBAN {FAKE_IBAN} TRN 0306912345678901234567",
                      description_clean=f"Bonifico a {PERSON}", counterparty=PERSON, op_kind="bonifico_out",
                      line_key="ro1", source="enablebanking"),
            insert_tx(conn, account_id=1, booking_date="2026-03-11", amount_cents=45000, kind="income", category_id=sup,
                      description_raw=f"Bonifico da {PERSON} ORD: {PERSON} IBAN {FAKE_IBAN}",
                      description_clean=f"Bonifico da {PERSON}", counterparty=PERSON, op_kind="bonifico_in",
                      line_key="ro2", source="enablebanking"),
            insert_tx(conn, account_id=1, booking_date="2026-03-12", amount_cents=-2500, kind="expense", category_id=sup,
                      description_raw="Addebito Sdd A Favore PayPal Europe Codice Mandato 5XY2224ABCDEF carta 5412751234567890",
                      description_clean=PRIVATE_PP, merchant=PRIVATE_PP, op_kind="sdd", line_key="ro3", source="enablebanking"),
            insert_tx(conn, account_id=1, booking_date="2026-03-13", amount_cents=-3300, kind="expense", category_id=sup,
                      description_raw="Pag.pos carta 5412751234567890 Bottega Finta Srl", description_clean="Bottega Finta Srl",
                      merchant="Bottega Finta Srl", merchant_key="BOTTEGA FINTA", op_kind="carta", line_key="ro4",
                      source="enablebanking"),
        ]
        conn.execute("INSERT INTO enrichments(provider, external_key, booking_date, amount_cents, merchant, matched_tx_id)"
                     " VALUES ('PayPal', 'ro-pp1', '2026-03-12', -2500, ?, ?)", (PRIVATE_PP, ids[2]))
        conn.execute("UPDATE accounts SET iban_masked = ? WHERE id = 1", (FAKE_IBAN,))
    conn.close()
    return ids


def test_key_is_required_and_only_its_hash_is_stored(client):
    tok = login(client)
    _import(client, tok)
    client.cookies.clear()                      # nessuna sessione: l'API non usa password né 2FA
    assert _get(client, "/meta", None).status_code == 401
    assert _get(client, "/meta", "trc_ro_inventata").status_code == 401
    assert _get(client, "/meta", "altro").headers["www-authenticate"] == "Bearer"
    kid, token = _key(client)
    assert token.startswith("trc_ro_") and len(token) > 40
    conn = _db(client)
    row = dict(conn.execute("SELECT * FROM ro_keys WHERE id=?", (kid,)).fetchone())
    assert token not in json.dumps(row) and row["token_hash"] != token and len(row["token_hash"]) == 64
    r = _get(client, "/meta", token)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and "access-control-allow-origin" not in r.headers
    m = r.json()
    assert m["valuta"] == "EUR" and m["livello_chiave"] == "statistiche" and "/transactions" not in m["endpoint"]
    assert m["dati_dal"] <= m["dati_al"] and m["conti"] and set(m["conti"][0]) == {"id", "nome", "tipo", "attivo"}
    k = rk.list_keys(conn)[0]
    assert k["requests"] == 1 and k["last_used_at"] and k["state"] == "attiva"
    log = rk.access_log(conn)
    assert [(x["endpoint"], x["status"], x["key_name"]) for x in log[:1]] == [("/meta", 200, "Strumento Finto")]
    assert {x["status"] for x in log} == {200, 401} and all("?" not in x["endpoint"] for x in log)
    conn.close()


def test_revoked_and_expired_keys_get_401_and_renew_works(client):
    login(client)
    kid, token = _key(client)
    old_id, old = _key(client, now=1000.0)                                   # creata molto tempo fa: scaduta
    assert _get(client, "/summary", token).status_code == 200
    r = _get(client, "/summary", old)
    assert r.status_code == 401 and "scaduta" in r.json()["error"]
    conn = _db(client)
    with transaction(conn):
        assert rk.renew_key(conn, old_id, 30) and rk.revoke_key(conn, kid) and not rk.revoke_key(conn, kid)
        assert not rk.renew_key(conn, kid, 30)                               # una revocata non si rinnova
    assert {k["id"]: k["state"] for k in rk.list_keys(conn)} == {kid: "revocata", old_id: "attiva"}
    conn.close()
    assert _get(client, "/summary", old).status_code == 200
    r = _get(client, "/summary", token)
    assert r.status_code == 401 and "revocata" in r.json()["error"]


def test_statistics_level_cannot_read_transactions(client):
    tok = login(client)
    _import(client, tok)
    _, stat = _key(client)
    _, mov = _key(client, level="movimenti", name="Con Movimenti")
    r = _get(client, "/transactions", stat, dal="2026-03")
    assert r.status_code == 403 and "movimenti" in r.json()["error"] and "movimenti" not in r.json().get("filtri", {})
    r = _get(client, "/transactions", mov, dal="2026-03", al="2026-03")
    assert r.status_code == 200 and r.json()["movimenti"] and r.json()["per_pagina"] == 500
    assert set(r.json()["movimenti"][0]) == {"data", "importo", "tipo", "categoria", "esercente", "conto"}
    assert "/transactions" in _get(client, "/meta", mov).json()["endpoint"]


def test_only_get_is_allowed(client):
    login(client)
    _, token = _key(client, level="movimenti")
    h = {"Authorization": f"Bearer {token}"}
    for path in ("/meta", "/summary", "/transactions", "/qualcosa", ""):
        for method in ("post", "put", "patch", "delete"):
            r = getattr(client, method)(B + path, headers=h)
            assert r.status_code == 405 and r.headers["allow"] == "GET", (method, path)
    assert client.options(B + "/meta", headers={**h, "Origin": "https://esempio.invalid",
                                                 "Access-Control-Request-Method": "GET"}).status_code == 405
    assert _get(client, "/qualcosa", token).status_code == 404
    # la chiave non apre né il sito né l'API dell'app
    client.cookies.clear()
    assert client.get("/api/v1/overview", headers=h).status_code == 401
    assert client.get("/sicurezza/accessi", headers=h, follow_redirects=False).status_code in (303, 307)


def test_rate_limit_per_key(client, monkeypatch):
    login(client)
    _, token = _key(client)
    _, other = _key(client, name="Altra")
    monkeypatch.setattr(rk, "PER_MINUTE", 3)
    assert [_get(client, "/meta", token).status_code for _ in range(5)] == [200, 200, 200, 429, 429]
    r = _get(client, "/meta", token)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    assert _get(client, "/meta", other).status_code == 200                   # il limite è per chiave
    monkeypatch.setattr(rk, "PER_MINUTE", 60)
    monkeypatch.setattr(rk, "PER_DAY", 4)
    assert _get(client, "/meta", token).status_code == 200                   # 4ª richiesta valida del giorno
    assert _get(client, "/meta", token).status_code == 429
    conn = _db(client)
    assert rk.list_keys(conn)[1]["requests"] == 4                            # le 429 non contano
    conn.close()


def test_no_sensitive_field_ever_leaves(client):
    tok = login(client)
    _import(client, tok)
    _sensitive_rows(client)
    _, token = _key(client, level="movimenti")
    blob = ""
    for path, params in (("/meta", {}), ("/summary", {"dal": "2026-01", "al": "2026-12"}),
                         ("/monthly", {"dal": "2026-01", "al": "2026-12"}), ("/categories", {"dal": "2026-03", "al": "2026-03"}),
                         ("/merchants", {"dal": "2026-01", "al": "2026-12", "limite": "200"}), ("/budgets", {"mese": "2026-03"}),
                         ("/recurring", {}), ("/forecast", {}), ("/transactions", {"dal": "2026-01", "al": "2026-12"})):
        r = _get(client, path, token, **params)
        assert r.status_code == 200, (path, r.text)
        assert "filtri" in r.json() or path == "/meta"
        blob += r.text
    low = blob.lower()
    assert not re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", blob) and FAKE_IBAN not in blob          # IBAN
    assert not re.search(r"\d{12,19}", blob) and "5412" not in blob                                    # numeri di carta
    for word in ("mandato", "5xy2224", "trn", "iban", "bic", "description", "descrizione", "pag.pos", "token", "hash",
                 "password", "sessione", "csrf", PERSON.lower(), "filippo", "inventato", PRIVATE_PP.lower(), "ginevra"):
        assert word not in low, word
    tx = _get(client, "/transactions", token, dal="2026-03-10", al="2026-03-13").json()["movimenti"]
    names = {t["importo"]: t["esercente"] for t in tx}
    assert names[-120.0] == "Bonifico a privato" and names[450.0] == "Bonifico da privato"
    assert names[-25.0] == "Pagamento PayPal a privato" and names[-33.0] == "Bottega Finta Srl"
    # la ricerca per esercente non rivela i nomi nascosti
    assert _get(client, "/transactions", token, dal="2026-03", al="2026-03", esercente="Filippo").json()["totale_movimenti"] == 0
    assert _get(client, "/transactions", token, dal="2026-03", al="2026-03", esercente="bottega").json()["totale_movimenti"] == 1
    mer = _get(client, "/merchants", token, dal="2026-03", al="2026-03", limite="200").json()
    assert any(m["esercente"] == "Bottega Finta Srl" and m["totale"] == 33.0 for m in mer["esercenti"])
    assert mer["verso_privati"] == {"movimenti": 2, "totale": 145.0}


def test_totals_match_overview_and_report(client):
    tok = login(client)
    _import(client, tok)
    _sensitive_rows(client)
    ov = client.get("/api/v1/overview", params={"month": "2026-03", "account": "all"}).json()
    rep = client.get("/api/v1/report", params={"month": "2026-03", "account": "all"}).json()
    _, token = _key(client, level="movimenti")
    s = _get(client, "/summary", token, dal="2026-03", al="2026-03").json()
    assert s["filtri"] == {"dal": "2026-03-01", "al": "2026-03-31", "conto": "tutti"}
    assert round(s["entrate"] * 100) == ov["income_cents"] and round(s["uscite"] * 100) == ov["expense_cents"]
    assert round(s["risparmio"] * 100) == ov["net_cents"] and isinstance(s["saldo_fine_periodo"], float)
    m = _get(client, "/monthly", token, dal=ov["months"][0]["month"], al=ov["months"][-1]["month"]).json()["mesi"]
    assert [(x["mese"], round(x["entrate"] * 100), round(x["uscite"] * 100), round(x["risparmio"] * 100)) for x in m] == \
           [(x["month"], x["income_cents"], x["expense_cents"], x["net_cents"]) for x in ov["months"]]
    c = _get(client, "/categories", token, dal="2026-03", al="2026-03").json()
    assert {x["categoria"]: round(x["spesa"] * 100) for x in c["categorie"] if x["spesa"]} == \
           {x["name"]: x["amount_cents"] for x in ov["categories"]}
    assert round(c["totale"] * 100) == ov["expense_cents"] and c["periodo_precedente"] == {"dal": "2026-02-01", "al": "2026-02-28"}
    top = c["categorie"][0]
    assert round(sum(x["spesa"] for x in top["sottocategorie"]) * 100) <= round(top["spesa"] * 100)
    assert {"precedente", "variazione", "variazione_pct"} <= set(top)
    # Report: la spesa per categoria del mese è la stessa
    i = rep["period"].index("2026-03")
    assert {r["name"]: r["amounts"][i] for r in rep["rows"] if r["amounts"][i]} == \
           {x["categoria"]: round(x["spesa"] * 100) for x in c["categorie"] if x["spesa"]}
    tx = _get(client, "/transactions", token, dal="2026-03", al="2026-03").json()
    assert tx["totale_movimenti"] == len(tx["movimenti"])
    assert round(sum(t["importo"] for t in tx["movimenti"] if t["tipo"] == "entrata") * 100) == ov["income_cents"]
    assert round(-sum(t["importo"] for t in tx["movimenti"] if t["tipo"] == "uscita") * 100) == ov["expense_cents"]
    # un solo conto: come la Panoramica di quel conto
    one = client.get("/api/v1/overview", params={"month": "2026-03", "account": "1"}).json()
    s1 = _get(client, "/summary", token, dal="2026-03", al="2026-03", conto="1").json()
    assert round(s1["uscite"] * 100) == one["expense_cents"] and s1["filtri"]["conto"]["id"] == 1
    b = _get(client, "/budgets", token, mese="2026-03").json()
    assert b["filtri"]["mese"] == "2026-03" and isinstance(b["budget"], list)
    for bad in ({"dal": "ieri"}, {"dal": "2026-04", "al": "2026-03"}, {"conto": "999"}, {"conto": "x"}):
        assert _get(client, "/summary", token, **bad).status_code == 400
    assert _get(client, "/budgets", token, mese="marzo").status_code == 400
    assert _get(client, "/transactions", token, pagina="x").status_code == 400


def test_data_connection_cannot_write(client):
    import sqlite3
    login(client)
    ro = data.connect_readonly(client.app.state.settings.db_path)
    for sql in ("DELETE FROM transactions", "UPDATE accounts SET name='x'", "INSERT INTO ro_keys(name) VALUES ('x')"):
        with pytest.raises(sqlite3.OperationalError):
            ro.execute(sql)
    ro.close()


def test_site_page_creates_shows_once_revokes_and_notifies(client, monkeypatch):
    sent = []
    import budget.core.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda conn, ns, msg, dry_run=False: sent.append(msg) or [])
    assert client.get("/sicurezza/accessi", follow_redirects=False).status_code in (303, 307)      # serve l'accesso con 2FA
    assert client.post("/sicurezza/accessi/crea", data={"name": "X"}, follow_redirects=False).status_code in (303, 307, 403)
    tok = login(client)
    assert "Accessi in sola lettura" in client.get("/sicurezza").text
    assert client.post("/sicurezza/accessi/crea", data={"name": "Claude Finto"}).status_code == 403    # senza CSRF
    n = len(sent)
    r = client.post("/sicurezza/accessi/crea", data={"csrf": tok, "name": "Claude Finto", "level": "statistiche", "days": "30"})
    token = re.search(r'<code class="rotoken">(trc_ro_[A-Za-z0-9_\-]+)</code>', r.text).group(1)
    assert "non verrà più mostrata" in r.text and "set-cookie" not in {k.lower() for k in r.headers} or token not in r.headers.get("set-cookie", "")
    assert len(sent) == n + 1 and "Claude Finto" in sent[-1].body and token not in sent[-1].body and token not in (sent[-1].minimal or "")
    page = client.get("/sicurezza/accessi").text
    assert token not in page and "Claude Finto" in page and "trc_ro_…" + token[-4:] in page and "attiva" in page
    assert _get(client, "/meta", token).status_code == 200
    assert len(sent) == n + 2 and "nuovo indirizzo" in sent[-1].title                 # primo accesso da un indirizzo mai visto
    assert _get(client, "/meta", token).status_code == 200 and len(sent) == n + 2     # stesso indirizzo: nessun altro avviso
    page = client.get("/sicurezza/accessi").text
    assert "<code>/meta</code>" in page and "200 ok" in page
    kid = re.search(r'name="key_id" value="(\d+)"', page).group(1)
    r = client.post("/sicurezza/accessi/rinnova", data={"csrf": tok, "key_id": kid, "days": "365"}, follow_redirects=True)
    assert "Chiave rinnovata" in r.text
    assert client.post("/sicurezza/accessi/revoca", data={"key_id": kid}).status_code == 403
    r = client.post("/sicurezza/accessi/revoca", data={"csrf": tok, "key_id": kid}, follow_redirects=True)
    assert "Chiave revocata" in r.text and "revocata" in r.text
    assert _get(client, "/meta", token).status_code == 401
    r = client.post("/sicurezza/accessi/crea", data={"csrf": tok, "name": "", "days": "30"}, follow_redirects=True)
    assert "Dai un nome" in r.text
    r = client.post("/sicurezza/accessi/crea", data={"csrf": tok, "name": "Y", "days": "7"}, follow_redirects=True)
    assert "Scadenza non valida" in r.text


def test_cli_creates_lists_and_revokes(tmp_path, capsys, monkeypatch):
    from budget import cli
    from budget.config import load_settings
    monkeypatch.setenv("BUDGET_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path / "dati"))
    s = load_settings()
    assert str(s.db_path).startswith(str(tmp_path))          # mai il database vero
    ns = lambda **k: type("A", (), k)()
    assert cli.cmd_accessi(s, ns(accessi_cmd="crea", nome="Muse Finto", livello="movimenti", giorni=30)) == 0
    out = capsys.readouterr().out
    token = re.search(r"trc_ro_[A-Za-z0-9_\-]+", out).group(0)
    assert cli.cmd_accessi(s, ns(accessi_cmd="elenca")) == 0
    listing = capsys.readouterr().out
    assert "Muse Finto" in listing and "movimenti" in listing and "attiva" in listing and token not in listing
    assert cli.cmd_accessi(s, ns(accessi_cmd="revoca", id=1)) == 0 and cli.cmd_accessi(s, ns(accessi_cmd="revoca", id=1)) == 1
    cli.cmd_accessi(s, ns(accessi_cmd="elenca"))
    assert "revocata" in capsys.readouterr().out


def test_geo_block_exempts_only_this_api_and_only_keys_allowed_abroad(tmp_path, monkeypatch):
    from tests.web.test_auth import login as auth_login, make_client
    sent = []
    import budget.core.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda conn, ns, msg, dry_run=False: sent.append(msg) or [])
    c = make_client(tmp_path, geo_rows=[("203.0.113.0", "203.0.113.255", "IT"), ("198.51.100.0", "198.51.100.255", "US")])
    it, us = {"X-Forwarded-For": "203.0.113.7"}, {"X-Forwarded-For": "198.51.100.7"}
    tok = auth_login(c)
    r = c.post("/sicurezza/geo", data={"csrf": tok, "enabled": "1", "countries": "IT"}, headers=it, follow_redirects=True)
    assert "Blocco geografico attivo" in r.text
    kid, token = _key(c)
    old_id, expired = _key(c, name="Scaduta", now=1000.0)
    auth = lambda t: {"Authorization": f"Bearer {t}"}
    blocked = lambda r: r.status_code == 403 and r.text == "Operazione non consentita."
    # dall'Italia tutto come prima
    assert c.get(B + "/meta", headers=it).status_code == 401 and c.get(B + "/meta", headers={**it, **auth(token)}).status_code == 200
    # dall'estero: interruttore spento (predefinito) → 403 anche con la chiave giusta, e resta nel registro
    assert blocked(c.get(B + "/meta", headers={**us, **auth(token)}))
    conn = _db(c)
    assert rk.list_keys(conn)[0]["allow_abroad"] == 0
    assert [(x["endpoint"], x["status"], x["key_name"]) for x in rk.access_log(conn)[:1]] == [("/meta", 403, "Strumento Finto")]
    with transaction(conn):
        assert rk.set_abroad(conn, kid, True) and rk.set_abroad(conn, old_id, True)
    n_log = len(rk.access_log(conn))
    # interruttore acceso: la chiave passa, ma solo su questo percorso
    n = len(sent)
    r = c.get(B + "/summary", headers={**us, **auth(token)})
    assert r.status_code == 200 and "entrate" in r.json()
    assert len(sent) == n + 1 and "Paese: US" in sent[-1].body and "198.51.100." in sent[-1].body      # nuovo IP, col Paese
    assert c.post(B + "/summary", headers={**us, **auth(token)}).status_code == 405
    for path in ("/", "/login", "/sicurezza/accessi", "/api/v1/meta", "/api/v1/overview", "/api/ro/v2/meta", "/api/ro/v1x", "/static/app.css"):
        assert blocked(c.get(path, headers={**us, **auth(token)}, follow_redirects=False)), path
    assert blocked(c.post("/api/v1/auth/login", headers={**us, **auth(token)}, json={"password": "x"}))
    # dall'estero senza chiave valida: sempre 403, come oggi (niente che distingua una chiave sbagliata)
    for h in ({}, auth("trc_ro_inventata"), auth(expired), auth(token[:-2] + "zz"), {"Authorization": token},
              {"Authorization": f"Basic {token}"}, auth("altro" + token)):
        assert blocked(c.get(B + "/meta", headers={**us, **h})), h
    assert blocked(c.get(B + "/meta", params={"chiave": token}, headers=us))                           # mai nell'indirizzo
    assert len(rk.access_log(conn)) == n_log + 1                                                      # solo la richiesta riuscita
    # revocata: di nuovo 403 dall'estero
    with transaction(conn):
        rk.revoke_key(conn, kid)
        assert not rk.set_abroad(conn, kid, False)
    conn.close()
    assert blocked(c.get(B + "/meta", headers={**us, **auth(token)}))
    assert c.get(B + "/meta", headers={**it, **auth(token)}).status_code == 401


def test_abroad_switch_on_site_page(client):
    tok = login(client)
    kid, _ = _key(client, name="Chiave Finta")
    page = client.get("/sicurezza/accessi").text
    assert "Dall&#39;estero" in page or "Dall'estero" in page
    assert 'name="allow" value="1"' in page and ">Consenti<" in page                   # spento di default
    assert client.post("/sicurezza/accessi/estero", data={"key_id": kid, "allow": "1"}).status_code == 403     # senza CSRF
    r = client.post("/sicurezza/accessi/estero", data={"csrf": tok, "key_id": kid, "allow": "1"}, follow_redirects=True)
    assert "anche dall&#39;estero" in r.text or "anche dall'estero" in r.text
    assert 'name="allow" value="0"' in r.text and ">Blocca<" in r.text and "consentito" in r.text
    r = client.post("/sicurezza/accessi/estero", data={"csrf": tok, "key_id": kid, "allow": "0"}, follow_redirects=True)
    assert 'name="allow" value="1"' in r.text
    conn = _db(client)
    assert rk.list_keys(conn)[0]["allow_abroad"] == 0
    conn.close()
    client.cookies.clear()
    assert client.post("/sicurezza/accessi/estero", data={"key_id": kid, "allow": "1"}, follow_redirects=False).status_code in (303, 307, 403)
