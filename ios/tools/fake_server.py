"""Server di PROVA per l'app iOS nel simulatore: database temporaneo, solo dati FINTI, 2FA finta.

    .venv/bin/python ios/tools/fake_server.py        # ascolta su http://127.0.0.1:8799

Non tocca il database vero né la banca. La rotta /__code (solo qui) restituisce password e codice 2FA
finti per l'accesso automatico delle build Debug (vedi ios/tools/shot.sh).
"""
import pathlib, sys, tempfile, time
from datetime import date, datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "src"))
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
import uvicorn
import budget.adapters.factory as factory
from budget.config import load_settings
from budget.core.categorize import engine
from budget.core.db.connection import connect, transaction
from budget.core.planning import recurring as rec
from budget.core.planning.budgets import set_budget
from budget.core.security import totp
from budget.web.app import create_app
import tests.web.test_web as tw
from tests.core.test_planning import tx
from tests.web.conftest import _clock

totp._now = lambda: time.time() + _clock["offset"]      # stesso orologio per chi genera e chi verifica i codici
factory.bank_configured = lambda s: True                # la pagina Banca mostra il collegamento finto
tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "config.toml").write_text("[ai]\nenabled = true\n")   # pagina «Uso AI» con dati finti (il sito non chiama mai l'AI)
s = load_settings(config_dir=tmp, overrides={"BUDGET_DATA_DIR": str(tmp / "data"), "BUDGET_GEMINI_API_KEY": "chiave-finta-di-prova",
    "BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(tw.PW), "BUDGET_SESSION_SECRET": "segreto-finto-per-test-0123456789"})
app = create_app(s)
c = TestClient(app)
tw.login(c)                                             # configura la 2FA (finta)
today = date.today()


def ym(k):                                              # k mesi fa
    i = today.year * 12 + today.month - 1 - k
    return i // 12, i % 12 + 1


conn = connect(s.db_path)
with transaction(conn):
    conn.execute("UPDATE accounts SET name='Banca Demo' WHERE id=1")
    for k in range(7, -1, -1):
        y, m = ym(k)
        d = lambda day: date(y, m, day)                 # noqa: E731
        rows = [(2, -65000, "Immobiliare Girasole", "casa/affitto-mutuo"), (5, 185000 + (k % 3) * 9000, "Studio Demo", "entrate/stipendio"),
                (3, -8400 - k * 310, "Super Marché Verde", "spesa-alimentare/supermercato"), (8, -6100 + k * 150, "Super Marché Verde", "spesa-alimentare/supermercato"),
                (4, -5400 - (k % 4) * 600, "Trattoria del Molo", "bar-e-ristoranti/ristoranti"), (6, -420, "Caffè Tre Archi", "bar-e-ristoranti/bar-e-caffe"),
                (7, -6000 + (k % 2) * 900, "Distributore Stella", "trasporti/carburante"), (9, -3900, "Palestra Nova", "tempo-libero/sport"),
                (12, -6140 - k * 90, "Luce Chiara", "bollette-e-utenze/luce"), (14, -1790, "Farmacia Ponte Nuovo", "salute/farmacia"),
                (16, -4990 if k % 2 else -2300, "Bottega Filo d'Oro", "persona/abbigliamento"), (18, -2430, "Zampa Felice", "animali/cibo-e-accessori"),
                (20, -2790, "Fibra Lampo", "bollette-e-utenze/internet-e-telefono"), (22, -1800, "Cinema Lanterna", "tempo-libero/eventi")]
        if k == 0:
            rows.append((7, -9900, "Libreria Pagina 12", "istruzione/libri"))          # categoria «nuova» del mese
        for day, cents, name, slug in rows:
            if d(day) <= today:
                tx(conn, d(day).isoformat(), cents, name, slug)
        for day, cents, name in ((11, -1400, "Mercato"), (19, -350, "Caffè")):         # spese in contanti
            if d(day) <= today:
                tx(conn, d(day).isoformat(), cents, name, "spesa-alimentare/negozi-e-mercato", account=2)
        if k > 0:                                       # addebito mensile della carta (per la stima del mese in corso)
            i = tx(conn, d(28).isoformat(), -7200 - k * 350, "Addebito Carta", "finanza/saldo-carta-di-credito")
            conn.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (i,))
    y, m = ym(0)
    review = tx(conn, date(y, m, min(today.day, 6)).isoformat(), -1250, "XYZ SRL 00123", None)   # da rivedere
    conn.execute("UPDATE transactions SET needs_review=1, bank_category='Pagam. Mastercard/Maestro', location='Borgo Demo',"
                 " description_raw='Pag.pos mastercard. Data 06/12/26 Ora 12.30 Loc.Borgo Demo Esercente  : XYZ SRL 00123 Imp.in"
                 " Div.orig -12.50 N.carta: ****0000' WHERE id=?", (review,))
    engine.refresh_key(conn, review)
    tot = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM transactions WHERE account_id=1").fetchone()[0]
    conn.execute("UPDATE accounts SET opening_balance_cents=? WHERE id=1", (387704 - tot,))
    for typ, cents in (("booked", 387704), ("available", 346604)):
        conn.execute("INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source) VALUES (1,?,?,?, 'enablebanking')",
                     (today.isoformat(), cents, typ))
    now = datetime.now(timezone.utc).replace(hour=5, minute=1, second=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("INSERT INTO bank_connections(aspsp_name, aspsp_country, status, valid_until, history_status, last_success_sync_at,"
                 " last_synced_date) VALUES ('Banca Demo','IT','active','2027-05-26T00:00:00Z','skipped',?,?)", (now, today.isoformat()))
    cid = conn.execute("SELECT max(id) FROM bank_connections").fetchone()[0]
    conn.execute("INSERT INTO bank_connection_accounts(connection_id, account_id, provider_account_uid, enabled) VALUES (?,1,'uid-finto',1)", (cid,))
    conn.execute("INSERT INTO sync_runs(connection_id, kind, date_from, date_to, status, tx_new, tx_dup, tx_linked, pages, started_at)"
                 " VALUES (?, 'daily', ?, ?, 'ok', 3, 12, 0, 1, ?)", (cid, today.isoformat(), today.isoformat(), now))
    conn.execute("INSERT INTO bank_requests(at, account_uid, endpoint, status, source) VALUES (?, 'uid-finto','balances','ok','auto'),"
                 " (?, 'uid-finto','transactions','ok','auto')", (now, now))
    rec.refresh(conn)                                   # ricorrenze proposte dai movimenti finti
    key = conn.execute("SELECT merchant_key FROM transactions WHERE id=?", (review,)).fetchone()[0]
    cat = conn.execute("SELECT id FROM categories WHERE slug='spesa-alimentare/negozi-e-mercato'").fetchone()[0]
    engine.save_ai_proposal(conn, key, brand="Forno Aurora", activity="panetteria", category_id=cat, ai_category="Spesa alimentare › Negozi e mercato",
                            confidence=0.93, reason="Il nome corrisponde a una panetteria (dato finto).",
                            sources_json='["https://esempio.invalid/a"]', grounded=True)
    for j in range(2):                                  # altri movimenti da rivedere, senza proposta
        i = tx(conn, date(y, m, min(today.day, 3 + j)).isoformat(), -1990 - j * 500, "GAMMA SERVIZI 4471", None)
        conn.execute("UPDATE transactions SET needs_review=1, bank_category='Addebito Incasso Direct Debit' WHERE id=?", (i,))
        engine.refresh_key(conn, i)
    first = "%04d-%02d" % ym(7)
    for slug, cents in (("spesa-alimentare", 40000), ("bar-e-ristoranti", 7000), ("trasporti", 6500), ("tempo-libero", 9000), ("casa", 60000)):
        set_budget(conn, conn.execute("SELECT id FROM categories WHERE slug=?", (slug,)).fetchone()[0], cents, first)
# uso AI finto: qualche giorno del mese, un errore, un 429; con FAKE_AI=sospesa l'AI risulta sospesa fino al reset
import os
from datetime import timedelta
from budget.core import ai_guard
now = datetime.now(timezone.utc)
for back, kw in ((0, dict(calls=17, errors=1, rate_limited=1, tokens_in=41200, tokens_out=6300)),
                 (1, dict(calls=20, tokens_in=52800, tokens_out=8100)), (2, dict(calls=6, tokens_in=15100, tokens_out=2200)),
                 (4, dict(calls=12, errors=2, tokens_in=30500, tokens_out=4700)), (5, dict(calls=3, tokens_in=7900, tokens_out=1000))):
    ai_guard.add_usage(conn, now=now - timedelta(days=back), **kw)
ai_guard._set_state(conn, last_error_at=ai_guard._iso(now - timedelta(days=4)), last_error="categorizzazione: HTTP 503: servizio finto non disponibile",
                    last_429_at=ai_guard._iso(now - timedelta(hours=1)), last_429="categorizzazione: HTTP 429: quota finta esaurita")
if os.environ.get("FAKE_AI") == "sospesa":
    ai_guard.suspend(conn, "limite di richieste del fornitore (HTTP 429)", now)
conn.close()


@app.get("/__code")
def _code():                                            # solo in questo server di prova
    return {"code": tw.totp_code(c), "password": tw.PW, "review_id": review}


uvicorn.run(app, host="127.0.0.1", port=8799, log_level="warning")
