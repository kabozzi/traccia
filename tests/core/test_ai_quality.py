"""Correzioni dopo il primo giro di prova: categorie riconosciute, tentativi sotto il guardiano, chiavi escluse.
Solo fornitore FINTO, orologio finto e dati inventati."""
import io
import urllib.error
from types import SimpleNamespace

import pytest

from budget.core import ai_guard
from budget.core.categorize import ai, engine
from budget.core.categorize.merchant_key import ai_exclusion
from budget.core.db.connection import transaction
from tests.core.test_ai_categorize import SDD_CAT, _Resp, _tx
from tests.core.test_ai_guard import Clock, _cfg, _guard, _keys


def _clear_block(conn):
    conn.execute("UPDATE ai_state SET suspended_until=NULL, suspended_reason=NULL, suspended_kind=NULL, overload_pauses=0, overload_day=NULL")


# ------------------------------------------------------------------ 1. categorie

def test_resolve_category_accepts_full_path_separators_case_and_accents(conn):
    _, idx = ai.category_catalog(conn)
    ok = ai.resolve_category(idx, "Trasporti", "Parcheggi e pedaggi")
    assert ok
    for c, s in (("Trasporti", "Trasporti › Parcheggi e pedaggi"), ("Trasporti", "Trasporti > Parcheggi e pedaggi"),
                 ("Trasporti", "Trasporti / Parcheggi e pedaggi"), ("Trasporti", "Trasporti - Parcheggi e pedaggi"),
                 ("trasporti", "  PARCHEGGI   E  PEDAGGI "), ("Trasporti › Parcheggi e pedaggi", ""),
                 ("Trasporti › Parcheggi e pedaggi", "Parcheggi e pedaggi"), ("", "Trasporti › Parcheggi e pedaggi"),
                 ("Trasporti", "Trasporti › Trasporti › Parcheggi e pedaggi"), ("- Trasporti", "Parcheggi e pedaggi")):
        assert ai.resolve_category(idx, c, s) == ok, (c, s)
    caffe = ai.resolve_category(idx, "Bar e ristoranti", "Bar e caffè")
    assert caffe and ai.resolve_category(idx, "BAR E RISTORANTI", "bar e caffe") == caffe          # accenti e maiuscole
    assert ai.resolve_category(idx, "Bar e ristoranti", "Bar e ristoranti › Bar e caffe'") == caffe
    scuola = ai.resolve_category(idx, "Figli e scuola", "Scuola e materiale")
    assert scuola and ai.resolve_category(idx, "Figli e scuola", "Scuola e materiale: rette, mense, libri") == scuola
    assert ai.resolve_category(idx, "Casa", "Affitto/Mutuo") and ai.resolve_category(idx, "Casa", "Casa › Affitto / Mutuo")


def test_resolve_category_rejects_pairs_that_do_not_exist(conn):
    _, idx = ai.category_catalog(conn)
    for c, s in (("Trasporti", "Pedaggi"), ("Trasporti", "Trasporti › Pedaggi"), ("Salute", "Parcheggi e pedaggi"),
                 ("Altro", ""), ("", ""), ("Trasporti", ""), ("Spesa", "Supermercato"), ("Donazioni", "Associazioni"),
                 ("Trasporti", "Carburante › Bollo")):
        assert ai.resolve_category(idx, c, s) is None, (c, s)


def test_prompt_is_strict_about_fields_and_guessing():
    p = ai.build_prompt([{"id": 1, "chiave": "X"}], "- Trasporti › Parcheggi e pedaggi", grounding=False)
    assert "«categoria»: SOLO il nome della categoria principale" in p and "«sottocategoria»: SOLO il nome della sottocategoria" in p
    assert '{"categoria": "Trasporti", "sottocategoria": "Parcheggi e pedaggi"}' in p and "Sbagliato:" in p
    assert '"Altro"' in p and "confidenza sotto 0,5" in p and "NON indovinare" in p
    assert "Associazioni, gruppi di volontariato" in p and "«motivazione»" in p


def _proposal(conn, key, raw, cat=None, conf=0.9, brand="Marca Finta"):
    engine.save_ai_proposal(conn, key, brand=brand, activity="attività finta", category_id=cat, ai_category=raw,
                            confidence=conf, reason="motivo finto", sources_json="[]", grounded=False)


def test_relink_saved_proposals_from_raw_text_without_any_ai_call(conn, monkeypatch):
    def no_ai(*a, **k):
        raise AssertionError("nessuna chiamata all'AI durante il ricollegamento")
    monkeypatch.setattr(ai.FakeProvider, "classify", no_ai)
    monkeypatch.setattr(ai.urllib.request, "urlopen", no_ai)
    _, idx = ai.category_catalog(conn)
    with transaction(conn):
        _proposal(conn, "PEDAGGIO FINTO SUD", "Trasporti › Trasporti › Parcheggi e pedaggi", conf=0.95)
        _proposal(conn, "TELEFONIA FINTA SRL", "Bollette e utenze › Bollette e utenze › Internet e telefono")
        _proposal(conn, "DITTA OSCURA FINTA", "Altro", conf=0.3)
        _proposal(conn, "GIA COLLEGATA FINTA", "Salute › Farmacia", cat=ai.resolve_category(idx, "Salute", "Farmacia"))
        farm = ai.resolve_category(idx, "Salute", "Farmacia")
        engine.save_merchant_rule(conn, "REGOLA MANUALE FINTA", category_id=farm)
        rows = ai.relink_proposals(conn)
    by = {r["key"]: r for r in rows}
    assert set(by) == {"PEDAGGIO FINTO SUD", "TELEFONIA FINTA SRL", "DITTA OSCURA FINTA", "GIA COLLEGATA FINTA"}
    assert by["PEDAGGIO FINTO SUD"]["linked_now"] and by["PEDAGGIO FINTO SUD"]["category_id"] == ai.resolve_category(idx, "Trasporti", "Parcheggi e pedaggi")
    assert by["TELEFONIA FINTA SRL"]["linked_now"] and by["DITTA OSCURA FINTA"]["category_id"] is None
    assert not by["GIA COLLEGATA FINTA"]["linked_now"]
    mr = engine.merchant_rule(conn, "PEDAGGIO FINTO SUD", confirmed_only=False)
    assert mr["category_id"] and mr["status"] == "da_rivedere" and mr["source"] == "ai" and mr["confidence"] == 0.95
    assert engine.merchant_rule(conn, "REGOLA MANUALE FINTA")["source"] == "manuale"
    with transaction(conn):
        assert not any(r["linked_now"] for r in ai.relink_proposals(conn))          # ripetibile senza effetti


def test_full_path_answers_are_linked_at_save_time(conn):
    with transaction(conn):
        _tx(conn, "Pedaggio Finto Nord")
    clock, cfg = Clock(), _cfg()

    class PathProvider(ai.FakeProvider):
        def classify(self, items, categories_text, grounding):
            self.requests.append(items)
            return ai.Reply(ai.parse_results('{"risultati": [{"id": 1, "brand_probabile": "Autostrada Finta", "attivita": "pedaggi",'
                                             ' "categoria": "Trasporti", "sottocategoria": "Trasporti › Parcheggi e pedaggi",'
                                             ' "confidenza": 0.9, "motivazione": "m"}]}'))
    ai.run_ai(conn, PathProvider(), cfg, guard=_guard(conn, cfg, clock))
    mr = engine.merchant_rule(conn, "PEDAGGIO FINTO NORD", confirmed_only=False)
    assert mr["category_id"] and mr["ai_category"] == "Trasporti › Trasporti › Parcheggi e pedaggi"


# ------------------------------------------------------------------ 2. tentativi sotto il guardiano

def test_503_retry_goes_through_guard_and_counts_in_max_requests(conn):
    _keys(conn, 3)
    clock, cfg = Clock(), _cfg(batch_size=1)
    fake = ai.FakeProvider(transient_failures=1)               # la prima richiesta riceve 503, la seconda riesce
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock), max_requests=2)
    assert len(fake.requests) == 2 and r.saved == 1 and r.calls == 1          # 2 chiamate reali in tutto, non di più
    assert r.stopped == "limite di 2 richieste per questo giro raggiunto"
    u = ai_guard.usage(conn, now=clock.now())
    assert u["calls"] == 2 and u["errors"] == 1                               # ogni tentativo conta nel tetto giornaliero
    assert clock.slept == [15.0]                                              # anche il nuovo tentativo rispetta la pausa
    assert "503" in ai_guard.state(conn)["last_error"]


def test_max_requests_2_never_exceeds_2_real_calls_when_503_persists(conn):
    _keys(conn, 5)
    clock, cfg = Clock(), _cfg(batch_size=1)
    down = ai.FakeProvider(transient_failures=-1)              # 503 sempre
    r = ai.run_ai(conn, down, cfg, guard=_guard(conn, cfg, clock), max_requests=2)
    assert len(down.requests) == 2 and r.saved == 0 and "in pausa per sovraccarico" in r.stopped     # 503 anche al nuovo tentativo
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 2
    _clear_block(conn)
    one = ai.FakeProvider(transient_failures=-1)
    assert ai.run_ai(conn, one, cfg, guard=_guard(conn, cfg, clock), max_requests=1).calls == 0 and len(one.requests) == 1


def test_at_most_one_retry_per_request_and_none_past_the_daily_cap(conn):
    _keys(conn, 2)
    clock, cfg = Clock(), _cfg(batch_size=1)
    down = ai.FakeProvider(transient_failures=-1)
    r = ai.run_ai(conn, down, cfg, guard=_guard(conn, cfg, clock))            # senza limite per giro
    assert len(down.requests) == 2 and len(r.errors) == 2 and r.saved == 0    # 1 richiesta + 1 solo nuovo tentativo, poi pausa
    assert len(ai.keys_new(conn)) == 2                                        # si riproverà dopo la pausa
    conn.execute("DELETE FROM ai_usage"); _clear_block(conn)
    cfg1 = _cfg(batch_size=1, free_daily_calls=1)                             # tetto raggiunto dal primo tentativo: niente retry
    capped = ai.FakeProvider(transient_failures=-1)
    ai.run_ai(conn, capped, cfg1, guard=_guard(conn, cfg1, clock))
    assert len(capped.requests) == 1
    conn.execute("DELETE FROM ai_usage"); _clear_block(conn)
    off = _cfg(batch_size=1, free_only=False)                                 # fuori dal solo gratuito: nessun retry da run_ai
    plain = ai.FakeProvider(transient_failures=-1)
    ai.run_ai(conn, plain, off, guard=_guard(conn, off, clock))
    assert len(plain.requests) == 2


def test_gemini_provider_does_not_retry_by_itself_in_free_mode(monkeypatch):
    sent, slept = [], []

    def fake_open(req, timeout):
        sent.append(1)
        raise urllib.error.HTTPError("u", 503, "x", {}, io.BytesIO(b'{"error": "finto"}'))
    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    s = SimpleNamespace(get=lambda k, d=None: "chiave-finta")
    p = ai.build_provider(s, _cfg())
    p.sleep = slept.append
    assert p.max_retries == 0 and p.free_only
    with pytest.raises(ai.AITransient) as e:
        p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert len(sent) == 1 and slept == [] and e.value.calls == 1              # una sola richiesta HTTP per chiamata
    assert ai.build_provider(s, _cfg(free_only=False)).max_retries == ai.DEFAULTS["max_retries"]

    def net_down(req, timeout):
        sent.append(1)
        raise urllib.error.URLError("rete finta assente")
    monkeypatch.setattr(ai.urllib.request, "urlopen", net_down)
    with pytest.raises(ai.AITransient):
        p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert len(sent) == 2


# ------------------------------------------------------------------ 3. chiavi escluse

def test_ai_exclusion_rules():
    for k in ("RAPPORTI INTERNI SPORTELLO", "COMMISSIONI BONIFICO", "GIROCONTO", "COMPETENZE DI LIQUIDAZIONE", "IMPOSTA DI BOLLO",
              "SPESE TENUTA CONTO", "CANONE MENSILE CONTO", "BANCA MONTE DEI PASCHI DI SIENA SPA", "MPS", "OPERAZIONE SPORTELLO"):
        assert ai_exclusion(k) == "banca", k
    for k in ("PAYPAL", "PAYPAL EUROPE SARL ET CIE SCA", "paypal europe"):
        assert ai_exclusion(k) == "paypal", k
    for k in ("SUPERMERCATO FINTO", "NEGOZIO FINTO SRL", "PAYPALMINO FINTO", "BAR SPORT", "APPLE SERVICES", None, ""):
        assert ai_exclusion(k) is None, k


def test_excluded_keys_are_never_sent_and_stay_for_review(conn):
    with transaction(conn):
        _tx(conn, "Rapporti Interni Sportello", cat=SDD_CAT)
        _tx(conn, "PayPal Europe S.a.r.l. et Cie S.C.A", cat=SDD_CAT)
        t = _tx(conn, "Supermercato Finto Otto")
        keys = {r[0] for r in conn.execute("SELECT merchant_key FROM transactions")}
    assert {"RAPPORTI INTERNI SPORTELLO", "SUPERMERCATO FINTO OTTO"} <= keys and any(k.startswith("PAYPAL") for k in keys)
    assert ai.keys_new(conn) == ["SUPERMERCATO FINTO OTTO"]
    ex = ai.keys_excluded(conn)
    assert ex["banca"] == ["RAPPORTI INTERNI SPORTELLO"] and len(ex["paypal"]) == 1
    clock, cfg, fake = Clock(), _cfg(), ai.FakeProvider()
    plan = ai.run_ai(conn, None, cfg, dry_run=True).plan
    assert plan["chiavi_nuove"] == 1 and plan["escluse"] == {"banca": 1, "paypal": 1}
    ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock))
    sent = [it["chiave"] for req in fake.requests for it in req["items"]]
    assert sent == ["SUPERMERCATO FINTO OTTO"]
    assert engine.merchant_rule(conn, "RAPPORTI INTERNI SPORTELLO", confirmed_only=False) is None      # nessuna proposta
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1").fetchone()[0] == 3    # restano da rivedere
    assert t


def test_paypal_charge_renamed_with_real_merchant_can_go_to_ai(conn):
    from budget.core.categorize.merchant_key import key_for_tx
    tx = {"source": "enablebanking", "kind": "expense", "bank_category": SDD_CAT, "amount_cents": -1099,
          "description_raw": "Addebito diretto. Addebito Sdd N. 111 A Favore PayPal Europe S.a.r.l. et Cie S.C.A Codice Mandato ABC Importo 10,99"}
    assert ai_exclusion(key_for_tx(tx).key) == "paypal"
    real = key_for_tx(tx, "Musica Finta Streaming")           # nome arrivato dal collegamento PayPal
    assert real.key == "MUSICA FINTA STREAMING" and ai_exclusion(real.key) is None and real.ai_eligible


def test_purge_removes_only_pending_ai_proposals_of_excluded_keys(conn):
    _, idx = ai.category_catalog(conn)
    comm = ai.resolve_category(idx, "Finanza", "Commissioni bancarie")
    with transaction(conn):
        _proposal(conn, "RAPPORTI INTERNI SPORTELLO", "Finanza › Finanza › Commissioni bancarie")
        _proposal(conn, "PAYPAL EUROPE SARL ET CIE SCA", "Acquisti › Acquisti › Online")
        _proposal(conn, "NEGOZIO FINTO SRL", "Acquisti › Online", cat=ai.resolve_category(idx, "Acquisti", "Online"))
        engine.save_merchant_rule(conn, "COMMISSIONI FINTE", category_id=comm)                 # regola manuale: intoccabile
        _proposal(conn, "GIROCONTO FINTO", "Finanza › Commissioni bancarie", cat=comm)
        conn.execute("UPDATE merchant_rules SET status='confermata' WHERE merchant_key='GIROCONTO FINTO'")   # già confermata da te
        gone = ai.purge_excluded(conn)
    assert [(g["key"], g["why"]) for g in gone] == [("PAYPAL EUROPE SARL ET CIE SCA", "paypal"), ("RAPPORTI INTERNI SPORTELLO", "banca")]
    left = {r[0]: r[1] for r in conn.execute("SELECT merchant_key, source FROM merchant_rules")}
    assert left == {"NEGOZIO FINTO SRL": "ai", "COMMISSIONI FINTE": "manuale", "GIROCONTO FINTO": "ai"}
    with transaction(conn):
        assert ai.purge_excluded(conn) == []


def test_cli_ricollega_makes_no_ai_call(tmp_path, monkeypatch, capsys):
    from budget import cli

    def no_ai(*a, **k):
        raise AssertionError("--ricollega non deve chiamare l'AI")
    monkeypatch.setattr(ai, "run_ai", no_ai)
    monkeypatch.setattr(ai, "build_provider", no_ai)
    monkeypatch.setenv("BUDGET_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "config.toml").write_text("[ai]\nenabled = true\n")
    assert cli.main(["categorizza", "--ricollega", "--dry-run"]) == 0
    from budget.config import load_settings
    from budget.core.db.connection import connect
    db = connect(load_settings().db_path)
    with transaction(db):
        _proposal(db, "PEDAGGIO FINTO EST", "Trasporti › Trasporti › Parcheggi e pedaggi", conf=0.95, brand="Autostrada Finta")
        _proposal(db, "RAPPORTI INTERNI SPORTELLO", "Finanza › Finanza › Commissioni bancarie", brand="Banca Finta")
    db.close()
    capsys.readouterr()
    assert cli.main(["categorizza", "--ricollega"]) == 0
    out = capsys.readouterr().out
    assert "cancellata: RAPPORTI INTERNI SPORTELLO (operazioni interne della banca)" in out
    assert "PEDAGGIO FINTO EST | Autostrada Finta | Trasporti › Parcheggi e pedaggi | confidenza 0.95 | ricollegata ora" in out
    assert "Nessuna chiamata all'AI." in out


def test_donations_and_associations_category_exists_for_ai(conn):
    text, idx = ai.category_catalog(conn)
    assert "- Donazioni e associazioni › Associazioni e volontariato: quote associative" in text
    assert "- Donazioni e associazioni › Donazioni: donazioni e offerte" in text
    a = ai.resolve_category(idx, "Donazioni e associazioni", "Associazioni e volontariato")
    d = ai.resolve_category(idx, "Donazioni e associazioni", "Donazioni e associazioni › Donazioni")
    assert a and d and a != d
    rows = conn.execute("SELECT c.slug, c.kind, c.is_system, c.is_active FROM categories c JOIN categories p ON p.id=c.parent_id"
                        " WHERE p.slug='donazioni-e-associazioni' ORDER BY c.sort_order").fetchall()
    assert [tuple(r) for r in rows] == [("donazioni-e-associazioni/associazioni-e-volontariato", "expense", 0, 1),
                                        ("donazioni-e-associazioni/donazioni", "expense", 0, 1)]
    # le categorie di prima ci sono ancora, e la migrazione rieseguita non crea doppioni
    assert ai.resolve_category(idx, "Animali", "Veterinario") and ai.resolve_category(idx, "Trasporti", "Carburante")
    import importlib
    m = importlib.import_module("budget.core.db.migrations.0020_categoria_donazioni_associazioni")
    before = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    m.upgrade(conn)
    assert conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == before
    assert "associazioni e volontariato o alle donazioni" in ai.build_prompt([], text, False)


# ------------------------------------------------------------------ 5. sovraccarico (503), messaggi, modello di riserva

def test_503_after_retry_pauses_ai_for_60_minutes_and_persists(conn):
    from datetime import timedelta
    _keys(conn, 3)
    clock, cfg = Clock(), _cfg(batch_size=1)
    down = ai.FakeProvider(transient_failures=-1)
    r = ai.run_ai(conn, down, cfg, guard=_guard(conn, cfg, clock))
    assert len(down.requests) == 2                                             # richiesta + un solo nuovo tentativo
    assert r.stopped == "AI in pausa per sovraccarico di Google fino alle 12:00 (ora italiana)"      # 11:00 + 15 s + 60 minuti
    st = ai_guard.state(conn)
    assert st["suspended_kind"] == "overload" and st["overload_pauses"] == 1 and st["overload_day"] == "2026-12-11"
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 2 and ai_guard.usage(conn, now=clock.now())["errors"] == 2   # contano nel tetto
    rep = ai_guard.report(conn, cfg, True, now=clock.now())
    assert rep["state"] == "paused" and rep["state_label"] == "In pausa per sovraccarico di Google fino alle 12:00"
    assert rep["overload_pauses_today"] == 1
    clock.t += timedelta(minutes=30)                                           # «riavvio» durante la pausa: nessuna chiamata
    again = ai.FakeProvider()
    r2 = ai.run_ai(conn, again, cfg, guard=_guard(conn, cfg, clock))
    assert again.requests == [] and "in pausa per sovraccarico" in r2.stopped
    clock.t += timedelta(minutes=31)                                           # pausa finita: riparte da sola
    ok = ai.FakeProvider()
    r3 = ai.run_ai(conn, ok, cfg, guard=_guard(conn, cfg, clock))
    assert len(ok.requests) == 3 and r3.stopped is None and r3.saved == 3
    assert ai_guard.report(conn, cfg, True, now=clock.now())["state"] == "active"


def test_single_503_followed_by_success_does_not_pause(conn):
    _keys(conn, 2)
    clock, cfg = Clock(), _cfg(batch_size=1)
    r = ai.run_ai(conn, ai.FakeProvider(transient_failures=1), cfg, guard=_guard(conn, cfg, clock))
    assert r.saved == 2 and r.stopped is None and ai_guard.suspended_until(conn, clock.now()) is None
    assert ai_guard.overload_pauses(conn, clock.now()) == 0


def test_three_overload_pauses_in_a_day_stop_until_reset(conn):
    from datetime import datetime, timedelta, timezone
    _keys(conn, 3)
    clock, cfg = Clock(), _cfg(batch_size=1)
    for n in (1, 2):
        ai.run_ai(conn, ai.FakeProvider(transient_failures=-1), cfg, guard=_guard(conn, cfg, clock))
        assert ai_guard.state(conn)["suspended_kind"] == "overload" and ai_guard.overload_pauses(conn, clock.now()) == n
        clock.t += timedelta(minutes=61)
    r = ai.run_ai(conn, ai.FakeProvider(transient_failures=-1), cfg, guard=_guard(conn, cfg, clock))
    st = ai_guard.state(conn)
    assert st["suspended_kind"] == "overload_stop" and st["suspended_until"] == "2026-12-12T08:00:00.000Z"    # reset delle 09:00
    assert "ferma fino alle 12/12/2026 09:00" in r.stopped
    rep = ai_guard.report(conn, cfg, True, now=clock.now())
    assert rep["state"] == "suspended" and rep["state_label"].startswith("Ferma fino alle 12/12/2026 09:00")
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 6                 # tutti i 503 contati nel tetto
    clock.t += timedelta(hours=3)                                              # più di 60 minuti dopo: ancora ferma
    idle = ai.FakeProvider()
    ai.run_ai(conn, idle, cfg, guard=_guard(conn, cfg, clock))
    assert idle.requests == []
    clock.t = datetime(2026, 12, 12, 8, 0, 5, tzinfo=timezone.utc)             # nuovo giorno della quota: contatore azzerato
    assert ai_guard.overload_pauses(conn, clock.now()) == 0
    ok = ai.FakeProvider()
    assert ai.run_ai(conn, ok, cfg, guard=_guard(conn, cfg, clock)).saved == 3
    ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock))
    with transaction(conn):
        _tx(conn, "Negozio Nuovo Finto")
    ai.run_ai(conn, ai.FakeProvider(transient_failures=-1), cfg, guard=_guard(conn, cfg, clock))
    assert ai_guard.state(conn)["suspended_kind"] == "overload" and ai_guard.overload_pauses(conn, clock.now()) == 1


def test_no_overload_pause_outside_free_only_or_for_other_errors(conn):
    _keys(conn, 2)
    clock = Clock()
    off = _cfg(batch_size=1, free_only=False)
    ai.run_ai(conn, ai.FakeProvider(transient_failures=-1), off, guard=_guard(conn, off, clock))
    assert ai_guard.suspended_until(conn, clock.now()) is None

    class NetDown(ai.FakeProvider):
        def classify(self, items, categories_text, grounding, model=None):
            self.requests.append(model)
            raise ai.AITransient("rete: finta assente")                       # non è un 503: nessuna pausa
    cfg = _cfg(batch_size=1)
    net = NetDown()
    r = ai.run_ai(conn, net, cfg, guard=_guard(conn, cfg, clock))
    assert len(net.requests) == 4 and r.stopped is None and ai_guard.suspended_until(conn, clock.now()) is None


def test_error_text_is_one_line_and_at_most_200_chars(conn, monkeypatch, caplog):
    import logging
    _keys(conn, 1)
    clock, cfg = Clock(), _cfg(batch_size=1)
    with caplog.at_level(logging.INFO, logger="budget.ai"):
        r = ai.run_ai(conn, ai.FakeProvider(transient_failures=-1), cfg, guard=_guard(conn, cfg, clock))
    st = ai_guard.state(conn)
    for text in (st["last_error"], *r.errors, ai_guard.report(conn, cfg, True, now=clock.now())["last_error"]["text"]):
        assert "\n" not in text and "  " not in text and len(text) <= 220 and "503" in text
    lines = [rec.getMessage() for rec in caplog.records if "errore" in rec.getMessage()]
    assert len(lines) == 2 and all("\n" not in ln and "(oggi" in ln for ln in lines)
    assert ai_guard.one_line("a\n\n  b\tc " + "x" * 500) == ("a b c " + "x" * 500)[:200]
    # il messaggio vero di Google: dal JSON resta solo il testo, su una riga
    body = '{\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand.\\nPlease try again later.",\n    "status": "UNAVAILABLE"\n  }\n}'
    assert ai.GeminiProvider._error_text(503, body) == "HTTP 503: This model is currently experiencing high demand. Please try again later."
    assert len(ai.GeminiProvider._error_text(500, "x\n" * 400)) == 200

    def fake_open(req, timeout):
        raise urllib.error.HTTPError("u", 503, "x", {}, io.BytesIO(body.encode()))
    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    p = ai.build_provider(SimpleNamespace(get=lambda k, d=None: "chiave-finta"), cfg)
    with pytest.raises(ai.AITransient) as e:
        p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert str(e.value) == "HTTP 503: This model is currently experiencing high demand. Please try again later." and e.value.status == 503


def test_fallback_model_is_used_for_the_retry_after_503(conn):
    assert ai.DEFAULTS["fallback_model"] == ""                                 # vuoto per impostazione predefinita
    _keys(conn, 2)
    clock, cfg = Clock(), _cfg(batch_size=1, fallback_model="modello-di-riserva-finto")
    fake = ai.FakeProvider(overloaded_models=(None,))                          # il modello principale dà sempre 503
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock), max_requests=4)
    assert [q["model"] for q in fake.requests] == [None, "modello-di-riserva-finto", None, "modello-di-riserva-finto"]
    assert r.saved == 2 and r.calls == 2 and ai_guard.suspended_until(conn, clock.now()) is None
    u = ai_guard.usage(conn, now=clock.now())
    assert u["calls"] == 4 and u["errors"] == 2                                # anche la riserva passa dal guardiano e dai tetti
    assert clock.slept == [15.0, 15.0, 15.0]                                   # e rispetta la pausa tra le richieste
    assert ai_guard.report(conn, cfg, True, now=clock.now())["mode"]["fallback_model"] == "modello-di-riserva-finto"


def test_fallback_model_respects_limits_and_pauses_if_it_fails_too(conn):
    _keys(conn, 2)
    clock, cfg = Clock(), _cfg(batch_size=1, fallback_model="modello-di-riserva-finto")
    both = ai.FakeProvider(overloaded_models=(None, "modello-di-riserva-finto"))
    r = ai.run_ai(conn, both, cfg, guard=_guard(conn, cfg, clock))
    assert [q["model"] for q in both.requests] == [None, "modello-di-riserva-finto"] and "in pausa per sovraccarico" in r.stopped
    conn.execute("DELETE FROM ai_usage"); _clear_block(conn)
    one = ai.FakeProvider(overloaded_models=(None,))                           # limite del giro raggiunto: la riserva non parte
    ai.run_ai(conn, one, cfg, guard=_guard(conn, cfg, clock), max_requests=1)
    assert [q["model"] for q in one.requests] == [None]
    conn.execute("DELETE FROM ai_usage"); _clear_block(conn)
    none = _cfg(batch_size=1)                                                  # senza modello di riserva: riprova sul principale
    plain = ai.FakeProvider(transient_failures=1)
    ai.run_ai(conn, plain, none, guard=_guard(conn, none, clock))
    assert all(q["model"] is None for q in plain.requests)


def test_gemini_uses_fallback_model_in_the_url(monkeypatch):
    import json as _json
    urls = []

    def fake_open(req, timeout):
        urls.append(req.full_url)
        return _Resp(_json.dumps({"candidates": [{"content": {"parts": [{"text": '{"risultati": []}'}]}}]}).encode())
    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    p = ai.GeminiProvider("chiave-finta", "modello-principale-finto", free_only=True)
    p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False, model="modello-di-riserva-finto")
    assert urls[0].endswith("/models/modello-principale-finto:generateContent")
    assert urls[1].endswith("/models/modello-di-riserva-finto:generateContent") and "chiave-finta" not in "".join(urls)


# ------------------------------------------------------------------ pagamenti PayPal a privati

def _paypal(conn, name, cents=-1234, n=[0]):
    """Addebito PayPal sul conto, rinominato con il nome arrivato dal collegamento PayPal (dati finti)."""
    n[0] += 1
    tid = _tx(conn, "PayPal Europe S.a.r.l. et Cie S.C.A", cents=cents, cat=SDD_CAT)
    conn.execute("INSERT INTO enrichments(provider, external_key, booking_date, amount_cents, merchant, matched_tx_id)"
                 " VALUES ('PayPal', ?, '2026-03-01', ?, ?, ?)", (f"pp-finto-{n[0]}", cents, name, tid))
    return engine.refresh_key(conn, tid).key


def test_paypal_private_name_heuristic():
    from budget.core.categorize.merchant_key import paypal_private_name as private
    for name in ("Mario Rossi Finto", "maria bianchi", "Anna De Finti", "LUCA VERDI"):
        assert private(name), name
    for name in ("Spotify AB", "Negozio Finto S.r.l.", "Subito.it", "Finto Limited", "AliFinto", "Biglietti Finti Online",
                 "Giochi Finti Store", "Finta Payment Ireland Ltd.", "Bar Sport Finto", "Finto 24", "", None,
                 "Una Frase Molto Lunga Di Cinque"):
        assert not private(name), name


def test_paypal_payment_to_private_person_is_never_sent_but_company_and_sole_trader_are(conn):
    with transaction(conn):
        person = _paypal(conn, "Mario Rossi Finto")                       # PayPal → privato: escluso
        company = _paypal(conn, "Negozio Finto S.r.l.")                   # PayPal → azienda: inviato
        brand = _paypal(conn, "AliFinto")                                 # PayPal → marchio: inviato
        _tx(conn, "Bianchi Luca Finto")                                   # ditta individuale pagata con carta: inviata
        _tx(conn, "Verdi Paola Finta", cat=SDD_CAT)                       # … e con addebito diretto: inviata
    assert person == "MARIO ROSSI FINTO" and company == "NEGOZIO FINTO SRL"
    assert ai.exclusion(conn, person) == ai.PAYPAL_PRIVATE == "privato PayPal"
    assert ai.exclusion(conn, company) is None and ai.exclusion(conn, "BIANCHI LUCA FINTO") is None
    assert ai.keys_new(conn) == sorted([company, brand, "BIANCHI LUCA FINTO", "VERDI PAOLA FINTA"])
    assert ai.keys_excluded(conn) == {"privato PayPal": [person]}
    assert ai.excluded_counts(conn) == [{"reason": "privato PayPal", "label": "pagamenti PayPal a privati", "count": 1}]
    cfg, fake = _cfg(), ai.FakeProvider()
    plan = ai.run_ai(conn, None, cfg, dry_run=True).plan
    assert plan["chiavi_nuove"] == 4 and plan["escluse"] == {"privato PayPal": 1}
    assert "MARIO" not in str(plan) and "ROSSI" not in str(plan)          # nemmeno negli esempi del dry-run
    ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, Clock()))
    sent = [it["chiave"] for call in fake.requests for it in call["items"]]
    assert sorted(sent) == sorted([company, brand, "BIANCHI LUCA FINTO", "VERDI PAOLA FINTA"])
    assert person not in sent and "MARIO" not in str(fake.requests)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND needs_review=1", (person,)).fetchone()[0] == 1


def test_purge_removes_ai_proposals_on_private_paypal_keys_but_never_manual_rules(conn, capsys):
    with transaction(conn):
        person = _paypal(conn, "Mario Rossi Finto")
        other = _paypal(conn, "Paola Verdi Finta")
        company = _paypal(conn, "Negozio Finto S.r.l.")
        cat = conn.execute("SELECT id FROM categories WHERE slug='tempo-libero'").fetchone()[0]
        for k in (person, company):
            engine.save_ai_proposal(conn, k, brand="X", activity=None, category_id=cat, ai_category="Tempo libero",
                                    confidence=0.8, reason=None, sources_json=None, grounded=False)
        engine.save_merchant_rule(conn, other, category_id=cat)             # scelta manuale: non si tocca
        gone = ai.purge_excluded(conn)
    assert [(g["key"], g["why"]) for g in gone] == [(person, "privato PayPal")]
    left = {r["merchant_key"]: r["source"] for r in conn.execute("SELECT merchant_key, source FROM merchant_rules")}
    assert left == {company: "ai", other: "manuale"}
