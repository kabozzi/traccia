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
    assert len(down.requests) == 2 and r.saved == 0 and "limite di 2 richieste" in r.stopped
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 2
    one = ai.FakeProvider(transient_failures=-1)
    assert ai.run_ai(conn, one, cfg, guard=_guard(conn, cfg, clock), max_requests=1).calls == 0 and len(one.requests) == 1


def test_at_most_one_retry_per_request_and_none_past_the_daily_cap(conn):
    _keys(conn, 2)
    clock, cfg = Clock(), _cfg(batch_size=1)
    down = ai.FakeProvider(transient_failures=-1)
    r = ai.run_ai(conn, down, cfg, guard=_guard(conn, cfg, clock))            # senza limite per giro
    assert len(down.requests) == 4 and len(r.errors) == 4 and r.saved == 0    # 2 gruppi × (1 richiesta + 1 solo nuovo tentativo)
    assert len(ai.keys_new(conn)) == 2                                        # si riproverà al prossimo giro
    conn.execute("DELETE FROM ai_usage")
    cfg1 = _cfg(batch_size=1, free_daily_calls=1)                             # tetto raggiunto dal primo tentativo: niente retry
    capped = ai.FakeProvider(transient_failures=-1)
    r2 = ai.run_ai(conn, capped, cfg1, guard=_guard(conn, cfg1, clock))
    assert len(capped.requests) == 1 and r2.stopped == "tetto giornaliero di 1 richieste raggiunto"
    conn.execute("DELETE FROM ai_usage")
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
    assert "cancellata: RAPPORTI INTERNI SPORTELLO (operazione interna della banca)" in out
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
