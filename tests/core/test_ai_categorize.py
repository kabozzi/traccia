"""Livello 3 con fornitore FINTO: nessuna chiamata di rete, solo dati inventati."""
import io
import json
import urllib.error

import pytest

from budget.core.categorize import ai, engine
from budget.core.db.connection import transaction
from budget.core.transactions import get_tx, insert_tx

POS = "Pagam. Mastercard/Maestro"
SDD_CAT = "Addebito Incasso Direct Debit"


def _tx(conn, merchant, cents=-1234, cat=POS, n=[0], city="Paese Finto"):
    n[0] += 1
    if cat == POS:
        desc = (f"Pag.pos mastercard. Data 02/03/26 Ora 12.30 Loc.{city} Esercente  : {merchant} Imp.in "
                f"Div.orig -12.34 Com. E. 0.00 N.carta: ****5678")
    elif cat == SDD_CAT:
        desc = f"Addebito diretto. Addebito Sdd N. 111 A Favore {merchant} Codice Mandato ABC Importo 12,34"
    else:
        desc = f"Bonifico per ordine/conto. Bon. Sepa 1 Ord: {merchant} Bic: FAKEITMMXXX Ri: cena Caus: Cash"
    tid = insert_tx(conn, account_id=1, booking_date="2026-03-02", amount_cents=cents, bank_category=cat,
                    description_raw=desc, description_clean=merchant, line_key=f"ai{n[0]}",
                    kind="expense" if cents < 0 else "income", source="enablebanking")
    engine.categorize_tx(conn, tid)
    return tid


def _cfg(**kw):
    c = dict(ai.DEFAULTS, enabled=True, free_only=False)   # i limiti «solo gratuito» hanno i loro test in test_ai_guard.py
    c.update(kw)
    return c


def test_one_request_per_distinct_key_and_only_safe_data(conn):
    with transaction(conn):
        for _ in range(3):
            _tx(conn, "Supermercato Finto Uno Srl")            # 3 movimenti, 1 chiave
        _tx(conn, "Farmacia Finta Due")
        _tx(conn, "Mario Rossi Finto", 3000, cat="Bonifico a tuo favore")   # persona: mai all'AI
    fake = ai.FakeProvider()
    r = ai.run_ai(conn, fake, _cfg())
    sent = [it for req in fake.requests for it in req["items"]]
    assert len(fake.requests) == 1 and sorted(i["chiave"] for i in sent) == ["FARMACIA FINTA DUE", "SUPERMERCATO FINTO UNO SRL"]
    assert all(set(i) <= {"id", "chiave", "citta", "importo", "tipo"} for i in sent)
    blob = json.dumps(sent)
    assert "Rossi" not in blob and "5678" not in blob and "IT60" not in blob and "12,34" not in blob
    assert sent[0]["importo"] == "circa 12 €" and r.saved == 2 and r.calls == 1


def test_proposals_wait_for_review_ordered_and_manual_rules_untouched(conn):
    with transaction(conn):
        t = _tx(conn, "Supermercato Finto Tre")
        _tx(conn, "Negozio Misterioso Finto")
        farm = conn.execute("SELECT id FROM categories WHERE slug='salute/farmacia'").fetchone()[0]
        engine.save_merchant_rule(conn, "NEGOZIO MISTERIOSO FINTO", category_id=farm)   # già deciso da te
    ai.run_ai(conn, ai.FakeProvider(), _cfg())
    assert get_tx(conn, t)["needs_review"] == 1                                    # mai applicata da sola
    mr = engine.merchant_rule(conn, "SUPERMERCATO FINTO TRE", confirmed_only=False)
    assert mr["status"] == "da_rivedere" and mr["source"] == "ai" and mr["confidence"] >= 0.9 and mr["category_id"]
    assert engine.merchant_rule(conn, "NEGOZIO MISTERIOSO FINTO")["source"] == "manuale"


def test_two_passes_grounding_only_for_uncertain_and_search_cap(conn):
    with transaction(conn):
        _tx(conn, "Supermercato Finto Quattro")               # sicura dal passaggio 1
        for i in range(4):
            _tx(conn, f"Ditta Ignota Finta {chr(65 + i)}")    # incerte → passaggio 2
    fake = ai.FakeProvider()
    r = ai.run_ai(conn, fake, _cfg(grounding=True, daily_searches=3, grounded_batch_size=2))
    grounded = [req for req in fake.requests if req["grounding"]]
    assert all("SUPERMERCATO" not in it["chiave"] for req in grounded for it in req["items"])
    assert r.searches == 2 and "ricerche" in (r.stopped or "")                      # tetto: 3 → solo un gruppo da 2
    assert ai.usage(conn)["searches"] == 2 and ai.usage(conn)["calls"] == r.calls
    mr = engine.merchant_rule(conn, "DITTA IGNOTA FINTA A", confirmed_only=False)
    assert mr["grounded"] == 1 and mr["confidence"] == pytest.approx(0.55)                  # risposta del passaggio 2
    assert engine.merchant_rule(conn, "DITTA IGNOTA FINTA C", confirmed_only=False)["grounded"] == 0    # oltre il tetto


def test_daily_call_cap(conn):
    with transaction(conn):
        for i in range(5):
            _tx(conn, f"Bar Finto {chr(65 + i)}")
    r = ai.run_ai(conn, ai.FakeProvider(), _cfg(batch_size=2, daily_calls=2))
    assert r.calls == 2 and r.saved == 4 and "richieste" in r.stopped
    assert ai.run_ai(conn, ai.FakeProvider(), _cfg(batch_size=2, daily_calls=2)).calls == 0    # stesso giorno: fermo


def test_ai_down_nothing_saved_and_retried_next_time(conn):
    with transaction(conn):
        t = _tx(conn, "Supermercato Finto Cinque")
    r = ai.run_ai(conn, ai.FakeProvider(fail=True), _cfg())
    assert r.saved == 0 and r.errors and get_tx(conn, t)["needs_review"] == 1
    assert ai.keys_new(conn) == ["SUPERMERCATO FINTO CINQUE"]                     # al prossimo giro riprova
    assert ai.run_ai(conn, ai.FakeProvider(), _cfg()).saved == 1


def test_invalid_category_stays_for_review(conn):
    with transaction(conn):
        _tx(conn, "Ditta Strana Finta")
    ai.run_ai(conn, ai.FakeProvider(), _cfg())          # il finto risponde «Altro» (non nell'elenco)
    mr = engine.merchant_rule(conn, "DITTA STRANA FINTA", confirmed_only=False)
    assert mr["category_id"] is None and mr["status"] == "da_rivedere" and mr["ai_category"] == "Altro"


def test_auto_apply_threshold_off_by_default_and_works_when_set(conn):
    with transaction(conn):
        t = _tx(conn, "Farmacia Finta Sei")
    ai.run_ai(conn, ai.FakeProvider(), _cfg(auto_apply_threshold=0.9))
    tx = get_tx(conn, t)
    assert tx["needs_review"] == 0 and engine.merchant_rule(conn, "FARMACIA FINTA SEI")["source"] == "ai"


def test_dry_run_makes_no_calls(conn):
    with transaction(conn):
        _tx(conn, "Supermercato Finto Sette")
    fake = ai.FakeProvider()
    r = ai.run_ai(conn, fake, _cfg(), dry_run=True)
    assert fake.requests == [] and r.plan["chiavi_nuove"] == 1 and ai.usage(conn)["calls"] == 0


def test_parse_results_validation():
    t = '```json\n{"risultati": [{"id": 1, "brand_probabile": "X", "attivita": "y", "categoria": "Salute",' \
        ' "sottocategoria": "Farmacia", "confidenza": 7, "motivazione": "m", "fonti": ["https://a.invalid", "http://b", "javascript:x"]},' \
        ' {"id": "no"}]}\n```'
    out = ai.parse_results(t)
    assert len(out) == 1 and out[0]["confidence"] == 1.0 and out[0]["sources"] == ["https://a.invalid"]
    with pytest.raises(ai.AIError):
        ai.parse_results("non json")


def test_category_catalog_and_resolution(conn):
    text, idx = ai.category_catalog(conn)
    assert "- Spesa alimentare › Supermercato: supermercati" in text or "- Spesa alimentare › Supermercato" in text
    assert "Animali › Veterinario" in text and "Prelievo" not in text and "Stipendio" not in text   # solo uscite
    assert ai.resolve_category(idx, "spesa alimentare", "SUPERMERCATO")
    assert ai.resolve_category(idx, "Spesa alimentare › Supermercato", "")
    assert ai.resolve_category(idx, "Spesa", "Supermercato") is None


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _gemini_answer(text, grounding=None):
    c = {"content": {"parts": [{"text": text}]}}
    if grounding:
        c["groundingMetadata"] = grounding
    return json.dumps({"candidates": [c]}).encode()


GOOD = json.dumps({"risultati": [{"id": 1, "brand_probabile": "Bottega", "attivita": "alimentari", "categoria": "Spesa alimentare",
                                  "sottocategoria": "Negozi e mercato", "confidenza": 0.8, "motivazione": "m"}]})


def test_gemini_retries_on_429_and_falls_back_to_two_calls(monkeypatch):
    calls, slept = [], []
    answers = [
        urllib.error.HTTPError("u", 429, "busy", {"Retry-After": "1"}, io.BytesIO(b"{}")),
        _gemini_answer(GOOD),                                                     # passaggio 1 dopo il retry
        urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"tools with response mime type unsupported")),
        _gemini_answer("analisi libera", {"webSearchQueries": ["a", "b"], "groundingChunks": [{"web": {"uri": "https://x.invalid"}}]}),
        _gemini_answer(GOOD),                                                     # conversione in JSON
    ]

    def fake_open(req, timeout):
        body = json.loads(req.data)
        calls.append(body)
        assert req.headers["X-goog-api-key"] == "chiave-finta" and "chiave-finta" not in req.full_url
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return _Resp(a)

    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    p = ai.GeminiProvider("chiave-finta", "gemini-3.8-flash", sleep=slept.append)
    r1 = p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert r1.results[0]["brand"] == "Bottega" and slept == [1.0]
    r2 = p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=True)
    assert r2.calls == 2 and r2.searches == 2 and r2.sources == ["https://x.invalid"] and not p.schema_with_grounding
    assert "tools" in calls[-2] and "tools" not in calls[-1] and calls[-1]["generationConfig"]["responseMimeType"] == "application/json"


def test_missing_key_is_an_error():
    with pytest.raises(ai.AIError):
        ai.GeminiProvider("", "gemini-3.8-flash")


def test_scheduled_job_with_ai_off(conn):
    from types import SimpleNamespace
    from budget.core.categorize.pipeline import run_job
    s = SimpleNamespace(section=lambda name: {}, get=lambda k, d=None: None)
    assert run_job(conn, s).endswith("AI spenta")
    s_on = SimpleNamespace(section=lambda name: {"enabled": True} if name == "ai" else {}, get=lambda k, d=None: None)
    assert run_job(conn, s_on).endswith("manca la chiave")


def test_demo_script_runs_with_fake_provider():
    import subprocess, sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run([sys.executable, str(root / "scripts" / "prova_categorizzazione.py")], capture_output=True,
                         text=True, timeout=60, check=True).stdout
    assert "FINTO (nessuna rete)" in out and "ESSELUNGA" in out and "MARIO ROSSI FINTO" in out and "niente AI" in out
