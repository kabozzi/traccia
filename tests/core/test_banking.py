"""Collegamento bancario con un client FINTO: nessuna chiamata reale."""
from datetime import date, datetime, timedelta, timezone

import pytest

from budget.adapters.bank.session_store import MemorySessionStore
from budget.core.banking.models import BankAccountRef, BankBalance, BankSession, BankTx, ConsentError, TxPage
from budget.core.banking.service import (
    BankingError, HistoryPendingError, begin_auth, complete_auth, consent_messages, parse_callback,
    run_history, skip_history, sync_connection,
)
from budget.core.db.connection import transaction
from budget.core.importing.mps_file import parse_file
from budget.core.importing.service import import_statement
from tests.conftest import FAKE_IBAN, atm, build_mps_xlsx, pos

NOW = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


def btx(ext, d, cents, desc, status="booked", cat="Pagam. Mastercard/Maestro"):
    return BankTx(ext, date.fromisoformat(d), date.fromisoformat(d), cents, "EUR", status, desc, cat)


class FakeBank:
    def __init__(self, txs=None, page_size=2):
        self.txs = txs or []
        self.page_size = page_size
        self.calls = []
        self.fail_after = None
        self.consent_lost = False

    def list_aspsps(self, country):
        return [{"name": "Banca Monte dei Paschi di Siena", "country": "IT", "maximum_consent_validity": 180 * 86400}]

    def start_auth(self, aspsp_name, country, valid_until, redirect_url, state):
        self.calls.append(("auth", valid_until))
        return f"https://banca.finta.invalid/auth?state={state}"

    def create_session(self, code):
        self.calls.append(("session", code))
        return BankSession("sessione-segreta-finta-123", (NOW + timedelta(days=180)).isoformat(), "AUTHORIZED",
                           [BankAccountRef("uid-1", FAKE_IBAN, "Conto", "EUR")])

    def get_session(self, sid):
        return BankSession(sid, None, "AUTHORIZED")

    def balances(self, uid):
        return [BankBalance(123456, "EUR", "booked", TODAY)]

    def transactions(self, uid, date_from, date_to, continuation_key=None, strategy=None):
        if self.consent_lost:
            raise ConsentError("HTTP 403 consenso revocato")
        self.calls.append(("tx", date_from, date_to, continuation_key, strategy))
        if self.fail_after is not None and len([c for c in self.calls if c[0] == "tx"]) > self.fail_after:
            raise RuntimeError("rete caduta")
        if date_to is not None and date_from is None:
            raise RuntimeError("422 date_from must be provided if date_to provided")
        end = date_to or date.max
        sel = [t for t in self.txs if (date_from is None or t.booking_date >= date_from) and t.booking_date <= end]
        start = int(continuation_key or 0)
        chunk = sel[start:start + self.page_size]
        nxt = str(start + self.page_size) if start + self.page_size < len(sel) else None
        return TxPage(chunk, nxt)


def link(conn, bank, store):
    with transaction(conn):
        url = begin_auth(conn, bank, aspsp_name="Banca Monte dei Paschi di Siena", country="IT", purpose="link",
                         redirect_url="https://localhost:8766/enablebanking/callback", validity_days=180, now=NOW)
    state = url.split("state=")[1]
    with transaction(conn):
        return complete_auth(conn, bank, store, f"https://localhost:8766/enablebanking/callback?code=abc&state={state}", now=NOW)


def test_parse_callback():
    p = parse_callback("https://localhost:8766/enablebanking/callback?code=C1&state=S1")
    assert (p.code, p.state, p.error) == ("C1", "S1", None)
    p = parse_callback("?error=access_denied&error_description=Cancelled+by+user&state=S")
    assert p.error == "access_denied" and p.error_description == "Cancelled by user"


def test_link_maps_account_and_keeps_secret_out_of_db(conn):
    bank, store = FakeBank(), MemorySessionStore()
    res = link(conn, bank, store)
    assert res.history_ready and res.accounts == ["MPS"]
    assert store.get(res.connection_id) == "sessione-segreta-finta-123"
    dump = "\n".join(str(tuple(r)) for t in ("bank_connections", "bank_auth_requests", "bank_connection_accounts")
                     for r in conn.execute(f"SELECT * FROM {t}"))
    assert "sessione-segreta-finta-123" not in dump
    assert conn.execute("SELECT iban_masked FROM accounts WHERE name='MPS'").fetchone()[0] == "IT** **** 3456"


def test_callback_state_checks(conn):
    bank, store = FakeBank(), MemorySessionStore()
    with pytest.raises(BankingError, match="sconosciuta"):
        complete_auth(conn, bank, store, "https://x/cb?code=a&state=inventato", now=NOW)
    res = link(conn, bank, store)
    state = conn.execute("SELECT state FROM bank_auth_requests").fetchone()[0]
    with pytest.raises(BankingError, match="già stato usato"):
        complete_auth(conn, bank, store, f"https://x/cb?code=a&state={state}", now=NOW)
    with transaction(conn):
        url = begin_auth(conn, bank, aspsp_name="Banca Monte dei Paschi di Siena", country="IT", purpose="renew",
                         redirect_url="https://x/cb", validity_days=180, now=NOW)
    st = url.split("state=")[1]
    with pytest.raises(BankingError, match="errore"):
        complete_auth(conn, bank, store, f"https://x/cb?error=access_denied&state={st}", now=NOW)
    assert res.connection_id


def test_sync_blocked_until_history_then_history_once(conn):
    txs = [btx(f"E{i}", (TODAY - timedelta(days=d)).isoformat(), -1000 - i, f"Esercente  : Negozio {i} Imp.in")
           for i, d in enumerate([400, 200, 100, 30, 5])]
    bank, store = FakeBank(txs), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with pytest.raises(HistoryPendingError):
        sync_connection(conn, bank, store, cid, TODAY)
    assert not [c for c in bank.calls if c[0] == "tx"]   # nessuna chiamata ai movimenti prima dello storico
    r = run_history(conn, bank, store, cid, TODAY, None)
    assert r.counts.new == 5 and r.pages == 3
    hist = [c for c in bank.calls if c[0] == "tx"]
    assert all(c[4] == "longest" and c[2] is None and c[1] == TODAY - timedelta(days=5 * 365) for c in hist)
    with pytest.raises(BankingError, match="una volta sola"):
        run_history(conn, bank, store, cid, TODAY, None)
    row = conn.execute("SELECT * FROM bank_connections").fetchone()
    assert row["history_status"] == "done" and row["last_synced_date"] == TODAY.isoformat()
    # la sincronizzazione normale ora funziona e non duplica
    r2 = sync_connection(conn, bank, store, cid, TODAY)
    assert r2.counts.new == 0 and r2.counts.duplicate >= 1


def test_history_resumes_after_failure(conn):
    txs = [btx(f"E{i}", (TODAY - timedelta(days=10 * i)).isoformat(), -100 * (i + 1), f"mov {i}") for i in range(6)]
    bank, store = FakeBank(txs), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    bank.fail_after = 2
    with pytest.raises(RuntimeError):
        run_history(conn, bank, store, cid, TODAY, None)
    row = conn.execute("SELECT history_status, history_cursor FROM bank_connections").fetchone()
    assert row["history_status"] == "in_progress" and row["history_cursor"]
    n1 = conn.execute("SELECT COUNT(*) FROM transactions WHERE source='enablebanking'").fetchone()[0]
    assert n1 == 4
    bank.fail_after = None
    r = run_history(conn, bank, store, cid, TODAY, None)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE source='enablebanking'").fetchone()[0] == 6
    assert r.counts.duplicate == 0   # ripresa dal cursore, non da capo


def test_skip_history_allows_sync(conn):
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -500, "x")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    r = sync_connection(conn, bank, store, cid, TODAY)
    assert r.counts.new == 1 and bank.calls[-1][1] == TODAY - timedelta(days=89)


def test_file_then_api_no_duplicates_including_atm_split(conn):
    lines = [pos("2026-11-20", "Bar Finto", -1.50), atm("2026-11-21", 50.0, 2.10)]
    with transaction(conn):
        import_statement(conn, parse_file(data=build_mps_xlsx(lines), filename="x.xlsx"), "MPS")
    before = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    api = [btx("E1", "2026-11-20", -150, "descrizione diversa dall'export"),
           btx("E2", "2026-11-21", -5210, "Prel.cont. descrizione diversa", cat="Prelievo")]
    bank, store = FakeBank(api), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    r = sync_connection(conn, bank, store, cid, TODAY)
    assert r.counts.linked == 2 and r.counts.new == 0
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == before
    r2 = sync_connection(conn, bank, store, cid, TODAY)
    assert r2.counts.duplicate == 2 and r2.counts.new == 0


def test_api_then_file_no_duplicates(conn):
    bank, store = FakeBank([btx("E1", "2026-11-20", -150, "Bar finto da api")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    sync_connection(conn, bank, store, cid, TODAY)
    with transaction(conn):
        rep = import_statement(conn, parse_file(data=build_mps_xlsx([pos("2026-11-20", "Bar Finto", -1.50)]),
                                                filename="x.xlsx"), "MPS")
    assert rep.rows_new == 0 and rep.rows_duplicate == 1


def test_pending_skipped(conn):
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -999, "in attesa", status="pending")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    r = sync_connection(conn, bank, store, cid, TODAY)
    assert r.counts.pending_skipped == 1 and r.counts.new == 0


def test_consent_revoked_marks_and_alerts(conn):
    bank, store = FakeBank(), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    bank.consent_lost = True
    with pytest.raises(ConsentError):
        sync_connection(conn, bank, store, cid, TODAY)
    assert conn.execute("SELECT status FROM bank_connections").fetchone()[0] == "revoked"
    msgs = consent_messages(conn, NOW, "http://127.0.0.1:8766/banca/rinnova")
    assert msgs and msgs[0].kind == "consent_revoked" and "/banca/rinnova?c=" in msgs[0].link


@pytest.mark.parametrize("days,expected", [(30, None), (7, "7"), (5, "7"), (1, "1"), (0, "0"), (-1, "expired")])
def test_consent_expiry_alerts(conn, days, expected):
    bank, store = FakeBank(), MemorySessionStore()
    link(conn, bank, store)
    vu = (NOW + timedelta(days=days)).isoformat()
    conn.execute("UPDATE bank_connections SET valid_until=?", (vu,))
    msgs = consent_messages(conn, NOW, "http://x/banca/rinnova")
    if expected is None:
        assert msgs == []
    elif expected == "expired":
        assert msgs[0].kind == "consent_expired"
        assert conn.execute("SELECT status FROM bank_connections").fetchone()[0] == "expired"
    else:
        assert msgs[0].dedup_key.endswith(f":{expected}")


def test_renew_after_long_gap_records_csv_gap(conn):
    bank, store = FakeBank(), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    conn.execute("UPDATE bank_connections SET history_status='done', last_synced_date=?, status='expired'",
                 ((TODAY - timedelta(days=120)).isoformat(),))
    with transaction(conn):
        url = begin_auth(conn, bank, aspsp_name="Banca Monte dei Paschi di Siena", country="IT", purpose="renew",
                         redirect_url="https://x/cb", validity_days=180, now=NOW)
    st = url.split("state=")[1]
    with transaction(conn):
        res = complete_auth(conn, bank, store, f"https://x/cb?code=z&state={st}", now=NOW)
    assert res.connection_id == cid and not res.history_ready and res.gap_days == 120
    gap = conn.execute("SELECT * FROM coverage_gaps").fetchone()
    assert gap and gap["gap_from"] == (TODAY - timedelta(days=119)).isoformat()
    assert res.messages and "Excel" in res.messages[0]
    # dopo il rinnovo la sincronizzazione recupera gli ultimi 89 giorni
    sync_connection(conn, bank, store, cid, TODAY)
    assert bank.calls[-1][1] == TODAY - timedelta(days=89)


def test_balances_stored_and_opening_recomputed(conn):
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -1000, "x")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    sync_connection(conn, bank, store, cid, TODAY)
    from budget.core.accounts import balances
    b = {x.name: x for x in balances(conn)}["MPS"]
    assert b.bank_balance_cents == 123456 and b.balance_cents == 123456


class MultiAccountBank(FakeBank):
    def create_session(self, code):
        return BankSession("sessione-finta-multi", (NOW + timedelta(days=180)).isoformat(), "AUTHORIZED", [
            BankAccountRef("uid-main", FAKE_IBAN, "Conto corrente"),
            BankAccountRef("uid-second", "IT02L1234512345123456789012", "Conto deposito"),
            BankAccountRef("uid-card", None, "Carta di credito", masked_id="****0531", kind="card"),
        ])


def test_multi_account_only_known_enabled(conn):
    # il conto principale è già noto (importato da Excel)
    with transaction(conn):
        import_statement(conn, parse_file(data=build_mps_xlsx([pos("2026-11-20", "Bar Finto", -1.5)]),
                                          filename="x.xlsx"), "MPS")
    bank, store = MultiAccountBank([btx("E1", TODAY.isoformat(), -700, "x")]), MemorySessionStore()
    res = link(conn, bank, store)
    assert res.accounts == ["MPS"] and "Carta ****0531" in res.messages[0] and "MPS 9012" in res.messages[0]
    rows = {r["name"]: (r["enabled"], r["is_active"], r["kind"]) for r in conn.execute(
        "SELECT a.name, b.enabled, a.is_active, a.kind FROM bank_connection_accounts b JOIN accounts a ON a.id=b.account_id")}
    assert rows == {"MPS": (1, 1, "bank"), "MPS 9012": (0, 0, "bank"), "Carta ****0531": (0, 0, "card")}
    with transaction(conn):
        skip_history(conn, res.connection_id)
    sync_connection(conn, bank, store, res.connection_id, TODAY)
    uids = {c[0] for c in bank.calls if c[0] == "tx"}
    assert len([c for c in bank.calls if c[0] == "tx"]) == 1   # solo il conto abilitato
    # nessun IBAN in chiaro salvato
    dump = "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM accounts"))
    assert "IT02L1234512345123456789012" not in dump
    # al rinnovo la scelta resta
    from budget.core.banking.service import set_account_enabled
    card_id = conn.execute("SELECT id FROM accounts WHERE name='Carta ****0531'").fetchone()[0]
    with transaction(conn):
        set_account_enabled(conn, res.connection_id, card_id, True)
        url = begin_auth(conn, bank, aspsp_name="Banca Monte dei Paschi di Siena", country="IT", purpose="renew",
                         redirect_url="https://x/cb", validity_days=180, now=NOW)
    st = url.split("state=")[1]
    with transaction(conn):
        res2 = complete_auth(conn, bank, store, f"https://x/cb?code=r&state={st}", now=NOW)
    assert set(res2.accounts) == {"MPS", "Carta ****0531"}


# ------------------------------------------------------------------ arricchimento PayPal

class FakePayPal(FakeBank):
    def list_aspsps(self, country):
        return [{"name": "PayPal", "country": "IT", "maximum_consent_validity": 180 * 86400}]

    def create_session(self, code):
        return BankSession("sessione-paypal-finta", (NOW + timedelta(days=180)).isoformat(), "AUTHORIZED",
                           [BankAccountRef("uid-pp", None, "PayPal")])


def _link_paypal(conn, bank, store):
    with transaction(conn):
        url = begin_auth(conn, bank, aspsp_name="PayPal", country="IT", purpose="link",
                         redirect_url="https://x/cb", validity_days=180, now=NOW)
    st = url.split("state=")[1]
    with transaction(conn):
        return complete_auth(conn, bank, store, f"https://x/cb?code=p&state={st}", now=NOW)


def test_paypal_enrichment_renames_bank_debits(conn):
    from budget.core.banking.service import sync_enrichment
    from tests.conftest import sdd
    lines = [sdd("2026-11-12", "Paypal Europe S.a.r.l. Et Cie S.c.a", -10.99),
             sdd("2026-11-14", "Paypal Europe S.a.r.l. Et Cie S.c.a", -10.99),
             sdd("2026-11-20", "Paypal Europe S.a.r.l. Et Cie S.c.a", -33.42),
             pos("2026-11-11", "Bar Finto", -10.99)]           # stesso importo ma non PayPal: non va toccato
    with transaction(conn):
        import_statement(conn, parse_file(data=build_mps_xlsx(lines), filename="x.xlsx"), "MPS")
    pp = [BankTx("P1", date(2026, 11, 10), None, -1099, "EUR", "booked", "Abbonamento", None, "Streaming Finto AB"),
          BankTx("P2", date(2026, 11, 13), None, -1099, "EUR", "booked", "Ordine", None, "Negozio Online Finto"),
          BankTx("P3", date(2026, 11, 1), None, -5000, "EUR", "booked", "x", None, "Senza addebito"),
          BankTx("P4", date(2026, 11, 9), None, 2000, "EUR", "booked", "rimborso", None, "Amico Finto")]
    bank, store = FakePayPal(pp), MemorySessionStore()
    res = _link_paypal(conn, bank, store)
    row = conn.execute("SELECT mode, history_status FROM bank_connections WHERE id=?", (res.connection_id,)).fetchone()
    assert (row["mode"], row["history_status"]) == ("enrich", "skipped")
    assert conn.execute("SELECT is_active FROM accounts WHERE name='PayPal'").fetchone()[0] == 0   # niente saldo in panoramica
    st = sync_enrichment(conn, bank, store, res.connection_id, TODAY)
    assert (st.stored, st.matched, st.unmatched) == (4, 2, 1)
    names = [r["merchant"] for r in conn.execute(
        "SELECT merchant FROM transactions WHERE amount_cents=-1099 ORDER BY booking_date")]
    assert names == ["Bar Finto", "Streaming Finto AB", "Negozio Online Finto"]
    assert conn.execute("SELECT description_clean FROM transactions WHERE merchant='Streaming Finto AB'").fetchone()[0] \
        == "Streaming Finto AB (via PayPal)"
    # nessuna spesa in più: i pagamenti PayPal non diventano movimenti
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE source='enablebanking'").fetchone()[0] == 0
    # la seconda sincronizzazione non duplica e non riabbina
    st2 = sync_enrichment(conn, bank, store, res.connection_id, TODAY)
    assert st2.stored == 0 and st2.matched == 0
    first_call = [c for c in bank.calls if c[0] == "tx"][0]
    assert first_call[4] == "longest"


def test_enrichment_undo(conn):
    from budget.core.banking.enrich import undo
    from budget.core.banking.service import sync_enrichment
    from tests.conftest import sdd
    with transaction(conn):
        import_statement(conn, parse_file(data=build_mps_xlsx([sdd("2026-11-12", "Paypal Europe S.a.r.l.", -5.00)]),
                                          filename="x.xlsx"), "MPS")
    bank, store = FakePayPal([BankTx("P1", date(2026, 11, 11), None, -500, "EUR", "booked", "x", None, "Finto Srl")]), MemorySessionStore()
    cid = _link_paypal(conn, bank, store).connection_id
    sync_enrichment(conn, bank, store, cid, TODAY)
    tx_id = conn.execute("SELECT id FROM transactions WHERE merchant='Finto Srl'").fetchone()[0]
    from budget.core.reports.queries import list_transactions
    row = next(r for r in list_transactions(conn) if r["id"] == tx_id)
    assert row["enriched_by"] and row["description_raw"]          # la pagina mostra l'originale e «Annulla»
    with transaction(conn):
        assert undo(conn, tx_id)
    assert conn.execute("SELECT merchant FROM transactions WHERE id=?", (tx_id,)).fetchone()[0] == "PayPal"
    # l'abbinamento rifiutato non si ripresenta alla sincronizzazione successiva
    sync_enrichment(conn, bank, store, cid, TODAY)
    assert conn.execute("SELECT merchant FROM transactions WHERE id=?", (tx_id,)).fetchone()[0] == "PayPal"
    assert conn.execute("SELECT COUNT(*) FROM enrichment_rejections").fetchone()[0] == 1
    with transaction(conn):
        assert not undo(conn, tx_id)      # niente da annullare


def test_enrichment_matches_withdrawal_to_bank(conn):
    from budget.core.banking.service import sync_enrichment
    from tests.conftest import bonifico_in
    line = ("2026-11-09", "2026-11-09", "Bonifico a tuo favore",
            "Bonifico per ordine/conto. Ord: Paypal Europe S.a.r.l. Bic: PPLXLULL Ri: Trasferimento", 60.0)
    with transaction(conn):
        import_statement(conn, parse_file(data=build_mps_xlsx([line]), filename="x.xlsx"), "MPS")
    bank, store = FakePayPal([BankTx("W1", date(2026, 11, 8), None, -6000, "EUR", "booked", "Trasferimento", None, "Conto bancario")]), MemorySessionStore()
    cid = _link_paypal(conn, bank, store).connection_id
    st = sync_enrichment(conn, bank, store, cid, TODAY)
    assert st.matched == 1
    assert conn.execute("SELECT description_clean FROM transactions WHERE amount_cents=6000").fetchone()[0] == "Dal saldo PayPal al conto"


def test_mps_balance_types_mapping():
    import io, json
    from budget.adapters.bank.enablebanking import EnableBankingClient
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    import tempfile, os
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".pem")
    f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    f.close(); os.chmod(f.name, 0o600)

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    body = {"balances": [
        {"balance_type": "OTHR", "name": 'Balance of type "authorised"', "balance_amount": {"amount": "933.70", "currency": "EUR"}},
        {"balance_type": "XPCD", "name": "Expected balance", "balance_amount": {"amount": "1000.00", "currency": "EUR"}}]}
    c = EnableBankingClient("app", f.name, opener=lambda req, timeout: R(json.dumps(body).encode()))
    kinds = {b.balance_type: b.amount_cents for b in c.balances("uid")}
    assert kinds == {"available": 93370, "booked": 100000}


def test_dashboard_uses_available(conn):
    from budget.core.accounts import balances
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -1000, "x")]), MemorySessionStore()

    def bal(uid):
        return [BankBalance(123456, "EUR", "booked", None), BankBalance(120000, "EUR", "available", None)]
    bank.balances = bal
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    sync_connection(conn, bank, store, cid, TODAY)
    b = {x.name: x for x in balances(conn)}["MPS"]
    assert (b.balance_cents, b.available_cents, b.shown_cents, b.pending_cents) == (123456, 120000, 120000, -3456)


def test_available_ignored_if_from_older_reading(conn):
    from budget.core.accounts import balances
    conn.execute("INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source) VALUES (1,'2026-11-27',5000,'available','mps_xlsx')")
    conn.execute("INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source) VALUES (1,'2026-11-27',6000,'booked','mps_xlsx')")
    conn.execute("INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source) VALUES (1,'2026-11-27',9000,'booked','enablebanking')")
    b = {x.name: x for x in balances(conn)}["MPS"]
    assert b.available_cents is None and b.pending_cents is None   # il disponibile dell'Excel non va confrontato con la banca
